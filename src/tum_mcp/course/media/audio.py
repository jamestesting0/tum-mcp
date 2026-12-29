"""Machine records for audio adaptations of prepared Study units, exercises and Exam items."""

from pathlib import PurePosixPath
from typing import Annotated, Final, Literal

from pydantic import Field, RootModel, field_validator, model_validator

from tum_mcp.course.content.exam import Concept, ExamContent, Pattern
from tum_mcp.course.content.study import SourceVersion
from tum_mcp.course.media.video_content import Locator, Short, Stem, VoiceProfile, canonical, sha256
from tum_mcp.course.project.models import Digest, Key
from tum_mcp.settings import Frozen

PositiveSeconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
AudioSeconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class MediaFile(Frozen):
    path: Annotated[str, Field(min_length=1, max_length=300)]
    sha256: Digest

    @field_validator("path")
    @classmethod
    def relative(cls, value: str) -> str:
        path = PurePosixPath(value)
        if path.is_absolute() or ".." in path.parts or "\\" in value or ":" in value:
            raise ValueError("Use a confined relative POSIX path.")
        if value != path.as_posix() or value == ".":
            raise ValueError("Use a canonical file path.")
        return value


class AudioFile(MediaFile):
    size: int = Field(ge=1, le=8 * 1024**3)


class TeachingReviewFile(MediaFile):
    guidance_sha256: Digest


SourceKind = Literal["unit", "concept", "pattern", "exercise"]
AudioMode = Literal["preview", "study", "revision", "walkthrough"]
AudioRules = Literal[1, 2]
CURRENT_AUDIO_RULES: Final[AudioRules] = 2
PauseKind = Literal["equation", "predict", "reset", "section"]
PaceTier = Literal["brisk", "steady", "measured"]
PartKind = Literal[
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
# The parts each kind of source addresses; a pattern may still be covered whole (older tracks).
PART_KINDS = {
    "unit": {"block", "flashcard", "question", "objective", "summary"},
    "concept": {"concept"},
    "pattern": {"pattern", "cue", "workflow", "case", "marking", "pitfall", "variation", "example"},
    "exercise": {"statement", "step", "answer"},
}


class SeriesRef(Frozen):
    """Plan-owned multi-part series membership for a heavy Study unit or multi-part scope."""

    key: Key
    part: int = Field(ge=1, le=20)
    total: int = Field(ge=1, le=20)

    @model_validator(mode="after")
    def bounds(self) -> "SeriesRef":
        if self.part > self.total:
            raise ValueError("Series part cannot exceed total parts.")
        return self


class AssignedPart(Frozen):
    """One source part assigned by the audio plan to a specific track or series part."""

    kind: SourceKind = "unit"
    set: Key | None = None
    unit: Key
    part_kind: PartKind
    ref: Annotated[str, Field(min_length=1, max_length=120)]

    @model_validator(mode="after")
    def valid_part(self) -> "AssignedPart":
        _grouped(self.kind, self.set)
        if self.part_kind not in PART_KINDS[self.kind] or (
            self.part_kind in {"concept", "pattern"} and self.ref != self.unit
        ):
            raise ValueError(f"A {self.kind} source is not addressed by a {self.part_kind}.")
        return self

    @property
    def target(self) -> str:
        return target(self.kind, self.unit, self.set)

    @property
    def pair(self) -> tuple[str, str]:
        return (self.part_kind, self.ref)


class SpeechPause(Frozen):
    """An explicit pause after a 1-based sentence index in a chapter, replacing the default gap."""

    after: int = Field(ge=1, le=300)
    seconds: Annotated[float, Field(ge=0.5, le=8.0, allow_inf_nan=False)]
    kind: PauseKind = "equation"


class SpeechPace(Frozen):
    """Optional delivery pace override for one 1-based sentence index in a chapter."""

    sentence: int = Field(ge=1, le=300)
    pace: PaceTier


class TrackConcept(Frozen):
    """Compact display-only concept gloss shown alongside a Study track; never replaces audio."""

    term: Short
    meaning: Annotated[str, Field(min_length=1, max_length=300)]


def target(kind: str, key: str, group: str | None = None) -> str:
    """The course item an audio source maps to: a Study unit, an exercise of a set, or an
    Exam concept/pattern."""
    if kind == "exercise":
        return f"exercises/{group}/{key}"
    return f"study/{key}" if kind == "unit" else f"exam/{kind}s/{key}"


def _grouped(kind: str, group: str | None) -> None:
    if (kind == "exercise") != (group is not None):
        raise ValueError("An exercise source names its set, and only an exercise does.")


class AudioUnit(Frozen):
    kind: SourceKind = "unit"
    # The exercise's set; `unit` then holds the exercise key.
    set: Key | None = None
    unit: Key
    semantic_sha256: Digest

    @model_validator(mode="after")
    def grouped(self) -> "AudioUnit":
        _grouped(self.kind, self.set)
        return self

    @property
    def target(self) -> str:
        return target(self.kind, self.unit, self.set)


class AudioCoverage(Frozen):
    kind: SourceKind = "unit"
    set: Key | None = None
    unit: Key
    locator: Locator
    section: Key
    chapter: Key
    mode: Literal["spoken", "study_required", "missing"]
    reason: Annotated[str, Field(min_length=1, max_length=600)] | None = None

    @model_validator(mode="after")
    def disclosed(self) -> "AudioCoverage":
        if self.mode != "spoken" and not self.reason:
            raise ValueError("Non-spoken coverage names the specific dependency or gap.")
        _grouped(self.kind, self.set)
        if self.locator.kind not in PART_KINDS[self.kind] or (
            self.locator.kind in {"concept", "pattern"} and self.locator.ref != self.unit
        ):
            raise ValueError(f"A {self.kind} source is not addressed by a {self.locator.kind}.")
        return self

    @property
    def target(self) -> str:
        return target(self.kind, self.unit, self.set)


def exam_item(exam: "ExamContent | None", kind: str, key: str) -> "Concept | Pattern | None":
    items = () if exam is None else exam.concepts if kind == "concept" else exam.patterns
    return next((item for item in items if item.key == key), None)


def exam_hash(item: "Concept | Pattern") -> str:
    """Teaching identity of a cheatsheet entry or pattern; citations alone do not change it."""
    return sha256(canonical(item.model_dump(mode="json", exclude={"sources"}, exclude_none=True)))


def category_hash(title: str, units: tuple[AudioUnit, ...]) -> str:
    # exclude_none keeps the hash of tracks published before exercise sources had a set.
    return sha256(
        canonical(
            {"title": title, "units": [u.model_dump(mode="json", exclude_none=True) for u in units]}
        )
    )


class AudioCategory(Frozen):
    key: Key
    stem: Stem
    title: Short
    rules: AudioRules = 1
    mode: AudioMode | None = None
    series: SeriesRef | None = None
    units: tuple[AudioUnit, ...] = Field(max_length=300)
    category_sha256: Digest
    assigned: tuple[AssignedPart, ...] = Field(default=(), max_length=5000)
    coverage: tuple[AudioCoverage, ...] = Field(max_length=5000)

    @model_validator(mode="after")
    def consistent(self) -> "AudioCategory":
        has_v2 = self.mode is not None or self.series is not None or bool(self.assigned)
        if self.rules == 1 and has_v2:
            raise ValueError(
                "Legacy rules=1 audio records cannot carry v2 mode, series, or assigned."
            )
        units = [item.target for item in self.units]
        if len(units) != len(set(units)):
            raise ValueError("Category units must be unique and ordered.")
        if any(entry.target not in units for entry in self.coverage):
            raise ValueError("Coverage may reference only the category's units.")
        if any(entry.target not in units for entry in self.assigned):
            raise ValueError("Assigned parts may reference only the category's units.")
        assigned_keys = [(entry.target, entry.part_kind, entry.ref) for entry in self.assigned]
        if len(assigned_keys) != len(set(assigned_keys)):
            raise ValueError("Assigned parts must be unique within a category.")
        if category_hash(self.title, self.units) != self.category_sha256:
            raise ValueError("category_sha256 does not match the title and ordered units.")
        return self


class ChunkInput(Frozen):
    key: Key
    sha256: Digest


V1_RECEIPT_FIELDS: Final = frozenset(
    {
        "key",
        "stem",
        "title",
        "units",
        "category_sha256",
        "coverage",
        "source_references",
        "script",
        "track",
        "chapters",
        "voice",
        "chunk_inputs",
        "duration",
        "teaching_review",
        "validation",
    }
)


class AudioReceipt(AudioCategory):
    units: tuple[AudioUnit, ...] = Field(min_length=1, max_length=300)
    source_references: tuple[SourceVersion, ...] = Field(min_length=1, max_length=300)
    script: AudioFile
    track: AudioFile
    chapters: AudioFile
    voice: VoiceProfile
    chunk_inputs: tuple[ChunkInput, ...] = Field(min_length=1, max_length=5000)
    duration: PositiveSeconds
    teaching_review: TeachingReviewFile
    validation: MediaFile
    coverage: tuple[AudioCoverage, ...] = Field(min_length=1, max_length=5000)
    timeline_sha256: Digest | None = None
    concepts: tuple[TrackConcept, ...] = Field(default=(), max_length=40)

    @model_validator(mode="after")
    def chunks(self) -> "AudioReceipt":
        if self.rules == 1 and (self.timeline_sha256 is not None or self.concepts):
            raise ValueError("Legacy rules=1 receipts cannot carry timeline_sha256 or concepts.")
        if self.rules >= 2:
            if self.mode is None:
                raise ValueError("rules=2 receipts require an explicit mode.")
            if self.timeline_sha256 is None:
                raise ValueError("rules=2 receipts require timeline_sha256.")
        keys = [item.key for item in self.chunk_inputs]
        if len(keys) != len(set(keys)):
            raise ValueError("Chunk input keys must be unique.")
        if {entry.target for entry in self.coverage} != {unit.target for unit in self.units}:
            raise ValueError("Coverage must include every requested unit.")
        if not self.teaching_review.path.startswith(
            ".build/"
        ) or not self.validation.path.startswith(".build/"):
            raise ValueError("Audio review and validation evidence stays under audio/.build/.")
        expected = {
            "script": f"scripts/{self.stem}.txt",
            "track": f"tracks/{self.stem}.m4a",
            "chapters": f"chapters/{self.stem}.json",
        }
        for name, path in expected.items():
            if getattr(self, name).path != path:
                raise ValueError(f"{name} must use its category stem beneath audio/.")
        return self


def publication_hash(receipt: AudioReceipt) -> str:
    """Stable publication identity for listening verification.

    Legacy v1 receipts project the exact historical v1 fields so adding v2 metadata
    never invalidates pre-existing listening receipts.
    """
    if receipt.rules == 1:
        return sha256(canonical(receipt.model_dump(mode="json", include=V1_RECEIPT_FIELDS)))
    return sha256(canonical(receipt.model_dump(mode="json")))


class AudioManifest(Frozen):
    schema_version: Literal[1] = 1
    course_key: Key
    categories: dict[Key, AudioReceipt] = Field(default_factory=dict, max_length=300)

    @model_validator(mode="after")
    def identities(self) -> "AudioManifest":
        if any(key != item.key for key, item in self.categories.items()):
            raise ValueError("Audio manifest keys must match their receipt keys.")
        stems = [item.stem for item in self.categories.values()]
        if len(stems) != len(set(stems)):
            raise ValueError("Audio category stems must be unique.")
        return self


class PlannedAudio(AudioCategory):
    pending: Literal["new", "changed", "removed", "moved", "missing", "none"]
    voice_key: Key | None = None
    voice: VoiceProfile | None = None

    @model_validator(mode="after")
    def active(self) -> "PlannedAudio":
        if self.rules == 1 and self.voice_key is not None:
            raise ValueError("Legacy rules=1 planned entries cannot carry voice_key.")
        if self.rules >= 2 and self.pending != "removed" and self.mode is None:
            raise ValueError("Active rules=2 planned entries require an explicit mode.")
        if not self.units and self.pending != "removed":
            raise ValueError("Active planned categories need at least one unit.")
        unit_targets = {unit.target for unit in self.units}
        if self.pending == "none" and {entry.target for entry in self.coverage} != unit_targets:
            raise ValueError("Coverage targets must include every requested unit.")
        if (
            self.pending != "removed"
            and self.coverage
            and {entry.target for entry in self.coverage} != unit_targets
        ):
            raise ValueError("Coverage targets must include every requested unit.")
        return self


class AudioPlan(Frozen):
    schema_version: Literal[1] = 1
    course_key: Key
    content_sha256: Digest
    category_order: tuple[Key, ...] = Field(max_length=300)
    categories: dict[Key, PlannedAudio] = Field(default_factory=dict, max_length=300)

    @model_validator(mode="after")
    def identities(self) -> "AudioPlan":
        if any(key != item.key for key, item in self.categories.items()):
            raise ValueError("Audio plan keys must match category keys.")
        active_items = [item for item in self.categories.values() if item.pending != "removed"]
        active = {item.key for item in active_items}
        if (
            len(set(self.category_order)) != len(self.category_order)
            or set(self.category_order) != active
        ):
            raise ValueError("category_order lists every active category exactly once.")
        stems = [item.stem for item in self.categories.values()]
        if len(stems) != len(set(stems)):
            raise ValueError("Audio category stems must be unique.")

        # Plan-owned series invariants: every active series lists parts 1..total with matching
        # mode/total and disjoint non-objective assigned parts (objectives may span parts).
        series_groups: dict[str, list[PlannedAudio]] = {}
        standalone_claims: dict[tuple[str, str], str] = {}
        for item in active_items:
            scope_mode = item.mode or "legacy"
            if item.series is not None:
                series_groups.setdefault(item.series.key, []).append(item)
            else:
                for unit in item.units:
                    claim = (scope_mode, unit.target)
                    if claim in standalone_claims:
                        raise ValueError(
                            f"Unit {unit.target} already has an active {scope_mode} track."
                        )
                    standalone_claims[claim] = item.key

        order_pos = {key: idx for idx, key in enumerate(self.category_order)}
        for series_key, members in series_groups.items():
            totals = {m.series.total for m in members if m.series is not None}
            modes = {m.mode for m in members}
            scopes = {tuple(u.target for u in m.units) for m in members}
            if len(totals) != 1 or len(modes) != 1:
                raise ValueError(
                    f"Series '{series_key}' parts must agree on mode and total part count."
                )
            if len(scopes) != 1:
                raise ValueError(
                    f"Series '{series_key}' parts must share the exact same source unit scope."
                )
            scope_mode = next(iter(modes))
            if scope_mode != "study":
                raise ValueError(f"Series '{series_key}' requires mode='study'.")
            total = next(iter(totals))
            parts_seen = [m.series.part for m in members if m.series is not None]
            if len(parts_seen) != len(set(parts_seen)) or set(parts_seen) != set(
                range(1, total + 1)
            ):
                raise ValueError(
                    f"Series '{series_key}' must declare every part 1..{total} exactly once."
                )
            ordered_parts = [
                m.series.part
                for m in sorted(members, key=lambda item: order_pos[item.key])
                if m.series is not None
            ]
            if ordered_parts != list(range(1, total + 1)):
                raise ValueError(
                    f"Series '{series_key}' parts must appear in part order 1..{total} "
                    "in category_order."
                )
            claimed_targets = {unit.target for m in members for unit in m.units}
            for target_id in claimed_targets:
                claim = (scope_mode, target_id)
                if claim in standalone_claims:
                    raise ValueError(
                        f"Unit {target_id} already has an active {scope_mode} track or series."
                    )
                standalone_claims[claim] = f"series:{series_key}"
            seen_non_obj: set[tuple[str, str, str]] = set()
            for member in members:
                if total > 1 and not member.assigned:
                    raise ValueError(
                        f"Multi-part series '{series_key}' part {member.series.part} must declare "
                        "its assigned parts in the plan."
                    )
                for part in member.assigned:
                    if part.part_kind == "objective":
                        continue
                    slot = (part.target, part.part_kind, part.ref)
                    if slot in seen_non_obj:
                        raise ValueError(
                            f"Series '{series_key}' assigns {part.target} {part.ref} "
                            "to multiple parts."
                        )
                    seen_non_obj.add(slot)
        return self


class AudioChapter(Frozen):
    key: Key
    title: Short
    start: AudioSeconds
    end: PositiveSeconds

    @model_validator(mode="after")
    def interval(self) -> "AudioChapter":
        if self.end <= self.start:
            raise ValueError("Chapter end must follow its start.")
        return self


class AudioChapters(RootModel[tuple[AudioChapter, ...]]):
    @model_validator(mode="after")
    def ordered(self) -> "AudioChapters":
        if not self.root or len({c.key for c in self.root}) != len(self.root):
            raise ValueError("Audio chapters must be nonempty with unique keys.")
        if any(b.start < a.end for a, b in zip(self.root, self.root[1:], strict=False)):
            raise ValueError("Audio chapters must be ordered without overlaps.")
        return self


class AudioTool(Frozen):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    version: Annotated[str, Field(min_length=1, max_length=200)]


class AudioValidation(Frozen):
    schema_version: Literal[1] = 1
    artifact_sha256: Digest
    tool: AudioTool
    duration: PositiveSeconds
    codec: str
    container: str
    sample_rate: int = Field(gt=0)
    channels: int = Field(gt=0)
    decoded: bool
    loudness_lufs: float = Field(allow_inf_nan=False)
    true_peak_dbtp: float = Field(allow_inf_nan=False)
    probe: MediaFile
    decode: MediaFile
    loudness: MediaFile
