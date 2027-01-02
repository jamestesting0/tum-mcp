"""The preview's Ask agent endpoints: provider connection, chats and streamed turns.

Same-origin like the comment API, plus a per-start token in a custom header, because these
endpoints start an agent that can edit the course. Turns stream as newline-delimited JSON.
"""

import contextlib
import json
import secrets
import threading
import time
import webbrowser
from collections.abc import Callable
from concurrent.futures import Future
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Literal
from uuid import UUID

from filelock import FileLock, Timeout
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from tum_mcp.course.app import ask_antigravity, ask_edits, ask_media, ask_runtime, ask_threads
from tum_mcp.course.app.ask_context import (
    ANCHOR,
    MediaContext,
    View,
    location,
    packet,
    previous_media_state,
    resolve_media,
    resolve_target,
)
from tum_mcp.course.app.ask_dictation import MAX_BYTES, Dictation
from tum_mcp.course.app.comment_api import reply, same_origin
from tum_mcp.course.project.store import private_path
from tum_mcp.errors import CampusError, Code

PREFIX = "/_study/agent/"
HEADER = "X-Ask-Token"
IDLE = 600  # seconds a chat's live Claude process may wait for the next message
CHECKED = 60  # seconds the sign-in checks are reused
LIVE = 3  # live Claude processes kept at most, the most recently used


_DICTATED_TURN = (
    "This message includes dictation. Use the attached material and conversation to resolve "
    "sound-alikes, course terms, false starts and repetitions. Respect explicit corrections. "
    "Answer the intended question directly when clear. If a correction matters, state "
    "your assumption briefly. Never silently change numbers, units, signs, negations or edit "
    "targets. If plausible readings would change the answer or action, ask one focused question "
    "before solving or editing. Apply this guidance to this message only."
)


class Send(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chat: UUID | None = None
    text: str = Field(min_length=1, max_length=8000)
    dictated: bool = Field(default=False, strict=True)
    anchor: dict | None = None
    media: MediaContext | None = None
    view: View = View()
    place: str = Field(default="", max_length=200)
    scope: Literal["selection", "section", "audio", "video"] = "selection"
    quote: str = Field(default="", max_length=2000)
    section: str = Field(default="", max_length=200)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: ask_runtime.Provider
    model: str = Field(max_length=100)
    effort: str = Field(max_length=20)


class Account(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: ask_runtime.Profile


class Connect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: ask_runtime.Provider
    key: str | None = Field(default=None, max_length=300)


class Service:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.token = secrets.token_urlsafe(32)
        self.dictation = Dictation()
        self.codex: dict[str, ask_runtime.Codex] = {}
        self.antigravity = ask_antigravity.Account()
        self.turns: dict[
            UUID,
            ask_runtime.ClaudeTurn
            | ask_runtime.CodexTurn
            | ask_runtime.CursorTurn
            | ask_antigravity.Turn,
        ] = {}
        self.claude: dict[UUID, ask_runtime.ClaudeSession] = {}
        self.active: str | None = None
        self.checked: tuple[float, dict[str, dict]] | None = None
        self._checked_gen = 0
        self._refreshing = False
        self.warmed = False
        self.lock = threading.Lock()
        self._providers_lock = threading.Lock()
        self._stop = threading.Event()
        threading.Thread(target=self._reap, daemon=True).start()

    def _reap(self) -> None:
        while not self._stop.wait(60):
            self._trim()
            self.dictation.reap()

    def close(self) -> None:
        self._stop.set()
        self.dictation.close()
        with self.lock:
            turns = list(self.turns.values())
            claudes = list(self.claude.values())
            self.claude.clear()
            codexes = list(self.codex.values())
            self.codex.clear()
        for turn in turns:
            with contextlib.suppress(Exception):
                turn.interrupt()
        for live in claudes:
            with contextlib.suppress(Exception):
                live.close()
        for server in codexes:
            with contextlib.suppress(Exception):
                server.close()

    def _trim(self, keep: UUID | None = None) -> None:
        """Closes live Claude processes that went idle, and the oldest beyond the limit."""
        with self.lock:
            ordered = sorted(self.claude.items(), key=lambda item: item[1].used, reverse=True)
            now = time.monotonic()
            for index, (chat, live) in enumerate(ordered):
                busy = chat in self.turns or chat == keep
                if not busy and (index >= LIVE or now - live.used > IDLE or not live.alive()):
                    del self.claude[chat]
                    threading.Thread(target=live.close, daemon=True).start()

    def close_claude(self) -> None:
        """Closes the idle live Claude processes; a running turn finishes on its own."""
        with self.lock:
            idle = [chat for chat in self.claude if chat not in self.turns]
            sessions = [self.claude.pop(chat) for chat in idle]
        for live in sessions:
            live.close()

    def codex_server(self, profile: str = "codex-subscription") -> ask_runtime.Codex:
        name = ask_runtime.CODEX_HOMES.get(profile, "codex")
        with self.lock:
            server = self.codex.get(name)
            if server is None or not server.alive():
                if server is not None:
                    self.codex.pop(name, None)
                    server.close()
                server = self.codex[name] = ask_runtime.Codex(name)
            return server

    def _codex_status(self) -> dict:
        if not ask_runtime.shutil.which("codex"):
            return {"installed": False, "connected": False}
        try:
            return self.codex_server().status()
        except CampusError:
            return {"installed": True, "connected": False}

    def _invalidate_checked(self) -> None:
        with self.lock:
            self._checked_gen += 1
            self.checked = None

    def _refresh_providers_async(self) -> None:
        with self.lock:
            if self._refreshing:
                return
            self._refreshing = True

        def refresh() -> None:
            try:
                with contextlib.suppress(Exception):
                    self._providers(fresh=False)
            finally:
                with self.lock:
                    self._refreshing = False

        threading.Thread(target=refresh, daemon=True).start()

    def _providers(self, fresh: bool, *, allow_stale: bool = False) -> dict[str, dict]:
        """Each CLI's sign-in, asked in parallel and reused for a minute; account changes made
        here clear it, and the sign-in wait asks fresh."""
        checked = self.checked
        if not fresh and checked is not None:
            if time.monotonic() - checked[0] < CHECKED:
                return checked[1]
            if allow_stale:
                self._refresh_providers_async()
                return checked[1]

        with self._providers_lock:
            checked = self.checked
            if not fresh and checked is not None and time.monotonic() - checked[0] < CHECKED:
                return checked[1]
            with self.lock:
                gen = self._checked_gen

            def start_probe[Result](check: Callable[[], Result]) -> Future[Result]:
                result: Future[Result] = Future()

                def probe() -> None:
                    try:
                        result.set_result(check())
                    except BaseException as error:
                        result.set_exception(error)

                threading.Thread(target=probe, daemon=True).start()
                return result

            claude = start_probe(ask_runtime.claude_status)
            codex = start_probe(self._codex_status)
            cursor = start_probe(ask_runtime.cursor_status)
            antigravity = start_probe(self.antigravity.status)
            providers = {
                "claude": claude.result(),
                "codex": codex.result(),
                "cursor": cursor.result(),
                "antigravity": antigravity.result(),
            }
            with self.lock:
                if self._checked_gen == gen:
                    self.checked = (time.monotonic(), providers)
            return providers

    def status(self, *, fresh: bool = False, allow_stale: bool = False) -> dict:
        providers = self._providers(fresh, allow_stale=allow_stale)
        claude, codex, cursor = providers["claude"], providers["codex"], providers["cursor"]
        # Each signed-in account is a profile; the student switches between them in the app.
        profiles = [
            {"id": "claude-subscription", "provider": "claude", "method": claude.get("method")}
            if claude["connected"]
            else None,
            {"id": "claude-key", "provider": "claude", "method": "API key"}
            if claude["installed"] and ask_runtime.has_key()
            else None,
            {"id": "codex-subscription", "provider": "codex", "method": codex.get("method")}
            if codex["connected"]
            else None,
            {"id": "codex-key", "provider": "codex", "method": "API key"}
            if codex["installed"] and ask_runtime.has_codex_key()
            else None,
            {"id": "cursor-subscription", "provider": "cursor", "method": cursor.get("method")}
            if cursor["connected"]
            else None,
            {"id": "cursor-key", "provider": "cursor", "method": "API key"}
            if cursor["installed"] and ask_runtime.has_cursor_key()
            else None,
            {"id": "antigravity-subscription", "provider": "antigravity", "method": "Google"}
            if providers["antigravity"]["connected"]
            else None,
        ]
        profiles = [profile for profile in profiles if profile]
        active = next(
            (item for item in profiles if item["id"] == ask_runtime.chosen()),
            profiles[0] if profiles else None,
        )
        provider = active["provider"] if active else None
        should_warm = False
        with self.lock:
            if not self.warmed:
                self.warmed = True
                should_warm = True
        if should_warm:
            # The other accounts' model menus load in the background, so a switch shows at once.
            others = [item for item in profiles if item is not active]
            threading.Thread(target=self._warm, args=(others,), daemon=True).start()
        return {
            "token": self.token,
            "provider": provider,
            "profile": active["id"] if active else None,
            "profiles": profiles,
            "providers": providers,
            "options": self.options(provider, active["id"]) if active else None,
        }

    def _warm(self, profiles: list[dict]) -> None:
        for item in profiles:
            self.models(item["provider"], item["id"])

    def models(self, provider: ask_runtime.Provider, profile: str | None = None) -> list[dict]:
        if provider == "claude":
            return ask_runtime.claude_models()
        if provider == "cursor":
            return ask_runtime.cursor_models(key=profile == "cursor-key")
        if provider == "antigravity":
            return self.antigravity.models
        try:
            return self.codex_server(profile or "codex-subscription").models()
        except CampusError:
            return []

    def options(self, provider: ask_runtime.Provider, profile: str | None = None) -> dict | None:
        models = self.models(provider, profile)
        return ask_runtime.options(provider, models) if models else None

    def settings(self, request: Settings) -> dict | None:
        chosen = ask_runtime.chosen() or ""
        profile = chosen if chosen.startswith(request.provider) else None
        model = next(
            (
                item
                for item in self.models(request.provider, profile)
                if item["id"] == request.model
            ),
            None,
        )
        # A model without effort levels (Cursor's Auto) takes no effort.
        if model is None or request.effort not in (model["efforts"] or [""]):
            raise ValueError("unknown model or effort")
        ask_runtime.prefer(request.provider, request.model, request.effort, model.get("family", ""))
        return self.options(request.provider, profile)

    def connect(self, request: Connect) -> dict:
        self._invalidate_checked()
        url = None
        if request.provider == "antigravity":
            if request.key is not None:
                raise ValueError("Antigravity uses Google sign-in")
            self.antigravity.connect()
            self._invalidate_checked()
            return {"pending": False, "url": None}
        if request.provider == "claude":
            if request.key:
                ask_runtime.save_key(request.key)
            else:
                ask_runtime.claude_login()
        elif request.provider == "cursor":
            if request.key:
                ask_runtime.save_cursor_key(request.key)
            else:
                ask_runtime.cursor_login()
        else:
            profile = "codex-key" if request.key else "codex-subscription"
            url = self.codex_server(profile).sign_in(request.key)
            if request.key:
                ask_runtime.mark_codex_key(True)
        if url:
            webbrowser.open(url)
        # A saved key is ready at once. A browser sign-in becomes active only when the app sees
        # it finish, so an abandoned sign-in never changes the account in use.
        if request.key:
            ask_runtime.choose(f"{request.provider}-key")
        return {"pending": not request.key, "url": url}

    def switch(self, profile: ask_runtime.Profile) -> dict:
        """Makes another signed-in account active and returns the new status.

        A switch changes no sign-in, so the cached checks stay; idle Claude processes close in
        the background, and a running one restarts on its next message.
        """
        threading.Thread(target=self.close_claude, daemon=True).start()
        ask_runtime.choose(profile)
        return self.status()

    def disconnect(self, profile: ask_runtime.Profile) -> None:
        self._invalidate_checked()
        self.close_claude()
        if profile == "claude-key":
            ask_runtime.forget_key()
        elif profile == "claude-subscription":
            ask_runtime.claude_logout()
        elif profile == "cursor-key":
            ask_runtime.forget_cursor_key()
        elif profile == "cursor-subscription":
            ask_runtime.cursor_logout()
        elif profile == "antigravity-subscription":
            self.antigravity.disconnect()
        else:
            self.codex_server(profile).sign_out()
            if profile == "codex-key":
                ask_runtime.mark_codex_key(False)
        if ask_runtime.chosen() == profile:
            ask_runtime.choose(None)

    def _turn(
        self,
        provider: ask_runtime.Provider,
        chat: ask_threads.Chat,
        prompt: str,
        work: Path,
        before: ask_edits.Snapshot,
        changes: ask_antigravity.Changes,
    ):
        chosen = self.options(provider, self.active) or {}
        model, effort = chosen.get("model", ""), chosen.get("effort", "")
        if provider == "antigravity":
            return ask_antigravity.Turn(work, before, changes, chat.session, prompt, model, effort)
        if provider == "cursor":
            # A Cursor model runs as the variant for the chosen effort (claude-opus-5-5-high).
            item = next((m for m in chosen.get("models", []) if m["id"] == model), {})
            model = item.get("variants", {}).get(effort, model)
            return ask_runtime.CursorTurn(
                work, chat.session or None, prompt, model, key=self.active == "cursor-key"
            )
        if provider == "codex":
            return ask_runtime.CodexTurn(
                self.codex_server(self.active or "codex-subscription"),
                work,
                chat.session or None,
                prompt,
                model,
                effort,
            )
        key = self.active == "claude-key"
        with self.lock:
            live = self.claude.get(chat.id)
            if live and (not live.alive() or live.choice != (model, effort, key)):
                threading.Thread(target=live.close, daemon=True).start()
                live = None
            if live is None:
                live = ask_runtime.ClaudeSession(work, chat.session or None, model, effort, key=key)
                self.claude[chat.id] = live
        self._trim(keep=chat.id)
        return ask_runtime.ClaudeTurn(live, prompt)

    def _moved(self, chat: ask_threads.Chat, provider: str) -> bool:
        """Whether the chat's agent session cannot follow it to the active account.

        Claude's subscription and key share one home, so a session resumes under either; each
        Codex and Cursor account keeps its sessions apart.
        """
        if chat.provider != provider or (chat.session and not chat.isolated):
            return True
        return provider != "claude" and (chat.profile or f"{provider}-subscription") != self.active

    def send(self, request: Send):
        lock = FileLock(str(private_path(self.root, "agent/edit.lock")), timeout=0)
        try:
            lock.acquire()
        except Timeout:
            yield {"type": "error", "text": "Another Ask agent turn is running in this course."}
            return
        try:
            yield from self._send(request)
        finally:
            lock.release()

    def _send(self, request: Send):
        state = self.status(allow_stale=True)
        provider, self.active = state["provider"], state["profile"]
        if provider is None:
            raise CampusError(Code.AUTH_REQUIRED, "Connect an account first.")
        # Legacy passage anchors carry their own quote. New clients send an owner
        # and a separate optional quote. The comment model still requires a label.
        resolved = None
        anchor = None
        if request.anchor:
            try:
                legacy = "quote" in request.anchor
                anchor = ANCHOR.validate_python(
                    request.anchor
                    if legacy
                    else {**request.anchor, "quote": request.quote or request.section}
                )
            except ValidationError as exc:
                raise CampusError(
                    Code.STALE_RESULT, "Select the material again or remove the attachment."
                ) from exc
            if not legacy:
                resolved = resolve_target(self.root, anchor, request.view)
        if request.chat:
            chat = ask_threads.read(self.root, request.chat)
            first = not chat.messages or self._moved(chat, provider)
            if provider == "antigravity" and not chat.session:
                first = True
        else:
            chat = ask_threads.create(
                self.root,
                provider,
                title=request.text,
                place=request.place,
                route=request.view.route,
                anchor=request.anchor,
            )
            first = True
        if self._moved(chat, provider):
            chat = chat.model_copy(update={"provider": provider, "session": ""})
            with self.lock:
                stale = self.claude.pop(chat.id, None)
            if stale is not None:
                threading.Thread(target=stale.close, daemon=True).start()
        chat = chat.model_copy(update={"profile": self.active or "", "isolated": True})
        # A follow-up repeats no context it already sent: a new selection, section in view, or
        # updated Audio/Video moment gets a brief packet, and the exact same moment gets none.
        section = request.scope == "section"
        if request.media:
            ask_media.check_revision(self.root, request.media)
        resolved_media = resolve_media(self.root, request.media) if request.media else None
        if resolved_media is not None:
            where = resolved_media.signature
            prev = previous_media_state(chat.context)
            if request.media and request.media.revision:
                where = json.dumps({**json.loads(where), "revision": request.media.revision})
                if prev and prev.get("revision") != request.media.revision:
                    prev = None
            prev_window = (
                (
                    str(prev["media"]),
                    str(prev.get("stem", "")),
                    str(prev.get("chapter", "")),
                    prev.get("index"),
                    str(prev.get("beat", "")),
                    prev.get("cue"),
                )
                if prev is not None
                else None
            )
            same_window = prev_window == resolved_media.window_key
            same_source = (
                prev is not None
                and str(prev.get("media", "")) == resolved_media.kind
                and str(prev.get("stem", "")) == resolved_media.stem
                and str(prev.get("source", "")) == resolved_media.source_label
            )
            has_quote = bool(request.quote)
            if first:
                context = packet(
                    self.root,
                    None,
                    request.view,
                    [],
                    resolved_media=resolved_media,
                    quote=request.quote,
                )
            elif has_quote or where != chat.context:
                context = packet(
                    self.root,
                    None,
                    request.view,
                    [],
                    resolved_media=resolved_media,
                    quote=request.quote,
                    brief=True,
                    include_media_window=has_quote or not same_window,
                    include_media_source=not same_source,
                )
            else:
                context = ""
            chat = chat.model_copy(update={"context": where})
        else:
            where = location(anchor) if anchor else ""
            if anchor and (
                state_fields := request.view.model_dump(
                    exclude_defaults=True, exclude={"route", "draft"}
                )
            ):
                where = json.dumps([where, state_fields], sort_keys=True)
            if first:
                context = packet(
                    self.root,
                    anchor,
                    request.view,
                    [],
                    resolved=resolved,
                    section=section,
                    quote=request.quote,
                )
            elif anchor and not (section and where == chat.context):
                context = packet(
                    self.root,
                    anchor,
                    request.view,
                    [],
                    resolved=resolved,
                    section=section,
                    quote=request.quote,
                    brief=True,
                )
            else:
                context = ""
            if anchor:
                chat = chat.model_copy(update={"context": where})
        # A per-turn hint goes to every provider, including follow-ups without a new packet.
        # Only the student's own wording belongs in the message, title and saved history.
        hint = _DICTATED_TURN if request.dictated else ""
        prompt = "\n\n".join(part for part in (context, hint, request.text) if part)
        if first and chat.messages:
            prompt = f"{_history(chat)}\n\n{prompt}"
        target = {}
        if request.media and request.media.revision:
            try:
                target = ask_media.targets(self.root, request.media)
                if request.quote and request.media.kind == "audio":
                    line = target.get("options", {}).get("sentence", {}).get("old", "")
                    if " ".join(request.quote.split()) not in " ".join(line.split()):
                        target = {}
            except (CampusError, OSError, ValueError, KeyError, TypeError, IndexError):
                target = {}
            prompt += ask_media.instruction(target)
        now = datetime.now(UTC)
        saved_kind: Literal["", "selection", "section", "audio", "video"] = ""
        saved_quote = ""
        saved_section = ""
        if resolved_media is not None:
            saved_kind = resolved_media.kind
            saved_quote = request.quote
            saved_section = request.section
        elif anchor is not None:
            saved_kind = "section" if section else "selection"
            saved_quote = (request.quote or anchor.quote) if not section else ""
            saved_section = request.section
        chat = ask_threads.append(
            self.root,
            chat,
            ask_threads.Message(
                role="student",
                text=request.text,
                at=now,
                quote=saved_quote,
                section=saved_section,
                context_kind=saved_kind,
            ),
        )
        yield {"type": "chat", "id": str(chat.id)}
        before = ask_edits.snapshot(self.root)
        with ask_edits.working_copy(self.root, before) as work:
            yield from self._run(chat, provider, prompt, work, before, target)

    def _run(
        self,
        chat: ask_threads.Chat,
        provider: str,
        prompt: str,
        work: Path,
        before: ask_edits.Snapshot,
        target: dict,
    ):
        log = WorkLog()
        text, error = "", None
        changes: dict[str, tuple[bytes | None, bytes | None]] = {}
        media_edit = ""
        reverted: list[str] = []
        for attempt in range(2):
            turn = self._turn(provider, chat, prompt, work, before, changes)
            with self.lock:
                self.turns[chat.id] = turn
            try:
                if turn.session != chat.session:
                    chat = ask_threads.save(
                        self.root, chat.model_copy(update={"session": turn.session})
                    )
                for event in ask_runtime.stream(turn.events()):
                    if event["type"] == "final":
                        text = event["text"]
                    elif event["type"] == "error":
                        error = event["text"]
                    else:
                        yield log.take(event)
            finally:
                with self.lock:
                    self.turns.pop(chat.id, None)
            # Some CLIs name the session only once the turn starts.
            if turn.session and turn.session != chat.session:
                chat = ask_threads.save(
                    self.root, chat.model_copy(update={"session": turn.session})
                )
            if isinstance(turn, ask_antigravity.Turn):
                if not error:
                    try:
                        changes = turn.commit()
                    except CampusError as conflict:
                        error = conflict.message
            else:
                reverted.extend(ask_edits.revert_protected(work, before))
                changes = ask_edits.changed(work, before)
            if (
                not error
                and target
                and text.strip().startswith(("{", "```json"))
                and '"replacement"' in text
                and '"target"' in text
            ):
                if changes:
                    error = (
                        "A page and a recording cannot be changed together. Neither was changed."
                    )
                else:
                    try:
                        proposal = text.strip().removeprefix("```json").removesuffix("```").strip()
                        media_edit = ask_media.propose(
                            self.root,
                            chat.id,
                            provider,
                            target,
                            proposal,
                            profile=chat.profile,
                            settings=self.options(provider, chat.profile),
                        )
                        text = "Proposed recording change"
                    except (CampusError, ValueError, OSError, KeyError, IndexError, TypeError):
                        error = "Select the exact sentence or label again. Nothing changed."
                changes = {}
                break
            if error or not changes:
                if error and changes:
                    error += ask_edits.recover_failed_turn(self.root, changes)
                break
            yield log.take({"type": "status", "text": "Checking the edit", "after": True})
            problem, checks = ask_edits.check_candidate(work, changes)
            if problem is None:
                try:
                    problem = ask_edits.commit(self.root, changes)
                    checks = False
                except CampusError as conflict:
                    error = conflict.message + ask_edits.recover_failed_turn(self.root, changes)
                    break
            if problem is None:
                break
            if attempt == 1:
                failed = "pass the course checks" if checks else "build"
                changes, error = {}, f"The edit did not {failed}, so it was undone: {problem[:300]}"
                break
            yield log.take({"type": "status", "text": "Fixing the edit"})
            prompt = (
                f"The course checks found problems your edit introduced. Fix them:\n{problem}"
                if checks
                else f"The app build failed after your edit. Fix it:\n{problem}"
            )
        change = None
        if changes and not error:
            edit = ask_edits.record(self.root, changes)
            change = ask_threads.Change(
                id=edit,
                sections=tuple(ask_edits.sections(changes)),
                summary=ask_edits.change_summary(changes, text),
            )
        if reverted:
            yield log.take(
                {"type": "status", "text": "Kept protected course files unchanged", "after": True}
            )
        message = ask_threads.Message(
            role="agent",
            text=error or text or "No answer.",
            at=datetime.now(UTC),
            change=change,
            media_edit=media_edit,
            log=log.finish(text),
            worked=log.worked,
        )
        ask_threads.append(self.root, chat, message)
        yield {"type": "message", "message": json.loads(message.model_dump_json())}
        yield {"type": "done", "edited": change is not None}

    def interrupt(self, chat: UUID) -> None:
        with self.lock:
            turn = self.turns.get(chat)
        if turn is not None:
            turn.interrupt()

    def undo(self, chat: UUID, edit: str, *, redo: bool = False) -> None:
        with FileLock(str(private_path(self.root, "agent/edit.lock")), timeout=5):
            (ask_edits.redo if redo else ask_edits.undo)(self.root, edit)
            found = ask_threads.read(self.root, chat)
            messages = tuple(
                item.model_copy(
                    update={"change": item.change.model_copy(update={"undone": not redo})}
                )
                if item.change and item.change.id == edit
                else item
                for item in found.messages
            )
            ask_threads.save(self.root, found.model_copy(update={"messages": messages}))

    def chat(self, chat: UUID) -> dict:
        found = ask_threads.public(ask_threads.read(self.root, chat))
        for message in found["messages"]:
            if change := message.get("change"):
                change["undone"] = ask_edits.undone(self.root, change["id"])
                if change["undone"]:
                    change["redoable"] = ask_edits.redoable(self.root, change["id"])
                else:
                    change["undoable"] = ask_edits.undoable(self.root, change["id"])
        return found


LOG_TEXT = 600  # characters kept of one log line; thinking summaries are cut here
LOG_STEPS = 40  # log lines kept with an answer, the latest


class WorkLog:
    """The agent's work during a turn, kept compact with its answer.

    Steps are tool calls and the preview's checks; notes are text the agent wrote before a tool
    call; thinking entries say how long it thought, with the summary Codex shares. The text after
    the last step is the answer itself, so it is not kept twice.
    """

    def __init__(self) -> None:
        self.steps: list[ask_threads.Step] = []
        self.note = ""
        self.thinking: tuple[float, str] | None = None
        self.started = time.monotonic()

    def take(self, event: dict) -> dict:
        kind = event["type"]
        if kind == "thinking":
            if self.thinking is None:
                self._note()
                self.thinking = (time.monotonic(), "")
            self.thinking = (self.thinking[0], self.thinking[1] + event.get("text", ""))
            return event
        self._thought()
        if kind == "note":
            self.note += event["text"]
        elif kind == "status":
            # The preview's own checks come after the answer, which stays pending until finish.
            if not event.get("after"):
                self._note()
            last = self.steps[-1] if self.steps else None
            if event["text"] != "Working" and not (last and last.text == event["text"]):
                self._add("step", event["text"])
        return event

    def finish(self, answer: str) -> tuple[ask_threads.Step, ...]:
        self._thought()
        note = " ".join(self.note.split())
        if note and not " ".join(answer.split()).startswith(note[:80]):
            self._note()
        return tuple(self.steps[-LOG_STEPS:])

    @property
    def worked(self) -> int:
        return max(1, round(time.monotonic() - self.started))

    def _add(self, kind: str, text: str, seconds: int = 0) -> None:
        text = text.strip()
        if len(text) > LOG_TEXT:
            text = text[: LOG_TEXT - 1].rstrip() + "\u2026"
        self.steps.append(ask_threads.Step(kind=kind, text=text, seconds=seconds))

    def _note(self) -> None:
        if self.note.strip():
            self._add("note", " ".join(self.note.split()))
        self.note = ""

    def _thought(self) -> None:
        if self.thinking is not None:
            start, text = self.thinking
            self.thinking = None
            self._add("thinking", text, max(1, round(time.monotonic() - start)))


HISTORY = 24000  # characters of earlier chat a new agent session receives, newest first


def _history(chat: ask_threads.Chat) -> str:
    """The chat so far, for an agent session that did not see it (another account or provider).

    Chats belong to the course, not to an account, so any account can continue one. The newest
    messages are kept whole while they fit; older ones are dropped first.
    """
    lines: list[str] = []
    room = HISTORY
    for item in reversed(chat.messages):
        if item.quote and item.context_kind in {"audio", "video"} and item.section:
            about = f' (at {item.section}, about "{item.quote[:240]}")'
        elif item.quote:
            about = f' (about "{item.quote[:300]}")'
        elif item.context_kind in {"audio", "video"} and item.section:
            about = f" (at {item.section})"
        else:
            about = ""
        line = f"{item.role}{about}: {item.text[:4000]}"
        if len(line) > room:
            break
        lines.append(line)
        room -= len(line)
    body = "\n\n".join(reversed(lines))
    return f"<earlier-chat>\n{body}\n</earlier-chat>"


_SERVICE_LOCK = threading.Lock()


def _service(handler: BaseHTTPRequestHandler, directory: str) -> Service:
    server = handler.server
    service = getattr(server, "ask", None)
    if service is not None:
        return service
    with _SERVICE_LOCK:
        service = getattr(server, "ask", None)
        if service is None:
            service = Service(Path(directory).resolve().parent)
            server.ask = service
        return service


def _body(handler: BaseHTTPRequestHandler) -> bytes:
    size = int(handler.headers.get("Content-Length", "0"))
    if not 0 < size <= 65536 or handler.headers.get_content_type() != "application/json":
        raise ValueError("bad request")
    return handler.rfile.read(size)


def _stream(handler: BaseHTTPRequestHandler, events) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
    handler.end_headers()
    connected = True

    def write(event: dict) -> None:
        nonlocal connected
        if not connected:
            return
        try:
            handler.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode())
            handler.wfile.flush()
        except ConnectionError:
            # The provider keeps running. Drain its events under the edit lock through
            # validation, rollback and chat persistence even after the tab closes.
            connected = False

    try:
        for event in events:
            write(event)
    except CampusError as error:
        write({"type": "error", "text": error.message})


def handle(handler: BaseHTTPRequestHandler, directory: str, *, write: bool) -> None:
    if not same_origin(handler, require_origin=write):
        reply(handler, 403, {"error": "Ask agent requires the local preview origin."})
        return
    service = _service(handler, directory)
    path = handler.path.removeprefix(PREFIX).split("?")[0]
    if path != "status" and not secrets.compare_digest(
        handler.headers.get(HEADER, ""), service.token
    ):
        reply(handler, 403, {"error": "Reload the course app."})
        return
    try:
        match (write, path.split("/")):
            case (False, ["status"]):
                reply(handler, 200, service.status(fresh="fresh=1" in handler.path))
            case (False, ["dictation"]):
                reply(handler, 200, service.dictation.status())
            case (True, ["dictation", action]) if action in ("setup", "warm"):
                if json.loads(_body(handler)) != {}:
                    raise ValueError("unexpected options")
                result = (
                    service.dictation.setup()
                    if action == "setup"
                    else service.dictation.recognize(None)
                )
                reply(handler, 200, result)
            case (True, ["dictation"]):
                size = int(handler.headers.get("Content-Length", "0"))
                if (
                    handler.headers.get_content_type() != "application/octet-stream"
                    or "Transfer-Encoding" in handler.headers
                    or not 0 < size <= MAX_BYTES
                    or size % 2
                ):
                    raise ValueError("expected bounded mono PCM16")
                audio = handler.rfile.read(size)
                if len(audio) != size:
                    raise ValueError("incomplete audio")
                reply(handler, 200, service.dictation.recognize(audio))
            case (False, ["chats"]):
                reply(handler, 200, {"chats": ask_threads.listing(service.root)})
            case (False, ["chats", chat]):
                reply(handler, 200, service.chat(UUID(chat)))
            case (True, ["connect"]):
                reply(handler, 200, service.connect(Connect.model_validate_json(_body(handler))))
            case (True, ["settings"]):
                reply(
                    handler,
                    200,
                    {"options": service.settings(Settings.model_validate_json(_body(handler)))},
                )
            case (True, ["disconnect"]):
                service.disconnect(Account.model_validate_json(_body(handler)).profile)
                reply(handler, 200, {"ok": True})
            case (True, ["profile"]):
                reply(
                    handler,
                    200,
                    service.switch(Account.model_validate_json(_body(handler)).profile),
                )
            case (True, ["send"]):
                _stream(handler, service.send(Send.model_validate_json(_body(handler))))
            case (
                True,
                [
                    "chats",
                    chat,
                    "media",
                    edit,
                    ("status" | "apply" | "cancel" | "undo" | "redo") as action,
                ],
            ):
                found = ask_threads.read(service.root, UUID(chat))
                if not any(item.media_edit == edit for item in found.messages):
                    raise CampusError(Code.WORKSPACE_CONFLICT, "Unknown media edit.")
                reply(handler, 200, ask_media.action(service.root, found.id, edit, action))
            case (True, ["chats", chat, "interrupt"]):
                service.interrupt(UUID(chat))
                reply(handler, 200, {"ok": True})
            case (True, ["chats", chat, "delete"]):
                ask_threads.delete(service.root, UUID(chat))
                reply(handler, 200, {"ok": True})
            case (True, ["chats", chat, ("undo" | "redo") as action, edit]):
                service.undo(UUID(chat), edit, redo=action == "redo")
                reply(handler, 200, {"ok": True})
            case _:
                reply(handler, 404, {"error": "Unknown Ask agent request."})
    except (ValueError, ValidationError):
        reply(handler, 400, {"error": "Invalid Ask agent request."})
    except CampusError as error:
        reply(handler, 409, {"error": error.message})
