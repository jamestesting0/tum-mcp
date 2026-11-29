import json
import os
import sys
from pathlib import Path

import pytest

from tum_mcp.clients import client_config_path, install_client
from tum_mcp.clients import hosts as client_hosts
from tum_mcp.clients.hosts import ClientHost, StdioLaunch
from tum_mcp.errors import CampusError
from tum_mcp.moodle.browsers import BrowserSetupError
from tum_mcp.skills.catalog import CURRENT_SKILLS
from tum_mcp.uninstall import uninstall_client


def test_windows_registration_requires_wsl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_hosts, "is_wsl", lambda: False)
    with pytest.raises(BrowserSetupError, match="WSL"):
        client_hosts.client_home(ClientHost.WINDOWS)
    with pytest.raises(BrowserSetupError, match="WSL"):
        client_hosts.client_launch(ClientHost.WINDOWS)


@pytest.mark.skipif(os.name == "nt", reason="WSL client builder runs in Linux.")
def test_windows_launch_pins_distro_user_runtime_and_shared_storage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(client_hosts, "is_wsl", lambda: True)
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu fixture")
    for variable in ("TUM_MCP_DATA_DIR", "TUM_MCP_CONFIG_DIR", "TUM_MOODLE_DATA_DIR"):
        monkeypatch.setenv(variable, str(tmp_path / variable))
    launch = client_hosts.client_launch(ClientHost.WINDOWS)
    assert launch.command == "wsl.exe"
    assert launch.arguments[:2] == ("--distribution", "Ubuntu fixture")
    assert launch.arguments[-5:] == (sys.executable, "-I", "-m", "tum_mcp", "serve")
    assert f"TUM_MCP_DATA_DIR={tmp_path / 'TUM_MCP_DATA_DIR'}" in launch.arguments
    assert launch.arguments[4:6] == ("--exec", "/usr/bin/env")
    monkeypatch.delenv("WSL_DISTRO_NAME")
    with pytest.raises(BrowserSetupError, match="WSL_DISTRO_NAME"):
        client_hosts.client_launch(ClientHost.WINDOWS)


@pytest.mark.parametrize("name", ["codex", "claude", "cursor", "antigravity", "generic"])
def test_windows_profile_registration_is_repeatable_and_conflict_safe(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from tum_mcp import clients, uninstall

    profile = tmp_path / "Windows profile 漢字"
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    launch = StdioLaunch(
        "wsl.exe", ("--distribution", "Fixture", "--exec", "python", "-m", "tum_mcp", "serve")
    )
    monkeypatch.setattr(clients, "client_home", lambda host, home: profile)
    monkeypatch.setattr(clients, "client_launch", lambda host: launch)
    monkeypatch.setattr(
        client_hosts, "wsl_path", lambda path, *, windows=False: f"C:/fixture/{Path(path).name}"
    )
    monkeypatch.setattr(uninstall, "client_home", lambda host, home: profile)
    monkeypatch.setattr(uninstall, "client_launch", lambda host: launch)
    path = client_config_path(name, profile, host=ClientHost.WINDOWS)
    if name != "codex":
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps({"custom": "München", "mcpServers": {"other": {"command": "keep"}}}),
            encoding="utf-8",
        )
    install_client(name, host=ClientHost.WINDOWS)
    before = path.read_bytes()
    install_client(name, host=ClientHost.WINDOWS)
    assert path.read_bytes() == before
    entry = json.loads(before)["mcpServers"]["tum"]
    assert entry["command"] == "wsl.exe" and entry["args"] == list(launch.arguments)
    skill_root = {"cursor": ".cursor/skills", "antigravity": ".gemini/config/skills"}.get(name)
    if skill_root is not None:
        assert all(
            (profile / skill_root / skill / "SKILL.md").is_file() for skill in CURRENT_SKILLS
        )
    if name == "codex":
        assert not (path.parent / "scripts/serve.mjs").exists()
        assert (path.parent / "scripts/course-task.mjs").is_file()
    else:
        changed = json.loads(before)
        changed["mcpServers"]["tum"]["command"] = "custom-launcher"
        path.write_text(json.dumps(changed), encoding="utf-8")
        with pytest.raises(CampusError, match="preserve|customized|different|Customized|changed"):
            install_client(name, host=ClientHost.WINDOWS)
        path.write_bytes(before)
        uninstall_client(name, host=ClientHost.WINDOWS)
        remaining = json.loads(path.read_bytes())
        assert remaining["custom"] == "München"
        assert remaining["mcpServers"] == {"other": {"command": "keep"}}
        if skill_root is not None:
            assert not any((profile / skill_root / skill).exists() for skill in CURRENT_SKILLS)


def test_legacy_windows_registration_can_gain_download_path_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from tum_mcp.clients.legacy import legacy_installation

    # Given a real-shaped old runtime and the former three-path WSL entry.
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    runtime = tmp_path / "data/runtimes" / ("a" * 64)
    python = runtime / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"synthetic-not-executed")
    (runtime / ".tum-mcp-ready").write_text("a" * 64, encoding="utf-8")
    old_args = [
        "--distribution",
        "Fixture",
        "--exec",
        "/usr/bin/env",
        "TUM_MCP_DATA_DIR=fixture",
        str(python),
        "-I",
        "-m",
        "tum_mcp",
        "serve",
    ]
    old = {"command": "wsl.exe", "args": old_args}
    new = {
        "command": "wsl.exe",
        "args": old_args[:-5]
        + ["TUM_MOODLE_DOWNLOAD_DIR=fixture-downloads"]
        + ["next-python", "-I", "-m", "tum_mcp", "serve"],
    }
    # When the unchanged legacy entry is recognized for migration.
    record = legacy_installation("cursor", ClientHost.WINDOWS, tmp_path, old, new)
    # Then its original managed entry is adopted for a safe update.
    assert record is not None and record.server == old


@pytest.mark.parametrize("host", ["claude", "codex", "cursor"])
def test_hook_launcher_answers_taskless_stops_without_the_backend(
    tmp_path: Path, host: str
) -> None:
    import shutil
    import subprocess

    from tum_mcp.clients.hooks import launcher

    backend = "import json, sys; print(json.dumps([sys.argv[1:], sys.stdin.read()]))"
    script = tmp_path / "course-task.mjs"
    script.write_bytes(launcher(StdioLaunch(sys.executable, ("-c", backend, "serve")), host))
    workspace = tmp_path / "workspace"
    (workspace / "notes").mkdir(parents=True)

    def run(
        event: object,
        *,
        flag: list[str] | None = None,
        root: str | None = None,
        extra: str = "",
        latin: bool = False,
    ) -> str:
        payload = json.dumps(
            {
                "session_id": "s",
                "conversation_id": "c",
                "cwd": root or str(workspace),
                "workspace_roots": [root or str(workspace)],
                "hook_event_name": event,
            }
        )
        if extra:
            payload = payload[:-1] + f', "n": {extra}}}'
        if latin:
            payload = payload[:-1] + ', "label": "Caf\u00e9"}'
        if flag is None:
            flag = ["--event", event] if host == "cursor" else []
        done = subprocess.run(  # noqa: S603
            [shutil.which("node") or "node", str(script), *flag],
            input=payload.encode("latin-1") if latin else payload.encode(),
            capture_output=True,
            check=not latin,
        )
        if done.stdout == b"{}\n":
            return "quiet"
        if latin:
            return "backend"  # the synthetic backend cannot read the bytes either
        arguments, stdin = json.loads(done.stdout.decode(errors="replace"))
        assert arguments[-len(flag) - 2 :] == ["--host", host, *flag]
        assert f'"hook_event_name": {json.dumps(event)}' in stdin
        return "backend"

    # Windows always asks the backend; elsewhere a taskless stop is answered here.
    assert run("Stop") == ("backend" if sys.platform == "win32" else "quiet")
    # Only a plain root with no arguments or one `--event NAME` pair is answered here.
    assert run("Stop", flag=["--event=Stop"]) == "backend"
    assert run("Stop", flag=["--event", "Stop", "--event", "SessionStart"]) == "backend"
    assert run("Stop", flag=["--event", "Stop"]) == run("Stop")
    assert run("Stop", root="//wsl.localhost/Ubuntu/home/student/course") == "backend"
    assert run("Stop", root="relative/course") == "backend"
    assert run(7, flag=[]) == "backend"
    assert run("Stop", flag=[], latin=True) == "backend"
    # Inputs Python rejects but JavaScript would accept go to the backend.
    # JavaScript would read the unpaired surrogate as U+FFFD and find this folder.
    Path(str(workspace) + "\ufffd").mkdir()
    assert run("Stop", root=str(workspace) + "\udc80") == "backend"
    Path(str(workspace) + "\ufffd").rmdir()
    assert run("Stop", flag=[], root=str(workspace), extra="1" * 4301) == "backend"
    # A real, empty .tum-mcp folder is answered here; anything symbolic goes to the backend.
    (workspace / "notes/.tum-mcp").mkdir()
    assert run("Stop") == ("backend" if sys.platform == "win32" else "quiet")
    (workspace / "notes/.tum-mcp").rmdir()
    if sys.platform != "win32":
        target = tmp_path / "state-elsewhere"
        target.mkdir()
        for link in (workspace / ".tum-mcp", workspace / "notes/.tum-mcp"):
            link.symlink_to(target, target_is_directory=True)
            assert run("Stop") == "backend"
            link.unlink()
        (workspace / ".tum-mcp").mkdir()
        (workspace / ".tum-mcp/task.json").symlink_to(target / "missing.json")
        assert run("Stop") == "backend"
        (workspace / ".tum-mcp/task.json").unlink()
        (workspace / ".tum-mcp").rmdir()
    assert run("SessionStart") == "backend"
    (workspace / "notes/.tum-mcp").mkdir()
    (workspace / "notes/.tum-mcp/task.json").write_text("{}")
    assert run("Stop") == "backend"
    (workspace / "notes/.tum-mcp/task.json").rename(workspace / "notes/.tum-mcp/other.json")
    (workspace / ".tum-mcp").mkdir()
    (workspace / ".tum-mcp/task.json").write_text("{}")
    assert run("Stop") == "backend"
    (workspace / ".tum-mcp/task.json").unlink()
    if sys.platform != "win32":
        # Python resolves `link/..` through the link, so the task beside the target counts.
        elsewhere = tmp_path / "elsewhere"
        (elsewhere / "inner").mkdir(parents=True)
        (elsewhere / ".tum-mcp").mkdir()
        (elsewhere / ".tum-mcp/task.json").write_text("{}")
        (workspace / "link").symlink_to(elsewhere / "inner")
        workspace = workspace / "link/.."
        assert run("Stop") == "backend"


def test_hook_launcher_hands_taskless_stops_to_a_wsl_backend(tmp_path: Path) -> None:
    import shutil
    import subprocess

    from tum_mcp.clients.hooks import launcher

    script = tmp_path / "course-task.mjs"
    script.write_bytes(launcher(StdioLaunch("wsl.exe", ("-e", "missing", "serve")), "codex"))
    payload = json.dumps({"session_id": "s", "cwd": str(tmp_path), "hook_event_name": "Stop"})
    done = subprocess.run(  # noqa: S603
        [shutil.which("node") or "node", str(script)],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
    )
    # The launcher never answers for a WSL backend; here that backend cannot run.
    assert done.stdout != "{}\n" and done.returncode != 0


@pytest.mark.skipif(sys.platform == "win32", reason="The quick answer only runs off Windows.")
@pytest.mark.parametrize("host", ["claude", "codex", "cursor"])
def test_hook_launcher_matches_the_real_backend_on_unusual_input(tmp_path: Path, host: str) -> None:
    import shutil
    import subprocess

    from tum_mcp.clients.hooks import launcher

    script = tmp_path / "course-task.mjs"
    script.write_bytes(
        launcher(StdioLaunch(sys.executable, ("-I", "-m", "tum_mcp", "serve")), host)
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    base = {"session_id": "s", "conversation_id": "c", "cwd": str(workspace)}
    base["workspace_roots"] = [str(workspace)]
    plain = json.dumps({**base, "hook_event_name": "Stop"}).encode()
    inputs = {
        "plain": plain,
        "byte-order mark": b"\xef\xbb\xbf" + plain,
        "Latin-1": plain[:-1] + b', "label": "Caf\xe9"}',
        "long integer": plain[:-1] + b', "n": ' + b"1" * 4301 + b"}",
        "deep nesting": plain[:-1] + b', "n": ' + b"[" * 2000 + b"]" * 2000 + b"}",
        "list": b"[1]",
        "not JSON": b"stop",
    }
    accented = workspace.parent / "Caf\u00e9"
    accented.mkdir()
    utf8 = json.dumps(
        {**base, "cwd": str(accented), "workspace_roots": [str(accented)]}, ensure_ascii=False
    )
    inputs["UTF-8 path"] = utf8.encode()
    for locale in ("C.UTF-8", "C"):
        environment = {**os.environ, "LC_ALL": locale, "LANG": locale}
        environment.pop("PYTHONUTF8", None)
        for name, payload in inputs.items():
            through = subprocess.run(  # noqa: S603
                [shutil.which("node") or "node", str(script), "--event", "Stop"],
                input=payload,
                capture_output=True,
                check=False,
                env=environment,
            )
            direct = subprocess.run(  # noqa: S603
                [sys.executable, "-I", "-m", "tum_mcp", "study", "task", "hook", "--host", host],
                input=payload,
                capture_output=True,
                check=False,
                env=environment,
            )
            outcome = (through.returncode, through.stdout)
            assert outcome == (direct.returncode, direct.stdout), (locale, name)
