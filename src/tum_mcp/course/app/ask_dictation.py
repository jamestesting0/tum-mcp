"""Optional, local-only Ask dictation. No microphone audio is written to a course or log."""

import hashlib
import json
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
from pathlib import Path

import httpx2
from filelock import FileLock, Timeout

from tum_mcp.errors import CampusError, Code
from tum_mcp.lecture_processing.installer_uv import installer_uv
from tum_mcp.lecture_processing.runtime_process import isolated_environment, isolated_run
from tum_mcp.services import close_process
from tum_mcp.settings import data_dir

BUNDLE = Path(__file__).parents[2] / "bundled/dictation_runtime"
LOCK = BUNDLE / "requirements.lock"
REVISION = "9bff1a1247b6d156ed361deecbebbc644faeba79"
URL = (
    f"https://huggingface.co/Sporer/sherpa-onnx-cohere-transcribe-2.0-nano-int8/resolve/{REVISION}"
)
FILES = {
    "encoder.onnx": (2434985, "c4ef6ee9a3f15c99b3ee709de848e1336fc1cc4d64480ab2edae7abecf9bf76c"),
    "encoder.onnx.data": (
        371791872,
        "3598ea22525ec29c7a4f59b13833fd98c68efb9df9cb84702de1c848307ddece",
    ),
    "decoder.onnx": (452998, "0550d6079c2e8e8dcf459efc915d31592a711d627bf4e480d1ae7bb74d160a4f"),
    "decoder.onnx.data": (
        143052800,
        "edcf36a57a2e885e1c1b0af3748481a068bc768226ec23b06d9307e14482a866",
    ),
    "tokens.txt": (207432, "21ab6cd6f8e45f78021764f2e904e66434ff3a82508463a7f0a218eada320899"),
    "LICENSE": (11358, "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"),
    "NOTICE.md": (749, "032d6b7202b96d6f708662346551715ecb09d52557b560efaf6a09ece9ff9701"),
}
TOTAL = sum(size for size, _ in FILES.values())
MAX_BYTES = 25 * 16000 * 2


def _root() -> Path:
    version = hashlib.sha256(LOCK.read_bytes()).hexdigest()[:12]
    name = f"{sys.implementation.cache_tag}-{sysconfig.get_platform()}-{version}-{REVISION[:10]}"
    return data_dir() / "dictation" / name


def _valid(path: Path) -> bool:
    size, digest = FILES[path.name]
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def _dependencies(root: Path) -> None:
    uv = installer_uv()
    with tempfile.TemporaryDirectory(dir=root) as staging:
        packages = Path(staging) / "packages"
        # npm already owns a verified uv. A standalone Python installation may only have pip.
        command = (
            (uv, "--no-config", "pip", "install", "--python", sys.executable)
            if uv
            else (sys.executable, "-I", "-m", "pip", "--isolated", "install")
        )
        isolated_run(
            (
                *command,
                "--target",
                str(packages),
                "--only-binary",
                ":all:",
                "--require-hashes",
                "--index-url",
                "https://pypi.org/simple",
                "-r",
                str(LOCK),
            ),
            timeout=600,
        )
        target = root / "packages"
        if target.exists():
            target.rename(Path(staging) / "previous")
        packages.rename(target)


class Dictation:
    """One bounded worker per preview, shared installation across courses and restarts."""

    def __init__(self) -> None:
        self.root = _root()
        self._state_lock = threading.Lock()
        self._worker_lock = threading.Lock()
        self._worker: subprocess.Popen[bytes] | None = None
        self._used = 0.0
        self._closed = threading.Event()
        self._state: dict = {}

    def _installed(self) -> bool:
        return (self.root / "ready").is_file() and (self.root / "packages").is_dir()

    def status(self) -> dict:
        with self._state_lock:
            return self._state or {"state": "ready" if self._installed() else "new"}

    def setup(self) -> dict:
        with self._state_lock:
            if self._state.get("state") == "installing":
                return self._state
            if self._installed() and not self._state:
                return {"state": "ready"}
            self._state = {"state": "installing", "message": "Preparing dictation…"}
            threading.Thread(target=self._install, name="dictation-setup", daemon=True).start()
            return self._state

    def _progress(self, message: str, done: int = 0) -> None:
        with self._state_lock:
            self._state = {
                "state": "installing",
                "message": message,
                "percent": done * 100 // TOTAL,
            }

    def _download(self, client: httpx2.Client, path: Path, done: int) -> None:
        size, digest = FILES[path.name]
        part = path.with_suffix(path.suffix + ".part")
        # A dropped connection can resume. A server ignoring Range replaces the partial file.
        offset = part.stat().st_size if part.is_file() else 0
        if offset >= size:
            offset = 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        with client.stream("GET", f"{URL}/{path.name}", headers=headers) as response:
            response.raise_for_status()
            if response.status_code != 206:
                offset = 0
            with part.open("ab" if offset else "wb") as stream:
                for chunk in response.iter_bytes(256 * 1024):
                    offset += len(chunk)
                    if offset > size or self._closed.is_set():
                        raise OSError
                    stream.write(chunk)
                    self._progress("Downloading dictation", done + offset)
        with part.open("rb") as stream:
            valid = offset == size and hashlib.file_digest(stream, "sha256").hexdigest() == digest
        if not valid:
            part.unlink()
            raise OSError
        part.replace(path)

    def _install(self) -> None:
        message = "Couldn’t install dictation. Check your connection and free space."
        try:
            self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
            with FileLock(str(self.root / "setup.lock"), timeout=900):
                if self._closed.is_set():
                    return
                if not self._installed():
                    self._progress("Installing speech tools…")
                    _dependencies(self.root)
                    done = 0
                    with httpx2.Client(
                        trust_env=False, follow_redirects=True, timeout=60
                    ) as client:
                        for name, (size, _) in FILES.items():
                            if self._closed.is_set():
                                return
                            if not _valid(self.root / name):
                                self._download(client, self.root / name, done)
                            done += size
                self._progress("Checking dictation…")
                message = "Couldn’t start dictation on this computer."
                with self._worker_lock:
                    self._start()
                    (self.root / "ready").touch()
        except (OSError, Timeout, httpx2.HTTPError, CampusError, ValueError):
            with self._state_lock:
                self._state = {"state": "error", "message": message}
            return
        with self._state_lock:
            self._state = {}

    def _stop(self) -> None:
        if self._worker is not None:
            close_process(self._worker, kill=True)
            self._worker = None

    def _exchange(self, audio: bytes | None = None) -> bytes:
        worker = self._worker
        if not worker or not worker.stdin or not worker.stdout:
            raise OSError
        # Bound both pipe writes and reads, including native inference hangs.
        watchdog = threading.Timer(60, worker.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            if audio is not None:
                worker.stdin.write(len(audio).to_bytes(4, "little") + audio)
                worker.stdin.flush()
            line = worker.stdout.readline(65536)
            if not line.endswith(b"\n"):
                raise OSError
            self._used = time.monotonic()
            return line.strip()
        finally:
            watchdog.cancel()

    def _start(self) -> None:
        if self._closed.is_set():
            raise OSError
        if self._worker and self._worker.poll() is None:
            return
        self._stop()
        try:
            if not all(_valid(self.root / name) for name in FILES):
                raise OSError
            self._worker = subprocess.Popen(  # noqa: S603
                (sys.executable, "-I", "-S", str(BUNDLE / "worker.py"), str(self.root)),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=isolated_environment(),
            )
            if self._exchange() != b"ready":
                raise OSError
        except OSError:
            self._stop()
            (self.root / "ready").unlink(missing_ok=True)
            raise

    def recognize(self, audio: bytes | None) -> dict:
        if not self._installed():
            raise CampusError(Code.ACTION_REQUIRED, "Set up dictation first.")
        if not self._worker_lock.acquire(blocking=False):
            raise CampusError(Code.WORKSPACE_CONFLICT, "Dictation is busy. Try again shortly.")
        try:
            self._start()
            if audio is None:
                return {"state": "ready"}
            if not any(audio):
                return {"text": ""}
            text = json.loads(self._exchange(audio))
            if not isinstance(text, str) or len(text) > 8000:
                raise ValueError
            return {"text": text if any(c.isalnum() for c in text) else ""}
        except (OSError, ValueError):
            self._stop()
            raise CampusError(
                Code.ACTION_REQUIRED, "Couldn’t transcribe that. Try again."
            ) from None
        finally:
            self._worker_lock.release()

    def reap(self) -> None:
        with self._worker_lock:
            if time.monotonic() - self._used > 180:
                self._stop()

    def close(self) -> None:
        self._closed.set()
        with self._worker_lock:
            self._stop()
