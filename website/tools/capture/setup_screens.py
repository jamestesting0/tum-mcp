"""Record the real `tum-mcp setup` screens for one coding app.

Usage: setup_screens.py TUM_MCP_BIN OUT_JSON ROW HOME

Runs setup in a pseudo-terminal with a throwaway HOME, picks the app on row ROW, then
selects every optional workflow and cancels before anything is installed.
"""

import fcntl
import json
import os
import pty
import select
import struct
import sys
import termios
import time
from collections.abc import Callable

import pyte

BINARY, OUT, ROW, HOME = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
COLUMNS, LINES = 88, 30
DOWN, ESCAPE = "\x1b[B", "\x1b"

screen = pyte.Screen(COLUMNS, LINES)
stream = pyte.ByteStream(screen)
environment = dict(
    os.environ,
    HOME=HOME,
    PATH=os.path.join(HOME, "bin") + os.pathsep + os.environ["PATH"],
    TERM="xterm-256color",
    COLUMNS=str(COLUMNS),
    LINES=str(LINES),
)
pid, terminal = pty.fork()
if pid == 0:
    os.chdir(HOME)
    os.execve(BINARY, [BINARY, "setup"], environment)  # noqa: S606 - the repo's own CLI
_ = fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", LINES, COLUMNS, 0, 0))
screens: dict[str, list[list[list[object]]]] = {}


def read_for(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        ready, _, _ = select.select([terminal], [], [], min(0.05, remaining))
        if not ready:
            continue
        try:
            data = os.read(terminal, 65536)
        except OSError:
            return
        if not data:
            return
        stream.feed(data)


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


def press(keys: str, seconds: float = 0.25) -> None:
    _ = os.write(terminal, keys.encode())
    read_for(seconds)


def press_until(
    keys: str,
    predicate: Callable[[str], bool],
    timeout: float,
    settle: float = 0.25,
) -> None:
    _ = os.write(terminal, keys.encode())
    read_until(predicate, timeout=timeout, settle=settle)


try:
    read_until(
        lambda text: (
            "Which coding apps should use TUM MCP?" in text and "Other app (mcp.json)" in text
        ),
        timeout=20.0,
    )
    record("clients")
    for _ in range(ROW):
        press(DOWN, 0.25)
    press_until(" ", lambda text: "● " in text, timeout=5.0, settle=0.2)
    record("clients-selected")
    press_until(
        "\r",
        lambda text: "Add optional workflows?" in text and "Video Notes" in text,
        timeout=30.0,
    )
    record("workflows")
    for index in range(3):
        needed = index + 1
        press_until(
            " ",
            lambda text, count=needed: text.count("● ") >= count,
            timeout=5.0,
            settle=0.15,
        )
        if index < 2:
            press(DOWN, 0.2)
    record("workflows-selected")
    press_until(ESCAPE, lambda text: "Run tum-mcp login" in text, timeout=15.0)
    record("next")
finally:
    os.close(terminal)
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass
with open(OUT, "w", encoding="utf-8") as handle:
    json.dump(screens, handle)
