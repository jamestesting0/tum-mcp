"""Record the real `tum-mcp login` picker screens.

Usage: login_screens.py TUM_MCP_BIN PYTHON OUT_JSON HOME

Runs login in a pseudo-terminal with a throwaway HOME whose Lecture workflow is on (as after
the walkthrough's setup), ticks Moodle, confirms, and presses Esc at the browser list, which
cancels before any browser opens. No account or credential is involved.
"""

import fcntl
import json
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time
from collections.abc import Callable

import pyte

BINARY, PYTHON, OUT, HOME = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
COLUMNS, LINES = 88, 30
ESCAPE = "\x1b"

environment = dict(
    os.environ,
    HOME=HOME,
    TERM="xterm-256color",
    COLUMNS=str(COLUMNS),
    LINES=str(LINES),
)
_ = subprocess.run(  # noqa: S603 - the repo's own interpreter writes the Lecture record
    [
        PYTHON,
        "-c",
        "\n".join(
            (
                "from datetime import UTC, datetime",
                "from tum_mcp.extensions import LectureInstallation, config_path",
                "path = config_path() / 'lecture-extension.json'",
                "path.parent.mkdir(parents=True, exist_ok=True)",
                "record = LectureInstallation(",
                "    enabled=True, installed_at=datetime.now(UTC), package_version='walkthrough'",
                ")",
                "path.write_text(record.model_dump_json())",
            )
        ),
    ],
    env=environment,
    check=True,
)

screen = pyte.Screen(COLUMNS, LINES)
stream = pyte.ByteStream(screen)
pid, terminal = pty.fork()
if pid == 0:
    os.chdir(HOME)
    os.execve(BINARY, [BINARY, "login"], environment)  # noqa: S606 - the repo's own CLI
_ = fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", LINES, COLUMNS, 0, 0))
screens: dict[str, list[list[list[object]]]] = {}


def read_until(predicate: Callable[[str], bool], timeout: float, settle: float = 0.25) -> None:
    deadline = time.monotonic() + timeout
    matched_at: float | None = None
    while True:
        now = time.monotonic()
        target = min(deadline, matched_at + settle) if matched_at is not None else deadline
        remaining = target - now
        if remaining <= 0:
            return
        ready, _, _ = select.select([terminal], [], [], min(0.05, remaining))
        if ready:
            try:
                data = os.read(terminal, 65536)
            except OSError:
                return
            if not data:
                return
            stream.feed(data)
            if matched_at is not None:
                matched_at = time.monotonic()
        if matched_at is None and predicate("\n".join(screen.display)):
            matched_at = time.monotonic()


def record(name: str) -> None:
    screens[name] = [
        [[cell.data, cell.fg, cell.bold] for cell in (screen.buffer[y][x] for x in range(COLUMNS))]
        for y in range(LINES)
    ]


def press_until(
    keys: str,
    predicate: Callable[[str], bool],
    timeout: float,
    settle: float = 0.25,
) -> None:
    _ = os.write(terminal, keys.encode())
    read_until(predicate, timeout=timeout, settle=settle)


def has_browser_picker(text: str) -> bool:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if "Choose browser" in line:
            return any(" > " in row for row in lines[index + 1 :])
    return False


try:
    read_until(
        lambda text: "Choose services to sign in to" in text and "TUM-Live" in text,
        timeout=25.0,
    )
    record("services")
    press_until(" ", lambda text: "● " in text, timeout=5.0, settle=0.2)
    record("services-selected")
    press_until("\r", has_browser_picker, timeout=15.0)
    record("browser")
    press_until(ESCAPE, lambda text: "No browser was opened" in text, timeout=10.0)
    record("cancelled")
finally:
    os.close(terminal)
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass
with open(OUT, "w", encoding="utf-8") as handle:
    json.dump(screens, handle)
