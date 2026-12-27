"""Check owned registrations without model requests, sign-in or campus reads."""

import asyncio
import contextvars
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TextIO

from tum_mcp.clients import hook_config
from tum_mcp.clients.config import client_config_path, read_client_config
from tum_mcp.clients.discovery import cli_executable
from tum_mcp.clients.hosts import ClientHost
from tum_mcp.clients.installs import Installation, load_receipt, read_owned_file
from tum_mcp.commands.ui import State
from tum_mcp.errors import CampusError, Code

type _TransportKey = tuple[str, tuple[str, ...], tuple[tuple[str, str], ...]]


class _TransportFlight:
    __slots__ = ("done", "error")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.error: BaseException | None = None


class _TransportBatch:
    """Single-flight deduplication of identical resolved transport probes within one batch."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._flights: dict[_TransportKey, _TransportFlight] = {}

    def run(self, key: _TransportKey, probe: Callable[[], None]) -> None:
        with self._lock:
            flight = self._flights.get(key)
            if flight is None:
                flight = _TransportFlight()
                self._flights[key] = flight
                leader = True
            else:
                leader = False
        if leader:
            try:
                probe()
            except BaseException as error:
                flight.error = error
                raise
            finally:
                flight.done.set()
        else:
            flight.done.wait()
            if flight.error is not None:
                raise flight.error


_ACTIVE_TRANSPORT_BATCH: contextvars.ContextVar[_TransportBatch | None] = contextvars.ContextVar(
    "tum_mcp_transport_batch", default=None
)


@contextmanager
def transport_batch() -> Generator[None]:
    """Share identical MCP transport probes across clients verified together in one batch."""
    token = _ACTIVE_TRANSPORT_BATCH.set(_TransportBatch())
    try:
        yield
    finally:
        _ACTIVE_TRANSPORT_BATCH.reset(token)


def _transport_key(server: object, root: Path) -> _TransportKey | None:
    if not isinstance(server, dict) or not isinstance(server.get("command"), str):
        return None
    raw_args = server.get("args", [])
    raw_env = server.get("env", {})
    if not isinstance(raw_args, list) or not isinstance(raw_env, dict):
        return None
    resolved_args = tuple(str(value).replace("${PLUGIN_ROOT}", str(root)) for value in raw_args)
    resolved_env = tuple(sorted((str(key), str(value)) for key, value in raw_env.items()))
    return server["command"], resolved_args, resolved_env


async def transport(server: dict, root: Path, errors: TextIO) -> None:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    arguments = [
        str(value).replace("${PLUGIN_ROOT}", str(root)) for value in server.get("args", [])
    ]
    params = StdioServerParameters(
        command=server["command"],
        args=arguments,
        env={**os.environ, **server.get("env", {})},
    )
    async with asyncio.timeout(20):
        async with stdio_client(params, errlog=errors) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                tools = await client.list_tools()
                if "moodle_list_courses" not in {tool.name for tool in tools.tools}:
                    raise CampusError(
                        Code.INVALID_RESPONSE,
                        "The registered server is missing the TUM tool catalog.",
                    )


def inspect(
    name: str,
    home: Path,
    host: ClientHost,
    *,
    live: bool,
    refresh: bool = False,
    codex_verified: str | None = None,
) -> tuple[State, str]:
    """codex_verified is setup's own Codex verification, reused instead of a second run."""
    receipt = load_receipt(name, host, home)
    if receipt is None:
        return (
            State.ACTION,
            "Registration has no ownership receipt; rerun tum-mcp setup before live verification.",
        )
    configured = read_client_config(client_config_path(name, home, host=host)).mcpServers.get("tum")
    if configured != receipt.server:
        return (
            State.ACTION,
            "The MCP registration differs from its receipt; "
            "preserve and review it before live verification.",
        )
    checked_dirs: set[Path] = set()
    for relative, digest in receipt.files.items():
        value = read_owned_file(home / relative, home, checked_dirs=checked_dirs)
        if value is None or hashlib.sha256(value).hexdigest() != digest:
            return (
                State.ACTION,
                "An installed TUM file changed or is missing; review it before rerunning setup.",
            )
    if name not in hook_config.PATHS:
        return (
            State.CONFIGURED,
            "Generic configuration saved; no native client lifecycle is available.",
        )
    if not receipt.hooks:
        return State.ACTION, "Course completion hooks are missing; rerun tum-mcp setup."
    hook_config.writes(name, home, receipt.hooks, receipt.hooks)
    settings = json.loads((home / hook_config.PATHS[name]).read_bytes())
    if name == "claude" and settings.get("disableAllHooks") is True:
        return (
            State.ACTION,
            "Claude hooks are explicitly disabled; setup preserves that preference.",
        )
    if not live:
        return (
            State.CONFIGURED,
            "Registration and hooks match; not checked live.",
        )
    if host != ClientHost.LOCAL:
        return (
            State.CONFIGURED,
            "Registration and hooks match; run tum-mcp doctor on Windows to check it live.",
        )
    from tum_mcp.clients import verification_cache

    path = verification_cache.path_for(receipt)
    identity = verification_cache.fingerprint(receipt)
    if not refresh and (cached := verification_cache.load(path, identity)) is not None:
        return cached
    path.unlink(missing_ok=True)
    state, detail = _inspect_live(name, home, host, receipt, codex_verified)
    verification_cache.save(path, identity, state, detail)
    return state, detail


def _native_check(
    name: str, home: Path, host: ClientHost, codex_verified: str | None
) -> tuple[State, str]:
    """Ask the app itself whether it loads TUM; read-only, so it may run beside the transport."""
    if name == "codex":
        from tum_mcp.clients.codex_runtime import CodexCLIUnavailable, verify
        from tum_mcp.clients.rendering import codex_cache_note

        if note := codex_cache_note(home):
            return State.ACTION, note
        try:
            return State.READY, (codex_verified or verify(home, host)) + " TUM tools found."
        except CodexCLIUnavailable as error:
            return State.CONFIGURED, "TUM tools found. " + error.message
    if name == "claude":
        executable = shutil.which("claude")
        command = [executable, "mcp", "get", "tum"] if executable else None
    elif name == "cursor":
        executable = cli_executable("cursor")
        command = [executable, "mcp", "list-tools", "tum"] if executable else None
    elif name == "antigravity" and cli_executable(name):
        return (
            State.CONFIGURED,
            "TUM tools found. Loading inside Antigravity was not checked. "
            "Open /mcp in Antigravity to check the tum server.",
        )
    else:
        command = None
    if command is None:
        return (
            State.CONFIGURED,
            "TUM tools found; loading inside the app was not checked because its CLI "
            "was not found on PATH.",
        )
    env = {**os.environ, "HOME": str(home)}
    if name == "cursor":
        # Read-only MCP tool inspection needs no sign-in; keeping credentials off the OS
        # keychain avoids macOS "Keychain Not Found" dialogs for isolated/non-default homes.
        env["AGENT_CLI_CREDENTIAL_STORE"] = "memory"
    workspace = TemporaryDirectory() if name == "cursor" else nullcontext(home)
    with workspace as cwd:
        result = subprocess.run(  # noqa: S603
            command,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
    connected = (
        re.search(r"\bconnected\b", result.stdout, re.IGNORECASE) is not None
        and re.search(r"\bnot\s+connected\b", result.stdout, re.IGNORECASE) is None
        if name == "claude"
        else "moodle_list_courses" in result.stdout
    )
    if result.returncode or not connected:
        return (
            State.ACTION,
            "MCP transport passed, but native client registration was not confirmed; "
            "inspect its TUM server and workspace permissions.",
        )
    return State.READY, (
        "Loaded by the app with its TUM tools and course hooks; "
        "the app's workspace trust settings still apply."
    )


def _inspect_live(
    name: str, home: Path, host: ClientHost, receipt: Installation, codex_verified: str | None
) -> tuple[State, str]:
    root = home / ".codex/plugins/local/tum-mcp"
    batch = _ACTIVE_TRANSPORT_BATCH.get()
    key = _transport_key(receipt.server, root) if batch is not None else None

    def probe() -> None:
        with open(os.devnull, "w", encoding="utf-8", errors="replace") as errors:
            asyncio.run(transport(receipt.server, root, errors))

    # The app's own check takes about as long as the transport check, so both run at once.
    # Leaving the pool waits for it, so its child process never outlives this check, and a
    # failed transport still decides the result.
    with ThreadPoolExecutor(max_workers=1) as pool:
        native = pool.submit(_native_check, name, home, host, codex_verified)
        try:
            if batch is not None and key is not None:
                batch.run(key, probe)
            else:
                probe()
        except (OSError, TimeoutError, ExceptionGroup, RuntimeError, ValueError):
            return (
                State.ACTION,
                "The registered MCP transport failed initialization or tool discovery; "
                "rerun setup.",
            )
        return native.result()


type Activation = str | tuple[State, str] | None


def setup_activation(name: str, home: Path, host: ClientHost) -> Activation:
    """Explicit installation authorizes only this owned registration and its guard.

    Setup's only writing check: Codex installs the plugin and trusts the owned hooks. Returns
    Codex's verification, the final result when it fails, or None for other clients.
    """
    if name != "codex":
        return None
    from tum_mcp.clients.codex_runtime import CodexCLIUnavailable, verify

    try:
        return verify(home, host, install=True)
    except CodexCLIUnavailable:
        # Continue through the read-only registration and transport checks.
        return None
    except (CampusError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        return _setup_failure(error)


def setup_check(
    name: str, home: Path, host: ClientHost, activation: Activation = None
) -> tuple[State, str]:
    """Setup's read-only live check, reusing the activation's Codex verification."""
    if isinstance(activation, tuple):
        return activation
    try:
        return inspect(name, home, host, live=True, refresh=True, codex_verified=activation)
    except (CampusError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        return _setup_failure(error)


def _setup_failure(error: Exception) -> tuple[State, str]:
    if isinstance(error, CampusError):
        return (
            State.ACTION,
            f"Registration saved; live verification needs attention: {error.message}",
        )
    return (
        State.ACTION,
        "Registration saved; live client verification could not finish. Run tum-mcp doctor.",
    )
