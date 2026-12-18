import json
import os
import sys
from pathlib import Path
from shutil import which

import pytest
from typer.testing import CliRunner

from tum_mcp import diagnostics
from tum_mcp.cli import app
from tum_mcp.clients import discovery as client_discovery
from tum_mcp.clients.hosts import ClientHost
from tum_mcp.clients.installs import ClientName
from tum_mcp.commands.ui import State
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.platforms import System


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "profile"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TUM_MCP_CONFIG_DIR", str(tmp_path / "data/config"))
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path / "moodle"))
    monkeypatch.setattr(client_discovery, "system", lambda: System.MACOS)
    monkeypatch.setattr(client_discovery, "MAC_APPLICATIONS", tmp_path / "Applications")
    monkeypatch.setattr(client_discovery, "LINUX_APPLICATIONS", ())
    monkeypatch.setattr(client_discovery.shutil, "which", lambda name: None)
    monkeypatch.setattr(diagnostics, "discover_browsers", lambda: ())
    monkeypatch.setattr(diagnostics, "is_wsl", lambda: False)
    return home


@pytest.mark.parametrize("name", ["codex", "cursor", "antigravity"])
@pytest.mark.parametrize("user_install", [False, True])
def test_mac_app_bundles_identify_clients_without_cli_commands(
    profile: Path, name: ClientName, user_install: bool
) -> None:
    root = profile / "Applications" if user_install else client_discovery.MAC_APPLICATIONS
    (root / f"{name.title()}.app").mkdir(parents=True)
    assert client_discovery.client_installed(name, profile, ClientHost.LOCAL)


def test_claude_desktop_is_not_mistaken_for_claude_code(profile: Path) -> None:
    (profile / "Applications/Claude.app").mkdir(parents=True)
    assert not client_discovery.client_installed("claude", profile, ClientHost.LOCAL)


def test_leftover_configuration_is_not_an_installed_client(profile: Path) -> None:
    path = profile / ".gemini/config/mcp_config.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"mcpServers":{"unrelated":{"command":"example"}}}', encoding="utf-8")
    report = diagnostics.collect_diagnostics(home=profile)
    assert report.clients == ()
    assert json.loads(path.read_text())["mcpServers"]["unrelated"]["command"] == "example"


def test_no_clients_or_state_are_created_by_doctor(profile: Path, tmp_path: Path) -> None:
    report = diagnostics.collect_diagnostics(home=profile)
    assert report.clients == ()
    assert not profile.exists() and not (tmp_path / "data").exists()


def test_setup_still_offers_generic_when_no_supported_apps_are_installed(profile: Path) -> None:
    checks = diagnostics.available_client_checks(home=profile, include_generic=True)
    assert [(name, check.state) for name, check in checks] == [("generic", State.UNCONFIGURED)]


def test_setup_without_a_supported_client_opens_no_client_picker(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from tum_mcp.commands import lifecycle, ui

    titles: list[str] = []
    monkeypatch.setattr(
        lifecycle, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True))
    )
    monkeypatch.setattr(ui, "select_many", lambda title, *_, **__: titles.append(title) or ())
    result = CliRunner().invoke(app, ["setup"])
    assert result.exit_code == 0, result.output
    assert titles == ["Add optional workflows? (Enter skips)"]
    assert "No supported coding app was found" in result.output


def test_configured_client_is_shown_even_without_installation_evidence(profile: Path) -> None:
    config = profile / ".cursor/mcp.json"
    config.parent.mkdir(parents=True)
    config.write_text('{"mcpServers":{"tum":{"command":"custom-launcher"}}}', encoding="utf-8")
    report = diagnostics.collect_diagnostics(home=profile)
    assert [(check.label, check.state) for check in report.clients] == [("Cursor", State.ACTION)]


@pytest.mark.parametrize("host", [ClientHost.LOCAL, ClientHost.WINDOWS])
def test_native_and_wsl_windows_discover_gui_installations(
    profile: Path, host: ClientHost, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        client_discovery,
        "system",
        lambda: System.WINDOWS if host == ClientHost.LOCAL else System.LINUX,
    )
    binary = profile / "AppData/Local/Programs/Antigravity/Antigravity.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"synthetic installation marker")
    assert client_discovery.client_installed("antigravity", profile, host)


def test_windows_host_does_not_use_a_linux_cli_as_installation_evidence(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_discovery, "system", lambda: System.LINUX)
    monkeypatch.setattr(
        client_discovery.shutil, "which", lambda name: "/usr/bin/codex" if name == "codex" else None
    )
    assert client_discovery.client_installed("codex", profile, ClientHost.LOCAL)
    assert not client_discovery.client_installed("codex", profile, ClientHost.WINDOWS)


@pytest.mark.parametrize(
    ("name", "command"),
    [("claude", "claude"), ("codex", "codex"), ("antigravity", "agy"), ("cursor", "cursor-agent")],
)
def test_cli_installations_on_path_are_detected(
    profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: ClientName, command: str
) -> None:
    from types import SimpleNamespace

    from tum_mcp.commands import lifecycle, ui

    binary = tmp_path / "bin" / (f"{command}.exe" if os.name == "nt" else command)
    binary.parent.mkdir()
    binary.write_bytes(b"synthetic installation marker")
    binary.chmod(0o700)
    monkeypatch.setattr(client_discovery.shutil, "which", which)
    monkeypatch.setenv("PATH", str(binary.parent))
    monkeypatch.setattr(client_discovery, "system", lambda: System(sys.platform))
    monkeypatch.delenv("PROGRAMFILES", raising=False)
    monkeypatch.delenv("PROGRAMFILES(X86)", raising=False)
    assert which(command) is not None
    assert client_discovery.client_installed(name, profile, ClientHost.LOCAL)
    assert [key for key, _ in diagnostics.available_client_checks(home=profile)] == [name]
    monkeypatch.setattr(
        lifecycle, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True))
    )
    menus = []
    monkeypatch.setattr(
        ui, "select_many", lambda _, rows, **kw: menus.append([row[0] for row in rows]) or ()
    )
    result = CliRunner().invoke(app, ["setup"])
    assert result.exit_code == 0, result.output
    assert menus[0] == [name, "generic"]


@pytest.mark.parametrize("host", [ClientHost.LOCAL, ClientHost.WINDOWS])
def test_windows_cli_installations_without_desktop_apps(
    profile: Path, monkeypatch: pytest.MonkeyPatch, host: ClientHost
) -> None:
    platform = System.WINDOWS if host == ClientHost.LOCAL else System.LINUX
    monkeypatch.setattr(client_discovery, "system", lambda: platform)
    cli = profile / "AppData/Local/agy/bin/agy.exe"
    cli.parent.mkdir(parents=True)
    cli.touch()
    monkeypatch.setattr(
        client_discovery.shutil, "which", {"cursor-agent.cmd": "cursor-agent.cmd"}.get
    )
    assert client_discovery.client_installed("antigravity", profile, host)
    assert client_discovery.client_installed("cursor", profile, host)


@pytest.mark.skipif(os.name == "nt", reason="Unix installer location and executable bits")
@pytest.mark.parametrize(("name", "command"), [("antigravity", "agy"), ("cursor", "cursor-agent")])
def test_fresh_cli_install_before_restarting_shell(
    profile: Path, monkeypatch: pytest.MonkeyPatch, name: ClientName, command: str
) -> None:
    binary = profile / ".local/bin" / command
    binary.parent.mkdir(parents=True)
    binary.touch()
    monkeypatch.setattr(client_discovery.shutil, "which", which)
    monkeypatch.setenv("PATH", str(profile / "empty"))
    assert not client_discovery.client_installed(name, profile, ClientHost.LOCAL)
    binary.chmod(0o700)
    assert client_discovery.client_installed(name, profile, ClientHost.LOCAL)
    assert not client_discovery.client_installed(name, profile, ClientHost.WINDOWS)


def test_only_cursor_owned_agent_alias_counts_as_cursor(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = profile / "bin/agent"
    agent.parent.mkdir(parents=True)
    agent.touch()
    monkeypatch.setattr(
        client_discovery.shutil, "which", lambda cmd: str(agent) if cmd == "agent" else None
    )
    assert not client_discovery.client_installed("cursor", profile, ClientHost.LOCAL)
    assert not client_discovery.client_installed("cursor", profile, ClientHost.WINDOWS)
    if os.name != "nt":
        agent.unlink()
        target = profile / "versions/current/cursor-agent"
        target.parent.mkdir(parents=True)
        target.touch()
        agent.symlink_to(target)
        assert client_discovery.client_installed("cursor", profile, ClientHost.LOCAL)
        assert not client_discovery.client_installed("cursor", profile, ClientHost.WINDOWS)


def test_doctor_contains_extensions_without_duplicating_runtime_entries(
    profile: Path, tmp_path: Path
) -> None:
    config = tmp_path / "data/config"
    config.mkdir(parents=True)
    (config / "extensions.json").write_text(
        '{"schema_version":1,"audio_notes":true}', encoding="utf-8"
    )
    result = CliRunner().invoke(app, ["doctor", "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    states = {check["label"]: check["state"] for check in report["extensions"]}
    assert states == {
        "Lecture": "Disabled",
        "Audio Notes": "Enabled",
        "Video Notes": "Disabled",
    }
    assert all(check["label"] != "Audio Notes" for check in report["runtime"])


@pytest.mark.parametrize("name", ["login", "connect"])
def test_login_and_its_compatibility_alias_use_the_same_safe_terminal_boundary(
    profile: Path, name: str
) -> None:
    result = CliRunner().invoke(app, [name])
    assert isinstance(result.exception, CampusError)
    assert result.exception.code == Code.ACTION_REQUIRED


def test_public_help_lists_one_diagnostic_and_login_command(profile: Path) -> None:
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0, result.output
    commands = {line.split()[0] for line in result.output.splitlines() if line.strip()}
    assert {"doctor", "login", "logout"} <= commands
    assert not {"connect", "status"} & commands


def test_status_alias_preserves_script_output_and_uses_doctor_for_people(profile: Path) -> None:
    runner = CliRunner()
    legacy = runner.invoke(app, ["status", "--json"])
    assert legacy.exit_code == 0
    assert json.loads(legacy.output)["extensions"] == {
        "lecture": False,
        "audio-notes": False,
        "video-notes": False,
    }
    human = runner.invoke(app, ["status"])
    assert human.exit_code == 0, human.output
    assert human.output == runner.invoke(app, ["doctor"]).output


def test_setup_shows_failure_details_before_disabling_a_client_for_review(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from tum_mcp.commands import lifecycle, ui

    broken = profile / ".gemini/config/mcp_config.json"
    broken.parent.mkdir(parents=True)
    broken.write_text("{broken", encoding="utf-8")
    seen_rows: list[tuple[str, str, str | None, bool | str]] = []
    monkeypatch.setattr(
        lifecycle, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True))
    )

    def capture(title: str, rows: tuple[tuple[str, str, str | None, bool | str], ...], **_: object):
        if title == "Which coding apps should use TUM MCP?":
            seen_rows.extend(rows)
        return ()

    monkeypatch.setattr(ui, "select_many", capture)
    result = CliRunner().invoke(app, ["setup"])
    assert result.exit_code == 0, result.output
    assert "Client configuration is invalid" in result.output
    assert str(broken) in "".join(result.output.split())
    assert ("antigravity", "Antigravity", "set up", "needs review") in seen_rows
