import json
import os
import time
from pathlib import Path
from typing import Final, Literal, assert_never
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from filelock import FileLock, Timeout
from keyring.backend import KeyringBackend
from keyring.errors import KeyringError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from tum_mcp.moodle.config import Paths, private_write
from tum_mcp.moodle.errors import ErrorCode, MoodleError
from tum_mcp.moodle.platforms import System, system
from tum_mcp.moodle.secret_files import local_cipher, secure_directory

KEYCHAIN_SERVICE: Final = "tum-moodle-integration"
# Logout waits this long for an in-flight Moodle request: longer than one request's 60 s limit.
LOGOUT_REQUEST_WAIT = 90.0


def system_keyring() -> KeyringBackend:
    try:
        backend: KeyringBackend
        match system():
            case System.MACOS:
                from keyring.backends.macOS import Keyring as MacKeyring

                backend = MacKeyring()
            case System.WINDOWS:
                from keyring.backends.Windows import WinVaultKeyring

                backend = WinVaultKeyring()
            case System.LINUX:
                from keyring.backends.SecretService import Keyring as SecretServiceKeyring

                backend = SecretServiceKeyring()
            case unreachable:
                assert_never(unreachable)
        _ = backend.priority
        return backend
    except (ImportError, RuntimeError):
        raise MoodleError(
            ErrorCode.SETUP_REQUIRED,
            "Native credential storage is unavailable. Unlock your system keyring; "
            "Linux requires a running Secret Service such as GNOME Keyring "
            "in your desktop session.",
        ) from None


class Cookie(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")
    name: str
    value: str = Field(repr=False)
    domain: str
    path: str = "/"
    expires: float = -1
    httpOnly: bool = True
    secure: bool = True
    sameSite: Literal["Strict", "Lax", "None"] = "Lax"


class Session(BaseModel):
    model_config = ConfigDict(frozen=True)
    generation: str
    cookies: list[Cookie] = Field(repr=False)
    verified_at: float


class LoginProgress(BaseModel):
    model_config = ConfigDict(frozen=True)
    operation_id: str
    state: Literal["authenticating", "connected", "cancelled", "failed"]
    started_at: float
    message: str = ""


class SessionStore:
    """Serialize updates under a lock; never expose encrypted or clear session data."""

    def __init__(self, paths: Paths, *, storage: Literal["native", "file"] | None = None) -> None:
        self.paths = paths
        self.storage = storage or os.environ.get("TUM_MOODLE_SESSION_STORAGE", "native")
        if self.storage not in {"native", "file"}:
            raise MoodleError(ErrorCode.SETUP_REQUIRED, "Choose native or file session storage.")
        self.state_root = paths.root / "local-session" if self.storage == "file" else paths.root
        if self.storage == "file":
            secure_directory(self.state_root)
        else:
            self.state_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = FileLock(self.file("session.lock"))

    def file(self, name: str) -> Path:
        return self.state_root / name

    def _cipher(self, *, create: bool = False) -> Fernet:
        if self.storage == "file":
            return local_cipher(self.state_root, create=create)
        try:
            backend = system_keyring()
            key = backend.get_password(KEYCHAIN_SERVICE, str(self.paths.root))
            if key is None and create:
                key = Fernet.generate_key().decode("ascii")
                backend.set_password(KEYCHAIN_SERVICE, str(self.paths.root), key)
            if key is None:
                raise MoodleError(ErrorCode.AUTH_REQUIRED, "Sign in to TUM Moodle first.")
            return Fernet(key.encode("ascii"))
        except KeyringError:
            raise MoodleError(
                ErrorCode.SETUP_REQUIRED, "Unlock your system credential store and retry."
            ) from None

    def generation(self) -> str:
        path = self.file("generation")
        return path.read_text().strip() if path.exists() else ""

    def begin_login(self) -> str:
        with self.lock:
            self.file("session.verification.json").unlink(missing_ok=True)
            generation = uuid4().hex
            private_write(self.file("generation"), generation.encode())
            return generation

    def load(self) -> Session:
        with self.lock:
            path = self.file("session.enc")
            if path.is_symlink():
                raise MoodleError(ErrorCode.SETUP_REQUIRED, "Session record cannot be a symlink.")
            if not path.exists():
                raise MoodleError(
                    ErrorCode.AUTH_REQUIRED,
                    "Run tum-mcp login in a terminal and select Moodle."
                    if self.storage == "file"
                    else "Use moodle_login to sign in.",
                )
            try:
                session = Session.model_validate_json(self._cipher().decrypt(path.read_bytes()))
            except (InvalidToken, ValidationError):
                raise MoodleError(ErrorCode.SESSION_EXPIRED, "Reconnect to TUM Moodle.") from None
            if session.generation != self.generation():
                raise MoodleError(ErrorCode.SESSION_EXPIRED, "Reconnect to TUM Moodle.")
            if self._logging_out(session.generation):
                raise MoodleError(ErrorCode.SESSION_EXPIRED, "The session was disconnected.")
            return session

    def _saved_generation(self) -> str | None:
        """The sign-in the saved session record belongs to, if one can be read."""
        path = self.file("session.enc")
        if path.is_symlink() or not path.exists():
            return None
        try:
            return Session.model_validate_json(self._cipher().decrypt(path.read_bytes())).generation
        except (InvalidToken, ValidationError, MoodleError, KeyringError):
            return None

    def _stale_record(self) -> bool:
        """Whether a saved session record exists that is not the newest sign-in's: by the
        generation it holds, or, if it cannot be read (a locked keyring), by being older than
        the sign-in, which is begun before its session is saved."""
        path = self.file("session.enc")
        if path.is_symlink() or not path.exists():
            return False
        saved = self._saved_generation()
        if saved is not None:
            return saved != self.generation()
        return path.stat().st_mtime_ns < self.file("generation").stat().st_mtime_ns

    def current(self, generation: str) -> bool:
        """Whether requests may still be sent for this sign-in."""
        # Under the lock, so a logout cannot write or remove its marker and the generation
        # between these two reads.
        with self.lock:
            return generation == self.generation() and not self._logging_out(generation)

    def _logging_out(self, generation: str) -> bool:
        path = self.file("logout-pending")
        return path.exists() and path.read_text().strip() == generation

    def save(self, session: Session, *, cookie_update: bool = False) -> None:
        with self.lock:
            # A logout waiting for an in-flight request has already ended a sign-in still being
            # made, as 0.29.1's logout ended it at once: it is not saved. Only the request in
            # flight saves its cookie update, which logout then removes.
            ended = not cookie_update and self._logging_out(session.generation)
            if session.generation != self.generation() or ended:
                raise MoodleError(ErrorCode.SESSION_EXPIRED, "The session was disconnected.")
            private_write(
                self.file("session.enc"),
                self._cipher(create=True).encrypt(session.model_dump_json().encode()),
            )

    def requests_lock(self, timeout: float) -> FileLock:
        """Held while a Moodle request is sent, across processes, so requests run one at a time."""
        return FileLock(self.paths.file("requests.lock"), timeout=timeout)

    def logout(self) -> None:
        # First stop every call that has not sent its request yet: queued calls and later sends
        # see this marker and give up the request lock. A marker left by a crashed logout stops
        # matching at the next sign-in, which changes the generation.
        with self.lock:
            generation = self.generation()
            private_write(self.file("logout-pending"), generation.encode())
        # Then wait only for the request in flight, so none is sent with the session this
        # removes. If the wait runs out, remove it anyway: every send rechecks the sign-in.
        request = self.requests_lock(LOGOUT_REQUEST_WAIT)
        try:
            _ = request.acquire()
        except Timeout:
            pass
        try:
            self._remove(generation)
        finally:
            request.release()

    def _remove(self, generation: str) -> None:
        with self.lock:
            if self.generation() != generation:
                # A sign-in during the wait replaced the session this logout was for: keep the
                # newer sign-in, but no older cookies it has not yet saved over.
                if self._stale_record():
                    self.file("session.enc").unlink()
                if self._logging_out(generation):
                    self.file("logout-pending").unlink()
                return
            self.file("session.verification.json").unlink(missing_ok=True)
            private_write(self.file("generation"), uuid4().hex.encode())
            self.file("session.enc").unlink(missing_ok=True)
            self.file("login.json").unlink(missing_ok=True)
            self.file("logout-pending").unlink(missing_ok=True)

    def progress(self) -> LoginProgress | None:
        path = self.file("login.json")
        if not path.exists():
            return None
        try:
            return LoginProgress.model_validate_json(path.read_bytes())
        except (json.JSONDecodeError, ValidationError):
            return None

    def set_progress(self, progress: LoginProgress) -> None:
        private_write(self.file("login.json"), progress.model_dump_json().encode())

    def status(self) -> dict[str, str | float | None]:
        progress = self.progress()
        if (
            progress
            and progress.state == "authenticating"
            and time.time() - progress.started_at < 600
        ):
            return {"state": "AUTHENTICATING", "operation_id": progress.operation_id}
        try:
            session = self.load()
        except MoodleError as error:
            message = error.message
            if (
                progress
                and progress.state == "failed"
                and progress.message
                and error.code in {ErrorCode.AUTH_REQUIRED, ErrorCode.SESSION_EXPIRED}
            ):
                message = progress.message
            return {"state": error.code.value, "message": message}
        return {"state": "SAVED_SESSION", "last_verified_at": session.verified_at}
