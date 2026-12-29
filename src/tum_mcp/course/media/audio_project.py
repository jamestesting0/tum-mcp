"""Course-local Audio Notes: sources, category scripts, narration chunks and publication."""

import hashlib
import json
import math
import os
import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from filelock import FileLock, Timeout
from pydantic import Field, ValidationError, model_validator

from tum_mcp.course.content.exam import ExamContent
from tum_mcp.course.content.exercises import Exercise, ExerciseContent
from tum_mcp.course.content.study import StudyContent
from tum_mcp.course.media.audio import (
    CURRENT_AUDIO_RULES,
    AssignedPart,
    AudioChapter,
    AudioChapters,
    AudioCoverage,
    AudioFile,
    AudioManifest,
    AudioMode,
    AudioPlan,
    AudioReceipt,
    AudioRules,
    AudioTool,
    AudioUnit,
    AudioValidation,
    ChunkInput,
    MediaFile,
    PlannedAudio,
    SeriesRef,
    SourceKind,
    SpeechPace,
    SpeechPause,
    TeachingReviewFile,
    TrackConcept,
    category_hash,
    exam_hash,
)
from tum_mcp.course.media.audio_pacing import (
    MODE_CHAPTER_GAP,
    MODE_TIER_GAP,
    MODE_WORDS_PER_SECOND,
    RECOMMENDED_BASE_SPEED,
    adaptive_enabled,
    base_speed_for,
    estimate_sentence_seconds,
    pacing_summary,
    plan_script_pacing,
    speed_for_tier,
)
from tum_mcp.course.media.sources import (
    Item,
    find,
    missing,
    mode_source_error,
    part_fingerprint,
    parts,
    required_parts_for_mode,
    teaching_hash,
)
from tum_mcp.course.media.speech import spoken, unwritten
from tum_mcp.course.media.video_content import (
    Locator,
    Sentence,
    Short,
    Stem,
    VoiceFile,
    VoiceProfile,
    canonical,
    chunk_name,
    semantic_hash,
    sha256,
    voice_tag,
)
from tum_mcp.course.media.video_project import AUDIO_EXTENSIONS, _hash_file, _read, _write_json
from tum_mcp.course.project.models import Key
from tum_mcp.course.project.store import confined
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write
from tum_mcp.settings import Frozen

LEAD_IN = 0.4
SENTENCE_GAP = 0.35
CHAPTER_GAP = 1.1
TAIL = 0.8
WORDS_PER_SECOND = 2.5
# Steady-tier inter-sentence defaults (brisk/measured adapt around these via audio_pacing.py).
MODE_SENTENCE_GAP: dict[AudioMode, float] = {
    mode: gaps["steady"] for mode, gaps in MODE_TIER_GAP.items()
}
TARGET_LUFS = -16.0
CEILING_DBTP = -1.5
_SIGNPOST_PAUSE_RE = re.compile(
    r"^(?:let us|let's|now (?:watch|let|consider|extend|compare|look|turn|move|check|apply)|"
    r"next,?\s+(?:we|let|consider|look)|"
    r"first,?\s+(?:let us|let's|introduce|consider|imagine|picture))\b",
    re.I,
)
EAR_LONG_WORDS = 28


def audio(root: Path, relative: str = "") -> Path:
    return confined(root, f"audio/{relative}" if relative else "audio")


@contextmanager
def _audio_lock(root: Path, timeout: float = 5.0) -> Iterator[None]:
    """Serialize plan writes and publications for one course project."""
    folder = audio(root, ".build")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = FileLock(str(folder / "audio.lock"), timeout=timeout)
    try:
        lock.acquire()
    except Timeout:
        raise CampusError(
            Code.WORKSPACE_CONFLICT, "Another Audio Notes command is running for this course."
        ) from None
    try:
        yield
    finally:
        lock.release()


_VALID_PAUSE_KINDS = frozenset({"equation", "predict", "reset", "section"})


def read_verified_timeline(root: Path, receipt: AudioReceipt) -> dict:
    """Read and verify `.build/{stem}/timeline.json` against the published receipt, chapters
    and transcript. Requires exact SHA-256 verification for v2 receipts."""
    from tum_mcp.course.review.media_projection import file_hash

    relative = f"audio/.build/{receipt.stem}/timeline.json"
    timeline_path = confined(root, relative)
    if timeline_path.is_symlink() or timeline_path.is_junction() or not timeline_path.is_file():
        raise CampusError(
            Code.ACTION_REQUIRED, f"Publish {receipt.stem} again to record its timeline."
        )
    raw = timeline_path.read_bytes()
    if receipt.rules >= 2:
        if receipt.timeline_sha256 is None:
            raise CampusError(
                Code.INVALID_RESPONSE, f"Receipt for '{receipt.stem}' is missing timeline_sha256."
            )
        file_hash(root, relative, receipt.timeline_sha256)
        if hashlib.sha256(raw).hexdigest() != receipt.timeline_sha256:
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"Timeline for '{receipt.stem}' does not match its published receipt.",
            )
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        raise CampusError(
            Code.INVALID_RESPONSE, f"Timeline for '{receipt.stem}' is not valid JSON."
        ) from None
    if not isinstance(data, dict):
        raise CampusError(
            Code.INVALID_RESPONSE, f"Timeline for '{receipt.stem}' must be an object."
        )
    total = data.get("total")
    sentences = data.get("sentences")
    if (
        not isinstance(total, (int, float))
        or isinstance(total, bool)
        or not math.isfinite(total)
        or total <= 0
    ):
        raise CampusError(
            Code.INVALID_RESPONSE, f"Timeline for '{receipt.stem}' has invalid total."
        )
    if abs(float(total) - receipt.duration) > 0.25:
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"Timeline duration ({total}s) disagrees with published duration "
            f"({receipt.duration}s).",
        )
    if not isinstance(sentences, list) or not sentences:
        raise CampusError(Code.INVALID_RESPONSE, f"Timeline for '{receipt.stem}' has no sentences.")

    chapters = _read(audio(root, receipt.chapters.path), AudioChapters)
    if chapters is None:
        raise CampusError(
            Code.INVALID_RESPONSE, f"Published chapters for '{receipt.stem}' are missing."
        )
    chapter_map = {ch.key: ch for ch in chapters.root}
    chapter_order: list[str] = []
    sentences_by_chapter: dict[str, list[str]] = {}
    prev_end = 0.0
    prev_chapter: str | None = None
    expected_index = 1
    for entry in sentences:
        if not isinstance(entry, dict):
            raise CampusError(Code.INVALID_RESPONSE, "Timeline sentence entry must be an object.")
        ch_key = entry.get("chapter")
        seq = entry.get("sentence")
        text = entry.get("text")
        start = entry.get("start")
        end = entry.get("end")
        if (
            not isinstance(ch_key, str)
            or not ch_key
            or not isinstance(seq, int)
            or isinstance(seq, bool)
            or seq < 1
            or not isinstance(text, str)
            or not text.strip()
            or not isinstance(start, (int, float))
            or isinstance(start, bool)
            or not isinstance(end, (int, float))
            or isinstance(end, bool)
            or not (math.isfinite(start) and math.isfinite(end))
        ):
            raise CampusError(Code.INVALID_RESPONSE, "Timeline sentence entry is malformed.")
        if start < 0 or end <= start or end > float(total) + 0.05 or start < prev_end - 1e-4:
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"Timeline sentence bounds are out of order or out of range in '{receipt.stem}'.",
            )
        if ch_key not in chapter_map:
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"Timeline references unknown chapter '{ch_key}' in '{receipt.stem}'.",
            )
        ch_bounds = chapter_map[ch_key]
        if start < ch_bounds.start - 0.35 or end > ch_bounds.end + 0.35:
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"Timeline sentence in '{ch_key}' falls outside published chapter bounds.",
            )
        if ch_key != prev_chapter:
            if ch_key in sentences_by_chapter:
                raise CampusError(
                    Code.INVALID_RESPONSE,
                    f"Timeline chapter '{ch_key}' is split across non-contiguous segments.",
                )
            chapter_order.append(ch_key)
            sentences_by_chapter[ch_key] = []
            expected_index = 1
            prev_chapter = ch_key
        if seq != expected_index:
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"Timeline sentence numbering is non-contiguous in chapter '{ch_key}'.",
            )
        expected_index += 1
        pause = entry.get("pause_after")
        if pause is not None:
            if (
                not isinstance(pause, dict)
                or pause.get("kind") not in _VALID_PAUSE_KINDS
                or not isinstance(pause.get("seconds"), (int, float))
                or isinstance(pause.get("seconds"), bool)
                or not math.isfinite(pause["seconds"])
                or not (0.5 <= float(pause["seconds"]) <= 8.0)
            ):
                raise CampusError(
                    Code.INVALID_RESPONSE,
                    f"Timeline pause_after metadata is invalid in '{ch_key}'.",
                )
        sentences_by_chapter[ch_key].append(text)
        prev_end = float(end)

    if chapter_order != [ch.key for ch in chapters.root]:
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"Timeline chapters disagree with published chapters for '{receipt.stem}'.",
        )

    script_path = audio(root, receipt.script.path)
    if script_path.is_symlink() or script_path.is_junction() or not script_path.is_file():
        raise CampusError(
            Code.INVALID_RESPONSE, f"Published transcript for '{receipt.stem}' is missing."
        )
    actual_script = script_path.read_text(encoding="utf-8")
    expected_lines = [receipt.title, ""]
    for ch in chapters.root:
        expected_lines.extend([ch.title, *sentences_by_chapter[ch.key], ""])
    expected_script = "\n".join(expected_lines)
    if actual_script != expected_script:
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"Timeline for '{receipt.stem}' disagrees with its published transcript.",
        )
    return data


class SourceRef(Frozen):
    """One item the track presents: a Study unit, an exercise (with its `set`), an Exam
    pattern or a cheatsheet concept."""

    kind: SourceKind = "unit"
    set: Key | None = None
    unit: Key

    @property
    def target(self) -> str:
        return AudioUnit(
            kind=self.kind, set=self.set, unit=self.unit, semantic_sha256="0" * 64
        ).target


class Cover(Frozen):
    """A part of a source item that this chapter says aloud, addressed and fingerprinted as
    `audio-notes sources` prints it."""

    kind: SourceKind = "unit"
    set: Key | None = None
    unit: Key
    locator: Locator
    # study_required is the older way to leave a part to the page; use left_to_page.
    mode: Literal["spoken", "study_required"] = "spoken"
    reason: Annotated[str, Field(min_length=1, max_length=600)] | None = None


class LeftToPage(Frozen):
    """A required part the track does not say aloud, with why the page serves it better: a
    long table, dense algebra or a diagram that needs the eye. Length alone is no reason."""

    kind: SourceKind = "unit"
    set: Key | None = None
    unit: Key
    locator: Locator
    reason: Annotated[str, Field(min_length=10, max_length=300)]

    @property
    def target(self) -> str:
        return SourceRef(kind=self.kind, set=self.set, unit=self.unit).target


class ScriptChapter(Frozen):
    """One chapter of a track: it opens by naming its subject, so a listener who skips to it
    knows what 'it' is, says each covered part in words a voice can read, and leaves dense
    working (long algebra, a table, a diagram) to the page."""

    key: Key
    title: Short
    covers: tuple[Cover, ...] = Field(min_length=1, max_length=200)
    sentences: tuple[Sentence, ...] = Field(min_length=1, max_length=300)
    pauses: tuple[SpeechPause, ...] = Field(default=(), max_length=60)
    pacing: tuple[SpeechPace, ...] = Field(default=(), max_length=300)

    @model_validator(mode="after")
    def valid_pauses(self) -> "ScriptChapter":
        seen: set[int] = set()
        count = len(self.sentences)
        for pause in self.pauses:
            if pause.after > count:
                raise ValueError(
                    f"Chapter '{self.key}' pause after sentence {pause.after} exceeds "
                    f"sentence count ({count})."
                )
            if pause.after in seen:
                raise ValueError(
                    f"Chapter '{self.key}' has multiple pauses after sentence {pause.after}; "
                    "keep at most one pause per boundary."
                )
            if pause.kind == "predict" and pause.after == count:
                raise ValueError(
                    f"Chapter '{self.key}' cannot end with a predict pause; speak the "
                    "automatic answer in the same chapter."
                )
            seen.add(pause.after)
        seen_pace: set[int] = set()
        for entry in self.pacing:
            if entry.sentence > count:
                raise ValueError(
                    f"Chapter '{self.key}' pace override for sentence {entry.sentence} exceeds "
                    f"sentence count ({count})."
                )
            if entry.sentence in seen_pace:
                raise ValueError(
                    f"Chapter '{self.key}' has multiple pace overrides for sentence "
                    f"{entry.sentence}."
                )
            seen_pace.add(entry.sentence)
        return self


class CategoryScript(Frozen):
    """One published track: its sources, voice profile and chapters of spoken sentences.
    Every required part of each source is said in a chapter's `covers` or listed in
    `left_to_page`; `audio-notes outline` writes a draft that holds this by construction."""

    schema_version: Literal[1] = 1
    rules: AudioRules = 1
    mode: AudioMode | None = None
    series: SeriesRef | None = None
    key: Key
    stem: Stem
    title: Short
    voice: Key
    units: tuple[SourceRef, ...] = Field(min_length=1, max_length=300)
    chapters: tuple[ScriptChapter, ...] = Field(min_length=1, max_length=120)
    left_to_page: tuple[LeftToPage, ...] = Field(default=(), max_length=500)
    concepts: tuple[TrackConcept, ...] = Field(default=(), max_length=40)

    @model_validator(mode="after")
    def consistent(self) -> "CategoryScript":
        has_v2_fields = (
            self.mode is not None
            or self.series is not None
            or bool(self.concepts)
            or any(chapter.pauses for chapter in self.chapters)
            or any(chapter.pacing for chapter in self.chapters)
        )
        if self.rules >= 2 and self.mode is None:
            raise ValueError(
                "Audio scripts with rules=2 must declare an explicit mode "
                "('preview', 'study', 'revision', or 'walkthrough')."
            )
        if self.rules == 1 and has_v2_fields:
            raise ValueError(
                "Set rules=2 and an explicit mode when using mode, series, pauses, or concepts."
            )
        keys = [chapter.key for chapter in self.chapters]
        if len(keys) != len(set(keys)):
            raise ValueError("Chapter keys must be unique.")
        targets = [unit.target for unit in self.units]
        if len(targets) != len(set(targets)):
            raise ValueError("Category units must be unique.")
        if self.mode == "preview" and self.left_to_page:
            raise ValueError("A preview must orient the listener to each objective or statement.")
        for chapter in self.chapters:
            for cover in chapter.covers:
                if self.mode == "preview" and (
                    cover.mode != "spoken"
                    or cover.locator.kind not in {"objective", "block", "statement"}
                ):
                    raise ValueError(
                        "Use only spoken objectives and lesson blocks or exercise statements "
                        "in a preview. Use walkthrough for worked answers."
                    )
                AudioCoverage(**cover.model_dump(), section=chapter.key, chapter=chapter.key)
                if SourceRef(kind=cover.kind, set=cover.set, unit=cover.unit).target not in targets:
                    raise ValueError(
                        f"Chapter {chapter.key} covers a unit the category does not list."
                    )
        for left in self.left_to_page:
            AudioCoverage(
                **left.model_dump(exclude={"reason"}),
                section="page",
                chapter="page",
                mode="study_required",
                reason=left.reason,
            )
            if left.target not in targets:
                raise ValueError("left_to_page names a unit the category does not list.")
        return self


class PlannedPartInput(Frozen):
    """One part of a planned multi-part Study audio series with explicit locator ownership."""

    key: Key | None = None
    stem: Stem
    title: Short
    voice: Key | None = None
    blocks: tuple[Annotated[str, Field(pattern=r"^blocks\[(\d|[1-3]\d)\]$")], ...] = Field(
        min_length=1, max_length=100
    )
    objectives: tuple[Key, ...] = Field(default=(), max_length=40)


class PlannedTrackInput(Frozen):
    """One planned standalone track or multi-part series in an `audio-notes plan` spec."""

    key: Key | None = None
    stem: Stem | None = None
    title: Short | None = None
    mode: AudioMode
    sources: tuple[Annotated[str, Field(min_length=3, max_length=200)], ...] = Field(
        min_length=1, max_length=300
    )
    voice: Key | None = None
    series_key: Key | None = None
    parts: tuple[PlannedPartInput, ...] = Field(default=(), max_length=20)

    @model_validator(mode="after")
    def shape(self) -> "PlannedTrackInput":
        if self.parts:
            if self.stem is not None:
                raise ValueError("Specify stem on each item in `parts`, not on the parent track.")
            if len(self.sources) != 1:
                raise ValueError("A multi-part series partitions exactly one source unit.")
            if self.mode != "study":
                raise ValueError("Multi-part block partitioning is supported for mode='study'.")
        elif self.stem is None:
            raise ValueError("A standalone planned track requires `stem`.")
        return self


class AudioPlanInput(Frozen):
    """Input specification for `tum-mcp audio-notes plan`: defines series membership, part
    boundaries, decision-family grouping, and playback order."""

    tracks: tuple[PlannedTrackInput, ...] = Field(min_length=1, max_length=100)
    replace: bool = False


def _documents(
    root: Path,
) -> tuple[StudyContent | None, ExamContent | None, ExerciseContent | None]:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.content.exam_data import read_exam
    from tum_mcp.course.content.exercise_data import read_exercises
    from tum_mcp.course.content.store import present

    study = read_content(root) if present(root, "study") else None
    return study, read_exam(root), read_exercises(root)


def sources(
    root: Path,
    *,
    unit: str | None = None,
    topic: str | None = None,
) -> dict:
    from tum_mcp.course.media.audio_brief import read_unit_targeted
    from tum_mcp.course.media.video_project import _unit_locators

    result: dict = {"study": [], "exercises": [], "exam": {"concepts": [], "patterns": []}}
    if unit is not None and topic is None:
        item = read_unit_targeted(root, unit)
        if item is not None:
            info = _unit_locators(item)
            safe_locators = [loc for loc in info["locators"] if loc["kind"] != "question"]
            revision_refs = [ref for _, ref in required_parts_for_mode(item, "revision")]
            result["study"].append(
                {
                    "unit": item.key,
                    "title": item.title,
                    "required": [
                        loc["ref"] for loc in safe_locators if loc["kind"] in {"block", "objective"}
                    ],
                    "preview_required": [
                        ref for _, ref in required_parts_for_mode(item, "preview")
                    ],
                    "revision_required": revision_refs,
                    "locators": safe_locators,
                }
            )
        return result

    study, exam, exercises = _documents(root)
    for item in study.units if study else ():
        if unit is not None and item.key != unit:
            continue
        if topic is not None:
            continue
        info = _unit_locators(item)
        # Never expose practice question previews through audio authoring source listings.
        safe_locators = [loc for loc in info["locators"] if loc["kind"] != "question"]
        revision_refs = [ref for _, ref in required_parts_for_mode(item, "revision")]
        result["study"].append(
            {
                "unit": item.key,
                "title": item.title,
                "required": [
                    loc["ref"] for loc in safe_locators if loc["kind"] in {"block", "objective"}
                ],
                "preview_required": [ref for _, ref in required_parts_for_mode(item, "preview")],
                "revision_required": revision_refs,
                "locators": safe_locators,
            }
        )
    if unit is None and topic is None:
        for group in exercises.sets if exercises else ():
            for exercise in group.exercises:
                result["exercises"].append(
                    {
                        "set": group.key,
                        "unit": exercise.key,
                        "title": exercise.title,
                        "required": parts(exercise),
                        "preview_required": parts(exercise, "preview"),
                    }
                )
    if unit is None:
        for concept in exam.concepts if exam else ():
            if topic is not None and concept.topic != topic:
                continue
            result["exam"]["concepts"].append(
                {
                    "unit": concept.key,
                    "title": concept.title,
                    "topic": concept.topic,
                    "locator": {
                        "kind": "concept",
                        "ref": concept.key,
                        "fingerprint": exam_hash(concept),
                    },
                }
            )
        for pattern in exam.patterns if exam else ():
            if topic is not None and pattern.topic != topic:
                continue
            result["exam"]["patterns"].append(
                {
                    "unit": pattern.key,
                    "title": pattern.title,
                    "topic": pattern.topic,
                    "steps": len(pattern.workflow),
                    "required": parts(pattern),
                }
            )
    return result


def _parse_source_spec(value: str) -> tuple[SourceKind, str, str | None]:
    kind, _, key = value.partition(":")
    group, _, key = key.rpartition("/") if kind == "exercise" else ("", "", key)
    if kind not in {"unit", "exercise", "pattern", "concept"} or not key:
        raise CampusError(
            Code.INVALID_RESPONSE,
            "Name sources as unit:KEY, exercise:SET/KEY, pattern:KEY or concept:KEY.",
        )
    return kind, key, group or None  # type: ignore[return-value]


def _default_key(stem: str, mode: AudioMode, kinds: set[str], explicit: str | None) -> str:
    if explicit is not None:
        return explicit
    slug = stem.split("_", 1)[-1]
    if mode == "preview" and not slug.endswith("-preview"):
        return f"{slug}-preview"
    if mode == "revision" and kinds == {"unit"} and not slug.endswith("-revision"):
        return f"{slug}-revision"[:100]
    return slug


def plan_tracks(root: Path, spec_path: Path) -> dict:
    """Validate and write a plan-owned audio layout (`audio/plan.json`) including series
    membership, per-part locator partitioning, decision-family membership, and order."""
    from tum_mcp.course.project.store import load_state

    if spec_path.is_symlink() or not spec_path.is_file():
        raise CampusError(Code.ACTION_REQUIRED, "Pass a JSON plan specification file.")
    try:
        spec = AudioPlanInput.model_validate_json(spec_path.read_bytes())
    except ValidationError as error:
        raise CampusError(Code.INVALID_RESPONSE, f"Invalid audio plan spec: {error}") from None

    with _audio_lock(root):
        documents = _documents(root)
        study, exam, exercises = documents
        course = load_state(root).course
        existing_plan = _read(audio(root, "plan.json"), AudioPlan)
        manifest = _read(audio(root, "manifest.json"), AudioManifest)
        published = manifest.categories if manifest else {}
        voices = _read(audio(root, "voice.json"), VoiceFile) or VoiceFile()

        new_entries: dict[str, PlannedAudio] = {}
        new_order: list[str] = []
        new_groups: list[list[str]] = []
        series_stems: dict[str, list[str]] = {}

        for track in spec.tracks:
            parsed = [_parse_source_spec(raw) for raw in track.sources]
            kind_list = [kind for kind, _, _ in parsed]
            kinds = set(kind_list)
            if err := mode_source_error(track.mode, kind_list):
                raise CampusError(Code.INVALID_RESPONSE, err)

            resolved_items: list[tuple[SourceKind, str, str | None, Item]] = []
            for kind, key, group in parsed:
                item = find(study, exercises, exam, kind, key, group)
                if item is None:
                    label = f"{kind}:{group}/{key}" if group else f"{kind}:{key}"
                    raise CampusError(Code.STALE_RESULT, f"'{label}' is not a prepared source.")
                resolved_items.append((kind, key, group, item))

            audio_units = tuple(
                AudioUnit(kind=kind, set=group, unit=key, semantic_sha256=teaching_hash(item))
                for kind, key, group, item in resolved_items
            )

            def _profile(voice_key: str | None) -> VoiceProfile | None:
                if voice_key is None:
                    return None
                if voice_key not in voices.profiles:
                    raise CampusError(
                        Code.ACTION_REQUIRED,
                        f"Voice profile '{voice_key}' is not in audio/voice.json.",
                    )
                return voices.profiles[voice_key]

            if track.parts:
                kind, unit_key, group, item = resolved_items[0]
                all_required = required_parts_for_mode(item, track.mode)
                required_blocks = {ref for part_kind, ref in all_required if part_kind == "block"}
                required_objs = {ref for part_kind, ref in all_required if part_kind == "objective"}
                seen_blocks: set[str] = set()
                seen_objs: set[str] = set()
                series_key = track.series_key or unit_key
                total = len(track.parts)
                group_keys: list[str] = []
                for idx, part in enumerate(track.parts, 1):
                    for b in part.blocks:
                        if b not in required_blocks:
                            raise CampusError(
                                Code.INVALID_RESPONSE,
                                f"Series '{series_key}' part {idx} names unknown block '{b}' "
                                f"for unit '{unit_key}'.",
                            )
                        if b in seen_blocks:
                            raise CampusError(
                                Code.INVALID_RESPONSE,
                                f"Series '{series_key}' assigns '{b}' to more than one part.",
                            )
                        seen_blocks.add(b)
                    for obj in part.objectives:
                        if obj not in required_objs:
                            raise CampusError(
                                Code.INVALID_RESPONSE,
                                f"Series '{series_key}' part {idx} names unknown objective '{obj}' "
                                f"for unit '{unit_key}'.",
                            )
                        seen_objs.add(obj)
                    part_key = _default_key(part.stem, track.mode, kinds, part.key)
                    if part_key in new_entries:
                        raise CampusError(
                            Code.WORKSPACE_CONFLICT, f"Duplicate planned audio key '{part_key}'."
                        )
                    assigned = tuple(
                        AssignedPart(
                            kind=kind, set=group, unit=unit_key, part_kind="block", ref=ref
                        )
                        for ref in part.blocks
                    ) + tuple(
                        AssignedPart(
                            kind=kind, set=group, unit=unit_key, part_kind="objective", ref=obj
                        )
                        for obj in part.objectives
                    )
                    series_ref = SeriesRef(key=series_key, part=idx, total=total)
                    old = published.get(part_key)
                    chosen_voice_key = part.voice or track.voice
                    prof = _profile(chosen_voice_key)
                    cat_sha = category_hash(part.title, audio_units)
                    if (
                        old is not None
                        and old.stem == part.stem
                        and old.mode == track.mode
                        and old.series == series_ref
                        and old.assigned == assigned
                        and old.category_sha256 == cat_sha
                        and (prof is None or old.voice == prof)
                    ):
                        pending_state = "none"
                        cov = old.coverage
                    else:
                        pending_state = "changed" if old is not None else "new"
                        cov = ()
                    new_entries[part_key] = PlannedAudio(
                        key=part_key,
                        stem=part.stem,
                        title=part.title,
                        rules=CURRENT_AUDIO_RULES,
                        mode=track.mode,
                        series=series_ref,
                        units=audio_units,
                        category_sha256=cat_sha,
                        assigned=assigned,
                        coverage=cov,
                        pending=pending_state,
                        voice_key=chosen_voice_key,
                        voice=prof,
                    )
                    new_order.append(part_key)
                    group_keys.append(part_key)
                    series_stems.setdefault(series_key, []).append(f"audio/{part.stem}")
                new_groups.append(group_keys)
                if missing_blocks := sorted(required_blocks - seen_blocks):
                    raise CampusError(
                        Code.INVALID_RESPONSE,
                        f"Series '{series_key}' omits required blocks: "
                        f"{', '.join(missing_blocks)}.",
                    )
                if missing_objs := sorted(required_objs - seen_objs):
                    raise CampusError(
                        Code.INVALID_RESPONSE,
                        f"Series '{series_key}' omits required objectives: "
                        f"{', '.join(missing_objs)}.",
                    )
            else:
                assert track.stem is not None  # noqa: S101
                track_key = _default_key(track.stem, track.mode, kinds, track.key)
                if track_key in new_entries:
                    raise CampusError(
                        Code.WORKSPACE_CONFLICT, f"Duplicate planned audio key '{track_key}'."
                    )
                track_title = (track.title or str(resolved_items[0][3].title))[:150]
                assigned = tuple(
                    AssignedPart(kind=kind, set=group, unit=key, part_kind=part_kind, ref=ref)
                    for kind, key, group, item in resolved_items
                    for part_kind, ref in required_parts_for_mode(item, track.mode)
                )
                old = published.get(track_key)
                prof = _profile(track.voice)
                cat_sha = category_hash(track_title, audio_units)
                if (
                    old is not None
                    and old.stem == track.stem
                    and old.mode == track.mode
                    and old.series is None
                    and old.assigned == assigned
                    and old.category_sha256 == cat_sha
                    and (prof is None or old.voice == prof)
                ):
                    pending_state = "none"
                    cov = old.coverage
                else:
                    pending_state = "changed" if old is not None else "new"
                    cov = ()
                new_entries[track_key] = PlannedAudio(
                    key=track_key,
                    stem=track.stem,
                    title=track_title,
                    rules=CURRENT_AUDIO_RULES,
                    mode=track.mode,
                    series=None,
                    units=audio_units,
                    category_sha256=cat_sha,
                    assigned=assigned,
                    coverage=cov,
                    pending=pending_state,
                    voice_key=track.voice,
                    voice=prof,
                )
                new_order.append(track_key)
                new_groups.append([track_key])

        merged_categories: dict[str, PlannedAudio] = {}
        replaced_series = {
            entry.series.key for entry in new_entries.values() if entry.series is not None
        }
        replaced_claims = {
            (entry.mode or "legacy", unit.target)
            for entry in new_entries.values()
            for unit in entry.units
        }
        retired_keys: set[str] = set()
        if existing_plan is not None:
            for key, prev in existing_plan.categories.items():
                if key in new_entries:
                    replacement = new_entries[key]
                    if (
                        prev.pending != "removed"
                        and prev.mode != replacement.mode
                        and "preview" in (prev.mode, replacement.mode)
                        and not spec.replace
                    ):
                        raise CampusError(
                            Code.WORKSPACE_CONFLICT,
                            f"Use a distinct key and stem for a preview alongside '{key}'.",
                        )
                    continue
                prev_claims = {(prev.mode or "legacy", unit.target) for unit in prev.units}
                same_series = prev.series is not None and prev.series.key in replaced_series
                overlaps = prev.pending != "removed" and bool(prev_claims & replaced_claims)
                if not spec.replace and prev.pending != "removed" and (same_series or overlaps):
                    dropped = sorted(target for _, target in (prev_claims - replaced_claims))
                    if dropped:
                        raise CampusError(
                            Code.WORKSPACE_CONFLICT,
                            f"Replanning overlaps existing track '{key}' and would silently drop "
                            f"{', '.join(dropped)}. Include the displaced source(s) in the plan "
                            "or set replace=true.",
                        )
                if spec.replace or same_series or overlaps:
                    # Retire superseded entries cleanly without deleting their old published files.
                    retired_keys.add(key)
                    merged_categories[key] = prev.model_copy(
                        update={
                            "units": (),
                            "assigned": (),
                            "coverage": (),
                            "pending": "removed",
                            "category_sha256": category_hash(prev.title, ()),
                        }
                    )
                else:
                    merged_categories[key] = prev

        merged_categories.update(new_entries)
        if spec.replace or existing_plan is None:
            final_order = tuple(new_order)
        else:
            existing_order = list(existing_plan.category_order)
            order_pos = {k: idx for idx, k in enumerate(existing_order)}
            # Anchor each new track/series group at the earliest existing slot it replaces.
            anchors: dict[int, list[list[str]]] = {}
            unanchored: list[list[str]] = []
            for group_keys in new_groups:
                group_entries = [new_entries[k] for k in group_keys]
                group_series = {e.series.key for e in group_entries if e.series is not None}
                group_claims = {
                    (e.mode or "legacy", u.target) for e in group_entries for u in e.units
                }
                positions = [order_pos[k] for k in group_keys if k in order_pos]
                for old_key, idx in order_pos.items():
                    if old_key in group_keys or old_key not in retired_keys:
                        continue
                    prev = existing_plan.categories[old_key]
                    prev_claims = {(prev.mode or "legacy", u.target) for u in prev.units}
                    if (prev.series is not None and prev.series.key in group_series) or (
                        prev_claims & group_claims
                    ):
                        positions.append(idx)
                if positions:
                    anchors.setdefault(min(positions), []).append(group_keys)
                else:
                    unanchored.append(group_keys)

            ordered: list[str] = []
            for idx, old_key in enumerate(existing_order):
                for group_keys in anchors.get(idx, ()):
                    ordered.extend(group_keys)
                if old_key not in new_entries and old_key not in retired_keys:
                    if merged_categories[old_key].pending != "removed":
                        ordered.append(old_key)
            for group_keys in unanchored:
                ordered.extend(group_keys)
            final_order = tuple(dict.fromkeys(ordered))

        content_sha = sha256(canonical([semantic_hash(u) for u in study.units] if study else []))
        try:
            plan_record = AudioPlan(
                course_key=course.key,
                content_sha256=content_sha,
                category_order=final_order,
                categories=merged_categories,
            )
        except ValidationError as error:
            raise CampusError(Code.WORKSPACE_CONFLICT, f"Audio plan conflict: {error}") from None

        _write_json(audio(root, "plan.json"), plan_record)
        if manifest is not None and manifest.categories:
            playlist = ["#EXTM3U"] + [
                f"tracks/{manifest.categories[k].stem}.m4a"
                for k in plan_record.category_order
                if k in manifest.categories
            ]
            private_write(audio(root, "playlist.m3u"), ("\n".join(playlist) + "\n").encode())
        planned_stems = [f"audio/{new_entries[k].stem}" for k in new_order]
        return {
            "plan": "audio/plan.json",
            "tracks": [
                {
                    "key": k,
                    "stem": new_entries[k].stem,
                    "mode": new_entries[k].mode,
                    "series": new_entries[k].series.model_dump(mode="json")
                    if new_entries[k].series
                    else None,
                    "assigned_parts": len(new_entries[k].assigned),
                    "pending": new_entries[k].pending,
                }
                for k in new_order
            ],
            "category_order": list(plan_record.category_order),
            "series_stems": series_stems,
            "media_refs": planned_stems,
        }


def load_script(root: Path, stem: str) -> CategoryScript:
    script = _read(audio(root, f"categories/{stem}.json"), CategoryScript, limit=2 * 1024**2)
    if script is None:
        raise CampusError(Code.ACTION_REQUIRED, f"Write audio/categories/{stem}.json first.")
    if script.stem != stem:
        raise CampusError(Code.WORKSPACE_CONFLICT, f"Category stem must be '{stem}'.")
    return script


def _resolve_items(
    documents: tuple[StudyContent | None, ExamContent | None, ExerciseContent | None],
    script: CategoryScript,
) -> dict[str, Item | None]:
    study, exam, exercises = documents
    return {
        unit.target: find(study, exercises, exam, unit.kind, unit.unit, unit.set)
        for unit in script.units
    }


def _items(root: Path, script: CategoryScript) -> dict[str, Item | None]:
    return _resolve_items(_documents(root), script)


def _planned_match(
    plan_record: AudioPlan | None, script: CategoryScript
) -> tuple[PlannedAudio | None, list[str]]:
    if plan_record is None:
        return None, []
    errors: list[str] = []
    by_key = plan_record.categories.get(script.key)
    by_stem = next(
        (entry for entry in plan_record.categories.values() if entry.stem == script.stem), None
    )
    if by_key is not None and by_key.pending == "removed":
        errors.append(
            f"plan.removed: category key '{script.key}' is retired in audio/plan.json; "
            "re-plan it explicitly before checking or publishing."
        )
    if by_stem is not None and by_stem.pending == "removed" and by_stem is not by_key:
        errors.append(
            f"plan.removed: stem '{script.stem}' is retired in audio/plan.json; "
            "re-plan it explicitly before checking or publishing."
        )
    if by_key is not None and by_key.pending != "removed" and by_key.stem != script.stem:
        errors.append(
            f"plan.conflict: category key '{script.key}' belongs to stem "
            f"'{by_key.stem}' in plan.json."
        )
    if by_stem is not None and by_stem.pending != "removed" and by_stem.key != script.key:
        errors.append(
            f"plan.conflict: stem '{script.stem}' belongs to key '{by_stem.key}' in plan.json."
        )
    planned = by_key if by_key is not None and by_key.pending != "removed" else None
    if planned is None and by_stem is not None and by_stem.pending != "removed":
        planned = by_stem
    return planned, errors


_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?%?")
_WORD_RE = re.compile(r"[a-zA-Z]{5,}")
_SPOILER_STOP = frozenset(
    {
        "which",
        "where",
        "there",
        "their",
        "these",
        "those",
        "about",
        "after",
        "before",
        "between",
        "under",
        "given",
        "using",
        "value",
        "values",
        "state",
        "model",
        "probability",
        "following",
        "correct",
        "false",
        "check",
        "compute",
        "calculate",
        "question",
        "answer",
        "option",
        "example",
        "system",
        "second",
        "first",
        "third",
        "percent",
        "number",
        "result",
        "should",
        "would",
        "could",
    }
)
_PREVIEW_FORMULA_RE = re.compile(
    r"\b[a-z]\s+equals\b[^.!?]{0,80}\b(?:equals|plus|minus|times|divided by|squared)\b"
    r"|\b(?:add|subtract|multiply|divide)\b[^.!?]{1,90}\b(?:and|then)\s+"
    r"(?:multiply|divide)\b[^.!?]{1,60}\b(?:square root|squared|cubed)\b",
    re.I,
)
_DENSE_PROCEDURAL_RE = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|point|minus|plus|times|divided|"
    r"equals|multiply|multiplies|subtract|average|sum|percent|points|matrix|vector|bellman|"
    r"gamma|utility|utilities|reward|preempt|preempted|prune|pruned|deadline|timestamp|evict|"
    r"evicted|victim|miss|hit|dirty|write-back|writeback|offset|transit|provisional|remaining|"
    r"cycle|cycles|stratum|given|marginal|posterior|prior|likelihood|alpha|beta|factor|"
    r"denominator|numerator|volatile|atomic|register|mask|masked|masking|pull-up|pull-down|"
    r"floating|threshold|qubit|amplitude|hadamard|cnot|pauli|wire|bucket|superposition)\b|\d",
    re.I,
)


def _contains_subseq(haystack: list[str], needle: list[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    n = len(needle)
    return any(haystack[i : i + n] == needle for i in range(len(haystack) - n + 1))


def _spoiler_warnings(script: CategoryScript, items: dict[str, Item | None]) -> list[str]:
    """Detect likely Study practice-question spoilers without revealing question text or answers."""
    from tum_mcp.course.content.study import Unit
    from tum_mcp.course.media.listening import tokens as spoken_tokens

    if script.mode not in {"study", "preview"}:
        return []
    warnings: list[str] = []
    chapter_tokens = [(ch.key, spoken_tokens(" ".join(ch.sentences))) for ch in script.chapters]
    chapter_words = [
        (ch.key, set(toks))
        for ch, toks in zip(script.chapters, [t for _, t in chapter_tokens], strict=True)
    ]

    for item in items.values():
        if not isinstance(item, Unit) or not item.questions:
            continue
        blocks_blob = json.dumps(
            [b.model_dump(mode="json", exclude={"sources"}) for b in item.blocks],
            ensure_ascii=False,
        )
        block_nums = {
            m.rstrip("%")
            for m in _NUMBER_RE.findall(blocks_blob)
            if m.rstrip("%") not in {"0", "1", "2", "3", "10", "100"}
        }
        block_words = {w.lower() for w in _WORD_RE.findall(blocks_blob)}

        for question in item.questions:
            q_blob = (
                question.prompt
                + " "
                + json.dumps(
                    [b.model_dump(mode="json", exclude={"sources"}) for b in question.blocks],
                    ensure_ascii=False,
                )
            )
            q_nums = {
                m.rstrip("%")
                for m in _NUMBER_RE.findall(q_blob)
                if m.rstrip("%") not in {"0", "1", "2", "3", "10", "100"}
            }
            unique_nums = sorted(q_nums - block_nums)
            num_seqs = [spoken_tokens(num) for num in unique_nums if spoken_tokens(num)]
            q_words = {w.lower() for w in _WORD_RE.findall(q_blob)}
            unique_words = (q_words - block_words) - _SPOILER_STOP
            if not num_seqs:
                continue
            for (ch_key, ch_toks), (_, ch_word_set) in zip(
                chapter_tokens, chapter_words, strict=True
            ):
                matched_nums = sum(1 for seq in num_seqs if _contains_subseq(ch_toks, seq))
                matched_words = len(unique_words & ch_word_set)
                if matched_nums >= 2 or (matched_nums >= 1 and matched_words >= 3):
                    warnings.append(
                        f"speech.possible_spoiler {ch_key}: spoken prose closely matches "
                        f"distinctive values or scenario terms from practice question "
                        f"'{question.key}'; teach the unit's own examples instead without "
                        "reusing quiz cases."
                    )
                    break
    return warnings


def _density_warnings(script: CategoryScript, wps: float) -> list[str]:
    """Warn on long dense or unpaused stretches without a digestion pause."""
    if script.mode not in {"preview", "study", "revision", "walkthrough"}:
        return []
    warnings: list[str] = []
    for chapter in script.chapters:
        pause_after = {p.after for p in chapter.pauses}
        start_idx = 1
        stretch_s = 0.0
        dense_n = 0
        count = len(chapter.sentences)
        sent_gap = MODE_SENTENCE_GAP.get(script.mode, SENTENCE_GAP) if script.rules >= 2 else 0.35
        for idx, sentence in enumerate(chapter.sentences, 1):
            if script.mode == "preview" and _PREVIEW_FORMULA_RE.search(sentence):
                warnings.append(
                    f"speech.preview_formula {chapter.key}/{idx}: check for a dictated formula. "
                    "Rewrite just this step in everyday words. What does the expression "
                    "tell the listener about the situation? Keep necessary conditions and "
                    "definitions. Leave the calculation for the page."
                )
            stretch_s += len(sentence.split()) / wps + sent_gap
            marker = _DENSE_PROCEDURAL_RE.search(sentence)
            # A lone "one" in "choose one play" or "point" in "point to
            # the evidence" is weak evidence of a calculation in a preview.
            if marker and (
                script.mode != "preview"
                or marker[0].lower() not in {"one", "two", "point"}
                or _DENSE_PROCEDURAL_RE.search(sentence, marker.end())
            ):
                dense_n += 1
            if idx in pause_after or idx == count:
                if script.mode in {"study", "preview"} and (
                    (stretch_s >= 35.0 and dense_n >= 4) or dense_n >= 6
                ):
                    advice = (
                        "keep the main change and its reason. Leave intermediate calculations "
                        "and secondary details for the page, then pause after the idea lands."
                        if script.mode == "preview"
                        else "place a 1.2-1.4s pause AFTER a completed sub-calculation, rule, "
                        "or takeaway (never after an intro signpost)."
                    )
                    warnings.append(
                        f"pacing.dense_stretch {chapter.key}/{start_idx}-{idx}: "
                        f"~{stretch_s:.0f}s ({dense_n} math/dense sentences) without a digestion "
                        f"pause; {advice}"
                    )
                elif script.mode == "walkthrough" and (
                    (stretch_s >= 40.0 and dense_n >= 4) or dense_n >= 6
                ):
                    warnings.append(
                        f"pacing.dense_stretch {chapter.key}/{start_idx}-{idx}: "
                        f"~{stretch_s:.0f}s ({dense_n} math/step sentences) without a digestion "
                        "pause; add a 1.2-1.4s pause after a completed sub-calculation, state "
                        "checkpoint, or verified part answer so the listener can follow by ear."
                    )
                elif script.mode == "revision" and (
                    (stretch_s >= 45.0 and dense_n >= 4)
                    or (stretch_s >= 55.0 and (idx - start_idx + 1) >= 5)
                ):
                    warnings.append(
                        f"pacing.dense_stretch {chapter.key}/{start_idx}-{idx}: "
                        f"~{stretch_s:.0f}s without a digestion pause; add a 1.1-1.2s pause "
                        "after a completed rule, calculation, or exam case so the listener can "
                        "absorb it."
                    )
                start_idx = idx + 1
                stretch_s = 0.0
                dense_n = 0
    return warnings


def _check_script(
    script: CategoryScript,
    items: dict[str, Item | None],
    *,
    plan_record: AudioPlan | None = None,
    voice_profiles: dict[str, VoiceProfile] | None = None,
) -> dict:
    errors: list[str] = [f"source.missing: {key}" for key, item in items.items() if item is None]
    errors += unwritten(script.model_dump(mode="json"))
    warnings: list[str] = []

    planned, plan_errors = _planned_match(plan_record, script)
    errors.extend(plan_errors)
    if planned is not None:
        if planned.rules >= 2 and script.rules < 2:
            errors.append(
                "script.rules_required: this planned track uses rules=2; set rules=2 and an "
                "explicit mode."
            )
        if planned.mode is not None and script.mode != planned.mode:
            errors.append(
                f"plan.mode_mismatch: plan assigns mode '{planned.mode}', script declares "
                f"'{script.mode}'."
            )
        if planned.series != script.series:
            errors.append(
                "plan.series_mismatch: script series metadata must match audio/plan.json."
            )
        planned_targets = [u.target for u in planned.units]
        script_targets = [u.target for u in script.units]
        if planned_targets != script_targets:
            errors.append(
                "plan.units_mismatch: script units must match audio/plan.json; update the plan "
                "first to change scope."
            )
        if planned.rules >= 2:
            if script.title != planned.title:
                errors.append(
                    f"plan.title_mismatch: plan assigns title '{planned.title}', script declares "
                    f"'{script.title}'."
                )
            if planned.voice_key is not None and script.voice != planned.voice_key:
                errors.append(
                    f"plan.voice_mismatch: plan assigns voice '{planned.voice_key}', script "
                    f"declares '{script.voice}'."
                )
            elif planned.voice is not None and voice_profiles is not None:
                actual_profile = voice_profiles.get(script.voice)
                if actual_profile is None or actual_profile != planned.voice:
                    errors.append(
                        f"plan.voice_mismatch: script voice '{script.voice}' does not match "
                        "the voice profile recorded in audio/plan.json."
                    )
        if planned.assigned or planned.series is not None:
            for planned_unit in planned.units:
                item = items.get(planned_unit.target)
                if item is not None and teaching_hash(item) != planned_unit.semantic_sha256:
                    errors.append(
                        f"plan.stale: source '{planned_unit.target}' changed since audio/plan.json "
                        "was written; run `tum-mcp audio-notes plan` again."
                    )
    elif script.series is not None:
        errors.append(
            "series.unplanned: series membership comes from audio/plan.json; run "
            "tum-mcp audio-notes plan before authoring series parts."
        )

    if script.rules >= 2 and script.mode is not None:
        kind_list = [unit.kind for unit in script.units]
        if err := mode_source_error(script.mode, kind_list):
            errors.append(f"mode.source_mismatch: {err}")

    said: dict[str, set[tuple[str, str]]] = {key: set() for key in items}
    left: dict[str, set[tuple[str, str]]] = {key: set() for key in items}

    def mark(
        where: str,
        entry: Cover | LeftToPage,
        into: dict[str, set[tuple[str, str]]],
        *,
        deferred: bool,
    ) -> None:
        key = SourceRef(kind=entry.kind, set=entry.set, unit=entry.unit).target
        if (item := items.get(key)) is None:
            return
        locator = entry.locator
        if part_fingerprint(item, locator.kind, locator.ref) != locator.fingerprint:
            errors.append(
                f"cover.changed {where}: {entry.unit}/{locator.ref}; copy the current "
                "fingerprint from sources after re-reading it"
            )
        if deferred and script.mode == "study" and locator.kind == "objective":
            errors.append(
                f"coverage.objective_deferred {where}: Study audio may not defer learning "
                f"objective '{locator.ref}' to the page."
            )
        into[key].add((locator.kind, locator.ref))

    predict_pauses = 0
    equation_pauses = 0
    pause_seconds = 0.0
    total_pauses = 0
    long_over_30 = 0
    for chapter in script.chapters:
        sorted_pauses = sorted(chapter.pauses, key=lambda item: item.after)
        for prev_p, cur_p in zip(sorted_pauses, sorted_pauses[1:], strict=False):
            if (
                script.rules >= 2
                and cur_p.after - prev_p.after == 1
                and prev_p.kind != "predict"
                and cur_p.kind != "predict"
            ):
                warnings.append(
                    f"pause.choppy_double {chapter.key}/{prev_p.after}-{cur_p.after}: two "
                    "explicit pauses sandwich a single sentence; merge into one calm pause after "
                    "the complete thought so the rhythm stays smooth."
                )
        for pause in chapter.pauses:
            total_pauses += 1
            pause_seconds += pause.seconds
            if pause.kind == "predict":
                predict_pauses += 1
                if script.mode == "revision":
                    errors.append(
                        f"pause.revision_predict {chapter.key}/{pause.after}: Revision tracks "
                        "do not include quiz/predict pauses."
                    )
                elif pause.seconds < 1.5:
                    warnings.append(
                        f"pause.predict_short {chapter.key}/{pause.after}: predict pauses "
                        "should give at least 1.5 s of think time."
                    )
            elif pause.kind == "equation":
                equation_pauses += 1
            if pause.kind != "predict" and 1 <= pause.after <= len(chapter.sentences):
                paused_sentence = chapter.sentences[pause.after - 1].strip()
                if _SIGNPOST_PAUSE_RE.search(paused_sentence) or paused_sentence.endswith(":"):
                    warnings.append(
                        f"pause.after_signpost {chapter.key}/{pause.after}: avoid placing a long "
                        "pause after an intro or setup sentence before the point lands; move the "
                        "pause to AFTER the finished explanation, formula, or takeaway so the "
                        "listener has something to digest."
                    )
                if (
                    script.rules >= 2
                    and len(chapter.sentences) >= 3
                    and pause.after == len(chapter.sentences) - 1
                    and pause.seconds >= 1.0
                ):
                    warnings.append(
                        f"pause.penultimate {chapter.key}/{pause.after}: avoid a long pause right "
                        "before a single closing sentence followed by a chapter break; let the "
                        "chapter break carry the pause cleanly."
                    )
        for cover in chapter.covers:
            is_deferred = cover.mode == "study_required"
            mark(chapter.key, cover, left if is_deferred else said, deferred=is_deferred)
        found, notes = spoken(chapter.key, chapter.sentences, opens=True)
        errors += found
        warnings += notes
        for s_idx, sentence in enumerate(chapter.sentences, 1):
            wc = len(sentence.split())
            if wc > 30:
                long_over_30 += 1
            if script.rules >= 2 and EAR_LONG_WORDS < wc <= 40:
                warnings.append(
                    f"speech.long_for_ear {chapter.key}/{s_idx}: {wc} words in one speech "
                    "segment. Split into separate entries at a sentence boundary "
                    "(aim for 10-24 words each). Keep the pause after the complete thought."
                )
    for entry in script.left_to_page:
        mark("left_to_page", entry, left, deferred=True)

    assigned_by_target: dict[str, set[tuple[str, str]]] = {}
    if planned is not None and planned.assigned:
        for part in planned.assigned:
            assigned_by_target.setdefault(part.target, set()).add(part.pair)

    series_siblings: list[PlannedAudio] = []
    if planned is not None and planned.series is not None and plan_record is not None:
        series_siblings = [
            entry
            for entry in plan_record.categories.values()
            if entry.pending != "removed"
            and entry.series is not None
            and entry.series.key == planned.series.key
        ]

    for key, item in items.items():
        if item is None:
            continue
        effective_mode = script.mode if script.rules >= 2 else None
        current_req = set(required_parts_for_mode(item, effective_mode))
        if effective_mode == "preview" and isinstance(item, Exercise):
            for _, ref in sorted(said[key] - current_req):
                errors.append(
                    f"coverage.hidden_hint {key}: {ref} is outside the preview. "
                    "Use only the statement IDs shown in the preview brief."
                )
        if planned is not None and planned.series is not None:
            union_req = {
                part.pair
                for sibling in series_siblings
                for part in sibling.assigned
                if part.target == key
            }
            if union_req != current_req:
                errors.append(
                    f"plan.incomplete_series {key}: series '{planned.series.key}' does not "
                    "partition all current required parts; run `tum-mcp audio-notes plan` again."
                )
            sibling_non_obj = {
                part.pair
                for sibling in series_siblings
                if sibling.key != planned.key
                for part in sibling.assigned
                if part.target == key and part.part_kind != "objective"
            }
            for part_kind, ref in sorted((said[key] | left[key]) & sibling_non_obj):
                errors.append(
                    f"coverage.outside_part {key}: {part_kind} {ref} is assigned to another part "
                    f"of series '{planned.series.key}'."
                )
            assigned_set = assigned_by_target.get(key)
            if gaps := missing(
                item, said[key], left[key], mode=effective_mode, assigned=assigned_set
            ):
                errors.append(f"coverage.missing {key}: " + ", ".join(gaps))
        else:
            if planned is not None and planned.assigned:
                plan_req = assigned_by_target.get(key, set())
                if plan_req != current_req:
                    errors.append(
                        f"plan.stale_assignment {key}: planned assignment disagrees with current "
                        "source requirements; run `tum-mcp audio-notes plan` again."
                    )
            # Standalone tracks always validate against the live required source set.
            if gaps := missing(item, said[key], left[key], mode=effective_mode, assigned=None):
                errors.append(f"coverage.missing {key}: " + ", ".join(gaps))

    sentence_count = sum(len(chapter.sentences) for chapter in script.chapters)
    words = sum(len(s.split()) for chapter in script.chapters for s in chapter.sentences)
    active_profile = voice_profiles.get(script.voice) if voice_profiles else None
    pace_plans = plan_script_pacing(script, active_profile)
    base_speed = base_speed_for(script.mode if script.rules >= 2 else None, active_profile)
    if (
        script.rules >= 2
        and script.mode is not None
        and active_profile is not None
        and active_profile.provider.lower() == "kokoro"
        and adaptive_enabled(active_profile)
        and speed_for_tier("measured", base_speed, mode=script.mode) < 0.80
    ):
        rec = RECOMMENDED_BASE_SPEED[script.mode]
        warnings.append(
            f"voice.slow_base_speed: voice '{script.voice}' sets speed={base_speed}, which "
            "pushes measured beats below Kokoro's 0.80 stretching cliff; set "
            f"settings.speed to {rec} (or set adaptive_pacing=false for fixed speed)."
        )
    wps = (
        MODE_WORDS_PER_SECOND.get(script.mode, WORDS_PER_SECOND)
        if script.mode
        else WORDS_PER_SECOND
    )
    warnings.extend(_spoiler_warnings(script, items))
    warnings.extend(_density_warnings(script, wps))
    default_chap_gap = (
        MODE_CHAPTER_GAP.get(script.mode, CHAPTER_GAP)
        if script.rules >= 2 and script.mode
        else CHAPTER_GAP
    )
    estimated_seconds = LEAD_IN + TAIL + max(0, len(script.chapters) - 1) * default_chap_gap
    for chapter in script.chapters:
        pause_map = {p.after: p.seconds for p in chapter.pauses}
        sent_n = len(chapter.sentences)
        for s_idx, sentence in enumerate(chapter.sentences, 1):
            plan = pace_plans[(chapter.key, s_idx)]
            if script.rules >= 2 and script.mode:
                estimated_seconds += estimate_sentence_seconds(
                    sentence, plan, script.mode, base_speed
                )
            else:
                estimated_seconds += len(sentence.split()) / wps
            if s_idx in pause_map:
                estimated_seconds += pause_map[s_idx]
            elif s_idx < sent_n:
                estimated_seconds += plan.gap if script.rules >= 2 else SENTENCE_GAP
    diagnostics: dict[str, object] = {
        "sentence_count": sentence_count,
        "planned_pauses": total_pauses,
        "planned_pause_seconds": round(pause_seconds, 2),
        "equation_pauses": equation_pauses,
        "predict_pauses": predict_pauses,
        "sentences_over_30_words": long_over_30,
        "left_to_page_count": len(script.left_to_page)
        + sum(1 for ch in script.chapters for cov in ch.covers if cov.mode == "study_required"),
        "series": script.series.model_dump(mode="json") if script.series else None,
    }
    if script.rules >= 2:
        diagnostics["pacing"] = pacing_summary(pace_plans)
    return {
        "category": script.key,
        "stem": script.stem,
        "rules": script.rules,
        "mode": script.mode,
        "errors": errors,
        "warnings": warnings,
        "words": words,
        "estimated_minutes": round(estimated_seconds / 60, 1),
        "diagnostics": diagnostics,
    }


def check(root: Path, stem: str) -> dict:
    script = load_script(root, stem)
    plan_record = _read(audio(root, "plan.json"), AudioPlan)
    voices = _read(audio(root, "voice.json"), VoiceFile)
    return _check_script(
        script,
        _items(root, script),
        plan_record=plan_record,
        voice_profiles=voices.profiles if voices else None,
    )


def _voice(root: Path, key: str):
    voice = _read(audio(root, "voice.json"), VoiceFile) or VoiceFile()
    if key not in voice.profiles:
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"Add voice profile '{key}' to audio/voice.json (tum-mcp audio-notes schema voice).",
        )
    return voice.profiles[key]


def _chunks(
    root: Path, script: CategoryScript, *, profile: VoiceProfile | None = None
) -> list[dict]:
    from tum_mcp.course.media.audio_tts import chunk_tts_revision

    prof = profile if profile is not None else _voice(root, script.voice)
    tag = voice_tag(script.voice, prof)
    pace_plans = plan_script_pacing(script, prof)
    base_speed = round(max(0.60, min(1.80, base_speed_for(script.mode, prof))), 2)
    folder = audio(root, f".build/{script.stem}/chunks")
    items = []
    for chapter in script.chapters:
        for index, text in enumerate(chapter.sentences, 1):
            plan = pace_plans[(chapter.key, index)]
            chunk_tag = tag
            # A shared profile without an explicit speed can resolve to a different
            # base in preview. Preserve the existing names for older modes.
            if script.rules >= 2 and (script.mode == "preview" or plan.speed != base_speed):
                chunk_tag = f"{chunk_tag}@s{plan.speed:.2f}"
            if rev := chunk_tts_revision(text, prof):
                chunk_tag = f"{chunk_tag}@{rev}"
            name = chunk_name(chapter.key, index, text, chunk_tag)
            found = next(
                (
                    folder / f"{name}.{ext}"
                    for ext in AUDIO_EXTENSIONS
                    if (folder / f"{name}.{ext}").is_file()
                ),
                None,
            )
            entry: dict = {
                "chapter": chapter.key,
                "sentence": index,
                "text": text,
                "name": name,
                "file": f"audio/.build/{script.stem}/chunks/{name}.wav",
                "present": found is not None,
                "path": found,
            }
            if script.rules >= 2:
                entry["pace"] = plan.tier
                entry["speed"] = plan.speed
                entry["gap"] = plan.gap
            items.append(entry)
    return items


def narration(root: Path, stem: str) -> list[dict]:
    return [
        {key: value for key, value in item.items() if key not in {"name", "path", "gap"}}
        for item in _chunks(root, load_script(root, stem))
    ]


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(audio(root)).as_posix()


def _file(root: Path, path: Path, *, relative: str | None = None) -> AudioFile:
    return AudioFile(
        path=relative if relative is not None else _relative(root, path),
        sha256=_hash_file(path),
        size=path.stat().st_size,
    )


def _write_staged_evidence(path: Path, value: dict, relative: str) -> MediaFile:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_write(path, (json.dumps(value, indent=2) + "\n").encode())
    return MediaFile(path=relative, sha256=_hash_file(path))


def schedule_timeline(
    script: CategoryScript,
    chunks: list[dict],
    measured: dict[str, float],
    *,
    profile: VoiceProfile | None = None,
) -> tuple[list[dict], list[dict], list[dict], float]:
    """Assign exactly one gap to every sentence boundary. Explicit pauses replace (never stack
    onto) the adaptive tier gap, chapter gap, or tail."""
    chunks_by_chapter: dict[str, list[dict]] = {}
    for chunk in chunks:
        chunks_by_chapter.setdefault(chunk["chapter"], []).append(chunk)
    pace_plans = plan_script_pacing(script, profile)
    plan: list[dict] = []
    timeline: list[dict] = []
    marks: list[dict] = []
    cursor = LEAD_IN
    chapter_count = len(script.chapters)
    chapter_gap = (
        MODE_CHAPTER_GAP.get(script.mode, CHAPTER_GAP)
        if script.rules >= 2 and script.mode
        else CHAPTER_GAP
    )
    prev_gap = chapter_gap
    for ci, chapter in enumerate(script.chapters):
        start = 0.0 if not marks else max(0.0, round(cursor - min(0.25, prev_gap / 2), 4))
        if marks:
            marks[-1]["end"] = start
        marks.append({"key": chapter.key, "title": chapter.title, "start": start})
        chapter_chunks = chunks_by_chapter.get(chapter.key, [])
        pauses_by_sentence = {pause.after: pause for pause in chapter.pauses}
        sent_count = len(chapter_chunks)
        for item in chapter_chunks:
            length = float(measured[str(item["path"])])
            sent_start = round(cursor, 4)
            sent_end = round(cursor + length, 4)
            plan.append({"file": str(item["path"]), "start": sent_start, "end": sent_end})
            explicit = pauses_by_sentence.get(item["sentence"])
            pace_item = pace_plans.get((chapter.key, item["sentence"]))
            is_last_in_chapter = item["sentence"] == sent_count
            is_last_chapter = ci + 1 == chapter_count
            if explicit is not None:
                gap = float(explicit.seconds)
            elif not is_last_in_chapter:
                if script.rules >= 2:
                    raw_gap = item.get("gap")
                    gap = (
                        float(raw_gap)
                        if isinstance(raw_gap, (int, float))
                        else (pace_item.gap if pace_item is not None else SENTENCE_GAP)
                    )
                else:
                    gap = SENTENCE_GAP
            elif not is_last_chapter:
                gap = chapter_gap
            else:
                gap = TAIL
            entry: dict = {
                "chapter": chapter.key,
                "sentence": item["sentence"],
                "text": item["text"],
                "start": sent_start,
                "end": sent_end,
                "gap_after": round(gap, 4),
            }
            if script.rules >= 2:
                tier = item.get("pace") or (pace_item.tier if pace_item is not None else None)
                spd = item.get("speed") or (pace_item.speed if pace_item is not None else None)
                if tier is not None:
                    entry["pace"] = tier
                if spd is not None:
                    entry["speed"] = round(float(spd), 2)
            if explicit is not None:
                entry["pause_after"] = {"seconds": float(explicit.seconds), "kind": explicit.kind}
            timeline.append(entry)
            cursor += length + gap
            prev_gap = gap
    total = round(cursor, 4)
    marks[-1]["end"] = total
    return plan, timeline, marks, total


def _prospective_records(
    *,
    course_key: str,
    script: CategoryScript,
    profile: VoiceProfile,
    study: StudyContent | None,
    manifest: AudioManifest,
    plan_record: AudioPlan | None,
    receipt: AudioReceipt,
    base: dict,
) -> tuple[AudioManifest, AudioPlan]:
    try:
        next_manifest = AudioManifest(
            course_key=manifest.course_key,
            categories={**manifest.categories, script.key: receipt},
        )
    except ValidationError as error:
        raise CampusError(
            Code.WORKSPACE_CONFLICT, f"Manifest conflict for '{script.stem}': {error}"
        ) from None

    content_sha = (
        plan_record.content_sha256
        if plan_record
        else sha256(canonical([semantic_hash(u) for u in study.units] if study else []))
    )
    planned_entry = plan_record.categories.get(script.key) if plan_record else None
    if planned_entry is not None and planned_entry.pending == "removed":
        raise CampusError(
            Code.WORKSPACE_CONFLICT,
            f"Cannot publish retired category '{script.key}'; re-plan it explicitly first.",
        )
    voice_key_val = (
        (planned_entry.voice_key or script.voice)
        if script.rules >= 2 and planned_entry
        else (script.voice if script.rules >= 2 else None)
    )
    planned = PlannedAudio(**base, pending="none", voice_key=voice_key_val, voice=profile)
    existing_order = plan_record.category_order if plan_record else ()
    next_order = existing_order if script.key in existing_order else (*existing_order, script.key)
    try:
        next_plan = AudioPlan(
            course_key=course_key,
            content_sha256=content_sha,
            category_order=next_order,
            categories={**(plan_record.categories if plan_record else {}), script.key: planned},
        )
    except ValidationError as error:
        raise CampusError(
            Code.WORKSPACE_CONFLICT, f"Plan conflict for '{script.stem}': {error}"
        ) from None
    return next_manifest, next_plan


def _commit_staged(
    root: Path,
    stem: str,
    stamp: str,
    staged_files: list[tuple[Path, Path, bool]],
) -> list[str]:
    """Install staged files with same-filesystem temp staging and rename-based rollback.

    Phase 1 copies every staged artifact to a sibling temp file before modifying any live path.
    Phase 2 moves each existing live file into a same-filesystem backup slot via `os.replace`
    and installs the temp file via `os.replace`. On failure, every moved live file is restored
    independently via `os.replace` so rollback requires zero extra disk space and one restore
    error never aborts remaining restores. Archiving runs best-effort after commit and returns
    any archive warning without falsely reporting commit failure.
    """
    backup_dir = audio(root, f".build/{stem}/.backup-{stamp}")
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    prepared: list[tuple[Path, Path, bool]] = []
    moved_live: list[tuple[Path, Path | None, bool]] = []
    try:
        for src, dst, archive_old in staged_files:
            dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp_dst = dst.parent / f".{dst.name}.tmp-{stamp}"
            shutil.copyfile(src, tmp_dst)
            prepared.append((tmp_dst, dst, archive_old))

        for index, (tmp_dst, dst, archive_old) in enumerate(prepared):
            backup_path: Path | None = None
            if dst.exists():
                backup_path = backup_dir / f"{index:02d}_{dst.name}"
                os.replace(dst, backup_path)
            moved_live.append((dst, backup_path, archive_old))
            os.replace(tmp_dst, dst)
    except BaseException:
        for tmp_dst, _, _ in prepared:
            try:
                tmp_dst.unlink(missing_ok=True)
            except OSError:
                pass
        restore_failed = False
        for dst, backup_path, _ in reversed(moved_live):
            try:
                if backup_path is not None and backup_path.exists():
                    dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    os.replace(backup_path, dst)
                elif dst.exists():
                    dst.unlink(missing_ok=True)
            except OSError:
                restore_failed = True
        if not restore_failed:
            shutil.rmtree(backup_dir, ignore_errors=True)
        raise

    archive_warnings: list[str] = []
    for dst, backup_path, archive_old in moved_live:
        if archive_old and backup_path is not None and backup_path.exists():
            kept = audio(root, f"archive/{stem}-{stamp}/{dst.name}")
            try:
                kept.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.replace(backup_path, kept)
            except OSError as error:
                archive_warnings.append(
                    f"archive.failed {dst.name}: committed new track, but archiving previous "
                    f"copy failed ({error}); backup preserved at {backup_dir.name}."
                )
    if not archive_warnings:
        shutil.rmtree(backup_dir, ignore_errors=True)
    return archive_warnings


def publish(root: Path, stem: str, teaching_review: Path) -> dict:
    if teaching_review.is_symlink() or not teaching_review.is_file():
        raise CampusError(Code.ACTION_REQUIRED, "Pass the teaching review file you recorded.")
    live_review = audio(root, f".build/{stem}/teaching-review.md").resolve()
    if teaching_review.resolve() == live_review:
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"Write candidate review notes to audio/.build/{stem}/candidate-review.md rather "
            "than overwriting the live teaching-review.md receipt path.",
        )
    with _audio_lock(root):
        script = load_script(root, stem)
        documents = _documents(root)
        items = _resolve_items(documents, script)
        plan_record = _read(audio(root, "plan.json"), AudioPlan)
        voices = _read(audio(root, "voice.json"), VoiceFile)
        report = _check_script(
            script,
            items,
            plan_record=plan_record,
            voice_profiles=voices.profiles if voices else None,
        )
        if report["errors"]:
            raise CampusError(
                Code.ACTION_REQUIRED, "Fix the category first: " + "; ".join(report["errors"][:8])
            )
        profile = _voice(root, script.voice)
        chunks = _chunks(root, script, profile=profile)
        absent = [item["file"] for item in chunks if not item["present"]]
        if absent:
            raise CampusError(
                Code.ACTION_REQUIRED,
                f"{len(absent)} narration file(s) are missing; run narration, first: {absent[0]}",
            )
        return _publish(
            root,
            script,
            profile,
            chunks,
            teaching_review,
            items=items,
            study=documents[0],
            plan_record=plan_record,
            warnings=report["warnings"],
        )


def _publish(
    root: Path,
    script: CategoryScript,
    profile: VoiceProfile,
    chunks: list[dict],
    teaching_review: Path,
    *,
    items: dict[str, Item | None] | None = None,
    study: StudyContent | None = None,
    plan_record: AudioPlan | None = None,
    warnings: list[str] | None = None,
) -> dict:
    from tum_mcp.course.media import video_runtime
    from tum_mcp.course.media.video_runtime import render_profile
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.review.media_projection import guidance_hash

    if items is None:
        documents = _documents(root)
        items = _resolve_items(documents, script)
        study = documents[0]
    course = load_state(root).course
    manifest = _read(audio(root, "manifest.json"), AudioManifest) or AudioManifest(
        course_key=course.key
    )
    if plan_record is None:
        plan_record = _read(audio(root, "plan.json"), AudioPlan)
    planned_entry = (
        plan_record.categories.get(script.key)
        if plan_record and script.key in plan_record.categories
        else None
    )
    # Prevalidate prospective manifest/plan collisions BEFORE running ffmpeg or touching files.
    for existing_key, existing_receipt in manifest.categories.items():
        if existing_key != script.key and existing_receipt.stem == script.stem:
            raise CampusError(
                Code.WORKSPACE_CONFLICT,
                f"Stem '{script.stem}' is already published under key '{existing_key}'.",
            )
    if plan_record is not None:
        for existing_key, existing_planned in plan_record.categories.items():
            if existing_key != script.key and existing_planned.stem == script.stem:
                raise CampusError(
                    Code.WORKSPACE_CONFLICT,
                    f"Stem '{script.stem}' is already planned under key '{existing_key}'.",
                )

    build = audio(root, f".build/{script.stem}")
    executable = video_runtime.verified_executable()
    measured_result = video_runtime.call_worker(
        {"action": "measure", "files": [str(item["path"]) for item in chunks]},
        executable=executable,
    )
    if measured_result.get("ok") is False:
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"Measuring audio failed: {measured_result.get('error', measured_result)}",
        )
    measured = measured_result["durations"]
    plan, timeline, marks, total = schedule_timeline(script, chunks, measured, profile=profile)

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    stage = build / f".stage-{stamp}"
    stage.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        output = stage / "track.m4a"
        result = video_runtime.call_worker(
            {
                "action": "track",
                "audio": plan,
                "total": total,
                "output": str(output),
                "chapters": [
                    {"title": m["title"], "start": m["start"], "end": m["end"]} for m in marks
                ],
                "tags": {
                    "title": script.title,
                    "album": course.title,
                    "artist": f"Synthetic narration ({profile.provider} {profile.voice})",
                    "comment": "Generated by tum-mcp Audio Notes from the course app.",
                },
            },
            executable=executable,
            timeout=1800,
        )
        if result.get("ok") is False:
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED,
                f"Assembling the track failed: {result.get('error', result)}",
            )
        probe = result["probe"]
        problems = []
        if probe["audio_codec"] != "aac" or "m4a" not in probe["container"].split(","):
            problems.append("the track is not AAC in M4A")
        if not probe["decoded_samples"]:
            problems.append("the track does not decode")
        if abs(probe["audio_duration"] - total) > 0.15:
            problems.append(
                f"duration {probe['audio_duration']} s differs from the planned {total} s"
            )
        if probe["loudness_lufs"] is None or abs(probe["loudness_lufs"] - TARGET_LUFS) > 1:
            problems.append(f"loudness {probe['loudness_lufs']} LUFS is not near {TARGET_LUFS}")
        if probe["true_peak_dbtp"] > CEILING_DBTP:
            problems.append(f"true peak {probe['true_peak_dbtp']} dBTP is above {CEILING_DBTP}")
        if len(probe["chapters"]) != len(marks):
            problems.append("embedded chapters do not match the script")
        if problems:
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED, "The assembled track failed: " + "; ".join(problems)
            )

        staged_script = stage / "script.txt"
        text = [script.title, ""]
        for chapter in script.chapters:
            text += [chapter.title, *chapter.sentences, ""]
        private_write(staged_script, "\n".join(text).encode())

        staged_chapters = stage / "chapters.json"
        chapters = AudioChapters(
            tuple(
                AudioChapter(key=m["key"], title=m["title"], start=m["start"], end=m["end"])
                for m in marks
            )
        )
        private_write(staged_chapters, chapters.model_dump_json(indent=2).encode() + b"\n")

        evidence = {
            "probe": {
                key: probe[key]
                for key in ("container", "audio_codec", "sample_rate", "channels", "tags")
            },
            "decode": {
                "decoded_samples": probe["decoded_samples"],
                "duration": probe["audio_duration"],
            },
            "loudness": {
                "loudness_lufs": probe["loudness_lufs"],
                "true_peak_dbtp": probe["true_peak_dbtp"],
            },
        }
        files = {
            name: _write_staged_evidence(
                stage / f"{name}.json", value, f".build/{script.stem}/{name}.json"
            )
            for name, value in evidence.items()
        }
        timeline_doc = {"total": total, "sentences": timeline}
        timeline_media = _write_staged_evidence(
            stage / "timeline.json", timeline_doc, f".build/{script.stem}/timeline.json"
        )
        track_file = _file(root, output, relative=f"tracks/{script.stem}.m4a")
        script_file = _file(root, staged_script, relative=f"scripts/{script.stem}.txt")
        chapters_file = _file(root, staged_chapters, relative=f"chapters/{script.stem}.json")

        validation = AudioValidation(
            artifact_sha256=track_file.sha256,
            tool=AudioTool(name="tum-mcp media runtime", version=render_profile()),
            duration=probe["audio_duration"],
            codec=probe["audio_codec"],
            container=probe["container"],
            sample_rate=probe["sample_rate"],
            channels=probe["channels"],
            decoded=True,
            loudness_lufs=probe["loudness_lufs"],
            true_peak_dbtp=probe["true_peak_dbtp"],
            probe=files["probe"],
            decode=files["decode"],
            loudness=files["loudness"],
        )
        staged_validation = stage / "validation.json"
        _write_json(staged_validation, validation)

        staged_review = stage / "teaching-review.md"
        shutil.copyfile(teaching_review, staged_review)

        units = tuple(
            AudioUnit(
                kind=unit.kind, set=unit.set, unit=unit.unit, semantic_sha256=teaching_hash(item)
            )
            for unit in script.units
            if (item := items[unit.target]) is not None
        )
        references = {
            (version.key, version.sha256): version
            for item in items.values()
            if item is not None
            for version in item.sources
        }
        coverage = tuple(
            AudioCoverage(**cover.model_dump(), section=chapter.key, chapter=chapter.key)
            for chapter in script.chapters
            for cover in chapter.covers
        ) + tuple(
            AudioCoverage(
                **left.model_dump(), section="page", chapter="page", mode="study_required"
            )
            for left in script.left_to_page
        )
        assigned: tuple[AssignedPart, ...] = (
            planned_entry.assigned
            if planned_entry is not None and planned_entry.pending != "removed"
            else ()
        )
        base = {
            "key": script.key,
            "stem": script.stem,
            "title": script.title,
            "rules": script.rules,
            "mode": script.mode,
            "series": script.series,
            "units": units,
            "category_sha256": category_hash(script.title, units),
            "assigned": assigned,
            "coverage": coverage,
        }
        receipt = AudioReceipt(
            **base,
            source_references=tuple(references[key] for key in sorted(references)),
            script=script_file,
            track=track_file,
            chapters=chapters_file,
            voice=profile,
            chunk_inputs=tuple(
                ChunkInput(key=item["name"], sha256=_hash_file(item["path"])) for item in chunks
            ),
            duration=probe["audio_duration"],
            teaching_review=TeachingReviewFile(
                path=f".build/{script.stem}/teaching-review.md",
                sha256=_hash_file(staged_review),
                guidance_sha256=guidance_hash("audio"),
            ),
            validation=MediaFile(
                path=f".build/{script.stem}/validation.json",
                sha256=_hash_file(staged_validation),
            ),
            timeline_sha256=timeline_media.sha256 if script.rules >= 2 else None,
            concepts=script.concepts,
        )
        next_manifest, next_plan = _prospective_records(
            course_key=course.key,
            script=script,
            profile=profile,
            study=study,
            manifest=manifest,
            plan_record=plan_record,
            receipt=receipt,
            base=base,
        )
        staged_plan = stage / "plan.json"
        _write_json(staged_plan, next_plan)
        staged_manifest = stage / "manifest.json"
        _write_json(staged_manifest, next_manifest)
        staged_playlist = stage / "playlist.m3u"
        playlist = ["#EXTM3U"] + [
            f"tracks/{next_manifest.categories[key].stem}.m4a"
            for key in next_plan.category_order
            if key in next_manifest.categories
        ]
        private_write(staged_playlist, ("\n".join(playlist) + "\n").encode())

        commit_list: list[tuple[Path, Path, bool]] = [
            (output, audio(root, f"tracks/{script.stem}.m4a"), True),
            (staged_script, audio(root, f"scripts/{script.stem}.txt"), True),
            (staged_chapters, audio(root, f"chapters/{script.stem}.json"), True),
            (stage / "probe.json", build / "probe.json", False),
            (stage / "decode.json", build / "decode.json", False),
            (stage / "loudness.json", build / "loudness.json", False),
            (stage / "timeline.json", build / "timeline.json", False),
            (staged_validation, build / "validation.json", False),
            (staged_review, build / "teaching-review.md", False),
            (staged_plan, audio(root, "plan.json"), False),
            (staged_manifest, audio(root, "manifest.json"), False),
            (staged_playlist, audio(root, "playlist.m3u"), False),
        ]
        archive_warnings = _commit_staged(root, script.stem, stamp, commit_list)
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    final_warnings = [
        *(
            warnings
            if warnings is not None
            else _check_script(script, items, plan_record=next_plan)["warnings"]
        ),
        *archive_warnings,
    ]
    return {
        "category": script.key,
        "stem": script.stem,
        "mode": script.mode,
        "rules": script.rules,
        "track": f"audio/{track_file.path}",
        "duration": receipt.duration,
        "chapters": [{"title": m["title"], "start": m["start"]} for m in marks],
        "loudness_lufs": probe["loudness_lufs"],
        "true_peak_dbtp": probe["true_peak_dbtp"],
        "warnings": final_warnings,
        "listening": f"run tum-mcp audio-notes listen PROJECT {script.stem}",
    }
