"""Scope checks for storyboards: how fast new formulas arrive, how long each worked line of the
source gets, how much of an exercise part is spent on working, and whether each beat says what
its picture shows. They catch a video that touches everything briefly instead of teaching."""

import math
import re
from collections import defaultdict
from collections.abc import Callable, Iterator
from itertools import groupby

from tum_mcp.course.content.exam import Pattern
from tum_mcp.course.content.exercises import Exercise, GuidanceStep
from tum_mcp.course.content.study import Unit
from tum_mcp.course.media.speech import unwritten
from tum_mcp.course.media.video_content import (
    WORKING_KINDS,
    Beat,
    ExerciseBeat,
    ExerciseStoryboard,
    OnScreen,
    PatternBeat,
    PatternStoryboard,
    Storyboard,
    beat_seconds,
)

# Measured on the 5 December 2026 course videos: chapters a viewer could not follow showed a
# new formula every 5 to 12 s; the one followable worked chapter took 16 s per formula. The
# limits scale with the pace: 1.15 times faster narration (rules 2) gets 1/1.15 of the time.
SECONDS_PER_FORMULA = 12.0 / 1.15
SECONDS_PER_WORKED_LINE = 8.0 / 1.15
WORK_SHARE = 0.5
# Silence after a narrated beat. A lab series held 10 s after most formula beats (about one
# second in five of the gates video), which met the reading time above with silence instead of
# explanation; the user found every pause after a concept too long. A viewer who wants longer
# pauses the video. A question (predict or practice) holds up to 3 s.
MAX_HOLD = 2.0
MAX_QUESTION_HOLD = 3.0
# A formula line relates or combines terms; a lone symbol or label is not one.
RELATION = re.compile(r"=|->|<=|>=|!=|\+|-|\bdot\b|\btimes\b|/|\^")
_ANNOTATION = re.compile(r'"(?:[\w .,:%]+|[^\W\d_]{2,}(?:-[^\W\d_]{2,})+)"|\bq?quad\b')

AnyBeat = Beat | ExerciseBeat | PatternBeat


def _labeled_value(typst: str) -> bool:
    """Adding a caption to a short numeric given costs no extra formula line."""
    if '"' not in typst:
        return False
    plain = re.sub(r"\{\{([^{}]*?)\s*:\s*[\w-]+\s*\}\}", r"\1", typst)
    value = _ANNOTATION.sub(" ", plain).strip()
    return not value or (
        len("".join(value.split())) < 5 and bool(re.fullmatch(r"\d+(?:\s*/\s*\d+)?", value))
    )


def formula_lines(beat: AnyBeat, keep: Callable[[OnScreen], bool] = lambda _: True) -> int:
    """Math items that relate or combine terms (x + y = z), however short."""
    return sum(
        1
        for item in beat.on_screen
        if item.kind == "math"
        and item.typst
        and len(re.sub(r"\s+", "", item.typst)) >= 5
        and RELATION.search(item.typst)
        and not _labeled_value(item.typst)
        and keep(item)
    )


def _holds(board: Storyboard | ExerciseStoryboard | PatternStoryboard) -> list[str]:
    errors = []
    for beat in board.beats():
        if not beat.narration:
            continue  # a silent beat is an animation that needs its time
        asks = beat.predict or beat.kind == "question"
        limit = MAX_QUESTION_HOLD if asks else MAX_HOLD
        if beat.pause_s > limit:
            errors.append(
                f"pace.hold {beat.key}: {beat.pause_s:g} s of silence after the narration; hold "
                f"at most {limit:g} s. A viewer who wants longer pauses the video; a line that "
                "needs more time needs more explanation, not silence"
            )
    return errors


def _formula_chapters(
    board: Storyboard | ExerciseStoryboard | PatternStoryboard,
) -> Iterator[tuple[str, int, float]]:
    for chapter in board.chapters:
        lines = sum(formula_lines(beat) for beat in chapter.beats)
        if lines >= 2:
            yield chapter.key, lines, sum(beat_seconds(beat, board.rules) for beat in chapter.beats)


def reading_time_hint(board: Storyboard) -> str:
    """Flag near-limit chapters before trimming an overlong lesson costs another draft."""
    tight = [
        key
        for key, lines, seconds in _formula_chapters(board)
        if seconds - lines * SECONDS_PER_FORMULA <= 1
    ]
    if not tight:
        return ""
    return (
        f". Protect formula reading time in {', '.join(tight)}. These chapters are already "
        "below or within one second of the minimum. Split the work before cutting explanations"
    )


def _formula_rate(board: Storyboard | ExerciseStoryboard | PatternStoryboard) -> list[str]:
    errors = []
    for key, lines, seconds in _formula_chapters(board):
        if seconds / lines < SECONDS_PER_FORMULA:
            needed = lines * SECONDS_PER_FORMULA
            errors.append(
                f"density.formula_rate {key}: {lines} formula lines in {seconds:.1f} s. "
                f"Allow {math.ceil(needed * 10) / 10:.1f} s for these lines "
                f"({math.ceil(needed - seconds)} s more explanation). Show how the inputs "
                "produce each step. Reuse completed results and keep separate cues for "
                "successive answers. Avoid padding with silence."
            )
    return errors


def _worked_lines(item: Unit | Exercise | Pattern) -> dict[tuple[str, str], int]:
    """How many worked lines each located part holds."""
    return {part: len(lines) for part, lines in _derivation_lines(item).items()}


def _worked_time(
    board: Storyboard | ExerciseStoryboard | PatternStoryboard, item: Unit | Exercise | Pattern
) -> list[str]:
    lines = _worked_lines(item)
    seconds: dict[tuple[str, str], float] = defaultdict(float)
    for beat in board.beats():
        located = [(loc.kind, loc.ref) for loc in beat.locators if (loc.kind, loc.ref) in lines]
        for part in located:
            seconds[part] += beat_seconds(beat, board.rules) / len(located)
    return [
        f"density.worked_time {kind} {ref}: {lines[(kind, ref)]} worked lines in about "
        f"{spent:.0f} s; give each line at least {SECONDS_PER_WORKED_LINE:.0f} s with its "
        "reason on screen. Split the explanation across beats and keep every worked line "
        "of a derivation you present"
        for (kind, ref), spent in seconds.items()
        if spent / lines[(kind, ref)] < SECONDS_PER_WORKED_LINE
    ]


def _working(item: Unit | Exercise | Pattern) -> dict[tuple[str, str], list]:
    """The blocks that work each locatable part: a Study derivation, walkthrough or example;
    an exercise step with its explanation and model answer; a pattern example's step answers."""
    parts: dict[tuple[str, str], list] = {}
    if isinstance(item, Unit):
        for index, block in enumerate(item.blocks):
            if block.kind in {"derivation", "walkthrough", "example"}:
                parts[("block", f"blocks[{index}]")] = [block]
    elif not isinstance(item, Pattern):
        for step in item.steps:
            parts[("step", step.key)] = list(_step_blocks(step))
    else:
        for index, example in enumerate(item.examples):
            answers = example.solution.answers if example.solution else ()
            parts[("example", f"examples[{index}]")] = [
                *(block for step in example.steps for block in step.answer),
                *(block for answer in answers for block in answer.blocks),
            ]
    return parts


def _derivation_lines(item: Unit | Exercise | Pattern) -> dict[tuple[str, str], list[str]]:
    """The worked lines (LaTeX) of each source part that holds a derivation."""
    found: dict[tuple[str, str], list[str]] = {}
    for part, blocks in _working(item).items():
        lines = [
            line.latex
            for block in blocks
            if block.kind == "derivation"
            for group in block.groups
            for line in group.lines
        ]
        if lines:
            found[part] = lines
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


def _equations(
    item: Unit | Exercise | Pattern,
) -> Iterator[tuple[tuple[str, str], list[str], list[str]]]:
    """Worked lines and additional equations, together in source order."""
    parts = _working(item)
    stated: dict[tuple[str, str], list[str]] = defaultdict(list)
    if not isinstance(item, (Unit, Pattern)):
        # What a step concludes: the correct choice of its check (V^2 = U) and the relations
        # its formula blocks state. An answer's formulas are the result the video reaches.
        for step in item.steps:
            check = step.check
            if check is not None and check.kind == "choice":
                chosen = next(o for o in check.options if o.key == check.correct)
                stated[("step", step.key)] += INLINE.findall(chosen.text)
            stated[("step", step.key)] += _formulas(_step_blocks(step))
        for index, answer in enumerate(item.solution.answers):
            stated[("answer", f"answers[{index}]")] += _formulas(answer.blocks)
    elif isinstance(item, Pattern):
        for part, blocks in parts.items():
            stated[part] += _formulas(tuple(blocks))
    derivations = _derivation_lines(item)
    for part in dict.fromkeys([*parts, *stated]):
        dumped = [v.model_dump(mode="json") for v in parts.get(part, ()) if v is not None]
        display = {_same(line) for line in derivations.get(part, [])}
        equations = []
        for span in [
            *stated.get(part, ()),
            *(s for t in _prose(dumped) for s in INLINE.findall(t)),
        ]:
            if INLINE_RELATION.search(span) and _same(span) not in display:
                if span not in equations:
                    equations.append(span)
        lines = derivations.get(part, [])
        if lines or equations:
            yield part, lines, equations


def _inline_lines(item: Unit | Exercise | Pattern) -> dict[tuple[str, str], list[str]]:
    return {part: inline for part, _, inline in _equations(item) if inline}


def working_math(item: Unit | Exercise | Pattern) -> list[dict]:
    """Source LaTeX for planning, separate from the learner's on-screen items."""
    return [
        {"kind": kind, "ref": ref, "derivation": lines, "inline": inline}
        for (kind, ref), lines, inline in _equations(item)
    ]


def _formulas(blocks: tuple) -> list[str]:
    return [block.latex for block in blocks if block.kind == "formula"]


def _inline_shown(
    board: Storyboard | ExerciseStoryboard | PatternStoryboard, item: Unit | Exercise | Pattern
) -> list[str]:
    """A working beat that presents a part shows the equations its prose states, so a step
    the narrator says aloud (140 + 253 = 393) is also on screen."""
    errors = []
    for part, equations in _inline_lines(item).items():
        beats = [
            b
            for b in board.beats()
            if (b.kind in WORKING_KINDS or part[0] == "answer")
            and any((loc.kind, loc.ref) == part for loc in b.locators)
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


# A worked line matches only as whole sides of a relation: "x = 1" is in "y = x = 1" but not
# in "2x = 1", "x = 10" or "x = 1 + 2". Between sides stands a relation or a separator.
_SIDE_BREAK = (
    r"(?:=|<|>|,|;|\\(?:le|ge|leq|geq|neq|approx|equiv|to|Rightarrow|iff|mapsto|quad|qquad)"
    r"(?![A-Za-z]))"
)
_BEFORE_SIDE = re.compile(_SIDE_BREAK + r"$")
_AFTER_SIDE = re.compile(r"^" + _SIDE_BREAK)


def _within(line: str, text: str) -> bool:
    # A continuation line ("= c") brings its own relation at that end.
    opens, closes = bool(_AFTER_SIDE.search(line)), bool(_BEFORE_SIDE.search(line))
    start = text.find(line)
    while start != -1:
        before, after = text[:start], text[start + len(line) :]
        if (opens or not before or _BEFORE_SIDE.search(before)) and (
            closes or not after or _AFTER_SIDE.search(after)
        ):
            return True
        start = text.find(line, start + 1)
    return False


def _windows(shown: list[str]) -> list[tuple[int, int, str]]:
    """Each run of one to three consecutive items, as (start, end, joined text): a long line
    may be split across items (a = b, then = c)."""
    return [
        (start, start + size, "".join(shown[start : start + size]))
        for size in (1, 2, 3)
        for start in range(len(shown) - size + 1)
    ]


def _covered(line: str, shown: list[str]) -> bool:
    """A worked line is on screen when one math item carries the whole of it, alone or within
    a longer chain, or a line split across up to three consecutive items carries it. A
    fragment of the line is not the line."""
    return bool(line) and any(_within(line, text) for _, _, text in _windows(shown))


def _working_shown(
    board: Storyboard | ExerciseStoryboard | PatternStoryboard, item: Unit | Exercise | Pattern
) -> list[str]:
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


def worked_keys(
    board: Storyboard | ExerciseStoryboard | PatternStoryboard,
    item: Unit | Exercise | Pattern | None,
) -> set[str]:
    """The math items that carry a worked line of a derivation their beat presents; the scene
    shows them as board steps so the working stays in order on screen."""
    if item is None or board.rules < 2:
        return set()
    keys: set[str] = set()
    for part, lines in _derivation_lines(item).items():
        wanted = [_same(line) for line in lines]
        for beat in board.beats():
            if not any((loc.kind, loc.ref) == part for loc in beat.locators):
                continue
            items = [o for o in beat.on_screen if o.source_latex]
            shown = [_same(o.source_latex or "") for o in items]
            # The smallest run of items that carries a worked line is that line: one item, or
            # each piece of a line split across items. A reason beside it is not part of it.
            windows = _windows(shown)
            for line in wanted:
                # Prefer the item that is exactly the line, then one that starts with it, so
                # "= 3" is the continuation line, not the end of the reason "1 + 2 = 3".
                candidates = sorted(
                    (w for w in windows if line and _within(line, w[2])),
                    key=lambda w: (w[1] - w[0], w[2] != line, not w[2].startswith(line)),
                )
                found = candidates[0] if candidates else None
                if found is not None:
                    keys.update(o.key for o in items[found[0] : found[1]])
    return keys


def _phrase(text: str) -> str:
    """Keep word boundaries when matching a selection against the source."""
    return " " + " ".join(re.findall(r"\w+", text.casefold())) + " "


def _verbal_step(item: Exercise | None, index: int) -> str | None:
    """A close reading can test the alternative to a phrase in the passage."""
    if item is None or index >= len(item.solution.answers):
        return None
    if len(item.solution.answers) == 1:
        steps = item.steps
    elif index < len(item.parts):
        steps = tuple(step for step in item.steps if step.part == item.parts[index])
    else:
        return None
    if len(steps) != 1:
        return None
    step = steps[0]
    answer = item.solution.answers[index]
    check = step.check
    if check and (
        check.kind not in {"self_check", "choice", "text"}
        or (check.kind in {"self_check", "text"} and check.format == "code")
    ):
        return None
    # A calculation in a different part must not disqualify a reading.
    # Include the common setup and the statement of this part.
    headings = {key: part for part, key in item.part_blocks.items()}
    current = None
    passages = []
    for block in item.statement:
        if block.key in headings:
            current = headings[block.key]
        if current is None or step.part is None or current == step.part:
            if block.kind != "text" or r"\(" in block.model_dump_json():
                return None
            passages.extend(_phrase(p) for p in (*block.paragraphs, *block.steps, *block.points))
    if (
        step.code
        or answer.code
        # A text block or the step's own explanation can contain inline
        # LaTeX even when no formula was declared in the storyboard.
        or r"\(" in step.model_dump_json()
        or r"\(" in answer.model_dump_json()
        or any(block.kind != "text" for block in (*_step_blocks(step), *answer.blocks))
    ):
        return None
    # A calculation can be written entirely in words, without a numeric
    # check. Give extra credit only for selecting text from the source.
    selections = [
        _phrase(line)
        for block in answer.blocks
        if block.kind == "text"
        for line in (*block.paragraphs, *block.steps, *block.points)
    ]
    for phrase in selections:
        if not phrase.strip() or re.search(r"\d", phrase) or not any(phrase in p for p in passages):
            return None
    return step.key if selections else None


def _work_share(board: ExerciseStoryboard, item: Exercise | None) -> list[str]:
    errors = []
    for answer, chapters in groupby(board.chapters, key=lambda chapter: chapter.answer):
        if answer is None:
            continue
        beats = [beat for chapter in chapters for beat in chapter.beats]
        total = sum(beat_seconds(beat, board.rules) for beat in beats)
        work = sum(beat_seconds(beat, board.rules) for beat in beats if beat.kind == "work")
        if not total or work / total >= WORK_SHARE:
            continue
        # A counterexample can carry part of a close reading. Give it
        # credit only for the same source step, capped at the work itself.
        if all(o.kind == "label" for beat in beats for o in beat.on_screen):
            step = _verbal_step(item, board.answers.index(answer))
            if step:
                linked = [
                    beat
                    for beat in beats
                    if any(loc.kind == "step" and loc.ref == step for loc in beat.locators)
                ]
                explained = sum(beat_seconds(b, board.rules) for b in linked if b.kind == "work")
                checked = sum(beat_seconds(b, board.rules) for b in linked if b.kind == "verify")
                if (work + min(explained, checked)) / total >= WORK_SHARE:
                    continue
        errors.append(
            f"density.work_share {answer.ref}: the working takes {work / total:.0%} of "
            f"this part (about {work:.0f} of {total:.0f} s). Give the reasoning at least half "
            "the time. Trim repeated setup or show why the decisive step follows."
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
    board: Storyboard | ExerciseStoryboard | PatternStoryboard,
    item: Unit | Exercise | Pattern | None,
) -> list[str]:
    from tum_mcp.course.media.video_teaching import undeclared

    if board.rules < 2:
        return []  # The first rules had no scope checks; such projects rebuild unchanged.
    if unwritten(board.model_dump(mode="json")):
        return []  # Pacing is judged once the outline's placeholders are written.
    errors = _holds(board) + _formula_rate(board) + _intents(board) + undeclared(board, item)
    if item is not None:
        errors += _worked_time(board, item) + _working_shown(board, item)
        errors += _inline_shown(board, item)
    if isinstance(board, ExerciseStoryboard):
        errors += _work_share(board, item if isinstance(item, Exercise) else None)
    return errors
