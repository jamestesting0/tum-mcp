import json
import sys
from pathlib import Path

import pytest

from tum_mcp.clients import client_config_path, install_client

pytestmark = pytest.mark.usefixtures("use_transaction_skill_pack")


@pytest.mark.parametrize("name", ["codex", "claude", "cursor", "antigravity", "generic"])
def test_managed_client_updates_to_a_new_runtime_without_losing_other_settings(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given an unchanged managed registration from the previous runtime.
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "profile"
    install_client(name, home)
    path = client_config_path(name, home)
    before = json.loads(path.read_text(encoding="utf-8"))
    before["unrelated"] = {"keep": "München"}
    path.write_text(json.dumps(before), encoding="utf-8")
    previous_python = sys.executable
    next_python = str(tmp_path / "next-runtime/python")
    monkeypatch.setattr(sys, "executable", next_python)
    # When setup refreshes the same client against the new runtime.
    install_client(name, home)
    # Then the registration/launcher advances and unrelated settings survive.
    configured = json.loads(path.read_text(encoding="utf-8"))
    assert configured["unrelated"] == before["unrelated"]
    if name == "codex":
        wrapper = (path.parent / "scripts/serve.mjs").read_text(encoding="utf-8")
        assert json.dumps(next_python) in wrapper and json.dumps(previous_python) not in wrapper
    else:
        assert configured["mcpServers"]["tum"]["command"] == next_python


@pytest.mark.parametrize("name", ["codex", "claude", "cursor", "antigravity", "generic"])
def test_customized_mcp_entry_is_preserved_before_any_update_writes(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.errors import CampusError

    # Given a managed client whose entry the user has subsequently customized.
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "profile"
    install_client(name, home)
    path = client_config_path(name, home)
    current = json.loads(path.read_text(encoding="utf-8"))
    current["mcpServers"]["tum"]["env"] = {"USER_CHOICE": "synthetic-preference"}
    path.write_text(json.dumps(current), encoding="utf-8")
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    monkeypatch.setattr(sys, "executable", str(tmp_path / "next/python"))
    # When an update encounters the edited entry.
    with pytest.raises(CampusError, match="customized"):
        install_client(name, home)
    # Then no registration, skill or launcher is overwritten.
    assert {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("name", ["codex", "claude", "cursor", "antigravity"])
def test_customized_skill_blocks_its_client_without_overwriting_any_file(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.errors import CampusError

    # Given an installed site skill with a user's direct edit.
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "profile"
    install_client(name, home)
    skill = next(home.rglob("read-content/SKILL.md"))
    skill.write_text(
        skill.read_text(encoding="utf-8") + "\nPersonal instruction to retain.\n", encoding="utf-8"
    )
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    monkeypatch.setattr(sys, "executable", str(tmp_path / "next/python"))
    # When the runtime and bundled files are refreshed.
    with pytest.raises(CampusError, match="Customized"):
        install_client(name, home)
    # Then the entire client remains on its previous coherent files.
    assert {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("name", ["codex", "claude", "cursor", "antigravity"])
def test_failed_client_write_rolls_back_already_written_managed_files(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.clients import installs as client_installs
    from tum_mcp.errors import CampusError

    # Given a changed runtime and a write error after its launcher would change.
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "profile"
    install_client(name, home)
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    from tum_mcp.clients.hosts import ClientHost

    target = client_installs.receipt_path(name, ClientHost.LOCAL, home)
    write = client_installs.private_write
    failed = False

    def fail_once(path: Path, content: bytes) -> None:
        nonlocal failed
        if path == target and not failed:
            failed = True
            raise PermissionError("synthetic write failure")
        write(path, content)

    monkeypatch.setattr(client_installs, "private_write", fail_once)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "next/python"))
    # When activation fails midway.
    with pytest.raises(CampusError, match="restored"):
        install_client(name, home)
    # Then the prior managed launcher and all client content are restored.
    assert failed
    assert {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


def test_update_continues_other_clients_but_reports_a_customized_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.updates import refresh_clients

    # Given two clients, one with a customized registration, and unrelated saved data.
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "profile"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for name in ("cursor", "antigravity"):
        install_client(name, home)
    cursor = client_config_path("cursor", home)
    custom = {"mcpServers": {"tum": {"command": "user-custom-launcher"}}}
    cursor.write_text(json.dumps(custom), encoding="utf-8")
    saved = tmp_path / "data/credentials/local/synthetic.enc"
    saved.parent.mkdir(parents=True)
    saved.write_bytes(b"synthetic-encrypted-record-to-retain")
    next_python = str(tmp_path / "next/python")
    monkeypatch.setattr(sys, "executable", next_python)
    # When the update refreshes previously configured clients.
    result = refresh_clients()
    # Then the intact client advances, the conflict is reported, and saved data survives.
    assert result["updated"] == 1 and result["needs_review"] == 1
    assert json.loads(cursor.read_text(encoding="utf-8")) == custom
    assert (
        json.loads(client_config_path("antigravity", home).read_text(encoding="utf-8"))[
            "mcpServers"
        ]["tum"]["command"]
        == next_python
    )
    assert saved.read_bytes() == b"synthetic-encrypted-record-to-retain"


def test_uninstalled_client_is_not_recreated_by_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.uninstall import uninstall_client
    from tum_mcp.updates import refresh_clients

    # Given a configured client that has been explicitly removed.
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "profile"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    install_client("cursor", home)
    uninstall_client("cursor", home)
    # When other installed clients are refreshed.
    result = refresh_clients()
    # Then this client stays removed.
    assert result["updated"] == 0 and result["needs_review"] == 0
    assert (
        "tum"
        not in json.loads(client_config_path("cursor", home).read_text(encoding="utf-8"))[
            "mcpServers"
        ]
    )


def test_native_registration_binds_the_selected_data_and_download_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given custom local storage chosen during setup, independent of the desktop host's environment.
    variables = {
        "TUM_MCP_DATA_DIR": tmp_path / "campus",
        "TUM_MCP_CONFIG_DIR": tmp_path / "configuration",
        "TUM_MOODLE_DATA_DIR": tmp_path / "moodle",
        "TUM_MOODLE_DOWNLOAD_DIR": tmp_path / "downloads",
    }
    for key, path in variables.items():
        monkeypatch.setenv(key, str(path))
    home = tmp_path / "profile"
    # When the client is registered for a desktop launch.
    install_client("cursor", home)
    entry = json.loads(client_config_path("cursor", home).read_text(encoding="utf-8"))[
        "mcpServers"
    ]["tum"]
    # Then the desktop launch carries the same nonsecret storage paths.
    assert entry.get("env") == {key: str(path.resolve()) for key, path in variables.items()}


def test_update_does_not_silently_downgrade_a_newer_managed_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.clients.hosts import ClientHost
    from tum_mcp.clients.installs import receipt_path
    from tum_mcp.errors import CampusError

    # Given a newer managed installation recorded by another package version.
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "profile"
    install_client("cursor", home)
    record = receipt_path("cursor", ClientHost.LOCAL, home)
    receipt = json.loads(record.read_text(encoding="utf-8"))
    receipt["version"] = "99.0.0"
    record.write_text(json.dumps(receipt), encoding="utf-8")
    before = client_config_path("cursor", home).read_bytes()
    # When an older installed package attempts to refresh it.
    with pytest.raises(CampusError, match="newer managed client"):
        install_client("cursor", home)
    # Then its newer registration and record remain untouched.
    assert client_config_path("cursor", home).read_bytes() == before
    assert json.loads(record.read_text(encoding="utf-8"))["version"] == "99.0.0"


def test_late_customization_during_commit_survives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from tum_mcp.clients import installs
    from tum_mcp.errors import CampusError

    first, second = tmp_path / "a", tmp_path / "b"
    for path in (first, second):
        path.write_bytes(b"old")
    write = installs.private_write

    def interleave(path: Path, content: bytes):
        write(path, content)
        if path == first and content == b"new":
            second.write_bytes(b"customized")

    monkeypatch.setattr(installs, "private_write", interleave)
    with pytest.raises(CampusError):
        installs.commit_writes(tuple(installs.Write(p, b"old", b"new") for p in (first, second)))
    assert first.read_bytes() == b"old"
    assert second.read_bytes() == b"customized"


@pytest.mark.parametrize("activation", ["Ready", "Not verified", "Action needed"])
def test_refresh_reports_activation_separately(tmp_path, monkeypatch, activation):
    from tum_mcp import updates
    from tum_mcp.commands.ui import State

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "profile"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(
        "tum_mcp.clients.verification.setup_check", lambda *a: (State.READY, "ready")
    )
    install_client("cursor", home)
    monkeypatch.setattr(
        updates, "install_clients", lambda *a, **kw: [(State(activation), "verification")]
    )
    result = updates.refresh_clients()
    assert result["updated"] == 1
    assert result["needs_review"] == int(activation == "Action needed")
    assert (
        next(row for row in result["clients"] if row["client"] == "cursor")["activation"]
        == activation
    )
