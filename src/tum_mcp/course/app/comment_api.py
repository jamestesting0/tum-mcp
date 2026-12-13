"""The preview's only write surface: bounded same-origin comment operations."""

import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import cast

from pydantic import ValidationError

from tum_mcp.course.app.comment_models import OPERATION
from tum_mcp.course.app.comments import change_comment, read_comments
from tum_mcp.course.project.store import private_path
from tum_mcp.errors import CampusError, Code

ENDPOINT = "/_study/comments"
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 256
# Only validated state/comment file stats ever enter these caches.
_VALIDATED_IDENTITY: dict[tuple[Path, int, int, int], str] = {}
_VALIDATED_ETAG: dict[tuple[Path, int, int, int, str], str] = {}


def _file_stamp(path: Path) -> tuple[int, int, int] | None:
    """Regular-file stat stamp; returns (-1, -1, -1) if absent, None for non-regular/errors."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return (-1, -1, -1)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (info.st_mtime_ns, info.st_size, info.st_ino)


def _cached_etag(root: Path) -> str | None:
    state_path = private_path(root, "state.json")
    state_stamp = _file_stamp(state_path)
    if state_stamp is None or state_stamp[0] < 0:
        return None
    comments_path = private_path(root, "comments.json")
    comments_stamp = _file_stamp(comments_path)
    if comments_stamp is None:
        return None
    with _CACHE_LOCK:
        identity = _VALIDATED_IDENTITY.get((state_path, *state_stamp))
        if identity is None:
            return None
        return _VALIDATED_ETAG.get((comments_path, *comments_stamp, identity))


def _record_validated(
    root: Path,
    state_stamp: tuple[int, int, int] | None,
    comments_stamp: tuple[int, int, int] | None,
    identity: str,
    etag: str,
) -> None:
    if state_stamp is None or state_stamp[0] < 0 or comments_stamp is None:
        return
    state_path = private_path(root, "state.json")
    comments_path = private_path(root, "comments.json")
    if _file_stamp(state_path) != state_stamp or _file_stamp(comments_path) != comments_stamp:
        return
    with _CACHE_LOCK:
        if len(_VALIDATED_IDENTITY) >= _CACHE_MAX:
            _VALIDATED_IDENTITY.clear()
        if len(_VALIDATED_ETAG) >= _CACHE_MAX:
            _VALIDATED_ETAG.clear()
        _VALIDATED_IDENTITY[(state_path, *state_stamp)] = identity
        _VALIDATED_ETAG[(comments_path, *comments_stamp, identity)] = etag


def _evict(root: Path) -> None:
    comments_path = private_path(root, "comments.json")
    with _CACHE_LOCK:
        for key in [k for k in _VALIDATED_ETAG if k[0] == comments_path]:
            del _VALIDATED_ETAG[key]


def same_origin(handler: BaseHTTPRequestHandler, *, require_origin: bool = False) -> bool:
    port = cast(HTTPServer, handler.server).server_port
    host = handler.headers.get("Host", "")
    if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
        return False
    origin = handler.headers.get("Origin")
    if origin is not None and origin != f"http://{host}":
        return False
    if require_origin and origin is None:
        return False
    return handler.headers.get("Sec-Fetch-Site", "same-origin") in {"same-origin", "none"}


def reply(
    handler: BaseHTTPRequestHandler, status: int, value: dict, etag: str | None = None
) -> None:
    body = b"" if status == 304 else json.dumps(value, ensure_ascii=True).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    if status != 304:
        handler.send_header("Content-Length", str(len(body)))
    if etag is not None:
        handler.send_header("ETag", etag)
    handler.end_headers()
    handler.wfile.write(body)


def comments_request(handler: BaseHTTPRequestHandler, directory: str, *, write: bool) -> None:
    if not same_origin(handler, require_origin=write):
        reply(handler, 403, {"error": "Comments require the local preview origin."})
        return
    try:
        root = Path(directory).resolve().parent
        if write:
            size = int(handler.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536 or handler.headers.get("Transfer-Encoding"):
                reply(handler, 413, {"error": "Comment request is too large or incomplete."})
                return
            if handler.headers.get_content_type() != "application/json":
                reply(handler, 415, {"error": "Comment requests require JSON."})
                return
            operation = OPERATION.validate_json(handler.rfile.read(size))
            _evict(root)
            value = change_comment(root, operation)
            _evict(root)
            etag = f'"{value["revision"]}"'
            reply(handler, 200, value, etag)
            return
        if_none_match = handler.headers.get("If-None-Match")
        if if_none_match is not None:
            cached = _cached_etag(root)
            if cached is not None and if_none_match == cached:
                reply(handler, 304, {}, cached)
                return
        state_before = _file_stamp(private_path(root, "state.json"))
        comments_before = _file_stamp(private_path(root, "comments.json"))
        value = read_comments(root)
        etag = f'"{value["revision"]}"'
        _record_validated(root, state_before, comments_before, value["course_identity"], etag)
        unchanged = if_none_match == etag
        reply(handler, 304 if unchanged else 200, value, etag)
    except (ValueError, ValidationError):
        reply(handler, 400, {"error": "Invalid comment request; no changes saved."})
    except CampusError as error:
        status = 403 if error.code == Code.SCOPE_DENIED else 409
        reply(handler, status, {"error": error.message})
    except OSError:
        reply(
            handler, 503, {"error": "Comments could not be saved. Check project access and retry."}
        )
