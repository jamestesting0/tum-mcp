"""The thread packet: what an Ask agent turn needs to know about the active context.

Built on the server from the anchor or media reference the page sends, never from page text:
for reading views the agent sees the authored source (with its LaTeX), the file and JSON
location to edit, cited sources and course links; for Audio Notes and Video Notes it sees the
playback timestamp, active chapter, spoken transcript/caption window, active video on-screen
notes (when the published storyboard matches), and the underlying authored course item.
"""

import html
import json
import re
from bisect import bisect_right
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from tum_mcp.course.app.comment_models import (
    Anchor,
    ExamAnchor,
    ExerciseAnchor,
    ExploreAnchor,
    LectureAnchor,
)
from tum_mcp.course.app.comments import keyed
from tum_mcp.course.content.store import read_document
from tum_mcp.course.project.models import Digest, Key
from tum_mcp.course.project.paths import APP
from tum_mcp.course.project.store import confined, digest, load_state, read_bytes
from tum_mcp.errors import CampusError, Code


class Overview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view: Literal["overview"]
    unit_key: Key
    unit_revision: Digest
    quote: str = ""


AnyAnchor = Overview | Anchor | ExploreAnchor | ExerciseAnchor | ExamAnchor | LectureAnchor
ANCHOR: TypeAdapter[AnyAnchor] = TypeAdapter(AnyAnchor)
LIMIT = 8 * 1024
SOURCE_LIMIT = 3000
MEDIA_SOURCE_LIMIT = 1800
MEDIA_SCREEN_LIMIT = 900
Short = Annotated[str, Field(max_length=200)]
_BLOCK_REF = re.compile(r"blocks\[(\d+)\]")
_ANSWER_REF = re.compile(r"answers\[(\d+)\]")
_VTT_TIME = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})"
)
_VTT_TAG = re.compile(r"<[^>]+>")


class MediaContext(BaseModel):
    """Live Audio Note or Video Note playback state reported by the page."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["audio", "video"]
    stem: Annotated[str, Field(pattern=r"^[0-9a-z][0-9a-z_.-]{0,120}$")]
    time_s: float = Field(ge=0.0, le=86400.0, allow_inf_nan=False)
    paused: bool = True
    sentence_index: int | None = Field(default=None, ge=0, le=100000)
    revision: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")


class View(BaseModel):
    """What the page shows around the selection, as the client reports it."""

    model_config = ConfigDict(extra="forbid")
    route: Short = ""
    step: Short = ""
    chosen: Short = ""
    correct: bool | None = None
    face: Short = ""
    content_revision: Digest | None = None
    paper: Short = ""
    question: Short = ""
    part: int | None = Field(default=None, ge=0, le=199)
    file: Short = ""
    first: int | None = Field(default=None, ge=1, le=50001)
    last: int | None = Field(default=None, ge=1, le=50001)
    draft: Annotated[str, Field(max_length=1000)] = ""


def _clock(seconds: float) -> str:
    whole = max(0, int(seconds))
    hours, rem = divmod(whole, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _active_index(starts: list[float], time_s: float) -> int | None:
    """Last item starting at or before `time_s` (so pausing inside a pause anchors to what was
    just spoken rather than the upcoming line); clamps to 0 when `time_s` precedes the first."""
    if not starts:
        return None
    pos = bisect_right(starts, time_s) - 1
    return max(0, pos)


def _format_window(
    items: list[tuple[float, str]],
    active: int | None,
    *,
    before: int = 5,
    after: int = 2,
) -> list[str]:
    if not items or active is None:
        return []
    lo = max(0, active - before)
    hi = min(len(items), active + after + 1)
    lines: list[str] = []
    for index in range(lo, hi):
        start, text = items[index]
        clean = " ".join(text.split())
        marker = ">>>" if index == active else "   "
        lines.append(f"{marker} [{_clock(start)}] {clean}")
    return lines


def _parse_vtt(text: str) -> list[tuple[float, str]]:
    """Parse timed caption cues from WebVTT as a fallback when beat cues are absent."""
    cues: list[tuple[float, str]] = []
    blocks = re.split(r"\r?\n\r?\n+", text.strip())
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines or lines[0].upper().startswith(("WEBVTT", "NOTE", "STYLE")):
            continue
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None:
            continue
        match = _VTT_TIME.search(lines[timing_index])
        if not match:
            continue
        hours = int(match.group(1) or 0)
        minutes = int(match.group(2))
        seconds = int(match.group(3))
        millis = int(match.group(4))
        start = hours * 3600 + minutes * 60 + seconds + millis / 1000.0
        body = " ".join(lines[timing_index + 1 :])
        body = html.unescape(_VTT_TAG.sub("", body)).strip()
        if body:
            cues.append((start, body))
    return cues


def _json(value: object, limit: int = SOURCE_LIMIT) -> str:
    text = json.dumps(value, ensure_ascii=False, indent=1)
    return text if len(text) <= limit else text[:limit] + "\n… (truncated; read the file)"


def _file(root: Path, name: str) -> dict:
    try:
        body = read_bytes(confined(root, name))
    except (CampusError, OSError):
        return {}
    return json.loads(body) if body else {}


def _related(root: Path, ref: str) -> list[str]:
    """Up to six course links around the passage; a course without links has none."""
    from tum_mcp.course.relations.query import context

    try:
        packet = context(root, item=ref, limit=7, max_bytes=8000)
    except CampusError:
        return []
    relations = {
        path["target"]: path["steps"][-1]["relation"]
        for path in packet.get("paths", [])
        if path.get("steps")
    }
    return [
        f"{item.get('title') or item['id']} ({item['id']}, {relations[item['id']]})"
        for item in packet.get("items", [])
        if item["id"] in relations
    ][:6]


def anchor_file(anchor: AnyAnchor) -> str:
    """The authored file an anchor points into."""
    match anchor:
        case ExerciseAnchor():
            return f"{APP}/exercises/{anchor.set_key}/{anchor.exercise_key}.json"
        case ExamAnchor():
            kind, _, key = anchor.item_key.partition(":")
            folder = {"concept": "concepts", "pattern": "patterns", "mock": "mocks"}.get(kind)
            return f"{APP}/exam/{folder}/{key}.json" if folder else f"{APP}/exam/exam.json"
        case LectureAnchor():
            return f"{APP}/lectures/lectures/{anchor.lecture_key}.json"
        case _:
            return f"{APP}/study/units/{anchor.unit_key}.json"


def _require(condition: object) -> None:
    if not condition:
        raise CampusError(
            Code.STALE_RESULT,
            "This material changed. Select it again or remove the attachment to send without it.",
        )


def _member(items: list, key: str | None) -> dict:
    match = next((item for item in items if item.get("key") == key), None)
    _require(match)
    return match or {}


def _attempt(item: dict) -> dict:
    """Only givens and visible choices. Never include a solution through a nested check."""
    result = {
        key: item[key]
        for key in (
            "key",
            "number",
            "title",
            "prompt",
            "front",
            "printed_options",
            "parts",
            "multiple",
        )
        if key in item
    }
    check = item.get("check") or {}
    for key in ("graph", "mode", "plot", "x_values", "unit", "columns", "caption"):
        if key in check:
            result[key] = check[key]
    if check.get("kind") == "table":
        result["rows"] = [
            {"label": row["label"], "cells": [cell.get("text") for cell in row["cells"]]}
            for row in check["rows"]
        ]
    options = item.get("options") or check.get("options")
    if options:
        result["options"] = [option["text"] for option in options]
    for key in ("statement", "blocks"):
        if key in item:
            result[key] = [
                {
                    **block,
                    "files": [
                        {k: v for k, v in file.items() if k not in {"solution", "changed"}}
                        for file in block["files"]
                    ],
                }
                if block.get("files")
                else block
                for block in item[key]
            ]
    return result


def _indexed(items: list, index: str):
    _require(index.isdecimal() and int(index) < len(items))
    return items[int(index)]


def _step_context(step: dict, field: str) -> dict:
    result = _attempt(step)
    kind, _, index = field.partition(":")
    if kind == "hint":
        result["hint"] = _indexed(step["hints"], index)
    elif kind == "block":
        _indexed(step["blocks"], index)
    elif field == "feedback":
        result["explanation"] = step["explanation"]
    else:
        _require(field in {"prompt", "graph"})
    return result


def _paper_question(paper: dict, key: str, view: View, field: str) -> dict:
    question = _member(paper["questions"], key)
    _require(question.get("statement"))
    result = _attempt(question)
    if view.part is not None:
        _require(view.part < len(question.get("parts", [])))
        result["parts"] = {str(view.part + 1): question["parts"][view.part]}
        if question.get("part_checks"):
            result.update(_attempt({"check": question["part_checks"][view.part]}))
    if context := question.get("context"):
        shared = _member(paper.get("contexts", []), context)
        result["shared inputs"] = _attempt(shared)["blocks"]
    if field.startswith(key + ":"):
        field = field[len(key) + 1 :]
    if field.startswith("statement:"):
        index = field.removeprefix("statement:")
        _require(
            index.isdecimal()
            and int(index) < len(result["statement"]) + len(result.get("shared inputs", []))
        )
    elif field == "solution":
        answers = question["solution"]["answers"]
        result["solution"] = answers if view.part is None else answers[view.part]
    else:
        step, _, name = field.partition(":")
        selected = _member(question["guidance"]["steps"], step)
        result["step"] = _step_context(selected, name)
    return result


def _pattern_task(root: Path, pattern: dict, field: str) -> dict:
    if field.startswith(("drill:", "practice:drill:")):
        name = field.removeprefix("practice:").removeprefix("drill:")
        key, _, index = name.partition(":")
        drill = _member(pattern["drill"], key)
        result = _attempt(drill)
        if index:
            result["step"] = _attempt(_indexed(drill["guide"], index))
        return result
    if field.startswith(("example:", "practice:")):
        _, number, *step = field.split(":")
        _require(len(step) <= 1)
        example = _indexed(pattern["examples"], number)
        if key := example.get("question"):
            exam = _file(root, f"{APP}/exam/exam.json")
            papers = [
                v
                for s in exam["sittings"]
                for v in s["variants"]
                if any(q["key"] == key for q in v["questions"])
            ]
            _require(len(papers) == 1)
            result = _paper_question(papers[0], key, View(), "statement:0")
        else:
            result = _attempt(example)
        if step:
            result["step"] = _attempt(_indexed(example["steps"], step[0]))
        return result
    if field.startswith(("step:", "pitfall:")):
        kind, index = field.split(":")
        return _indexed(pattern["workflow" if kind == "step" else "pitfalls"], index)
    _require(field in {"summary", "marking", "cues", "variations"} and pattern.get(field))
    return {field: pattern[field]}


def _exam_target(root: Path, anchor: ExamAnchor, view: View, source: dict) -> dict:
    from tum_mcp.course.content.exam import (
        Concept,
        Mock,
        Pattern,
        Variant,
        concept_revision,
        mock_revision,
        pattern_revision,
        variant_revision,
    )

    kind, key = anchor.item_key.split(":")
    field = anchor.field
    if kind == "question":
        matches = [v for s in source["sittings"] for v in s["variants"] if v["key"] == view.paper]
        _require(len(matches) == 1 and key == view.question)
        paper = matches[0]
        _require(variant_revision(Variant.model_validate(paper)) == anchor.item_revision)
        return _paper_question(paper, key, view, field)
    _require(source["key"] == key)
    if kind == "mock":
        _require(
            view.paper == key and mock_revision(Mock.model_validate(source)) == anchor.item_revision
        )
        return _paper_question(source, view.question, view, field)
    if kind == "pattern":
        _require(pattern_revision(Pattern.model_validate(source)) == anchor.item_revision)
        return _pattern_task(root, source, field)
    concept = Concept.model_validate(source)
    _require(concept_revision(concept) == anchor.item_revision)
    if view.content_revision:
        _require(digest(concept.model_dump_json().encode()) == view.content_revision)
    if field.startswith("detail:"):
        return {
            "line": source["line"],
            "detail": _indexed(source["details"], field.removeprefix("detail:")),
        }
    _require(field in {"line", "trigger", "pitfall"} and source.get(field))
    return source


def resolve_target(root: Path, anchor: AnyAnchor, view: View) -> tuple[list[str], str]:
    """Resolve the typed owner before creating a thread, even on a deduplicated turn."""
    try:
        return _place(root, anchor, view)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise CampusError(
            Code.STALE_RESULT, "This material changed. Select it again or remove the attachment."
        ) from exc


def _place(root: Path, anchor: AnyAnchor, view: View | None = None) -> tuple[list[str], str]:
    name = anchor_file(anchor)
    match anchor:
        case ExerciseAnchor():
            exercise = _file(root, name)
            step = keyed(exercise.get("steps", []), anchor.step_key) if anchor.step_key else None
            if view:
                from tum_mcp.course.content.exercises import Exercise, exercise_revision

                _require(
                    exercise.get("key") == anchor.exercise_key
                    and exercise_revision(Exercise.model_validate(exercise))
                    == anchor.exercise_revision
                )
                if anchor.step_key:
                    step = _member(exercise["steps"], anchor.step_key)
                    step = _step_context(step, anchor.field)
                elif anchor.field.startswith("solution:"):
                    step = _indexed(
                        exercise["solution"]["answers"], anchor.field.removeprefix("solution:")
                    )
                elif anchor.field.startswith("solution-note:"):
                    step = _indexed(
                        exercise["solution"]["notes"], anchor.field.removeprefix("solution-note:")
                    )
                elif anchor.field in {"transfer-prompt", "transfer-answer"}:
                    step = {"prompt": exercise["transfer"]["prompt"]}
                    if anchor.field == "transfer-answer":
                        step["answer"] = exercise["transfer"]["answer"]
                else:
                    _require(anchor.field.startswith("statement:"))
                    _indexed(exercise["statement"], anchor.field.removeprefix("statement:"))
                exercise = _attempt(exercise)
                if view.file:
                    _require(
                        any(
                            f["path"] == view.file
                            for block in exercise["statement"]
                            for f in block.get("files", [])
                        )
                    )
            lines = [
                f"workspace: Exercises · {exercise.get('label', '')} {exercise.get('title', '')}",
                f"file: {name} · field: {anchor.field}"
                + (f" · step {anchor.step_key}" if anchor.step_key else ""),
                "authored source of the selected step or exercise:",
                _json(step or exercise),
            ]
            return lines, f"exercises/set/{anchor.set_key}/exercise/{anchor.exercise_key}"
        case ExamAnchor():
            kind, _, key = anchor.item_key.partition(":")
            item = _file(root, name) if view or kind in {"concept", "pattern", "mock"} else {}
            if view:
                target = _exam_target(root, anchor, view, item)
            elif not item:
                document = read_document(root, "exam") or {}
                item = keyed(document, key) or {}
            lines = [f"workspace: Exam · {kind} {item.get('title', key)}"]
            if kind == "mock":
                lines.append(
                    "set: untimed practice set"
                    if item.get("kind") == "practice"
                    else f"set: timed mock exam, {item.get('duration_minutes')} minutes"
                )
            lines += [
                f"file: {name} · field: {anchor.field}",
                "authored source:",
                _json(target if view else item),
            ]
            return lines, f"exam/{kind}/{key}"
        case LectureAnchor():
            lecture = _file(root, name)
            section = keyed(lecture, anchor.section_key) or {}
            if view:
                from tum_mcp.course.lecture.content import Lecture

                _require(
                    lecture.get("key") == anchor.lecture_key
                    and Lecture.model_validate(lecture).semantic_revision
                    == anchor.semantic_revision
                )
                section = _member(
                    [
                        entry
                        for group in ("chapters", "notes", "highlights")
                        for entry in lecture.get(group, [])
                    ],
                    anchor.section_key,
                )
            lines = [
                f"workspace: Lectures · {lecture.get('title', anchor.lecture_key)}",
                f"file: {name} · section {anchor.section_key}",
                "authored source of the section:",
                _json(section),
            ]
            return lines, f"lectures/lecture/{anchor.lecture_key}/section/{anchor.section_key}"
        case ExploreAnchor():
            unit = _file(root, name)
            item = keyed(unit.get("explore", []), anchor.item_key) or {}
            block = keyed(item.get("blocks", []), anchor.block_key) or {}
            if view:
                from tum_mcp.course.app.build import explore_revision
                from tum_mcp.course.content.study import ExploreMaterial

                item = _member(unit["explore"], anchor.item_key)
                _require(
                    unit["key"] == anchor.unit_key
                    and explore_revision(ExploreMaterial.model_validate(item))
                    == anchor.semantic_revision
                )
                block = _member(item["blocks"], anchor.block_key)
            lines = [
                f"workspace: Lessons (Explore) · {unit.get('title', '')} · {item.get('title', '')}",
                f"file: {name} · explore item {anchor.item_key} · block {anchor.block_key}",
                "authored source of the block:",
                _json(block),
            ]
            return lines, f"study/unit/{anchor.unit_key}/explore/{anchor.item_key}"
        case Anchor() | Overview():
            unit = _file(root, name)
            blocks = unit.get("blocks", [])
            if view or isinstance(anchor, Overview):
                from tum_mcp.course.app.build import unit_revision
                from tum_mcp.course.content.study import Unit

                _require(
                    unit.get("key") == anchor.unit_key
                    and unit_revision(Unit.model_validate(unit)) == anchor.unit_revision
                )
                if anchor.view == "content":
                    _require(anchor.block_index < len(blocks))
            if isinstance(anchor, Overview):
                return [
                    f"workspace: Lessons · {unit['title']}",
                    f"file: {name} · overview",
                    _json({key: unit[key] for key in ("summary", "objectives")}),
                ], f"study/unit/{anchor.unit_key}"
            if anchor.view == "content":
                block = blocks[anchor.block_index] if anchor.block_index < len(blocks) else {}
                titles = [
                    ("> " if index == anchor.block_index else "") + item["title"]
                    for index, item in enumerate(blocks)
                    if item.get("title")
                ]
                lines = [
                    f"workspace: Lessons · {unit.get('title', '')}",
                    "sections: " + " | ".join(titles),
                    f"file: {name} · blocks[{anchor.block_index}] (key {block.get('key')})",
                ]
                if block.get("sources"):
                    lines.append(
                        f"cited: {', '.join(block['sources'])} · pages {block.get('pages', '?')}"
                    )
                lines += ["authored source of the section:", _json(block)]
                ref = f"study/unit/{anchor.unit_key}" + (
                    f"/block/{block['key']}" if block.get("key") else ""
                )
                return lines, ref
            field = "flashcards" if anchor.view == "flashcards" else "questions"
            item = keyed(unit.get(field, []), anchor.item_key or "") or {}
            if view:
                item = _member(unit[field], anchor.item_key)
                if anchor.view == "flashcards":
                    _require(view.face == anchor.field)
                elif anchor.field and ":" in anchor.field:
                    _member(item["options"], anchor.field.split(":")[1])
                if anchor.field not in {"back", "explanation", "correct"} and not (
                    anchor.field or ""
                ).startswith("feedback:"):
                    item = _attempt(item)
            lines = [
                f"workspace: Lessons {anchor.view} · {unit.get('title', '')}",
                f"file: {name} · {field} item {anchor.item_key} · field {anchor.field}",
                "authored source:",
                _json(item),
            ]
            return lines, f"study/unit/{anchor.unit_key}"
    return [], ""


def location(anchor: AnyAnchor) -> str:
    """Where an anchor points, without its quote: equal for two passages of one section."""
    fields = anchor.model_dump(mode="json", exclude={"quote", "prefix", "suffix"})
    return json.dumps(fields, sort_keys=True)


def _audio_mode_label(receipt: object) -> str:
    mode = getattr(receipt, "mode", None)
    base = {
        "preview": "Pre-learning preview",
        "study": "Lesson",
        "revision": "Exam Prep",
        "walkthrough": "Exercise Walkthrough",
    }.get(mode or "", "Audio Note")
    series = getattr(receipt, "series", None)
    if series is not None:
        return f"{base} · Part {series.part} of {series.total}"
    return base


def _load_authored_target(
    root: Path,
    *,
    kind: str,
    unit: str,
    set_key: str = "",
    block_index: int | None = None,
    answer_index: int | None = None,
) -> tuple[str | None, str, dict]:
    """Return (file_relpath, course_ref, authored_dict) for an underlying Study/Exam/Exercise."""
    if kind == "concept":
        path = f"{APP}/exam/concepts/{unit}.json"
        item = _file(root, path)
        if not item:
            item = keyed(read_document(root, "exam") or {}, unit) or {}
        return path, f"exam/concept/{unit}", item
    if kind == "pattern":
        path = f"{APP}/exam/patterns/{unit}.json"
        item = _file(root, path)
        if not item:
            item = keyed(read_document(root, "exam") or {}, unit) or {}
        return path, f"exam/pattern/{unit}", item
    if kind == "exercise" and set_key:
        path = f"{APP}/exercises/{set_key}/{unit}.json"
        exercise = _file(root, path)
        if answer_index is not None:
            solution = exercise.get("solution")
            answers = (
                solution.get("answers")
                if isinstance(solution, dict) and isinstance(solution.get("answers"), list)
                else exercise.get("answers")
            )
            if isinstance(answers, list) and 0 <= answer_index < len(answers):
                return (
                    path,
                    f"exercises/set/{set_key}/exercise/{unit}",
                    {
                        "label": exercise.get("label", ""),
                        "title": exercise.get("title", ""),
                        "answer": answers[answer_index],
                    },
                )
        return path, f"exercises/set/{set_key}/exercise/{unit}", exercise
    if kind == "study":
        path = f"{APP}/study/units/{unit}.json"
        doc = _file(root, path)
        blocks = doc.get("blocks", [])
        if block_index is not None and isinstance(blocks, list) and 0 <= block_index < len(blocks):
            block = blocks[block_index]
            ref = f"study/unit/{unit}" + (f"/block/{block['key']}" if block.get("key") else "")
            return path, ref, block
        summary = {key: doc[key] for key in ("key", "title", "summary", "objectives") if key in doc}
        return path, f"study/unit/{unit}", summary or doc
    return None, "", {}


def _cue_visible(item: object, cue_num: int) -> bool:
    if not isinstance(item, dict):
        return False
    cue = item.get("cue")
    if cue is None:
        return True
    if isinstance(cue, bool):
        return False
    try:
        return int(cue) <= cue_num
    except (TypeError, ValueError):
        return True


def _format_on_screen(items: list[dict]) -> list[str]:
    rendered: list[str] = []
    used = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if kind == "math":
            body = item.get("source_latex") or item.get("typst") or ""
            line = f"math: {body}" if body else ""
        elif kind == "label":
            body = item.get("text") or ""
            line = f"label: {body}" if body else ""
        elif kind == "number":
            value = item.get("value")
            unit = item.get("unit") or ""
            line = f"number: {value:g} {unit}".strip() if isinstance(value, int | float) else ""
        elif kind == "code":
            code = " ".join(str(item.get("code") or "").split())
            lang = item.get("language") or "code"
            line = f"code ({lang}): {code[:160]}" if code else ""
        else:
            line = ""
        if not line:
            continue
        if used + len(line) > MEDIA_SCREEN_LIMIT:
            rendered.append("…")
            break
        rendered.append(line)
        used += len(line) + 2
    return rendered


def _storyboard_beat(root: Path, receipt: object, beat_key: str) -> dict | None:
    """Return the active beat dict from the local storyboard only when its hash matches the
    published video receipt (never reads an edited, out-of-sync storyboard)."""
    if not beat_key:
        return None
    from tum_mcp.course.media.video_content import sha256

    expected = getattr(receipt, "inputs", {}).get("storyboard")
    stem = getattr(receipt, "stem", "")
    if not expected or not stem:
        return None
    try:
        path = confined(root, f"videos/storyboards/{stem}.json")
        raw = read_bytes(path)
    except (CampusError, OSError):
        return None
    if not raw or sha256(raw) != expected:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    for chapter in data.get("chapters") or ():
        if not isinstance(chapter, dict):
            continue
        for beat in chapter.get("beats") or ():
            if isinstance(beat, dict) and beat.get("key") == beat_key:
                return beat
    for beat in data.get("beats") or ():
        if isinstance(beat, dict) and beat.get("key") == beat_key:
            return beat
    return None


class ResolvedMedia:
    """Server-resolved Audio or Video playback context for one turn."""

    __slots__ = (
        "kind",
        "stem",
        "title",
        "header_lines",
        "window_lines",
        "screen_lines",
        "source_file",
        "source_label",
        "source_payload",
        "ref",
        "chapter_key",
        "window_key",
        "signature",
        "found",
    )

    def __init__(
        self,
        *,
        kind: Literal["audio", "video"],
        stem: str,
        title: str,
        header_lines: list[str],
        window_lines: list[str],
        screen_lines: list[str],
        source_file: str | None,
        source_label: str,
        source_payload: dict,
        ref: str,
        chapter_key: str,
        window_key: tuple[str, str, str, int | None, str, int | None],
        signature: str,
        found: bool,
    ) -> None:
        self.kind = kind
        self.stem = stem
        self.title = title
        self.header_lines = header_lines
        self.window_lines = window_lines
        self.screen_lines = screen_lines
        self.source_file = source_file
        self.source_label = source_label
        self.source_payload = source_payload
        self.ref = ref
        self.chapter_key = chapter_key
        self.window_key = window_key
        self.signature = signature
        self.found = found


def _resolve_audio(root: Path, media: MediaContext) -> ResolvedMedia:
    from tum_mcp.course.media.audio import AudioChapters, AudioManifest
    from tum_mcp.course.media.audio_project import read_verified_timeline
    from tum_mcp.course.media.video_project import _read

    try:
        manifest = _read(confined(root, "audio/manifest.json"), AudioManifest, limit=4 * 1024**2)
    except (CampusError, OSError):
        manifest = None
    receipt = (
        next((r for r in manifest.categories.values() if r.stem == media.stem), None)
        if manifest
        else None
    )
    if receipt is None:
        state_word = "paused" if media.paused else "playing"
        sig = json.dumps(
            {
                "media": "audio",
                "stem": media.stem,
                "chapter": "",
                "index": None,
                "beat": "",
                "paused": media.paused,
                "second": int(media.time_s),
                "source": "",
            },
            sort_keys=True,
        )
        return ResolvedMedia(
            kind="audio",
            stem=media.stem,
            title=media.stem,
            header_lines=[
                f"workspace: Audio Notes · {media.stem} (not currently published)",
                f"playback: {state_word} at {_clock(media.time_s)}",
            ],
            window_lines=[],
            screen_lines=[],
            source_file=None,
            source_label="",
            source_payload={},
            ref="",
            chapter_key="",
            window_key=("audio", media.stem, "", None, "", None),
            signature=sig,
            found=False,
        )

    time_s = max(0.0, min(media.time_s, receipt.duration))
    try:
        bounds_doc = _read(confined(root, f"audio/{receipt.chapters.path}"), AudioChapters)
        bounds = list(bounds_doc.root) if bounds_doc else []
    except (CampusError, OSError):
        bounds = []
    sentences: list[tuple[float, str, str]] = []
    try:
        timeline = read_verified_timeline(root, receipt)
        sentences = [
            (float(s["start"]), str(s["text"]), str(s.get("chapter", "")))
            for s in timeline.get("sentences", [])
        ]
    except (CampusError, OSError, ValueError, KeyError, TypeError):
        sentences = []

    active_idx: int | None = None
    if media.sentence_index is not None and 0 <= media.sentence_index < len(sentences):
        active_idx = media.sentence_index
        time_s = sentences[active_idx][0]
    elif sentences:
        active_idx = _active_index([s[0] for s in sentences], time_s)

    chapter = None
    if (
        media.sentence_index is not None
        and active_idx is not None
        and sentences[active_idx][2]
        and bounds
    ):
        chapter = next((b for b in bounds if b.key == sentences[active_idx][2]), None)
    if chapter is None and bounds:
        ch_idx = _active_index([b.start for b in bounds], time_s)
        chapter = bounds[ch_idx] if ch_idx is not None else bounds[0]

    chapter_key = chapter.key if chapter else ""
    state_word = "paused" if media.paused else "playing"
    header = [
        f"workspace: Audio Notes ({_audio_mode_label(receipt)}) · {receipt.title}",
        f"playback: {state_word} at {_clock(time_s)} / {_clock(receipt.duration)}",
    ]
    if chapter is not None:
        ch_titles = [
            ("> " if b.key == chapter.key else "") + f"{b.title} ({_clock(b.start)})"
            for b in bounds
        ]
        header.append(f"chapter: {chapter.title} ({_clock(chapter.start)}–{_clock(chapter.end)})")
        if len(ch_titles) > 1:
            header.append("chapters: " + " | ".join(ch_titles))
    header.append(
        f"script: audio/{receipt.script.path} (published audio; do not edit audio/ in chat)"
    )

    source_file: str | None = None
    source_label = ""
    source_payload: dict = {}
    ref = ""
    if chapter is not None:
        for item in receipt.coverage:
            if item.chapter != chapter.key or item.mode == "missing":
                continue
            if item.kind in {"concept", "pattern"}:
                source_file, ref, source_payload = _load_authored_target(
                    root, kind=item.kind, unit=item.unit
                )
                source_label = f"{source_file} ({item.kind} {item.unit})"
                break
            if item.kind == "exercise":
                source_file, ref, source_payload = _load_authored_target(
                    root, kind="exercise", unit=item.unit, set_key=item.set
                )
                source_label = f"{source_file} (exercise {item.unit})"
                break
            if item.locator.kind == "block" and (m := _BLOCK_REF.fullmatch(item.locator.ref)):
                idx = int(m[1])
                source_file, ref, source_payload = _load_authored_target(
                    root, kind="study", unit=item.unit, block_index=idx
                )
                source_label = f"{source_file} · blocks[{idx}]"
                break
    if not source_file and receipt.units:
        first_unit = receipt.units[0]
        if first_unit.kind in {"concept", "pattern"}:
            source_file, ref, source_payload = _load_authored_target(
                root, kind=first_unit.kind, unit=first_unit.unit
            )
            source_label = f"{source_file} ({first_unit.kind} {first_unit.unit})"
        elif first_unit.kind == "exercise":
            source_file, ref, source_payload = _load_authored_target(
                root, kind="exercise", unit=first_unit.unit, set_key=first_unit.set
            )
            source_label = f"{source_file} (exercise {first_unit.unit})"
        else:
            source_file, ref, source_payload = _load_authored_target(
                root, kind="study", unit=first_unit.unit
            )
            source_label = f"{source_file}"

    window = _format_window([(s[0], s[1]) for s in sentences], active_idx)
    sig_payload: dict[str, object] = {
        "media": "audio",
        "stem": receipt.stem,
        "chapter": chapter_key,
        "index": active_idx,
        "beat": "",
        "paused": media.paused,
        "second": int(time_s),
        "source": source_label,
    }
    return ResolvedMedia(
        kind="audio",
        stem=receipt.stem,
        title=receipt.title,
        header_lines=header,
        window_lines=window,
        screen_lines=[],
        source_file=source_file,
        source_label=source_label,
        source_payload=source_payload,
        ref=ref,
        chapter_key=chapter_key,
        window_key=("audio", receipt.stem, chapter_key, active_idx, "", None),
        signature=json.dumps(sig_payload, sort_keys=True),
        found=True,
    )


def _resolve_video(root: Path, media: MediaContext) -> ResolvedMedia:
    from tum_mcp.course.media.video_content import (
        ExerciseReceipt,
        Manifest,
        PatternReceipt,
        Receipt,
    )
    from tum_mcp.course.media.video_project import _read

    try:
        manifest = _read(confined(root, "videos/manifest.json"), Manifest, limit=4 * 1024**2)
    except (CampusError, OSError):
        manifest = None
    receipt = manifest.videos.get(media.stem) if manifest else None
    if receipt is None:
        state_word = "paused" if media.paused else "playing"
        sig = json.dumps(
            {
                "media": "video",
                "stem": media.stem,
                "chapter": "",
                "index": None,
                "beat": "",
                "paused": media.paused,
                "second": int(media.time_s),
                "source": "",
            },
            sort_keys=True,
        )
        return ResolvedMedia(
            kind="video",
            stem=media.stem,
            title=media.stem,
            header_lines=[
                f"workspace: Video Notes · {media.stem} (not currently published)",
                f"playback: {state_word} at {_clock(media.time_s)}",
            ],
            window_lines=[],
            screen_lines=[],
            source_file=None,
            source_label="",
            source_payload={},
            ref="",
            chapter_key="",
            window_key=("video", media.stem, "", None, "", None),
            signature=sig,
            found=False,
        )

    time_s = max(0.0, min(media.time_s, receipt.duration))
    bounds = list(receipt.chapters)
    chapter = None
    if bounds:
        ch_idx = _active_index([b.start for b in bounds], time_s)
        chapter = bounds[ch_idx] if ch_idx is not None else bounds[0]
    chapter_key = chapter.key if chapter else ""

    cues: list[tuple[float, str]] = [
        (cue.start, cue.text) for beat in receipt.beats for cue in beat.cues
    ]
    if not cues:
        try:
            vtt_raw = read_bytes(confined(root, f"videos/{receipt.files['captions'].path}"))
            if vtt_raw:
                cues = _parse_vtt(vtt_raw.decode("utf-8", errors="replace"))
        except (CampusError, OSError):
            cues = []
    active_idx = _active_index([c[0] for c in cues], time_s)

    beat_key = ""
    beat_cue_num: int | None = None
    if receipt.beats:
        beat_idx = _active_index([b.start for b in receipt.beats], time_s)
        if beat_idx is not None:
            active_beat = receipt.beats[beat_idx]
            beat_key = active_beat.key
            if active_beat.cues:
                beat_cue_num = bisect_right([c.start for c in active_beat.cues], time_s)

    beat_doc = _storyboard_beat(root, receipt, beat_key) if beat_key else None
    screen_lines: list[str] = []
    beat_block_index: int | None = None
    if beat_doc:
        point = beat_doc.get("point")
        intent = beat_doc.get("intent")
        if point:
            screen_lines.append(f"beat point ({beat_doc.get('kind', '')}): {point}")
        if intent:
            screen_lines.append(f"beat intent: {intent}")
        raw_on_screen = beat_doc.get("on_screen") or []
        if beat_cue_num is not None:
            visible_items = [item for item in raw_on_screen if _cue_visible(item, beat_cue_num)]
            on_screen = _format_on_screen(visible_items)
            if on_screen:
                screen_lines.append("shown on screen by this cue:")
                screen_lines.extend(f"  - {line}" for line in on_screen)
        else:
            on_screen = _format_on_screen(raw_on_screen)
            if on_screen:
                screen_lines.append(
                    "elements planned for this beat (exact reveal timing unavailable):"
                )
                screen_lines.extend(f"  - {line}" for line in on_screen)
        for loc in beat_doc.get("locators") or ():
            if isinstance(loc, dict) and loc.get("kind") == "block":
                m = _BLOCK_REF.fullmatch(str(loc.get("ref") or ""))
                if m:
                    beat_block_index = int(m[1])
                    break

    state_word = "paused" if media.paused else "playing"
    match receipt:
        case Receipt():
            kind_label = (
                f"Lesson Video Explainer · Part {receipt.part}"
                if receipt.part > 1
                else "Lesson Video Explainer"
            )
            source_file, ref, source_payload = _load_authored_target(
                root, kind="study", unit=receipt.unit, block_index=beat_block_index
            )
            source_label = (
                f"{source_file} · blocks[{beat_block_index}]"
                if beat_block_index is not None
                else (source_file or "")
            )
        case ExerciseReceipt():
            kind_label = "Exercise Video Walkthrough"
            answer_index: int | None = None
            answer = getattr(chapter, "answer", None)
            if answer is not None and (m := _ANSWER_REF.fullmatch(answer.ref)):
                answer_index = int(m[1])
            source_file, ref, source_payload = _load_authored_target(
                root,
                kind="exercise",
                unit=receipt.exercise.exercise,
                set_key=receipt.exercise.set,
                answer_index=answer_index,
            )
            source_label = (
                f"{source_file} · solution.answers[{answer_index}]"
                if answer_index is not None
                else (source_file or "")
            )
        case PatternReceipt():
            kind_label = "Exam Pattern Video Walkthrough"
            source_file, ref, source_payload = _load_authored_target(
                root, kind="pattern", unit=receipt.pattern
            )
            source_label = f"{source_file} (pattern {receipt.pattern})"
        case _:
            kind_label = "Video Note"
            source_file, ref, source_payload, source_label = None, "", {}, ""

    header = [
        f"workspace: Video Notes ({kind_label}) · {receipt.title}",
        f"playback: {state_word} at {_clock(time_s)} / {_clock(receipt.duration)}",
    ]
    if chapter is not None:
        ch_titles = [
            ("> " if b.key == chapter.key else "") + f"{b.title} ({_clock(b.start)})"
            for b in bounds
        ]
        header.append(f"chapter: {chapter.title} ({_clock(chapter.start)}–{_clock(chapter.end)})")
        if len(ch_titles) > 1:
            header.append("chapters: " + " | ".join(ch_titles))
    header.append(
        f"transcript: videos/{receipt.files['transcript'].path} "
        "(published video; do not edit videos/ in chat)"
    )

    window = _format_window(cues, active_idx)
    sig_payload: dict[str, object] = {
        "media": "video",
        "stem": receipt.stem,
        "chapter": chapter_key,
        "index": active_idx,
        "beat": beat_key,
        "cue": beat_cue_num,
        "paused": media.paused,
        "second": int(time_s),
        "source": source_label,
    }
    return ResolvedMedia(
        kind="video",
        stem=receipt.stem,
        title=receipt.title,
        header_lines=header,
        window_lines=window,
        screen_lines=screen_lines,
        source_file=source_file,
        source_label=source_label,
        source_payload=source_payload,
        ref=ref,
        chapter_key=chapter_key,
        window_key=("video", receipt.stem, chapter_key, active_idx, beat_key, beat_cue_num),
        signature=json.dumps(sig_payload, sort_keys=True),
        found=True,
    )


def resolve_media(root: Path, media: MediaContext) -> ResolvedMedia:
    return _resolve_audio(root, media) if media.kind == "audio" else _resolve_video(root, media)


def previous_media_state(context_sig: str) -> dict | None:
    """Parse a saved Audio/Video context signature dict, or None if absent/non-media."""
    if not context_sig:
        return None
    try:
        parsed = json.loads(context_sig)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, dict) and parsed.get("media") in {"audio", "video"}:
        return parsed
    return None


def packet(
    root: Path,
    anchor: AnyAnchor | None,
    view: View,
    comments: list[str],
    *,
    resolved: tuple[list[str], str] | None = None,
    media: MediaContext | None = None,
    resolved_media: ResolvedMedia | None = None,
    section: bool = False,
    quote: str = "",
    brief: bool = False,
    include_media_window: bool = True,
    include_media_source: bool = True,
) -> str:
    """The context for a turn. `section` marks the section in view instead of a selection;
    `brief` is a follow-up's packet, which leaves out the course and its related items."""
    lines: list[str] = []
    if not brief:
        course = load_state(root).course
        lines.append(f"course: {course.title} ({course.semester})")
    if view.route:
        lines.append(f"page: #{view.route}")
    if resolved_media is None and media is not None:
        resolved_media = resolve_media(root, media)
    if resolved_media is not None:
        lines.append(
            f'selected transcript quote: "{quote}"'
            if quote
            else f"context: active {resolved_media.kind} note moment"
        )
        lines += resolved_media.header_lines
        if include_media_window and resolved_media.window_lines:
            heading = (
                "spoken transcript around this moment (>>> marks current/just-spoken sentence):"
                if resolved_media.kind == "audio"
                else "spoken captions around this moment (>>> marks current/just-spoken cue):"
            )
            lines.append(heading)
            lines += resolved_media.window_lines
        if include_media_window and resolved_media.screen_lines:
            lines += resolved_media.screen_lines
        if include_media_source and resolved_media.source_payload:
            lines.append(f"underlying authored source ({resolved_media.source_label}):")
            lines.append(_json(resolved_media.source_payload, limit=MEDIA_SOURCE_LIMIT))
        if not brief and resolved_media.ref and (related := _related(root, resolved_media.ref)):
            lines.append("related: " + "; ".join(related))
    elif anchor is not None:
        place, ref = resolved or _place(root, anchor)
        lines.append(
            "context: the section in view"
            if section
            else f'selected text: "{quote or anchor.quote}"'
        )
        lines += place
        if not brief and ref and (related := _related(root, ref)):
            lines.append("related: " + "; ".join(related))
    state = [
        f"{label}: {value}"
        for label, value in (
            ("paper", view.paper),
            ("question", view.question),
            ("part", str(view.part + 1) if view.part is not None else ""),
            ("file", view.file),
            ("lines", f"{view.first}–{view.last}" if view.first else ""),
            ("guide step", view.step),
            ("chosen option", view.chosen),
            ("flashcard face", view.face),
        )
        if value
    ]
    if view.correct is not None:
        state.append(f"answered correctly: {'yes' if view.correct else 'no'}")
    if view.draft:
        state.append(f"student's draft: {view.draft}")
    if state:
        lines.append("student state: " + " · ".join(state))
    if comments:
        lines.append("open comments here: " + " | ".join(comments[:3]))
    text = "\n".join(lines)
    return "<course-app-context>\n" + text[:LIMIT] + "\n</course-app-context>"
