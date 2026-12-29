"""Loopback course preview with confined, same-origin comment and Ask agent endpoints."""

import gzip
import io
import json
import os
import re
import socket
import stat
import time
from collections import OrderedDict
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from typing import BinaryIO, final, override
from urllib.parse import unquote, urlsplit

from tum_mcp.course.project.store import confined
from tum_mcp.errors import CampusError

_GZIP_CACHE_ENTRIES = 128
_GZIP_CACHE_BYTES = 16 * 1024 * 1024
_UNSET = object()


@final
class _GzipCache:
    """Thread-safe stat-keyed bounded LRU cache of gzipped static assets."""

    def __init__(
        self, max_entries: int = _GZIP_CACHE_ENTRIES, max_bytes: int = _GZIP_CACHE_BYTES
    ) -> None:
        self._lock = Lock()
        self._entries: OrderedDict[tuple[Path, int, int], bytes | None] = OrderedDict()
        self._bytes = 0
        self._max_entries = max_entries
        self._max_bytes = max_bytes

    def get(self, key: tuple[Path, int, int]) -> bytes | None | object:
        with self._lock:
            if key not in self._entries:
                return _UNSET
            self._entries.move_to_end(key)
            return self._entries[key]

    def put(self, key: tuple[Path, int, int], value: bytes | None) -> None:
        size = len(value) if value is not None else 0
        if size > self._max_bytes:
            return
        with self._lock:
            previous = self._entries.pop(key, None)
            if previous is not None:
                self._bytes -= len(previous)
            self._entries[key] = value
            self._bytes += size
            while len(self._entries) > self._max_entries or self._bytes > self._max_bytes:
                _, evicted = self._entries.popitem(last=False)
                if evicted is not None:
                    self._bytes -= len(evicted)


_REAL_SERVE_FOREVER = ThreadingHTTPServer.serve_forever


class PreviewServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR permits simultaneous listeners, unlike POSIX reuse.
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")
    allow_reuse_port = False
    # The app requests ~30 modules at once; Windows refuses connections beyond the
    # listen backlog (default 5) instead of queueing them, so the course fails to load.
    request_queue_size = 128
    _gzip_cache: _GzipCache | None = None

    @override
    def server_bind(self) -> None:
        self._gzip_cache = _GzipCache()
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    @override
    def serve_forever(self, poll_interval: float = 0.05) -> None:
        if ThreadingHTTPServer.serve_forever is _REAL_SERVE_FOREVER:
            super().serve_forever(poll_interval=poll_interval)
        else:
            super().serve_forever()

    @override
    def server_close(self) -> None:
        ask = getattr(self, "ask", None)
        try:
            if ask is not None:
                ask.close()
        finally:
            super().server_close()


VIDEO_FOLDERS = frozenset({"tracks", "captions", "chapters", "posters", "narration"})
VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".vtt": "text/vtt; charset=utf-8",
    ".jpg": "image/jpeg",
    ".txt": "text/plain; charset=utf-8",
    ".json": "application/json",
}
AUDIO_FOLDERS = {"tracks": ".m4a", "scripts": ".txt"}
AUDIO_TYPES = {".m4a": "audio/mp4", ".txt": "text/plain; charset=utf-8"}
VIDEO_NAME = re.compile(r"[0-9a-z][0-9a-z_.-]{0,120}")
RANGE = re.compile(r"bytes=(\d*)-(\d*)")
# After an Ask agent edit the app reopens under /_v/<id>/, so browsers that keep modules in
# memory across reloads (WebKit) fetch the rebuilt data module; the prefix is dropped here.
VERSIONED = re.compile(r"^/_v/[0-9a-z]{1,40}(?=/)")


class Slice:
    """Read at most `length` bytes of a file from `start`, for a single byte-range reply."""

    def __init__(self, stream: BinaryIO, start: int, length: int) -> None:
        stream.seek(start)
        self.stream, self.remaining = stream, length

    def read(self, size: int = -1) -> bytes:
        size = self.remaining if size < 0 else min(size, self.remaining)
        data = self.stream.read(size) if size else b""
        self.remaining -= len(data)
        return data

    def close(self) -> None:
        self.stream.close()


def byte_range(header: str | None, size: int) -> tuple[int, int] | None | bool:
    """(start, end) for one satisfiable range, None to send everything, False if unsatisfiable."""
    if not header or "," in header:
        return None
    match = RANGE.fullmatch(header.strip())
    if match is None or not (match[1] or match[2]):
        return None
    if match[1]:
        start = int(match[1])
        if match[2] and int(match[2]) < start:
            return None
        end = min(int(match[2]), size - 1) if match[2] else size - 1
    else:
        start, end = max(0, size - int(match[2])), size - 1
        if int(match[2]) == 0:
            return False
    return (start, end) if start < size and start <= end else False


class Handler(SimpleHTTPRequestHandler):
    # OS file associations (notably Windows .mjs entries) are not web MIME types.
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".html": "text/html",
        ".mjs": "text/javascript",
        ".css": "text/css",
        ".woff2": "font/woff2",
    }

    def finish(self) -> None:
        # Early HTTP rejections can leave an in-flight body unread. A hard close
        # then resets Windows TCP and discards the response. Send FIN first and
        # drain only a bounded amount/time before the ordinary socket cleanup.
        headers = getattr(self, "headers", None)
        may_have_body = getattr(self, "command", None) not in {"GET", "HEAD"} or (
            headers is not None and ("Content-Length" in headers or "Transfer-Encoding" in headers)
        )
        try:
            if may_have_body:
                self.wfile.flush()
                self.connection.shutdown(socket.SHUT_WR)
                budget = 128 * 1024
                deadline = time.monotonic() + 0.5
                while budget and (remaining := deadline - time.monotonic()) > 0:
                    self.connection.settimeout(remaining)
                    chunk = self.connection.recv(min(16384, budget))
                    if not chunk:
                        break
                    budget -= len(chunk)
        except OSError:
            pass  # A disconnected or stalled peer must not prevent cleanup.
        finally:
            super().finish()

    def copyfile(self, source: BinaryIO, outputfile: BinaryIO) -> None:
        try:
            super().copyfile(source, outputfile)
        except (BrokenPipeError, ConnectionResetError):
            pass  # A player that seeks or changes track drops the rest of a download.

    def do_GET(self) -> None:
        from tum_mcp.course.app import ask_api
        from tum_mcp.course.app.comment_api import ENDPOINT, comments_request

        self.path = VERSIONED.sub("", self.path)
        if self.path == ENDPOINT:
            comments_request(self, self.directory, write=False)
        elif self.path.startswith(ask_api.PREFIX):
            ask_api.handle(self, self.directory, write=False)
        else:
            super().do_GET()

    def do_POST(self) -> None:
        from tum_mcp.course.app import ask_api
        from tum_mcp.course.app.comment_api import ENDPOINT, comments_request

        if self.path == ENDPOINT:
            comments_request(self, self.directory, write=True)
        elif self.path.startswith(ask_api.PREFIX):
            ask_api.handle(self, self.directory, write=True)
        else:
            self.send_error(404)

    # KaTeX sizes some drawn glyphs (the arrow of \\vec) with a style attribute; style
    # attributes are allowed, style sheets and scripts stay same-origin only.
    content_policy: str | None = (
        "default-src 'self'; img-src 'self' data:; media-src 'self'; "
        "style-src-attr 'unsafe-inline'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    )

    def end_headers(self) -> None:
        if self.content_policy:
            self.send_header("Content-Security-Policy", self.content_policy)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Accept-Encoding")
        super().end_headers()

    def log_message(self, format: str, *args: str) -> None:
        return

    def video_head(self) -> BinaryIO | Slice | None:
        return _video_reply(self)

    def list_directory(self, path: str) -> None:
        self.send_error(404)
        return None

    def send_head(self) -> BinaryIO | Slice | None:
        allowed = {
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
        }
        host = self.headers.get("Host", "")
        if host not in allowed or self.headers.get("Origin", f"http://{host}") not in {
            f"http://{value}" for value in allowed
        }:
            self.send_error(403)
            return None
        route_path = urlsplit(self.path).path
        if route_path.startswith("/videos/"):
            return self.video_head()
        if route_path.startswith("/audio/"):
            return _audio_reply(self)
        if route_path.startswith("/materials/"):
            return _material_reply(self)
        base = Path(self.directory).resolve()
        target = Path(self.translate_path(self.path))
        try:
            relative = target.relative_to(base)
            confined_target = confined(base, relative.as_posix())
        except (ValueError, CampusError):
            self.send_error(404)
            return None
        if any(part.startswith(".") for part in relative.parts):
            self.send_error(404)
            return None
        encodings = {
            part.strip().lower() for part in self.headers.get("Accept-Encoding", "").split(",")
        }
        if "gzip" in encodings and confined_target.suffix in {".css", ".mjs", ".html"}:
            try:
                st = confined_target.stat()
                if stat.S_ISREG(st.st_mode) and st.st_size <= 4 * 1024 * 1024:
                    cache: _GzipCache | None = getattr(self.server, "_gzip_cache", None)
                    key = (confined_target, st.st_mtime_ns, st.st_size)
                    cached_body = cache.get(key) if cache is not None else _UNSET
                    if cached_body is _UNSET:
                        with confined_target.open("rb") as stream:
                            fst = os.fstat(stream.fileno())
                            if not stat.S_ISREG(fst.st_mode) or fst.st_size > 4 * 1024 * 1024:
                                return super().send_head()
                            raw = stream.read()
                        compressed = gzip.compress(raw, compresslevel=1, mtime=0)
                        body: bytes | None = compressed if len(compressed) < len(raw) else None
                        if cache is not None and len(raw) == fst.st_size:
                            cache.put((confined_target, fst.st_mtime_ns, fst.st_size), body)
                    else:
                        body = cached_body if isinstance(cached_body, bytes) else None
                    if body is not None:
                        self.send_response(200)
                        self.send_header("Content-Type", self.guess_type(str(confined_target)))
                        self.send_header("Content-Encoding", "gzip")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        return io.BytesIO(body)
            except OSError:
                return super().send_head()
        return super().send_head()


MATERIAL_TYPES = {
    ".pdf": "application/pdf",
    ".md": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".html": "text/plain; charset=utf-8",
}


def _material_reply(handler: "Handler") -> BinaryIO | None:
    """Open one stored course file for a citation: only current inventory paths, read-only."""
    from tum_mcp.course.project.store import load_state

    project = Path(handler.directory).resolve().parent
    wanted = unquote(urlsplit(handler.path).path).removeprefix("/")
    try:
        stored = {
            item.path
            for item in load_state(project).resources
            if item.path and item.status == "current"
        }
        path = confined(project, wanted) if wanted in stored else None
    except CampusError:
        path = None
    kind = MATERIAL_TYPES.get(Path(wanted).suffix.lower())
    if path is None or kind is None:
        handler.send_error(404)
        return None
    try:
        stream = path.open("rb")
    except OSError:
        handler.send_error(404)
        return None
    try:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode):
            stream.close()
            handler.send_error(404)
            return None
        size = st.st_size
    except OSError:
        stream.close()
        handler.send_error(404)
        return None
    # The browser's PDF viewer is a plugin the app policy forbids; text stays sandboxed text.
    handler.content_policy = None if kind == "application/pdf" else "sandbox; default-src 'none'"
    handler.send_response(200)
    handler.send_header("Content-Type", kind)
    handler.send_header("Content-Length", str(size))
    handler.end_headers()
    return stream


def _json_reply(handler: "Handler", value: object) -> BinaryIO:
    body = json.dumps(value).encode()
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    return io.BytesIO(body)


def _video_reply(handler: "Handler") -> BinaryIO | Slice | None:
    path = unquote(urlsplit(handler.path).path)
    project = Path(handler.directory).resolve().parent
    if path == "/videos/index.json":
        from tum_mcp.course.app.ask_media import index
        from tum_mcp.course.media.video_project import preview_index

        return _json_reply(handler, index(project, "videos", preview_index))
    parts = path.split("/")[2:]
    version = parts.pop(0) if len(parts) == 3 and re.fullmatch(r"[a-f0-9]{64}", parts[0]) else ""
    if (
        len(parts) != 2
        or parts[0] not in VIDEO_FOLDERS
        or VIDEO_NAME.fullmatch(parts[1]) is None
        or Path(parts[1]).suffix not in VIDEO_TYPES
    ):
        handler.send_error(404)
        return None
    return _file_reply(handler, project, f"videos/{parts[0]}/{parts[1]}", VIDEO_TYPES, version)


def _audio_reply(handler: "Handler") -> BinaryIO | Slice | None:
    from tum_mcp.course.media.audio_app import playlist_zip, preview_index

    path = unquote(urlsplit(handler.path).path)
    project = Path(handler.directory).resolve().parent
    if path == "/audio/index.json":
        from tum_mcp.course.app.ask_media import index

        return _json_reply(handler, index(project, "audio", preview_index))
    if path == "/audio/playlist.zip":
        try:
            name, body = playlist_zip(project)
        except (CampusError, OSError):
            handler.send_error(404)
            return None
        handler.send_response(200)
        handler.send_header("Content-Type", "application/zip")
        handler.send_header("Content-Disposition", f'attachment; filename="{name}"')
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        return io.BytesIO(body)
    parts = path.split("/")[2:]
    version = parts.pop(0) if len(parts) == 3 and re.fullmatch(r"[a-f0-9]{64}", parts[0]) else ""
    if (
        len(parts) != 2
        or Path(parts[1]).suffix != AUDIO_FOLDERS.get(parts[0])
        or VIDEO_NAME.fullmatch(parts[1]) is None
    ):
        handler.send_error(404)
        return None
    return _file_reply(handler, project, f"audio/{parts[0]}/{parts[1]}", AUDIO_TYPES, version)


def _file_reply(
    handler: "Handler", project: Path, relative: str, types: dict[str, str], version: str = ""
) -> BinaryIO | Slice | None:
    try:
        target = confined(project, relative)
        if version:
            from tum_mcp.course.app.ask_media import open_version

            stream = open_version(project, relative, version)
        else:
            stream = target.open("rb")
    except (CampusError, OSError):
        handler.send_error(404)
        return None
    try:
        size = os.fstat(stream.fileno()).st_size
    except OSError:
        stream.close()
        handler.send_error(404)
        return None
    span = byte_range(handler.headers.get("Range"), size)
    if span is False:
        stream.close()
        handler.send_response(416)
        handler.send_header("Content-Range", f"bytes */{size}")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return None
    handler.send_response(200 if span is None else 206)
    handler.send_header("Content-Type", types[target.suffix])
    handler.send_header("Accept-Ranges", "bytes")
    if span is None:
        handler.send_header("Content-Length", str(size))
        handler.end_headers()
        return stream
    start, end = span
    handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    handler.send_header("Content-Length", str(end - start + 1))
    handler.end_headers()
    return Slice(stream, start, end - start + 1)
