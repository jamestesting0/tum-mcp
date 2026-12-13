"""Explicit wheel-only local recognition runtime, independent of base installation."""

import hashlib
import json
import os
import platform
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import IO

from filelock import FileLock, Timeout
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from tum_mcp.bundled.lecture_runtime.worker import decoding_options
from tum_mcp.errors import CampusError, Code
from tum_mcp.lecture_processing.installer_uv import installer_uv
from tum_mcp.lecture_processing.runtime_assets import ModelAsset, model  # noqa: F401
from tum_mcp.lecture_processing.runtime_process import (
    MAX_WORKER_OUTPUT,
    isolated_environment,
    isolated_run,
    worker_path,
)
from tum_mcp.lecture_processing.runtime_spec import (  # noqa: F401
    CUDA,
    cuda_declined_path,
    lock_path,
    selected,
    supported,
)
from tum_mcp.moodle.config import private_write
from tum_mcp.services import close_process
from tum_mcp.settings import Frozen, data_dir


class CudaUnusable(Exception):
    """The installed CUDA runtime could not use the GPU; the candidate was discarded."""


class RuntimeStatus(Frozen):
    supported: bool
    installed: bool
    ffmpeg: bool
    profile: str
    reason: str
    models: tuple[str, ...] = ()
    engine: str = ""
    cuda_declined: bool = False


def profile() -> str:
    digest = hashlib.sha256(lock_path().read_bytes()).hexdigest()[:16]
    machine = platform.machine().lower().replace("amd64", "x86_64")
    system = platform.system().lower()
    return f"{selected().engine}-cp313-{system}-{machine}-{digest}"


def recognition_profile() -> str:
    """Decoder changes invalidate inference without reinstalling identical dependencies."""
    options = hashlib.sha256(
        json.dumps(decoding_options(selected().backend), sort_keys=True).encode()
    ).hexdigest()[:16]
    return f"{profile()}-decode-{options}"


def runtime_root() -> Path:
    identity = profile()
    if platform.system() == "Windows":
        # Native DLL dependencies still hit MAX_PATH in otherwise long-path-aware Python.
        identity = "r-" + hashlib.sha256(identity.encode()).hexdigest()[:24]
    return data_dir() / "lecture-runtime" / identity


def python_path() -> Path:
    return executable_at(runtime_root())


def worker_environment(root: Path) -> dict[str, str]:
    """Point CTranslate2 at the runtime's pinned cuBLAS; other engines need nothing extra."""
    if selected() != CUDA:
        return {}
    if platform.system() == "Windows":
        # CTranslate2 calls SetDllDirectory(%CUDA_PATH%\bin) before loading cublas64_12.dll.
        return {"CUDA_PATH": str(root / "Lib/site-packages/nvidia/cublas")}
    # dlopen("libcublas.so.12") reads LD_LIBRARY_PATH, which must be set before start.
    return {"LD_LIBRARY_PATH": str(root / "lib/python3.13/site-packages/nvidia/cublas/lib")}


def executable_at(root: Path) -> Path:
    return root / ("Scripts/python.exe" if platform.system() == "Windows" else "bin/python")


@lru_cache(maxsize=16)
def _expected_versions_for(
    path: Path, _system: str, _machine: str, _platform: str
) -> tuple[tuple[str, str], ...]:
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line[0].isspace() or line.startswith("#"):
            continue
        requirement = Requirement(line.rstrip(" \\"))
        if requirement.marker is None or requirement.marker.evaluate({"python_version": "3.13"}):
            result[canonicalize_name(requirement.name)] = next(iter(requirement.specifier)).version
    return tuple(result.items())


def expected_versions() -> dict[str, str]:
    return dict(
        _expected_versions_for(lock_path(), platform.system(), platform.machine(), sys.platform)
    )


def _uv_installer_extra() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR"} and value
    }


def _versions(executable: Path) -> dict[str, str]:
    code = (
        "import importlib.metadata as m,json;"
        "print(json.dumps({d.metadata['Name'].lower().replace('_','-'):"
        "d.version for d in m.distributions()}))"
    )
    try:
        result = json.loads(isolated_run((str(executable), "-I", "-c", code), timeout=30))
        if isinstance(result, dict) and all(
            isinstance(k, str) and isinstance(v, str) for k, v in result.items()
        ):
            return result
    except (ValueError, CampusError):
        pass
    return {}


def status() -> RuntimeStatus:
    installed = False
    models: list[str] = []
    if supported() and python_path().is_file():
        versions = _versions(python_path())
        installed = all(versions.get(k) == v for k, v in expected_versions().items())
        if installed:
            for name, (_, revision) in selected().models.items():
                receipt = runtime_root() / f"model-{name}.json"
                if receipt.is_file():
                    from tum_mcp.lecture_processing.runtime_assets import read_asset

                    asset = read_asset(receipt)
                    if asset is not None and asset.revision == revision:
                        models.append(name)
    return RuntimeStatus(
        supported=supported(),
        installed=installed,
        ffmpeg=bool(shutil.which("ffmpeg") and shutil.which("ffprobe")),
        profile=profile(),
        reason="ready"
        if installed
        else "runtime_not_installed"
        if supported()
        else "automatic_asr_host_or_engine_unsupported",
        models=tuple(models),
        engine=selected().backend,
        cuda_declined=cuda_declined_path().exists(),
    )


def install() -> RuntimeStatus:
    try:
        status_ = _install()
    except CudaUnusable:
        if os.environ.get("TUM_MCP_LECTURE_ENGINE", "auto") != "auto":
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED,
                "The CUDA runtime installed but could not use the NVIDIA GPU (driver, GPU "
                "generation or memory). Use TUM_MCP_LECTURE_ENGINE=cpu instead.",
            ) from None
        # Remember the failed GPU once so automatic selection stays on CPU from now on.
        declined = cuda_declined_path()
        declined.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        private_write(declined, json.dumps({"declined_at": datetime.now(UTC).isoformat()}).encode())
        return _install()
    if selected() == CUDA:
        cuda_declined_path().unlink(missing_ok=True)
    return status_


def _install() -> RuntimeStatus:
    if not supported():
        raise CampusError(
            Code.CAPABILITY_UNSUPPORTED,
            "Automatic ASR has no locked wheels for this host or selected engine. "
            "Timed captions remain supported.",
        )
    uv = installer_uv()
    if not uv:
        raise CampusError(
            Code.ACTION_REQUIRED,
            "Install uv before explicitly installing the optional lecture runtime.",
        )
    destination = runtime_root()
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with FileLock(str(destination) + ".lock", timeout=1):
            current = status()
            if current.installed:
                return current
            if destination.exists():
                raise CampusError(
                    Code.WORKSPACE_CONFLICT,
                    "Existing incomplete runtime preserved; remove that runtime directory "
                    "before retrying.",
                )
            uv_extra = _uv_installer_extra()
            with tempfile.TemporaryDirectory(
                prefix="lecture-install-", dir=destination.parent
            ) as folder:
                candidate = Path(folder) / "runtime"
                isolated_run(
                    (
                        uv,
                        "--no-config",
                        "venv",
                        "--python",
                        "3.13",
                        "--relocatable",
                        str(candidate),
                    ),
                    timeout=300,
                    extra=uv_extra or None,
                )
                executable = executable_at(candidate)
                isolated_run(
                    (
                        uv,
                        "--no-config",
                        "pip",
                        "sync",
                        "--python",
                        str(executable),
                        "--require-hashes",
                        "--only-binary",
                        ":all:",
                        "--default-index",
                        "https://pypi.org/simple",
                        str(lock_path()),
                    ),
                    timeout=1200,
                    extra=uv_extra or None,
                )
                versions = _versions(executable)
                if any(versions.get(k) != v for k, v in expected_versions().items()):
                    raise CampusError(
                        Code.INVALID_RESPONSE,
                        "Installed lecture dependency versions differ from their lock.",
                    )
                try:
                    isolated_run(
                        (str(executable), "-I", str(worker_path())),
                        json.dumps({"action": "health", "backend": selected().backend}).encode(),
                        timeout=60,
                        extra=worker_environment(candidate),
                    )
                except CampusError:
                    if selected() == CUDA:
                        raise CudaUnusable from None
                    raise
                candidate.rename(destination)
    except Timeout:
        raise CampusError(
            Code.WORKSPACE_CONFLICT, "Another process is installing the lecture runtime."
        ) from None
    return status()


def _read_session_responses(
    stream: IO[bytes], responses: queue.Queue[bytes | None | BaseException]
) -> None:
    try:
        while True:
            line = stream.readline(MAX_WORKER_OUTPUT + 1)
            if not line:
                responses.put(None)
                return
            if len(line) > MAX_WORKER_OUTPUT or not line.endswith(b"\n"):
                responses.put(ValueError("Optional lecture runtime response exceeded bound."))
                return
            responses.put(line)
    except BaseException as error:  # noqa: BLE001
        responses.put(error)
    finally:
        try:
            stream.close()
        except OSError:
            pass


class WorkerSession:
    """Persistent NDJSON worker session that reuses the isolated interpreter and 1 model."""

    def __init__(self, *, timeout: int = 1200) -> None:
        self._timeout = timeout
        self._lock = threading.Lock()
        self._verified_spec: tuple[str, Path, Path] | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._responses: queue.Queue[bytes | None | BaseException] | None = None
        self._reader: threading.Thread | None = None
        self._token: Token[WorkerSession | None] | None = None

    def __enter__(self) -> "WorkerSession":
        self._token = _ACTIVE_SESSION.set(self)
        return self

    def __exit__(self, *_: object) -> None:
        if self._token is not None:
            _ACTIVE_SESSION.reset(self._token)
            self._token = None
        self.close()

    def is_installed(self) -> bool:
        spec = (selected().backend, python_path(), runtime_root())
        with self._lock:
            if self._verified_spec == spec:
                return True
        if not status().installed:
            return False
        with self._lock:
            if self._verified_spec != spec:
                self._kill_locked()
                self._verified_spec = spec
        return True

    def _start_locked(self, executable: Path, env_root: Path) -> None:
        environment = isolated_environment(worker_environment(env_root))
        try:
            # Fixed executable/worker paths and validated local data, with no shell or campus state.
            process = subprocess.Popen(  # noqa: S603
                (str(executable), "-I", str(worker_path()), "--session"),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=environment,
            )
        except OSError:
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED,
                "Optional lecture runtime unavailable or timed out; checkpoint retained.",
            ) from None
        if process.stdin is None or process.stdout is None:
            close_process(process, kill=True)
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED,
                "Optional lecture runtime unavailable or timed out; checkpoint retained.",
            )
        responses: queue.Queue[bytes | None | BaseException] = queue.Queue()
        reader = threading.Thread(
            target=_read_session_responses,
            args=(process.stdout, responses),
            name="lecture-worker-session",
            daemon=True,
        )
        reader.start()
        self._process = process
        self._responses = responses
        self._reader = reader

    def _kill_locked(self) -> None:
        process = self._process
        reader = self._reader
        self._process = None
        self._responses = None
        self._reader = None
        if process is None:
            return
        close_process(process, reader=reader, timeout=5.0, kill=True)

    def close(self) -> None:
        with self._lock:
            process = self._process
            reader = self._reader
            self._process = None
            self._responses = None
            self._reader = None
        if process is None:
            return
        close_process(process, reader=reader, timeout=5.0)

    def call(self, action: str, **arguments: str | int) -> bytes:
        if not self.is_installed():
            raise CampusError(
                Code.ACTION_REQUIRED,
                "Run tum-mcp lecture runtime install, or supply timed captions.",
            )
        backend = selected().backend
        executable = python_path()
        env_root = runtime_root()
        line = (
            json.dumps({"action": action, "backend": backend, **arguments}, allow_nan=False) + "\n"
        ).encode("utf-8")
        with self._lock:
            for attempt in range(2):
                reused_process = self._process is not None and self._process.poll() is None
                if not reused_process:
                    self._kill_locked()
                    self._start_locked(executable, env_root)
                process = self._process
                responses = self._responses
                if process is None or process.stdin is None or responses is None:
                    self._kill_locked()
                    raise CampusError(
                        Code.CAPABILITY_UNSUPPORTED,
                        "Optional lecture runtime unavailable or timed out; checkpoint retained.",
                    )
                try:
                    process.stdin.write(line)
                    process.stdin.flush()
                except OSError:
                    self._kill_locked()
                    if attempt == 0:
                        continue
                    raise CampusError(
                        Code.CAPABILITY_UNSUPPORTED,
                        "Optional lecture runtime unavailable or timed out; checkpoint retained.",
                    ) from None
                try:
                    item = responses.get(timeout=self._timeout)
                except queue.Empty:
                    self._kill_locked()
                    raise CampusError(
                        Code.CAPABILITY_UNSUPPORTED,
                        "Optional lecture runtime unavailable or timed out; checkpoint retained.",
                    ) from None
                if item is None:
                    self._kill_locked()
                    if attempt == 0 and reused_process:
                        continue
                    raise CampusError(
                        Code.CAPABILITY_UNSUPPORTED,
                        "Optional lecture runtime failed; private diagnostics omitted.",
                    )
                if isinstance(item, BaseException):
                    self._kill_locked()
                    raise CampusError(
                        Code.CAPABILITY_UNSUPPORTED,
                        "Optional lecture runtime failed; private diagnostics omitted.",
                    ) from None
                try:
                    envelope = json.loads(item)
                except ValueError:
                    self._kill_locked()
                    raise CampusError(
                        Code.CAPABILITY_UNSUPPORTED,
                        "Optional lecture runtime failed; private diagnostics omitted.",
                    ) from None
                if (
                    not isinstance(envelope, dict)
                    or not envelope.get("ok")
                    or "result" not in envelope
                ):
                    raise CampusError(
                        Code.CAPABILITY_UNSUPPORTED,
                        "Optional lecture runtime failed; private diagnostics omitted.",
                    )
                return json.dumps(envelope["result"], allow_nan=False).encode("utf-8")
        raise CampusError(
            Code.CAPABILITY_UNSUPPORTED,
            "Optional lecture runtime failed; private diagnostics omitted.",
        )


_ACTIVE_SESSION: ContextVar[WorkerSession | None] = ContextVar(
    "lecture_worker_session", default=None
)


def active_session() -> WorkerSession | None:
    return _ACTIVE_SESSION.get()


@contextmanager
def worker_session(*, timeout: int = 1200) -> Iterator[WorkerSession]:
    existing = _ACTIVE_SESSION.get()
    if existing is not None:
        yield existing
        return
    session = WorkerSession(timeout=timeout)
    with session:
        yield session


def call_worker(action: str, **arguments: str | int) -> bytes:
    session = _ACTIVE_SESSION.get()
    try:
        if session is not None:
            return session.call(action, **arguments)
        if not status().installed:
            raise CampusError(
                Code.ACTION_REQUIRED,
                "Run tum-mcp lecture runtime install, or supply timed captions.",
            )
        payload = json.dumps(
            {"action": action, "backend": selected().backend, **arguments}
        ).encode()
        return isolated_run(
            (str(python_path()), "-I", str(worker_path())),
            payload,
            extra=worker_environment(runtime_root()),
        )
    except CampusError as error:
        if selected() != CUDA or action != "transcribe" or error.code == Code.ACTION_REQUIRED:
            raise
        raise CampusError(
            error.code,
            f"{error.message} A busy or unsupported NVIDIA GPU can cause this; "
            "TUM_MCP_LECTURE_ENGINE=cpu uses the CPU instead.",
        ) from None
