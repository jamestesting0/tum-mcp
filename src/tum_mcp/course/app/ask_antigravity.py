import json
import os
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from tum_mcp import __version__
from tum_mcp.clients.discovery import cli_executable
from tum_mcp.course.app import ask_edits, ask_runtime
from tum_mcp.course.project.store import Write, apply, confined
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write
from tum_mcp.services import close_process

INSTALL = "Install or update the Antigravity CLI and check that agy acp --help works."
type Changes = dict[str, tuple[bytes | None, bytes | None]]


def _connected() -> Path:
    return ask_runtime.agent_dir() / "antigravity" / "connected"


_FILE_STORAGE_FLAG = "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"


def _environment(home: Path) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper()
        in {
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "TEMP",
            "TMP",
            "TMPDIR",
            "LANG",
            "LC_ALL",
            "DISPLAY",
            "WAYLAND_DISPLAY",
            "XDG_RUNTIME_DIR",
            "DBUS_SESSION_BUS_ADDRESS",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
        }
    }
    # agy retries macOS Keychain on every ACP launch, even when it already
    # fell back to its own private file. Only reuse that existing mode.
    if sys.platform == "darwin":
        saved = home / ".gemini" / "antigravity-acp" / "antigravity-oauth-token"
        with suppress(OSError):
            if (
                saved.is_file()
                and not any(
                    p.is_symlink() for p in (saved, saved.parent, saved.parent.parent, home)
                )
                and home.stat().st_uid == os.getuid()
                and saved.stat().st_uid == os.getuid()
                and not (saved.stat().st_mode & 0o077)
                and not (home.stat().st_mode & 0o077)
            ):
                env[_FILE_STORAGE_FLAG] = "true"
    return {
        **env,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "GEMINI_HOME": str(home / ".gemini"),
        "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
    }


class Client:
    def __init__(self, process: subprocess.Popen[str]) -> None:
        self.process = process
        self.sequence = 0

    def send(self, message: dict) -> None:
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.process.stdin.flush()

    def stop(self) -> None:
        with suppress(OSError, ValueError, RuntimeError):
            self.process.kill()
        if self.process.stdin is not None:
            with suppress(OSError, ValueError, RuntimeError):
                self.process.stdin.close()

    def exchange(self, method: str, params: dict, timeout: int) -> Iterator[dict]:
        self.sequence += 1
        timer = threading.Timer(timeout, self.stop)
        timer.start()
        try:
            self.send({"id": self.sequence, "method": method, "params": params})
            for line in self.process.stdout:
                if not line.lstrip().startswith("{"):
                    continue
                message = json.loads(line)
                if "method" in message:
                    if "id" in message:
                        if message["method"] == "session/request_permission":
                            reply = {"result": {"outcome": {"outcome": "cancelled"}}}
                        else:
                            reply = {"error": {"code": -32601, "message": "Unsupported method"}}
                        self.send({"id": message["id"], **reply})
                    elif message["method"] == "session/update" and method == "session/prompt":
                        yield message
                    continue
                if message.get("id") != self.sequence:
                    continue
                if "error" in message:
                    if message["error"].get("code") == -32000:
                        raise CampusError(
                            Code.AUTH_REQUIRED, "Reconnect Antigravity in the course app."
                        )
                    raise CampusError(Code.ACTION_REQUIRED, f"Antigravity could not run {method}.")
                yield message
                return
            raise CampusError(Code.ACTION_REQUIRED, f"Antigravity stopped during {method}.")
        finally:
            timer.cancel()

    def call(self, method: str, params: dict, timeout: int = 20) -> dict:
        for message in self.exchange(method, params, timeout):
            if "result" in message:
                return message["result"]
        raise CampusError(Code.INVALID_RESPONSE, "Missing Antigravity response.")


@contextmanager
def _client(workspace: Path) -> Iterator[Client]:
    executable = cli_executable("antigravity")
    if not executable:
        raise CampusError(Code.ACTION_REQUIRED, INSTALL)
    home = ask_runtime.home("antigravity")
    profile = home / ".gemini" / "antigravity-acp"
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    settings = {
        "auth": {"type": "oauth-personal"},
        "agentMode": "accept-edits",
        "permissions": {
            "allow": [f"read_file({home / 'skills'})"],
            "deny": ["command(*)", "unsandboxed(*)", "mcp(*)", "read_url(*)", "execute_url(*)"],
        },
    }
    private_write(profile / "settings.json", json.dumps(settings).encode())
    command = [
        executable,
        "acp",
        "--gemini-dir",
        str(profile.parent),
        "--app-data-dir",
        profile.name,
        "--sandbox",
        "--disable-telemetry",
    ]
    try:
        process = subprocess.Popen(  # noqa: S603
            command,
            env=_environment(home),
            cwd=workspace,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        )
    except OSError as error:
        raise CampusError(Code.ACTION_REQUIRED, INSTALL) from error
    client = Client(process)
    try:
        try:
            client.call(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {},
                    "clientInfo": {"name": "tum-mcp", "version": __version__},
                },
                timeout=8,
            )
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise CampusError(Code.ACTION_REQUIRED, INSTALL) from error
        yield client
    finally:
        close_process(process)


def _choices(option: dict) -> list[dict]:
    return [item for group in option.get("options", []) for item in group.get("options", [group])]


def _thinking(config: list[dict]) -> dict:
    return next((entry for entry in config if entry.get("category") == "thought_level"), {})


def _models(config: list[dict]) -> list[dict]:
    model = next((entry for entry in config if entry["id"] == "model"), {})
    thinking = _thinking(config)
    efforts = [choice["value"] for choice in _choices(thinking)]
    return [
        {
            "id": item["value"],
            "label": item["name"],
            "description": item.get("description", ""),
            "default": item["value"] == model.get("currentValue"),
            "efforts": efforts,
            "effort": thinking.get("currentValue", ""),
        }
        for item in _choices(model)
    ]


class Account:
    def __init__(self) -> None:
        self.models: list[dict] = []

    def _check(self, *, login: bool) -> None:
        with tempfile.TemporaryDirectory() as folder, _client(Path(folder)) as client:
            if login:
                client.call("authenticate", {"methodId": "oauth-personal"}, timeout=180)
            if self.models and not login:
                client.call("session/list", {}, timeout=8)
            else:
                result = client.call("session/new", {"cwd": folder, "mcpServers": []})
                self.models = _models(result.get("configOptions", []))

    def status(self) -> dict:
        installed = bool(cli_executable("antigravity"))
        if installed and _connected().exists():
            try:
                self._check(login=False)
            except CampusError:
                self.models = []
            else:
                return {"installed": True, "connected": True}
        return {"installed": installed, "connected": False}

    def connect(self) -> None:
        self._check(login=True)
        private_write(_connected(), b"")

    def disconnect(self) -> None:
        _connected().unlink(missing_ok=True)
        self.models = []


class Turn:
    def __init__(
        self,
        root: Path,
        before: ask_edits.Snapshot,
        changes: Changes,
        session: str,
        prompt: str,
        model: str,
        effort: str,
    ) -> None:
        self.root, self.before, self.session = root, before, session
        self.prompt, self.model, self.effort = prompt, model, effort
        self.stopping = False
        self.client: Client | None = None
        self.changes = changes.copy()
        self.writes: list[Write] = []

    def interrupt(self) -> None:
        self.stopping = True
        if self.client and self.client.process.poll() is None:
            self.client.stop()

    def commit(self) -> Changes:
        if self.stopping or not _connected().exists():
            raise CampusError(Code.ACTION_REQUIRED, "Stopped.")
        apply(self.root, tuple(self.writes))
        for write in self.writes:
            original = self.before.authored[write.relative]
            if original == write.after:
                self.changes.pop(write.relative, None)
            else:
                self.changes[write.relative] = (original, write.after)
        return self.changes

    def _start(self, client: Client, workspace: Path) -> None:
        params = {"cwd": str(workspace), "mcpServers": []}
        if self.session:
            result = client.call("session/resume", {**params, "sessionId": self.session})
        else:
            result = client.call("session/new", params)
            self.session = result["sessionId"]
        modes = result.get("modes") or {}
        if modes.get("currentModeId") != "auto_edit" and any(
            mode["id"] == "auto_edit" for mode in modes.get("availableModes", [])
        ):
            client.call("session/set_mode", {"sessionId": self.session, "modeId": "auto_edit"})
        config = result.get("configOptions", [])
        model = next((entry for entry in config if entry["id"] == "model"), {})
        if self.model and self.model != model.get("currentValue"):
            result = client.call(
                "session/set_config_option",
                {
                    "sessionId": self.session,
                    "configId": "model",
                    "value": self.model,
                },
            )
            config = result["configOptions"]
        thinking = _thinking(config)
        if self.effort and self.effort in [item["value"] for item in _choices(thinking)]:
            client.call(
                "session/set_config_option",
                {
                    "sessionId": self.session,
                    "configId": thinking["id"],
                    "value": self.effort,
                },
            )

    def _answer(self, client: Client, workspace: Path) -> Iterator[dict]:
        instructions = ask_runtime.instructions("antigravity")
        prompt = (
            f"<ask-agent-instructions>\n{instructions}\n"
            f"Work in the current copy at {workspace}. Only existing authored JSON files are "
            "available. Use file tools, not shell commands. If a source is missing, say so.\n"
            f"</ask-agent-instructions>\n\n{self.prompt}"
        )
        params = {"sessionId": self.session, "prompt": [{"type": "text", "text": prompt}]}
        answer = ""
        for message in client.exchange("session/prompt", params, timeout=600):
            if "result" in message:
                if message["result"].get("stopReason") != "end_turn":
                    raise CampusError(Code.ACTION_REQUIRED, "Antigravity did not finish its turn.")
                break
            if message["params"]["sessionId"] != self.session:
                continue
            update = message["params"]["update"]
            kind = update["sessionUpdate"]
            if kind == "agent_message_chunk" and update["content"]["type"] == "text":
                text = update["content"]["text"]
                answer += text
                yield {"type": "note", "text": text}
            elif kind == "agent_thought_chunk":
                yield {"type": "thinking", "text": ""}
            elif kind == "tool_call":
                answer = ""
                yield {"type": "status", "text": update.get("title") or "Working"}
        yield {"type": "final", "text": answer.strip()}

    def events(self) -> Iterator[dict]:
        if not _connected().exists():
            yield {"type": "error", "text": "Reconnect Antigravity in Add account."}
            return
        try:
            with tempfile.TemporaryDirectory() as folder:
                workspace = Path(folder).resolve()
                files = {k: v for k, v in self.before.authored.items() if k.endswith(".json")}
                for name, (_, after) in self.changes.items():
                    if after is not None:
                        files[name] = after
                for name, body in files.items():
                    path = confined(workspace, name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(body)
                with _client(workspace) as client:
                    self.client = client
                    if not self.stopping:
                        self._start(client, workspace)
                        yield from self._answer(client, workspace)
                if not self.stopping:
                    for name, body in files.items():
                        path = confined(workspace, name)
                        if path.is_file() and (after := path.read_bytes()) != body:
                            self.writes.append(Write(name, body, after))
                    return
        except CampusError as error:
            if not self.stopping:
                yield {"type": "error", "text": error.message}
                return
        yield {"type": "error", "text": "Stopped."}
