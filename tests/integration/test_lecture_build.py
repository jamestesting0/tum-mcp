import json
import shutil
from pathlib import Path

import pytest
from documents import content_file
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app.build import build
from tum_mcp.course.lecture.data import read_lectures
from tum_mcp.course.project.status import project_status
from tum_mcp.course.project.store import load_state
from tum_mcp.errors import CampusError

FIXTURES = Path(__file__).parents[1] / "fixtures/course_app"


@pytest.fixture
def lecture_project(exercise_project: Path, lecture_extension: Path) -> Path:
    state = load_state(exercise_project)
    source = next(item for item in state.resources if item.resource.key == "graphs")
    payload = json.loads((FIXTURES / "lectures.json").read_bytes())
    payload["course_key"] = state.course.key
    payload["lectures"][0]["sources"][0]["sha256"] = source.sha256
    for item in payload["evidence"]:
        item["source_sha256"] = source.sha256
    (content_file(exercise_project, "lectures")).write_text(json.dumps(payload))
    private = exercise_project / ".tum-mcp/lecture-assets"
    shutil.copytree(FIXTURES / "lecture-assets", private)
    return exercise_project


def payload(root: Path) -> dict:
    return json.loads(
        (root / "app/data.mjs").read_text().removeprefix("export default ").removesuffix(";\n")
    )


def bytes_tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_chapter_previews_share_valid_pages_and_preserve_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from material_fixture import material_project, pdf_bytes

    from tum_mcp.course.lecture import assets
    from tum_mcp.course.project.store import apply, digest

    root = material_project(tmp_path, {"slides": ("content", pdf_bytes(["Opening", "Diagram"]))})
    state = load_state(root)

    def rendered(pages: list[int], revision: str) -> dict:
        return {
            "lectures": [
                {
                    "chapters": [
                        {
                            "pages": "1-12",
                            "preview_page": page,
                            "sources": ["slides"],
                            "slide_preview": "lecture-assets/"
                            + digest(f"{revision}:{page}".encode())
                            + ".jpg",
                        }
                        for page in pages
                    ]
                }
            ]
        }

    document = rendered([2, 2, 12], "v1")
    apply(root, assets.asset_writes(root, None, state, document))
    chapters = document["lectures"][0]["chapters"]
    assert chapters[0]["slide_preview"] == chapters[1]["slide_preview"]
    assert "slide_preview" not in chapters[2]
    path = root / "app" / chapters[0]["slide_preview"]
    original = path.read_bytes()
    assert original.startswith(b"\xff\xd8")
    with monkeypatch.context() as warm:
        warm.setattr(
            assets, "page_images", lambda *args: pytest.fail("Re-rendered an unchanged page")
        )
        apply(root, assets.asset_writes(root, None, state, rendered([2], "v1")))
    path.write_bytes(b"local edits")
    with pytest.raises(CampusError, match="preserved"):
        assets.asset_writes(root, None, state, rendered([1], "v2"))
    assert path.read_bytes() == b"local edits"
    path.write_bytes(original)
    replacement = rendered([1], "v2")
    apply(root, assets.asset_writes(root, None, state, replacement))
    assert not path.exists()
    assert (root / "app" / replacement["lectures"][0]["chapters"][0]["slide_preview"]).is_file()


@pytest.mark.parametrize(
    "selected",
    [
        ("study",),
        ("exercises",),
        ("lectures",),
        ("study", "exercises"),
        ("study", "lectures"),
        ("exercises", "lectures"),
        ("study", "exercises", "lectures"),
    ],
)
def test_all_seven_workspace_subsets_build_without_forced_assessments(
    lecture_project: Path, selected: tuple[str, ...]
) -> None:
    root = lecture_project
    for workspace in ("study", "exercises", "lectures"):
        if workspace not in selected:
            content_file(root, workspace).unlink()
    report = build(root, publish=False)
    data = payload(root)
    assert data["workspaces"] == list(selected)
    assert report.lectures == (1 if "lectures" in selected else 0)
    if "lectures" in selected:
        notes = data["lectures"]["lectures"][0]
        assert [item["url"].rsplit("?", 1)[1] for item in notes["highlights"]] == [
            "t=20",
            "t=120",
        ]
        assert notes["revision"] == read_lectures(root).lectures[0].semantic_revision
        assert notes["notes"][0]["url"].endswith("?t=300")
        assert notes["notes"][0]["recording_source"] == "graphs"
    before = bytes_tree(root)
    build(root, publish=False)
    assert bytes_tree(root) == before


def test_notes_schema_inspect_and_status_report_authored_lectures(lecture_project: Path) -> None:
    build(lecture_project, publish=False)
    runner = CliRunner()
    schema = runner.invoke(app, ["study", "schema", "lectures"])
    assert "app/lectures/lectures/KEY.json" in json.loads(schema.output)["$comment"]
    inspected = runner.invoke(app, ["study", "inspect", str(lecture_project)])
    assert schema.exit_code == inspected.exit_code == 0
    definitions = json.loads(schema.output)["definitions"]
    assert "Highlight" in definitions and "LectureSection" not in definitions
    full = json.loads(runner.invoke(app, ["study", "schema", "lectures", "--all"]).output)
    assert set(full["$defs"]) == set(definitions) and "definitions" not in full
    one = runner.invoke(app, ["study", "schema", "lectures", "--definition", "Highlight"])
    assert json.loads(one.output) == full["$defs"]["Highlight"]
    assert json.loads(inspected.output)["lectures"] == 1
    assert project_status(lecture_project).lecture_notes == "authored"


@pytest.mark.parametrize(
    "failure",
    [
        "changed_source",
        "other_course",
        "hash",
        "dimensions",
        "conflicting_dimensions",
        "unsafe_path",
        "symbolic",
        "custom_template",
    ],
)
def test_invalid_lecture_inputs_preserve_the_previous_app_and_authored_bytes(
    lecture_project: Path, failure: str
) -> None:
    root = lecture_project
    build(root, publish=False)
    notes_path = content_file(root, "lectures")
    notes = json.loads(notes_path.read_text())
    highlights = notes["lectures"][0]["highlights"]
    figure = highlights[0]["thumbnail"]
    asset = root / ".tum-mcp" / figure["asset"]
    if failure == "changed_source":
        source = next(item for item in load_state(root).resources if item.resource.key == "graphs")
        (root / source.path).write_text("Edited source")
    elif failure == "other_course":
        notes["course_key"] = "another-course"
    elif failure == "hash":
        asset.write_bytes(asset.read_bytes() + b"changed")
    elif failure == "dimensions":
        figure["width"] -= 1
    elif failure == "conflicting_dimensions":
        highlights[1]["thumbnail"].update(
            sha256=figure["sha256"], asset=figure["asset"], width=figure["width"] - 1
        )
    elif failure == "unsafe_path":
        figure["asset"] = "../personal.png"
    elif failure == "symbolic":
        original = root / "original.png"
        asset.rename(original)
        asset.symlink_to(original)
    else:
        (root / "app/styles.css").write_text("customized")
    notes_path.write_text(json.dumps(notes))
    before = bytes_tree(root)
    with pytest.raises(CampusError):
        build(root, publish=False)
    assert bytes_tree(root) == before


def remove_second_highlight(notes: dict) -> None:
    lecture = notes["lectures"][0]
    removed = lecture["highlights"].pop()
    notes["evidence"] = [
        item for item in notes["evidence"] if item["key"] not in removed["evidence"]
    ]


def test_removing_a_highlight_deletes_only_its_managed_thumbnail(lecture_project: Path) -> None:
    root = lecture_project
    build(root, publish=False)
    path = content_file(root, "lectures")
    notes = json.loads(path.read_text())
    kept, removed = (
        root / "app" / item["thumbnail"]["asset"] for item in notes["lectures"][0]["highlights"]
    )
    custom = root / "app/lecture-assets/my-diagram.png"
    custom.write_bytes(b"user image")
    remove_second_highlight(notes)
    path.write_text(json.dumps(notes))
    build(root, publish=False)
    assert kept.exists() and not removed.exists() and custom.read_bytes() == b"user image"


def test_failure_after_managed_figure_deletion_restores_the_previous_app(
    lecture_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.project import store as study_store

    root = lecture_project
    build(root, publish=False)
    path = content_file(root, "lectures")
    notes = json.loads(path.read_text())
    remove_second_highlight(notes)
    path.write_text(json.dumps(notes))
    before = bytes_tree(root)
    original = study_store.private_write

    def fail_manifest(destination: Path, content: bytes) -> None:
        if destination.name == ".lecture-assets.json":
            raise PermissionError("Synthetic final asset transaction failure")
        original(destination, content)

    monkeypatch.setattr(study_store, "private_write", fail_manifest)
    with pytest.raises(CampusError, match="restored"):
        build(root, publish=False)
    assert bytes_tree(root) == before


def test_note_passage_must_name_a_study_block(lecture_project: Path) -> None:
    # A note's Recall link opened nothing when its Study block did not exist.
    path = content_file(lecture_project, "lectures")
    value = json.loads(path.read_bytes())
    content_path = content_file(lecture_project, "study")
    content = json.loads(content_path.read_bytes())
    unit, block = content["units"][0], "first-block"
    unit["blocks"][0]["key"] = block
    content_path.write_text(json.dumps(content))
    note = value["lectures"][0]["notes"][0]
    note["passage"] = {"unit": unit["key"], "block": "no-such-block"}
    path.write_text(json.dumps(value))
    with pytest.raises(CampusError, match="do not exist"):
        build(lecture_project, publish=False)
    note["passage"] = {"unit": unit["key"], "block": block}
    path.write_text(json.dumps(value))
    build(lecture_project, publish=False)
    rendered = payload(lecture_project)["lectures"]["lectures"][0]["notes"][0]
    assert rendered["passage"] == {"unit": unit["key"], "block": block}
    assert rendered["title"] and rendered["context"]
