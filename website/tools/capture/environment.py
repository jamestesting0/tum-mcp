"""Only pass the terminal and executable search path through to capture children."""

import os
from pathlib import Path


def capture_environment(home: str, columns: int, lines: int) -> dict[str, str]:
    root = Path(home).resolve(strict=True)
    env = {
        "HOME": str(root),
        "PATH": os.pathsep.join((str(root / "bin"), os.environ["PATH"])),
        "TERM": "xterm-256color",
        "COLUMNS": str(columns),
        "LINES": str(lines),
        "PYTHONUTF8": "1",
    }
    for key, name in {
        "TUM_MCP_DATA_DIR": "data",
        "TUM_MCP_CONFIG_DIR": "config",
        "CODEX_HOME": ".codex",
        "CLAUDE_CONFIG_DIR": ".claude",
        "XDG_CONFIG_HOME": ".config",
        "XDG_DATA_HOME": ".local/share",
        "XDG_CACHE_HOME": ".cache",
        "TMPDIR": "tmp",
    }.items():
        target = root / name
        if target.resolve() != target:
            raise ValueError(f"Redirected capture directory for {key}")
        env[key] = str(target)
    (root / "tmp").mkdir(exist_ok=True)
    return env
