"""Codex app-server over JSON-RPC: setup verification and the course app's Ask agent."""

import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from tum_mcp.clients.hosts import ClientHost
from tum_mcp.clients.installs import load_receipt, read_owned_file
from tum_mcp.errors import CampusError, Code
from tum_mcp.services import close_process


class CodexCLIUnavailable(CampusError):
    """The CLI is absent, so native loading cannot be checked."""


class Runtime:
    """One app-server. Responses answer `call`; with a listener, notifications and server
    requests go to it as they arrive (from the reader thread)."""

    def __init__(
        self,
        home: Path,
        *,
        codex_home: Path | None = None,
        cwd: Path | None = None,
        listener: Callable[[dict], None] | None = None,
        timeout: float = 15,
    ) -> None:
        executable = shutil.which("codex")
        if executable is None:
            raise CodexCLIUnavailable(
                Code.ACTION_REQUIRED,
                "Codex CLI is unavailable; automatic registration verification could not run. "
                "In Codex, enable TUM MCP in Plugins and inspect Settings > Hooks "
                "(or /hooks in the CLI) to review only the TUM course guard. "
                "Run tum-mcp doctor when the CLI is available; native loading remains unverified.",
            )
        self.listener, self.timeout = listener, timeout
        self.lock = threading.Lock()
        self.process = subprocess.Popen(  # noqa: S603
            [executable, "app-server", "--stdio", "-c", "mcp_servers={}"],
            cwd=cwd or home,
            env={**os.environ, "CODEX_HOME": str(codex_home or home / ".codex")},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        )
        self.messages: queue.Queue = queue.Queue()
        self.sequence = 0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        try:
            if self.process.stdout is None:
                return
            for line in self.process.stdout:
                message = json.loads(line)
                if self.listener is not None and "method" in message:
                    self.listener(message)
                else:
                    self.messages.put(message)
        except (ValueError, OSError):
            pass
        finally:
            self.messages.put(None)

    def _write_locked(self, message: dict) -> None:
        if self.process.stdin is None:
            raise OSError("Codex stdin is closed.")
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def send(self, message: dict) -> None:
        with self.lock:
            self._write_locked(message)

    def call(self, method: str, params: dict) -> dict:
        with self.lock:
            self.sequence += 1
            request_id = self.sequence
            self._write_locked({"id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                message = self.messages.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise CampusError(
                    Code.ACTION_REQUIRED, "Codex registration verification timed out."
                ) from None
            if message is None:
                raise CampusError(
                    Code.ACTION_REQUIRED, "Codex registration verification stopped unexpectedly."
                )
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise CampusError(
                    Code.ACTION_REQUIRED,
                    "Codex rejected registration verification; inspect /hooks in Codex.",
                )
            return message["result"]

    def close(self) -> None:
        close_process(self.process, reader=self.reader)


def verify(home: Path, host: ClientHost, *, install: bool = False) -> str:
    """Only explicit setup may activate this plugin or trust its owned hook definitions."""
    if host != ClientHost.LOCAL:
        raise CampusError(
            Code.ACTION_REQUIRED,
            "Run doctor in the Windows host to verify Codex; WSL file inspection is static only.",
        )
    receipt = load_receipt("codex", host, home)
    if receipt is None or not receipt.hooks:
        raise CampusError(
            Code.ACTION_REQUIRED, "Rerun tum-mcp setup --client codex to register the course guard."
        )
    config = home / ".codex/config.toml"
    read_owned_file(config, home)
    expected = {
        entry["hooks"][0]["command"] for entries in receipt.hooks.values() for entry in entries
    }
    runtime = Runtime(home)
    try:
        runtime.call(
            "initialize",
            {
                "clientInfo": {"name": "tum-mcp-setup", "version": "1"},
                "capabilities": {"experimentalApi": True, "explicitGatewayOauth": True},
            },
        )
        configuration = runtime.call("config/read", {"includeLayers": False})
        features = configuration.get("config", {}).get("features") or {}
        if features.get("hooks") is False or features.get("codex_hooks") is False:
            raise CampusError(
                Code.ACTION_REQUIRED, "Codex hooks are disabled; setup preserves host policy."
            )
        if install:
            runtime.call(
                "plugin/install",
                {
                    "marketplacePath": str(home / ".agents/plugins/marketplace.json"),
                    "pluginName": "tum-mcp",
                },
            )
        details = runtime.call(
            "plugin/read",
            {
                "marketplacePath": str(home / ".agents/plugins/marketplace.json"),
                "pluginName": "tum-mcp",
            },
        )
        if not details["plugin"]["summary"]["enabled"]:
            raise CampusError(
                Code.ACTION_REQUIRED, "The TUM plugin is disabled in Codex; enable it in Plugins."
            )

        def listing() -> list[dict]:
            result = runtime.call("hooks/list", {"cwds": [str(home)]})
            return [
                h
                for entry in result["data"]
                for h in entry["hooks"]
                if h.get("source") == "user"
                and Path(h["sourcePath"]) == home / ".codex/hooks.json"
                and h.get("command") in expected
            ]

        hooks = listing()
        if len(hooks) != len(expected) or any(not h["enabled"] for h in hooks):
            raise CampusError(
                Code.ACTION_REQUIRED,
                "Codex did not load all enabled TUM hooks; inspect /hooks and host policy. "
                "Setup preserves disabled hooks.",
            )
        if install:
            if any(not re.fullmatch(r"sha256:[0-9a-f]{64}", h["currentHash"]) for h in hooks):
                raise CampusError(
                    Code.ACTION_REQUIRED,
                    "Codex returned an unsupported hook identity; review the TUM hooks in /hooks.",
                )
            if any(h["trustStatus"] != "trusted" for h in hooks):
                runtime.call(
                    "config/batchWrite",
                    {
                        "edits": [
                            {
                                "keyPath": "hooks.state",
                                "value": {
                                    h["key"]: {"trusted_hash": h["currentHash"]} for h in hooks
                                },
                                "mergeStrategy": "upsert",
                            }
                        ],
                        "reloadUserConfig": True,
                    },
                )
                hooks = listing()
        if any(h["trustStatus"] != "trusted" for h in hooks):
            raise CampusError(
                Code.ACTION_REQUIRED,
                "TUM hooks need trust in this Codex version; "
                "review the TUM entries in /hooks, then rerun doctor.",
            )
        return "Codex loaded the TUM plugin and all three enabled, trusted course hooks."
    except (KeyError, TypeError, AttributeError):
        raise CampusError(
            Code.ACTION_REQUIRED,
            "This Codex runtime has an unsupported registration response; "
            "review the TUM hooks in /hooks, then rerun doctor.",
        ) from None
    finally:
        runtime.close()
