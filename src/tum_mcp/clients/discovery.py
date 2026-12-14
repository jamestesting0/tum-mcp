"""Bounded, read-only discovery of client installations, separate from MCP config."""

import os
import shutil
from pathlib import Path
from typing import Final, assert_never

from tum_mcp.clients.hosts import ClientHost
from tum_mcp.clients.installs import ClientName
from tum_mcp.moodle.platforms import System, system

MAC_APPLICATIONS: Final = Path("/Applications")
LINUX_APPLICATIONS: Final = (
    Path("/usr/local/share/applications"),
    Path("/usr/share/applications"),
)
CLI_NAMES: Final = {"antigravity": "agy", "cursor": "cursor-agent"}


def _which(command: str, windows: bool) -> str | None:
    if windows:
        # WSL's which does not apply Windows PATHEXT.
        return shutil.which(f"{command}.exe") or shutil.which(f"{command}.cmd")
    return shutil.which(command)


def cli_executable(name: str, *, windows: bool = os.name == "nt") -> str | None:
    if executable := _which(CLI_NAMES.get(name, name), windows):
        return executable
    if name == "cursor" and (alias := _which("agent", windows)):
        target = Path(alias).resolve()
        names = {"cursor-agent.exe", "cursor-agent.cmd"} if windows else {"cursor-agent"}
        if target.name in names:
            return str(target)
    return None


def client_installed(name: ClientName, home: Path, host: ClientHost) -> bool:
    """Look for executable/app installation evidence without launching a client."""
    if name == "generic":
        return False
    windows = host == ClientHost.WINDOWS or system() == System.WINDOWS
    if cli_executable(name, windows=windows) or (name in CLI_NAMES and _which(name, windows)):
        return True
    if windows:
        local = home / "AppData/Local"
        candidates = [
            path
            for command in {name, CLI_NAMES.get(name, name)}
            for path in (
                home / ".local/bin" / f"{command}.exe",
                home / "AppData/Roaming/npm" / f"{command}.cmd",
                local / "Microsoft/WindowsApps" / f"{command}.exe",
            )
        ]
        if name == "antigravity":
            candidates.append(local / "agy/bin/agy.exe")
        match name:
            case "cursor" | "antigravity":
                title = name.title()
                roots = [local / "Programs", home.parent.parent / "Program Files"]
                if host == ClientHost.LOCAL:
                    roots.extend(
                        Path(value)
                        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)")
                        if (value := os.environ.get(key))
                    )
                candidates.extend(root / title / f"{title}.exe" for root in roots)
            case "codex" | "claude":
                pass
            case unreachable:
                assert_never(unreachable)
        return any(path.is_file() for path in candidates)
    if shutil.which(str(home / ".local/bin" / CLI_NAMES.get(name, name))):
        return True
    match system():
        case System.MACOS:
            # Claude Code is a CLI; the unrelated Claude desktop app is not evidence.
            return name != "claude" and any(
                (root / f"{name.title()}.app").is_dir()
                for root in (MAC_APPLICATIONS, home / "Applications")
            )
        case System.LINUX:
            return any(
                (root / f"{name}.desktop").is_file()
                for root in (
                    home / ".local/share/applications",
                    *LINUX_APPLICATIONS,
                )
            )
        case System.WINDOWS:
            return False  # Handled above, including Windows clients discovered from WSL.
        case unreachable:
            assert_never(unreachable)
