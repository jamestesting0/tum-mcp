"""Shared lightweight enums, onboarding types and CLI error wrapper; kept light for every start."""

from __future__ import annotations

import io
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    import subprocess
    import threading

    from tum_mcp.settings import Account
    from tum_mcp.tumonline.identity import AccountRef

SIGN_IN_MINUTES: Final = 10


class Provider(StrEnum):
    ARTEMIS = "artemis"
    ZULIP = "zulip"
    TUM_LIVE = "tum_live"


class ClientHost(StrEnum):
    LOCAL = "local"
    WINDOWS = "windows"


class ExtensionName(StrEnum):
    LECTURE = "lecture"
    AUDIO_NOTES = "audio-notes"
    VIDEO_NOTES = "video-notes"


class ServiceChoice(StrEnum):
    MOODLE = "moodle"
    ARTEMIS = "artemis"
    ZULIP = "zulip"
    TUMONLINE = "tumonline"
    TUM_LIVE = "tum_live"

    @property
    def label(self) -> str:
        return {
            ServiceChoice.MOODLE: "Moodle",
            ServiceChoice.ARTEMIS: "Artemis",
            ServiceChoice.ZULIP: "Zulip",
            ServiceChoice.TUMONLINE: "TUMonline",
            ServiceChoice.TUM_LIVE: "TUM-Live",
        }[self]


@dataclass(frozen=True, slots=True)
class ConnectionResult:
    service: ServiceChoice
    account: Account | AccountRef | None = None


def available_services() -> tuple[ServiceChoice, ...]:
    from tum_mcp.extensions import lecture_enabled

    return tuple(
        service
        for service in ServiceChoice
        if service != ServiceChoice.TUM_LIVE or lecture_enabled()
    )


def run_cli(action: Callable[[], None]) -> None:
    """Configure Windows UTF-8 streams and map domain errors to canonical CLI exit codes."""
    from tum_mcp.errors import CampusError
    from tum_mcp.moodle.errors import MoodleError

    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, io.TextIOWrapper):
                stream.reconfigure(encoding="utf-8")
    try:
        action()
    except (CampusError, MoodleError) as error:
        print(f"Error: {error.message}", file=sys.stderr, flush=True)
        raise SystemExit(2) from None
    except RuntimeError as error:
        from tum_mcp.moodle.browsers import BrowserSetupError

        if isinstance(error, BrowserSetupError):
            print(f"Error: {error}", file=sys.stderr, flush=True)
            raise SystemExit(2) from None
        raise
    except OSError as error:
        reason = error.strerror or type(error).__name__
        where = f" ({error.filename})" if error.filename else ""
        print(
            f"Error: local files could not be accessed: {reason}{where}. "
            "Check their permissions and retry.",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(2) from None
    except KeyboardInterrupt:
        print("Cancelled. Completed changes were preserved.", file=sys.stderr, flush=True)
        raise SystemExit(130) from None


def close_process[T: (bytes, str)](
    process: subprocess.Popen[T],
    *,
    reader: threading.Thread | None = None,
    timeout: float = 2.0,
    kill: bool = False,
) -> None:
    """Close stdin, reap a subprocess, join any reader thread, then close stdout/stderr."""
    import subprocess
    import threading
    from contextlib import suppress

    if process.stdin is not None:
        with suppress(OSError, ValueError):
            process.stdin.close()
    if kill:
        if process.poll() is None:
            with suppress(OSError):
                process.kill()
        with suppress(subprocess.TimeoutExpired):
            _ = process.wait(timeout=timeout)
    else:
        try:
            _ = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            with suppress(OSError):
                process.terminate()
            try:
                _ = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                with suppress(OSError):
                    process.kill()
                with suppress(subprocess.TimeoutExpired):
                    _ = process.wait(timeout=timeout)
    if reader is not None and reader is not threading.current_thread():
        reader.join(timeout=timeout)
    if process.stdout is not None:
        with suppress(OSError, ValueError):
            process.stdout.close()
    if process.stderr is not None:
        with suppress(OSError, ValueError):
            process.stderr.close()
