"""Source-bound lecture projection and explicit preparation freshness checks."""

from pathlib import Path

from pydantic import JsonValue, ValidationError

from tum_mcp.course.content.store import read_json
from tum_mcp.course.lecture.content import LectureContent
from tum_mcp.course.lecture.thumbnails import verify_thumbnails
from tum_mcp.course.project.models import StudyState
from tum_mcp.course.project.store import ReadObserver, confined, digest, load_state
from tum_mcp.errors import CampusError, Code
from tum_mcp.lecture_processing.receipts import (
    InvalidReceipt,
    read_receipt,
    source_text,
    usable_receipt,
)
from tum_mcp.lecture_processing.timeline import watch_link


def read_lectures(root: Path) -> LectureContent | None:
    body = read_json(root, "lectures")
    if body is None:
        return None
    try:
        return LectureContent.model_validate_json(body)
    except ValidationError as error:
        errors = error.errors(include_input=False)
        for item in errors:
            if item["type"] == "lecture_note_watch_time":
                raise CampusError(Code.INVALID_RESPONSE, item["msg"]) from None
        locations = [".".join(map(str, item["loc"])) for item in errors]
        raise CampusError(
            Code.INVALID_RESPONSE,
            "Invalid lecture notes or highlights at: "
            + ", ".join(locations[:5])
            + ". See study schema lectures.",
        ) from None


def stale_lectures(
    root: Path,
    state: StudyState,
    content: LectureContent,
    *,
    read_observer: ReadObserver | None = None,
) -> tuple[str, ...]:
    if state.course.key != content.course_key:
        raise CampusError(Code.SCOPE_DENIED, "Lecture content belongs to a different course.")
    resources = {item.resource.key: item for item in state.resources}
    bindings = {item.key: item for item in state.course.bindings}
    evidence = {item.key: item for item in content.evidence}
    stale: set[str] = set()
    for lecture in content.lectures:
        if lecture.recording.synthetic != state.course.synthetic:
            raise CampusError(
                Code.SCOPE_DENIED,
                "Synthetic lecture evidence cannot be mixed with real course notes.",
            )
        for source in lecture.sources:
            stored = resources.get(source.key)
            if stored is None or stored.status != "current" or stored.sha256 != source.sha256:
                stale.add(lecture.key)
                continue
            relative = stored.path
            if relative is None:
                stale.add(lecture.key)
                continue
            path = confined(root, relative)
            if not path.is_file():
                stale.add(lecture.key)
                continue
            body = path.read_bytes()
            if read_observer is not None:
                read_observer(path, body)
            if digest(body) != source.sha256:
                stale.add(lecture.key)
        primary = {
            evidence[key].source_key
            for entry in (*lecture.entries, *lecture.moments)
            for key in entry.evidence
        }
        for key in primary:
            stored = resources.get(key)
            if stored is None:
                stale.add(lecture.key)
                continue
            binding = bindings[stored.resource.binding]
            if not lecture.recording.synthetic and (
                binding.provider != "tum_live"
                or binding.course_id != str(lecture.recording.course_id)
                or binding.course_slug != lecture.recording.course_slug
                or stored.resource.url != watch_link(lecture.recording, 0).removesuffix("?t=0")
            ):
                raise CampusError(
                    Code.SCOPE_DENIED,
                    "Timed lecture evidence belongs to another bound course or recording.",
                )
        if not lecture.recording.synthetic:
            try:
                receipt = usable_receipt(
                    root, lecture.recording.key, state=state, read_observer=read_observer
                )
            except CampusError as error:
                if error.code == Code.SCOPE_DENIED:
                    raise
                stale.add(lecture.key)
                continue
            expected = digest(source_text(receipt).encode())
            if (
                receipt.recording != lecture.recording
                or any(resources[key].sha256 != expected for key in primary if key in resources)
                or receipt.validity.eligible != lecture.coverage.eligible
                or receipt.validity.excluded != lecture.coverage.excluded
                or receipt.processed != lecture.coverage.processed
                or receipt.missing != lecture.coverage.missing
                or (lecture.coverage.status == "complete" and receipt.status != "prepared")
            ):
                stale.add(lecture.key)
            verify_thumbnails(
                root, lecture, state=state, receipt=receipt, read_observer=read_observer
            )
    return tuple(sorted(stale))


def render_lectures(
    root: Path, content: LectureContent, *, state: StudyState | None = None
) -> dict[str, JsonValue]:
    value = content.model_dump(mode="json")
    evidence = {item.key: item for item in content.evidence}
    loaded_state = state
    for lecture, rendered in zip(content.lectures, value["lectures"], strict=True):
        rendered["revision"] = lecture.semantic_revision
        if lecture.recording.synthetic:
            rendered["evidence_as_of"] = lecture.checked_at
        else:
            if loaded_state is None:
                loaded_state = load_state(root)
            rendered["evidence_as_of"] = usable_receipt(
                root, lecture.recording.key, state=loaded_state
            ).checked_at
        rendered["source_link"] = watch_link(lecture.recording, 0).removesuffix("?t=0")
        for chapter, body in zip(lecture.chapters, rendered["chapters"], strict=True):
            body["url"] = watch_link(lecture.recording, chapter.interval.start_s)
            for moment in body.get("moments", []):
                moment["url"] = watch_link(lecture.recording, moment["at"])
        for highlight, body in zip(lecture.highlights, rendered["highlights"], strict=True):
            body["url"] = watch_link(lecture.recording, highlight.interval.start_s)
            for step, rendered_step in zip(highlight.steps, body["steps"], strict=True):
                rendered_step["url"] = watch_link(lecture.recording, step.at or 0)
        for note, body in zip(lecture.notes, rendered["notes"], strict=True):
            speech = [evidence[key] for key in note.evidence if evidence[key].kind != "frame"]
            anchor = min(speech, key=lambda item: item.interval.start_s)
            at = anchor.interval.start_s if note.at is None else note.at
            body["recording_source"] = anchor.source_key
            body["at_s"] = at
            body["url"] = watch_link(lecture.recording, at)
    return value


def lecture_health(
    root: Path, content: LectureContent, *, state: StudyState | None = None
) -> tuple[dict[str, JsonValue], ...]:
    result: list[dict[str, JsonValue]] = []
    loaded_state = state
    for lecture in content.lectures:
        if lecture.recording.synthetic:
            result.append(
                {"key": lecture.key, "preparation": "synthetic", "as_of": lecture.checked_at}
            )
            continue
        try:
            if loaded_state is None:
                loaded_state = load_state(root)
            receipt = read_receipt(root, lecture.recording.key, state=loaded_state)
            result.append(
                {
                    "key": lecture.key,
                    "preparation": receipt.status,
                    "as_of": receipt.checked_at,
                    "reason": receipt.reason if isinstance(receipt, InvalidReceipt) else "",
                }
            )
        except CampusError as error:
            result.append(
                {"key": lecture.key, "preparation": "unavailable", "reason": error.code.value}
            )
    return tuple(result)
