"""Course-local comments with confined private writes and compare-and-swap updates."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from functools import cache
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
from tum_mcp.course.content.exam import ExamContent, variant_revision
from tum_mcp.course.content.exam_data import read_exam
from tum_mcp.course.content.exercise_data import read_exercises
from tum_mcp.course.content.exercises import ExerciseContent, exercise_revision
from tum_mcp.course.content.study import Block, DefinitionBlock, opens_section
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
# A field numbered by reading section: statement:2, block:0, solution-note:1 or step:block:0.
SECTION_FIELD = re.compile(
    r"(?:(?P<step>[^:]+):)?(?P<kind>statement|block|solution-note):(?P<number>\d+)"
)
# Marks a field whose passage cannot be told. No passage has it, so its comment stays unplaced.
UNPLACED = " (development build)"


def _section_numbers(blocks: tuple[Block, ...]) -> list[str]:
    """This build's number for each reading section of `blocks`, in page order, as
    sectionField in the app's comments/anchors.mjs gives it: a section that a definition
    titled apart from its term opens after the first is numbered after the one above (1+1)."""
    numbers: list[str] = []
    number, split = -1, 0
    for position, block in enumerate(blocks):
        if position and not opens_section(block):
            continue
        if number >= 0 and isinstance(block, DefinitionBlock):
            split += 1
        else:
            number, split = number + 1, 0
        numbers.append(f"{number}+{split}" if split else str(number))
    return numbers


def _development_field(
    anchor: dict[str, object],
    exercises: Callable[[], ExerciseContent | None],
    exam: Callable[[], ExamContent | None],
) -> object:
    """The field of an anchor the development build saved with version 2, as this build
    numbers it. That build numbered every reading section of an exercise or a guided exam
    question in order, so such a number is converted from the item's blocks, while the item
    is unchanged since. When its passage cannot be told, the field is marked unplaced."""
    field, view = anchor.get("field"), anchor.get("view")
    if not isinstance(field, str) or view not in {"exercises", "exam"}:
        return field
    found = SECTION_FIELD.fullmatch(field)
    if found is None:
        return field
    kind, blocks = found["kind"], None
    if view == "exercises":
        step = anchor.get("step_key")
        # Statement and solution-note sections are an exercise's own; block sections a step's.
        if found["step"] is not None or (kind == "block") != (step is not None):
            return field
        content = exercises()
        exercise = next(
            (
                item
                for group in (content.sets if content else ())
                if group.key == anchor.get("set_key")
                for item in group.exercises
                if item.key == anchor.get("exercise_key")
            ),
            None,
        )
        if exercise and exercise_revision(exercise) == anchor.get("exercise_revision"):
            if kind == "statement":
                blocks = exercise.statement
            elif kind == "solution-note":
                blocks = exercise.solution.notes
            else:
                blocks = next((item.blocks for item in exercise.steps if item.key == step), None)
    else:
        # A guided question shows its step blocks and solution notes as an exercise does. Its
        # statement, and a mock paper's, has one passage per block in both builds.
        item_key, step = anchor.get("item_key"), found["step"]
        if not (isinstance(item_key, str) and item_key.startswith("question:")) or (
            kind == "statement" or (kind == "block") != (step is not None)
        ):
            return field
        paper = exam()
        questions = [
            (variant, question)
            for sitting in (paper.sittings if paper else ())
            for variant in sitting.variants
            for question in variant.questions
            if question.key == item_key.removeprefix("question:")
        ]
        if len(questions) == 1 and variant_revision(questions[0][0]) == anchor.get("item_revision"):
            question = questions[0][1]
            if kind == "solution-note":
                blocks = question.solution.notes if question.solution else None
            elif question.guidance:
                blocks = next(
                    (item.blocks for item in question.guidance.steps if item.key == step), None
                )
    numbers, number = _section_numbers(blocks) if blocks else [], int(found["number"])
    if number < len(numbers) and found.start("number") + len(numbers[number]) <= 100:
        return field[: found.start("number")] + numbers[number]
    return (field + UNPLACED)[-100:]


def _without_development_versions(root: Path, before: bytes) -> bytes:
    """The comment file without the "version" that a development build between 0.29.1 and
    this one saved on section, exercise and exam anchors. 0.29.1 rejects that field, so it is
    never written back. A file holding no such version, or not readable as comments, is
    returned as it is, for validation to accept or report."""
    try:
        document = json.loads(before)
        anchors = [comment["anchor"] for comment in document.get("comments", [])]
    except (ValueError, TypeError, KeyError, AttributeError):
        return before
    legacy: list[dict[str, object]] = [
        anchor
        for anchor in anchors
        if isinstance(anchor, dict)
        and anchor.get("view") in {"content", "flashcards", "practice", "exercises", "exam"}
        and type(anchor.get("version")) is int
        and anchor["version"] in {1, 2}
    ]
    if not legacy:
        return before
    exercises, exam = cache(lambda: read_exercises(root)), cache(lambda: read_exam(root))
    for anchor in legacy:
        if anchor.pop("version") == 2:
            anchor["field"] = _development_field(anchor, exercises, exam)
    return json.dumps(document).encode()


def _read(root: Path) -> tuple[Comments, bytes | None]:
    state = load_state(root)
    identity = digest(json.dumps([state.course.key, state.course.semester]).encode())
    path = private_path(root, "comments.json")
    if path.exists() and path.stat().st_size > LIMIT:
        raise CampusError(Code.WORKSPACE_CONFLICT, "Comments exceed the local storage limit.")
    before = read_bytes(path)
    try:
        document = (
            Comments.model_validate_json(_without_development_versions(root, before))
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
    load_state(root)
    with FileLock(str(private_path(root, "comments.lock"))):
        document, before = _read(root)
        return document.model_dump(mode="json") | {"revision": _revision(document, before)}


def change_comment(root: Path, operation: Operation) -> dict:
    root = root.expanduser().resolve()
    load_state(root)
    with FileLock(str(private_path(root, "comments.lock"))):
        document, before = _read(root)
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


def _exists(anchor: object, data: dict[str, dict]) -> bool:
    """Whether the item a comment is anchored to is still in the course."""
    match anchor:
        case ExploreAnchor():
            unit = keyed(data["content"].get("units", []), anchor.unit_key)
            item = keyed((unit or {}).get("explore", []), anchor.item_key)
            return keyed((item or {}).get("blocks", []), anchor.block_key) is not None
        case LectureAnchor():
            lecture = keyed(data["lectures"].get("lectures", []), anchor.lecture_key)
            return keyed(list((lecture or {}).values()), anchor.section_key) is not None
        case ExerciseAnchor():
            group = keyed(data["exercises"].get("sets", []), anchor.set_key)
            return keyed((group or {}).get("exercises", []), anchor.exercise_key) is not None
        case ExamAnchor():
            return keyed(data["exam"], anchor.item_key.partition(":")[2]) is not None
        case Anchor():
            unit = keyed(data["content"].get("units", []), anchor.unit_key)
            return unit is not None and (
                anchor.item_key is None or keyed(unit, anchor.item_key) is not None
            )
    return True


def prune_comments(root: Path, data: dict[str, dict]) -> int:
    """Deletes comments whose unit, exercise, exam item, lecture section or Explore passage
    no longer exists; returns how many. `data` holds each workspace's JSON (empty if absent).
    A comment file the preview cannot read is left for the preview to report."""
    if not private_path(root, "comments.json").exists():
        return 0
    with FileLock(str(private_path(root, "comments.lock"))):
        try:
            document, before = _read(root)
        except CampusError:
            return 0
        kept = tuple(item for item in document.comments if _exists(item.anchor, data))
        if len(kept) == len(document.comments):
            return 0
        after = document.model_copy(update={"comments": kept}).model_dump_json(indent=2).encode()
        apply(root, (Write(private_name(root, "comments.json"), before, after),))
        return len(document.comments) - len(kept)
