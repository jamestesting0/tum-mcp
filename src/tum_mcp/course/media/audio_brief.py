"""Spoiler-safe authoring brief and compact draft compiler for Audio Notes.

`brief` produces a compact, teaching-only projection of assigned sources (excluding Study
practice questions, Explore material, Exam drills, raw SVGs, base64 images, and provenance
citations) together with compact locator aliases (`b0`, `o1`, ...), Walkthrough Planning
Skeletons for multi-step `WalkthroughBlock`s, and Equation Preparation Checklists.

`compile_draft` turns a compact draft (aliases + inline pauses + optional walkthrough step
treatment plans) into a canonical `audio/categories/{stem}.json` `CategoryScript` bound to
the exact source `teaching_hash`, then runs `audio_project.check`.
"""

import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, JsonValue, ValidationError, model_validator

from tum_mcp.course.content.exam import Concept, Pattern
from tum_mcp.course.content.exercises import Exercise
from tum_mcp.course.content.study import (
    Block,
    CalloutBlock,
    CodeBlock,
    DefinitionBlock,
    DerivationBlock,
    DiagramBlock,
    ExampleBlock,
    FigureBlock,
    FilesBlock,
    FormulaBlock,
    GridBlock,
    PlotBlock,
    TableBlock,
    TextBlock,
    TreeBlock,
    UmlBlock,
    Unit,
    WalkStep,
    WalkthroughBlock,
    divergence,
)
from tum_mcp.course.media.audio import (
    CURRENT_AUDIO_RULES,
    AudioMode,
    AudioPlan,
    PaceTier,
    PauseKind,
    PlannedAudio,
    TrackConcept,
)
from tum_mcp.course.media.sources import (
    Item,
    find,
    mode_source_error,
    part_fingerprint,
    required_parts_for_mode,
    teaching_hash,
)
from tum_mcp.course.media.video_content import Key, Sentence, Short, Stem, VoiceFile
from tum_mcp.course.media.video_project import _read
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write
from tum_mcp.settings import Frozen

Json = dict[str, JsonValue]

WALKTHROUGH_SHAPE_GUIDANCE: dict[str, dict[str, str]] = {
    "protocol_ladder": {
        "must_be_explicit": (
            "Message direction, timestamp owner, payload versus local arrival reading, "
            "assumptions, why rough correction lags, grouped named differences before flat "
            "formula, final correction, and verification."
        ),
        "safe_compression": (
            "Pair send and receipt into one beat when no independent state decision intervenes."
        ),
        "visual_lookup": "Full 4-column table layout or visual arrow positions.",
    },
    "scheduling_gantt": {
        "must_be_explicit": (
            "Releases, eligible jobs, deadline/priority comparisons, preemption versus "
            "continuation contrasts, remaining work, resumption, and endpoint metric."
        ),
        "safe_compression": (
            "Group continuous execution intervals with no intervening release or decision."
        ),
        "visual_lookup": "Exact full-width timeline grid cell positions.",
    },
    "search_tree": {
        "must_be_explicit": (
            "Walk depth-first (one branch to its prune or solution before moving to the next "
            "sibling) so the listener holds only one active path at a time; state prefix, "
            "pruning test and counterexample (including unscheduled-job checks), backtracking, "
            "winning path, and stopping rule."
        ),
        "safe_compression": (
            "Group mechanically equivalent failed siblings while naming their distinct inputs "
            "and numerical witnesses."
        ),
        "visual_lookup": "Exact spatial placement of every tree node across levels.",
    },
    "cache_or_table": {
        "must_be_explicit": (
            "Initial state, indexing/address mapping, update rule, dirty write-back versus "
            "refill separation, replacement/tie decision (including hits that change LRU vs "
            "FIFO victims), intermediate cost checkpoints, and final result."
        ),
        "safe_compression": (
            "Group repeated applications of an already established rule when intermediate "
            "values are recoverable from the rule and boundary states."
        ),
        "visual_lookup": "Inspecting the complete final grid or locating an earlier cell.",
    },
}

_PROTOCOL_RE = re.compile(
    r"\b(?:sync|follow_up|delay_req|delay_resp|master|slave|ntp|ptp|"
    r"timestamp|packet|message|round[- ]trip)\b",
    re.I,
)
_GANTT_RE = re.compile(
    r"\b(?:edf|preempt|deadline|release|lateness|schedule|scheduler|gantt|task\s*\d|job\s*\d)\b",
    re.I,
)
_TREE_RE = re.compile(
    r"\b(?:prune|pruned|backtrack|branch|prefix|bratley|search tree|"
    r"frontier|cutoff|leaf|subtree)\b",
    re.I,
)
_PRUNE_RE = re.compile(
    r"\b(?:prune|pruned|discard|cutoff|infeasible|misses deadline|violates)\b", re.I
)
_DECISION_RE = re.compile(
    r"\b(?:preempt|continue|choose|select|compare|victim|evict|miss|hit|write[- ]back|dirty|"
    r"adjust|offset|transit|diverge|instead|beats|loses|stops|terminate)\b",
    re.I,
)
_VERIFY_RE = re.compile(
    r"\b(?:verify|check|confirm|final|aligned|result|total|optimum|optimal)\b", re.I
)


def read_unit_targeted(root: Path, unit_key: str) -> Unit | None:
    """Load one Study unit directly from `app/study/units/{key}.json` when present so sibling
    units (including sealed holdouts) are never opened from disk."""
    from tum_mcp.course.project.store import confined

    unit_path = confined(root, f"app/study/units/{unit_key}.json")
    if unit_path.is_file() and not unit_path.is_symlink() and not unit_path.is_junction():
        try:
            return Unit.model_validate_json(unit_path.read_bytes())
        except (ValidationError, OSError, UnicodeError):
            pass
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.content.store import present

    if not present(root, "study"):
        return None
    study = read_content(root)
    return next((u for u in study.units if u.key == unit_key), None)


def _classify_walkthrough_shape(block: WalkthroughBlock) -> str:
    corpus_parts = [block.title or "", block.label or "", block.contrast or ""]
    corpus_parts.extend(f"{s.subgoal or ''} {s.action} {s.why}" for s in block.steps[:12])
    stage_kind = block.stage.kind if block.stage is not None else ""
    if block.stage is not None:
        corpus_parts.append(getattr(block.stage, "title", None) or "")
        corpus_parts.append(getattr(block.stage, "description", None) or "")
        corpus_parts.append(getattr(block.stage, "caption", None) or "")
    corpus = " ".join(corpus_parts)
    gantt_hits = len(_GANTT_RE.findall(corpus))
    tree_hits = len(_TREE_RE.findall(corpus))
    scores = {
        "protocol_ladder": len(_PROTOCOL_RE.findall(corpus)),
        "scheduling_gantt": gantt_hits
        + (2 if gantt_hits and stage_kind in {"grid", "table"} else 0),
        "search_tree": tree_hits + (3 if stage_kind == "diagram" else 0),
    }
    best_shape, best_score = max(scores.items(), key=lambda pair: pair[1])
    if best_score >= 2:
        return best_shape
    return "cache_or_table"


def _summarize_stage(stage: object) -> Json | None:
    if stage is None:
        return None
    match stage:
        case TableBlock():
            return {
                "kind": "table",
                "title": stage.title,
                "columns": list(stage.columns),
                "rows": [list(r) for r in stage.rows],
                **({"caption": stage.caption} if stage.caption else {}),
            }
        case DiagramBlock():
            return {
                "kind": "diagram",
                "title": stage.title,
                **({"description": stage.description} if stage.description else {}),
                "nodes": [{"key": n.key, "label": n.label} for n in stage.nodes],
                "edges": [
                    {
                        "start": e.start,
                        "end": e.end,
                        **({"label": e.label} if e.label else {}),
                        "directed": e.directed,
                    }
                    for e in stage.edges
                ],
            }
        case GridBlock():
            return {
                "kind": "grid",
                "title": stage.title,
                **({"description": stage.description} if stage.description else {}),
                "grids": [
                    {
                        "key": g.key,
                        **({"label": g.label} if g.label else {}),
                        **({"row_labels": list(g.row_labels)} if g.row_labels else {}),
                        **({"col_labels": list(g.col_labels)} if g.col_labels else {}),
                        **({"cells": [list(r) for r in g.cells]} if g.cells else {}),
                    }
                    for g in stage.grids
                ],
            }
        case CodeBlock():
            return {
                "kind": "code",
                "title": stage.title,
                "language": stage.language,
                "code": stage.code,
            }
        case DerivationBlock():
            return {
                "kind": "derivation",
                "title": stage.title,
                "groups": [
                    {
                        **({"label": grp.label} if grp.label else {}),
                        "lines": [line.latex for line in grp.lines],
                    }
                    for grp in stage.groups
                ],
            }
        case FigureBlock():
            # Strip raw SVG markup / image bytes completely; keep semantic title/caption/alt.
            return {
                "kind": "figure",
                "title": stage.title,
                "alt": stage.alt,
                **({"caption": stage.caption} if stage.caption else {}),
            }
        case PlotBlock():
            return {
                "kind": "plot",
                "title": stage.title,
                **({"description": stage.description} if stage.description else {}),
                "x_label": stage.x_label,
                "y_label": stage.y_label,
                "series": [{"key": s.key, "label": s.label} for s in stage.series],
            }
        case _:
            return {"kind": getattr(stage, "kind", "stage")}


def _decision_kind(step: WalkStep, idx: int, total: int, div_idx: int | None) -> str:
    if idx == 0:
        return "setup"
    if idx == total - 1:
        return "endpoint"
    if div_idx is not None and idx == div_idx:
        return "variant_diverge"
    text = f"{step.subgoal or ''} {step.action} {step.why}"
    if step.cutoff or step.discarded or _PRUNE_RE.search(text):
        return "prune"
    if _VERIFY_RE.search(text) and idx >= total - 3:
        return "verify"
    if _DECISION_RE.search(text):
        return "decision"
    return "update"


def _compact_steps(steps: tuple[WalkStep, ...], div_idx: int | None = None) -> list[Json]:
    total = len(steps)
    out: list[Json] = []
    prev_state: dict[str, str] = {}
    prev_nodes: dict[str, str] = {}
    prev_grid_vals: dict[str, str] = {}
    prev_lists: dict[str, tuple[str, ...]] = {}
    for idx, step in enumerate(steps):
        cur_state = {row.label: row.value for row in step.state}
        if idx in (0, total - 1):
            state_delta = cur_state
        else:
            state_delta = {k: v for k, v in cur_state.items() if prev_state.get(k) != v}
            removed = [k for k in prev_state if k not in cur_state]
            if removed:
                state_delta["_cleared"] = ", ".join(removed)
        prev_state = cur_state

        visual_delta: Json = {}
        for field_name in ("active", "frontier", "cutoff", "discarded"):
            val = tuple(getattr(step, field_name))
            if val and (idx in (0, total - 1) or val != prev_lists.get(field_name)):
                visual_delta[field_name] = list(val)
            prev_lists[field_name] = val
        cur_nodes = dict(step.node_values)
        if cur_nodes:
            diff_nodes = (
                cur_nodes
                if idx in (0, total - 1)
                else {k: v for k, v in cur_nodes.items() if prev_nodes.get(k) != v}
            )
            if diff_nodes:
                visual_delta["node_values"] = diff_nodes
        prev_nodes = cur_nodes
        cur_gv = {f"{gv.grid or ''}[{gv.cell}]": gv.value for gv in step.grid_values}
        if cur_gv:
            diff_gv = (
                cur_gv
                if idx in (0, total - 1)
                else {k: v for k, v in cur_gv.items() if prev_grid_vals.get(k) != v}
            )
            if diff_gv:
                visual_delta["grid_values"] = [f"{k}={v}" for k, v in diff_gv.items()]
        prev_grid_vals = cur_gv
        if step.lines:
            visual_delta["lines"] = list(step.lines)

        entry: Json = {
            "step": idx + 1,
            "decision": _decision_kind(step, idx, total, div_idx),
            "action": step.action,
            "why": step.why,
        }
        if step.subgoal:
            entry["subgoal"] = step.subgoal
        if step.note:
            entry["note"] = step.note
        if state_delta:
            entry["state_delta"] = state_delta
        if visual_delta:
            entry["visual_delta"] = visual_delta
        out.append(entry)
    return out


def _suggest_phases(compact: list[Json]) -> list[Json]:
    if not compact:
        return []
    phases: list[list[Json]] = []
    for step in compact:
        subgoal = step.get("subgoal")
        if not phases:
            phases.append([step])
        elif subgoal:
            phases.append([step])
        elif len(phases[-1]) >= 6 and step["decision"] in {
            "decision",
            "prune",
            "verify",
            "endpoint",
        }:
            phases.append([step])
        else:
            phases[-1].append(step)
    suggested: list[Json] = []
    for idx, group in enumerate(phases, 1):
        decisions = [str(s["decision"]) for s in group]
        has_critical = any(
            d in {"decision", "prune", "variant_diverge", "endpoint"} for d in decisions
        )
        label = str(group[0].get("subgoal") or f"Phase {idx}")
        suggested.append(
            {
                "phase": idx,
                "label": label,
                "steps": [int(group[0]["step"]), int(group[-1]["step"])],
                "step_count": len(group),
                "recommended_treatment": "explicit"
                if has_critical or len(group) <= 3
                else "grouped",
                "decisions": sorted(set(decisions)),
            }
        )
    return suggested


_CODE_STAGE_RE = re.compile(
    r"^(?:function|def|class|procedure|algorithm|for|while|repeat|if|elif|else|switch|case|return)\b",
    re.I,
)
_CODE_SNAKE_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_CODE_CAMEL_RE = re.compile(r"\b[a-z]{2,}[A-Z][a-zA-Z0-9]*\b")
_CODE_OP_RE = re.compile(r"!=|==|<=|>=|&&|\|\||:=|->|::|\b[A-Za-z][A-Za-z0-9]*\[\s*[\w+-]+\s*\]")


def _code_prep(block: CodeBlock) -> Json:
    """Build a compact AudioHighlight-style structural skeleton for a CodeBlock."""
    lines = block.code.splitlines()
    non_empty = [line for line in lines if line.strip()]
    indent_levels: list[int] = []
    stages: list[Json] = []
    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped:
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if indent not in indent_levels:
            indent_levels.append(indent)
        if _CODE_STAGE_RE.match(stripped) and len(stages) < 12:
            stages.append({"line": lineno, "text": stripped[:90]})
    identifiers = sorted(
        {
            *_CODE_SNAKE_RE.findall(block.code),
            *(m for m in _CODE_CAMEL_RE.findall(block.code) if m.lower() != "macos"),
        }
    )[:12]
    operators = sorted(set(_CODE_OP_RE.findall(block.code)))[:12]
    out: Json = {
        "line_count": len(non_empty),
        "indent_levels": len(indent_levels),
        "structural_stages": stages,
        "guidance": (
            "Teach in 4 beats: (1) inputs/output contract, (2) high-level phase skeleton, "
            "(3) execution flow in plain English with explicit loop/branch exits (never read "
            "punctuation line-by-line), (4) complexity & edge cases; rewrite raw operators "
            "and identifiers into TTS-safe words."
        ),
    }
    if identifiers:
        out["identifiers_to_translate"] = identifiers
    if operators:
        out["operators_to_verbalize"] = operators
    return out


def _project_block(index: int, block: Block, *, equation_prep: list[Json]) -> Json:
    alias = f"b{index}"
    header: Json = {
        "id": alias,
        "ref": f"blocks[{index}]",
        "kind": block.kind,
    }
    if getattr(block, "title", None):
        header["title"] = block.title
    if getattr(block, "level", None) and getattr(block, "title", None):
        header["level"] = block.level
    if getattr(block, "insight", None):
        header["insight"] = block.insight

    match block:
        case TextBlock():
            if block.paragraphs:
                header["paragraphs"] = list(block.paragraphs)
            if block.points:
                header["points"] = list(block.points)
            if block.steps:
                header["steps"] = list(block.steps)
        case DefinitionBlock():
            header["term"] = block.term
            header["statement"] = block.statement
            if block.conditions:
                header["conditions"] = list(block.conditions)
        case CalloutBlock():
            header["tone"] = block.tone
            if block.tone == "pitfall":
                header["situation"] = block.situation
                header["wrong"] = block.wrong
                header["right"] = block.right
                header["why"] = block.why
            else:
                header["text"] = block.text
        case FormulaBlock():
            header["latex"] = block.latex
            if block.plain:
                header["plain"] = block.plain
            if block.symbols:
                header["symbols"] = [
                    {"symbol": s.symbol, "meaning": s.meaning} for s in block.symbols
                ]
            if block.conditions:
                header["conditions"] = block.conditions
            equation_prep.append(
                {
                    "id": alias,
                    "title": block.title or (block.plain or block.latex)[:60],
                    "symbols": [s.symbol for s in block.symbols],
                    **({"conditions": block.conditions} if block.conditions else {}),
                    "prep": (
                        "1. Walk a tiny 2-number concrete example FIRST; "
                        "2. Give the plain-English physical recipe and define prerequisite rules; "
                        "3. Introduce only essential symbols in short <=24-word sentences + "
                        "equation pause (never stack >=4 symbols in one breath)."
                    ),
                }
            )
        case DerivationBlock():
            if block.symbols:
                header["symbols"] = [
                    {"symbol": s.symbol, "meaning": s.meaning} for s in block.symbols
                ]
            header["groups"] = [
                {
                    **({"label": g.label} if g.label else {}),
                    "lines": [
                        {
                            "latex": line.latex,
                            **({"reason": line.reason} if line.reason else {}),
                        }
                        for line in g.lines
                    ],
                }
                for g in block.groups
            ]
            equation_prep.append(
                {
                    "id": alias,
                    "title": block.title or f"Derivation {alias}",
                    "lines": sum(len(g.lines) for g in block.groups),
                    "prep": (
                        "1. State derivation goal first; 2. Bridge every algebraic step explicitly "
                        "(keep 'probability of' / named roles); 3. Add 1.4s equation pause after "
                        "final result."
                    ),
                }
            )
        case ExampleBlock():
            header["given"] = list(block.given)
            header["steps"] = list(block.steps)
            header["result"] = block.result
        case TableBlock():
            header["columns"] = list(block.columns)
            header["rows"] = [list(r) for r in block.rows]
            if block.caption:
                header["caption"] = block.caption
        case DiagramBlock():
            if block.description:
                header["description"] = block.description
            header["nodes"] = [{"key": n.key, "label": n.label} for n in block.nodes]
            header["edges"] = [
                {
                    "start": e.start,
                    "end": e.end,
                    **({"label": e.label} if e.label else {}),
                    "directed": e.directed,
                }
                for e in block.edges
            ]
            if block.frames:
                header["frames"] = [
                    f.model_dump(mode="json", exclude_none=True) for f in block.frames
                ]
        case CodeBlock():
            header["language"] = block.language
            header["code"] = block.code
            if block.explanation:
                header["explanation"] = block.explanation
            if block.walkthrough:
                header["walkthrough"] = [
                    {"lines": list(w.lines), "note": w.note} for w in block.walkthrough
                ]
            header["code_prep"] = _code_prep(block)
        case GridBlock():
            if block.description:
                header["description"] = block.description
            header["grids"] = [
                {
                    "key": g.key,
                    **({"label": g.label} if g.label else {}),
                    **({"row_labels": list(g.row_labels)} if g.row_labels else {}),
                    **({"col_labels": list(g.col_labels)} if g.col_labels else {}),
                    **({"cells": [list(r) for r in g.cells]} if g.cells else {}),
                }
                for g in block.grids
            ]
        case TreeBlock():
            header["tree"] = block.model_dump(
                mode="json",
                exclude={"kind", "sources", "title", "level", "key", "pages", "insight"},
                exclude_none=True,
            )
        case UmlBlock():
            header["uml"] = block.model_dump(
                mode="json",
                exclude={"kind", "sources", "title", "level", "key", "pages", "insight"},
                exclude_none=True,
            )
        case FilesBlock():
            header["files"] = block.model_dump(
                mode="json",
                exclude={"kind", "sources", "title", "level", "key", "pages", "insight"},
                exclude_none=True,
            )
        case PlotBlock():
            if block.description:
                header["description"] = block.description
            header["x_label"] = block.x_label
            header["y_label"] = block.y_label
            header["series"] = [{"key": s.key, "label": s.label} for s in block.series]
            if block.notes:
                header["notes"] = [
                    n.model_dump(mode="json", exclude_none=True) for n in block.notes
                ]
        case FigureBlock():
            # Never serialize raw SVG markup or binary image content into author briefs.
            header["alt"] = block.alt
            if block.caption:
                header["caption"] = block.caption
        case WalkthroughBlock():
            shape = _classify_walkthrough_shape(block)
            div_idx = divergence(block)
            compact_steps = _compact_steps(block.steps, div_idx=div_idx)
            header["walkthrough_skeleton"] = {
                "shape": shape,
                "step_count": len(block.steps),
                "guidance": WALKTHROUGH_SHAPE_GUIDANCE[shape],
                "stage": _summarize_stage(block.stage),
                "suggested_phases": _suggest_phases(compact_steps),
                "steps": compact_steps,
                "endpoint": {
                    "step": len(block.steps),
                    "action": block.steps[-1].action,
                    "why": block.steps[-1].why,
                    "state": {row.label: row.value for row in block.steps[-1].state},
                },
            }
            if block.variant is not None:
                v_steps = _compact_steps(block.variant.steps, div_idx=div_idx)
                header["walkthrough_skeleton"]["variant"] = {
                    "run_label": block.label,
                    "variant_label": block.variant.label,
                    "contrast": block.contrast,
                    "divergence_step": (div_idx + 1) if div_idx is not None else 1,
                    "step_count": len(block.variant.steps),
                    "steps": v_steps,
                }
    return header


def _project_source(
    kind: str,
    item_key: str,
    group: str | None,
    item: Item,
    mode: AudioMode,
    assigned_pairs: set[tuple[str, str]] | None,
    equation_prep: list[Json],
) -> Json:
    target_id = (
        f"exercises/{group}/{item_key}"
        if kind == "exercise"
        else (f"study/{item_key}" if kind == "unit" else f"exam/{kind}s/{item_key}")
    )
    wanted = (
        assigned_pairs if assigned_pairs is not None else set(required_parts_for_mode(item, mode))
    )
    match item:
        case Unit():
            # In Study-unit Revision, include ALL blocks in compact read view so objective-demanded
            # tables/comparisons are visible, while marking which ones are mandatory.
            show_all = mode == "revision" and assigned_pairs is None
            blocks_out: list[Json] = []
            for idx, blk in enumerate(item.blocks):
                pair = ("block", f"blocks[{idx}]")
                if not show_all and pair not in wanted:
                    continue
                proj = _project_block(idx, blk, equation_prep=equation_prep)
                if show_all:
                    proj["required_for_revision"] = pair in wanted
                blocks_out.append(proj)
            objectives_out = [
                {
                    "id": f"o{i}",
                    "ref": obj.key,
                    "text": obj.text,
                }
                for i, obj in enumerate(item.objectives, 1)
                if ("objective", obj.key) in wanted or show_all
            ]
            # Strip Unit.questions and Unit.explore completely (zero spoilers, zero bloat).
            has_early_table = any(
                blk.get("kind") == "table" and len(blk.get("rows", [])) >= 3
                for blk in blocks_out[:2]
                if isinstance(blk, dict)
            )
            out: Json = {
                "target": target_id,
                "kind": "unit",
                "unit": item.key,
                "title": item.title,
                "summary": item.summary,
                "source_hash": teaching_hash(item),
                "objectives": objectives_out,
                "blocks": blocks_out,
                "flashcards": [{"front": fc.front, "back": fc.back} for fc in item.flashcards],
                "excluded_from_brief": [
                    f"{len(item.questions)} practice question(s) (never spoil in audio)",
                    *([f"{len(item.explore)} optional Explore section(s)"] if item.explore else []),
                ],
            }
            if mode == "study":
                base_order = (
                    "Use a Zoom-Lens Macro-to-Micro Opening (first ~25-35s, brisk): "
                    "(1) open with a real-world question or puzzle that names today's topic and "
                    "what problem it solves (never a dry 'in this lesson we cover...' syllabus "
                    "list and never dropping cold into an unanchored story before naming the "
                    "topic); (2) give a 2-3 pillar plain-English big-picture map from large to "
                    "small (zero formulas, zero symbols, zero Big-O); (3) zoom into one vivid "
                    "concrete story, then tiny numbers, then exact mechanics, with 1-sentence "
                    "zoom-out bridges at major chapter seams."
                )
                if has_early_table:
                    base_order += (
                        " Note: a comparison table appears at the start of this written unit — "
                        "do NOT dump its rows, index formulas, or Big-O bounds at minute 0; "
                        "tie the full table together at the end once every row has real meaning."
                    )
                out["teaching_order_note"] = base_order
            return out
        case Concept():
            return {
                "target": target_id,
                "kind": "concept",
                "unit": item.key,
                "alias": f"c:{item.key}",
                "title": item.title,
                "topic": item.topic,
                "source_hash": teaching_hash(item),
                "data": item.model_dump(mode="json", exclude={"sources"}, exclude_none=True),
            }
        case Pattern():
            # Exclude drills completely so revision audio never spoils exam drills.
            return {
                "target": target_id,
                "kind": "pattern",
                "unit": item.key,
                "alias": f"p:{item.key}",
                "title": item.title,
                "topic": item.topic,
                "source_hash": teaching_hash(item),
                "data": item.model_dump(
                    mode="json", exclude={"sources", "drill"}, exclude_none=True
                ),
            }
        case Exercise():
            return {
                "target": target_id,
                "kind": "exercise",
                "set": group,
                "unit": item.key,
                "title": item.title,
                "source_hash": teaching_hash(item),
                "statement": [
                    {
                        "id": f"s{i}",
                        "ref": f"statement[{i}]",
                        **s.model_dump(mode="json", exclude={"sources"}, exclude_none=True),
                    }
                    for i, s in enumerate(item.statement)
                ],
                "steps": [
                    {
                        "id": f"step:{st.key}",
                        "ref": st.key,
                        **st.model_dump(
                            mode="json", exclude={"hints", "sources"}, exclude_none=True
                        ),
                    }
                    for st in item.steps
                ],
                "answers": [
                    {
                        "id": f"a{i}",
                        "ref": f"answers[{i}]",
                        **ans.model_dump(mode="json", exclude_none=True),
                    }
                    for i, ans in enumerate(item.solution.answers)
                ],
            }


def brief(
    root: Path,
    *,
    stem: str | None = None,
    sources: list[str] | None = None,
    mode: AudioMode | None = None,
) -> Json:
    """Return a compact, spoiler-free teaching brief with alias map, walkthrough skeletons,
    and equation prep checklists for a planned stem or explicit source list."""
    from tum_mcp.course.content.exam_data import read_exam
    from tum_mcp.course.content.exercise_data import read_exercises
    from tum_mcp.course.media.audio_project import _parse_source_spec
    from tum_mcp.course.media.audio_project import audio as folder
    from tum_mcp.course.media.outline import _infer_audio_mode

    plan_record = _read(folder(root, "plan.json"), AudioPlan)
    planned: PlannedAudio | None = None
    if stem is not None and plan_record is not None:
        planned = next(
            (
                entry
                for entry in plan_record.categories.values()
                if entry.pending != "removed" and entry.stem == stem
            ),
            None,
        )

    parsed: list[tuple[str, str, str | None]]
    assigned_by_target: dict[str, set[tuple[str, str]]] = {}
    if planned is not None:
        parsed = [(u.kind, u.unit, u.set) for u in planned.units]
        resolved_mode: AudioMode = (
            planned.mode or mode or _infer_audio_mode({k for k, _, _ in parsed})
        )
        for p in planned.assigned:
            assigned_by_target.setdefault(p.target, set()).add(p.pair)
    else:
        if not sources:
            raise CampusError(
                Code.ACTION_REQUIRED,
                "Pass --stem (for a planned track) or at least one --source.",
            )
        parsed = [_parse_source_spec(raw) for raw in sources]
        kind_list = [k for k, _, _ in parsed]
        resolved_mode = mode or _infer_audio_mode(set(kind_list))
        if err := mode_source_error(resolved_mode, kind_list):
            raise CampusError(Code.INVALID_RESPONSE, err)

    # Load ONLY the needed workspace(s); for Study units, read each unit file directly so
    # sealed sibling unit files are never touched.
    need_exam = any(k in {"concept", "pattern"} for k, _, _ in parsed)
    need_ex = any(k == "exercise" for k, _, _ in parsed)
    exam = read_exam(root) if need_exam else None
    exercises = read_exercises(root) if need_ex else None

    projected_sources: list[Json] = []
    source_hashes: dict[str, str] = {}
    equation_prep: list[Json] = []
    for kind, item_key, group in parsed:
        if kind == "unit":
            item: Item | None = read_unit_targeted(root, item_key)
        else:
            item = find(None, exercises, exam, kind, item_key, group)
        if item is None:
            label = f"{kind}:{group}/{item_key}" if group else f"{kind}:{item_key}"
            raise CampusError(Code.STALE_RESULT, f"'{label}' is not a prepared source.")
        target_id = (
            f"exercises/{group}/{item_key}"
            if kind == "exercise"
            else (f"study/{item_key}" if kind == "unit" else f"exam/{kind}s/{item_key}")
        )
        source_hashes[target_id] = teaching_hash(item)
        projected_sources.append(
            _project_source(
                kind,
                item_key,
                group,
                item,
                resolved_mode,
                assigned_by_target.get(target_id),
                equation_prep,
            )
        )

    result: Json = {
        "stem": stem or (planned.stem if planned else None),
        "mode": resolved_mode,
        "source_hashes": source_hashes,
        "sources": projected_sources,
        "equation_prep": equation_prep,
    }
    if planned is not None:
        result["planned"] = {
            "key": planned.key,
            "stem": planned.stem,
            "title": planned.title,
            "voice": planned.voice_key,
            "series": planned.series.model_dump(mode="json") if planned.series else None,
            "assigned_count": len(planned.assigned),
        }
    return result


# --- Compact Draft Schema & Compiler ---

WalkTreatment = Literal["explicit", "grouped", "visual_lookup"]


class WalkthroughRangePlan(Frozen):
    """Spoken treatment for a contiguous 1-based step range [start, end] of a WalkthroughBlock."""

    steps: tuple[int, int]
    treatment: WalkTreatment
    run: Literal["main", "variant"] = "main"
    note: Annotated[str, Field(min_length=4, max_length=300)] = "Covered in speech."

    @model_validator(mode="after")
    def ordered(self) -> "WalkthroughRangePlan":
        if self.steps[0] < 1 or self.steps[1] < self.steps[0]:
            raise ValueError("Walkthrough step range [start, end] must have 1 <= start <= end.")
        return self


class WalkthroughBlockPlan(Frozen):
    """Step-level treatment plan for one WalkthroughBlock (e.g. `block: "b18"`)."""

    block: Annotated[str, Field(min_length=2, max_length=120)]
    ranges: tuple[WalkthroughRangePlan, ...] = Field(min_length=1, max_length=80)


class DraftSentenceWithPause(Frozen):
    """One spoken sentence with an optional inline pause (`["predict", 3.0]` or `{kind, seconds}`)
    and/or optional explicit delivery pace override (`brisk`, `steady`, or `measured`)."""

    say: Sentence
    pause: tuple[PauseKind, float] | dict[str, str | float] | None = None
    pace: PaceTier | None = None

    @model_validator(mode="after")
    def has_annotation(self) -> "DraftSentenceWithPause":
        if self.pause is None and self.pace is None:
            raise ValueError(
                "A structured draft sentence requires `pause`, `pace`, or both "
                "(write plain strings when using automatic pacing without a pause)."
            )
        return self


class DraftChapter(Frozen):
    key: Key
    title: Short
    covers: tuple[Annotated[str, Field(min_length=2, max_length=160)], ...] = Field(
        min_length=1, max_length=200
    )
    sentences: tuple[Sentence | DraftSentenceWithPause, ...] = Field(min_length=1, max_length=300)
    walkthrough_plan: tuple[WalkthroughBlockPlan, ...] = Field(default=(), max_length=20)


class DraftLeftToPage(Frozen):
    cover: Annotated[str, Field(min_length=2, max_length=160)]
    reason: Annotated[str, Field(min_length=10, max_length=300)]


class CompactDraftInput(Frozen):
    """Author-friendly Audio Notes draft compiled deterministically into CategoryScript."""

    stem: Stem
    key: Key | None = None
    title: Short | None = None
    mode: AudioMode | None = None
    voice: Key | None = None
    sources: tuple[Annotated[str, Field(min_length=3, max_length=200)], ...] = Field(
        default=(), max_length=300
    )
    source_hashes: dict[str, Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] = Field(min_length=1)
    chapters: tuple[DraftChapter, ...] = Field(min_length=1, max_length=120)
    left_to_page: tuple[DraftLeftToPage, ...] = Field(default=(), max_length=500)
    concepts: tuple[TrackConcept, ...] = Field(default=(), max_length=40)


_BLOCK_RANGE_RE = re.compile(r"^b(\d+)\.\.b?(\d+)$")
_BLOCK_SINGLE_RE = re.compile(r"^b(\d+)$")
_OBJ_NUM_RE = re.compile(r"^o(\d+)$")
_STMT_RE = re.compile(r"^s(\d+)$")
_ANS_RE = re.compile(r"^a(\d+)$")


def _resolve_alias(
    token: str,
    resolved_sources: list[tuple[str, str, str | None, str, Item]],
) -> list[tuple[str, str | None, str, str, str]]:
    """Expand one compact alias into `(kind, set, unit, locator_kind, locator_ref)` tuples."""
    # Optional explicit target prefix: e.g. `clock-synchronization:b18`
    explicit_unit: str | None = None
    body = token.strip()
    if body.startswith("c:"):
        key = body[2:]
        hit = next((s for s in resolved_sources if s[0] == "concept" and s[1] == key), None)
        if hit is None:
            raise CampusError(Code.INVALID_RESPONSE, f"Unknown concept alias '{token}'.")
        return [("concept", None, key, "concept", key)]
    if body.startswith("p:"):
        rest = body[2:]
        pkey, _, subref = rest.partition("/")
        hit = next((s for s in resolved_sources if s[0] == "pattern" and s[1] == pkey), None)
        if hit is None:
            raise CampusError(Code.INVALID_RESPONSE, f"Unknown pattern alias '{token}'.")
        if not subref:
            return [
                ("pattern", None, pkey, pk, ref)
                for pk, ref in required_parts_for_mode(hit[4], "revision")
            ]
        # Map subref like `workflow[0]`, `workflow[0].cases[1]`, `examples[0]`, `marking`, `cues[0]`
        for pk, ref in required_parts_for_mode(hit[4], "revision"):
            if ref == subref:
                return [("pattern", None, pkey, pk, ref)]
        raise CampusError(Code.INVALID_RESPONSE, f"Unknown pattern part '{token}'.")
    if body.startswith("step:"):
        step_key = body[5:]
        hit = next(
            (
                s
                for s in resolved_sources
                if s[0] == "exercise" and part_fingerprint(s[4], "step", step_key) is not None
            ),
            None,
        )
        if hit is None:
            raise CampusError(Code.INVALID_RESPONSE, f"Unknown exercise step alias '{token}'.")
        return [("exercise", hit[2], hit[1], "step", step_key)]
    if body.startswith("o:"):
        obj_key = body[2:]
        hit = next(
            (
                s
                for s in resolved_sources
                if s[0] == "unit" and part_fingerprint(s[4], "objective", obj_key) is not None
            ),
            None,
        )
        if hit is None:
            raise CampusError(Code.INVALID_RESPONSE, f"Unknown objective alias '{token}'.")
        return [("unit", None, hit[1], "objective", obj_key)]

    if ":" in body:
        prefix, _, remainder = body.partition(":")
        if any(s[1] == prefix or s[3] == prefix for s in resolved_sources):
            explicit_unit, body = prefix, remainder

    candidates = (
        [s for s in resolved_sources if s[1] == explicit_unit or s[3] == explicit_unit]
        if explicit_unit
        else resolved_sources
    )
    if not candidates:
        raise CampusError(Code.INVALID_RESPONSE, f"Alias '{token}' names an unknown source.")

    def _only_kind(want_kind: str) -> tuple[str, str, str | None, str, Item]:
        matches = [s for s in candidates if s[0] == want_kind]
        if len(matches) != 1:
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"Alias '{token}' is ambiguous across {len(matches)} {want_kind} source(s); "
                "prefix with UNIT_KEY:ALIAS.",
            )
        return matches[0]

    if m := _BLOCK_RANGE_RE.fullmatch(body):
        lo, hi = int(m[1]), int(m[2])
        if hi < lo:
            raise CampusError(Code.INVALID_RESPONSE, f"Invalid block range '{token}'.")
        src = _only_kind("unit")
        return [("unit", None, src[1], "block", f"blocks[{i}]") for i in range(lo, hi + 1)]
    if m := _BLOCK_SINGLE_RE.fullmatch(body):
        src = _only_kind("unit")
        return [("unit", None, src[1], "block", f"blocks[{int(m[1])}]")]
    if m := _OBJ_NUM_RE.fullmatch(body):
        idx = int(m[1]) - 1
        src = _only_kind("unit")
        assert isinstance(src[4], Unit)  # noqa: S101
        if not (0 <= idx < len(src[4].objectives)):
            raise CampusError(Code.INVALID_RESPONSE, f"Objective alias '{token}' out of range.")
        return [("unit", None, src[1], "objective", src[4].objectives[idx].key)]
    if body == "summary":
        src = _only_kind("unit")
        return [("unit", None, src[1], "summary", "summary")]
    if m := _STMT_RE.fullmatch(body):
        src = _only_kind("exercise")
        return [("exercise", src[2], src[1], "statement", f"statement[{int(m[1])}]")]
    if m := _ANS_RE.fullmatch(body):
        src = _only_kind("exercise")
        return [("exercise", src[2], src[1], "answer", f"answers[{int(m[1])}]")]
    raise CampusError(
        Code.INVALID_RESPONSE,
        f"Unrecognized cover alias '{token}'. Use b0, b0..b4, o1, o:KEY, c:KEY, p:KEY, "
        "p:KEY/part, s0, step:KEY, or a0.",
    )


def _validate_walkthrough_plans(
    plans: list[WalkthroughBlockPlan],
    resolved_sources: list[tuple[str, str, str | None, str, Item]],
) -> list[Json]:
    """Ensure walkthrough step plans cover every step without hiding variant divergence."""
    verified: list[Json] = []
    for plan in plans:
        resolved = _resolve_alias(plan.block, resolved_sources)
        if len(resolved) != 1 or resolved[0][0] != "unit" or resolved[0][3] != "block":
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"walkthrough_plan '{plan.block}' must reference one Study unit block (e.g. b18).",
            )
        unit_key, ref = resolved[0][2], resolved[0][4]
        unit = next(s[4] for s in resolved_sources if s[0] == "unit" and s[1] == unit_key)
        assert isinstance(unit, Unit)  # noqa: S101
        idx = int(ref.removeprefix("blocks[").removesuffix("]"))
        if not (0 <= idx < len(unit.blocks)) or not isinstance(unit.blocks[idx], WalkthroughBlock):
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"walkthrough_plan '{plan.block}' ({ref}) is not a WalkthroughBlock.",
            )
        block = unit.blocks[idx]
        div_step = (divergence(block) + 1) if block.variant is not None else None
        runs: list[tuple[str, tuple[WalkStep, ...]]] = [("main", block.steps)]
        if block.variant is not None:
            runs.append(("variant", block.variant.steps))
        for run_name, steps in runs:
            run_ranges = [r for r in plan.ranges if r.run == run_name]
            if not run_ranges:
                raise CampusError(
                    Code.INVALID_RESPONSE,
                    f"walkthrough_plan for '{plan.block}' must account for '{run_name}' "
                    f"steps 1..{len(steps)}.",
                )
            covered: set[int] = set()
            for rng in run_ranges:
                lo, hi = rng.steps
                if hi > len(steps):
                    raise CampusError(
                        Code.INVALID_RESPONSE,
                        f"walkthrough_plan '{plan.block}' ({run_name}) range [{lo}, {hi}] "
                        f"exceeds step count ({len(steps)}).",
                    )
                if rng.treatment == "grouped" and div_step is not None and lo < div_step <= hi:
                    raise CampusError(
                        Code.INVALID_RESPONSE,
                        f"walkthrough_plan '{plan.block}' ({run_name}) cannot group across "
                        f"variant divergence step {div_step}; split before step {div_step}.",
                    )
                if rng.treatment == "visual_lookup" and len(rng.note.strip()) < 10:
                    raise CampusError(
                        Code.INVALID_RESPONSE,
                        f"walkthrough_plan '{plan.block}' visual_lookup range [{lo}, {hi}] "
                        "needs a specific visual disclosure note (>= 10 chars).",
                    )
                for s in range(lo, hi + 1):
                    covered.add(s)
            missing_steps = sorted(set(range(1, len(steps) + 1)) - covered)
            if missing_steps:
                raise CampusError(
                    Code.INVALID_RESPONSE,
                    f"walkthrough_plan '{plan.block}' ({run_name}) omits steps: "
                    f"{', '.join(str(s) for s in missing_steps[:12])}.",
                )
        verified.append(
            {
                "unit": unit_key,
                "block": plan.block,
                "ref": ref,
                "shape": _classify_walkthrough_shape(block),
                "ranges": [r.model_dump(mode="json") for r in plan.ranges],
            }
        )
    return verified


def compile_draft(root: Path, draft_path: Path) -> Json:
    """Compile a compact authoring draft into `audio/categories/{stem}.json` and validate it."""
    from tum_mcp.course.content.exam_data import read_exam
    from tum_mcp.course.content.exercise_data import read_exercises
    from tum_mcp.course.media.audio_project import (
        CategoryScript,
        _check_script,
        _default_key,
        _parse_source_spec,
    )
    from tum_mcp.course.media.audio_project import audio as folder
    from tum_mcp.course.media.outline import _infer_audio_mode

    if draft_path.is_symlink() or not draft_path.is_file():
        raise CampusError(Code.ACTION_REQUIRED, "Pass a JSON compact draft file.")
    try:
        draft = CompactDraftInput.model_validate_json(draft_path.read_bytes())
    except ValidationError as error:
        raise CampusError(Code.INVALID_RESPONSE, f"Invalid compact audio draft: {error}") from None

    plan_record = _read(folder(root, "plan.json"), AudioPlan)
    planned = (
        next(
            (
                entry
                for entry in plan_record.categories.values()
                if entry.pending != "removed" and entry.stem == draft.stem
            ),
            None,
        )
        if plan_record
        else None
    )

    if planned is not None:
        parsed = [(u.kind, u.unit, u.set) for u in planned.units]
        resolved_mode: AudioMode = (
            draft.mode or planned.mode or _infer_audio_mode({k for k, _, _ in parsed})
        )
        resolved_key = draft.key or planned.key
        resolved_title = draft.title or planned.title
        series_payload = planned.series.model_dump(mode="json") if planned.series else None
    else:
        if not draft.sources:
            raise CampusError(
                Code.ACTION_REQUIRED,
                "Draft for an unplanned stem must list `sources` (or plan it first).",
            )
        parsed = [_parse_source_spec(raw) for raw in draft.sources]
        kind_list = [k for k, _, _ in parsed]
        resolved_mode = draft.mode or _infer_audio_mode(set(kind_list))
        if err := mode_source_error(resolved_mode, kind_list):
            raise CampusError(Code.INVALID_RESPONSE, err)
        resolved_key = _default_key(draft.stem, resolved_mode, set(kind_list), draft.key)
        resolved_title = draft.title or ""
        series_payload = None

    need_exam = any(k in {"concept", "pattern"} for k, _, _ in parsed)
    need_ex = any(k == "exercise" for k, _, _ in parsed)
    exam = read_exam(root) if need_exam else None
    exercises = read_exercises(root) if need_ex else None

    resolved_sources: list[tuple[str, str, str | None, str, Item]] = []
    items_map: dict[str, Item | None] = {}
    for kind, item_key, group in parsed:
        item = (
            read_unit_targeted(root, item_key)
            if kind == "unit"
            else find(None, exercises, exam, kind, item_key, group)
        )
        if item is None:
            label = f"{kind}:{group}/{item_key}" if group else f"{kind}:{item_key}"
            raise CampusError(Code.STALE_RESULT, f"'{label}' is not a prepared source.")
        target_id = (
            f"exercises/{group}/{item_key}"
            if kind == "exercise"
            else (f"study/{item_key}" if kind == "unit" else f"exam/{kind}s/{item_key}")
        )
        actual_hash = teaching_hash(item)
        bound_hash = draft.source_hashes.get(target_id)
        if bound_hash != actual_hash:
            raise CampusError(
                Code.STALE_RESULT,
                f"Draft source_hashes for '{target_id}' is missing or stale; re-run "
                "`tum-mcp audio-notes brief` so aliases match the current source.",
            )
        resolved_sources.append((kind, item_key, group, target_id, item))
        items_map[target_id] = item

    first_title = str(resolved_sources[0][4].title)
    item_lookup = {(s[0], s[2], s[1]): s[4] for s in resolved_sources}

    def _make_cover(kind: str, group: str | None, ukey: str, pk: str, ref: str) -> Json:
        item = item_lookup[(kind, group, ukey)]
        fp = part_fingerprint(item, pk, ref)
        if fp is None:
            raise CampusError(Code.INVALID_RESPONSE, f"Source '{ukey}' has no part '{pk} {ref}'.")
        out: Json = {
            "kind": kind,
            "unit": ukey,
            "locator": {"kind": pk, "ref": ref, "fingerprint": fp},
        }
        if group is not None:
            out["set"] = group
        return out

    all_walk_plans: list[WalkthroughBlockPlan] = []
    chapters_out: list[Json] = []
    for ch in draft.chapters:
        all_walk_plans.extend(ch.walkthrough_plan)
        covers_out: list[Json] = []
        seen_covers: set[tuple[str, str | None, str, str, str]] = set()
        for tok in ch.covers:
            for spec_tuple in _resolve_alias(tok, resolved_sources):
                if spec_tuple not in seen_covers:
                    seen_covers.add(spec_tuple)
                    covers_out.append(_make_cover(*spec_tuple))
        sentences_out: list[str] = []
        pauses_out: list[Json] = []
        pacing_out: list[Json] = []
        for idx, entry in enumerate(ch.sentences, 1):
            if isinstance(entry, str):
                sentences_out.append(entry)
            else:
                sentences_out.append(entry.say)
                if entry.pause is not None:
                    if isinstance(entry.pause, tuple):
                        p_kind, p_sec = entry.pause
                    else:
                        p_kind = str(entry.pause.get("kind", "equation"))
                        p_sec = float(entry.pause.get("seconds", 1.2))
                    pauses_out.append({"after": idx, "seconds": p_sec, "kind": p_kind})
                if entry.pace is not None:
                    pacing_out.append({"sentence": idx, "pace": entry.pace})
        ch_obj: Json = {
            "key": ch.key,
            "title": ch.title,
            "covers": covers_out,
            "sentences": sentences_out,
        }
        if pauses_out:
            ch_obj["pauses"] = pauses_out
        if pacing_out:
            ch_obj["pacing"] = pacing_out
        chapters_out.append(ch_obj)

    left_out: list[Json] = []
    for left_entry in draft.left_to_page:
        for spec_tuple in _resolve_alias(left_entry.cover, resolved_sources):
            cov = _make_cover(*spec_tuple)
            cov["reason"] = left_entry.reason
            left_out.append(cov)

    verified_walkthroughs = _validate_walkthrough_plans(all_walk_plans, resolved_sources)

    voice_file = _read(folder(root, "voice.json"), VoiceFile)
    profiles = voice_file.profiles if voice_file else {}
    selected_voice = draft.voice
    if selected_voice is None and planned is not None:
        if planned.voice_key is not None:
            selected_voice = planned.voice_key
        elif planned.voice is not None:
            selected_voice = next((vk for vk, vp in profiles.items() if vp == planned.voice), None)
    if selected_voice is None:
        selected_voice = next(iter(profiles), "narrator")

    units_out: list[Json] = [
        {"kind": kind, "unit": item_key, **({"set": group} if group else {})}
        for kind, item_key, group, _, _ in resolved_sources
    ]
    script_payload: Json = {
        "rules": CURRENT_AUDIO_RULES,
        "mode": resolved_mode,
        "key": resolved_key,
        "stem": draft.stem,
        "title": (resolved_title or first_title)[:150],
        "voice": selected_voice,
        "units": units_out,
        "chapters": chapters_out,
    }
    if left_out:
        script_payload["left_to_page"] = left_out
    if draft.concepts:
        script_payload["concepts"] = [c.model_dump(mode="json") for c in draft.concepts]
    if series_payload is not None:
        script_payload["series"] = series_payload

    try:
        validated_script = CategoryScript.model_validate(script_payload)
    except ValidationError as error:
        raise CampusError(Code.INVALID_RESPONSE, f"Compiled script invalid: {error}") from None

    out_path = folder(root, f"categories/{draft.stem}.json")
    out_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(script_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if verified_walkthroughs:
        wp_path = folder(root, f".build/{draft.stem}/walkthrough-plan.json")
        wp_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        private_write(
            wp_path,
            (
                json.dumps(
                    {"stem": draft.stem, "walkthroughs": verified_walkthroughs},
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n"
            ).encode(),
        )

    report = _check_script(
        validated_script,
        items_map,
        plan_record=plan_record,
        voice_profiles=profiles or None,
    )
    return {
        "compiled": f"audio/categories/{draft.stem}.json",
        "walkthrough_plans": len(verified_walkthroughs),
        **report,
    }
