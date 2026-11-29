"""Track managed MCP backends without inspecting unrelated applications or credentials."""

import json
import os
import re
import shutil
import signal
import socket
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from filelock import FileLock, Timeout

from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write
from tum_mcp.settings import config_path, data_dir, data_path

# A runtime generation as it appears in receipts, lease records and runtime.json.
GENERATION = re.compile(rb"runtimes[\\/]+([a-f0-9]{64})[\\/]+(env-[A-Za-z0-9]+)")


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
    if directory.is_symlink():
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
                stale.with_suffix(".lock").unlink(missing_ok=True)
        lease.acquire()
        private_write(record, json.dumps({"pid": os.getpid(), "python": str(python)}).encode())

    def release() -> None:
        record.unlink(missing_ok=True)
        lease.release()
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
    if directory.is_symlink():
        raise CampusError(Code.WORKSPACE_CONFLICT, "Symbolic runtime lease directory preserved.")
    for record in directory.glob("*.json"):
        if (
            not re.fullmatch(r"[a-f0-9]{32}\.json", record.name)
            or record.with_suffix(".lock").is_symlink()
        ):
            raise CampusError(
                Code.WORKSPACE_CONFLICT, "Unknown runtime lease files need local review."
            )
        if not _release(record):
            raise CampusError(
                Code.ACTION_REQUIRED,
                "A TUM MCP client is still running. Close coding clients before runtime removal.",
            )


def _release(record: Path) -> bool:
    """Remove a lease record whose backend has exited; False while its lock is held."""
    if record.with_suffix(".lock").is_symlink():
        return False
    try:
        with FileLock(str(record.with_suffix(".lock")), timeout=0):
            record.unlink(missing_ok=True)
    except Timeout:
        return False
    return True


class _Busy(Exception):
    """Another setup or update holds the npm launcher's setup lock."""


@contextmanager
def _setup_lock(root: Path) -> Iterator[None]:
    """Take the npm launcher's setup lock (npm/lock.mjs), or raise _Busy if anything holds it."""
    claim, lock = root / "setup.claim", root / "setup.lock"
    try:
        claim.mkdir(mode=0o700)
    except FileExistsError:
        raise _Busy from None
    try:
        try:
            lock.mkdir(mode=0o700)
        except FileExistsError:
            raise _Busy from None
        try:
            owner = {"pid": os.getpid(), "host": socket.gethostname(), "nonce": str(uuid4())}
            private_write(lock / "owner.json", json.dumps(owner).encode())
        except BaseException:
            # A lock without a readable owner would stop every later setup.
            shutil.rmtree(lock, ignore_errors=True)
            raise
    finally:
        claim.rmdir()
    try:
        yield
    finally:
        shutil.rmtree(lock)


def _owned(identity: Path) -> bool:
    owner, marker = identity / "runtime-owner.json", identity / ".tum-mcp-ready"
    try:
        if owner.is_file() and not owner.is_symlink():
            record = json.loads(owner.read_bytes())
            if record == {"kind": "tum-mcp-runtime", "schema": 2, "identity": identity.name}:
                return True
        return marker.is_file() and not marker.is_symlink() and marker.read_text() == identity.name
    except (OSError, ValueError):
        return False


def prune_runtimes(*, remove: bool) -> tuple[int, int]:
    """Count, and with `remove` delete, runtime generations that nothing known can start.

    Returns how many generations those are and their size in bytes. Works only from a
    managed runtime, and reports nothing while a registration cannot be read. Removal also
    waits for any other setup or backend start to finish. A registration made by hand that
    names an old runtime cannot be found, which is why removal is never automatic.
    """
    from tum_mcp.clients.legacy import managed_python

    root, runtimes = data_path(), data_path() / "runtimes"
    if managed_python(sys.executable) is None or runtimes.is_symlink():
        return 0, 0
    if not remove:
        keep = _referenced(root, runtimes)
        return (0, 0) if keep is None else _prune(runtimes, keep, remove=False)
    try:
        with _setup_lock(root), FileLock(str(data_dir() / "runtime-cleanup.lock"), timeout=0):
            keep = _referenced(root, runtimes)
            return (0, 0) if keep is None else _prune(runtimes, keep, remove=True)
    except (_Busy, Timeout):
        return 0, 0


def _text(path: Path) -> bytes:
    """Read a small regular file that may name a runtime; raise OSError for anything else."""
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise OSError(f"unexpected file type: {path.name}")
    if not path.exists():
        return b""
    if path.stat().st_size > 1 << 20:
        raise OSError(f"file too large to check: {path.name}")
    return path.read_bytes()


def _referenced(root: Path, runtimes: Path) -> set[tuple[str, str]] | None:
    """Every generation something may still start, or None when that cannot be known."""
    from tum_mcp.clients.config import client_config_path
    from tum_mcp.clients.hosts import ClientHost

    current = Path(sys.executable).parent.parent
    texts = [str(Path(sys.executable)).encode()]
    receipts, leases = config_path() / "clients", root / "runtime-leases"
    try:
        if receipts.is_symlink() or leases.is_symlink():
            return None
        texts.append(_text(root / "runtime.json"))
        texts.append(_text(current.parent / "current.json"))
        for record in leases.glob("*.json"):
            if not _release(record):
                texts.append(_text(record))
        for receipt in receipts.glob("*.json"):
            raw = _text(receipt)
            texts.append(raw)
            data = json.loads(raw)
            home = Path(data["home"])
            texts.append(
                _text(client_config_path(data["client"], home, host=ClientHost(data["host"])))
            )
            texts.extend(_text(home / name) for name in data.get("files", {}))
            if data["client"] == "codex":
                # Codex may keep starting an older cached copy of the plugin until it restarts.
                for copy in (home / ".codex/plugins/cache").glob("*/tum-mcp"):
                    texts.extend(_text(path) for path in copy.rglob("*") if path.is_file())
        # Another package version may be selecting its runtime at this very moment.
        recent = time.time() - 86_400
        for selection in runtimes.glob("*/current.json"):
            if selection.stat().st_mtime > recent:
                texts.append(_text(selection))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    keep = {
        (identity.decode(), generation.decode())
        for text in texts
        for identity, generation in GENERATION.findall(text)
    }
    # Apps that were not restarted after the last update may still start the previous one.
    earlier = sorted(
        (
            marker.stat().st_mtime,
            marker.parent.parent.name,
            marker.parent.name,
        )
        for marker in runtimes.glob("*/env-*/.tum-mcp-ready")
        if marker.parent != current and not marker.is_symlink()
    )
    if earlier:
        keep.add(earlier[-1][1:])
    return keep


def _prune(runtimes: Path, keep: set[tuple[str, str]], *, remove: bool) -> tuple[int, int]:
    removed = size = 0
    for identity in runtimes.iterdir():
        if (
            not re.fullmatch(r"[a-f0-9]{64}", identity.name)
            or identity.is_symlink()
            or not _owned(identity)
        ):
            continue
        for generation in identity.iterdir():
            if (
                not re.fullmatch(r"env-[A-Za-z0-9]+", generation.name)
                or generation.is_symlink()
                or not generation.is_dir()
                or (identity.name, generation.name) in keep
            ):
                continue
            size += sum(path.lstat().st_size for path in generation.rglob("*") if not path.is_dir())
            if remove:
                shutil.rmtree(generation)
            removed += 1
        # An identity without generations or a legacy runtime of its own is an empty shell.
        if remove and not any(
            path.name.startswith("env-") or path.name in {"bin", "Scripts"}
            for path in identity.iterdir()
        ):
            shutil.rmtree(identity)
    return removed, size
