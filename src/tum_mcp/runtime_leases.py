"""Track managed MCP backends without inspecting unrelated applications or credentials."""

import json
import os
import re
import signal
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import uuid4

from filelock import FileLock, Timeout

from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write
from tum_mcp.moodle.platforms import is_link
from tum_mcp.settings import data_dir, data_path


def removal_marker() -> Path:
    return data_path() / "runtime-removal.pending"


@contextmanager
def runtime_lease() -> Iterator[None]:
    python = Path(sys.executable)
    try:
        relative = python.parent.resolve().relative_to(data_path() / "runtimes")
        managed = bool(relative.parts and re.fullmatch(r"[a-f0-9]{64}", relative.parts[0]))
    except ValueError:
        managed = False
    if not managed:
        yield
        return
    root = data_dir()
    identifier = uuid4().hex
    directory = root / "runtime-leases"
    if is_link(directory):
        raise CampusError(Code.WORKSPACE_CONFLICT, "Symbolic runtime lease directory preserved.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = directory / f"{identifier}.json"
    lease = FileLock(str(directory / f"{identifier}.lock"), timeout=0)
    with FileLock(str(root / "runtime-cleanup.lock")):
        if removal_marker().exists():
            raise CampusError(
                Code.ACTION_REQUIRED, "Runtime removal is pending; run setup to recover."
            )
        for stale in directory.glob("*.json"):
            if re.fullmatch(r"[a-f0-9]{32}\.json", stale.name) and _release(stale):
                with suppress(OSError):
                    stale.with_suffix(".lock").unlink(missing_ok=True)
        for orphan in directory.glob("*.lock"):
            if (
                re.fullmatch(r"[a-f0-9]{32}\.lock", orphan.name)
                and not is_link(orphan)
                and not orphan.with_suffix(".json").exists()
            ):
                try:
                    with FileLock(str(orphan), timeout=0):
                        pass
                except (Timeout, OSError):
                    continue
                with suppress(OSError):
                    orphan.unlink(missing_ok=True)
        lease.acquire()
        private_write(record, json.dumps({"pid": os.getpid(), "python": str(python)}).encode())

    def release() -> None:
        record.unlink(missing_ok=True)
        lease.release()
        with suppress(OSError):
            Path(lease.lock_file).unlink(missing_ok=True)

    def ended(signum: int, frame: object) -> None:
        # Clients stop backends with these signals: free the lease, then end as before.
        release()
        _ = signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    names = ("SIGTERM", "SIGHUP")
    numbers = [getattr(signal, name) for name in names if hasattr(signal, name)]
    previous = {number: signal.signal(number, ended) for number in numbers}
    try:
        yield
    finally:
        for number, handler in previous.items():
            _ = signal.signal(number, handler)
        release()


def require_idle_runtimes() -> None:
    directory = data_path() / "runtime-leases"
    if is_link(directory):
        raise CampusError(Code.WORKSPACE_CONFLICT, "Symbolic runtime lease directory preserved.")
    for record in directory.glob("*.json"):
        if not re.fullmatch(r"[a-f0-9]{32}\.json", record.name) or is_link(
            record.with_suffix(".lock")
        ):
            raise CampusError(
                Code.WORKSPACE_CONFLICT, "Unknown runtime lease files need local review."
            )
        if not _release(record):
            raise CampusError(
                Code.ACTION_REQUIRED,
                "A TUM MCP client is still running. Close coding clients before runtime removal.",
            )
        with suppress(OSError):
            record.with_suffix(".lock").unlink(missing_ok=True)


def _release(record: Path) -> bool:
    """Remove a lease record whose backend has exited; False while its lock is held."""
    if is_link(record.with_suffix(".lock")):
        return False
    try:
        with FileLock(str(record.with_suffix(".lock")), timeout=0):
            record.unlink(missing_ok=True)
    except Timeout:
        return False
    return True
