"""Course-local comments with confined private writes and compare-and-swap updates."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import assert_never

from filelock import FileLock
from pydantic import ValidationError

from tum_mcp.course.app.comment_models import (
    Anchor,
    Comment,
    Comments,
    Create,
    Delete,
    Edit,
    ExamAnchor,
    ExerciseAnchor,
    ExploreAnchor,
    LectureAnchor,
    Operation,
    SetStatus,
)
from tum_mcp.course.project.models import StudyState
from tum_mcp.course.project.store import (
    Write,
    apply,
    digest,
    load_state,
    private_name,
    private_path,
    read_bytes,
)
from tum_mcp.errors import CampusError, Code

LIMIT = 2 * 1024 * 1024


def _without_development_versions(before: bytes) -> bytes:
    """The comment file without the "version" that a development build between 0.29.1 and
    this one saved on section, exercise and exam anchors. 0.29.1 rejects that field, so it is
    never written back; the anchor is otherwise read as saved. A file holding no such version,
    or not readable as comments, is returned as it is, for validation to accept or report."""
    if b'"version"' not in before:
        return before
    try:
        document = json.loads(before)
        anchors = [comment["anchor"] for comment in document.get("comments", [])]
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return before
    legacy = [
        anchor
        for anchor in anchors
        if isinstance(anchor, dict)
        and isinstance(view := anchor.get("view"), str)
        and view in {"content", "flashcards", "practice", "exercises", "exam"}
        and type(anchor.get("version")) is int
        and anchor["version"] in {1, 2}
    ]
    if not legacy:
        return before
    for anchor in legacy:
        del anchor["version"]
    return json.dumps(document).encode()


def _read(root: Path, *, state: StudyState | None = None) -> tuple[Comments, bytes | None]:
    state = load_state(root) if state is None else state
    identity = digest(json.dumps([state.course.key, state.course.semester]).encode())
    path = private_path(root, "comments.json")
    if path.exists() and path.stat().st_size > LIMIT:
        raise CampusError(Code.WORKSPACE_CONFLICT, "Comments exceed the local storage limit.")
    before = read_bytes(path)
    try:
        document = (
            Comments.model_validate_json(_without_development_versions(before))
            if before is not None
            else Comments(course_identity=identity)
        )
    except ValidationError:
        raise CampusError(
            Code.INVALID_RESPONSE, "Invalid comment file preserved; review it locally."
        ) from None
    if document.course_identity != identity:
        raise CampusError(Code.SCOPE_DENIED, "Comments belong to another course project.")
    return document, before


def _revision(document: Comments, before: bytes | None) -> str:
    return digest(before if before is not None else document.model_dump_json(indent=2).encode())


def read_comments(root: Path) -> dict:
    root = root.expanduser().resolve()
    state = load_state(root)
    with FileLock(str(private_path(root, "comments.lock"))):
        document, before = _read(root, state=state)
        return document.model_dump(mode="json") | {"revision": _revision(document, before)}


def change_comment(root: Path, operation: Operation) -> dict:
    root = root.expanduser().resolve()
    state = load_state(root)
    with FileLock(str(private_path(root, "comments.lock"))):
        document, before = _read(root, state=state)
        if operation.course_identity != document.course_identity:
            raise CampusError(Code.SCOPE_DENIED, "Comment request belongs to another course.")
        if operation.expected_revision != _revision(document, before):
            raise CampusError(Code.STALE_RESULT, "Comments changed. Review before retrying.")
        now = datetime.now(UTC)
        items = list(document.comments)
        index = next((i for i, item in enumerate(items) if item.id == operation.id), None)
        match operation:
            case Create():
                if index is not None:
                    raise CampusError(Code.WORKSPACE_CONFLICT, "This comment is already saved.")
                if len(items) >= 500:
                    raise CampusError(Code.ACTION_REQUIRED, "The project has reached 500 comments.")
                if isinstance(operation.anchor, ExploreAnchor):
                    from tum_mcp.course.app.build import explore_revision, read_content

                    anchor = operation.anchor
                    content = read_content(root)
                    material = next(
                        (
                            item
                            for unit in content.units
                            if unit.key == anchor.unit_key
                            for item in unit.explore
                            if item.key == anchor.item_key
                        ),
                        None,
                    )
                    if material is None or not any(
                        block.key == anchor.block_key for block in material.blocks
                    ):
                        raise CampusError(
                            Code.SCOPE_DENIED, "This Explore passage no longer exists."
                        )
                    if explore_revision(material) != anchor.semantic_revision:
                        raise CampusError(
                            Code.STALE_RESULT, "Explore material changed. Reload before commenting."
                        )
                elif isinstance(operation.anchor, LectureAnchor):
                    from tum_mcp.course.lecture.data import read_lectures

                    content = read_lectures(root)
                    lecture = (
                        next(
                            (
                                item
                                for item in content.lectures
                                if item.key == operation.anchor.lecture_key
                            ),
                            None,
                        )
                        if content
                        else None
                    )
                    if lecture is None or not any(
                        item.key == operation.anchor.section_key for item in lecture.entries
                    ):
                        raise CampusError(
                            Code.SCOPE_DENIED, "This lecture passage no longer exists."
                        )
                    if lecture.semantic_revision != operation.anchor.semantic_revision:
                        raise CampusError(
                            Code.STALE_RESULT,
                            "Lecture highlights changed. Reload before commenting.",
                        )
                items.append(
                    Comment(
                        id=operation.id,
                        anchor=operation.anchor,
                        text=operation.text,
                        created_at=now,
                        updated_at=now,
                    )
                )
            case Edit() | SetStatus() | Delete():
                if index is None:
                    raise CampusError(Code.STALE_RESULT, "This comment was removed.")
                original = items[index]
                match operation:
                    case Edit():
                        items[index] = original.model_copy(
                            update={
                                "text": operation.text,
                                "status": "open",
                                "resolution": "",
                                "updated_at": now,
                            }
                        )
                    case SetStatus():
                        items[index] = original.model_copy(
                            update={
                                "status": operation.status,
                                "resolution": operation.resolution
                                if operation.status == "resolved"
                                else "",
                                "updated_at": now,
                            }
                        )
                    case Delete():
                        items.pop(index)
                    case unreachable:
                        assert_never(unreachable)
            case unreachable:
                assert_never(unreachable)
        version = max(
            document.schema_version,
            4
            if any(isinstance(item.anchor, ExploreAnchor) for item in items)
            else 3
            if any(isinstance(item.anchor, LectureAnchor) for item in items)
            else 2,
        )
        updated = document.model_copy(update={"schema_version": version, "comments": tuple(items)})
        after = updated.model_dump_json(indent=2).encode()
        if len(after) > LIMIT:
            raise CampusError(Code.ACTION_REQUIRED, "Comments exceed the local storage limit.")
        apply(root, (Write(private_name(root, "comments.json"), before, after),))
        return updated.model_dump(mode="json") | {"revision": digest(after)}


def keyed(value: object, key: str) -> dict | None:
    """The first object in the data whose `key` is `key`."""
    if isinstance(value, dict):
        if value.get("key") == key:
            return value
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            if (found := keyed(item, key)) is not None:
                return found
    return None


def _child(parent: dict, collection: str, key: str) -> dict:
    # Only direct children can own the next part of the anchor. A nested card,
    # for example, can have the same key as a later unit.
    return next((row for row in parent.get(collection, ()) if row.get("key") == key), {})


def _exists(anchor: object, data: dict[str, dict]) -> bool:
    """Whether the item a comment is anchored to is still in the course."""
    match anchor:
        case ExploreAnchor():
            unit = _child(data["content"], "units", anchor.unit_key)
            item = _child(unit, "explore", anchor.item_key)
            return bool(_child(item, "blocks", anchor.block_key))
        case LectureAnchor():
            lecture = _child(data["lectures"], "lectures", anchor.lecture_key)
            return any(
                _child(lecture, group, anchor.section_key)
                for group in ("chapters", "notes", "highlights")
            )
        case ExerciseAnchor():
            group = _child(data["exercises"], "sets", anchor.set_key)
            return bool(_child(group, "exercises", anchor.exercise_key))
        case ExamAnchor():
            kind, _, key = anchor.item_key.partition(":")
            exam = data["exam"]
            if kind == "question":
                return any(
                    _child(variant, "questions", key)
                    for sitting in exam.get("sittings", ())
                    for variant in sitting["variants"]
                )
            return bool(_child(exam, kind + "s", key))
        case Anchor():
            unit = _child(data["content"], "units", anchor.unit_key)
            if anchor.item_key is None:
                return bool(unit)
            collection = "flashcards" if anchor.view == "flashcards" else "questions"
            return bool(_child(unit, collection, anchor.item_key))
    return True


def prune_comments(root: Path, data: dict[str, dict], *, state: StudyState | None = None) -> int:
    """Deletes comments whose unit, exercise, exam item, lecture section or Explore passage
    no longer exists; returns how many. `data` holds each workspace's JSON (empty if absent).
    A comment file the preview cannot read is left for the preview to report."""
    if not private_path(root, "comments.json").exists():
        return 0
    with FileLock(str(private_path(root, "comments.lock"))):
        try:
            document, before = _read(root, state=state)
        except CampusError:
            return 0
        kept = tuple(item for item in document.comments if _exists(item.anchor, data))
        if len(kept) == len(document.comments):
            return 0
        after = document.model_copy(update={"comments": kept}).model_dump_json(indent=2).encode()
        apply(root, (Write(private_name(root, "comments.json"), before, after),))
        return len(document.comments) - len(kept)
