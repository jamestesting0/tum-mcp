"""Video Notes contracts: storyboards, records and prepared-content fingerprints."""

import hashlib
import json
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    Discriminator,
    Field,
    JsonValue,
    RootModel,
    Tag,
    field_validator,
    model_validator,
)

from tum_mcp.course.content.exam import ExamContent
from tum_mcp.course.content.exercises import ExerciseContent
from tum_mcp.course.content.study import SourceVersion, StudyContent, Unit
from tum_mcp.course.media.speech import spoken, unwritten
from tum_mcp.course.project.models import Digest, Key
from tum_mcp.settings import Frozen

Stem = Annotated[str, Field(pattern=r"^\d{2,3}_[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=64)]
ChapterKey = Annotated[str, Field(pattern=r"^c\d{2}$")]
BeatKey = Annotated[str, Field(pattern=r"^b\d{2,3}$")]
Language = Annotated[str, Field(pattern=r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")]
Sentence = Annotated[str, Field(min_length=1, max_length=600, pattern=r"^[^\r\n]+$")]
Short = Annotated[str, Field(min_length=1, max_length=150, pattern=r"^[^\r\n]+$")]
Prose = Annotated[str, Field(min_length=1, max_length=600)]
Seconds = Annotated[float, Field(ge=0, le=36000, allow_inf_nan=False)]
Color = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]

# The teaching rules a storyboard is checked, timed and rendered under. 1: the rules before
# named symbols and visible working; a storyboard without `rules` keeps them, so projects made
# earlier rebuild unchanged. 2: the current rules, which `video-notes outline` writes.
CURRENT_RULES = 2
Rules = Literal[1, 2]


@dataclass(frozen=True, slots=True)
class Pace:
    """Planning speech rate and the pauses timing puts around each sentence. `hold` is the
    still screen after each sentence of a beat that works with mathematics, long enough to
    read the line just shown; `policy` marks timing composed under these pauses."""

    words_per_second: float
    lead_in: float
    gap: float
    tail: float
    hold: float | None
    policy: int


# Rules 2 runs 1.15 times faster than the first lab videos (formula narration about 146 words
# a minute, every pause 0.87 times as long): the pace the user chose from sped-up copies.
PACE: dict[int, Pace] = {
    1: Pace(words_per_second=2.33, lead_in=0.25, gap=0.3, tail=0.2, hold=None, policy=1),
    2: Pace(words_per_second=2.45, lead_in=0.22, gap=0.26, tail=0.17, hold=0.87, policy=3),
}
WORKING_KINDS = frozenset(
    {"bridge", "instance", "mechanism", "generalize", "pitfall", "work", "verify", "step", "case"}
    | {"example"}
)


def canonical(value: JsonValue) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _teaching(value: JsonValue) -> JsonValue:
    """Drop provenance and pure diagram layout so only taught meaning is fingerprinted."""
    if isinstance(value, dict):
        kind = value.get("kind")
        result: dict[str, JsonValue] = {}
        for key, item in value.items():
            if key == "sources":
                continue
            if kind == "diagram" and key == "nodes" and isinstance(item, list):
                result[key] = [
                    {k: v for k, v in node.items() if k not in {"row", "col", "shape"}}
                    if isinstance(node, dict)
                    else node
                    for node in item
                ]
                continue
            result[key] = _teaching(item)
        return result
    if isinstance(value, list):
        return [_teaching(item) for item in value]
    return value


def semantic_hash(unit: Unit) -> str:
    value = unit.model_dump(
        mode="json", exclude_none=True, exclude={"path", "label", "minutes", "sources", "explore"}
    )
    return sha256(canonical(_teaching(value)))


def fingerprint(value: Frozen) -> str:
    return sha256(canonical(_teaching(value.model_dump(mode="json", exclude_none=True))))


def unit_revision(unit: Unit) -> str:
    from tum_mcp.course.app.build import unit_revision as app_revision

    return app_revision(unit)


# How each kind of part is addressed: a Study unit's block or item, an exercise's statement,
# guide step or answer, an Exam pattern's parts, or a whole cheatsheet concept.
LOCATOR_REFS = {
    "block": r"blocks\[(\d|[1-3]\d)\]",
    "summary": r"summary",
    "statement": r"statement\[\d{1,2}\]",
    "answer": r"answers\[\d{1,2}\]",
    "cue": r"cues\[\d{1,2}\]",
    "workflow": r"workflow\[\d{1,2}\]",
    "case": r"workflow\[\d{1,2}\]\.cases\[\d\]",
    "marking": r"marking",
    "pitfall": r"pitfalls\[\d{1,2}\]",
    "variation": r"variations\[\d{1,2}\]",
    "example": r"examples\[\d\]",
}


class Locator(Frozen):
    """One part of the source item a beat or chapter presents, with the fingerprint of the
    part as `sources` printed it. A changed part makes the locator stale."""

    kind: Literal[
        "block",
        "flashcard",
        "question",
        "objective",
        "summary",
        "concept",
        "pattern",
        "statement",
        "step",
        "answer",
        "cue",
        "workflow",
        "case",
        "marking",
        "pitfall",
        "variation",
        "example",
    ]
    ref: Annotated[str, Field(min_length=1, max_length=120)]
    fingerprint: Digest

    @model_validator(mode="after")
    def reference(self) -> "Locator":
        pattern = LOCATOR_REFS.get(self.kind, r"[a-z0-9][a-z0-9_.-]{0,99}")
        if re.fullmatch(pattern, self.ref) is None:
            raise ValueError(f"A {self.kind} locator does not use ref '{self.ref}'.")
        return self


def _no_typst_code(value: str) -> str:
    # `#` switches Typst math into code mode (#import, #read, #image, #include, ...).
    if "#" in value:
        raise ValueError("Typst math may not contain '#' code expressions.")
    return value


TypstMath = Annotated[str, Field(min_length=1, max_length=600)]


class OnScreen(Frozen):
    """One thing on screen, with its own kind: a short `label`, `math` written in Typst (keep
    the Study block's LaTeX in `source_latex`), a `number` that can count, or `code`.
    Mathematics is never a label. `cue` is the narration sentence (1 for the first) of the
    beat listing the item that says it: the render checks the item is on screen by the end of
    that sentence, so nothing is said before it can be seen."""

    key: Key
    kind: Literal["label", "math", "number", "code"]
    cue: int | None = Field(default=None, ge=1, le=12)
    # Givens can be visible early. An answer must wait for its own sentence.
    reveal: bool = Field(default=False, exclude_if=lambda value: not value)
    text: Short | None = None
    typst: TypstMath | None = None
    source_latex: Annotated[str, Field(min_length=1, max_length=5000)] | None = None
    value: float | None = Field(default=None, allow_inf_nan=False, ge=-1e12, le=1e12)
    decimals: int = Field(default=0, ge=0, le=6)
    unit: Annotated[str, Field(max_length=20, pattern=r"^[^\r\n]*$")] = ""
    code: Annotated[str, Field(min_length=1, max_length=4000)] | None = None
    language: Annotated[str, Field(pattern=r"^[a-z0-9+#-]{1,30}$")] | None = None

    @field_validator("typst")
    @classmethod
    def safe_typst(cls, value: str | None) -> str | None:
        return None if value is None else _no_typst_code(value)

    @model_validator(mode="after")
    def shape(self) -> "OnScreen":
        if self.reveal and self.cue is None:
            raise ValueError("Give a reveal the cue that first explains its result.")
        present = {
            "label": self.text is not None,
            "math": self.typst is not None,
            "number": self.value is not None,
            "code": self.code is not None and self.language is not None,
        }
        if not present[self.kind] or any(v for k, v in present.items() if k != self.kind):
            raise ValueError(f"On-screen {self.kind} items need exactly their own fields.")
        if self.source_latex is not None and self.kind != "math":
            raise ValueError("Only math items carry source_latex.")
        if self.code is not None:
            lines = self.code.split("\n")
            if len(lines) > 40 or any(len(line) > 100 or "\r" in line for line in lines):
                raise ValueError("Code items allow 40 lines of at most 100 characters.")
        return self


class SymbolMeaning(Frozen):
    """A symbol the video's mathematics uses and what it stands for here, in plain words. The
    renderer colours every occurrence of `typst` in math items; `self.name(formula, name)`
    writes the meaning beside the term and `self.legend(...)` keeps a list on screen. Name each
    symbol on screen before or when it is first used. `chapters` limits a symbol to some
    chapters, so one letter may mean something else elsewhere (amplitudes, then angles)."""

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,30}$")]
    typst: Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[^#\r\n]+$")]
    meaning: Short
    chapters: tuple[ChapterKey, ...] = Field(default=(), max_length=12)


class Concept(Frozen):
    """A term the narration relies on and how the video makes it known before it is said: a
    `new` concept is taught in `beat` (a picture that builds it, then the plain meaning, then
    the formal statement); a `recall` concept, taught in an earlier lecture or course, gets a
    short visual refresher in `beat`; an `assumed` one is school-level background the viewer
    certainly has (a fraction, a matrix times a vector). `said` lists other spellings of the
    same term (normalized for normalization), never another concept: each concept the
    narration uses is declared and taught on its own."""

    term: Short
    meaning: Short
    kind: Literal["new", "recall", "assumed"]
    beat: BeatKey | None = None
    said: tuple[Short, ...] = Field(default=(), max_length=6)
    # The Study unit that teaches a recalled concept, so "Key ideas" links to its lesson and
    # video even when the course defines no term block for it (orthonormal, eigenvalue).
    unit: Key | None = None


# A long unit becomes a series of short videos, one mechanism each: part 1, 2, ...
SeriesPart = Annotated[int, Field(ge=1, le=6)]


SpeechSpeed = Annotated[float, Field(strict=True, ge=0.76, le=1.0, allow_inf_nan=False)]


class Beat(Frozen):
    """One moment of a lesson video: what is said, what is shown and which unit parts it
    presents. Open with an `overview`, close with a `recap`; every teaching beat names its
    knowledge `point`. A `question` beat pauses on one of the unit's practice questions.
    Each `narration` sentence becomes one audio file with timed captions: one idea, under about
    25 words, symbols written as they are spoken."""

    key: BeatKey
    kind: Literal[
        "overview",
        "hook",
        "bridge",
        "instance",
        "mechanism",
        "generalize",
        "pitfall",
        "question",
        "recap",
    ]
    point: Short | None = None
    narration: tuple[Sentence, ...] = Field(default=(), max_length=12)
    speech_speed: SpeechSpeed | None = Field(default=None, exclude_if=lambda value: value is None)
    pause_s: float = Field(default=0, ge=0, le=10, allow_inf_nan=False)
    on_screen: tuple[OnScreen, ...] = Field(default=(), max_length=40)
    locators: tuple[Locator, ...] = Field(min_length=1, max_length=20)
    question: Key | None = None
    intent: Prose
    layout_waiver: Annotated[str, Field(min_length=10, max_length=300)] | None = None
    # The viewer works out this step before it is shown: the last sentence asks and invites a
    # pause, the screen holds the givens for `pause_s` (1-3 s) with a "Pause and try it" badge,
    # and the next beat shows the step. A viewer who wants to try pauses the video.
    predict: bool = False

    @model_validator(mode="after")
    def timing(self) -> "Beat":
        if not self.narration and self.pause_s < 0.5:
            raise ValueError("A beat without narration needs an intentional pause of 0.5 s+.")
        if self.predict and (not self.narration or not 1 <= self.pause_s <= 3):
            raise ValueError(
                "A predict beat asks in its narration and holds 1-3 s; the viewer pauses the "
                "video to work it out."
            )
        if self.kind == "question":
            if self.question is None or self.pause_s < 2:
                raise ValueError("Question beats name an existing question and pause 2-10 s.")
        elif self.question is not None:
            raise ValueError("Only question beats reference a practice question.")
        return self


class Chapter(Frozen):
    """One section of a lesson video. Its title labels the seek bar, so it names what the
    section does in a few words (\"Bayes' rule on the test result\", not \"Part 2\")."""

    key: ChapterKey
    title: Short
    beats: tuple[Beat, ...] = Field(min_length=1, max_length=40)


class PageLeft(Frozen):
    """A required part the video does not present, with why the page serves it better: a long
    table, a proof to read at one's own pace, a list to look up. Length alone is no reason.
    `part` names the video of this unit's series that teaches it instead."""

    locator: Locator
    reason: Annotated[str, Field(min_length=10, max_length=300)]
    part: SeriesPart | None = None


class Storyboard(Frozen):
    """A video of one Study unit. Every block and objective is presented by a beat or listed in
    `left_to_page`; `video-notes outline` writes a draft that holds this by construction."""

    schema_version: Literal[1] = 1
    rules: Rules = 1
    video: Stem
    unit: Key
    part: SeriesPart = 1
    unit_hash: Digest
    title: Short
    language: Language
    objectives: tuple[Key, ...] = Field(min_length=1, max_length=12)
    symbols: tuple[SymbolMeaning, ...] = Field(default=(), max_length=40)
    concepts: tuple[Concept, ...] = Field(default=(), max_length=40)
    chapters: tuple[Chapter, ...] = Field(min_length=1, max_length=12)
    left_to_page: tuple[PageLeft, ...] = Field(default=(), max_length=60)

    @model_validator(mode="after")
    def unique(self) -> "Storyboard":
        chapters = [chapter.key for chapter in self.chapters]
        beats = [beat.key for beat in self.beats()]
        screens = [item.key for beat in self.beats() for item in beat.on_screen]
        if len(set(chapters)) != len(chapters) or chapters != sorted(chapters):
            raise ValueError("Chapter keys must be unique and in ascending order.")
        if len(set(beats)) != len(beats) or beats != sorted(beats, key=lambda k: int(k[1:])):
            raise ValueError("Beat keys must be unique and ascend across the video.")
        if len(set(screens)) != len(screens) or len(screens) > 300:
            raise ValueError("On-screen keys must be unique across the video (max 300).")
        if len(beats) > 480:
            raise ValueError("A video supports at most 480 beats.")
        if len(set(self.objectives)) != len(self.objectives):
            raise ValueError("Covered objectives must be unique.")
        return self

    def beats(self) -> tuple[Beat, ...]:
        return tuple(beat for chapter in self.chapters for beat in chapter.beats)

    def screen(self) -> dict[str, OnScreen]:
        return {item.key: item for beat in self.beats() for item in beat.on_screen}


class StoryboardReport(Frozen):
    video: Stem
    unit: Key | None = None
    exercise: "ExerciseRef | None" = None
    pattern: Key | None = None
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    estimated_seconds: float
    words: int


def _resolve(unit: Unit, locator: Locator) -> Frozen | str | None:
    match locator.kind:
        case "block":
            index = int(locator.ref[7:-1])
            return unit.blocks[index] if index < len(unit.blocks) else None
        case "flashcard":
            return next((item for item in unit.flashcards if item.key == locator.ref), None)
        case "question":
            return next((item for item in unit.questions if item.key == locator.ref), None)
        case "objective":
            return next((item for item in unit.objectives if item.key == locator.ref), None)
        case "summary":
            return unit.summary
        case _:
            return None


def locator_fingerprint(unit: Unit, locator: Locator) -> str | None:
    value = _resolve(unit, locator)
    if value is None:
        return None
    if isinstance(value, str):
        return sha256(canonical(value))
    return fingerprint(value)


def reads_math(beat: "Beat | ExerciseBeat | PatternBeat") -> bool:
    """Whether a beat works with mathematics on screen, so each sentence is followed by a
    reading hold."""
    return beat.kind in WORKING_KINDS and any(item.kind == "math" for item in beat.on_screen)


def gaps(beat: "Beat | ExerciseBeat | PatternBeat", rules: int) -> tuple[float, float]:
    """The pause between sentences and after the last one."""
    pace = PACE[rules]
    if pace.hold is not None and reads_math(beat):
        return pace.hold, pace.hold
    return pace.gap, pace.tail


def beat_seconds(beat: "Beat | ExerciseBeat | PatternBeat", rules: int = CURRENT_RULES) -> float:
    """A beat's planned length before audio exists, at the planning speech rate."""
    pace = PACE[rules]
    between, tail = gaps(beat, rules)
    spoken = sum(len(s.split()) for s in beat.narration) / pace.words_per_second
    pauses = between * max(0, len(beat.narration) - 1)
    return (pace.lead_in + tail if beat.narration else 0) + spoken + pauses + beat.pause_s


def estimate_seconds(
    storyboard: "Storyboard | ExerciseStoryboard | PatternStoryboard",
) -> tuple[float, int]:
    words = sum(len(s.split()) for beat in storyboard.beats() for s in beat.narration)
    seconds = sum(beat_seconds(beat, storyboard.rules) for beat in storyboard.beats())
    return round(seconds, 1), words


def check_storyboard(storyboard: Storyboard, content: StudyContent) -> StoryboardReport:
    from tum_mcp.course.media.video_concepts import concept_errors, notation_warnings
    from tum_mcp.course.media.video_density import density_errors
    from tum_mcp.course.media.video_teaching import legacy, lesson_errors

    errors = lesson_errors(storyboard) + unwritten(storyboard.model_dump(mode="json"))
    warnings: list[str] = legacy(storyboard) + notation_warnings(storyboard)
    unit = next((item for item in content.units if item.key == storyboard.unit), None)
    errors += density_errors(storyboard, unit) + concept_errors(
        storyboard, content.definitions(), warnings=warnings
    )
    known = {item.key for item in content.units}
    errors += [
        f"concepts.unit '{concept.term}': no Study unit '{concept.unit}'"
        for concept in storyboard.concepts
        if concept.unit is not None and concept.unit not in known
    ]
    if unit is None:
        errors.append(f"unit.missing: prepared content has no unit '{storyboard.unit}'")
    else:
        if storyboard.unit_hash != semantic_hash(unit):
            errors.append(
                "unit.stale: the unit's teaching changed since this storyboard was planned; "
                "re-read it and update unit_hash only after revising affected beats"
            )
        objectives = {item.key for item in unit.objectives}
        questions = {item.key: item for item in unit.questions}
        cards = {item.key: item for item in unit.flashcards}
        mapped: set[str] = set()
        for beat in storyboard.beats():
            for locator in beat.locators:
                actual = locator_fingerprint(unit, locator)
                if actual is None:
                    errors.append(f"locator.missing {beat.key}: {locator.kind} {locator.ref}")
                elif actual != locator.fingerprint:
                    errors.append(f"locator.changed {beat.key}: {locator.kind} {locator.ref}")
                if locator.kind == "objective":
                    mapped.add(locator.ref)
                elif locator.kind == "question" and locator.ref in questions:
                    mapped.add(questions[locator.ref].objective)
                elif locator.kind == "flashcard" and locator.ref in cards:
                    mapped.add(cards[locator.ref].objective)
            if beat.question is not None and beat.question not in questions:
                errors.append(f"question.missing {beat.key}: {beat.question}")
        for key in storyboard.objectives:
            if key not in objectives:
                errors.append(f"objective.missing: {key}")
            elif key not in mapped:
                errors.append(f"objective.unmapped: {key} has no beat locator")
        errors.extend(_coverage(unit, storyboard, mapped))
    for chapter in storyboard.chapters:
        for index, beat in enumerate(chapter.beats):
            found, notes = spoken(beat.key, beat.narration, opens=index == 0)
            errors.extend(found)
            warnings.extend(notes)
    seconds, words = estimate_seconds(storyboard)
    return StoryboardReport(
        video=storyboard.video,
        unit=storyboard.unit,
        errors=tuple(errors),
        warnings=tuple(warnings),
        estimated_seconds=seconds,
        words=words,
    )


def _coverage(unit: Unit, storyboard: Storyboard, objectives: set[str]) -> list[str]:
    from tum_mcp.course.media.sources import missing

    shown = {(loc.kind, loc.ref) for beat in storyboard.beats() for loc in beat.locators}
    shown |= {("objective", key) for key in objectives}
    left = {(item.locator.kind, item.locator.ref) for item in storyboard.left_to_page}
    errors = [
        f"locator.changed left_to_page: {item.locator.kind} {item.locator.ref}"
        for item in storyboard.left_to_page
        if locator_fingerprint(unit, item.locator) != item.locator.fingerprint
    ]
    if gaps := missing(unit, shown, left):
        errors.append(
            "coverage.missing: "
            + ", ".join(gaps)
            + "; present them or leave them to the page with a reason"
        )
    return errors


# The longest lesson video, in planned seconds, and the most new concepts it teaches; a unit
# with more becomes a series.
MAX_LESSON_SECONDS = 720
MAX_NEW_CONCEPTS = 6

# Why a part may stay on the page instead of in a video of the series, by what the part is:
# a worked part that repeats one a video teaches, a proof to read at one's own pace, a table,
# listing or formula to look up. Anything else a unit teaches belongs to a part of its
# series. A lab author sent a whole lecture's blocks to the page as "reference:".
PAGE_REASONS = ("repeat:", "proof:", "table:", "list:", "reference:")
PAGE_KINDS = {
    "derivation": ("proof:", "repeat:"),
    "example": ("repeat:",),
    "walkthrough": ("repeat:",),
    "table": ("table:", "reference:"),
    "grid": ("table:", "reference:"),
    "code": ("reference:",),
    "files": ("reference:",),
    "formula": ("reference:",),
    "text": ("list:",),
}


def symbol_drift(storyboard: "Storyboard", earlier: list[tuple[str, "Storyboard"]]) -> list[str]:
    """A letter keeps its meaning across a course's concept videos, which are watched in order.
    An independent review of a lab series found α a weight in the first video and a phase in
    the second's legend, θ a tilt and then a rotation angle: the newcomer kept the first."""
    if storyboard.rules < 2:
        return []

    def glyph(symbol: SymbolMeaning) -> str:
        return re.sub(r"\s+", "", symbol.typst)

    def same(text: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()

    errors = []
    for symbol in storyboard.symbols:
        seen = [(stem, s.meaning) for stem, other in earlier for s in other.symbols
                if glyph(s) == glyph(symbol)]  # fmt: skip
        here = same(symbol.meaning)
        # A refinement keeps the meaning: "weight of zero in the input" for "weight of zero".
        if seen and not any(
            f" {same(m)} " in f" {here} " or f" {here} " in f" {same(m)} " for _, m in seen
        ):
            stem, meaning = seen[0]
            errors.append(
                f"symbols.series '{symbol.typst}' means '{meaning}' in {stem}, watched before "
                f"this video; here '{symbol.meaning}'. Keep that meaning (same words) or use "
                "another letter"
            )
    return errors


def series_errors(
    storyboard: Storyboard,
    parts: int,
    siblings: dict[int, "Storyboard | None"],
    unit: Unit | None = None,
) -> tuple[list[str], list[str]]:
    """A long unit is a series of videos, one mechanism each: every block or objective a part
    leaves to the page names the part that teaches it, or why the page serves it better."""
    errors: list[str] = []
    warnings: list[str] = []
    if storyboard.rules < 2 or unwritten(storyboard.model_dump(mode="json")):
        return errors, warnings  # Judged once the outline's placeholders are written.
    # How to split, spelled out: a lab author that did not see the route made its own videos
    # outside Video Notes instead.
    split = (
        f'. To split part {storyboard.part}, set "parts": N for unit {storyboard.unit} '
        "in the selection file, using the new total. Run "
        "`tum-mcp video-notes plan PROJECT --selection FILE`, then `video-notes outline` each "
        "new stem. Update the part references across the series"
    )
    seconds, _ = estimate_seconds(storyboard)
    if seconds > MAX_LESSON_SECONDS:
        from tum_mcp.course.media.video_density import reading_time_hint

        # A plan-only lab trial wrote a 46-beat, 17-minute lecture video; attention falls off
        # well before that. A long unit is a series of shorter videos, one mechanism each.
        errors.append(
            f"series.length: {seconds - MAX_LESSON_SECONDS:.1f} s over the planned limit. "
            f"Allow at most {MAX_LESSON_SECONDS // 60} planned minutes per part. "
            "Remove repetition where possible. If the worked steps need more time, "
            "split where the question changes" + split + reading_time_hint(storyboard)
        )
    new = [concept.term for concept in storyboard.concepts if concept.kind == "new"]
    if len(new) > MAX_NEW_CONCEPTS:
        # Shortening the narration met a time limit and made the video harder (lab vq14); the
        # number of new ideas is what overloads a first-time viewer, and it cannot be cut.
        errors.append(
            f"series.load: teaches {len(new)} new concepts ({', '.join(new[:8])}); a video "
            f"teaches at most {MAX_NEW_CONCEPTS}. Make the unit a series and teach the rest in "
            "the next part, where these are recalled" + split
        )
    if storyboard.part > parts:
        errors.append(f"series.part: the plan makes this unit a series of {parts} video(s)")
    presented = {loc.ref for beat in storyboard.beats() for loc in beat.locators}
    taught = {beat.key for beat in storyboard.beats() if beat.kind not in {"overview", "recap"}}
    deferred_proofs: list[str] = []
    groups = []
    if unit is not None:
        from tum_mcp.course.media.outline import sections

        groups = sections(unit)
    for item in storyboard.left_to_page:
        where = f"{item.locator.kind} {item.locator.ref}"
        index = int(item.locator.ref[7:-1]) if item.locator.kind == "block" else -1
        section = next((group for group in groups if index in group), [])
        if (
            item.part is None
            and unit is not None
            and 0 <= index < len(unit.blocks)
            and unit.blocks[index].kind == "derivation"
            and any(f"blocks[{other}]" in presented for other in section)
        ):
            # A title or a stated result cannot stand in for the section's working.
            alternatives = {
                f"blocks[{i}]"
                for i in section
                if i != index
                and (
                    unit.blocks[i].kind in {"walkthrough", "derivation"}
                    or (unit.blocks[i].kind == "example" and unit.blocks[i].steps)
                )
            }
            worked = {
                beat.key
                for beat in storyboard.beats()
                if beat.kind in WORKING_KINDS
                and any(loc.ref in alternatives for loc in beat.locators)
            }
            if not worked or (
                item.reason.lower().startswith("repeat:")
                and not worked.intersection(re.findall(r"\bb\d{2,3}\b", item.reason))
            ):
                errors.append(
                    f"series.derivation {where}: show the derivation or teach the section's "
                    "worked example, walkthrough or other derivation. For repeat: cite that "
                    "beat. Otherwise teach the section in another part (`part`)."
                )
                continue
            if item.reason.lower().startswith("proof:"):
                deferred_proofs.append(item.locator.ref)
        if item.part is None:
            kind = (
                unit.blocks[index].kind
                if unit is not None and 0 <= index < len(unit.blocks)
                else None
            )
            allowed = PAGE_KINDS.get(kind, ()) if unit is not None else PAGE_REASONS
            if item.locator.kind in {"block", "objective"} and not item.reason.lower().startswith(
                allowed or ("\0",)
            ):
                fits = ", ".join(f"'{reason}'" for reason in allowed) or "none"
                errors.append(
                    f"series.left {where}: teach it here or give `part`, the video of this "
                    "unit's series that teaches it (select the unit with more `parts` when "
                    f"one video cannot); page reasons that fit a {kind or item.locator.kind}: "
                    f"{fits}" + split
                )
            elif item.reason.lower().startswith("repeat:") and not taught.intersection(
                re.findall(r"\bb\d{2,3}\b", item.reason)
            ):
                warnings.append(
                    f"series.repeat {where}: name the beat (e.g. b03) that already shows "
                    "the same inputs, decisive steps and result. If only the result repeats, "
                    "bring the missing steps into the video."
                )
            continue
        if item.part == storyboard.part or item.part > parts:
            errors.append(
                f"series.part {where}: part {item.part} is not another video of this unit's "
                f"series of {parts}"
            )
            continue
        other = siblings.get(item.part)
        if other is None:
            warnings.append(f"series.pending {where}: part {item.part} has no storyboard yet")
        elif not any(
            (loc.kind, loc.ref) == (item.locator.kind, item.locator.ref)
            for beat in other.beats()
            for loc in beat.locators
        ):
            errors.append(f"series.uncovered {where}: part {item.part} does not present it")
    if deferred_proofs and unit is not None:
        # A companion example can meet an application objective while losing a proof.
        # Only the author can judge equivalence, especially across languages.
        goals = [o.text for o in unit.objectives if o.key in storyboard.objectives]
        if goals:
            warnings.append(
                f"series.proof {', '.join(deferred_proofs)}: compare the working kept in "
                "the video with each task below. Keep supplementary proofs on the page. "
                "If the student must derive or prove a result, show the reasoning here "
                "or in another part. A single example may only show how to apply it.\n"
                + "\n".join(f"- {goal}" for goal in goals)
            )
    return errors, warnings


def transcript(storyboard: "Storyboard | ExerciseStoryboard") -> str:
    lines = [storyboard.title, ""]
    for chapter in storyboard.chapters:
        lines.append(chapter.title)
        spoken = " ".join(s for beat in chapter.beats for s in beat.narration)
        lines.extend((spoken or "(No narration.)", ""))
    return "\n".join(lines).rstrip() + "\n"


def slug(title: str, fallback: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", ascii_text.lower())
    value = "-".join(words)[:40].strip("-")
    return value or re.sub(r"[^a-z0-9]+", "-", fallback).strip("-")[:40] or "video"


class PlannedVideo(Frozen):
    unit: Key
    part: SeriesPart = 1
    decision: Literal["video", "text-first"]
    reason: Prose
    stem: Stem | None = None

    @model_validator(mode="after")
    def stem_for_video(self) -> "PlannedVideo":
        if (self.decision == "video") != (self.stem is not None):
            raise ValueError("Only planned videos carry a stem.")
        return self


class ExerciseRef(Frozen):
    set: Key
    exercise: Key

    @property
    def key(self) -> str:
        return f"{self.set}/{self.exercise}"


class ExerciseSelection(Frozen):
    """An exercise with `video` or `text-first` and why. An exercise the student asked for is
    never text-first for being text-heavy."""

    exercise: ExerciseRef
    decision: Literal["video", "text-first"]
    reason: Prose


class PlannedExerciseVideo(ExerciseSelection):
    stem: Stem | None = None

    @model_validator(mode="after")
    def stem_for_video(self) -> "PlannedExerciseVideo":
        if (self.decision == "video") != (self.stem is not None):
            raise ValueError("Only planned videos carry a stem.")
        return self


class PatternSelection(Frozen):
    """An Exam pattern with `video` or `text-first` and why. A method with steps and cases
    earns a video; a single lookup rule stays text-first."""

    pattern: Key
    decision: Literal["video", "text-first"]
    reason: Prose


class PlannedPatternVideo(PatternSelection):
    stem: Stem | None = None

    @model_validator(mode="after")
    def stem_for_video(self) -> "PlannedPatternVideo":
        if (self.decision == "video") != (self.stem is not None):
            raise ValueError("Only planned videos carry a stem.")
        return self


class ExerciseLocator(Frozen):
    """A part of the exercise, copied with its fingerprint from `video-notes exercise`:
    `statement[N]`, a guide step key, `answers[N]`, `notes[N]` or a `unit[/block]`
    prerequisite the solution uses."""

    kind: Literal["statement", "step", "answer", "solution_note", "prerequisite"]
    ref: Annotated[str, Field(min_length=1, max_length=120)]
    fingerprint: Digest

    @model_validator(mode="after")
    def reference(self) -> "ExerciseLocator":
        patterns = {
            "statement": r"statement\[\d{1,2}\]",
            "answer": r"answers\[\d{1,2}\]",
            "solution_note": r"notes\[\d{1,2}\]",
            "step": r"[a-z0-9][a-z0-9_.-]{0,99}",
            "prerequisite": r"[a-z0-9][a-z0-9_.-]{0,99}(?:/[a-z0-9][a-z0-9_.-]{0,99})?",
        }
        if re.fullmatch(patterns[self.kind], self.ref) is None:
            raise ValueError(f"Invalid {self.kind} source address.")
        return self


class ExerciseBeat(Frozen):
    """One moment of a worked solution. Each part runs `setup`, `strategy` (the method and
    why it fits), `work` (one operation per beat, with the rule that permits it), `verify` and
    `answer`, which emphasizes the result. Each `narration`
    sentence becomes one audio file with timed captions: one idea, under about 25 words, symbols
    written as they are spoken."""

    key: BeatKey
    kind: Literal["setup", "strategy", "work", "verify", "answer"]
    narration: tuple[Sentence, ...] = Field(default=(), max_length=12)
    speech_speed: SpeechSpeed | None = Field(default=None, exclude_if=lambda value: value is None)
    pause_s: float = Field(default=0, ge=0, le=10, allow_inf_nan=False)
    on_screen: tuple[OnScreen, ...] = Field(default=(), max_length=40)
    locators: tuple[ExerciseLocator, ...] = Field(min_length=1, max_length=20)
    intent: Prose
    layout_waiver: Annotated[str, Field(min_length=10, max_length=300)] | None = None
    # The viewer works out this step before it is shown: the last sentence asks and invites a
    # pause, the screen holds the givens for `pause_s` (1-3 s) with a "Pause and try it" badge,
    # and the next beat shows the step. A viewer who wants to try pauses the video.
    predict: bool = False

    @model_validator(mode="after")
    def timing(self) -> "ExerciseBeat":
        if not self.narration and self.pause_s < 0.5:
            raise ValueError("A beat without narration needs an intentional pause of 0.5 s+.")
        if self.predict and (not self.narration or not 1 <= self.pause_s <= 3):
            raise ValueError(
                "A predict beat asks in its narration and holds 1-3 s; the viewer pauses the "
                "video to work it out."
            )
        return self


class ExerciseChapter(Frozen):
    """One section of a worked solution. `answer` names the part it solves (none for a shared
    setup); several chapters may solve one part, and parts keep their original order."""

    key: ChapterKey
    title: Short
    answer: ExerciseLocator | None = None
    beats: tuple[ExerciseBeat, ...] = Field(min_length=1, max_length=40)


class ExercisePageLeft(Frozen):
    """A statement part, guide step or answer the video does not present, with why the page
    serves it better. Length alone is no reason."""

    locator: ExerciseLocator
    reason: Annotated[str, Field(min_length=10, max_length=300)]


class ExerciseStoryboard(Frozen):
    """A worked-solution video of one exercise: each part's setup, method, working and answer.
    Every statement part, guide step and answer is presented by a beat or listed in
    `left_to_page`."""

    schema_version: Literal[1] = 1
    rules: Rules = 1
    video: Stem
    exercise: ExerciseRef
    exercise_hash: Digest
    title: Short
    language: Language
    answers: tuple[ExerciseLocator, ...] = Field(min_length=1, max_length=50)
    symbols: tuple[SymbolMeaning, ...] = Field(default=(), max_length=40)
    concepts: tuple[Concept, ...] = Field(default=(), max_length=40)
    chapters: tuple[ExerciseChapter, ...] = Field(min_length=1, max_length=99)
    left_to_page: tuple[ExercisePageLeft, ...] = Field(default=(), max_length=60)

    def beats(self) -> tuple[ExerciseBeat, ...]:
        return tuple(beat for chapter in self.chapters for beat in chapter.beats)

    def screen(self) -> dict[str, OnScreen]:
        return {item.key: item for beat in self.beats() for item in beat.on_screen}

    @model_validator(mode="after")
    def coverage(self) -> "ExerciseStoryboard":
        chapters = [chapter.key for chapter in self.chapters]
        beats = [beat.key for beat in self.beats()]
        screens = [item.key for beat in self.beats() for item in beat.on_screen]
        if len(set(chapters)) != len(chapters) or chapters != sorted(chapters):
            raise ValueError("Chapter keys must be unique and in ascending order.")
        if len(set(beats)) != len(beats) or beats != sorted(beats, key=lambda k: int(k[1:])):
            raise ValueError("Beat keys must be unique and ascend across the video.")
        if len(set(screens)) != len(screens) or len(screens) > 300:
            raise ValueError("On-screen keys must be unique across the video (max 300).")
        if any(a.kind != "answer" for a in self.answers) or [a.ref for a in self.answers] != [
            f"answers[{i}]" for i in range(len(self.answers))
        ]:
            raise ValueError("Required answers must be the ordered original answer locators.")
        if len(beats) > 480:
            raise ValueError("A video supports at most 480 beats.")
        mapped = []
        for chapter in self.chapters:
            if chapter.answer is None:
                if mapped:
                    raise ValueError("Only initial shared setup chapters may omit an answer.")
                continue
            if chapter.answer not in self.answers:
                raise ValueError("Chapter answer must match a required answer locator.")
            if not mapped or mapped[-1] != chapter.answer:
                mapped.append(chapter.answer)
        if tuple(mapped) != self.answers:
            raise ValueError(
                "Chapters must cover every answer in original order without returning."
            )
        used = [locator for beat in self.beats() for locator in beat.locators]
        if any(answer not in used for answer in self.answers):
            raise ValueError("Every required answer needs a beat locator.")
        return self


class PatternBeat(Frozen):
    """One moment of a pattern video. A `cue` says when the pattern applies; a `step` shows
    what that workflow step applies (its formula, rule or code) on screen; a `case` names what
    the student sees and the move it calls for; an `example` beat works one workflow step of a
    worked example; a `pitfall` shows the wrong working, then the right one, and why; the
    `recap` lists the steps. Each `narration`
    sentence becomes one audio file with timed captions: one idea, under about 25 words, symbols
    written as they are spoken."""

    key: BeatKey
    kind: Literal["cue", "step", "case", "example", "pitfall", "recap"]
    narration: tuple[Sentence, ...] = Field(default=(), max_length=12)
    speech_speed: SpeechSpeed | None = Field(default=None, exclude_if=lambda value: value is None)
    pause_s: float = Field(default=0, ge=0, le=10, allow_inf_nan=False)
    on_screen: tuple[OnScreen, ...] = Field(default=(), max_length=40)
    locators: tuple[Locator, ...] = Field(min_length=1, max_length=20)
    intent: Prose
    layout_waiver: Annotated[str, Field(min_length=10, max_length=300)] | None = None
    # The viewer works out this step before it is shown: the last sentence asks and invites a
    # pause, the screen holds the givens for `pause_s` (1-3 s) with a "Pause and try it" badge,
    # and the next beat shows the step. A viewer who wants to try pauses the video.
    predict: bool = False

    @model_validator(mode="after")
    def timing(self) -> "PatternBeat":
        if not self.narration and self.pause_s < 0.5:
            raise ValueError("A beat without narration needs an intentional pause of 0.5 s+.")
        if self.predict and (not self.narration or not 1 <= self.pause_s <= 3):
            raise ValueError(
                "A predict beat asks in its narration and holds 1-3 s; the viewer pauses the "
                "video to work it out."
            )
        return self


class PatternChapter(Frozen):
    """One stage of a pattern video: when it applies, the method, a worked example, the
    pitfalls or the recap. A worked example that shows a new case gets its own chapter."""

    key: ChapterKey
    title: Short
    beats: tuple[PatternBeat, ...] = Field(min_length=1, max_length=40)


class PatternStoryboard(Frozen):
    """A video of one Exam pattern: when it applies, each workflow step with what it applies,
    each case of a decision step, a worked example through every step, each pitfall and a recap.
    Every required part is presented by a beat or listed in `left_to_page`; a second worked
    example that shows no new case goes to the page as "repeats case N"."""

    schema_version: Literal[1] = 1
    rules: Rules = 1
    video: Stem
    pattern: Key
    pattern_hash: Digest
    title: Short
    language: Language
    symbols: tuple[SymbolMeaning, ...] = Field(default=(), max_length=40)
    concepts: tuple[Concept, ...] = Field(default=(), max_length=40)
    chapters: tuple[PatternChapter, ...] = Field(min_length=1, max_length=40)
    left_to_page: tuple[PageLeft, ...] = Field(default=(), max_length=60)

    def beats(self) -> tuple[PatternBeat, ...]:
        return tuple(beat for chapter in self.chapters for beat in chapter.beats)

    def screen(self) -> dict[str, OnScreen]:
        return {item.key: item for beat in self.beats() for item in beat.on_screen}

    @model_validator(mode="after")
    def unique(self) -> "PatternStoryboard":
        chapters = [chapter.key for chapter in self.chapters]
        beats = [beat.key for beat in self.beats()]
        screens = [item.key for beat in self.beats() for item in beat.on_screen]
        if len(set(chapters)) != len(chapters) or chapters != sorted(chapters):
            raise ValueError("Chapter keys must be unique and in ascending order.")
        if len(set(beats)) != len(beats) or beats != sorted(beats, key=lambda k: int(k[1:])):
            raise ValueError("Beat keys must be unique and ascend across the video.")
        if len(set(screens)) != len(screens) or len(screens) > 300:
            raise ValueError("On-screen keys must be unique across the video (max 300).")
        if len(beats) > 480:
            raise ValueError("A video supports at most 480 beats.")
        return self


def _storyboard_source(value: object) -> str:
    # Errors then name only the fields of the storyboard kind the file actually is.
    if isinstance(value, dict):
        return next((kind for kind in ("exercise", "pattern") if kind in value), "unit")
    match value:
        case ExerciseStoryboard():
            return "exercise"
        case PatternStoryboard():
            return "pattern"
        case _:
            return "unit"


class StoryboardFile(
    RootModel[
        Annotated[
            Annotated[Storyboard, Tag("unit")]
            | Annotated[ExerciseStoryboard, Tag("exercise")]
            | Annotated[PatternStoryboard, Tag("pattern")],
            Discriminator(_storyboard_source),
        ]
    ]
):
    pass


class VideoPlan(Frozen):
    schema_version: Literal[1] = 1
    course_key: Key
    content_sha256: Digest | None = None
    exercises_sha256: Digest | None = None
    exam_sha256: Digest | None = None
    videos: tuple[PlannedVideo | PlannedExerciseVideo | PlannedPatternVideo, ...] = Field(
        default=(), max_length=300
    )

    @model_validator(mode="after")
    def unique(self) -> "VideoPlan":
        units = [source_key(item) for item in self.videos]
        stems = [item.stem for item in self.videos if item.stem]
        prefixes = [stem.split("_", 1)[0] for stem in stems]
        if len(set(units)) != len(units) or len(set(stems)) != len(stems):
            raise ValueError("Each unit and stem appears once in the plan.")
        if len(set(prefixes)) != len(prefixes):
            raise ValueError("Video number prefixes must be unique.")
        if (
            any(isinstance(item, PlannedVideo) for item in self.videos)
            and self.content_sha256 is None
        ):
            raise ValueError("Study selections need content_sha256.")
        if (
            any(isinstance(item, PlannedExerciseVideo) for item in self.videos)
            and self.exercises_sha256 is None
        ):
            raise ValueError("Exercise selections need exercises_sha256.")
        if (
            any(isinstance(item, PlannedPatternVideo) for item in self.videos)
            and self.exam_sha256 is None
        ):
            raise ValueError("Pattern selections need exam_sha256.")
        return self


class Selection(Frozen):
    """A Study unit with `video` or `text-first` and why. Guided comparisons, close
    readings and changing processes can all benefit from a video. `parts`
    makes a long unit a series of that many short videos, one central question each."""

    unit: Key
    decision: Literal["video", "text-first"]
    reason: Prose
    parts: SeriesPart = 1


class SelectionFile(Frozen):
    """The Study units, exercises and Exam patterns to make videos of, each with `video` or
    `text-first` and why. A moving process or a worked method earns a video; a table to look
    up stays text-first."""

    units: tuple[Selection, ...] = Field(default=(), max_length=300)
    exercises: tuple[ExerciseSelection, ...] = Field(default=(), max_length=300)
    patterns: tuple[PatternSelection, ...] = Field(default=(), max_length=300)

    @model_validator(mode="after")
    def selected(self) -> "SelectionFile":
        if not self.units and not self.exercises and not self.patterns:
            raise ValueError("Select at least one Study unit, exercise or Exam pattern.")
        keys = [source_key(item) for item in (*self.units, *self.exercises, *self.patterns)]
        if len(keys) != len(set(keys)):
            raise ValueError("Select each source once.")
        return self


def allocate(
    previous: VideoPlan | None,
    selections: tuple[Selection | ExerciseSelection | PatternSelection, ...],
    content: StudyContent | None,
    occupied: frozenset[str] = frozenset(),
    published: dict[str, str] | None = None,
    exercises: ExerciseContent | None = None,
    exam: ExamContent | None = None,
) -> tuple[PlannedVideo | PlannedExerciseVideo | PlannedPatternVideo, ...]:
    """Keep planned or published stems; new videos get the next unused number and a slug."""
    targets = (
        {
            **{f"study/{unit.key}": unit for unit in content.units if content},
        }
        if content
        else {}
    )
    if exercises:
        targets.update(
            (f"exercises/{group.key}/{exercise.key}", exercise)
            for group in exercises.sets
            for exercise in group.exercises
        )
    if exam:
        targets.update((f"exam/patterns/{pattern.key}", pattern) for pattern in exam.patterns)
    old = {source_key(item): item for item in previous.videos} if previous else {}
    chosen = {source_key(item): item for item in selections}
    # A series' later parts follow their unit, so they take the next numbers.
    targets = {
        key: value
        for identity, target in targets.items()
        for key, value in [
            (identity, target),
            *(
                (f"{identity}#{part}", target)
                for part in range(2, getattr(chosen.get(identity), "parts", 1) + 1)
            ),
        ]
    }
    if len(chosen) != len(selections):
        raise ValueError("Each source may be selected once.")
    missing = sorted(set(chosen) - set(targets))
    if missing:
        raise ValueError("Unknown video sources: " + ", ".join(missing))
    used = {item.stem for item in old.values() if item.stem} | set(occupied)
    numbers = {int(stem.split("_", 1)[0]) for stem in used}
    result: dict[str, PlannedVideo | PlannedExerciseVideo | PlannedPatternVideo] = dict(old)
    for identity, target in targets.items():
        base, _, part = identity.partition("#")
        selection = chosen.get(base)
        if selection is None:
            continue
        stem = old[identity].stem if identity in old else None
        if selection.decision == "video" and stem is None:
            stem = (published or {}).get(identity)
        if selection.decision == "video" and stem is None:
            number = next(n for n in range(1, 1000) if n not in numbers)
            numbers.add(number)
            title = f"{target.title} part {part}" if part else target.title
            candidate = f"{number:02d}_{slug(title, target.key)}"
            if any(s.split("_", 1)[1] == candidate.split("_", 1)[1] for s in used):
                candidate = f"{number:02d}_{slug(title + ' ' + target.key, target.key)}"
            stem = candidate
            used.add(stem)
        fields = dict(
            decision=selection.decision,
            reason=selection.reason,
            stem=stem if selection.decision == "video" else None,
        )
        match selection:
            case Selection():
                result[identity] = PlannedVideo(unit=selection.unit, part=int(part or 1), **fields)
            case ExerciseSelection():
                result[identity] = PlannedExerciseVideo(exercise=selection.exercise, **fields)
            case PatternSelection():
                result[identity] = PlannedPatternVideo(pattern=selection.pattern, **fields)
    # A series shrunk to fewer parts drops its later parts from the plan.
    for identity in [key for key in result if "#" in key]:
        base = identity.partition("#")[0]
        if base in chosen and identity not in targets:
            del result[identity]
    order = {identity: index for index, identity in enumerate(targets)}
    return tuple(sorted(result.values(), key=lambda item: order.get(source_key(item), math.inf)))


class StyleProfile(Frozen):
    """The look of every video of the course. A symbol keeps its `symbol_colors` colour in
    every video; a change re-renders each video the next time it renders."""

    schema_version: Literal[1] = 1
    theme: Literal["dark", "light"] = "light"
    math: Literal["typst", "latex"] = "typst"
    symbol_colors: dict[Annotated[str, Field(min_length=1, max_length=40)], Color] = Field(
        default_factory=dict, max_length=64
    )


class VoiceProfile(Frozen):
    """The voice that actually spoke: provider, route (such as \"local\"), voice, language,
    model and settings. One profile per video; changed settings regenerate its audio."""

    provider: Annotated[str, Field(min_length=1, max_length=60)]
    route: Annotated[str, Field(min_length=1, max_length=120)]
    voice: Annotated[str, Field(min_length=1, max_length=120)]
    language: Language
    model: Annotated[str, Field(min_length=1, max_length=120)] = "unknown"
    settings: dict[Key, JsonValue] = Field(default_factory=dict, max_length=30)


class VoiceFile(Frozen):
    """The course's voice profiles and its pronunciation map: write a symbol or acronym the way
    the voice should say it, and apply the map when writing sentences."""

    schema_version: Literal[1] = 1
    preferred: Annotated[str, Field(max_length=300)] = (
        "ElevenLabs free website when it works; otherwise local Kokoro"
    )
    profiles: dict[Key, VoiceProfile] = Field(default_factory=dict, max_length=20)
    pronunciation: dict[Annotated[str, Field(min_length=1, max_length=60)], Short] = Field(
        default_factory=dict, max_length=300
    )


def voice_tag(key: str, profile: VoiceProfile) -> str:
    return f"{key}@{sha256(canonical(profile.model_dump(mode='json')))[:16]}"


def chunk_name(beat: str, index: int, text: str, voice: str) -> str:
    return f"{beat}_{index:02d}-{sha256(canonical([text, voice]))[:10]}"


class Cue(Frozen):
    start: Seconds
    end: Seconds
    text: Sentence
    audio: (
        Annotated[str, Field(pattern=r"^b\d{2,3}_\d{2}-[a-f0-9]{10}\.(wav|mp3|m4a|flac|ogg)$")]
        | None
    ) = None


class BeatTiming(Frozen):
    key: BeatKey
    chapter: ChapterKey
    start: Seconds
    duration: Seconds
    cues: tuple[Cue, ...] = ()


# The pauses timing was composed under (`Pace.policy`): 1 the first pauses, 2 the one-second
# reading holds, 3 the rules-2 pace. A record whose policy differs from its storyboard's pace is
# composed again before the next render.


class Timing(Frozen):
    schema_version: Literal[1] = 1
    policy: int = Field(default=1, ge=1)
    video: Stem
    storyboard_sha256: Digest
    voice: Annotated[str, Field(pattern=r"^(silent|[a-z0-9][a-z0-9_.-]{0,99}@[a-f0-9]{16})$")]
    beats: tuple[BeatTiming, ...] = Field(min_length=1, max_length=480)
    total: Seconds

    @property
    def silent(self) -> bool:
        return self.voice == "silent"


def compose_timing(
    storyboard: Storyboard | ExerciseStoryboard | PatternStoryboard,
    storyboard_sha256: str,
    voice: str,
    durations: dict[str, tuple[float, str | None]],
    *,
    gap_after: dict[str, float] | None = None,
) -> Timing:
    gap_after = gap_after or {}
    beats: list[BeatTiming] = []
    clock = 0.0
    for chapter in storyboard.chapters:
        for beat in chapter.beats:
            start = clock
            cues: list[Cue] = []
            between, tail = gaps(beat, storyboard.rules)
            if beat.narration:
                clock += PACE[storyboard.rules].lead_in
                for index, sentence in enumerate(beat.narration, 1):
                    length, audio = durations[f"{beat.key}/{index}"]
                    cues.append(
                        Cue(
                            start=round(clock, 3),
                            end=round(clock + length, 3),
                            text=sentence,
                            audio=audio,
                        )
                    )
                    clock += length
                    default = tail if index == len(beat.narration) else between
                    clock += gap_after.get(f"{beat.key}/{index}", default)
            clock += beat.pause_s
            beats.append(
                BeatTiming(
                    key=beat.key,
                    chapter=chapter.key,
                    start=round(start, 3),
                    duration=round(clock - start, 3),
                    cues=tuple(cues),
                )
            )
    return Timing(
        policy=PACE[storyboard.rules].policy,
        video=storyboard.video,
        storyboard_sha256=storyboard_sha256,
        voice=voice,
        beats=tuple(beats),
        total=round(clock, 3),
    )


class FileReceipt(Frozen):
    path: Annotated[str, Field(pattern=r"^[a-z]+/[0-9a-z_.-]+$", max_length=120)]
    sha256: Digest
    size: int = Field(ge=1, le=8 * 1024**3)


class ChapterBound(Frozen):
    key: ChapterKey
    title: Short
    start: Seconds
    end: Seconds

    @model_validator(mode="after")
    def interval(self) -> "ChapterBound":
        if self.end <= self.start:
            raise ValueError("Chapter end must follow its start.")
        return self


def _ordered_bounds(chapters: tuple[ChapterBound, ...], duration: float) -> None:
    if len({chapter.key for chapter in chapters}) != len(chapters):
        raise ValueError("Published chapter keys must be unique.")
    if any(b.start < a.end for a, b in zip(chapters, chapters[1:], strict=False)):
        raise ValueError("Published chapters must be ordered without overlaps.")
    if chapters[-1].end > duration + 1 / 30:
        raise ValueError("Published chapters must stay inside the video.")


class KeyIdea(Frozen):
    """A concept a published video relies on, listed beside the player so a viewer can learn
    its name and meaning before watching (pre-training), with where Study teaches it."""

    term: Short
    meaning: Short
    kind: Literal["new", "recall"]
    unit: Key | None = None
    block: Key | None = None


def key_ideas(
    storyboard: "Storyboard | ExerciseStoryboard | PatternStoryboard",
    study: StudyContent | None,
) -> tuple[KeyIdea, ...]:
    """The storyboard's new and recalled concepts, each linked to the Study definition of the
    same term when the course has one."""
    defined = {
        term.casefold(): info for term, info in (study.definitions() if study else {}).items()
    }
    ideas = []
    for concept in storyboard.concepts:
        if concept.kind == "assumed":
            continue
        info = defined.get(concept.term.casefold(), {})
        ideas.append(
            KeyIdea(
                term=concept.term,
                meaning=concept.meaning,
                kind=concept.kind,
                unit=info.get("unit") or concept.unit,
                block=info.get("block") if info.get("unit") else None,
            )
        )
    return tuple(ideas)


class VideoReceipt(Frozen):
    stem: Stem
    title: Short
    language: Language
    made_for_revision: Digest
    inputs: dict[Literal["storyboard", "scene", "style", "timing", "voice"], Digest]
    render_profile: Annotated[str, Field(min_length=1, max_length=120)]
    narrated: bool
    duration: float = Field(gt=0, le=36000, allow_inf_nan=False)
    files: dict[
        Literal["track", "captions", "chapters", "chapter_index", "poster", "transcript"],
        FileReceipt,
    ]
    checks: tuple[Annotated[str, Field(max_length=200)], ...]
    teaching_review: Annotated[str, Field(max_length=200)]
    visual_review: Literal["performed", "not_performed"]
    run: Annotated[str, Field(pattern=r"^r-[a-f0-9]{8}$")]
    published_at: AwareDatetime
    reviews: tuple[Annotated[str, Field(max_length=200)], ...] = ()
    voice_profile_key: Key | None = None
    voice_profile: VoiceProfile | None = None
    assets_sha256: Digest | None = None
    source_references: tuple[SourceVersion, ...] = ()
    visuals: tuple[str, ...] = Field(default=(), max_length=780)
    beats: tuple[BeatTiming, ...] = Field(default=(), max_length=480)
    concepts: tuple[KeyIdea, ...] = Field(default=(), max_length=40)
    guidance_sha256: Digest | None = None
    teaching_review_sha256: Digest | None = None

    @model_validator(mode="after")
    def complete_files(self) -> "VideoReceipt":
        expected = {
            "track": f"tracks/{self.stem}.mp4",
            "captions": f"captions/{self.stem}.vtt",
            "chapters": f"chapters/{self.stem}.vtt",
            "chapter_index": f"chapters/{self.stem}.json",
            "poster": f"posters/{self.stem}.jpg",
            "transcript": f"narration/{self.stem}.txt",
        }
        if {key: file.path for key, file in self.files.items()} != expected:
            raise ValueError("A video receipt needs all six files with its own stem.")
        if set(self.inputs) != {"storyboard", "scene", "style", "timing", "voice"}:
            raise ValueError("A video receipt needs every render input identity.")
        return self


class Receipt(VideoReceipt):
    unit: Key
    part: SeriesPart = 1
    unit_hash: Digest
    # Unlike progress, a recording only depends on the questions its beats use.
    lesson_revision: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    question_keys: tuple[Key, ...] = Field(default=(), exclude_if=lambda value: not value)
    chapters: tuple[ChapterBound, ...] = Field(min_length=1, max_length=12)
    objectives: tuple[Key, ...]

    @model_validator(mode="after")
    def ordered(self) -> "Receipt":
        _ordered_bounds(self.chapters, self.duration)
        return self


class ExerciseChapterBound(ChapterBound):
    answer: ExerciseLocator | None = None


class ExerciseReceipt(VideoReceipt):
    exercise: ExerciseRef
    exercise_hash: Digest
    answers: tuple[ExerciseLocator, ...] = Field(min_length=1, max_length=50)
    prerequisites: tuple[ExerciseLocator, ...] = ()
    solution_origin: Literal["authored", "official"]
    source_references: tuple[SourceVersion, ...] = Field(min_length=1, max_length=30)
    chapters: tuple[ExerciseChapterBound, ...] = Field(min_length=1, max_length=99)

    @model_validator(mode="after")
    def mapped(self) -> "ExerciseReceipt":
        _ordered_bounds(self.chapters, self.duration)
        if any(answer.kind != "answer" for answer in self.answers) or [
            answer.ref for answer in self.answers
        ] != [f"answers[{index}]" for index in range(len(self.answers))]:
            raise ValueError("Published answers must be the ordered original answer locators.")
        mapped = []
        for chapter in self.chapters:
            if chapter.answer is None:
                if mapped:
                    raise ValueError("Only initial shared setup chapters may omit an answer.")
            elif not mapped or mapped[-1] != chapter.answer:
                mapped.append(chapter.answer)
        if tuple(mapped) != self.answers:
            raise ValueError("Published chapters must cover every answer in original order.")
        return self


class PatternReceipt(VideoReceipt):
    pattern: Key
    pattern_hash: Digest
    source_references: tuple[SourceVersion, ...] = Field(min_length=1, max_length=30)
    chapters: tuple[ChapterBound, ...] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def ordered(self) -> "PatternReceipt":
        _ordered_bounds(self.chapters, self.duration)
        return self


def source_key(
    item: Storyboard
    | ExerciseStoryboard
    | PatternStoryboard
    | Selection
    | ExerciseSelection
    | PatternSelection
    | PlannedVideo
    | Receipt
    | ExerciseReceipt
    | PatternReceipt,
) -> str:
    match item:
        case Storyboard() | PlannedVideo() | Receipt():
            # Part 1 keeps the unit's identity, so a video made before series stays its own.
            return f"study/{item.unit}" + (f"#{item.part}" if item.part > 1 else "")
        case Selection():
            return f"study/{item.unit}"
        case ExerciseStoryboard() | ExerciseSelection() | ExerciseReceipt():
            return f"exercises/{item.exercise.key}"
        case PatternStoryboard() | PatternSelection() | PatternReceipt():
            return f"exam/patterns/{item.pattern}"
        case _:
            raise TypeError("Unknown video source variant.")


class Manifest(Frozen):
    schema_version: Literal[1] = 1
    course_key: Key
    videos: dict[Stem, Receipt | ExerciseReceipt | PatternReceipt] = Field(
        default_factory=dict, max_length=300
    )

    @model_validator(mode="after")
    def consistent(self) -> "Manifest":
        if any(stem != receipt.stem for stem, receipt in self.videos.items()):
            raise ValueError("Manifest keys must match receipt stems.")
        units = [source_key(receipt) for receipt in self.videos.values()]
        if len(set(units)) != len(units):
            raise ValueError("Each unit has at most one published video.")
        return self


def now() -> datetime:
    from datetime import UTC

    return datetime.now(UTC)
