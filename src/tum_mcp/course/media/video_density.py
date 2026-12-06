"""Scope checks for storyboards: how fast new formulas arrive, how long each worked line of the
source gets, how much of an exercise part is spent on working, and whether each beat says what
its picture shows. They catch a video that touches everything briefly instead of teaching."""

import re
from collections import defaultdict
from itertools import groupby

from tum_mcp.course.content.exercises import Exercise, GuidanceStep
from tum_mcp.course.content.study import Unit
from tum_mcp.course.media.speech import unwritten
from tum_mcp.course.media.video_content import (
    WORKING_KINDS,
    Beat,
    ExerciseBeat,
    ExerciseStoryboard,
    PatternBeat,
    PatternStoryboard,
    Storyboard,
    beat_seconds,
)

# Measured on the 5 December 2026 course videos: chapters a viewer could not follow showed a
# new formula every 5 to 12 s; the one followable worked chapter took 16 s per formula.
SECONDS_PER_FORMULA = 12.0
SECONDS_PER_WORKED_LINE = 8.0
WORK_SHARE = 0.5
# A formula line relates or combines terms; a lone symbol or label is not one.
RELATION = re.compile(r"=|->|<=|>=|!=|\+|-|\bdot\b|\btimes\b|/|\^")

AnyBeat = Beat | ExerciseBeat | PatternBeat


def formula_lines(beat: AnyBeat) -> int:
    return sum(
        1
        for item in beat.on_screen
        if item.kind == "math"
        and item.typst
        and len(item.typst) > 12
        and RELATION.search(item.typst)
    )


def _formula_rate(board: Storyboard | ExerciseStoryboard | PatternStoryboard) -> list[str]:
    errors = []
    for chapter in board.chapters:
        lines = sum(formula_lines(beat) for beat in chapter.beats)
        seconds = sum(beat_seconds(beat) for beat in chapter.beats)
        if lines >= 3 and seconds / lines < SECONDS_PER_FORMULA:
            errors.append(
                f"density.formula_rate {chapter.key}: {lines} formula lines in about "
                f"{seconds:.0f} s, one every {seconds / lines:.0f} s; a viewer needs about "
                f"{SECONDS_PER_FORMULA:.0f} s to read a line, see which terms it uses and where "
                "it came from. Teach fewer lines in this chapter, give each its explanation, and "
                "leave the rest to the page with reason 'scope: ...'"
            )
    return errors


def _worked_lines(item: Unit | Exercise) -> dict[tuple[str, str], int]:
    """How many worked lines each located part holds: Study derivations, exercise steps."""
    found: dict[tuple[str, str], int] = {}
    if isinstance(item, Unit):
        for index, block in enumerate(item.blocks):
            if block.kind == "derivation":
                found[("block", f"blocks[{index}]")] = sum(len(g.lines) for g in block.groups)
    else:
        for step in item.steps:
            blocks = step.explanation if isinstance(step.explanation, tuple) else ()
            lines = sum(
                len(group.lines)
                for block in (*step.blocks, *blocks)
                if block.kind == "derivation"
                for group in block.groups
            )
            if lines:
                found[("step", step.key)] = lines
    return found


def _worked_time(board: Storyboard | ExerciseStoryboard, item: Unit | Exercise) -> list[str]:
    lines = _worked_lines(item)
    seconds: dict[tuple[str, str], float] = defaultdict(float)
    for beat in board.beats():
        located = [(loc.kind, loc.ref) for loc in beat.locators if (loc.kind, loc.ref) in lines]
        for part in located:
            seconds[part] += beat_seconds(beat) / len(located)
    return [
        f"density.worked_time {kind} {ref}: {lines[(kind, ref)]} worked lines in about "
        f"{spent:.0f} s; give each line at least {SECONDS_PER_WORKED_LINE:.0f} s with its "
        "reason on screen, or teach one decisive line fully and leave the routine ones to "
        "the page"
        for (kind, ref), spent in seconds.items()
        if spent / lines[(kind, ref)] < SECONDS_PER_WORKED_LINE
    ]


def _derivation_lines(item: Unit | Exercise) -> dict[tuple[str, str], list[str]]:
    """The worked lines (LaTeX) of each source part that holds a derivation."""
    found: dict[tuple[str, str], list[str]] = {}
    if isinstance(item, Unit):
        for index, block in enumerate(item.blocks):
            if block.kind == "derivation":
                lines = [line.latex for group in block.groups for line in group.lines]
                found[("block", f"blocks[{index}]")] = lines
    else:
        for step in item.steps:
            lines = [
                line.latex
                for block in _step_blocks(step)
                if block.kind == "derivation"
                for group in block.groups
                for line in group.lines
            ]
            if lines:
                found[("step", step.key)] = lines
    return found


def _step_blocks(step: GuidanceStep) -> tuple:
    """Every block that works a step: its own, its explanation and a self-check's model answer."""
    explanation = step.explanation if isinstance(step.explanation, tuple) else ()
    check = step.check
    model = check.model_answer if check and check.kind == "self_check" else None
    return (*step.blocks, *explanation, *(model if isinstance(model, tuple) else ()))


# The prose that holds a step's own computation: a derivation line's reason and a walkthrough
# or example step's action and result. Context (givens, why, paragraphs, rubrics) is left out.
INLINE = re.compile(r"\\\((.+?)\\\)")
INLINE_RELATION = re.compile(r"(?<![<>])=|<|>|\\(?:le|ge|leq|geq|approx|neq|mapsto)\b")
WORKING_PROSE = frozenset({"reason", "action", "result"})


def _prose(value: object, field: str = "") -> list[str]:
    if isinstance(value, str):
        return [value] if field in WORKING_PROSE else []
    if isinstance(value, dict):
        return [t for k, v in value.items() for t in _prose(v, k)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _prose(v, field)]
    return []


def _inline_lines(item: Unit | Exercise) -> dict[tuple[str, str], list[str]]:
    """Equations a worked part states inside the prose of its steps, such as a reason's side
    computation or a walkthrough's addition: working the narrator will say aloud."""
    parts: dict[tuple[str, str], list] = {}
    if isinstance(item, Unit):
        for index, block in enumerate(item.blocks):
            if block.kind in {"derivation", "walkthrough", "example"}:
                parts[("block", f"blocks[{index}]")] = [block]
    else:
        for step in item.steps:
            parts[("step", step.key)] = list(_step_blocks(step))
    found = {}
    for part, values in parts.items():
        dumped = [v.model_dump(mode="json") for v in values if v is not None]
        display = {_same(line) for line in _derivation_lines(item).get(part, [])}
        equations = []
        for text in _prose(dumped):
            for span in INLINE.findall(text):
                if INLINE_RELATION.search(span) and _same(span) not in display:
                    if span not in equations:
                        equations.append(span)
        if equations:
            found[part] = equations
    return found


def _inline_shown(board: Storyboard | ExerciseStoryboard, item: Unit | Exercise) -> list[str]:
    """A working beat that presents a part shows the equations its prose states, so a step
    the narrator says aloud (140 + 253 = 393) is also on screen."""
    errors = []
    for part, equations in _inline_lines(item).items():
        beats = [
            b
            for b in board.beats()
            if b.kind in WORKING_KINDS and any((loc.kind, loc.ref) == part for loc in b.locators)
        ]
        if not beats:
            continue
        shown = [_same(o.source_latex) for b in beats for o in b.on_screen if o.source_latex]
        missing = [eq for eq in equations if not _covered(_same(eq), shown)]
        if missing:
            listed = "; ".join(missing[:3]) + (" ..." if len(missing) > 3 else "")
            errors.append(
                f"working.inline {part[0]} {part[1]}: {len(missing)} of {len(equations)} "
                f"equation(s) the source states in its prose never appear on screen ({listed}); "
                "give each a math item with that LaTeX as source_latex, shown as a board step or "
                "as the why of the step it justifies, or leave the part to the page"
            )
    return errors


def _same(latex: str) -> str:
    return re.sub(r"\\[,;!: ]|\s+|\\left|\\right|\\big|\\Big|\\tfrac|\\dfrac|\\frac", "", latex)


def _covered(line: str, shown: list[str]) -> bool:
    """A worked line is on screen when a math item carries it, alone or within a longer
    line, or carries a substantial part of it."""
    return any(line and (line in item or (len(item) > 8 and item in line)) for item in shown)


def _working_shown(board: Storyboard | ExerciseStoryboard, item: Unit | Exercise) -> list[str]:
    """A beat that presents a derivation shows each of its worked lines: the course's own
    intermediate steps, not only the first and last."""
    derivations = _derivation_lines(item)
    errors = []
    for part, lines in derivations.items():
        beats = [b for b in board.beats() if any((loc.kind, loc.ref) == part for loc in b.locators)]
        if not beats:
            continue
        shown = [_same(o.source_latex) for b in beats for o in b.on_screen if o.source_latex]
        missing = [n for n, line in enumerate(lines, 1) if not _covered(_same(line), shown)]
        if missing:
            numbers = ", ".join(map(str, missing))
            errors.append(
                f"working.lines {part[0]} {part[1]}: worked line(s) {numbers} of {len(lines)} "
                "never appear on screen; add a math item per line with that line's LaTeX as "
                "source_latex (a board step each), or leave the whole derivation to the page"
            )
    return errors


def worked_keys(board: Storyboard | ExerciseStoryboard, item: Unit | Exercise | None) -> set[str]:
    """The math items that carry a worked line of a derivation their beat presents; the scene
    shows them as board steps so the working stays in order on screen."""
    if not isinstance(item, (Unit, Exercise)):
        return set()
    keys: set[str] = set()
    for part, lines in _derivation_lines(item).items():
        wanted = [_same(line) for line in lines]
        for beat in board.beats():
            if not any((loc.kind, loc.ref) == part for loc in beat.locators):
                continue
            for screen in beat.on_screen:
                if screen.source_latex and any(
                    _covered(line, [_same(screen.source_latex)]) for line in wanted
                ):
                    keys.add(screen.key)
    return keys


def _work_share(board: ExerciseStoryboard) -> list[str]:
    errors = []
    for answer, chapters in groupby(board.chapters, key=lambda chapter: chapter.answer):
        if answer is None:
            continue
        beats = [beat for chapter in chapters for beat in chapter.beats]
        total = sum(beat_seconds(beat) for beat in beats)
        work = sum(beat_seconds(beat) for beat in beats if beat.kind == "work")
        if total and work / total < WORK_SHARE:
            errors.append(
                f"density.work_share {answer.ref}: the working takes {work / total:.0%} of "
                f"this part (about {work:.0f} of {total:.0f} s); the step the exercise tests "
                "needs most of the time, shown one operation per sentence"
            )
    return errors


def _intents(board: Storyboard | ExerciseStoryboard | PatternStoryboard) -> list[str]:
    seen: dict[str, list[str]] = defaultdict(list)
    for chapter in board.chapters:
        for beat in chapter.beats:
            text = beat.intent.replace(chapter.title, "")
            for sentence in re.split(r"(?<=[.!?;])\s+", text):
                words = re.findall(r"[a-z0-9]+", sentence.lower())
                if len(words) >= 5:
                    seen[" ".join(words)].append(beat.key)
    return [
        f"intent.repeated {', '.join(keys[:3])}{' ...' if len(keys) > 3 else ''}: "
        f"{len(keys)} beats share the intent '{sentence[:60]}'; write what each beat's "
        "picture shows and what changes in it"
        for sentence, keys in seen.items()
        if len(keys) > 2
    ]


def density_errors(
    board: Storyboard | ExerciseStoryboard | PatternStoryboard, item: Unit | Exercise | None
) -> list[str]:
    if unwritten(board.model_dump(mode="json")):
        return []  # Pacing is judged once the outline's placeholders are written.
    errors = _formula_rate(board) + _intents(board)
    if isinstance(board, (Storyboard, ExerciseStoryboard)) and isinstance(item, (Unit, Exercise)):
        errors += _worked_time(board, item) + _working_shown(board, item)
        errors += _inline_shown(board, item)
    if isinstance(board, ExerciseStoryboard):
        errors += _work_share(board)
    return errors
