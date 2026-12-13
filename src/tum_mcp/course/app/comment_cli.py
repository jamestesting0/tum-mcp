"""Small agent handoff: read passage feedback and resolve only a reviewed revision."""

import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import typer

from tum_mcp.course.content.store import present
from tum_mcp.errors import CampusError, Code

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)


@app.command(name="list")
def list_comments(
    project: Path,
    status: Annotated[Literal["open", "resolved", "all"], typer.Option()] = "open",
    unit: Annotated[str | None, typer.Option()] = None,
    view: Annotated[
        Literal["content", "flashcards", "practice", "explore", "exercises", "lectures", "exam"]
        | None,
        typer.Option(),
    ] = None,
    exercise: Annotated[str | None, typer.Option()] = None,
    lecture: Annotated[str | None, typer.Option()] = None,
    limit: Annotated[int, typer.Option(min=1, max=100)] = 20,
    offset: Annotated[int, typer.Option(min=0)] = 0,
) -> None:
    """Read feedback as literal data, with the optimistic revision needed for resolution."""
    from tum_mcp.course.app.build import explore_revision, read_content, unit_revision
    from tum_mcp.course.app.comments import read_comments
    from tum_mcp.course.content.exercise_data import read_exercises
    from tum_mcp.course.content.exercises import exercise_revision
    from tum_mcp.course.lecture.data import read_lectures

    result = read_comments(project)
    root = project.expanduser().resolve()
    filtered = []
    for item in result["comments"]:
        if status != "all" and item["status"] != status:
            continue
        anchor = item["anchor"]
        if unit is not None and anchor.get("unit_key") != unit:
            continue
        if exercise is not None and anchor.get("exercise_key") != exercise:
            continue
        if lecture is not None and anchor.get("lecture_key") != lecture:
            continue
        if view is not None and anchor["view"] != view:
            continue
        filtered.append(item)
    page = filtered[offset : offset + limit]
    views = {item["anchor"]["view"] for item in page}
    units = (
        {item.key: item for item in read_content(root).units}
        if views - {"lectures", "exam", "exercises"} and present(root, "study")
        else {}
    )
    exercises = {}
    if "exercises" in views and (content := read_exercises(root)):
        exercises = {item.key: item for group in content.sets for item in group.exercises}
    lectures = {}
    if "lectures" in views and (notes := read_lectures(root)):
        lectures = {item.key: item for item in notes.lectures}
    exam_items: dict[str, str] = {}
    if "exam" in views:
        from tum_mcp.course.content.exam_data import exam_revisions, read_exam

        if exam := read_exam(root):
            exam_items = exam_revisions(exam)
    unit_revs: dict[str, str] = {}
    explore_revs: dict[tuple[str, str], str] = {}
    exercise_revs: dict[str, str] = {}
    chosen = []
    for item in page:
        anchor = item["anchor"]
        if anchor["view"] == "lectures":
            current = lectures.get(anchor["lecture_key"])
            revision = current.semantic_revision if current else None
            previous = anchor["semantic_revision"]
            exists = current and any(
                entry.key == anchor["section_key"] for entry in current.entries
            )
        elif anchor["view"] == "explore":
            owner = units.get(anchor["unit_key"])
            material = (
                next((part for part in owner.explore if part.key == anchor["item_key"]), None)
                if owner
                else None
            )
            if material is not None:
                rev_key = (anchor["unit_key"], anchor["item_key"])
                revision = explore_revs.get(rev_key)
                if revision is None:
                    revision = explore_revs[rev_key] = explore_revision(material)
            else:
                revision = None
            previous = anchor["semantic_revision"]
            exists = material and any(b.key == anchor["block_key"] for b in material.blocks)
        elif anchor["view"] == "exam":
            revision = exam_items.get(anchor["item_key"])
            previous = anchor["item_revision"]
            exists = revision is not None
        elif anchor["view"] == "exercises":
            current = exercises.get(anchor["exercise_key"])
            if current is not None:
                revision = exercise_revs.get(anchor["exercise_key"])
                if revision is None:
                    revision = exercise_revs[anchor["exercise_key"]] = exercise_revision(current)
            else:
                revision = None
            previous = anchor["exercise_revision"]
            exists = current is not None
        else:
            current = units.get(anchor["unit_key"])
            if current is not None:
                revision = unit_revs.get(anchor["unit_key"])
                if revision is None:
                    revision = unit_revs[anchor["unit_key"]] = unit_revision(current)
            else:
                revision = None
            previous = anchor["unit_revision"]
            exists = current is not None
        context = (
            "missing_unit"
            if not exists
            else "current"
            if revision == previous
            else "content_changed"
        )
        chosen.append(item | {"content_state": context})
    result["comments"] = chosen
    result["total"] = len(filtered)
    result["next_offset"] = offset + limit if offset + limit < len(filtered) else None
    typer.echo(json.dumps(result, indent=2))


@app.command()
def resolve(
    project: Path,
    comment_id: UUID,
    expected_revision: Annotated[str, typer.Option()],
    resolution_file: Annotated[Path, typer.Option()],
) -> None:
    """Mark one verified note resolved, preserving any concurrently edited feedback."""
    from pydantic import ValidationError

    from tum_mcp.course.app.comment_models import SetStatus
    from tum_mcp.course.app.comments import change_comment, read_comments

    if not resolution_file.is_file() or resolution_file.stat().st_size > 8000:
        raise CampusError(Code.ACTION_REQUIRED, "Supply a short UTF-8 resolution file.")
    try:
        resolution = resolution_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        raise CampusError(Code.INVALID_RESPONSE, "The resolution file could not be read.") from None
    if not resolution or len(resolution) > 2000:
        raise CampusError(
            Code.ACTION_REQUIRED, "Explain the verified correction in 1–2000 characters."
        )
    document = read_comments(project)
    try:
        operation = SetStatus(
            op="status",
            id=comment_id,
            expected_revision=expected_revision,
            course_identity=document["course_identity"],
            status="resolved",
            resolution=resolution,
        )
    except ValidationError:
        raise CampusError(
            Code.INVALID_RESPONSE, "Use the revision returned by comments list."
        ) from None
    result = change_comment(project, operation)
    typer.echo(
        json.dumps({"id": str(comment_id), "status": "resolved", "revision": result["revision"]})
    )
