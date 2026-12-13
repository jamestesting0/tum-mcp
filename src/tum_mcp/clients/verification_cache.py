"""Cache successful client probes without persisting configuration or credentials."""

import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Final, Literal

from pydantic import Field, ValidationError

from tum_mcp import __version__
from tum_mcp.clients import hook_config
from tum_mcp.clients.config import client_config_path
from tum_mcp.clients.installs import Installation, receipt_path
from tum_mcp.commands.ui import State
from tum_mcp.moodle.config import private_write
from tum_mcp.settings import Frozen, config_path

MAX_AGE: Final = 24 * 60 * 60
# Set per agent session or tool call; they do not change how a client loads TUM MCP.
SESSION_VARIABLES: Final = frozenset(
    {
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_CODE_CHILD_SESSION",
        "CLAUDE_CODE_SESSION_ATTENDED",
        "CLAUDE_EFFORT",
        "CLAUDE_PID",
        "CODEX_SESSION_ID",
        "CODEX_THREAD_ID",
        "CODEX_TOOL_CALL_ID",
    }
)


class Result(Frozen):
    fingerprint: str
    checked_at: float = Field(allow_inf_nan=False)
    state: Literal[State.READY, State.CONFIGURED]
    detail: str


def path_for(receipt: Installation) -> Path:
    return (
        config_path()
        / "client-verification"
        / receipt_path(receipt.client, receipt.host, receipt.home).name
    )


def _claude_config_fingerprint(raw: bytes, home: Path) -> bytes:
    """Hash only MCP-relevant keys in ~/.claude.json so session telemetry does not bust caches."""
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        return raw
    if not isinstance(data, dict):
        return raw
    projected: dict[str, object] = {
        key: value for key, value in data.items() if "mcp" in key.lower()
    }
    projects = data.get("projects")
    if isinstance(projects, dict):
        entry = projects.get(str(home))
        if isinstance(entry, dict):
            project_mcp = {key: value for key, value in entry.items() if "mcp" in key.lower()}
            if project_mcp:
                projected["__home_project_mcp__"] = project_mcp
        elif entry is not None:
            return raw
    return json.dumps(projected, sort_keys=True, separators=(",", ":")).encode()


def fingerprint(receipt: Installation) -> str:
    home, name = receipt.home, receipt.client
    digest = hashlib.sha256(receipt.model_dump_json().encode())
    digest.update(__version__.encode())
    environment = {
        key: value
        for key, value in os.environ.items()
        if (
            key.upper().startswith(
                ("TUM_", "CODEX_", "CLAUDE_", "CURSOR_", "GEMINI_", "ANTIGRAVITY_", "PYTHON")
            )
            or key.upper()
            in {"PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"}
        )
        and key.upper() not in SESSION_VARIABLES
        and not key.upper().startswith("CLAUDE_CODE_MESSAGING_")
    }
    digest.update(json.dumps(environment, sort_keys=True).encode())
    config_file = client_config_path(name, home, host=receipt.host)
    claude_config = config_file if name == "claude" else None
    paths = {config_file, home / hook_config.PATHS[name]}
    if name == "codex":
        paths.update({home / ".codex/config.toml", home / ".agents/plugins/marketplace.json"})
        paths.update((home / ".codex/config.d").glob("*.toml"))
    if name == "cursor":
        paths.add(home / ".cursor/cli-config.json")
    for path in sorted(paths):
        digest.update(str(path).encode())
        if not path.is_file():
            digest.update(b"missing")
        else:
            raw = path.read_bytes()
            digest.update(_claude_config_fingerprint(raw, home) if path == claude_config else raw)
    executables = {sys.executable, str(receipt.server["command"])}
    native = {"codex": "codex", "claude": "claude", "cursor": "cursor-agent"}.get(name)
    if native:
        executables.add(native)
    for command in sorted(executables):
        resolved = shutil.which(command)
        digest.update(str((command, resolved)).encode())
        if resolved:
            target = Path(resolved).resolve()
            for path in (
                target,
                target.parent / "package.json",
                target.parent.parent / "package.json",
            ):
                if path.is_file():
                    stat = path.stat()
                    digest.update(
                        str((path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)).encode()
                    )
    return digest.hexdigest()


def load(path: Path, identity: str) -> tuple[State, str] | None:
    try:
        result = Result.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        return None
    age = time.time() - result.checked_at
    if result.fingerprint != identity or not 0 <= age < MAX_AGE:
        return None
    return (
        result.state,
        result.detail + f" Cached client check ({int(age // 3600)}h ago; valid for 24h).",
    )


def save(path: Path, identity: str, state: State, detail: str) -> None:
    if state in {State.READY, State.CONFIGURED}:
        result = Result(fingerprint=identity, checked_at=time.time(), state=state, detail=detail)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        private_write(path, result.model_dump_json().encode())
