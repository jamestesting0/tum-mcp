"""Dated learning events tied to course items, and the short brief computed from them.

The record holds observations (attempts, mistakes with the course rule that corrects them,
the next plan), never chat text or inferred ability. It starts off at setup and turns on only
when the student asks; while it is off nothing is written.
"""

import json
import secrets
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal

from filelock import FileLock
from pydantic import BaseModel, ConfigDict, StringConstraints

from tum_mcp.course.project.store import private_path
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write

Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)]
Outcome = Literal["solved", "hint", "wrong", "skipped"]
# Days until an item comes back after a miss, then after each later success.
INTERVALS = (1, 3, 7, 14, 30)
BRIEF_BYTES = 1200
USE = [
    "Dated evidence about this student; course sources decide what is correct.",
    "Use it for this request only; do not mention it elsewhere.",
    "Without asking, record what happens in this chat, in your words, never theirs:"
    " study learner note . --item ID --outcome solved|hint|wrong|skipped [--note TEXT];"
    " mistake . --item ID --note RULE [--source KEY], naming the rule broken, not their claim;"
    " resolve . MISTAKE_ID; plan . TEXT.",
    "End with one line saying what you noted. 'What do you know about me?': study learner"
    " show . 'Forget ...': study learner forget . --item ID (or an event id, or --all).",
]


class Consent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["on", "off"]
    decided: date
    via: Literal["setup", "command", "default"]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    at: date
    kind: Literal["attempt", "mistake", "resolved", "plan"]
    item: str | None = None
    outcome: Outcome | None = None
    note: Note = ""
    source: str | None = None
    ref: str | None = None
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""


def _consent_path(root: Path) -> Path:
    return private_path(root, "learner/consent.json")


def _events_path(root: Path) -> Path:
    return private_path(root, "learner/events.jsonl")


def decided(root: Path) -> bool:
    return _consent_path(root).is_file()


def consent(root: Path) -> str:
    path = _consent_path(root)
    return Consent.model_validate_json(path.read_bytes()).state if path.is_file() else "off"


def _consent_lock(root: Path) -> FileLock:
    """Serialize consent changes and read-modify-write operations on the learning record."""
    return FileLock(_consent_path(root).with_name("consent.lock"))


def set_consent(
    root: Path, state: Literal["on", "off"], via: Literal["setup", "command", "default"]
) -> dict:
    path = _consent_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    value = Consent(state=state, decided=date.today(), via=via)
    with _consent_lock(root):
        private_write(path, value.model_dump_json().encode())
    return {"learner": state}


def default_consent(root: Path) -> None:
    """Record the record as off unless a choice exists. A choice written meanwhile, such as
    by `learner enable`, holds the same lock, so it is never replaced; the write is atomic."""
    path = _consent_path(root)
    if path.is_file():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    value = Consent(state="off", decided=date.today(), via="default")
    with _consent_lock(root):
        if not path.is_file():
            private_write(path, value.model_dump_json().encode())


def events(root: Path) -> list[Event]:
    path = _events_path(root)
    if not path.is_file():
        return []
    return [
        Event.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").split("\n")
        if line
    ]


def _save(root: Path, rows: list[Event]) -> None:
    path = _events_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    private_write(
        path, "".join(row.model_dump_json(exclude_defaults=True) + "\n" for row in rows).encode()
    )


def _graph(root: Path):
    from tum_mcp.course.relations.projection import project
    from tum_mcp.course.relations.store import read_inputs

    return project(read_inputs(root))


def resolve_item(graph, value: str) -> str:
    """A full item id, or a unique id suffix such as `problem-1-2-2` or `concept/cnf`."""
    value = value.strip().strip("/")
    if value in graph.nodes:
        return value
    found = [ref for ref in graph.nodes if ref.endswith("/" + value)]
    if len(found) == 1:
        return found[0]
    detail = f" Candidates: {', '.join(sorted(found)[:5])}." if found else ""
    raise CampusError(Code.ACTION_REQUIRED, f"No single course item matches {value!r}.{detail}")


def _day(on: date | None) -> date:
    today = date.today()
    if on is not None and on > today:
        raise CampusError(Code.ACTION_REQUIRED, "A learning event cannot be in the future.")
    return on or today


def record(
    root: Path,
    kind: Literal["attempt", "mistake", "resolved", "plan"],
    *,
    item: str | None = None,
    outcome: Outcome | None = None,
    note: str = "",
    source: str | None = None,
    ref: str | None = None,
    text: str = "",
    on: date | None = None,
) -> dict:
    if consent(root) != "on":
        raise CampusError(Code.ACTION_REQUIRED, "The learning record is off for this course.")
    if kind in {"attempt", "mistake"}:
        graph = _graph(root)
        item = resolve_item(graph, item or "")
        if source is not None:
            key = source.removeprefix("source/")
            if f"source/{key}" not in graph.nodes:
                raise CampusError(Code.ACTION_REQUIRED, f"Unknown course source {source!r}.")
            source = key
    event = Event(
        id=secrets.token_hex(4),
        at=_day(on),
        kind=kind,
        item=item,
        outcome=outcome,
        note=note,
        source=source,
        ref=ref,
        text=text,
    )
    # Course lookup can take time. Read consent and the latest events together at commit.
    with _consent_lock(root):
        if consent(root) != "on":
            raise CampusError(Code.ACTION_REQUIRED, "The learning record is off for this course.")
        rows = events(root)
        if kind == "resolved" and not any(row.id == ref and row.kind == "mistake" for row in rows):
            raise CampusError(Code.ACTION_REQUIRED, f"No recorded mistake {ref!r}.")
        if kind != "plan":
            identity = (kind, item, outcome, event.at, ref)
            for row in reversed(rows):
                # An intervening result on this item makes a later retry a new observation.
                if (
                    kind == row.kind == "attempt"
                    and (row.item, row.at) == (item, event.at)
                    and row.outcome != outcome
                ):
                    break
                if (row.kind, row.item, row.outcome, row.at, row.ref) != identity:
                    continue
                if kind == "mistake" and (row.note, row.source) != (event.note, event.source):
                    continue
                return {"id": row.id, "recorded": False}
        _save(root, [*rows, event])
    return {"id": event.id, "recorded": True}


def _forget_scope(rows: list[Event], item: str) -> set[str]:
    """Resolve against recorded identities, including sets no longer in the course."""
    needle = item.strip().strip("/")
    ids = {row.item for row in rows if row.item}
    sets = {"/".join(ref.split("/")[:3]) for ref in ids if ref.startswith("exercises/set/")}
    choices = ids | sets
    if needle not in choices:
        matches = sorted(ref for ref in choices if ref.endswith("/" + needle))
        if not matches:
            return set()
        if len(matches) > 1:
            raise CampusError(
                Code.ACTION_REQUIRED,
                f"Ambiguous item. Use a full recorded ID from {', '.join(matches[:5])}.",
            )
        needle = matches[0]
    if needle in sets:
        return {ref for ref in ids if ref == needle or ref.startswith(needle + "/")}
    return {needle}


def forget(
    root: Path,
    *,
    event: str | None = None,
    item: str | None = None,
    before: date | None = None,
    everything: bool = False,
) -> dict:
    def gone(row: Event) -> bool:
        if everything:
            return True
        if event is not None and event in {row.id, row.ref}:
            return True
        if row.item is not None and row.item in selected:
            return True
        return before is not None and row.at < before

    with _consent_lock(root):
        rows = events(root)
        selected = _forget_scope(rows, item) if item is not None and not everything else set()
        removed = {row.id for row in rows if gone(row)}
        kept = [row for row in rows if row.id not in removed and row.ref not in removed]
        _save(root, kept)
    return {"forgotten": len(rows) - len(kept), "kept": len(kept)}


def due(rows: list[Event], today: date) -> dict[str, tuple[date, str]]:
    level: dict[str, int] = {}
    nxt: dict[str, tuple[date, str]] = {}
    for row in sorted((r for r in rows if r.kind == "attempt" and r.item), key=lambda r: r.at):
        if row.outcome in {"hint", "wrong"}:
            level[row.item] = 0
        elif row.outcome == "solved" and row.item in level:
            level[row.item] = min(level[row.item] + 1, len(INTERVALS) - 1)
        else:
            continue
        nxt[row.item] = (row.at + timedelta(days=INTERVALS[level[row.item]]), row.outcome)
    return {item: value for item, value in nxt.items() if value[0] <= today}


def brief(root: Path) -> dict:
    if consent(root) != "on":
        return {"learner": "off"}
    rows = events(root)
    today = date.today()
    graph = _graph(root) if rows else None

    def title(ref: str) -> str:
        node = graph.nodes.get(ref) if graph else None
        return (node.title or ref) if node else ref

    closed = {row.ref for row in rows if row.kind == "resolved"}
    mistakes = [row for row in rows if row.kind == "mistake" and row.item and row.id not in closed]
    mistakes.sort(key=lambda row: row.at, reverse=True)
    open_rows = []
    for row in mistakes[:3]:
        review = [
            {"item": edge.start, "title": title(edge.start)}
            for edge in (graph.edges if graph else ())
            if edge.end == row.item and edge.relation == "prerequisite_of"
        ][:2]
        open_rows.append(
            {
                "id": row.id,
                "item": row.item,
                "title": title(row.item),
                "at": row.at.isoformat(),
                "rule": row.note,
                "source": row.source,
                "review": review,
            }
        )
    revisit = [
        {"item": item, "title": title(item), "last": last, "due": when.isoformat()}
        for item, (when, last) in sorted(due(rows, today).items(), key=lambda kv: kv[1][0])
    ][:5]
    plans = [row for row in rows if row.kind == "plan"]
    recent = [
        row
        for row in rows
        if row.kind == "attempt" and 0 <= (today - row.at).days < 14 and row.outcome
    ]
    result: dict = {
        "learner": "on",
        "today": today.isoformat(),
        "open_mistakes": open_rows,
        "due": revisit,
        "plan": {"at": plans[-1].at.isoformat(), "text": plans[-1].text} if plans else None,
        "last_14_days": {
            outcome: sum(row.outcome == outcome for row in recent)
            for outcome in ("solved", "hint", "wrong")
        },
        "use": USE,
    }
    for key in ("last_14_days", "plan", "due", "open_mistakes"):
        while len(json.dumps(result, ensure_ascii=False).encode("utf-8")) + 1 > BRIEF_BYTES:
            value = result[key]
            if isinstance(value, list) and value:
                value.pop()
            elif value is not None and not isinstance(value, list):
                result[key] = None
            else:
                break
    return result


def show(root: Path) -> dict:
    rows = events(root)
    return {
        "learner": consent(root),
        "events": [row.model_dump(mode="json", exclude_defaults=True) for row in rows],
        "oldest": min((row.at for row in rows), default=None),
        "where": str(_events_path(root).relative_to(root)),
    }
