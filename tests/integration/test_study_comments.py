import json
import os
import re
from pathlib import Path
from uuid import uuid4

import pytest
from documents import content_file
from playwright.sync_api import Browser, expect
from pydantic import ValidationError
from study_comments_data import operation
from test_exercise_browser import LEAD_IN, LOCATE_EXERCISE_PASSAGE, exercise_url  # noqa: F401
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app.comment_models import (
    Anchor,
    Create,
    Delete,
    Edit,
    ExerciseAnchor,
    SetStatus,
)
from tum_mcp.course.app.comments import change_comment, read_comments
from tum_mcp.course.content.exercise_data import read_exercises
from tum_mcp.course.content.exercises import exercise_revision
from tum_mcp.errors import CampusError, Code


def test_comments_are_private_project_files_and_compare_and_swap(project: Path) -> None:
    first = operation(project)
    assert not (project / ".tum-mcp/comments.json").exists()
    saved = change_comment(project, first)
    assert saved["comments"][0]["text"] == first.text
    file = project / ".tum-mcp/comments.json"
    if os.name != "nt":
        assert file.stat().st_mode & 0o077 == 0
    edit = Edit(
        op="edit",
        id=first.id,
        course_identity=first.course_identity,
        expected_revision=saved["revision"],
        text="Student's updated explanation request",
    )
    updated = change_comment(project, edit)
    old_resolution = SetStatus(
        op="status",
        id=first.id,
        course_identity=first.course_identity,
        expected_revision=saved["revision"],
        status="resolved",
        resolution="Verified",
    )
    with pytest.raises(CampusError) as caught:
        change_comment(project, old_resolution)
    assert caught.value.code == Code.STALE_RESULT
    assert read_comments(project) == updated
    assert not list((project / "app").glob("*comments*.json"))


def test_resolve_edit_reopens_and_delete_preserves_other_notes(project: Path) -> None:
    first = operation(project)
    saved = change_comment(project, first)
    second = operation(project)
    saved = change_comment(project, second)
    done = SetStatus(
        op="status",
        id=first.id,
        course_identity=first.course_identity,
        expected_revision=saved["revision"],
        status="resolved",
        resolution="Added an example",
    )
    saved = change_comment(project, done)
    saved = change_comment(
        project,
        Edit(
            op="edit",
            id=first.id,
            course_identity=first.course_identity,
            expected_revision=saved["revision"],
            text="Still unclear",
        ),
    )
    assert saved["comments"][0]["status"] == "open"
    assert saved["comments"][0]["resolution"] == ""
    saved = change_comment(
        project,
        Delete(
            op="delete",
            id=first.id,
            course_identity=first.course_identity,
            expected_revision=saved["revision"],
        ),
    )
    assert [item["id"] for item in saved["comments"]] == [str(second.id)]


def test_foreign_identity_and_damaged_records_are_preserved(project: Path) -> None:
    first = operation(project)
    with pytest.raises(CampusError) as caught:
        change_comment(project, first.model_copy(update={"course_identity": "0" * 64}))
    assert caught.value.code == Code.SCOPE_DENIED
    file = project / ".tum-mcp/comments.json"
    file.write_bytes(b"")
    with pytest.raises(CampusError):
        read_comments(project)
    assert file.read_bytes() == b""


def test_cli_handoff_reports_changed_content_and_requires_current_revision(
    project: Path, tmp_path: Path
) -> None:
    note = operation(project)
    saved = change_comment(project, note)
    source = content_file(project, "study")
    value = json.loads(source.read_bytes())
    value["units"][0]["summary"] += " Reviewed example."
    source.write_text(json.dumps(value), encoding="utf-8")
    runner = CliRunner()
    result = runner.invoke(app, ["study", "comments", "list", str(project)])
    assert result.exit_code == 0, result.output
    listed = json.loads(result.output)
    assert listed["comments"][0]["content_state"] == "content_changed"
    resolution = tmp_path / "resolution.txt"
    resolution.write_text("Revised the explanation and checked it.", encoding="utf-8")
    args = [
        "study",
        "comments",
        "resolve",
        str(project),
        str(note.id),
        "--expected-revision",
        listed["revision"],
        "--resolution-file",
        str(resolution),
    ]
    assert runner.invoke(app, args).exit_code == 0
    assert (
        json.loads(runner.invoke(app, ["study", "comments", "list", str(project)]).output)[
            "comments"
        ]
        == []
    )
    before = (project / ".tum-mcp/comments.json").read_bytes()
    assert runner.invoke(app, args).exit_code != 0
    assert (project / ".tum-mcp/comments.json").read_bytes() == before
    assert saved["revision"] == listed["revision"]


def test_comment_symlink_cannot_escape(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "private.json"
    outside.write_text("preserved", encoding="utf-8")
    try:
        (project / ".tum-mcp/comments.json").symlink_to(outside)
    except OSError:
        pytest.skip("This Windows account cannot create symbolic links.")
    with pytest.raises(CampusError):
        read_comments(project)
    assert outside.read_text(encoding="utf-8") == "preserved"


def test_comment_listing_is_paged_without_losing_revision(project: Path) -> None:
    for _ in range(3):
        change_comment(project, operation(project))
    runner = CliRunner()
    args = ["study", "comments", "list", str(project), "--limit", "1"]
    first = json.loads(runner.invoke(app, args).output)
    second = json.loads(runner.invoke(app, args + ["--offset", "1"]).output)
    assert first["total"] == second["total"] == 3
    assert first["next_offset"] == 1 and second["next_offset"] == 2
    assert first["revision"] == second["revision"]
    assert first["comments"][0]["id"] != second["comments"][0]["id"]


def test_activity_targets_remain_filterable_and_legacy_content_notes_load(project: Path) -> None:
    first = operation(project)
    anchor = Anchor(
        **(
            first.anchor.model_dump()
            | {
                "view": "practice",
                "item_key": "degree-sum",
                "field": "prompt",
                "block_title": "Practice",
            }
        )
    )
    create = Create(**(first.model_dump() | {"anchor": anchor}))
    saved = change_comment(project, create)
    runner = CliRunner()
    listing = runner.invoke(app, ["study", "comments", "list", str(project), "--view", "practice"])
    assert listing.exit_code == 0
    assert json.loads(listing.output)["comments"][0]["anchor"]["item_key"] == "degree-sum"
    assert (
        json.loads(
            runner.invoke(
                app, ["study", "comments", "list", str(project), "--view", "content"]
            ).output
        )["comments"]
        == []
    )
    # Previously stored content comments need no migration or rewrite on read.
    content = operation(project)
    saved = change_comment(project, content)
    raw = project / ".tum-mcp/comments.json"
    document = json.loads(raw.read_bytes())
    document["comments"][1]["anchor"].pop("view")
    raw.write_text(json.dumps(document), encoding="utf-8")
    before = raw.read_bytes()
    assert read_comments(project)["comments"][1]["anchor"]["view"] == "content"
    assert raw.read_bytes() == before
    assert saved["comments"][0]["anchor"]["view"] == "practice"


# The anchor fields the released 0.29.1 app reads. It forbids any other key and then rejects
# the whole comments file, so a field this build writes beyond these breaks a rollback.
RELEASED_ANCHOR_FIELDS = {
    "Anchor": {
        "view",
        "unit_key",
        "unit_revision",
        "block_index",
        "block_title",
        "item_key",
        "field",
        "quote",
        "prefix",
        "suffix",
    },
    "ExploreAnchor": {
        "view",
        "unit_key",
        "item_key",
        "block_key",
        "semantic_revision",
        "quote",
        "prefix",
        "suffix",
    },
    "ExerciseAnchor": {
        "workspace",
        "view",
        "set_key",
        "exercise_key",
        "exercise_revision",
        "step_key",
        "field",
        "block_title",
        "quote",
        "prefix",
        "suffix",
    },
    "ExamAnchor": {
        "workspace",
        "view",
        "item_key",
        "item_revision",
        "field",
        "block_title",
        "quote",
        "prefix",
        "suffix",
    },
    "LectureAnchor": {
        "view",
        "lecture_key",
        "section_key",
        "semantic_revision",
        "quote",
        "prefix",
        "suffix",
    },
}


def test_comments_written_now_stay_readable_by_the_released_app(project: Path) -> None:
    from tum_mcp.course.app import comment_models

    first = operation(project)
    saved = change_comment(project, first)
    edit = Edit(
        op="edit",
        id=first.id,
        course_identity=first.course_identity,
        expected_revision=saved["revision"],
        text="A rewritten note",
    )
    change_comment(project, edit)
    document = json.loads((project / ".tum-mcp/comments.json").read_bytes())
    [written] = document["comments"]
    assert set(written["anchor"]) <= RELEASED_ANCHOR_FIELDS["Anchor"]
    # Every anchor is written with all its fields, so each kind must have only released ones.
    for name, fields in RELEASED_ANCHOR_FIELDS.items():
        assert set(getattr(comment_models, name).model_fields) == fields, name


def test_anchor_versions_from_the_development_build_load_and_are_not_written_back(
    project: Path,
) -> None:
    # Gate review: a build between 0.29.1 and this one saved "version": 1 or 2 on section,
    # exercise and exam anchors, and a file holding one could no longer be read at all.
    first = operation(project)
    saved = change_comment(project, first)
    raw = project / ".tum-mcp/comments.json"
    document = json.loads(raw.read_bytes())
    [content] = document["comments"]
    revision = content["anchor"]["unit_revision"]
    exercise = {
        "workspace": "exercises",
        "view": "exercises",
        "set_key": "week-1",
        "exercise_key": "bound",
        "exercise_revision": revision,
        "field": "statement",
        "block_title": "Exercise 1",
        "quote": "Compute the bound.",
        "version": 2,
    }
    exam = {
        "workspace": "exam",
        "view": "exam",
        "item_key": "pattern:bound",
        "item_revision": revision,
        "field": "method",
        "block_title": "Bounds",
        "quote": "Compute the bound.",
        "version": 1,
    }
    content["anchor"]["version"] = 2
    for anchor in (exercise, exam):
        document["comments"].append(content | {"id": str(uuid4()), "anchor": anchor})
    raw.write_text(json.dumps(document), encoding="utf-8")

    loaded = read_comments(project)
    assert [set(item["anchor"]) & {"version"} for item in loaded["comments"]] == [set()] * 3
    assert loaded["revision"] != saved["revision"]  # the revision still names the file as saved
    change_comment(
        project,
        Edit(
            op="edit",
            id=first.id,
            course_identity=first.course_identity,
            expected_revision=loaded["revision"],
            text="A rewritten note",
        ),
    )
    released = {
        "content": RELEASED_ANCHOR_FIELDS["Anchor"],
        "exercises": RELEASED_ANCHOR_FIELDS["ExerciseAnchor"],
        "exam": RELEASED_ANCHOR_FIELDS["ExamAnchor"],
    }
    rewritten = json.loads(raw.read_bytes())["comments"]
    assert [item["anchor"]["view"] for item in rewritten] == ["content", "exercises", "exam"]
    for item in rewritten:
        assert set(item["anchor"]) <= released[item["anchor"]["view"]]


def split_sections(sources: list[str]) -> list[dict]:
    """A part, a definition titled apart from its term (a section of its own in this build,
    part of "Part one" in 0.29.1), untitled text under it, and a part with the same words."""
    paragraphs = [LEAD_IN, "Compute the bound.", "Justify."]
    return [
        {"kind": "text", "title": "Part one", "sources": sources, "paragraphs": ["Use the rule."]},
        {
            "kind": "definition",
            "title": "Bound rule",
            "term": "Bound",
            "statement": "An upper limit.",
            "sources": sources,
        },
        {"kind": "text", "sources": sources, "paragraphs": list(paragraphs)},
        {"kind": "text", "title": "Part two", "sources": sources, "paragraphs": list(paragraphs)},
    ]


def write_development_comments(root: Path, anchors: list[dict]) -> None:
    """A comments file as the development build saved it: every anchor has "version"."""
    identity = read_comments(root)["course_identity"]
    now = "2026-12-03T18:00:00Z"
    note = {"text": "Which bound?", "status": "open", "resolution": ""}
    comments = [
        note | {"id": str(uuid4()), "anchor": anchor, "created_at": now, "updated_at": now}
        for anchor in anchors
    ]
    document = {"schema_version": 2, "course_identity": identity, "comments": comments}
    path = root / ".tum-mcp/comments.json"
    path.write_text(json.dumps(document), encoding="utf-8")


# A field this build numbers by reading section; one that is not such a field names no passage.
SECTION_FIELD = re.compile(r"(?:.+:)?(?:statement|block|solution-note):\d+(?:\+\d+)?")


def test_development_build_section_numbers_are_read_as_this_build_numbers_them(
    exercise_project: Path,
) -> None:
    # Gate review: the development build numbered every reading section in order, so a
    # comment on a definition's split-off section was saved as statement:2. This build names
    # that section statement:1+1 and gives statement:2 to "Part two", which repeats the
    # commented words, so reading the saved number as this build's put the note there.
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    sources = exercise["statement"][0]["sources"]
    exercise["statement"] += split_sections(sources)
    exercise["steps"][0]["blocks"] = split_sections(sources)
    exercise["solution"]["notes"] = split_sections(sources)
    path.write_text(json.dumps(payload))
    current = read_exercises(exercise_project).sets[0].exercises[0]
    anchor = {
        "workspace": "exercises",
        "view": "exercises",
        "set_key": "sheet-1",
        "exercise_key": "sample-relaxation",
        "exercise_revision": exercise_revision(current),
        "step_key": None,
        "block_title": current.title,
        "quote": "Compute the bound.",
        "version": 2,
    }
    saved = [
        *(anchor | {"field": f"statement:{number}"} for number in range(4)),
        *(anchor | {"field": f"block:{n}", "step_key": "candidate"} for n in range(3)),
        *(anchor | {"field": f"solution-note:{number}"} for number in range(3)),
        # Saved under 0.29.1's numbers, which this build keeps.
        anchor | {"field": "statement:2", "version": 1},
        # The exercise changed since, or the section is no longer there: unknown which passage.
        anchor | {"field": "statement:2", "exercise_revision": "0" * 64},
        anchor | {"field": "statement:4"},
    ]
    write_development_comments(exercise_project, saved)

    fields = [item["anchor"]["field"] for item in read_comments(exercise_project)["comments"]]

    assert fields[:11] == [
        "statement:0",
        "statement:1",
        "statement:1+1",
        "statement:2",
        "block:0",
        "block:0+1",
        "block:1",
        "solution-note:0",
        "solution-note:0+1",
        "solution-note:1",
        "statement:2",
    ]
    assert not any(SECTION_FIELD.fullmatch(field) for field in fields[11:]), fields[11:]
    # A page still running the development build cannot save a number this build misreads.
    with pytest.raises(ValidationError):
        ExerciseAnchor.model_validate(anchor | {"field": "statement:2"})


def test_development_build_section_numbers_of_a_guided_exam_question_are_converted(
    tmp_path: Path,
) -> None:
    from material_fixture import exam_document, exam_project, with_guided_paper

    from tum_mcp.course.content.exam import variant_revision
    from tum_mcp.course.content.exam_data import read_exam

    root = exam_project(tmp_path)
    document = with_guided_paper(exam_document(root))
    question = document["sittings"][0]["variants"][0]["questions"][0]
    sources = question["statement"][0]["sources"]
    question["guidance"]["steps"][0]["blocks"] = split_sections(sources)
    question["solution"]["notes"] = split_sections(sources)
    content_file(root, "exam").write_text(json.dumps(document))
    variant = read_exam(root).sittings[0].variants[0]
    step = question["guidance"]["steps"][0]["key"]
    anchor = {
        "workspace": "exam",
        "view": "exam",
        "item_key": f"question:{question['key']}",
        "item_revision": variant_revision(variant),
        "block_title": "Question 1",
        "quote": "Compute the bound.",
        "version": 2,
    }
    saved = [
        *(anchor | {"field": f"{step}:block:{number}"} for number in range(3)),
        *(anchor | {"field": f"solution-note:{number}"} for number in range(3)),
        # An exam question's statement is shown untitled, one passage per block, in both builds.
        anchor | {"field": "statement:2"},
    ]
    write_development_comments(root, saved)

    fields = [item["anchor"]["field"] for item in read_comments(root)["comments"]]

    assert fields == [
        f"{step}:block:0",
        f"{step}:block:0+1",
        f"{step}:block:1",
        "solution-note:0",
        "solution-note:0+1",
        "solution-note:1",
        "statement:2",
    ]


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1",
    reason="Owned browser checks require TUM_MCP_BROWSER_INTEGRATION=1.",
)
def test_a_development_build_comment_on_a_split_off_section_is_highlighted_there(
    course_browser: Browser,
    exercise_url: str,  # noqa: F811
    exercise_project: Path,
) -> None:
    # Gate review: the note saved on the "Bound rule" copy of "Compute the bound." as
    # statement:2 was highlighted on the copy under "Part two", this build's statement:2.
    from tum_mcp.course.app.build import build

    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    exercise["statement"] += split_sections(exercise["statement"][0]["sources"])
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    current = read_exercises(exercise_project).sets[0].exercises[0]
    # What the development build saved for that selection in Chromium.
    anchor = {
        "workspace": "exercises",
        "view": "exercises",
        "set_key": "sheet-1",
        "exercise_key": "sample-relaxation",
        "exercise_revision": exercise_revision(current),
        "step_key": None,
        "field": "statement:2",
        "block_title": current.title,
        "quote": "Compute the bound.",
        "prefix": LEAD_IN[-80:],
        "suffix": "Justify.",
        "version": 2,
    }
    write_development_comments(exercise_project, [anchor])
    [loaded] = read_comments(exercise_project)["comments"]
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        expect(page.locator('.comment-marker[data-count="1"]')).to_be_visible()
        page.wait_for_load_state("networkidle")
        found = page.evaluate(LOCATE_EXERCISE_PASSAGE, loaded["anchor"])
        highlighted = page.evaluate("""() => [...(CSS.highlights.get('study-comments') || [])]
            .map(range => range.startContainer.parentElement.closest('[data-field]')
                .dataset.field)""")
    finally:
        context.close()
    assert found == {"gone": False, "text": "Compute the bound.", "field": "statement:1+1"}
    assert highlighted == ["statement:1+1"]


@pytest.mark.parametrize(
    "extra",
    [{"version": 3}, {"version": True}, {"version": "2"}, {"revision": 2}],
    ids=["unknown-version", "boolean", "text", "other-field"],
)
def test_only_the_known_anchor_version_is_ignored(project: Path, extra: dict[str, object]) -> None:
    change_comment(project, operation(project))
    raw = project / ".tum-mcp/comments.json"
    document = json.loads(raw.read_bytes())
    document["comments"][0]["anchor"] |= extra
    raw.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CampusError) as caught:
        read_comments(project)
    assert caught.value.code == Code.INVALID_RESPONSE


def test_explore_comment_targets_reject_stale_content_and_keep_schema_version(
    project: Path,
) -> None:
    from uuid import uuid4

    from study_explore_fixture import add_explore

    from tum_mcp.course.app.build import explore_revision, read_content
    from tum_mcp.course.app.comment_models import ExploreAnchor

    add_explore(project)
    unit = next(unit for unit in read_content(project).units if unit.key == "bfs")
    material = unit.explore[0]
    current = read_comments(project)
    anchor = ExploreAnchor(
        unit_key=unit.key,
        item_key=material.key,
        block_key="history",
        semantic_revision=explore_revision(material),
        quote="A synthetic supporting passage.",
    )
    for changed in [
        {"block_key": "unknown"},
        {"semantic_revision": "0" * 64},
        {"item_key": "unknown"},
    ]:
        with pytest.raises(CampusError):
            change_comment(
                project,
                Create(
                    op="create",
                    id=uuid4(),
                    course_identity=current["course_identity"],
                    expected_revision=current["revision"],
                    anchor=anchor.model_copy(update=changed),
                    text="A note",
                ),
            )
        assert read_comments(project) == current
    operation = Create(
        op="create",
        id=uuid4(),
        course_identity=current["course_identity"],
        expected_revision=current["revision"],
        anchor=anchor,
        text="Supporting note",
    )
    saved = change_comment(project, operation)
    assert saved["schema_version"] == 4
    args = ["study", "comments", "list", str(project), "--view", "explore"]
    listing = CliRunner().invoke(app, args)
    assert listing.exit_code == 0, listing.output
    assert json.loads(listing.output)["comments"][0]["content_state"] == "current"
    path = content_file(project, "study")
    payload = json.loads(path.read_bytes())
    owner = next(item for item in payload["units"] if item["key"] == "bfs")
    owner["explore"][0]["blocks"][0]["paragraphs"] = ["A changed supporting passage."]
    path.write_text(json.dumps(payload))
    listing = CliRunner().invoke(app, args)
    assert listing.exit_code == 0, listing.output
    assert json.loads(listing.output)["comments"][0]["content_state"] == "content_changed"
    owner.pop("explore")
    path.write_text(json.dumps(payload))
    listing = CliRunner().invoke(app, args)
    assert listing.exit_code == 0, listing.output
    assert json.loads(listing.output)["comments"][0]["content_state"] == "missing_unit"
    deleted = change_comment(
        project,
        Delete(
            op="delete",
            id=operation.id,
            course_identity=current["course_identity"],
            expected_revision=saved["revision"],
        ),
    )
    assert deleted["schema_version"] == 4
    assert deleted["comments"] == []


def test_build_deletes_comments_whose_unit_is_gone(project: Path) -> None:
    from tum_mcp.course.app.build import build

    kept = operation(project)
    saved = change_comment(project, kept)
    gone = operation(project).model_copy(
        update={
            "anchor": kept.anchor.model_copy(update={"unit_key": "retired-unit"}),
            "expected_revision": saved["revision"],
        }
    )
    change_comment(project, gone)
    report = build(project, publish=False)
    assert report.comments_removed == 1
    assert [item["id"] for item in read_comments(project)["comments"]] == [str(kept.id)]
    assert build(project, publish=False).comments_removed == 0
