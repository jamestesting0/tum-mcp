import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.clients import install_client
from tum_mcp.clients.config import client_config_path
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle import auth
from tum_mcp.removal import remove_clients
from tum_mcp.runtime_leases import require_idle_runtimes, runtime_lease

pytestmark = pytest.mark.usefixtures("use_transaction_skill_pack")


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "profile"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path / "moodle"))
    monkeypatch.setattr(auth, "system_keyring", lambda: pytest.fail("No native-store access"))
    return home


def test_all_removal_retires_managed_files_and_preserves_custom_files_and_saved_data(
    profile: Path, tmp_path: Path
) -> None:
    # Given all five configured clients, plus unrelated work and saved state.
    for name in ("codex", "claude", "cursor", "antigravity", "generic"):
        install_client(name, profile)
    note = profile / ".codex/plugins/local/tum-mcp/personal-note.txt"
    note.write_text("keep my note", encoding="utf-8")
    saved = tmp_path / "data/credentials/local/session.key"
    saved.parent.mkdir(parents=True)
    saved.write_bytes(b"synthetic-key-to-retain")
    work = profile / "University/assignment/Main.java"
    work.parent.mkdir(parents=True)
    work.write_text("class Main {}", encoding="utf-8")
    # When all managed clients are removed.
    result = CliRunner().invoke(app, ["uninstall", "--all"])
    # Then managed entries/skills disappear while personal files and sessions remain.
    assert result.exit_code == 0, result.output
    assert note.read_text(encoding="utf-8") == "keep my note" and work.is_file()
    assert saved.read_bytes() == b"synthetic-key-to-retain"
    assert not (profile / ".claude/skills/read-content").exists()
    assert not (profile / ".codex/plugins/local/tum-mcp/plugin.json").exists()
    for name in ("claude", "cursor", "antigravity"):
        assert (
            "tum"
            not in json.loads(client_config_path(name, profile).read_text(encoding="utf-8"))[
                "mcpServers"
            ]
        )


def test_credential_forgetting_deletes_only_local_service_records(
    profile: Path, tmp_path: Path
) -> None:
    # Given synthetic local credentials and an older Moodle/native-store record.
    local = tmp_path / "data/credentials/local"
    local.mkdir(parents=True)
    (local / ("a" * 64 + ".enc")).write_bytes(b"synthetic-ciphertext")
    (local / "session.key").write_bytes(b"synthetic-key")
    from tum_mcp.browser_profiles import create_profile
    from tum_mcp.moodle.browsers import BrowserChoice

    browser = BrowserChoice("Synthetic browser", "unused")
    saved = create_profile(browser, "Study")
    imported = tmp_path / "external-browser"
    (imported / "Default").mkdir(parents=True)
    (imported / "Default/Preferences").write_text("{}", encoding="utf-8")
    moodle = tmp_path / "moodle"
    (moodle / "local-session").mkdir(parents=True)
    (moodle / "session.enc").write_bytes(b"legacy-record-to-preserve")
    for name in ("session.enc", "session.key"):
        (moodle / "local-session" / name).write_bytes(b"synthetic-local-record")
    # When explicit local credential forgetting is requested.
    remove_clients(forget_credentials=True)
    # Then local secrets disappear and the legacy record stays intact.
    assert not tuple(local.glob("*.enc")) and not (local / "session.key").exists()
    assert not (moodle / "local-session/session.enc").exists()
    assert not (moodle / "local-session/session.key").exists()
    assert (moodle / "session.enc").read_bytes() == b"legacy-record-to-preserve"
    assert not Path(saved.profile.root).exists()
    assert (imported / "Default/Preferences").read_text(encoding="utf-8") == "{}"


def managed_python(monkeypatch: pytest.MonkeyPatch) -> Path:
    import os

    from tum_mcp.settings import data_path

    executable = (
        data_path()
        / "runtimes"
        / ("a" * 64)
        / "env-fixture"
        / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"synthetic-interpreter-not-executed")
    monkeypatch.setattr(sys, "executable", str(executable))
    return executable


def test_running_managed_backend_blocks_runtime_cleanup(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given an active managed backend lease.
    managed_python(monkeypatch)
    with runtime_lease():
        # When cleanup checks for running clients.
        with pytest.raises(CampusError, match="still running"):
            require_idle_runtimes()
    # Then releasing the backend permits cleanup.
    require_idle_runtimes()


def test_starting_backend_clears_only_leases_of_exited_backends(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from filelock import FileLock

    from tum_mcp.settings import data_path

    # Given an exited lease, a running lease, and unlocked/locked orphan .lock files.
    managed_python(monkeypatch)
    leases = data_path() / "runtime-leases"
    leases.mkdir(parents=True)
    exited, running = leases / ("1" * 32 + ".json"), leases / ("2" * 32 + ".json")
    orphan = leases / ("3" * 32 + ".lock")
    held_orphan = leases / ("4" * 32 + ".lock")
    for record in (exited, running):
        record.write_text("{}", encoding="utf-8")
        record.with_suffix(".lock").touch()
    orphan.touch()
    held_orphan.touch()
    with FileLock(str(running.with_suffix(".lock"))), FileLock(str(held_orphan)):
        # When another backend starts.
        with runtime_lease():
            # Then exited leases and unlocked orphan locks are gone; active ones remain.
            assert not exited.exists() and not exited.with_suffix(".lock").exists()
            assert not orphan.exists()
            assert running.exists()
            assert held_orphan.exists()

    # And require_idle_runtimes removes both stale .json and .lock files.
    stale = leases / ("5" * 32 + ".json")
    stale.write_text("{}", encoding="utf-8")
    stale.with_suffix(".lock").touch()
    require_idle_runtimes()
    assert not stale.exists() and not stale.with_suffix(".lock").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX termination signals.")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_signalled_backend_releases_its_lease_and_still_ends_by_the_signal(
    name: str, profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import signal
    import subprocess

    from tum_mcp.settings import data_path

    # Given a running managed backend that holds a lease.
    python = sys.executable
    executable = managed_python(monkeypatch)
    probe = (
        "import sys\n"
        f"sys.executable = {str(executable)!r}\n"
        "from tum_mcp.runtime_leases import runtime_lease\n"
        "with runtime_lease():\n"
        "    print('ready', flush=True)\n"
        "    sys.stdin.read()\n"
    )
    backend = subprocess.Popen(  # noqa: S603
        [python, "-c", probe],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert backend.stdout is not None and backend.stdout.readline() == "ready\n"
    leases = data_path() / "runtime-leases"
    assert len(list(leases.glob("*.json"))) == 1
    # When its client ends it with a termination signal.
    number = getattr(signal, name)
    backend.send_signal(number)
    # Then the lease is released and the process still ends by that signal.
    assert backend.wait(timeout=30) == -number
    assert not list(leases.iterdir())


def test_cleanup_refuses_runtime_paths_that_overlap_assignment_work(
    profile: Path, tmp_path: Path
) -> None:
    # Given a user-selected assignment root inside the runtime namespace.
    config = tmp_path / "data/config"
    config.mkdir(parents=True)
    (config / "preferences.json").write_text(
        json.dumps({"workspace_root": str(tmp_path / "data/runtimes/assignment")}), encoding="utf-8"
    )
    # When automatic runtime cleanup is requested.
    with pytest.raises(CampusError, match="overlap user work"):
        remove_clients(purge_runtime=True)
    # Then no assignment path or cleanup marker is created/deleted.
    assert not (tmp_path / "data/runtime-removal.pending").exists()


def test_destructive_cleanup_options_require_explicit_all_selection(profile: Path) -> None:
    # Given no all-clients removal request.
    # When a credential cleanup option accompanies one client only.
    result = CliRunner().invoke(app, ["uninstall", "--client", "cursor", "--forget-credentials"])
    # Then the request is rejected before any credentials are changed.
    assert result.exit_code != 0
    assert isinstance(result.exception, CampusError)
    assert result.exception.code == Code.ACTION_REQUIRED
