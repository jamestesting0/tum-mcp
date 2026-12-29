"""Ask agent chats: one private file per chat, the newest 50 per course."""

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from tum_mcp.course.app.ask_runtime import Provider
from tum_mcp.course.project.store import private_path
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write

KEEP = 50
Text = Annotated[str, Field(max_length=40000)]
_SUMMARY_LOCK = threading.Lock()
_SUMMARY_CACHE: dict[tuple[Path, int, int, int], tuple[datetime, dict]] = {}
_SUMMARY_MAX = 512


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    sections: tuple[str, ...] = ()
    summary: Annotated[str, Field(max_length=400)] = ""
    undone: bool = False


class Step(BaseModel):
    """One line of an agent's work log: a step it took, a note it wrote before a tool call, or
    a spell of thinking with its length and, where the agent shares one, a short summary."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["step", "note", "thinking"]
    text: Annotated[str, Field(max_length=800)] = ""
    seconds: int = 0


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["student", "agent"]
    text: Text
    at: datetime
    quote: Annotated[str, Field(max_length=2000)] = ""
    section: Annotated[str, Field(max_length=200)] = ""
    context_kind: Literal["", "selection", "section", "audio", "video"] = ""
    media_edit: str = ""
    change: Change | None = None
    log: tuple[Step, ...] = ()
    worked: int = 0


class Chat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    provider: Provider
    profile: str = ""
    session: str = ""
    isolated: bool = False
    title: Annotated[str, Field(max_length=200)] = ""
    place: Annotated[str, Field(max_length=200)] = ""
    route: Annotated[str, Field(max_length=200)] = ""
    anchor: dict | None = None
    context: str = ""
    created: datetime
    updated: datetime
    messages: tuple[Message, ...] = ()


def _folder(root: Path) -> Path:
    return private_path(root, "agent/threads")


def _lock(root: Path) -> FileLock:
    folder = _folder(root)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return FileLock(str(folder / ".lock"))


def _path(root: Path, chat: UUID) -> Path:
    return _folder(root) / f"{chat}.json"


def _load(path: Path) -> Chat | None:
    try:
        return Chat.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        return None


def create(
    root: Path,
    provider: Provider,
    *,
    title: str,
    place: str,
    route: str,
    anchor: dict | None,
) -> Chat:
    now = datetime.now(UTC)
    chat = Chat(
        id=uuid4(),
        provider=provider,
        title=title[:200],
        place=place[:200],
        route=route[:200],
        anchor=anchor,
        created=now,
        updated=now,
    )
    return save(root, chat)


def read(root: Path, chat: UUID) -> Chat:
    found = _load(_path(root, chat))
    if found is None:
        raise CampusError(Code.STALE_RESULT, "This chat no longer exists.")
    return found


def save(root: Path, chat: Chat) -> Chat:
    chat = chat.model_copy(update={"updated": datetime.now(UTC)})
    with _lock(root):
        private_write(_path(root, chat.id), chat.model_dump_json(indent=1).encode())
        paths = list(_folder(root).glob("*.json"))
        if len(paths) > KEEP:
            for old in _summaries(root, paths)[KEEP:]:
                _path(root, UUID(old["id"])).unlink(missing_ok=True)
    return chat


def append(root: Path, chat: Chat, message: Message) -> Chat:
    return save(root, chat.model_copy(update={"messages": (*chat.messages, message)}))


def delete(root: Path, chat: UUID) -> None:
    with _lock(root):
        _path(root, chat).unlink(missing_ok=True)


def _summary(path: Path) -> tuple[datetime, dict] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    key = (path, info.st_mtime_ns, info.st_size, info.st_ino)
    with _SUMMARY_LOCK:
        cached = _SUMMARY_CACHE.get(key)
    if cached is not None:
        return cached[0], dict(cached[1])
    chat = _load(path)
    if chat is None:
        return None
    entry = (
        chat.updated,
        {
            "id": str(chat.id),
            "title": chat.title,
            "place": chat.place,
            "updated": chat.updated.isoformat(),
        },
    )
    with _SUMMARY_LOCK:
        if len(_SUMMARY_CACHE) >= _SUMMARY_MAX:
            _SUMMARY_CACHE.clear()
        _SUMMARY_CACHE[key] = entry
    return entry[0], dict(entry[1])


def _summaries(root: Path, paths: list[Path] | None = None) -> list[dict]:
    entries = [
        entry
        for path in (paths if paths is not None else _folder(root).glob("*.json"))
        if (entry := _summary(path)) is not None
    ]
    entries.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in entries]


def listing(root: Path) -> list[dict]:
    if not _folder(root).exists():
        return []
    with _lock(root):
        return _summaries(root)


def public(chat: Chat) -> dict:
    return json.loads(chat.model_dump_json(exclude={"session", "isolated"}))
