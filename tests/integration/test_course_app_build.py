import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tum_mcp.cli import app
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


def test_only_explicit_refresh_updates_an_installed_ui(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = project / "app"
    css = site / "styles.css"
    packaged = css.read_bytes()
    old_style = packaged + b"\n/* previous release */\n"
    css.write_bytes(old_style)
    manifest = site / ".managed.json"
    record = json.loads(manifest.read_bytes())
    record["files"]["styles.css"] = digest(old_style)
    manifest.write_text(json.dumps(record), encoding="utf-8")
    content = project / index_name("study")
    lesson = json.loads(content.read_bytes())
    lesson["introduction"] += " New course content."
    content.write_text(json.dumps(lesson), encoding="utf-8")

    build(project, publish=False)
    assert css.read_bytes() == old_style
    assert b"New course content." in (site / "data.mjs").read_bytes()
    assert build_for_publication(project)["styles.css"] == old_style

    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["study", "refresh"])
    assert result.exit_code == 0, result.output
    assert css.read_bytes() == packaged
    assert b"New course content." in (site / "data.mjs").read_bytes()
    assert build_for_publication(project)["styles.css"] == packaged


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
    assert old.exists()
    assert not new.exists()
    export = build_for_publication(project)
    assert export["reading.mjs"] == old.read_bytes()
    assert "runtime/reading/reading.mjs" not in export

    if edited:
        with pytest.raises(CampusError, match="customized files"):
            build(project, publish=False, refresh_ui=True)
        assert old.read_bytes() == b"// Local edit"
        assert not new.exists()
        assert json.loads(record_path.read_bytes()) == record
    else:
        build(project, publish=False, refresh_ui=True)
        assert not old.exists()
        assert new.is_file()
        assert "reading.mjs" not in json.loads(record_path.read_bytes())["files"]
    assert (site / "data.mjs").read_bytes() == before
    assert unrelated.read_text(encoding="utf-8") == "Keep these notes."
