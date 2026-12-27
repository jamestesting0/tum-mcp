import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.clients import install_client
from tum_mcp.errors import CampusError
from tum_mcp.extension_selection import (
    ExtensionSelection,
    require_video_notes,
    selection,
    video_notes_enabled,
)


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "profile"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TUM_MCP_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path / "moodle"))
    monkeypatch.setattr("tum_mcp.updates.is_wsl", lambda: False)
    (tmp_path / "config").mkdir()
    return tmp_path / "config"


def test_disabled_video_flag_keeps_the_previous_file_format() -> None:
    value = ExtensionSelection(audio_notes=True)
    assert value.serialized() == b'{\n  "schema_version": 1,\n  "audio_notes": true\n}'
    enabled = json.loads(value.model_copy(update={"video_notes": True}).serialized())
    assert enabled["video_notes"] is True


def test_future_boolean_flags_load_and_survive_rewrites(config: Path) -> None:
    (config / "extensions.json").write_text(
        '{"schema_version":1,"retired_tool":true,"future_tool":true}', encoding="utf-8"
    )
    loaded = selection()
    assert loaded.model_extra == {"retired_tool": True, "future_tool": True}
    assert not loaded.video_notes
    rewritten = json.loads(loaded.model_copy(update={"audio_notes": True}).serialized())
    assert rewritten == {
        "schema_version": 1,
        "retired_tool": True,
        "audio_notes": True,
        "future_tool": True,
    }


@pytest.mark.parametrize(
    "document",
    [
        '{"schema_version":1,"future_tool":"yes"}',
        '{"schema_version":1,"Future-Tool":true}',
        '{"schema_version":1,"video_notes":1}',
        '{"schema_version":1,"video_notes":1}',
        '{"schema_version":2}',
    ],
)
def test_malformed_selections_still_need_local_review(config: Path, document: str) -> None:
    (config / "extensions.json").write_text(document, encoding="utf-8")
    with pytest.raises(CampusError, match="Invalid workflow selection"):
        selection()
    assert not video_notes_enabled()


def test_video_gate_names_the_install_command(config: Path) -> None:
    with pytest.raises(CampusError, match="tum-mcp install video-notes"):
        require_video_notes()
    (config / "extensions.json").write_text(
        '{"schema_version":1,"video_notes":true}', encoding="utf-8"
    )
    require_video_notes()


def test_installing_another_workflow_preserves_future_flags(config: Path) -> None:
    install_client("cursor", Path.home(), announce=False)
    (config / "extensions.json").write_text(
        '{"schema_version":1,"retired_tool":false,"audio_notes":false,"future_tool":true}',
        encoding="utf-8",
    )
    result = CliRunner().invoke(app, ["install", "audio-notes"])
    assert result.exit_code == 0, result.output or repr(result.exception)
    stored = json.loads((config / "extensions.json").read_text(encoding="utf-8"))
    assert stored == {
        "schema_version": 1,
        "retired_tool": False,
        "audio_notes": True,
        "future_tool": True,
    }


def test_course_links_are_not_an_installable_workflow(config: Path) -> None:
    result = CliRunner().invoke(app, ["install", "course-memory", "--json"])
    assert result.exit_code != 0
    assert not (config / "extensions.json").exists()


def test_batch_install_prevalidates_all_skills_and_commits_clients_once(
    config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.clients import installs as client_installs

    install_client("cursor", Path.home(), announce=False)
    (config / "extensions.json").write_text(
        '{"schema_version":1,"future_tool":true}', encoding="utf-8"
    )
    bad = config / "skills/video-notes/SKILL.md"
    bad.parent.mkdir(parents=True)
    bad.write_text("invalid", encoding="utf-8")

    failed = CliRunner().invoke(app, ["install", "audio-notes", "video-notes"])
    assert failed.exit_code != 0
    assert json.loads((config / "extensions.json").read_text(encoding="utf-8")) == {
        "schema_version": 1,
        "future_tool": True,
    }

    bad.unlink()
    bad.parent.rmdir()
    commits = 0
    original_commit = client_installs.commit_writes

    def counting_commit(writes: tuple[client_installs.Write, ...]) -> None:
        nonlocal commits
        commits += 1
        original_commit(writes)

    monkeypatch.setattr(client_installs, "commit_writes", counting_commit)
    result = CliRunner().invoke(app, ["install", "audio-notes", "video-notes", "--json"])
    assert result.exit_code == 0, result.output or repr(result.exception)
    assert commits == 1
    payload = json.loads(result.output)
    assert [item["extension"] for item in payload] == ["audio-notes", "video-notes"]
    assert json.loads((config / "extensions.json").read_text(encoding="utf-8")) == {
        "schema_version": 1,
        "audio_notes": True,
        "video_notes": True,
        "future_tool": True,
    }


@pytest.mark.parametrize("failure", ["invalid_receipt", "second_write"])
def test_mixed_lecture_and_media_install_is_atomic(config, monkeypatch, failure):
    from tum_mcp import updates
    from tum_mcp.clients import installs

    original = installs.private_write
    args = ["install", "lecture", "audio-notes", "--no-asr", "--json"]
    with monkeypatch.context() as faults:
        if failure == "invalid_receipt":
            issue = updates.ClientUpdate("cursor", "native", "needs_review", "unreadable")
            faults.setattr(updates, "installation_targets", lambda: ((), [issue]))
        else:

            def failed(path, body):
                if path.name == "extensions.json":
                    raise OSError("no space")
                original(path, body)

            faults.setattr(installs, "private_write", failed)
        result = CliRunner().invoke(app, args)
        assert result.exit_code != 0
        assert not (config / "lecture-extension.json").exists()
        assert not (config / "extensions.json").exists()
    retry = CliRunner().invoke(app, args)
    assert retry.exit_code == 0, retry.output
    assert (config / "lecture-extension.json").exists() and selection().audio_notes


def test_mixed_install_activation_failure_keeps_files_and_reports_each_choice(config, monkeypatch):
    from tum_mcp.commands.ui import State

    monkeypatch.setattr(
        "tum_mcp.clients.verification.setup_check", lambda *a: (State.READY, "ready")
    )
    install_client("cursor", Path.home(), announce=False)
    monkeypatch.setattr(
        "tum_mcp.clients.verification.setup_check", lambda *a: (State.ACTION, "check setup")
    )
    result = CliRunner().invoke(app, ["install", "audio-notes", "lecture", "--no-asr", "--json"])
    assert result.exit_code == 2, result.output or repr(result.exception)
    audio, lecture = json.loads(result.output)
    assert audio["state"] == "enabled_needs_review"
    assert lecture["clients"]["updated"] == lecture["clients"]["needs_review"] == 1
    for name in ("prepare-lecture", "audio-notes"):
        assert (Path.home() / ".cursor/skills" / name / "SKILL.md").is_file()
