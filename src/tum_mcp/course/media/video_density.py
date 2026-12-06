"""Scope checks for storyboards: how fast new formulas arrive, how long each worked line of the
source gets, how much of an exercise part is spent on working, and whether each beat says what
its picture shows. They catch a video that touches everything briefly instead of teaching."""

import re
from collections import defaultdict
from itertools import groupby

from tum_mcp.course.content.exercises import Exercise
from tum_mcp.course.content.study import Unit
from tum_mcp.course.media.speech import unwritten
from tum_mcp.course.media.video_content import (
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
        errors += _worked_time(board, item)
    if isinstance(board, ExerciseStoryboard):
        errors += _work_share(board)
    return errors
