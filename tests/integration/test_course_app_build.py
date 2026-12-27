import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app import preview_launch
from tum_mcp.course.app.build import RETIRED_TEMPLATE_FILES, build, read_content, unit_revision
from tum_mcp.course.app.publish import build_for_publication
from tum_mcp.course.content.store import index_name
from tum_mcp.course.project.store import digest
from tum_mcp.errors import CampusError


def test_rebuild_keeps_learning_identities_and_paths(project: Path) -> None:
    # Given an authored course with unchanged content.
    before = read_content(project)
    # When building with the existing service.
    build(project, publish=False)
    payload = json.loads(
        (project / "app/data.mjs").read_text().removeprefix("export default ").removesuffix(";\n")
    )
    # Then the existing renderer fields and learning identities remain intact.
    assert [item["revision"] for item in payload["units"]] == [
        unit_revision(unit) for unit in before.units
    ]
    assert payload["course"]["key"] == before.course_key
    inspected = CliRunner().invoke(app, ["study", "inspect", str(project)])
    assert inspected.exit_code == 0, inspected.output
    assert json.loads(inspected.output)["exercises_path"] == "app/exercises/sets.json"


@pytest.mark.parametrize("operation", ["build", "publish", "open", "serve", "refresh"])
def test_updates_an_unmodified_ui_on_next_use(
    project: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    site = project / "app"
    css = site / "styles.css"
    packaged = css.read_bytes()
    old_style = packaged + b"\n/* previous release */\n"
    css.write_bytes(old_style)
    manifest = site / ".managed.json"
    record = json.loads(manifest.read_bytes())
    record["files"]["styles.css"] = digest(old_style)
    # New imports must arrive alongside the stylesheet on the first launch.
    module = site / "runtime/exam/exam-layers.mjs"
    original = module.read_bytes()
    module.unlink()
    del record["files"]["runtime/exam/exam-layers.mjs"]
    manifest.write_text(json.dumps(record), encoding="utf-8")
    before = (site / "data.mjs").read_bytes()
    monkeypatch.chdir(project)
    if operation == "publish":
        assert build_for_publication(project)["styles.css"] == packaged
    elif operation == "build":
        build(project, publish=False)
    else:

        def preview(*args, **kwargs):
            assert css.read_bytes() == packaged
            assert module.read_bytes() == original

        monkeypatch.setattr(preview_launch, "_run_preview", preview)
        args = {
            "open": ["--port", "0"],
            "serve": ["serve", ".", "--port", "0"],
            "refresh": ["refresh"],
        }
        result = CliRunner().invoke(app, ["study", *args[operation]])
        assert result.exit_code == 0, result.output or repr(result.exception)
    assert css.read_bytes() == packaged
    assert module.read_bytes() == original
    assert (site / "data.mjs").read_bytes() == before
    assert json.loads(manifest.read_bytes())["files"]["styles.css"] == digest(packaged)


def test_preview_does_not_rebuild_a_current_ui(project: Path) -> None:
    from tum_mcp.course.app.build import update_preview_ui

    (project / index_name("study")).write_text("{unfinished")
    update_preview_ui(project)


def test_read_only_course_can_still_open_a_preview(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(root: Path) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("tum_mcp.course.app.build.update_preview_ui", denied)
    monkeypatch.setattr(preview_launch, "_run_preview", lambda *args, **kwargs: None)
    result = CliRunner().invoke(app, ["study", "serve", str(project), "--port", "0"])
    assert result.exit_code == 0
    assert "Course UI update skipped: Permission denied" in result.output


def test_auto_update_keeps_a_custom_template_set_together(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = project / "app"
    manifest = site / ".managed.json"
    record = json.loads(manifest.read_bytes())
    old = b"/* previous package */"
    (site / "styles.css").write_bytes(old)
    record["files"]["styles.css"] = digest(old)
    manifest.write_text(json.dumps(record), encoding="utf-8")
    (site / "index.html").write_bytes(b"custom entry")
    monkeypatch.setattr(preview_launch, "_run_preview", lambda *args, **kwargs: None)
    result = CliRunner().invoke(app, ["study", "serve", str(project), "--port", "0"])
    assert result.exit_code == 0 and "index.html" in result.output
    assert json.loads(manifest.read_bytes()) == record
    content = project / index_name("study")
    lesson = json.loads(content.read_bytes())
    lesson["introduction"] += " New course content."
    content.write_text(json.dumps(lesson), encoding="utf-8")
    assert build(project, publish=False).preserved_templates == ("index.html",)
    assert b"New course content." in (site / "data.mjs").read_bytes()
    assert (site / "styles.css").read_bytes() == old
    assert (site / "index.html").read_bytes() == b"custom entry"


def test_refresh_reports_customizations_and_leaves_the_ui_intact(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    css = project / "app/styles.css"
    custom = css.read_bytes() + b"\n/* local theme */\n"
    css.write_bytes(custom)
    record = project / "app/.managed.json"
    before = record.read_bytes()

    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["study", "refresh"])
    assert isinstance(result.exception, CampusError)
    assert "styles.css" in str(result.exception)
    assert css.read_bytes() == custom
    assert record.read_bytes() == before


def test_retired_template_files_are_removed_unless_edited(project: Path) -> None:
    # Given a site built by an older template that still owns two retired files.
    site = project / "app"
    record_path = site / ".managed.json"
    record = json.loads(record_path.read_bytes())
    unedited, edited = RETIRED_TEMPLATE_FILES[:2]
    for name in (unedited, edited):
        (site / name).write_bytes(b"synthetic retired font")
        record["files"][name] = digest(b"synthetic retired font")
    (site / edited).write_bytes(b"locally edited font")
    record_path.write_text(json.dumps(record), encoding="utf-8")
    build(project, publish=False)
    assert (site / unedited).exists()
    assert unedited in json.loads(record_path.read_bytes())["files"]
    build(project, publish=False, refresh_ui=True)
    build(project, publish=False, refresh_ui=True)
    # Then the unedited copy is gone, the edit stays and neither remains managed.
    assert not (site / unedited).exists()
    assert (site / edited).read_bytes() == b"locally edited font"
    managed = json.loads(record_path.read_bytes())["files"]
    assert not set(managed) & set(RETIRED_TEMPLATE_FILES)


def test_exercise_schema_is_available_without_changing_the_study_schema() -> None:
    # Given the existing schema command used by authoring skills.
    runner = CliRunner()
    # When requesting the new exercise contract.
    result = runner.invoke(app, ["study", "schema", "exercises"])
    # Then callers receive a real schema while the old content contract stays version 1.
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["properties"]["schema_version"]["const"] == 1
    study = runner.invoke(app, ["study", "schema", "content"])
    assert study.exit_code == 0, study.output
    assert json.loads(study.output)["properties"]["schema_version"]["const"] == 1


@pytest.mark.parametrize("edited", [False, True])
def test_flat_runtime_migration_removes_only_unmodified_managed_files(
    project: Path, edited: bool
) -> None:
    site = project / "app"
    before = (site / "data.mjs").read_bytes()
    old = site / "reading.mjs"
    new = site / "runtime/reading/reading.mjs"
    record_path = site / ".managed.json"
    record = json.loads(record_path.read_bytes())
    del record["files"]["runtime/reading/reading.mjs"]
    record["files"]["reading.mjs"] = digest(b"export const old = true;")
    old.write_bytes(b"// Local edit" if edited else b"export const old = true;")
    new.unlink()
    record_path.write_text(json.dumps(record), encoding="utf-8")
    unrelated = site / "my-notes.txt"
    unrelated.write_text("Keep these notes.", encoding="utf-8")

    build(project, publish=False)
    export = build_for_publication(project)
    if edited:
        assert export["reading.mjs"] == old.read_bytes()
        assert "runtime/reading/reading.mjs" not in export
        with pytest.raises(CampusError, match="customized files"):
            build(project, publish=False, refresh_ui=True)
        assert old.read_bytes() == b"// Local edit"
        assert not new.exists()
        assert json.loads(record_path.read_bytes()) == record
    else:
        assert "reading.mjs" not in export
        assert export["runtime/reading/reading.mjs"] == new.read_bytes()
        assert not old.exists()
        assert new.is_file()
        assert "reading.mjs" not in json.loads(record_path.read_bytes())["files"]
    assert (site / "data.mjs").read_bytes() == before
    assert unrelated.read_text(encoding="utf-8") == "Keep these notes."
