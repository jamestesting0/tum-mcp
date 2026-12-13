import atexit
import hashlib
import ipaddress
import json
import re
import socket
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from http.cookiejar import Cookie as JarCookie
from pathlib import Path
from typing import Final, Literal, override
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit

import httpx2
from filelock import Timeout
from pydantic import JsonValue, TypeAdapter, ValidationError

from tum_mcp.moodle.auth import Cookie, Session, SessionStore
from tum_mcp.moodle.config import BASE_URL, MAX_BYTES, private_write
from tum_mcp.moodle.errors import ErrorCode, MoodleError


def safe_url(url: str) -> str:
    parts = urlsplit(urljoin(f"{BASE_URL}/", url))
    try:
        port = parts.port
    except ValueError:
        raise MoodleError(ErrorCode.UNSAFE_URL, "Invalid server port.") from None
    if (
        parts.scheme != "https"
        or parts.hostname != "www.moodle.tum.de"
        or port not in {None, 443}
        or parts.username is not None
        or parts.password is not None
    ):
        raise MoodleError(ErrorCode.UNSAFE_URL, "Only TUM Moodle content can be fetched.")
    query = parse_qs(parts.query)
    if set(query) & {"sesskey", "action", "delete", "token", "wstoken"}:
        raise MoodleError(ErrorCode.UNSAFE_URL, "This link is not a read-only content URL.")
    if any(part in parts.path for part in ("/admin/", "/login/", "/attempt", "/edit")):
        raise MoodleError(ErrorCode.UNSAFE_URL, "This endpoint is not a content read.")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def public_address() -> None:
    addresses = socket.getaddrinfo("www.moodle.tum.de", 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise MoodleError(ErrorCode.UNSAFE_URL, "Moodle resolved to a private network address.")


def cookie_jar(session: Session) -> httpx2.Cookies:
    cookies = httpx2.Cookies()
    for cookie in session.cookies:
        cookies.jar.set_cookie(
            JarCookie(
                version=0,
                name=cookie.name,
                value=cookie.value,
                port=None,
                port_specified=False,
                domain=cookie.domain,
                domain_specified=True,
                domain_initial_dot=cookie.domain.startswith("."),
                path=cookie.path,
                path_specified=True,
                secure=cookie.secure,
                expires=int(cookie.expires) if cookie.expires > 0 else None,
                discard=cookie.expires <= 0,
                comment=None,
                comment_url=None,
                rest={"HttpOnly": cookie.httpOnly},
                rfc2109=False,
            )
        )
    return cookies


@dataclass(frozen=True, slots=True)
class Download:
    url: str
    content_type: str
    body: bytes
    etag: str
    modified: str
    not_modified: bool = False

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


_REAL_HTTPX_CLIENT = httpx2.Client
_REAL_HTTP_TRANSPORT = httpx2.HTTPTransport
_MOODLE_TRANSPORT_LOCK = threading.Lock()
_MOODLE_TRANSPORTS: dict[Path, tuple[str, httpx2.HTTPTransport]] = {}
_MAX_MOODLE_TRANSPORTS: Final = 8
_SESSKEY_LOCK = threading.Lock()
_SESSKEY_CACHE: dict[tuple[Path, str, str], str] = {}
_MAX_SESSKEYS: Final = 8


class BorrowedTransport(httpx2.BaseTransport):
    """Forward requests to a shared cookie-less transport without closing it on client exit."""

    def __init__(self, inner: httpx2.BaseTransport) -> None:
        self._inner = inner

    @override
    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        return self._inner.handle_request(request)

    @override
    def close(self) -> None:
        pass


_API_RESPONSE = TypeAdapter(list[dict[str, JsonValue]])


def _close_moodle_transports() -> None:
    with _MOODLE_TRANSPORT_LOCK:
        entries = list(_MOODLE_TRANSPORTS.values())
        _MOODLE_TRANSPORTS.clear()
    for _, transport in entries:
        with suppress(Exception):
            transport.close()


atexit.register(_close_moodle_transports)


def _moodle_transport(root: Path, generation: str) -> BorrowedTransport:
    evicted: list[httpx2.HTTPTransport] = []
    with _MOODLE_TRANSPORT_LOCK:
        existing = _MOODLE_TRANSPORTS.get(root)
        if existing is not None and existing[0] == generation:
            return BorrowedTransport(existing[1])
        if existing is not None:
            evicted.append(existing[1])
        elif len(_MOODLE_TRANSPORTS) >= _MAX_MOODLE_TRANSPORTS:
            oldest = next(iter(_MOODLE_TRANSPORTS))
            evicted.append(_MOODLE_TRANSPORTS.pop(oldest)[1])
        transport = httpx2.HTTPTransport(
            http2=True,
            limits=httpx2.Limits(max_connections=1, max_keepalive_connections=1),
            socket_options=[(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)],
        )
        _MOODLE_TRANSPORTS[root] = (generation, transport)
    for old in evicted:
        with suppress(Exception):
            old.close()
    return BorrowedTransport(transport)


def _evict_moodle_transport(root: Path, generation: str | None = None) -> None:
    evicted: httpx2.HTTPTransport | None = None
    with _MOODLE_TRANSPORT_LOCK:
        existing = _MOODLE_TRANSPORTS.get(root)
        if existing is not None and (generation is None or existing[0] == generation):
            evicted = _MOODLE_TRANSPORTS.pop(root)[1]
    if evicted is not None:
        with suppress(Exception):
            evicted.close()


def _session_cookie_digest(cookies: list[Cookie]) -> str | None:
    value = next((c.value for c in cookies if c.name == "MoodleSession"), None)
    if value is None:
        value = next((c.value for c in cookies if c.name.startswith("MoodleSession")), None)
    if not value:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _cache_sesskey(key: tuple[Path, str, str], sesskey: str) -> None:
    root = key[0]
    with _SESSKEY_LOCK:
        stale = [existing for existing in _SESSKEY_CACHE if existing[0] == root and existing != key]
        for existing in stale:
            _SESSKEY_CACHE.pop(existing, None)
        if key not in _SESSKEY_CACHE and len(_SESSKEY_CACHE) >= _MAX_SESSKEYS:
            oldest = next(iter(_SESSKEY_CACHE))
            _SESSKEY_CACHE.pop(oldest, None)
        _SESSKEY_CACHE[key] = sesskey


def _evict_sesskey(root: Path, key: tuple[Path, str, str] | None = None) -> None:
    with _SESSKEY_LOCK:
        if key is not None:
            _SESSKEY_CACHE.pop(key, None)
        else:
            for existing in [k for k in _SESSKEY_CACHE if k[0] == root]:
                _SESSKEY_CACHE.pop(existing, None)


class MoodleHTTP:
    def __init__(self, store: SessionStore, generation: str | None = None) -> None:
        self.store = store
        # Every request belongs to the sign-in current when the call began, not when it is sent:
        # a tool call makes several requests and must not finish them with a replacement login.
        self.generation = store.generation() if generation is None else generation
        self._sesskey: str | None = None
        self._last_cookie_digest: str | None = None

    def get(self, url: str, *, etag: str = "", modified: str = "") -> Download:
        target = safe_url(url)
        return self._request(target, etag=etag, modified=modified)

    def _sesskey_cache_key(self) -> tuple[Path, str, str] | None:
        digest = self._last_cookie_digest
        if digest is None:
            session = self.store.load()
            if session.generation != self.generation:
                _evict_moodle_transport(self.store.paths.root, self.generation)
                _evict_sesskey(self.store.paths.root)
                raise MoodleError(ErrorCode.SESSION_EXPIRED, "The session was disconnected.")
            digest = _session_cookie_digest(session.cookies)
        if digest is None:
            return None
        return (self.store.paths.root, self.generation, digest)

    def _fetch_sesskey(self) -> str:
        overview = self.get("/my/courses.php").text()
        key = re.search(r'"sesskey"\s*:\s*"([^"\\]+)"', overview)
        if key is None:
            raise MoodleError(ErrorCode.SESSION_EXPIRED, "Reconnect to TUM Moodle.")
        sesskey = key[1]
        if self._last_cookie_digest is not None:
            _cache_sesskey(
                (self.store.paths.root, self.generation, self._last_cookie_digest), sesskey
            )
        return sesskey

    def read_api(self, method: str, arguments: dict[str, JsonValue]) -> JsonValue:
        allowed = {
            "core_course_get_enrolled_courses_by_timeline_classification",
            "core_course_get_contents",
            "mod_forum_get_forum_discussions",
            "mod_forum_get_discussion_posts",
            "core_message_get_conversations",
            "core_message_get_conversation_messages",
        }
        if method not in allowed:
            raise MoodleError(ErrorCode.UNSAFE_URL, "Only approved Moodle read APIs are allowed.")
        used_cached = False
        cache_key: tuple[Path, str, str] | None = None
        if self._sesskey is None:
            cache_key = self._sesskey_cache_key()
            if cache_key is not None:
                with _SESSKEY_LOCK:
                    cached = _SESSKEY_CACHE.get(cache_key)
                if cached is not None:
                    self._sesskey = cached
                    used_cached = True
        if self._sesskey is None:
            self._sesskey = self._fetch_sesskey()
        payload = json.dumps([{"index": 0, "methodname": method, "args": arguments}])
        try:
            response = self._request(
                f"{BASE_URL}/lib/ajax/service.php?sesskey={self._sesskey}", "POST", payload
            )
        except MoodleError as error:
            if used_cached and error.code == ErrorCode.SESSION_EXPIRED:
                _evict_sesskey(self.store.paths.root, cache_key)
                self._sesskey = None
            raise
        try:
            parsed = _API_RESPONSE.validate_json(response.body)
        except ValidationError:
            raise MoodleError(
                ErrorCode.RESOURCE_UNSUPPORTED, "This Moodle read API is unavailable."
            ) from None
        if (not parsed or parsed[0].get("error")) and used_cached:
            _evict_sesskey(self.store.paths.root, cache_key)
            self._sesskey = self._fetch_sesskey()
            response = self._request(
                f"{BASE_URL}/lib/ajax/service.php?sesskey={self._sesskey}", "POST", payload
            )
            try:
                parsed = _API_RESPONSE.validate_json(response.body)
            except ValidationError:
                raise MoodleError(
                    ErrorCode.RESOURCE_UNSUPPORTED, "This Moodle read API is unavailable."
                ) from None
        if not parsed or parsed[0].get("error"):
            raise MoodleError(
                ErrorCode.RESOURCE_UNSUPPORTED, "This Moodle read API is unavailable."
            )
        return parsed[0].get("data")

    def _request(
        self,
        target: str,
        method: Literal["GET", "POST"] = "GET",
        payload: str | None = None,
        *,
        etag: str = "",
        modified: str = "",
    ) -> Download:
        try:
            # Requests run one at a time, so this wait is queueing behind parallel calls, not an
            # outage. It is bounded because each waiter holds a shared MCP worker thread.
            with self.store.requests_lock(timeout=600):
                # Load only once it is this call's turn: a logout while it was queued must stop
                # it before any request carries the old cookies.
                session = self.store.load()
                # A new sign-in while it was queued must not lend this call its session either.
                if session.generation != self.generation:
                    _evict_moodle_transport(self.store.paths.root, self.generation)
                    _evict_sesskey(self.store.paths.root)
                    raise MoodleError(ErrorCode.SESSION_EXPIRED, "The session was disconnected.")
                deadline = time.monotonic() + 60
                public_address()
                if (
                    httpx2.Client is _REAL_HTTPX_CLIENT
                    and httpx2.HTTPTransport is _REAL_HTTP_TRANSPORT
                ):
                    client = httpx2.Client(
                        transport=_moodle_transport(self.store.paths.root, self.generation),
                        cookies=cookie_jar(session),
                        follow_redirects=False,
                        timeout=httpx2.Timeout(30, connect=10),
                        headers={"User-Agent": "TUMMoodlePersonal/0.1"},
                    )
                else:
                    client = httpx2.Client(
                        cookies=cookie_jar(session),
                        follow_redirects=False,
                        timeout=httpx2.Timeout(30, connect=10),
                        limits=httpx2.Limits(max_connections=1, max_keepalive_connections=1),
                        http2=True,
                        headers={"User-Agent": "TUMMoodlePersonal/0.1"},
                    )
                with client:
                    result = self._read(
                        client, target, deadline, method, payload, etag=etag, modified=modified
                    )
                    updated = [
                        Cookie(
                            name=c.name,
                            value=c.value,
                            domain=c.domain,
                            path=c.path,
                            secure=c.secure,
                            expires=c.expires or -1,
                        )
                        for c in client.cookies.jar
                        if c.domain.lstrip(".") in {"moodle.tum.de", "www.moodle.tum.de"}
                    ]
                    self._last_cookie_digest = _session_cookie_digest(updated)
                    if updated != session.cookies:
                        self.store.save(session.model_copy(update={"cookies": updated}))
                    elif not self.store.current(self.generation):
                        _evict_moodle_transport(self.store.paths.root, self.generation)
                        _evict_sesskey(self.store.paths.root)
                        raise MoodleError(
                            ErrorCode.SESSION_EXPIRED, "The session was disconnected."
                        )
                    return result
        except Timeout:
            raise MoodleError(
                ErrorCode.RATE_LIMITED,
                "Other Moodle requests are still queued; retry with fewer at once.",
            ) from None
        except (httpx2.HTTPError, socket.gaierror, TimeoutError):
            raise MoodleError(
                ErrorCode.OFFLINE, "Could not reach Moodle; retry when online."
            ) from None

    def _read(
        self,
        client: httpx2.Client,
        target: str,
        deadline: float,
        method: Literal["GET", "POST"],
        payload: str | None,
        *,
        etag: str = "",
        modified: str = "",
    ) -> Download:
        headers: dict[str, str] = {}
        if payload:
            headers["Content-Type"] = "application/json"
        conditional = False
        if method == "GET":
            if etag:
                headers["If-None-Match"] = etag
                conditional = True
            if modified:
                headers["If-Modified-Since"] = modified
                conditional = True
        for _hop in range(6):
            self._rate_limit()
            # A logout may have started during the address check, the rate-limit wait or the
            # previous hop: send nothing after it.
            if not self.store.current(self.generation):
                _evict_moodle_transport(self.store.paths.root, self.generation)
                _evict_sesskey(self.store.paths.root)
                raise MoodleError(ErrorCode.SESSION_EXPIRED, "The session was disconnected.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MoodleError(ErrorCode.OFFLINE, "Moodle request exceeded its time limit.")
            with client.stream(
                method,
                target,
                content=payload,
                headers=headers or None,
                timeout=min(30, remaining),
            ) as response:
                if response.status_code == 304:
                    if conditional:
                        return Download(
                            target,
                            "",
                            b"",
                            response.headers.get("etag", etag),
                            response.headers.get("last-modified", modified),
                            not_modified=True,
                        )
                    raise MoodleError(
                        ErrorCode.OFFLINE, "Moodle returned an unexpected 304 response."
                    )
                if response.is_redirect:
                    location = urljoin(target, response.headers.get("location", ""))
                    if "/login/" in urlsplit(location).path:
                        raise MoodleError(ErrorCode.SESSION_EXPIRED, "Reconnect to TUM Moodle.")
                    target = safe_url(location)
                    continue
                if response.status_code in {401, 403}:
                    raise MoodleError(ErrorCode.ACCESS_DENIED, "This content is not accessible.")
                if response.status_code == 404:
                    raise MoodleError(ErrorCode.NOT_FOUND, "This Moodle resource was removed.")
                if response.status_code == 429:
                    retry = response.headers.get("retry-after", "")
                    message = f"Retry after {retry} seconds." if retry.isdigit() else "Retry later."
                    raise MoodleError(
                        ErrorCode.RATE_LIMITED, f"Moodle rate limit reached. {message}"
                    )
                if response.status_code >= 400:
                    raise MoodleError(ErrorCode.OFFLINE, "Moodle returned a server error.")
                content_type = response.headers.get("content-type", "").split(";")[0]
                if content_type.startswith(("video/", "audio/")):
                    return Download(target, content_type, b"", "", "")
                chunks = bytearray()
                for chunk in response.iter_bytes():
                    if len(chunks) + len(chunk) > MAX_BYTES:
                        raise MoodleError(ErrorCode.TOO_LARGE, "Resource exceeds the 50 MiB limit.")
                    if time.monotonic() >= deadline:
                        raise MoodleError(ErrorCode.OFFLINE, "Moodle request timed out.")
                    chunks.extend(chunk)
                body = bytes(chunks)
                if "html" in content_type and (
                    b'id="login"' in body
                    or b'name="logintoken"' in body
                    or b"You are not logged in" in body
                ):
                    raise MoodleError(ErrorCode.SESSION_EXPIRED, "Reconnect to TUM Moodle.")
                return Download(
                    target,
                    content_type,
                    body,
                    response.headers.get("etag", ""),
                    response.headers.get("last-modified", ""),
                )
        raise MoodleError(ErrorCode.UNSAFE_URL, "Too many redirects.")

    def _rate_limit(self) -> None:
        path = self.store.paths.file("last-request")
        try:
            previous = float(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = 0.0
        wait = min(1, 1 - (time.time() - previous))
        if wait > 0:
            time.sleep(wait)
        private_write(path, str(time.time()).encode(), sync=False)
