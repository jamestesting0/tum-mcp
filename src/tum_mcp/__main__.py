"""CLI entry point with fast paths for version, stdio serve and canonical agent hooks."""

from __future__ import annotations

import logging
import os
import sys
from typing import Literal

from tum_mcp.services import run_cli

type _HookHost = Literal["codex", "claude", "cursor", "antigravity"]


def _parse_hook_args(argv: list[str]) -> tuple[_HookHost, str | None] | None:
    if len(argv) < 3 or argv[:3] != ["study", "task", "hook"]:
        return None
    rest = argv[3:]
    host: _HookHost = "codex"
    event: str | None = None
    seen_host = False
    seen_event = False
    index = 0
    while index < len(rest):
        if index + 1 >= len(rest):
            return None
        flag, value = rest[index], rest[index + 1]
        if flag == "--host" and not seen_host:
            if value == "codex":
                host = "codex"
            elif value == "claude":
                host = "claude"
            elif value == "cursor":
                host = "cursor"
            elif value == "antigravity":
                host = "antigravity"
            else:
                return None
            seen_host = True
        elif flag == "--event" and not seen_event and not value.startswith("-"):
            event = value
            seen_event = True
        else:
            return None
        index += 2
    return host, event


def _run_version() -> None:
    from tum_mcp import __version__

    print(__version__)


def _run_serve() -> None:
    os.environ["TUM_MOODLE_SESSION_STORAGE"] = "file"
    from tum_mcp.server import server

    logging.getLogger("httpx2").setLevel(logging.WARNING)
    from tum_mcp.runtime_leases import runtime_lease

    with runtime_lease():
        server.run()


def _run_hook(host: _HookHost, event: str | None) -> None:
    import json

    from tum_mcp.course.workflow.hooks import handle

    print(json.dumps(handle(host, json.load(sys.stdin), event)))


def _dispatch(argv: list[str]) -> None:
    if argv in (["version"], ["--version"]):
        run_cli(_run_version)
        return
    if argv == ["serve"]:
        run_cli(_run_serve)
        return
    if (parsed := _parse_hook_args(argv)) is not None:
        host, event = parsed
        run_cli(lambda: _run_hook(host, event))
        return
    from tum_mcp.cli import main

    main()


if __name__ == "__main__":
    _dispatch(sys.argv[1:])
