"""Structural teaching checks for lesson, exercise and Exam pattern videos."""

import re
from itertools import groupby

from tum_mcp.course.content.exam import Pattern
from tum_mcp.course.media.video_content import (
    CURRENT_RULES,
    WORKING_KINDS,
    Beat,
    ExerciseBeat,
    ExerciseStoryboard,
    PatternBeat,
    PatternStoryboard,
    Storyboard,
)

# Arithmetic or a numeric comparison typed as label text ("0.8 x 1 + 0.2 x 0 = 0.8", "1/2").
# An ASCII hyphen between digits is a range, not a subtraction.
CALCULATION = re.compile(
    r"[\d)]\s*[\u00d7*\u00b7+\u2212/]\s*[(\d]|[=<>\u2264\u2265]\s*[\u2212+-]?\d"
)


# Mathematical notation typed as label text: kets and brackets, roots, tensor and sum
# signs, relations, Greek letters, daggers, sub- and superscripts. A lab author wrote a whole
# teleportation derivation as labels ("β₀₀ (|00⟩ + |11⟩) / √2"), which no symbol, working or
# formula check could see.
NOTATION = re.compile(
    r"[\u27e8\u27e9\u2329\u232a\u221a\u2297\u2295\u2211\u220f\u222b\u2264\u2265"
    r"\u2260\u2248\u21a6\u2020\u2080-\u2089\u2070-\u2079"
    r"\u00b2\u00b3\u00b9]|\|[^|\s]+\u27e9"
    # A standalone Greek letter may be an article before a Greek word.
    r"|(?<![\u0370-\u03ff\u1f00-\u1fff])(?![ΟοΗη]\s+[\u0370-\u03ff\u1f00-\u1fff]{2})"
    r"[Α-Ωα-ω](?![\u0370-\u03ff\u1f00-\u1fff])"
)


def screen_errors(
    beats: tuple[Beat, ...] | tuple[ExerciseBeat, ...] | tuple[PatternBeat, ...],
    rules: int = 1,
) -> list[str]:
    errors = [
        f"screen.calculation {beat.key}: '{item.text}' is mathematics; make it a math item "
        "so it is typeset and can transform step by step"
        for beat in beats
        for item in beat.on_screen
        if item.kind == "label" and item.text and CALCULATION.search(item.text)
    ]
    if rules >= 2:
        for beat in beats:
            typed = [
                item.text
                for item in beat.on_screen
                if item.kind == "label"
                and item.text
                and NOTATION.search(item.text)
                and not CALCULATION.search(item.text)
            ]
            if typed:
                listed = ", ".join(f"'{text}'" for text in typed[:3])
                errors.append(
                    f"screen.notation {beat.key}: {listed}{' ...' if len(typed) > 3 else ''} "
                    "is mathematics typed as a label; make each a math item (Typst math holds "
                    'words too: m_2 " controls " X), so its symbols are named and its lines can '
                    "be board steps"
                )
    return errors


# Typst math functions and words that are not symbols a viewer must learn.
FUNCTIONS = frozenset(
    "sqrt frac dot times mat vec sum prod log ln exp sin cos tan arg det lr abs norm root op "
    "upright bold italic arrow cases binom overline hat tilde bar lim max min angle mid in and "
    "or not if else for quad qquad dots cdots ldots diag tr trace mod gcd lcm sign floor ceil "
    "approx eq lt gt le ge ne plus minus pm mp infinity oo partial nabla dagger without union "
    "sect subset supset emptyset forall exists top bot circle star ast prime".split()
)
WORDS = re.compile(r'"[^"]*"|[A-Za-z]+')


def symbolic(typst: str) -> bool:
    """Whether Typst math names something with a letter: a variable, not only numbers,
    operators and functions such as sqrt."""
    return any(not word.startswith('"') and word not in FUNCTIONS for word in WORDS.findall(typst))


def legacy(board: Storyboard | ExerciseStoryboard | PatternStoryboard) -> list[str]:
    """The warning for a storyboard still checked under the first teaching rules."""
    if board.rules >= CURRENT_RULES:
        return []
    return [
        "rules.legacy: this storyboard keeps the first teaching rules, so it rebuilds as it "
        f'was; to revise it, set "rules": {CURRENT_RULES} and pass the current checks '
        "(named symbols, worked lines on screen, each item shown by the sentence that says it)"
    ]


def cue_errors(board: Storyboard | ExerciseStoryboard | PatternStoryboard) -> list[str]:
    """Each on-screen item's `cue` names one of its beat's sentences; under the current rules
    every formula a working beat shows says which sentence speaks it."""
    errors = []
    for beat in board.beats():
        for item in beat.on_screen:
            if item.cue is not None and item.cue > len(beat.narration):
                errors.append(
                    f"cue.range {beat.key}: '{item.key}' has cue {item.cue} but the beat has "
                    f"{len(beat.narration)} sentence(s)"
                )
        if board.rules < 2 or beat.kind not in WORKING_KINDS or not beat.narration:
            continue
        missing = [i.key for i in beat.on_screen if i.kind == "math" and i.cue is None]
        if missing:
            errors.append(
                f"cue.missing {beat.key}: give {', '.join(missing[:4])}"
                f"{' ...' if len(missing) > 4 else ''} a cue, the sentence that says it; the "
                "render checks it is on screen by the end of that sentence"
            )
    return errors


def predict_errors(board: Storyboard | ExerciseStoryboard | PatternStoryboard) -> list[str]:
    """Under the current rules a video asks the viewer to work out at least one step before it
    shows it (generation and retrieval: predicting, then seeing the answer, is remembered
    better than watching), and the next beat shows that step."""
    from tum_mcp.course.media.speech import unwritten

    if board.rules < 2 or unwritten(board.model_dump(mode="json")):
        return []  # Judged once the outline's placeholders are written.
    beats = board.beats()
    asks = [index for index, beat in enumerate(beats) if beat.predict]
    if not asks:
        return [
            "predict.missing: ask the viewer to work out one step before you show it: the "
            'next line, the other branch or the term like the one just shown. Set "predict": '
            "true on the beat whose last sentence asks (and invites the viewer to pause the "
            "video), with pause_s 1-3 while the givens stay on screen; the next beat shows it"
        ]
    errors = []
    for index in asks:
        ask, reveal = beats[index], beats[index + 1] if index + 1 < len(beats) else None
        shared = reveal is not None and {(loc.kind, loc.ref) for loc in ask.locators} & {
            (loc.kind, loc.ref) for loc in reveal.locators
        }
        if not re.search(r"""[?？؟]["'”’»」』)]*\s*$""", ask.narration[-1]):
            errors.append(
                f"predict.ask {ask.key}: the last sentence asks the viewer for the step, as a "
                "question"
            )
        if reveal is None or reveal.kind not in WORKING_KINDS or not shared:
            errors.append(
                f"predict.reveal {ask.key}: the next beat shows the asked step, so it is a "
                "working beat presenting the same part"
            )
    return errors


def symbol_errors(board: Storyboard | ExerciseStoryboard | PatternStoryboard) -> list[str]:
    """A video whose formulas use symbols declares them, each spelling means one thing in a
    chapter, and every declared symbol actually appears in its chapters. The first rules had
    no symbols."""
    from tum_mcp.course.media.speech import PLACEHOLDER
    from tum_mcp.course.media.video_density import formula_lines
    from tum_mcp.course.media.video_parts import occurs

    errors: list[str] = []
    if board.rules < 2:
        return errors
    beats = board.beats()
    lines = sum(formula_lines(beat, lambda item: symbolic(item.typst or "")) for beat in beats)
    if not board.symbols and lines >= 3:
        errors.append(
            "symbols.none: the formulas use symbols but the storyboard declares none; list each "
            "symbol a newcomer must know in `symbols` with its meaning in plain words (outline "
            "seeds them from the source), so the video can colour and name it"
        )
    names = [symbol.name for symbol in board.symbols]
    if len(set(names)) != len(names):
        errors.append("symbols.duplicate: symbol names must be unique")
    everywhere = tuple(chapter.key for chapter in board.chapters)
    for index, first in enumerate(board.symbols):
        for second in board.symbols[index + 1 :]:
            if first.typst.strip() != second.typst.strip():
                continue
            shared = set(first.chapters or everywhere) & set(second.chapters or everywhere)
            if shared:
                errors.append(
                    f"symbols.rebound {first.name}/{second.name}: '{first.typst}' means two "
                    f"things in {', '.join(sorted(shared))}; limit each meaning to its chapters "
                    "with `chapters` and say on screen when the meaning changes"
                )
    math = {
        chapter.key: [
            item.typst or ""
            for beat in chapter.beats
            for item in beat.on_screen
            if item.kind == "math"
        ]
        for chapter in board.chapters
    }
    for symbol in board.symbols:
        scope = [text for key in symbol.chapters or everywhere for text in math.get(key, ())]
        if not any(math.values()) or symbol.typst.startswith(PLACEHOLDER):
            continue
        if not any(occurs(text, symbol.typst) for text in scope):
            where = f" in {', '.join(symbol.chapters)}" if symbol.chapters else ""
            errors.append(
                f"symbols.unused {symbol.name}: no math item{where} contains "
                f"'{symbol.typst}'; spell it exactly as the math items do, or remove it"
            )
    return errors


def undeclared(
    board: Storyboard | ExerciseStoryboard | PatternStoryboard, source: object
) -> list[str]:
    """Every symbol the source explains and the video's formulas show is declared, so the
    video can colour and name it; one declared symbol does not excuse the others."""
    from tum_mcp.course.media.outline import _symbols
    from tum_mcp.course.media.speech import PLACEHOLDER
    from tum_mcp.course.media.video_parts import occurs

    if board.rules < 2 or source is None:
        return []
    dump = getattr(source, "model_dump", None)
    seeded = _symbols(dump(mode="json") if dump else source)
    declared = {symbol.typst.strip() for symbol in board.symbols}
    math = [item.typst or "" for beat in board.beats() for item in beat.on_screen if item.typst]
    missing = [
        f"{item['typst']} ({item['meaning']})"
        for item in seeded
        if not item["typst"].startswith(PLACEHOLDER)
        and item["typst"].strip() not in declared
        and any(occurs(text, item["typst"]) for text in math)
    ]
    if not missing:
        return []
    return [
        f"symbols.undeclared: the formulas show {', '.join(missing[:4])}"
        f"{' ...' if len(missing) > 4 else ''}, which the source explains; declare each in "
        "`symbols` so the video names it before using it"
    ]


def lesson_errors(board: Storyboard) -> list[str]:
    beats = board.beats()
    errors = (
        screen_errors(beats, board.rules)
        + symbol_errors(board)
        + cue_errors(board)
        + predict_errors(board)
    )
    if beats[0].kind != "overview":
        errors.append("lesson.overview: open with an overview showing the problem and its givens")
    if beats[-1].kind != "recap":
        errors.append("lesson.closure: finish by connecting the taught results")
    teaching = [beat for beat in beats if beat.kind not in {"overview", "recap"}]
    if not teaching:
        errors.append("lesson.teaching: the overview and recap need an actual explanation between")
    for beat in teaching:
        if beat.point is None:
            errors.append(
                f"lesson.point {beat.key}: name the knowledge point taught in this section"
            )
    return errors


def pattern_errors(board: PatternStoryboard, pattern: Pattern | None = None) -> list[str]:
    beats = board.beats()
    errors = (
        screen_errors(beats, board.rules)
        + symbol_errors(board)
        + cue_errors(board)
        + predict_errors(board)
    )
    if beats[0].kind != "cue":
        errors.append("pattern.cue: open with when the pattern applies, from its cues")
    if beats[-1].kind != "recap":
        errors.append("pattern.recap: close by listing the workflow steps")
    needs = {"step": "workflow", "case": "case", "pitfall": "pitfall", "example": "example"}
    for beat in beats:
        kinds = {locator.kind for locator in beat.locators}
        if beat.kind in needs and needs[beat.kind] not in kinds:
            errors.append(
                f"pattern.locator {beat.key}: a {beat.kind} beat locates its {needs[beat.kind]}"
            )
        if beat.kind == "step" and not beat.on_screen:
            errors.append(
                f"pattern.apply {beat.key}: show what this step applies (formula, rule or code)"
            )
        if beat.kind == "pitfall" and len(beat.on_screen) < 2:
            errors.append(f"pattern.pitfall {beat.key}: show the wrong working, then the right one")
    if pattern is None:
        return errors
    steps = len(pattern.workflow)
    # A worked example passing through a step does not teach the step itself.
    taught = {loc.ref for beat in beats if beat.kind == "step" for loc in beat.locators}
    taught |= {item.locator.ref for item in board.left_to_page}
    errors.extend(
        f"pattern.step workflow[{i}]: give this step its own step beat"
        for i in range(steps)
        if f"workflow[{i}]" not in taught
    )
    worked: dict[str, list[int]] = {}
    for beat in beats:
        if beat.kind != "example":
            continue
        example = next((loc.ref for loc in beat.locators if loc.kind == "example"), None)
        if example is None:
            continue  # Already reported as pattern.locator above.
        worked.setdefault(example, []).extend(
            int(loc.ref[9:-1]) for loc in beat.locators if loc.kind == "workflow"
        )
    for example, order in worked.items():
        gaps = [f"workflow[{i}]" for i in range(steps) if i not in order]
        if order != sorted(order) or gaps:
            errors.append(
                f"pattern.example {example}: work every workflow step in order"
                + (f" (missing {', '.join(gaps)})" if gaps else "")
            )
    return errors


def exercise_errors(board: ExerciseStoryboard) -> list[str]:
    errors = (
        screen_errors(board.beats(), board.rules)
        + symbol_errors(board)
        + cue_errors(board)
        + predict_errors(board)
    )
    if board.beats()[0].kind != "setup":
        errors.append("exercise.setup: establish the actual problem before solving it")
    groups = groupby(board.chapters, key=lambda chapter: chapter.answer)
    for answer, chapters in groups:
        if answer is None:
            continue
        beats = [beat for chapter in chapters for beat in chapter.beats]
        kinds = [beat.kind for beat in beats]
        required = ("setup", "strategy", "work", "verify", "answer")
        missing = [kind for kind in required if kind not in kinds]
        if missing:
            errors.append(f"exercise.stages {answer.ref}: missing {', '.join(missing)}")
            continue
        first_work = kinds.index("work")
        last_work = len(kinds) - 1 - kinds[::-1].index("work")
        last_verify = len(kinds) - 1 - kinds[::-1].index("verify")
        first_answer = kinds.index("answer")
        if not (
            kinds[0] == "setup"
            and kinds.index("strategy") < first_work
            and last_work < last_verify < first_answer
            and kinds[-1] == "answer"
        ):
            errors.append(
                f"exercise.order {answer.ref}: establish the task, choose a method, "
                "work, verify, then emphasize the result"
            )
    return errors
