import json
import os
import sys
from pathlib import Path

import pytest

from tum_mcp.clients import codex_runtime, install_client, verification, verification_cache
from tum_mcp.clients.hosts import ClientHost
from tum_mcp.commands.ui import State
from tum_mcp.errors import CampusError

pytestmark = pytest.mark.usefixtures("use_transaction_skill_pack")


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(codex_runtime.shutil, "which", lambda _: None)
    home = tmp_path / "client profile"
    install_client("codex", home, announce=False)
    return home


def test_codex_setup_uses_native_hashes_for_only_its_exact_hooks(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    definitions = json.loads((profile / ".codex/hooks.json").read_bytes())["hooks"]
    commands = [entries[0]["hooks"][0]["command"] for entries in definitions.values()]
    hooks = [
        {
            "key": f"native-key-{n}",
            "source": "user",
            "sourcePath": str(profile / ".codex/hooks.json"),
            "command": command,
            "enabled": True,
            "currentHash": "sha256:" + str(n) * 64,
            "trustStatus": "untrusted",
        }
        for n, command in enumerate(commands)
    ]
    foreign = dict(hooks[0], key="another-plugin", command="do-not-trust-me")
    edits = []

    class Native:
        def __init__(self, home: Path) -> None:
            assert home == profile

        def call(self, method: str, params: dict) -> dict:
            if method == "hooks/list":
                return {"data": [{"hooks": [*hooks, foreign]}]}
            if method == "config/batchWrite":
                edits.extend(params["edits"])
                for hook in hooks:
                    hook["trustStatus"] = "trusted"
            return {"plugin": {"summary": {"enabled": True}}}

        def close(self) -> None:
            pass

    monkeypatch.setattr(codex_runtime, "Runtime", Native)
    assert "trusted" in codex_runtime.verify(profile, ClientHost.LOCAL, install=True)
    assert edits == [
        {
            "keyPath": "hooks.state",
            "value": {h["key"]: {"trusted_hash": h["currentHash"]} for h in hooks},
            "mergeStrategy": "upsert",
        }
    ]
    assert foreign["trustStatus"] == "untrusted"

    hooks[0]["enabled"] = False
    edits.clear()
    with pytest.raises(CampusError, match="preserves disabled"):
        codex_runtime.verify(profile, ClientHost.LOCAL, install=True)
    assert edits == []

    hooks[0]["enabled"] = True
    hooks[0].pop("currentHash")
    with pytest.raises(CampusError, match="unsupported registration response"):
        codex_runtime.verify(profile, ClientHost.LOCAL, install=True)
    assert edits == []


def test_static_client_verification_never_launches_a_transport(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def forbidden(*args):
        pytest.fail("--static launched MCP")

    monkeypatch.setattr(verification, "transport", forbidden)
    state, detail = verification.inspect("codex", profile, ClientHost.LOCAL, live=False)
    assert state == State.CONFIGURED and "not checked" in detail
    target = profile / ".codex/plugins/local/tum-mcp/scripts/course-task.mjs"
    target.write_text("modified")
    assert verification.inspect("codex", profile, ClientHost.LOCAL, live=True)[0] == State.ACTION


def test_live_transport_cannot_be_reported_as_native_host_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "antigravity-profile"
    monkeypatch.setattr(verification.shutil, "which", lambda _: None)
    install_client("antigravity", home, announce=False)
    called = []

    async def connected(*args):
        called.append(True)

    monkeypatch.setattr(verification, "transport", connected)
    state, detail = verification.inspect(
        "antigravity", home, ClientHost.LOCAL, live=True, refresh=True
    )
    assert called == [True]
    assert state == State.CONFIGURED and "not checked" in detail
    cached_state, cached_detail = verification.inspect(
        "antigravity", home, ClientHost.LOCAL, live=True
    )
    assert called == [True]
    assert cached_state == State.CONFIGURED and "not checked" in cached_detail
    assert "Cached client check" in cached_detail
    monkeypatch.setattr(
        verification.shutil, "which", {"agy": "/synthetic/agy", "agy.exe": "C:/agy.exe"}.get
    )
    state, detail = verification.inspect("antigravity", home, ClientHost.LOCAL, live=True)
    assert called == [True, True]
    assert state == State.CONFIGURED and "not checked" in detail and "/mcp" in detail
    from tum_mcp.updates import installation_targets

    assert installation_targets()[1] == []

    settings = home / ".gemini/config/mcp_config.json"
    value = json.loads(settings.read_bytes())
    value["mcpServers"]["tum"]["command"] = "unowned-executable"
    settings.write_text(json.dumps(value))
    called.clear()
    assert verification.inspect("antigravity", home, ClientHost.LOCAL, live=True)[0] == State.ACTION
    assert called == []


@pytest.mark.parametrize(
    ("change", "probes"),
    [
        ("fresh", 1),
        ("directory", 1),
        ("agent-session", 1),
        ("almost-expired", 1),
        ("expired", 2),
        ("future", 2),
        ("refresh", 2),
        ("config", 2),
        ("environment", 2),
        ("sandbox", 2),
        ("executable", 2),
        ("corrupt", 2),
    ],
)
def test_client_cache_reuses_only_fresh_matching_success(
    profile: Path, monkeypatch: pytest.MonkeyPatch, change: str, probes: int
) -> None:
    from tum_mcp.clients.installs import load_receipt

    now = [100_000.0]
    calls = []
    executable = profile / "native-cli"
    executable.write_text("first")
    monkeypatch.setattr(verification_cache.time, "time", lambda: now[0])
    monkeypatch.setattr(verification_cache.shutil, "which", lambda _: str(executable))
    monkeypatch.setattr(codex_runtime, "verify", lambda *args: "Native hooks verified.")

    async def connected(*args):
        calls.append(True)

    monkeypatch.setattr(verification, "transport", connected)
    assert verification.inspect("codex", profile, ClientHost.LOCAL, live=True)[0] == State.READY
    match change:
        case "almost-expired":
            now[0] += 86_399
        case "expired":
            now[0] += 86_400
        case "future":
            now[0] -= 1
        case "config":
            (profile / ".codex/config.toml").write_text("[features]\nhooks = true\n")
        case "environment":
            monkeypatch.setenv("TUM_CACHE_TEST", "changed")
        case "directory":
            monkeypatch.setenv("PWD", str(profile / "another course"))
        case "agent-session":
            for name in (
                "CLAUDE_CODE_SESSION_ID",
                "CLAUDE_CODE_MESSAGING_SOCKET",
                "CODEX_THREAD_ID",
            ):
                monkeypatch.setenv(name, "synthetic-next-session")
        case "sandbox":
            monkeypatch.setenv("CODEX_SANDBOX_NETWORK_DISABLED", "1")
        case "executable":
            executable.write_text("upgraded executable")
        case "corrupt":
            receipt = load_receipt("codex", ClientHost.LOCAL, profile)
            assert receipt is not None
            verification_cache.path_for(receipt).write_text("not-json")
        case "fresh" | "refresh":
            pass
        case _:
            pytest.fail("Unknown cache scenario")
    state, detail = verification.inspect(
        "codex", profile, ClientHost.LOCAL, live=True, refresh=change == "refresh"
    )
    assert state == State.READY
    assert len(calls) == probes
    assert ("Cached client check" in detail) == (probes == 1)
    (profile / ".codex/plugins/local/tum-mcp/scripts/course-task.mjs").write_text("changed")
    assert verification.inspect("codex", profile, ClientHost.LOCAL, live=True)[0] == State.ACTION
    assert len(calls) == probes


def _make_codex_available(profile: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Setup cached a working transport with no CLI. Installing the CLI must invalidate it.
    executable = profile / "codex"
    executable.write_text("synthetic CLI")
    commands = dict.fromkeys(("codex", "codex.exe", str(executable)), str(executable))
    monkeypatch.setattr(codex_runtime.shutil, "which", commands.get)
    monkeypatch.setattr(codex_runtime, "verify", lambda *args: "Native hooks verified.")


def test_failed_refresh_discards_prior_success_and_retries(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    async def probe(*args):
        calls.append(True)
        if len(calls) > 1:
            raise OSError("Synthetic unavailable transport")

    monkeypatch.setattr(verification, "transport", probe)
    _make_codex_available(profile, monkeypatch)
    assert verification.inspect("codex", profile, ClientHost.LOCAL, live=True)[0] == State.READY
    assert (
        verification.inspect("codex", profile, ClientHost.LOCAL, live=True, refresh=True)[0]
        == State.ACTION
    )
    assert verification.inspect("codex", profile, ClientHost.LOCAL, live=True)[0] == State.ACTION
    assert len(calls) == 3


def test_doctor_refresh_clients_bypasses_cache_but_static_never_probes(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from tum_mcp.cli import app

    calls = []

    async def probe(*args):
        calls.append(True)

    monkeypatch.setattr(verification, "transport", probe)
    _make_codex_available(profile, monkeypatch)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: profile))
    runner = CliRunner()
    for options, count in [([], 1), ([], 1), (["--refresh-clients"], 2), (["--static"], 2)]:
        result = runner.invoke(app, ["doctor", "--json", *options])
        assert result.exit_code == 0, result.output
        codex = next(row for row in json.loads(result.output)["clients"] if row["label"] == "Codex")
        assert codex["state"] == (State.CONFIGURED if "--static" in options else State.READY)
        assert len(calls) == count
    assert runner.invoke(app, ["doctor", "--static", "--refresh-clients"]).exit_code == 2
    assert len(calls) == 2


@pytest.mark.parametrize("state", [State.READY, State.ACTION, State.CONFIGURED])
def test_setup_shows_the_actual_client_verification_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: State
) -> None:
    from typer.testing import CliRunner

    from tum_mcp.cli import app

    monkeypatch.setattr("tum_mcp.clients.client_home", lambda *args: tmp_path / "profile")
    detail = "TUM guard requires host review." if state == State.ACTION else "TUM guard checked."
    monkeypatch.setattr(verification, "inspect", lambda *args, **kwargs: (state, detail))

    result = CliRunner().invoke(app, ["setup", "--client", "claude"])

    assert result.exit_code == 0, result.output
    assert detail in result.output
    assert state.label in result.output
    if state != State.READY:
        assert "Updated" not in result.output


def test_setup_activates_in_order_then_verifies_clients_at_the_same_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from tum_mcp.clients import install_clients
    from tum_mcp.clients.config import client_config_path

    home = tmp_path / "profile"
    together = threading.Barrier(2, timeout=10)
    events: list[str] = []

    def activate(name: str, base: Path, host: ClientHost) -> str | None:
        events.append(f"activate {name}")
        return "Codex activated." if name == "codex" else None

    def check(name: str, base: Path, host: ClientHost, activation: str | None) -> tuple[State, str]:
        assert all(client_config_path(other, base).is_file() for other in ("codex", "claude"))
        events.append(f"check {name}")
        together.wait()
        return State.READY, f"{name} checked after {activation}."

    monkeypatch.setattr(verification, "setup_activation", activate)
    monkeypatch.setattr(verification, "setup_check", check)
    targets = [("codex", home, ClientHost.LOCAL), ("claude", home, ClientHost.LOCAL)]
    assert install_clients(targets, keep_going=False) == [
        (State.READY, "codex checked after Codex activated.."),
        (State.READY, "claude checked after None."),
    ]
    assert events[:2] == ["activate codex", "activate claude"]


def test_missing_codex_cli_still_checks_transport_without_claiming_native_loading(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    async def probe(*args):
        calls.append(True)
        if len(calls) > 1:
            raise RuntimeError("transport unavailable")

    monkeypatch.setattr(verification, "transport", probe)
    activation = verification.setup_activation("codex", profile, ClientHost.LOCAL)
    state, detail = verification.setup_check("codex", profile, ClientHost.LOCAL, activation)
    assert calls == [True]
    assert state == State.CONFIGURED
    assert "TUM tools found" in detail and "native loading remains unverified" in detail
    state, detail = verification.setup_check("codex", profile, ClientHost.LOCAL, activation)
    assert calls == [True, True]
    assert state == State.ACTION and "transport failed" in detail


def test_codex_activation_error_still_requires_action(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.errors import Code

    def disabled(*args, **kwargs):
        raise CampusError(Code.ACTION_REQUIRED, "Codex hooks are disabled.")

    monkeypatch.setattr(codex_runtime, "verify", disabled)
    activation = verification.setup_activation("codex", profile, ClientHost.LOCAL)
    state, detail = verification.setup_check("codex", profile, ClientHost.LOCAL, activation)
    assert state == State.ACTION and "hooks are disabled" in detail


def test_codex_setup_reuses_its_own_verification_instead_of_a_second_app_server(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = []

    async def connected(*args):
        pass

    def verify(home: Path, host: ClientHost, *, install: bool = False) -> str:
        started.append(install)
        return "Native hooks verified."

    monkeypatch.setattr(verification, "transport", connected)
    monkeypatch.setattr(codex_runtime, "verify", verify)
    activation = verification.setup_activation("codex", profile, ClientHost.LOCAL)
    state, detail = verification.setup_check("codex", profile, ClientHost.LOCAL, activation)
    assert (state, detail) == (State.READY, "Native hooks verified. TUM tools found.")
    assert started == [True]


@pytest.mark.skipif(sys.platform == "win32", reason="The synthetic app CLI is a script.")
@pytest.mark.parametrize("outcome", ["ready", "transport-fails", "unexpected-error"])
def test_app_check_runs_beside_the_transport_check_and_never_outlives_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    import socket
    from types import SimpleNamespace

    # The synthetic app CLI connects while the transport check waits for it, so a serial
    # implementation times out instead of passing.
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(10)
    port = listener.getsockname()[1]
    pid_file = tmp_path / "app.pid"
    app = tmp_path / "claude"
    app.write_text(
        f"#!{sys.executable}\n"
        "import os, socket\n"
        f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        f"socket.create_connection(('127.0.0.1', {port}), timeout=10).close()\n"
        "print('tum: connected')\n"
    )
    app.chmod(0o700)

    async def transport(*args: object) -> None:
        connection, _ = listener.accept()
        connection.close()
        if outcome == "transport-fails":
            raise OSError("synthetic")
        if outcome == "unexpected-error":
            raise TypeError("synthetic")

    monkeypatch.setattr(verification.shutil, "which", lambda name: str(app))
    monkeypatch.setattr(verification, "transport", transport)
    inspect = verification._inspect_live  # noqa: SLF001
    arguments = ("claude", tmp_path, ClientHost.LOCAL, SimpleNamespace(server=None), None)
    try:
        if outcome == "unexpected-error":
            with pytest.raises(TypeError):
                inspect(*arguments)
        else:
            state, _ = inspect(*arguments)
            assert state == (State.READY if outcome == "ready" else State.ACTION)
    finally:
        listener.close()
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_cursor_native_check_isolates_credentials_and_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    captured_env: dict[str, str] = {}

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        env = kwargs["env"]
        assert isinstance(env, dict)
        captured_env.update(env)
        workspace = Path(str(kwargs["cwd"]))
        assert workspace != tmp_path and not any(workspace.iterdir())
        return subprocess.CompletedProcess(command, 0, stdout="moodle_list_courses\n", stderr="")

    monkeypatch.setattr(verification.shutil, "which", lambda name: "/synthetic/cursor-agent")
    monkeypatch.setattr(verification.subprocess, "run", fake_run)
    state, _ = verification._native_check("cursor", tmp_path, ClientHost.LOCAL, None)  # noqa: SLF001
    assert state == State.READY
    assert captured_env["AGENT_CLI_CREDENTIAL_STORE"] == "memory"
    assert captured_env["HOME"] == str(tmp_path)


def test_claude_cache_ignores_session_telemetry_but_tracks_mcp_and_project_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.clients.installs import load_receipt

    home = tmp_path / "claude-profile"
    install_client("claude", home, announce=False)
    receipt = load_receipt("claude", ClientHost.LOCAL, home)
    assert receipt is not None
    config = home / ".claude.json"
    baseline = verification_cache.fingerprint(receipt)

    data = json.loads(config.read_bytes())
    data["numStartups"] = 999
    data["tipsHistory"] = {"tip": 42}
    data["projects"] = {str(tmp_path / "other"): {"mcpServers": {"x": {"command": "y"}}}}
    config.write_text(json.dumps(data), encoding="utf-8")
    assert verification_cache.fingerprint(receipt) == baseline

    data["projects"][str(home.resolve())] = {"disabledMcpjsonServers": ["tum"]}
    config.write_text(json.dumps(data), encoding="utf-8")
    assert verification_cache.fingerprint(receipt) != baseline

    config.write_text("{corrupt", encoding="utf-8")
    corrupt_fp = verification_cache.fingerprint(receipt)
    assert corrupt_fp != baseline
    config.write_text("{corrupt-2", encoding="utf-8")
    assert verification_cache.fingerprint(receipt) != corrupt_fp


def test_codex_setup_skips_batch_write_when_hooks_are_already_trusted(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    definitions = json.loads((profile / ".codex/hooks.json").read_bytes())["hooks"]
    commands = [entries[0]["hooks"][0]["command"] for entries in definitions.values()]
    hooks = [
        {
            "key": f"native-key-{n}",
            "source": "user",
            "sourcePath": str(profile / ".codex/hooks.json"),
            "command": command,
            "enabled": True,
            "currentHash": "sha256:" + str(n) * 64,
            "trustStatus": "trusted",
        }
        for n, command in enumerate(commands)
    ]
    methods: list[str] = []

    class Native:
        def __init__(self, home: Path) -> None:
            assert home == profile

        def call(self, method: str, params: dict) -> dict:
            methods.append(method)
            if method == "hooks/list":
                return {"data": [{"hooks": hooks}]}
            return {"plugin": {"summary": {"enabled": True}}}

        def close(self) -> None:
            pass

    monkeypatch.setattr(codex_runtime, "Runtime", Native)
    assert "trusted" in codex_runtime.verify(profile, ClientHost.LOCAL, install=True)
    assert "config/batchWrite" not in methods
    assert methods.count("hooks/list") == 1


def test_transport_batch_deduplicates_identical_probes_and_propagates_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.clients import install_clients

    home = tmp_path / "multi-profile"
    calls: list[str] = []

    async def probe(server: dict, root: Path, errors: object) -> None:
        calls.append(server["command"])

    monkeypatch.setattr(verification, "transport", probe)
    monkeypatch.setattr(verification.shutil, "which", lambda _: None)
    monkeypatch.setattr(codex_runtime, "verify", lambda *args, **kwargs: "Codex verified.")

    results = install_clients(
        [
            ("claude", home, ClientHost.LOCAL),
            ("cursor", home, ClientHost.LOCAL),
            ("antigravity", home, ClientHost.LOCAL),
            ("codex", home, ClientHost.LOCAL),
        ],
        keep_going=False,
    )
    assert len(results) == 4
    # claude/cursor/antigravity share one Python serve probe; codex uses its own node wrapper.
    assert calls.count(sys.executable) == 1
    assert calls.count("node") == 1

    calls.clear()

    async def failing_probe(server: dict, root: Path, errors: object) -> None:
        calls.append(server["command"])
        raise OSError("synthetic transport failure")

    monkeypatch.setattr(verification, "transport", failing_probe)
    failed = install_clients(
        [("claude", home, ClientHost.LOCAL), ("cursor", home, ClientHost.LOCAL)],
        keep_going=False,
    )
    assert all(isinstance(item, tuple) and item[0] == State.ACTION for item in failed)
    assert calls.count(sys.executable) == 1


@pytest.mark.live_mcp_transport
def test_real_mcp_transport_probe_succeeds_for_installed_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "live-transport-profile"
    monkeypatch.setattr(verification.shutil, "which", lambda _: None)
    install_client("claude", home, announce=False)
    state, detail = verification.inspect("claude", home, ClientHost.LOCAL, live=True, refresh=True)
    assert state == State.CONFIGURED and "TUM tools found" in detail
