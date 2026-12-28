"""The edit transaction around an Ask agent turn.

Provider edits and lint checks run in a private working copy. Only changed authored
files can be applied, conditional on the original bytes at the time of commit.
"""

import json
import re
import shutil
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from uuid import uuid4

from filelock import FileLock
from pydantic import ValidationError

from tum_mcp.course.project.paths import APP
from tum_mcp.course.project.store import (
    PRIVATE,
    Write,
    apply,
    confined,
    digest,
    private_path,
    read_bytes,
)
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write

AUTHORED = tuple(f"{APP}/{folder}" for folder in ("study", "exercises", "exam", "lectures"))
PROTECTED = ("AGENTS.md", f"{PRIVATE}/course.md", f"{PRIVATE}/state.json", f"{PRIVATE}/github.json")
KEEP = 20


@dataclass(slots=True)
class Snapshot:
    authored: dict[str, bytes] = field(default_factory=dict)
    protected: dict[str, bytes | None] = field(default_factory=dict)


def _authored(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for folder in AUTHORED:
        base = confined(root, folder)
        if base.is_dir():
            for path in sorted(base.rglob("*")):
                if path.is_file() and not path.is_symlink():
                    files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


def snapshot(root: Path) -> Snapshot:
    return Snapshot(_authored(root), {name: read_bytes(confined(root, name)) for name in PROTECTED})


def changed(root: Path, before: Snapshot) -> dict[str, tuple[bytes | None, bytes | None]]:
    after = _authored(root)
    return {
        name: (before.authored.get(name), after.get(name))
        for name in sorted(set(before.authored) | set(after))
        if before.authored.get(name) != after.get(name)
    }


def revert_protected(root: Path, before: Snapshot) -> list[str]:
    reverted = []
    for name, body in before.protected.items():
        path = confined(root, name)
        if read_bytes(path) != body:
            if body is None:
                path.unlink(missing_ok=True)
            else:
                private_write(path, body)
            reverted.append(name)
    return reverted


def restore(root: Path, changes: dict[str, tuple[bytes | None, bytes | None]]) -> None:
    apply(root, tuple(Write(name, after, before) for name, (before, after) in changes.items()))


def _items(items: Iterable[str], names: Iterable[str]) -> list[str]:
    """Match split documents and manifests to the review collector's routes."""
    prefixes = set()
    for name in names:
        path = PurePosixPath(name)
        stem = path.stem
        match path.parts:
            case ("app", "study", "units", _):
                prefixes.add(f"study/{stem}")
            case ("app", "exercises", group, _):
                prefixes.add(f"exercises/{group}/{stem}")
            case ("app", "exam", "concepts", _):
                prefixes.add("exam/sheet")
            case ("app", "exam", "patterns", _):
                prefixes.add(f"exam/pattern/{stem}")
            case ("app", "exam", "mocks", _):
                prefixes.add(f"exam/mock/{stem}")
            case ("app", "lectures", "lectures", _):
                prefixes.add(f"lecture/{stem}")
            case ("app", workspace, *_):
                prefixes.add("lecture" if workspace == "lectures" else workspace)
    return [
        key
        for key in items
        if any(key == route or key.startswith(route + "/") for route in prefixes)
    ]


def problems(root: Path, names: Iterable[str]) -> dict[str, dict[str, str]]:
    """The blocking lint problems of the items behind the named files, per item.

    Each problem is keyed by its flag and place rather than its wording, so a problem that was
    there before the edit is recognised after it even when the edited text changed.
    """
    name_list = list(names)
    if not name_list:
        return {}
    from tum_mcp.course.checks.answers import verify
    from tum_mcp.course.cli import lint_item
    from tum_mcp.course.ledger.coverage import read_ledger
    from tum_mcp.course.review import loop
    from tum_mcp.course.review.models import COURSE_WIDE_FLAGS, INVARIANT_FLAGS

    context = loop.load(root, answer_scope=(), include_course_map=False, include_media=False)
    keys = _items(context.items, name_list)
    if not keys:
        return {}
    context.answer_keys = verify(root, {key: context.items[key] for key in keys})
    ledger = read_ledger(root)
    outcomes = {o.key for s in ledger.sources for o in s.outcomes} if ledger else None
    found: dict[str, dict[str, str]] = {}
    for key in keys:
        result = lint_item(root, context, key, outcomes)
        current = {
            f"{flag['flag']} at {flag['item']}": str(flag.get("detail", flag["flag"]))
            for flag in result["flags"]
            if flag["flag"] in INVARIANT_FLAGS and flag["flag"] not in COURSE_WIDE_FLAGS
        }
        current |= {problem: problem for problem in result["plan"]["problems"]}
        if (answer := result["answer_key"]) and not answer["passed"]:
            current["answer key"] = json.dumps(answer, ensure_ascii=False)[:500]
        found[key] = current
    return found


@contextmanager
def working_copy(root: Path, before: Snapshot) -> Iterator[Path]:
    """The live Claude process keeps this cwd between turns."""
    work = private_path(root, "agent/working")
    work.mkdir(parents=True, mode=0o700, exist_ok=True)
    leftover = work.parent / f"interrupted-{uuid4().hex}"
    for path in work.iterdir():
        leftover.mkdir(mode=0o700, exist_ok=True)
        path.rename(leftover / path.name)
    try:
        extra = {
            name: read_bytes(confined(root, name))
            for name in (
                "app/terms.json",
                ".tum-mcp/coverage.json",
                ".tum-mcp/progress-continuity.json",
            )
        }
        for name, body in (before.authored | before.protected | extra).items():
            if body is not None:
                target = confined(work, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(body)
        yield work
    finally:
        for path in work.iterdir():
            if path.is_symlink() or not path.is_dir():
                path.unlink()
            else:
                shutil.rmtree(path)


def check_candidate(
    work: Path, changes: dict[str, tuple[bytes | None, bytes | None]]
) -> tuple[str | None, bool]:
    """Project and lint the candidate. A baseline never rewrites the student's files."""
    from tum_mcp.course.app.build import current_data

    try:
        current_data(work)
    except CampusError as error:
        return error.message, False
    except ValueError as error:
        return str(error)[:2000], False
    try:
        try:
            for name, (old, _) in changes.items():
                _put(confined(work, name), old)
            before = problems(work, changes)
        finally:
            for name, (_, new) in changes.items():
                _put(confined(work, name), new)
        after = problems(work, changes)
    except (CampusError, OSError, ValueError):
        return "The changed items could not be checked.", True
    lines = [
        f"{key}: {detail}"
        for key, current in after.items()
        for signature, detail in current.items()
        if signature not in before.get(key, {})
    ]
    return "\n".join(lines)[:2000] or None, True


def commit(root: Path, changes: dict[str, tuple[bytes | None, bytes | None]]) -> str | None:
    """Check only the changed paths under the same lock as normal course builds."""
    from tum_mcp.course.app.build import _build_locked

    writes = tuple(Write(name, old, new) for name, (old, new) in changes.items())
    with FileLock(str(private_path(root, "update.lock"))):
        apply(root, writes)
        try:
            _build_locked(root)
        except (CampusError, OSError, ValueError) as error:
            restore(root, changes)
            return error.message if isinstance(error, CampusError) else str(error)[:2000]
    return None


def _put(path: Path, body: bytes | None) -> None:
    if body is None:
        path.unlink(missing_ok=True)
    else:
        path.write_bytes(body)


def rebuild(root: Path) -> str | None:
    """Builds the local app; returns the build error a student or agent can act on."""
    from tum_mcp.course.app.build import build

    try:
        build(root, publish=False)
    except CampusError as error:
        return error.message
    except ValidationError as error:
        return str(error)[:2000]
    return None


def _titles(body: bytes | None) -> dict[str, str]:
    try:
        value = json.loads(body) if body else {}
    except json.JSONDecodeError:
        return {}
    blocks = value.get("blocks") if isinstance(value, dict) else None
    if isinstance(blocks, list):
        return {
            json.dumps(block, sort_keys=True): block.get("title") or value.get("title", "")
            for block in blocks
            if isinstance(block, dict)
        }
    return {"": value.get("title", "")} if isinstance(value, dict) else {}


def practice_summary(changes: dict[str, tuple[bytes | None, bytes | None]]) -> str:
    """Describe a practice-only edit by the question the student can find."""
    if len(changes) != 1:
        return ""
    name, (before, after) = next(iter(changes.items()))
    if not name.startswith(f"{APP}/study/units/") or not before or not after:
        return ""
    old, new = json.loads(before), json.loads(after)
    previous, current = old.pop("questions", []), new.pop("questions", [])
    if old != new or len(previous) != len(current):
        return ""
    numbers = [
        str(i)
        for i, pair in enumerate(zip(previous, current, strict=True), 1)
        if pair[0] != pair[1]
    ]
    if not numbers:
        return ""
    label = (
        f"practice question {numbers[0]}"
        if len(numbers) == 1
        else f"{len(numbers)} practice questions"
    )
    title = new.get("title", "")
    return f"Updated {label} in {title}." if 0 < len(title) <= 100 else f"Updated {label}."


def change_summary(changes: dict[str, tuple[bytes | None, bytes | None]], text: str) -> str:
    if summary := practice_summary(changes):
        return summary
    for line in text.splitlines():
        if (
            line.startswith("Updated")
            and len(line) <= 160
            and not re.search(r"file:|\.json|://|\]\(|(?:^|\s)[/`]|[a-z]:\\", line, re.I)
        ):
            return line
    return ""


def sections(changes: dict[str, tuple[bytes | None, bytes | None]]) -> list[str]:
    names: list[str] = []
    for before, after in changes.values():
        old, new = _titles(before), _titles(after)
        if new == old and new and after and "" not in new:
            # Practice-only edits have no changed teaching section.
            new = {"": json.loads(after).get("title", "")}
        for title in [title for key, title in new.items() if key not in old] or list(new.values()):
            if title and title not in names:
                names.append(title)
    return names[:6]


def _folder(root: Path) -> Path:
    return private_path(root, "agent/snapshots")


def record(root: Path, changes: dict[str, tuple[bytes | None, bytes | None]]) -> str:
    edit = uuid4().hex
    folder = _folder(root) / edit
    folder.mkdir(mode=0o700, parents=True)
    manifest = {}
    for index, (name, (before, after)) in enumerate(changes.items()):
        if before is not None:
            private_write(folder / f"{index}.bin", before)
        manifest[name] = {
            "file": f"{index}.bin" if before is not None else None,
            "after": digest(after) if after is not None else None,
        }
    private_write(folder / "manifest.json", json.dumps(manifest).encode())
    edits = sorted(_folder(root).iterdir(), key=lambda path: path.stat().st_mtime, reverse=True)
    for old in edits[KEEP:]:
        if not (old / "pending").exists():
            shutil.rmtree(old, ignore_errors=True)
    return edit


def recover_failed_turn(root: Path, changes: dict[str, tuple[bytes | None, bytes | None]]) -> str:
    """Keep the candidate for recovery without writing any live content."""
    backup = record(root, {name: (new, old) for name, (old, new) in changes.items()})
    return f"\n\nRecovery copy in .tum-mcp/agent/snapshots/{backup}."


def _manifest(root: Path, edit: str) -> dict | None:
    if not edit.isalnum():
        return None
    try:
        return json.loads((_folder(root) / edit / "manifest.json").read_bytes())
    except (OSError, json.JSONDecodeError):
        return None


def _fingerprint(body: bytes | None) -> str | None:
    return digest(body) if body is not None else None


def undone(root: Path, edit: str) -> bool:
    """The snapshot is authoritative even when saving the chat was interrupted."""
    if not edit.isalnum():
        return False
    folder = _folder(root) / edit
    pending = read_bytes(folder / "pending")
    return pending == b"redo" if pending else (folder / "undone").exists()


def _eligible(root: Path, edit: str, *, redo: bool) -> bool:
    manifest = _manifest(root, edit)
    if not manifest or undone(root, edit) != redo:
        return False
    pending = (_folder(root) / edit / "pending").exists()
    source, target = ("before", "after") if redo else ("after", "before")
    for name, entry in manifest.items():
        current = _fingerprint(read_bytes(confined(root, name)))
        if current != entry[source] and not (pending and current == entry[target]):
            return False
    return True


def undoable(root: Path, edit: str) -> bool:
    return _eligible(root, edit, redo=False)


def redoable(root: Path, edit: str) -> bool:
    return _eligible(root, edit, redo=True)


def _transition(root: Path, edit: str, *, redo: bool) -> None:
    action = "Redo" if redo else "Undo"
    manifest = _manifest(root, edit)
    if not manifest or undone(root, edit) != redo:
        raise CampusError(Code.STALE_RESULT, f"{action} is no longer available.")
    folder = _folder(root) / edit
    pending = folder / "pending"
    retry = pending.exists()
    writes = []
    for index, (name, entry) in enumerate(manifest.items()):
        current = read_bytes(confined(root, name))
        source = entry["before" if redo else "after"]
        filename = entry["redo" if redo else "file"]
        target = (folder / filename).read_bytes() if filename else None
        if not redo and not retry:
            entry["before"] = _fingerprint(target)
        if _fingerprint(target) != entry["after" if redo else "before"]:
            raise CampusError(Code.WORKSPACE_CONFLICT, "The recovery copy changed.")
        if retry and current == target:
            continue
        if _fingerprint(current) != source:
            raise CampusError(Code.STALE_RESULT, f"The page changed. {action} is closed.")
        if not redo and not retry:
            entry["redo"] = f"{index}.after" if current is not None else None
            if current is not None:
                private_write(folder / entry["redo"], current)
        writes.append(Write(name, current, target))
    if not retry:
        private_write(folder / "manifest.json", json.dumps(manifest).encode())
        private_write(pending, action.lower().encode())
    apply(root, tuple(writes))
    if error := rebuild(root):
        raise CampusError(Code.WORKSPACE_CONFLICT, f"Retry {action} to finish rebuilding. {error}")
    if redo:
        (folder / "undone").unlink(missing_ok=True)
    else:
        private_write(folder / "undone", b"")
    pending.unlink()


def undo(root: Path, edit: str) -> None:
    _transition(root, edit, redo=False)


def redo(root: Path, edit: str) -> None:
    _transition(root, edit, redo=True)
