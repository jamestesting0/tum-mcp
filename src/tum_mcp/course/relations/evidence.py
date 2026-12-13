"""Budgeted, request-local checks that an item's cited sources and lecture evidence are current."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from tum_mcp.course.content.study import SourceVersion
from tum_mcp.course.lecture.content import Lecture
from tum_mcp.course.lecture.data import stale_lectures
from tum_mcp.course.lecture.evidence import Evidence
from tum_mcp.course.project.store import confined
from tum_mcp.course.relations.store import CourseInputs, Observation
from tum_mcp.errors import CampusError, Code
from tum_mcp.lecture_processing.receipts import evidence_bytes

EvidenceState = Literal["current", "stale", "unverified", "unknown"]


@dataclass(frozen=True, slots=True)
class Validity:
    state: EvidenceState
    reason: str = ""

    @property
    def current(self) -> bool:
        return self.state == "current"


@dataclass(slots=True)
class EvidenceChecks:
    """Mutable per-request memo and budget; never stores anything on disk."""

    inputs: CourseInputs
    # A full pass (corpus freezing) checks every payload without the request budget.
    full: bool = False
    sources: dict[tuple[str, str], Validity] = field(default_factory=dict)
    lectures: dict[str, Validity] = field(default_factory=dict)
    payloads: set[str] = field(default_factory=set)
    exhausted: bool = False
    _lectures_by_key: dict[str, Lecture] = field(default_factory=dict, init=False, repr=False)
    _evidence_index: dict[str, tuple[int, Evidence]] = field(
        default_factory=dict, init=False, repr=False
    )
    _lecture_evidence_keys: dict[str, frozenset[str]] = field(
        default_factory=dict, init=False, repr=False
    )

    def __post_init__(self) -> None:
        if content := self.inputs.lectures:
            self._lectures_by_key = {item.key: item for item in content.lectures}
            self._evidence_index = {
                item.key: (idx, item) for idx, item in enumerate(content.evidence)
            }
            self._lecture_evidence_keys = {
                item.key: frozenset(e for section in item.entries for e in section.evidence)
                for item in content.lectures
            }

    def timed_records(self, keys: Iterable[str]) -> list[Evidence]:
        """Look up timed evidence records by key in the lecture workspace's original order."""
        found: list[tuple[int, Evidence]] = []
        seen: set[str] = set()
        for key in keys:
            if key in seen:
                continue
            seen.add(key)
            if (entry := self._evidence_index.get(key)) is not None:
                found.append(entry)
        if len(found) > 1:
            found.sort(key=lambda pair: pair[0])
        return [record for _, record in found]

    def source(self, version: SourceVersion) -> Validity:
        identity = (version.key, version.sha256)
        if identity in self.sources:
            return self.sources[identity]
        stored = self.inputs.resources.get(version.key)
        if stored is None:
            result = Validity("unknown", "source is not in the current inventory")
        elif stored.status != "current" or stored.sha256 != version.sha256 or stored.path is None:
            result = Validity("stale", "source state or expected revision is not current")
        elif not self.full and version.key not in self.payloads and len(self.payloads) >= 64:
            self.exhausted = True
            result = Validity("unverified", "source verification budget exhausted")
        else:
            self.payloads.add(version.key)
            path = confined(self.inputs.root, stored.path)
            try:
                actual = self.inputs.reader.fingerprint(path, 50 * 1024**2)
            except OSError:
                result = Validity("unverified", "source payload could not be read")
            except CampusError as error:
                if error.code != Code.INVALID_RESPONSE:
                    raise
                result = Validity("unverified", "source payload is occupied or oversized")
            else:
                self.inputs.reader.record(path, Observation(actual, 50 * 1024**2))
                result = (
                    Validity("current")
                    if actual == version.sha256
                    else Validity("stale", "source bytes are missing or changed")
                )
        self.sources[identity] = result
        return result

    def lecture(self, key: str) -> Validity:
        if key in self.lectures:
            return self.lectures[key]
        content = self.inputs.lectures
        lecture = self._lectures_by_key.get(key) if content else None
        if content is None or lecture is None:
            return Validity("unknown", "lecture is missing")
        new_sources = {s.key for s in lecture.sources} - self.payloads
        if not self.full and (len(self.lectures) >= 4 or len(self.payloads | new_sources) > 64):
            self.exhausted = True
            return Validity("unverified", "lecture verification budget exhausted")
        checks = [self.source(source) for source in lecture.sources]
        failed = next((check for check in checks if not check.current), None)
        if failed is not None:
            self.lectures[key] = failed
            return failed
        selected = content.model_copy(update={"lectures": (lecture,)})
        try:
            stale = stale_lectures(
                self.inputs.root,
                self.inputs.state,
                selected,
                read_observer=self.inputs.reader.observe,
            )
            if not lecture.recording.synthetic:
                evidence_bytes(
                    self.inputs.root,
                    lecture.recording.key,
                    "transcript.json",
                    read_observer=self.inputs.reader.observe,
                )
        except OSError:
            result = Validity("stale", "cached lecture evidence could not be read")
        except CampusError as error:
            if error.code in {Code.SCOPE_DENIED, Code.WORKSPACE_CONFLICT}:
                raise CampusError(
                    error.code, "Cached lecture evidence is outside this course scope."
                ) from None
            result = Validity("stale", f"cached lecture evidence failed {error.code}")
        else:
            result = (
                Validity("stale", "lecture source or receipt is stale")
                if stale
                else Validity("current")
            )
        self.lectures[key] = result
        return result

    def timed(self, lecture_key: str, evidence_key: str) -> Validity:
        content = self.inputs.lectures
        if content is None:
            return Validity("unknown", "lecture workspace is missing")
        lecture = self._lectures_by_key.get(lecture_key)
        indexed = self._evidence_index.get(evidence_key)
        evidence = indexed[1] if indexed is not None else None
        if lecture is None or evidence is None:
            return Validity("unknown", "timed evidence reference is missing")
        if evidence.interval is None or not evidence.reviewed or evidence.uncertainty:
            return Validity("stale", "timed evidence is unreviewed or uncertain")
        if evidence.key not in self._lecture_evidence_keys[lecture.key]:
            return Validity("stale", "timed evidence belongs to a different lecture")
        if any(
            span.start_s < evidence.interval.end_s and evidence.interval.start_s < span.end_s
            for span in lecture.coverage.uncertain
        ):
            return Validity("stale", "timed evidence overlaps uncertain coverage")
        return self.lecture(lecture.key)

    def selection(self, key: str, keys: tuple[str, ...] | None = None) -> tuple[Validity, ...]:
        lecture = self._lectures_by_key.get(key)
        if lecture is None:
            return (Validity("unknown", "lecture is missing"),)
        selected = keys if keys is not None else tuple(self._lecture_evidence_keys[key])
        if not selected:
            return (Validity("unknown", "no timed evidence for this lecture item"),)
        return tuple(self.timed(key, e) for e in sorted(selected))
