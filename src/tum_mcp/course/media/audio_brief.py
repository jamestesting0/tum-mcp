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

from pydantic import Field, JsonValue, TypeAdapter, ValidationError, model_validator

from tum_mcp.course.content.exam import Concept, ExamContent, Pattern
from tum_mcp.course.content.exercises import Exercise
from tum_mcp.course.content.responses import (
    Check,
    ChoiceCheck,
    GraphCheck,
    NumericCheck,
    PlotCheck,
    SelfCheck,
    TableCheck,
    TextCheck,
)
from tum_mcp.course.content.study import (
    Block,
    CalloutBlock,
    CodeBlock,
    CodeRef,
    DefinitionBlock,
    DerivationBlock,
    DiagramBlock,
    ExampleBlock,
    FigureBlock,
    FilesBlock,
    FormulaBlock,
    GridBlock,
    PlotBlock,
    ProjectFile,
    SolvedLines,
    TableBlock,
    TextBlock,
    TreeBlock,
    UmlBlock,
    Unit,
    WalkStep,
    WalkthroughBlock,
    changed_lines,
    divergence,
    line_span,
    project_files,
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
    preview_statements,
    required_parts_for_mode,
    teaching_hash,
)
from tum_mcp.course.media.video_content import (
    Key,
    Sentence,
    Short,
    Stem,
    VoiceFile,
    canonical,
    sha256,
)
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


def _slice_lines(text: str, lines_spec: str | None, *, context: int = 0) -> list[str]:
    raw = text.splitlines()
    if not raw:
        return []
    if lines_spec:
        lo, hi = line_span(lines_spec)
        start = max(1, lo - context)
        end = min(len(raw), hi + context)
    else:
        start, end = 1, min(len(raw), 60)
    return [f"{n}: {raw[n - 1]}" for n in range(start, end + 1)]


def _code_prep_text(code: str) -> Json:
    lines = code.splitlines()
    non_empty = [line for line in lines if line.strip()]
    identifiers = sorted(
        {
            *_CODE_SNAKE_RE.findall(code),
            *(m for m in _CODE_CAMEL_RE.findall(code) if m.lower() != "macos"),
        }
    )[:12]
    operators = sorted(set(_CODE_OP_RE.findall(code)))[:12]
    out: Json = {"line_count": len(non_empty)}
    if identifiers:
        out["identifiers_to_translate"] = identifiers
    if operators:
        out["operators_to_verbalize"] = operators
    return out


def _project_files_block(block: FilesBlock, referenced_paths: set[str]) -> Json:
    kept: list[Json] = []
    omitted: list[str] = []
    for item in block.files:
        if not item.editable and item.path not in referenced_paths:
            omitted.append(item.path)
            continue
        entry: Json = {
            "path": item.path,
            "language": item.language,
            "editable": item.editable,
        }
        if item.solution is not None:
            ranges = changed_lines(item.code, item.solution)
            sol_lines = item.solution.splitlines()
            hunks: list[Json] = []
            changed_text_parts: list[str] = []
            for lo, hi in ranges:
                span_label = f"{lo}" if lo == hi else f"{lo}-{hi}"
                changed_text_parts.extend(sol_lines[lo - 1 : hi])
                hunks.append(
                    {
                        "solution_lines": span_label,
                        "solved_excerpt": _slice_lines(item.solution, span_label, context=1),
                    }
                )
            entry["changed_hunks"] = hunks
            if changed_text_parts:
                entry["code_prep"] = _code_prep_text("\n".join(changed_text_parts))
        else:
            entry["line_count"] = len(item.code.splitlines())
        kept.append(entry)
    out: Json = {"files": kept}
    if block.description:
        out["description"] = block.description
    if omitted:
        out["omitted_unreferenced_files"] = omitted
    return out


def _project_code_refs(
    refs: tuple[CodeRef | SolvedLines, ...],
    files_map: dict[str, ProjectFile],
    *,
    solved: bool,
) -> list[Json]:
    out: list[Json] = []
    for ref in refs:
        item = files_map.get(ref.path)
        source = (item.solution if solved else item.code) if item is not None else None
        entry: Json = {"path": ref.path}
        if ref.lines:
            entry["lines"] = ref.lines
        if source is not None:
            entry["solved_lines" if solved else "starter_lines"] = _slice_lines(source, ref.lines)
        if isinstance(ref, SolvedLines) and ref.walkthrough:
            entry["walkthrough"] = [{"lines": w.lines, "note": w.note} for w in ref.walkthrough]
        out.append(entry)
    return out


def _project_check(
    check: Check,
    *,
    step_key: str,
    files_map: dict[str, ProjectFile],
    equation_prep: list[Json],
) -> Json:
    cover = f"step:{step_key}"
    match check:
        case ChoiceCheck():
            return {
                "kind": "choice",
                "correct": check.correct,
                "options": [
                    {"key": o.key, "text": o.text, "feedback": o.feedback} for o in check.options
                ],
            }
        case NumericCheck():
            out: Json = {"kind": "numeric", "answer": check.answer, "feedback": check.feedback}
            if check.unit:
                out["unit"] = check.unit
            return out
        case TextCheck():
            out = {
                "kind": "text",
                "format": check.format,
                "answer": check.answer,
                "feedback": check.feedback,
            }
            if check.language:
                out["language"] = check.language
            return out
        case TableCheck():
            return {
                "kind": "table",
                "caption": check.caption,
                "columns": list(check.columns),
                "rows": [
                    {
                        "label": row.label,
                        "cells": [
                            c.text
                            if c.kind == "given"
                            else (f"{c.answer} {c.unit}" if getattr(c, "unit", None) else c.answer)
                            for c in row.cells
                        ],
                    }
                    for row in check.rows
                ],
            }
        case GraphCheck():
            return {
                "kind": "graph",
                "mode": check.mode,
                "answers": [list(a) for a in check.answers],
                "feedback": check.feedback,
                "graph": _project_block(
                    0,
                    check.graph,
                    equation_prep=equation_prep,
                    alias=f"{cover}/graph",
                    ref=f"{cover}/graph",
                    cover_with=cover,
                ),
            }
        case PlotCheck():
            return {
                "kind": "plot",
                "x_values": list(check.x_values),
                "answer": list(check.answer),
                "tolerance": check.tolerance,
                "feedback": check.feedback,
                "plot": _project_block(
                    0,
                    check.plot,
                    equation_prep=equation_prep,
                    alias=f"{cover}/plot",
                    ref=f"{cover}/plot",
                    cover_with=cover,
                ),
            }
        case SelfCheck():
            out = {
                "kind": "self_check",
                "format": check.format,
                "rubric": list(check.rubric),
            }
            if check.language:
                out["language"] = check.language
            if check.file:
                out["file"] = check.file
            if check.starter_code:
                out["starter_code"] = check.starter_code
            if check.solution_code:
                out["solution_code"] = _project_code_refs(
                    check.solution_code, files_map, solved=True
                )
            if isinstance(check.model_answer, str):
                out["model_answer"] = check.model_answer
                out["code_prep"] = _code_prep_text(check.model_answer)
            elif isinstance(check.model_answer, tuple):
                out["model_answer"] = [
                    _project_block(
                        j,
                        blk,
                        equation_prep=equation_prep,
                        alias=f"{cover}/model_answer[{j}]",
                        ref=f"{cover}/model_answer[{j}]",
                        cover_with=cover,
                    )
                    for j, blk in enumerate(check.model_answer)
                ]
            return out


def _project_block(
    index: int,
    block: Block,
    *,
    equation_prep: list[Json],
    alias: str | None = None,
    ref: str | None = None,
    cover_with: str | None = None,
    referenced_files: set[str] | None = None,
) -> Json:
    block_alias = alias if alias is not None else f"b{index}"
    block_ref = ref if ref is not None else f"blocks[{index}]"
    header: Json = {
        "id": block_alias,
        "ref": block_ref,
        "kind": block.kind,
    }
    if cover_with is not None:
        header["cover_with"] = cover_with
    if getattr(block, "key", None):
        header["key"] = block.key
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
                    "id": block_alias,
                    **({"cover_with": cover_with} if cover_with else {}),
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
                    "id": block_alias,
                    **({"cover_with": cover_with} if cover_with else {}),
                    "title": block.title or f"Derivation {block_alias}",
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
            if referenced_files is not None:
                header.update(_project_files_block(block, referenced_files))
            else:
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


def _preview_block(index: int, block: Block, *, exercise: bool) -> Json:
    """Expose the setup by construction. Even statement files can contain solved code."""
    alias, field = ("s", "statement") if exercise else ("b", "blocks")
    out: Json = {
        "id": f"{alias}{index}",
        "ref": f"{field}[{index}]",
        **block.model_dump(
            mode="json",
            exclude_none=True,
            include={
                "kind",
                "key",
                "title",
                "paragraphs",
                "points",
                "term",
                "statement",
                "conditions",
                "plain",
                "description",
                "caption",
                "alt",
                "given",
                "text",
                "situation",
                "columns",
                "label",
                "insight",
            },
        ),
    }
    if isinstance(block, FilesBlock):
        out["files"] = [
            dict(path=f.path, language=f.language, editable=f.editable) for f in block.files
        ]
    elif isinstance(block, CodeBlock):
        out["language"] = block.language
        if not exercise:
            out["explanation"] = block.explanation
    elif isinstance(block, DiagramBlock):
        # A listener can locate a landmark on the sheet without hearing the worked trace.
        out["node_labels"] = [node.label for node in block.nodes]
    elif isinstance(block, ExampleBlock) and not exercise:
        out["steps"] = list(block.steps)
        out["result"] = block.result
    elif isinstance(block, TableBlock):
        # A table may be the only place a lesson defines a term or a task gives its inputs.
        out["rows"] = [list(row) for row in block.rows]
    elif isinstance(block, FormulaBlock):
        out["roles"] = [s.meaning for s in block.symbols]
        # A plain caption can name a formula without explaining the relationship.
        out["latex"] = block.latex
    elif isinstance(block, DerivationBlock):
        out["reasons"] = [line.reason for g in block.groups for line in g.lines if line.reason]
    elif isinstance(block, TextBlock) and block.steps:
        out["steps"] = list(block.steps)
    elif isinstance(block, WalkthroughBlock):
        out["setup"] = getattr(block.stage, "description", None)
        out["contrast"] = block.contrast
        if not exercise:
            # The reason for a change may only appear in the step, even with no stage.
            out["steps"] = [{"action": step.action, "why": step.why} for step in block.steps]
    return out


def _example_statements(exam: ExamContent | None) -> dict[str, tuple[Block, ...]]:
    if exam is None:
        return {}
    return {key: q.statement for key, (_, _, q) in exam.past_questions().items()}


def _draft_hash(item: Item, statements: dict[str, tuple[Block, ...]]) -> str:
    """Bind the additional givens used for drafting without changing existing media receipts."""
    digest = teaching_hash(item)
    if isinstance(item, Pattern):
        linked = {
            ex.question: [
                block.model_dump(mode="json", exclude_none=True)
                for block in statements[ex.question]
            ]
            for ex in item.examples
            if ex.question and statements.get(ex.question)
        }
        if linked:
            return sha256(canonical([digest, linked]))
    return digest


def _exam_teaching_data(
    item: Concept | Pattern, statements: dict[str, tuple[Block, ...]] | None = None
) -> Json:
    """Keep the worked examples and their givens, excluding drills and raw artwork."""
    data = item.model_dump(
        mode="json",
        exclude={"sources", "drill", "passages", "exercises", "on_map", "units"},
        exclude_none=True,
    )
    if statements:
        for example in data.get("examples", []):
            if key := example.get("question"):
                example["statement"] = [
                    block.model_dump(mode="json", exclude_none=True)
                    for block in statements.get(key, ())
                ]

    def compact(value: JsonValue) -> None:
        if isinstance(value, dict):
            # Sourced blocks also occur inside worked answers and self-checks.
            if "kind" in value and "sources" in value:
                value.pop("sources")
                value.pop("pages", None)
            if value.get("kind") == "figure":
                value.pop("svg", None)
                value.pop("image", None)
            for child in value.values():
                compact(child)
        elif isinstance(value, list):
            for child in value:
                compact(child)

    compact(data)
    return data


def _project_source(
    kind: str,
    item_key: str,
    group: str | None,
    item: Item,
    mode: AudioMode,
    assigned_pairs: set[tuple[str, str]] | None,
    equation_prep: list[Json],
    statements: dict[str, tuple[Block, ...]] | None = None,
) -> Json:
    target_id = (
        f"exercises/{group}/{item_key}"
        if kind == "exercise"
        else (f"study/{item_key}" if kind == "unit" else f"exam/{kind}s/{item_key}")
    )
    if mode == "preview" and isinstance(item, (Unit, Exercise)):
        preview: Json = {
            "target": target_id,
            "kind": kind,
            "unit": item.key,
            "title": item.title,
            "source_hash": teaching_hash(item),
        }
        if isinstance(item, Unit):
            preview.update(
                summary=item.summary,
                objectives=[
                    {"id": f"o{i}", "ref": o.key, "text": o.text}
                    for i, o in enumerate(item.objectives, 1)
                ],
                blocks=[
                    _preview_block(i, block, exercise=False) for i, block in enumerate(item.blocks)
                ],
                teaching_order_note=(
                    "Prepare each objective (o1 etc.) with a concrete idea. Use the blocks as "
                    "context. Show why the surprising step happens and what stays fixed. "
                    "Explain what a formula changes in the example instead of reciting it. "
                    "End with something specific to notice in the reading."
                ),
            )
        else:
            preview.update(
                set=group,
                label=item.label,
                parts=list(item.parts),
                part_blocks=dict(item.part_blocks),
                statement=[
                    _preview_block(i, block, exercise=True) for i, block in preview_statements(item)
                ],
                prerequisites=[{"unit": p.unit, "block": p.block} for p in item.prerequisites],
                teaching_order_note=(
                    "Use the statement IDs shown, which may skip printed hints. Explain what "
                    "is given, what to produce and how the parts connect. Link the needed "
                    "prerequisite to a first setup on paper. Leave every assessed decision, "
                    "worked step, hint and answer for the learner."
                ),
            )
        return preview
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
                "data": _exam_teaching_data(item),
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
                "source_hash": _draft_hash(item, statements or {}),
                "data": _exam_teaching_data(item, statements),
            }
        case Exercise():
            files_map = project_files(item.statement)
            referenced_paths: set[str] = set()
            for st in item.steps:
                for cref in st.code:
                    referenced_paths.add(cref.path)
                if isinstance(st.check, SelfCheck):
                    if st.check.file:
                        referenced_paths.add(st.check.file)
                    for sref in st.check.solution_code:
                        referenced_paths.add(sref.path)
            for ans in item.solution.answers:
                for cref in ans.code:
                    referenced_paths.add(cref.path)

            statement_out = [
                _project_block(
                    i,
                    s,
                    equation_prep=equation_prep,
                    alias=f"s{i}",
                    ref=f"statement[{i}]",
                    referenced_files=referenced_paths,
                )
                for i, s in enumerate(item.statement)
            ]
            steps_out: list[Json] = []
            for st in item.steps:
                cover = f"step:{st.key}"
                step_obj: Json = {
                    "id": cover,
                    "ref": st.key,
                    "purpose": st.purpose,
                    "prompt": st.prompt,
                }
                if st.part:
                    step_obj["part"] = st.part
                if st.hints:
                    step_obj["hints"] = list(st.hints)
                if st.blocks:
                    step_obj["blocks"] = [
                        _project_block(
                            j,
                            blk,
                            equation_prep=equation_prep,
                            alias=f"{cover}/blocks[{j}]",
                            ref=f"{cover}/blocks[{j}]",
                            cover_with=cover,
                        )
                        for j, blk in enumerate(st.blocks)
                    ]
                if st.code:
                    step_obj["code"] = _project_code_refs(st.code, files_map, solved=False)
                if st.check is not None:
                    step_obj["check"] = _project_check(
                        st.check,
                        step_key=st.key,
                        files_map=files_map,
                        equation_prep=equation_prep,
                    )
                if isinstance(st.explanation, str):
                    if st.explanation:
                        step_obj["explanation"] = st.explanation
                elif st.explanation:
                    step_obj["explanation"] = [
                        _project_block(
                            j,
                            blk,
                            equation_prep=equation_prep,
                            alias=f"{cover}/explanation[{j}]",
                            ref=f"{cover}/explanation[{j}]",
                            cover_with=cover,
                        )
                        for j, blk in enumerate(st.explanation)
                    ]
                steps_out.append(step_obj)

            answers_out: list[Json] = []
            for i, ans in enumerate(item.solution.answers):
                cover = f"a{i}"
                ans_obj: Json = {"id": cover, "ref": f"answers[{i}]"}
                if ans.label:
                    ans_obj["label"] = ans.label
                if ans.blocks:
                    ans_obj["blocks"] = [
                        _project_block(
                            j,
                            blk,
                            equation_prep=equation_prep,
                            alias=f"{cover}/blocks[{j}]",
                            ref=f"{cover}/blocks[{j}]",
                            cover_with=cover,
                        )
                        for j, blk in enumerate(ans.blocks)
                    ]
                if ans.code:
                    ans_obj["code"] = _project_code_refs(ans.code, files_map, solved=True)
                answers_out.append(ans_obj)

            out: Json = {
                "target": target_id,
                "kind": "exercise",
                "set": group,
                "unit": item.key,
                "label": item.label,
                "title": item.title,
                "source_hash": teaching_hash(item),
                "objectives": list(item.objectives),
                "statement": statement_out,
                "steps": steps_out,
                "answers": answers_out,
                "teaching_order_note": (
                    "Walkthrough audio coaches a screen-free walking listener through solving "
                    "an unseen exercise sheet (follow references/walkthrough-design.md): "
                    "(1) orient the concrete problem object as a vivid mental picture FIRST "
                    "(hub-and-chain graph shape, plain-English game rule, or 3-file project map "
                    "— never a flat edge list, 2x2 matrix grid, raw filename, or line number); "
                    "(2) for each part, state what it asks, restate active givens/state before "
                    "reusing them, give a short 1.8-2.5s predict pause before 1-2 pivotal moves, "
                    "explain WHY each move or failure happens (never skip domino links or read "
                    "an answer key), group symmetric cases into shared pattern + exception, make "
                    "parentheses/units/subscripts unmistakable by ear, and report answers by role "
                    "(never raw 5-tuples); (3) answer every sub-question posed and close with a "
                    "transferable method-and-trap recap. Cover only top-level aliases (`s0`, "
                    "`step:<key>`, `a0`) in `chapter.covers`."
                ),
            }
            if item.parts:
                out["parts"] = list(item.parts)
            if item.part_blocks:
                out["part_blocks"] = dict(item.part_blocks)
            if item.prerequisites:
                out["prerequisites"] = [
                    {
                        "unit": p.unit,
                        **({"block": p.block} if p.block else {}),
                        "explanation": p.explanation,
                    }
                    for p in item.prerequisites
                ]
            return out


def _unplanned_settings(
    root: Path, stem: str | None, mode: AudioMode | None, kinds: list[str]
) -> tuple[AudioMode, str | None]:
    """Keep the mode and voice of an existing script when repairing narration."""
    from tum_mcp.course.media.audio_project import CategoryScript
    from tum_mcp.course.media.audio_project import audio as folder
    from tum_mcp.course.media.outline import _infer_audio_mode

    previous = None
    if stem is not None:
        try:
            TypeAdapter(Stem).validate_python(stem)
        except ValidationError:
            raise CampusError(Code.INVALID_RESPONSE, "Invalid audio stem.") from None
        previous = _read(folder(root, f"categories/{stem}.json"), CategoryScript)
    resolved = mode or (previous.mode if previous else None) or _infer_audio_mode(set(kinds))
    if previous and previous.mode != resolved and "preview" in (previous.mode, resolved):
        raise CampusError(
            Code.WORKSPACE_CONFLICT,
            f"Use a distinct stem to keep the existing audio for '{stem}'.",
        )
    if err := mode_source_error(resolved, kinds):
        raise CampusError(Code.INVALID_RESPONSE, err)
    return resolved, previous.voice if previous and previous.mode == resolved else None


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
        if mode and planned.mode and mode != planned.mode:
            raise CampusError(
                Code.WORKSPACE_CONFLICT, f"Planned stem '{stem}' has mode '{planned.mode}'."
            )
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
        resolved_mode, _ = _unplanned_settings(root, stem, mode, kind_list)

    # Load ONLY the needed workspace(s); for Study units, read each unit file directly so
    # sealed sibling unit files are never touched.
    need_exam = any(k in {"concept", "pattern"} for k, _, _ in parsed)
    need_ex = any(k == "exercise" for k, _, _ in parsed)
    exam = read_exam(root) if need_exam else None
    exercises = read_exercises(root) if need_ex else None

    projected_sources: list[Json] = []
    statements = _example_statements(exam)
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
        projected_sources.append(
            _project_source(
                kind,
                item_key,
                group,
                item,
                resolved_mode,
                assigned_by_target.get(target_id),
                equation_prep,
                statements,
            )
        )
        source_hashes[target_id] = str(projected_sources[-1]["source_hash"])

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
    sentences: tuple[Sentence | DraftSentenceWithPause, ...] = Field(
        min_length=1,
        max_length=300,
        description=(
            "Each entry is one speech segment. Aim for 10–24 words per entry, including "
            "all sentences in a single string. Keep an inline pause on the last entry "
            "of the thought it follows."
        ),
    )
    walkthrough_plan: tuple[WalkthroughBlockPlan, ...] = Field(default=(), max_length=20)


class DraftLeftToPage(Frozen):
    cover: Annotated[str, Field(min_length=2, max_length=160)]
    reason: Annotated[str, Field(min_length=10, max_length=300)]


class CompactDraftInput(Frozen):
    """Use the source hashes and coverage aliases from your own brief when compiling this draft."""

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


_EX_STEP_SUBBLOCK_RE = re.compile(r"^step:([^/]+)/(blocks|explanation|model_answer)\[(\d+)\]$")
_EX_ANS_SUBBLOCK_RE = re.compile(r"^a(\d+)/blocks\[(\d+)\]$")


def _resolve_walkthrough_block(
    token: str,
    resolved_sources: list[tuple[str, str, str | None, str, Item]],
) -> tuple[str, str, WalkthroughBlock]:
    """Resolve one WalkthroughBlock reference from a Study unit (`b18`) or an Exercise
    (`s0`, `step:<key>/explanation[0]`, `step:<key>/blocks[0]`, `step:<key>/model_answer[0]`,
    `a0/blocks[0]`, with optional `<unit_key>:` prefix)."""
    body = token.strip()
    explicit_unit: str | None = None
    if ":" in body and not body.startswith("step:"):
        prefix, _, rest = body.partition(":")
        if any(s[1] == prefix or s[3] == prefix for s in resolved_sources):
            explicit_unit, body = prefix, rest
    candidates = (
        [s for s in resolved_sources if s[1] == explicit_unit or s[3] == explicit_unit]
        if explicit_unit
        else resolved_sources
    )

    if m := _EX_STEP_SUBBLOCK_RE.fullmatch(body):
        step_key, container, idx_s = m[1], m[2], int(m[3])
        for kind, ukey, _, _, item in candidates:
            if kind != "exercise" or not isinstance(item, Exercise):
                continue
            step = next((st for st in item.steps if st.key == step_key), None)
            if step is None:
                continue
            blocks: tuple[Block, ...] = ()
            if container == "blocks":
                blocks = step.blocks
            elif container == "explanation" and isinstance(step.explanation, tuple):
                blocks = step.explanation
            elif (
                container == "model_answer"
                and isinstance(step.check, SelfCheck)
                and isinstance(step.check.model_answer, tuple)
            ):
                blocks = step.check.model_answer
            if 0 <= idx_s < len(blocks) and isinstance(blocks[idx_s], WalkthroughBlock):
                return ukey, body, blocks[idx_s]
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"walkthrough_plan '{token}' is not a WalkthroughBlock.",
            )
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"walkthrough_plan '{token}' names an unknown exercise step.",
        )

    if m := _EX_ANS_SUBBLOCK_RE.fullmatch(body):
        ans_i, blk_i = int(m[1]), int(m[2])
        ex_matches = [s for s in candidates if s[0] == "exercise" and isinstance(s[4], Exercise)]
        if len(ex_matches) != 1:
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"walkthrough_plan '{token}' is ambiguous across exercises; prefix with KEY:ALIAS.",
            )
        _, ukey, _, _, ex_item = ex_matches[0]
        assert isinstance(ex_item, Exercise)  # noqa: S101
        if 0 <= ans_i < len(ex_item.solution.answers):
            ans_blocks = ex_item.solution.answers[ans_i].blocks
            if 0 <= blk_i < len(ans_blocks) and isinstance(ans_blocks[blk_i], WalkthroughBlock):
                return ukey, body, ans_blocks[blk_i]
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"walkthrough_plan '{token}' is not a WalkthroughBlock.",
        )

    if m := _STMT_RE.fullmatch(body):
        stmt_i = int(m[1])
        ex_matches = [s for s in candidates if s[0] == "exercise" and isinstance(s[4], Exercise)]
        if len(ex_matches) != 1:
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"walkthrough_plan '{token}' is ambiguous across exercises; prefix with KEY:ALIAS.",
            )
        _, ukey, _, _, ex_item = ex_matches[0]
        assert isinstance(ex_item, Exercise)  # noqa: S101
        if 0 <= stmt_i < len(ex_item.statement) and isinstance(
            ex_item.statement[stmt_i], WalkthroughBlock
        ):
            return ukey, f"statement[{stmt_i}]", ex_item.statement[stmt_i]
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"walkthrough_plan '{token}' is not a WalkthroughBlock.",
        )

    resolved = _resolve_alias(token, resolved_sources)
    if len(resolved) != 1 or resolved[0][0] != "unit" or resolved[0][3] != "block":
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"walkthrough_plan '{token}' must reference one WalkthroughBlock "
            "(e.g. b18 or step:<key>/explanation[0]).",
        )
    unit_key, ref = resolved[0][2], resolved[0][4]
    unit = next(s[4] for s in resolved_sources if s[0] == "unit" and s[1] == unit_key)
    assert isinstance(unit, Unit)  # noqa: S101
    idx = int(ref.removeprefix("blocks[").removesuffix("]"))
    if not (0 <= idx < len(unit.blocks)) or not isinstance(unit.blocks[idx], WalkthroughBlock):
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"walkthrough_plan '{token}' ({ref}) is not a WalkthroughBlock.",
        )
    return unit_key, ref, unit.blocks[idx]


def _validate_walkthrough_plans(
    plans: list[WalkthroughBlockPlan],
    resolved_sources: list[tuple[str, str, str | None, str, Item]],
) -> list[Json]:
    """Ensure walkthrough step plans cover every step without hiding variant divergence."""
    verified: list[Json] = []
    for plan in plans:
        unit_key, ref, block = _resolve_walkthrough_block(plan.block, resolved_sources)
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

    selected_voice = draft.voice
    if planned is not None:
        if planned.mode and draft.mode and planned.mode != draft.mode:
            raise CampusError(
                Code.WORKSPACE_CONFLICT,
                f"Planned stem '{draft.stem}' has mode '{planned.mode}'. Use a distinct stem.",
            )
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
        resolved_mode, previous_voice = _unplanned_settings(root, draft.stem, draft.mode, kind_list)
        selected_voice = selected_voice or previous_voice
        resolved_key = _default_key(draft.stem, resolved_mode, set(kind_list), draft.key)
        resolved_title = draft.title or ""
        series_payload = None

    need_exam = any(k in {"concept", "pattern"} for k, _, _ in parsed)
    need_ex = any(k == "exercise" for k, _, _ in parsed)
    exam = read_exam(root) if need_exam else None
    exercises = read_exercises(root) if need_ex else None

    resolved_sources: list[tuple[str, str, str | None, str, Item]] = []
    statements = _example_statements(exam)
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
        actual_hash = _draft_hash(item, statements)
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

    if resolved_mode == "preview" and all_walk_plans:
        raise CampusError(Code.INVALID_RESPONSE, "A preview cannot include a walkthrough plan.")
    verified_walkthroughs = _validate_walkthrough_plans(all_walk_plans, resolved_sources)

    voice_file = _read(folder(root, "voice.json"), VoiceFile)
    profiles = voice_file.profiles if voice_file else {}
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
