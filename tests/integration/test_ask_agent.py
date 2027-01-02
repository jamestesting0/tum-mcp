"""Ask agent through the real preview server with a scripted Claude Code CLI."""

import json
import os
import sys
from collections.abc import Iterator
from functools import partial
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest
from playwright.sync_api import Browser, expect
from test_lecture_build import lecture_project as lecture_project

FAKE = Path(__file__).parents[1] / "fixtures/ask_agent"
ANCHOR = {
    "view": "content",
    "unit_key": "graphs",
    "unit_revision": "0" * 64,
    "block_index": 0,
    "block_title": "A small language for connections",
    "quote": "connections",
}


@pytest.fixture
def preview(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    yield from _serve_preview(project, tmp_path, monkeypatch)


def _serve_preview(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    from tum_mcp.course.app.preview import Handler, PreviewServer

    (FAKE / "claude").chmod(0o755)
    (FAKE / "cursor-agent").chmod(0o755)
    (FAKE / "agy").chmod(0o755)
    # Windows finds commands by extension, so each scripted CLI gets a .cmd shim there. The PATH
    # keeps out any real agent CLIs installed on the machine.
    commands = FAKE
    system = ["/usr/bin", "/bin"]
    if os.name == "nt":
        commands = tmp_path / "bin"
        commands.mkdir()
        for name in ("claude", "cursor-agent", "agy"):
            (commands / f"{name}.cmd").write_text(f'@"{sys.executable}" "{FAKE / name}" %*\r\n')
        system = [str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")]
    path = [str(commands), str(Path(sys.executable).parent), *system]
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    monkeypatch.setenv("FAKE_ASK_STATE", str(tmp_path))
    monkeypatch.setenv("FAKE_COURSE", str(project))
    monkeypatch.setenv("FAKE_ASK_LOG", str(tmp_path / "prompt.txt"))
    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(project / "app"))
    ) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()


def request(
    base: str, path: str, body: dict | None = None, headers: dict | None = None
) -> tuple[int, bytes]:
    connection = HTTPConnection(base.removeprefix("http://"), timeout=120)
    try:
        connection.request(
            "GET" if body is None else "POST",
            "/_study/agent/" + path,
            None if body is None else json.dumps(body),
            {"Origin": base, "Content-Type": "application/json", **(headers or {})},
        )
        reply = connection.getresponse()
        return reply.status, reply.read()
    finally:
        connection.close()


def call(base: str, path: str, body: dict | None = None, *, token: str | None = None) -> dict:
    status, data = request(base, path, body, {"X-Ask-Token": token} if token else None)
    assert status == 200, data
    return json.loads(data)


def send(base: str, token: str, body: dict) -> list[dict]:
    status, data = request(base, "send", body, {"X-Ask-Token": token})
    assert status == 200, data
    return [json.loads(line) for line in data.splitlines()]


def unit_text(project: Path) -> str:
    return (project / "app/study/units/graphs.json").read_text(encoding="utf-8")


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_ask_agent_docks_beside_the_lesson_and_keeps_a_draft_on_resize(
    preview: str, course_browser: Browser
) -> None:
    with course_browser.new_page(viewport={"width": 1060, "height": 704}) as page:
        page.goto(preview + "/#graphs/content")
        page.get_by_role("button", name="Ask agent", exact=True).click()
        docked = page.locator("dialog[open]:not(:modal)").get_by_role("textbox")
        expect(docked).to_be_visible()
        draft = "Why does this example work?"
        docked.fill(draft)

        page.set_viewport_size({"width": 740, "height": 704})
        modal = page.locator("dialog:modal").get_by_role("textbox")
        expect(modal).to_have_value(draft)
        expect(modal).to_be_focused()

        page.set_viewport_size({"width": 1060, "height": 704})
        expect(docked).to_have_value(draft)
        expect(docked).to_be_focused()


def test_requests_need_the_preview_origin_and_the_start_token(preview: str) -> None:
    status = call(preview, "status")
    assert status["provider"] == "claude"
    assert status["providers"]["claude"] == {
        "installed": True,
        "connected": True,
        "method": "Max plan",
    }
    assert request(preview, "chats")[0] == 403
    foreign = {"Origin": "http://evil.example", "X-Ask-Token": status["token"]}
    assert request(preview, "send", {"text": "hi"}, foreign)[0] == 403


def test_a_question_streams_an_answer_with_the_passage_context_and_keeps_the_chat(
    preview: str, project: Path, tmp_path: Path
) -> None:
    token = call(preview, "status")["token"]
    before = unit_text(project)
    events = send(preview, token, {"text": "Why?", "anchor": ANCHOR, "place": "Graphs"})

    assert events[0]["type"] == "chat"
    # Text streams into the log until the turn ends; the answer is not kept there twice.
    assert {"type": "thinking", "text": ""} in events
    assert any(event["type"] == "note" for event in events)
    assert events[-1] == {"type": "done", "edited": False}
    assert [step["kind"] for step in events[-2]["message"]["log"]] == ["thinking"]
    assert "\\(g(n)\\)" in events[-2]["message"]["text"]
    prompt = (tmp_path / "prompt.txt").read_text(encoding="utf-8")
    assert "file: app/study/units/graphs.json · blocks[0]" in prompt
    assert '"title": "A small language for connections"' in prompt
    assert unit_text(project) == before

    chats = call(preview, "chats", token=token)["chats"]
    assert [chat["title"] for chat in chats] == ["Why?"]
    chat = call(preview, f"chats/{chats[0]['id']}", token=token)
    assert [message["role"] for message in chat["messages"]] == ["student", "agent"]
    assert "session" not in chat


def test_an_edit_is_built_recorded_undone_and_redone_while_unchanged(
    preview: str, project: Path
) -> None:
    token = call(preview, "status")["token"]
    events = send(preview, token, {"text": "IMPROVE it", "anchor": ANCHOR})
    assert events[-1] == {"type": "done", "edited": True}
    change = events[-2]["message"]["change"]
    assert change["sections"] == ["A small language for connections"]
    log = [(step["kind"], step["text"]) for step in events[-2]["message"]["log"]]
    assert log[:3] == [
        ("thinking", ""),
        ("note", "Adding the rule to this section."),
        ("step", "Editing graphs.json"),
    ]
    assert ("step", "Checking the edit") in log
    assert "Uniform-cost needs a priority queue." in unit_text(project)
    assert "Uniform-cost needs a priority queue." in (project / "app/data.mjs").read_text()

    chat = events[0]["id"]
    assert call(preview, f"chats/{chat}", token=token)["messages"][-1]["change"]["undoable"]
    call(preview, f"chats/{chat}/undo/{change['id']}", {}, token=token)
    assert "Uniform-cost needs a priority queue." not in unit_text(project)
    assert "Uniform-cost needs a priority queue." not in (project / "app/data.mjs").read_text()
    undone = call(preview, f"chats/{chat}", token=token)["messages"][-1]["change"]
    assert undone["undone"] and undone["redoable"]

    call(preview, f"chats/{chat}/redo/{change['id']}", {}, token=token)
    assert "Uniform-cost needs a priority queue." in unit_text(project)
    assert "Uniform-cost needs a priority queue." in (project / "app/data.mjs").read_text()
    redone = call(preview, f"chats/{chat}", token=token)["messages"][-1]["change"]
    assert not redone["undone"] and redone["undoable"]
    call(preview, f"chats/{chat}/undo/{change['id']}", {}, token=token)
    assert "Uniform-cost needs a priority queue." not in unit_text(project)


@pytest.mark.parametrize("redo", [False, True])
def test_retry_interrupted_ask_rebuild(preview, project, monkeypatch, redo):
    from tum_mcp.course.app import ask_edits

    token = call(preview, "status")["token"]
    events = send(preview, token, {"text": "IMPROVE", "anchor": ANCHOR})
    chat = events[0]["id"]
    edit = events[-2]["message"]["change"]["id"]
    if redo:
        call(preview, f"chats/{chat}/undo/{edit}", {}, token=token)
    action = "redo" if redo else "undo"
    route = f"chats/{chat}/{action}/{edit}"
    with monkeypatch.context() as patch:
        patch.setattr(ask_edits, "rebuild", lambda *_: "interrupted")
        assert request(preview, route, {}, {"X-Ask-Token": token})[0] == 409
    change = call(preview, f"chats/{chat}", token=token)["messages"][-1]["change"]
    assert change[action + "able"]
    call(preview, route, {}, token=token)
    assert ("priority queue" in unit_text(project)) is redo
    assert (
        "Uniform-cost needs a priority queue." in (project / "app/data.mjs").read_text()
    ) is redo


def test_undo_closes_once_the_page_changed_after_the_edit(preview: str, project: Path) -> None:
    token = call(preview, "status")["token"]
    events = send(preview, token, {"text": "IMPROVE it", "anchor": ANCHOR})
    change, chat = events[-2]["message"]["change"], events[0]["id"]
    path = project / "app/study/units/graphs.json"
    path.write_text(unit_text(project).replace("priority queue", "heap"), encoding="utf-8")

    assert (
        call(preview, f"chats/{chat}", token=token)["messages"][-1]["change"]["undoable"] is False
    )
    undo = f"chats/{chat}/undo/{change['id']}"
    assert request(preview, undo, {}, {"X-Ask-Token": token})[0] == 409
    assert "heap" in unit_text(project)


@pytest.mark.parametrize("prompt", ["Why?", "IMPROVE", "BREAK", "BREAK FAIL_AFTER_WRITE"])
def test_ask_preserves_an_external_writer(preview: str, project: Path, prompt: str) -> None:
    token = call(preview, "status")["token"]
    paths = [project / name for name in ("app/study/units/graphs.json", ".tum-mcp/state.json")]
    original = [path.read_bytes() for path in paths]
    events = send(preview, token, {"text": prompt + " SECOND_WRITER", "anchor": ANCHOR})
    assert events[-1] == {"type": "done", "edited": False}
    assert events[-2]["message"]["change"] is None
    assert [path.read_bytes() for path in paths] == [body + b"\n" for body in original]
    if prompt == "IMPROVE":
        assert "Recovery copy" in events[-2]["message"]["text"]


def test_failed_provider_turn_does_not_leave_a_partial_lesson(preview: str, project: Path) -> None:
    token = call(preview, "status")["token"]
    before = unit_text(project)
    events = send(preview, token, {"text": "BREAK FAIL_AFTER_WRITE", "anchor": ANCHOR})
    assert unit_text(project) == before
    assert (project / "app/study/units/notes.txt").read_text() == "independent edit"
    backup = next((project / ".tum-mcp/agent/snapshots").glob("*/0.bin"))
    assert b"nonsense" in backup.read_bytes()
    assert events[-1] == {"type": "done", "edited": False}
    assert "Turn interrupted." in events[-2]["message"]["text"]
    assert events[-2]["message"]["change"] is None


@pytest.mark.usefixtures("preview")
def test_disconnect_during_an_edit_still_finishes_the_transaction(project: Path) -> None:
    from unittest.mock import Mock
    from uuid import UUID

    from tum_mcp.course.app import ask_api

    service = ask_api.Service(project)
    before = unit_text(project)
    handler = Mock()
    received = []

    def write(line: bytes) -> None:
        event = json.loads(line)
        received.append(event)
        if event.get("text") == "Editing graphs.json":
            raise BrokenPipeError

    handler.wfile.write.side_effect = write
    try:
        request = ask_api.Send(text="BREAK FAIL_AFTER_WRITE", anchor=ANCHOR)
        ask_api._stream(handler, service.send(request))
        assert received[-1]["text"] == "Editing graphs.json"
        assert not service.turns
        assert unit_text(project) == before
        chat = service.chat(UUID(received[0]["id"]))
        assert "Turn interrupted." in chat["messages"][-1]["text"]
    finally:
        service.close_claude()


def test_busy_course_rejects_a_turn_without_saving_a_phantom_chat(
    preview: str, project: Path
) -> None:
    from filelock import FileLock

    token = call(preview, "status")["token"]
    with FileLock(project / ".tum-mcp/agent/edit.lock"):
        events = send(preview, token, {"text": "Explain this"})
    assert events[-1]["type"] == "error"
    assert call(preview, "chats", token=token)["chats"] == []


def test_an_edit_that_does_not_build_is_rolled_back(preview: str, project: Path) -> None:
    token = call(preview, "status")["token"]
    before = unit_text(project)
    events = send(preview, token, {"text": "BREAK it", "anchor": ANCHOR})

    assert events[-1] == {"type": "done", "edited": False}
    assert events[-2]["message"]["text"].startswith("The edit did not build, so it was undone")
    assert any(event == {"type": "status", "text": "Fixing the edit"} for event in events)
    assert unit_text(project) == before


def test_protected_course_files_are_put_back(preview: str, project: Path) -> None:
    token = call(preview, "status")["token"]
    guide = (project / "AGENTS.md").read_bytes()
    events = send(preview, token, {"text": "PROTECTED", "anchor": ANCHOR})

    assert (project / "AGENTS.md").read_bytes() == guide
    assert {
        "type": "status",
        "text": "Kept protected course files unchanged",
        "after": True,
    } in events


def test_a_follow_up_resumes_the_same_agent_session(preview: str, tmp_path: Path) -> None:
    token = call(preview, "status")["token"]
    first = send(preview, token, {"text": "Why?", "anchor": ANCHOR})
    second = send(preview, token, {"chat": first[0]["id"], "text": "And then?"})

    assert second[0]["id"] == first[0]["id"]
    assert "<course-app-context>" not in (tmp_path / "prompt.txt").read_text(encoding="utf-8")
    sessions = json.loads((tmp_path / "fake-claude-sessions.json").read_text(encoding="utf-8"))
    assert len(sessions) == 1


def test_the_chosen_model_and_effort_reach_the_agent(preview: str, tmp_path: Path) -> None:
    token = call(preview, "status")["token"]
    chosen = {"provider": "claude", "model": "opus", "effort": "high"}
    options = call(preview, "settings", chosen, token=token)["options"]

    assert (options["model"], options["effort"]) == ("opus", "high")
    assert call(preview, "status")["options"]["model"] == "opus"
    unknown = {**chosen, "model": "gpt-9"}
    assert request(preview, "settings", unknown, {"X-Ask-Token": token})[0] == 400
    send(preview, token, {"text": "Why?", "anchor": ANCHOR})
    args = json.loads((tmp_path / "prompt.args.json").read_text(encoding="utf-8"))
    assert args[args.index("--model") + 1] == "opus"
    assert args[args.index("--effort") + 1] == "high"


def test_a_follow_up_sends_only_context_it_has_not_sent(preview: str, tmp_path: Path) -> None:
    token = call(preview, "status")["token"]
    prompt = tmp_path / "prompt.txt"
    section = {"anchor": ANCHOR, "scope": "section", "section": "A small language"}
    chat = send(preview, token, {"text": "Why?", **section})[0]["id"]
    assert "context: the section in view" in prompt.read_text(encoding="utf-8")

    send(preview, token, {"chat": chat, "text": "More?", **section})
    assert "<course-app-context>" not in prompt.read_text(encoding="utf-8")

    quote = "connections, and the next section's first line"
    send(preview, token, {"chat": chat, "text": "And this?", "anchor": ANCHOR, "quote": quote})
    brief = prompt.read_text(encoding="utf-8")
    assert f'selected text: "{quote}"' in brief
    assert "course:" not in brief
    asked = [
        m for m in call(preview, f"chats/{chat}", token=token)["messages"] if m["role"] == "student"
    ]
    assert [(m["quote"], m["section"]) for m in asked] == [
        ("", "A small language"),
        ("", "A small language"),
        (quote, ""),
    ]


def test_a_chat_keeps_one_live_agent_process_until_the_model_changes(
    preview: str, tmp_path: Path
) -> None:
    token = call(preview, "status")["token"]
    chat = send(preview, token, {"text": "Why?", "anchor": ANCHOR})[0]["id"]
    send(preview, token, {"chat": chat, "text": "And then?"})
    starts = tmp_path / "prompt.starts"
    assert len(starts.read_text(encoding="utf-8").splitlines()) == 1

    call(
        preview, "settings", {"provider": "claude", "model": "sonnet", "effort": "low"}, token=token
    )
    send(preview, token, {"chat": chat, "text": "Once more?"})
    sessions = starts.read_text(encoding="utf-8").splitlines()
    assert len(sessions) == 2
    assert sessions[0] == sessions[1]


def test_the_course_checks_undo_an_edit_that_adds_problems(preview: str, project: Path) -> None:
    token = call(preview, "status")["token"]
    before = unit_text(project)
    events = send(preview, token, {"text": "SLOPPY", "anchor": ANCHOR})

    assert {"type": "status", "text": "Checking the edit", "after": True} in events
    assert {"type": "status", "text": "Fixing the edit"} in events
    assert events[-2]["message"]["text"].startswith("The edit did not pass the course checks")
    assert unit_text(project) == before


def test_accounts_are_profiles_the_student_switches_and_signs_out(preview: str) -> None:
    token = call(preview, "status")["token"]
    key = {"provider": "claude", "key": "sk-ant-api03-" + "y" * 40}
    call(preview, "connect", key, token=token)
    status = call(preview, "status")
    assert [item["id"] for item in status["profiles"]] == ["claude-subscription", "claude-key"]
    assert status["profile"] == "claude-key"

    call(preview, "connect", {"provider": "claude"}, token=token)
    assert call(preview, "status")["profile"] == "claude-key"
    call(preview, "profile", {"profile": "claude-subscription"}, token=token)
    assert call(preview, "status")["profile"] == "claude-subscription"
    call(preview, "disconnect", {"profile": "claude-subscription"}, token=token)
    assert [item["id"] for item in call(preview, "status")["profiles"]] == ["claude-key"]
    call(preview, "disconnect", {"profile": "claude-key"}, token=token)
    status = call(preview, "status")
    assert (status["profiles"], status["profile"]) == ([], None)


def test_a_chat_continues_with_its_whole_history_under_another_provider(
    preview: str, project: Path, tmp_path: Path
) -> None:
    from uuid import UUID

    from tum_mcp.course.app import ask_threads

    token = call(preview, "status")["token"]
    chat = send(preview, token, {"text": "Why BFS?", "anchor": ANCHOR})[0]["id"]
    send(preview, token, {"chat": chat, "text": "And DFS?"})
    found = ask_threads.read(project, UUID(chat))
    ask_threads.save(project, found.model_copy(update={"provider": "codex", "session": ""}))

    send(preview, token, {"chat": chat, "text": "Compare them."})
    prompt = (tmp_path / "prompt.txt").read_text(encoding="utf-8")
    assert prompt.index('student (about "connections"): Why BFS?') < prompt.index(
        "student: And DFS?"
    )
    assert "agent: Breadth-first orders the frontier" in prompt
    assert prompt.rstrip().endswith("Compare them.")


def test_cursor_runs_auto_resumes_its_session_and_edits_through_the_gate(
    preview: str, project: Path, tmp_path: Path
) -> None:
    from tum_mcp.course.app import ask_runtime

    token = call(preview, "status")["token"]
    assert call(preview, "status")["providers"]["cursor"] == {"installed": True, "connected": False}
    (tmp_path / "fake-cursor-signed-in").write_text("", encoding="utf-8")
    call(preview, "status?fresh=1")  # as the sign-in wait asks once the browser sign-in ends
    call(preview, "profile", {"profile": "cursor-subscription"}, token=token)
    status = call(preview, "status")
    assert status["profile"] == "cursor-subscription"
    menu = [(item["id"], item["default"], item["efforts"]) for item in status["options"]["models"]]
    assert menu == [("auto", True, []), ("claude-opus-4-8", False, [])]

    first = send(preview, token, {"text": "Why?", "anchor": ANCHOR})
    answer = first[-2]["message"]["text"]
    assert answer.startswith("Auto here")
    assert "".join(event["text"] for event in first if event["type"] == "note") == answer
    assert first[-2]["message"]["log"] == []
    args = json.loads((tmp_path / "prompt.cursor-args.json").read_text(encoding="utf-8"))
    assert (args[args.index("--model") + 1], args[args.index("--sandbox") + 1]) == (
        "auto",
        "enabled",
    )
    # The prompt goes in on stdin, never as an argument.
    prompt = (tmp_path / "prompt.txt").read_text(encoding="utf-8")
    assert "--resume" not in args and "<ask-agent-instructions>" in prompt
    assert all("ask-agent-instructions" not in arg for arg in args)
    assert Path(args[args.index("--workspace") + 1]) == project / ".tum-mcp/agent/working/app"

    chat = first[0]["id"]
    send(preview, token, {"chat": chat, "text": "And then?"})
    args = json.loads((tmp_path / "prompt.cursor-args.json").read_text(encoding="utf-8"))
    assert args[args.index("--resume") + 1] == "cursor-session-1"
    assert "<ask-agent-instructions>" not in (tmp_path / "prompt.txt").read_text(encoding="utf-8")

    edit = send(preview, token, {"chat": chat, "text": "IMPROVE it", "anchor": ANCHOR})
    assert edit[-1] == {"type": "done", "edited": True}
    assert "Cursor adds a sentence." in unit_text(project)
    saved = unit_text(project)
    failed = send(preview, token, {"text": "IMPROVE FAIL_AFTER_WRITE", "anchor": ANCHOR})
    assert "Turn interrupted." in failed[-2]["message"]["text"]
    assert unit_text(project) == saved
    config = ask_runtime.agent_dir() / "cursor" / ".cursor" / "cli-config.json"
    rules = json.loads(config.read_text(encoding="utf-8"))["permissions"]
    assert "Write(app/**)" in rules["allow"] and "Write(AGENTS.md)" in rules["deny"]


def connect_antigravity(preview: str) -> str:
    status = call(preview, "status")
    assert status["providers"]["antigravity"] == {"installed": True, "connected": False}
    token = status["token"]
    call(preview, "connect", {"provider": "antigravity"}, token=token)
    call(preview, "profile", {"profile": "antigravity-subscription"}, token=token)
    return token


def test_antigravity_connects_explicitly_streams_resumes_and_disconnects_locally(
    preview: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app import ask_runtime

    monkeypatch.setenv("GEMINI_API_KEY", "synthetic")
    token = connect_antigravity(preview)
    status = call(preview, "status")
    assert status["profile"] == "antigravity-subscription"
    assert [item["label"] for item in status["options"]["models"]] == ["Gemini Flash", "Gemini Pro"]
    assert (
        request(
            preview, "connect", {"provider": "antigravity", "key": "unused"}, {"X-Ask-Token": token}
        )[0]
        == 400
    )
    settings = {"provider": "antigravity", "model": "pro", "effort": "high"}
    call(preview, "settings", settings, token=token)
    first = send(preview, token, {"text": "Why?", "anchor": ANCHOR})
    assert [event["text"] for event in first if event["type"] == "note"] == ["Star", "ted pro high"]
    follow = send(preview, token, {"chat": first[0]["id"], "text": "And then?"})
    assert follow[-2]["message"]["text"] == "Resumed pro high"
    call(preview, "disconnect", {"profile": "antigravity-subscription"}, token=token)
    assert not call(preview, "status?fresh=1")["providers"]["antigravity"]["connected"]
    assert (ask_runtime.agent_dir() / "antigravity/.gemini/signed-in").exists()


def test_antigravity_only_applies_completed_course_edits_through_the_gate(
    preview: str, project: Path
) -> None:
    token = connect_antigravity(preview)
    before = unit_text(project)
    guide = (project / "AGENTS.md").read_bytes()
    failed = send(preview, token, {"text": "FAIL", "anchor": ANCHOR})
    assert "private provider data" not in str(failed)
    assert failed[-1]["edited"] is False
    assert unit_text(project) == before
    edit = send(preview, token, {"text": "IMPROVE", "anchor": ANCHOR})
    assert edit[-1]["edited"] is True
    assert (project / "AGENTS.md").read_bytes() == guide
    assert "Antigravity adds a sentence." in (project / "app/data.mjs").read_text()
    path = f"chats/{edit[0]['id']}"
    change = edit[-2]["message"]["change"]["id"]
    call(preview, f"{path}/undo/{change}", {}, token=token)
    assert unit_text(project) == before
    call(preview, f"{path}/redo/{change}", {}, token=token)
    assert "Antigravity adds a sentence." in unit_text(project)


def test_antigravity_repairs_the_rejected_version_or_restores_the_original(
    preview: str, project: Path
) -> None:
    token = connect_antigravity(preview)
    before = unit_text(project)
    events = send(preview, token, {"text": "REPAIR", "anchor": ANCHOR})
    assert any(event.get("text") == "Fixing the edit" for event in events)
    assert events[-2]["message"]["text"].startswith("The edit did not build, so it was undone")
    assert unit_text(project) == before


def test_stopping_antigravity_preserves_concurrent_edits(preview: str, project: Path) -> None:
    token = connect_antigravity(preview)
    connection = HTTPConnection(preview.removeprefix("http://"), timeout=10)
    try:
        connection.request(
            "POST",
            "/_study/agent/send",
            json.dumps({"text": "IMPROVE and WAIT", "anchor": ANCHOR}),
            {"Origin": preview, "Content-Type": "application/json", "X-Ask-Token": token},
        )
        response = connection.getresponse()
        chat = json.loads(response.readline())["id"]
        while json.loads(response.readline()).get("text") != "Waiting":
            pass
        path = project / "app/study/units/graphs.json"
        saved = path.read_bytes() + b"\n"
        path.write_bytes(saved)
        call(preview, f"chats/{chat}/interrupt", {}, token=token)
        events = [json.loads(line) for line in response.read().splitlines()]
        assert events[-2]["message"]["text"] == "Stopped."
        assert path.read_bytes() == saved
    finally:
        connection.close()


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_antigravity_account_in_the_panel(preview: str, course_browser: Browser) -> None:
    with course_browser.new_page() as page:
        page.goto(preview + "/#graphs/content")
        page.get_by_role("button", name="Ask agent", exact=True).click()
        page.locator(".ask-avatar").first.click()
        page.get_by_role("button", name="Add account").click()
        row = page.locator(".ask-row-provider").filter(has_text="Antigravity")
        expect(row.locator("input")).to_have_count(0)
        row.get_by_role("button", name="Sign in with Antigravity").click()
        expect(page.locator(".ask-menus")).to_contain_text("Gemini Flash")
        message = page.get_by_role("textbox", name="Message")
        message.fill("Why?")
        message.press("Enter")
        expect(page.locator(".ask-answer")).to_contain_text("Started flash low")
        message.fill("LONGEDIT")
        message.press("Enter")
        change = page.locator(".ask-change")
        expect(change).to_contain_text("Updated practice question 1")
        expect(change).not_to_contain_text("file:")
        log = page.locator(".ask-work").last
        log.locator("summary").click()
        expect(log.locator("strong").first).to_have_text("Checking")
        # With content-visibility: auto the newly opened rows initially have placeholder heights.
        page.wait_for_function(
            "(list) => list.scrollHeight > list.clientHeight && list.clientHeight <= 160",
            arg=log.locator(":scope > ol").element_handle(),
            timeout=5000,
        )
        change.get_by_role("button", name="Undo").click()
        expect(change.get_by_role("button", name="Redo")).to_be_visible()
        page.locator(".ask-avatar").first.click()
        page.get_by_role("button", name="Disconnect Antigravity (Google)").click()
        page.get_by_role("button", name="Disconnect", exact=True).click()
        expect(page.locator("summary.ask-avatar")).to_have_attribute(
            "aria-label", "Account: Claude, Max plan"
        )


def test_an_anthropic_key_stays_out_of_arguments_and_rejects_login_tokens(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app import ask_runtime
    from tum_mcp.errors import CampusError

    with pytest.raises(CampusError):
        ask_runtime.save_key("sk-ant-oat01-subscription-token")
    key = "sk-ant-api03-" + "x" * 40
    ask_runtime.save_key(key)
    assert ask_runtime.load_key() == key
    assert key.encode() not in (ask_runtime.agent_dir() / "anthropic-key.enc").read_bytes()

    started = {}

    class Process:
        def __init__(self, command: list[str], **options: object) -> None:
            started.update(command=command, env=options["env"])

    monkeypatch.setattr(ask_runtime.subprocess, "Popen", Process)
    ask_runtime.ClaudeSession(project, None, key=True)
    assert all(key not in part for part in started["command"])
    assert key not in json.dumps(started["env"])
    # Settings and instructions travel in files, out of reach of Windows argument quoting.
    settings_file = Path(started["command"][started["command"].index("--settings") + 1])
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    assert Path(
        started["command"][started["command"].index("--append-system-prompt-file") + 1]
    ).is_file()
    assert settings["apiKeyHelper"].endswith("-m tum_mcp.course.app.ask_runtime")
    assert settings["promptCacheTtl"] == "1h"
    assert started["env"]["CLAUDE_CONFIG_DIR"] == str(ask_runtime.agent_dir() / "claude")


def _install_sample_media(project: Path) -> tuple[str, str]:
    """Install one published Audio Note and one Study Video Note using real media fixtures."""
    import hashlib
    from datetime import UTC, datetime

    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media.audio import (
        AudioCoverage,
        AudioFile,
        AudioManifest,
        AudioReceipt,
        AudioUnit,
        AudioValidation,
        MediaFile,
        TeachingReviewFile,
        category_hash,
    )
    from tum_mcp.course.media.video_content import (
        BeatTiming,
        ChapterBound,
        Cue,
        FileReceipt,
        Locator,
        Manifest,
        Receipt,
        SourceVersion,
        VoiceProfile,
        unit_revision,
    )
    from tum_mcp.course.project.store import load_state

    fixtures = Path(__file__).parents[1] / "fixtures"
    course_key = load_state(project).course.key
    content = read_content(project)
    graphs = next(u for u in content.units if u.key == "graphs")
    rev = unit_revision(graphs)
    zero_sha = "0" * 64

    # 1. Audio Note using structures.m4a (10.45s) across two chapters.
    audio_stem = "01_graphs-audio"

    def write_audio(rel: str, raw: bytes) -> AudioFile:
        path = project / "audio" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return AudioFile(path=rel, sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))

    audio_chapters = [
        {"key": "intro-ch", "title": "Connections", "start": 0.0, "end": 5.0},
        {"key": "paths-ch", "title": "Paths and cycles", "start": 5.0, "end": 10.4},
    ]
    audio_sentences = [
        {
            "chapter": "intro-ch",
            "sentence": 1,
            "start": 0.0,
            "end": 2.4,
            "text": "Graphs model vertices and edges.",
        },
        {
            "chapter": "intro-ch",
            "sentence": 2,
            "start": 2.5,
            "end": 4.8,
            "text": "Neighbors share an edge.",
        },
        {
            "chapter": "paths-ch",
            "sentence": 1,
            "start": 5.0,
            "end": 7.4,
            "text": "A path follows edges step by step.",
        },
        {
            "chapter": "paths-ch",
            "sentence": 2,
            "start": 7.6,
            "end": 10.4,
            "text": "A cycle returns to its start.",
        },
    ]
    a_script_lines = ["Graphs Audio Walkthrough", ""]
    for ch in audio_chapters:
        a_script_lines.extend(
            [ch["title"], *(s["text"] for s in audio_sentences if s["chapter"] == ch["key"]), ""]
        )
    a_script = write_audio(f"scripts/{audio_stem}.txt", "\n".join(a_script_lines).encode())
    a_track = write_audio(
        f"tracks/{audio_stem}.m4a", (fixtures / "audio/structures.m4a").read_bytes()
    )
    a_chapters = write_audio(f"chapters/{audio_stem}.json", json.dumps(audio_chapters).encode())
    a_timeline = write_audio(
        f".build/{audio_stem}/timeline.json",
        json.dumps({"total": 10.4, "sentences": audio_sentences}).encode(),
    )
    a_probe = write_audio(f".build/{audio_stem}/probe.json", b"{}")
    a_signal = write_audio(f".build/{audio_stem}/signal.txt", b"ok\n")
    a_review = write_audio(f".build/{audio_stem}/candidate-review.md", b"# Review\n")
    a_measurements = AudioValidation(
        artifact_sha256=a_track.sha256,
        tool={"name": "ffmpeg", "version": "6"},
        duration=10.4,
        codec="aac",
        container="mp4",
        sample_rate=24000,
        channels=1,
        decoded=True,
        loudness_lufs=-16.0,
        true_peak_dbtp=-2.0,
        probe=MediaFile(path=a_probe.path, sha256=a_probe.sha256),
        decode=MediaFile(path=a_signal.path, sha256=a_signal.sha256),
        loudness=MediaFile(path=a_signal.path, sha256=a_signal.sha256),
    )
    a_validation = write_audio(
        f".build/{audio_stem}/validation.json", a_measurements.model_dump_json().encode()
    )
    a_units = (AudioUnit(unit="graphs", semantic_sha256=rev),)
    a_receipt = AudioReceipt(
        key="graphs-audio",
        stem=audio_stem,
        title="Graphs Audio Walkthrough",
        rules=2,
        mode="study",
        units=a_units,
        category_sha256=category_hash("Graphs Audio Walkthrough", a_units),
        coverage=(
            AudioCoverage(
                unit="graphs",
                locator=Locator(kind="block", ref="blocks[0]", fingerprint=zero_sha),
                section="intro",
                chapter="intro-ch",
                mode="spoken",
            ),
            AudioCoverage(
                unit="graphs",
                locator=Locator(kind="block", ref="blocks[1]", fingerprint=zero_sha),
                section="paths",
                chapter="paths-ch",
                mode="spoken",
            ),
        ),
        source_references=(SourceVersion(key="slides", sha256=zero_sha),),
        script=a_script,
        track=a_track,
        chapters=a_chapters,
        timeline_sha256=a_timeline.sha256,
        voice=VoiceProfile(
            route="local-cpu", provider="kokoro", voice="af_heart", language="en-us"
        ),
        chunk_inputs=({"key": "intro-ch", "sha256": a_script.sha256},),
        duration=10.4,
        teaching_review=TeachingReviewFile(
            path=a_review.path, sha256=a_review.sha256, guidance_sha256=zero_sha
        ),
        validation=MediaFile(path=a_validation.path, sha256=a_validation.sha256),
    )
    a_manifest = AudioManifest(course_key=course_key, categories={"graphs-audio": a_receipt})
    (project / "audio/manifest.json").write_text(
        a_manifest.model_dump_json(indent=1), encoding="utf-8"
    )

    # 2. Study Video Note on unit `graphs` using clip.mp4 (2.0s) + matching storyboard.
    video_stem = "01_graphs-video"

    def write_video(rel: str, raw: bytes) -> FileReceipt:
        path = project / "videos" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return FileReceipt(path=rel, sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))

    vtt = (
        b"WEBVTT\n\n"
        b"1\n00:00:00.000 --> 00:00:01.000\nVertices hold states.\n\n"
        b"2\n00:00:01.000 --> 00:00:02.000\nDirected edges carry weights.\n"
    )
    v_files = {
        "track": write_video(
            f"tracks/{video_stem}.mp4", (fixtures / "video/clip.mp4").read_bytes()
        ),
        "captions": write_video(f"captions/{video_stem}.vtt", vtt),
        "chapters": write_video(f"chapters/{video_stem}.vtt", b"WEBVTT\n"),
        "chapter_index": write_video(f"chapters/{video_stem}.json", b"[]"),
        "poster": write_video(
            f"posters/{video_stem}.jpg", (fixtures / "video/poster.jpg").read_bytes()
        ),
        "transcript": write_video(
            f"narration/{video_stem}.txt", b"Vertices hold states.\nDirected edges carry weights.\n"
        ),
    }
    sb_raw = json.dumps(
        {
            "chapters": [
                {
                    "key": "c02",
                    "beats": [
                        {
                            "key": "b02",
                            "kind": "mechanism",
                            "point": "Directed edge weight notation",
                            "intent": "Show weighted edge label on screen.",
                            "locators": [{"kind": "block", "ref": "blocks[1]"}],
                            "on_screen": [
                                {"kind": "math", "typst": "w(u,v)", "source_latex": r"w(u, v) > 0"}
                            ],
                        }
                    ],
                }
            ]
        }
    ).encode()
    sb_path = project / "videos" / f"storyboards/{video_stem}.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_bytes(sb_raw)
    sb_sha = hashlib.sha256(sb_raw).hexdigest()
    v_receipt = Receipt(
        stem=video_stem,
        title="Graphs Visual Walkthrough",
        language="en",
        made_for_revision=rev,
        inputs={
            "storyboard": sb_sha,
            "scene": zero_sha,
            "style": zero_sha,
            "timing": zero_sha,
            "voice": zero_sha,
        },
        render_profile="standard",
        narrated=True,
        duration=2.0,
        files=v_files,
        checks=("ok",),
        teaching_review="ok",
        visual_review="performed",
        run="r-abcdef01",
        published_at=datetime.now(UTC),
        unit="graphs",
        unit_hash=zero_sha,
        chapters=(
            ChapterBound(key="c01", title="Nodes", start=0.0, end=1.0),
            ChapterBound(key="c02", title="Weighted edges", start=1.0, end=2.0),
        ),
        objectives=(graphs.objectives[0].key,) if graphs.objectives else ("o1",),
        beats=(
            BeatTiming(
                key="b01",
                chapter="c01",
                start=0.0,
                duration=1.0,
                cues=(Cue(start=0.0, end=0.9, text="Vertices hold states."),),
            ),
            BeatTiming(
                key="b02",
                chapter="c02",
                start=1.0,
                duration=1.0,
                cues=(Cue(start=1.0, end=2.0, text="Directed edges carry weights."),),
            ),
        ),
    )
    v_manifest = Manifest(course_key=course_key, videos={video_stem: v_receipt})
    (project / "videos/manifest.json").write_text(
        v_manifest.model_dump_json(indent=1), encoding="utf-8"
    )
    return audio_stem, video_stem


def test_audio_media_follow_ups_deduplicate_refresh_on_seek_and_reload_chapter_source(
    preview: str, project: Path, tmp_path: Path
) -> None:
    from uuid import UUID

    from tum_mcp.course.app import ask_threads

    audio_stem, _ = _install_sample_media(project)
    token = call(preview, "status")["token"]
    prompt_file = tmp_path / "prompt.txt"

    # Turn 1: paused at 1.0s (Ch 1, sentence 0) -> full packet + blocks[0].
    m1 = {"kind": "audio", "stem": audio_stem, "time_s": 1.0, "paused": True}
    chat = send(
        preview,
        token,
        {
            "text": "What does that mean?",
            "media": m1,
            "scope": "audio",
            "section": "0:01 · Connections · Graphs Audio Walkthrough",
            "place": "Graphs Audio Walkthrough",
        },
    )[0]["id"]
    p1 = prompt_file.read_text(encoding="utf-8")
    assert "course:" in p1
    assert ">>> [0:00] Graphs model vertices and edges." in p1
    assert "underlying authored source (app/study/units/graphs.json · blocks[0]):" in p1

    # Turn 2a: exact same second and paused state (1.4s) -> deduplicated cleanly (no context).
    m2a = {"kind": "audio", "stem": audio_stem, "time_s": 1.4, "paused": True}
    send(
        preview,
        token,
        {
            "chat": chat,
            "text": "Say that simpler.",
            "media": m2a,
            "scope": "audio",
            "section": "0:01 · Connections · Graphs Audio Walkthrough",
        },
    )
    assert "<course-app-context>" not in prompt_file.read_text(encoding="utf-8")

    # Turn 2b: same sentence, but resumed playback at 0:02 -> compact playback-only update
    # without repeating the transcript window or underlying authored source.
    m2b = {"kind": "audio", "stem": audio_stem, "time_s": 2.1, "paused": False}
    send(
        preview,
        token,
        {
            "chat": chat,
            "text": "Keep going.",
            "media": m2b,
            "scope": "audio",
            "section": "0:02 · Connections · Graphs Audio Walkthrough",
        },
    )
    p2b = prompt_file.read_text(encoding="utf-8")
    assert "playback: playing at 0:02 / 0:10" in p2b
    assert ">>>" not in p2b
    assert "underlying authored source" not in p2b

    # Turn 3: moved to sentence 1 (3.0s, still Ch 1) -> brief packet without repeated blocks[0].
    m3 = {"kind": "audio", "stem": audio_stem, "time_s": 3.0, "paused": True}
    send(
        preview,
        token,
        {
            "chat": chat,
            "text": "Why neighbors?",
            "media": m3,
            "scope": "audio",
            "section": "0:03 · Connections · Graphs Audio Walkthrough",
        },
    )
    p3 = prompt_file.read_text(encoding="utf-8")
    assert "course:" not in p3
    assert ">>> [0:02] Neighbors share an edge." in p3
    assert "underlying authored source" not in p3

    # Turn 4: scrubbed into Ch 2 (6.0s) -> brief packet WITH Ch 2's blocks[1].
    m4 = {"kind": "audio", "stem": audio_stem, "time_s": 6.0, "paused": True}
    send(
        preview,
        token,
        {
            "chat": chat,
            "text": "Explain paths.",
            "media": m4,
            "scope": "audio",
            "section": "0:06 · Paths and cycles · Graphs Audio Walkthrough",
        },
    )
    p4 = prompt_file.read_text(encoding="utf-8")
    assert ">>> [0:05] A path follows edges step by step." in p4
    assert "underlying authored source (app/study/units/graphs.json · blocks[1]):" in p4

    # Verify saved thread metadata records context_kind="audio" and replays timestamps.
    saved = call(preview, f"chats/{chat}", token=token)
    student_msgs = [m for m in saved["messages"] if m["role"] == "student"]
    assert all(m["context_kind"] == "audio" for m in student_msgs)
    found = ask_threads.read(project, UUID(chat))
    ask_threads.save(project, found.model_copy(update={"provider": "codex", "session": ""}))
    send(preview, token, {"chat": chat, "text": "Summarize."})
    replayed = prompt_file.read_text(encoding="utf-8")
    assert "(at 0:06 · Paths and cycles · Graphs Audio Walkthrough)" in replayed


def test_video_media_context_reaches_agent_with_on_screen_notes_and_updates_on_seek(
    preview: str, project: Path, tmp_path: Path
) -> None:
    _, video_stem = _install_sample_media(project)
    token = call(preview, "status")["token"]
    prompt_file = tmp_path / "prompt.txt"

    first = send(
        preview,
        token,
        {
            "text": "What is on screen here?",
            "media": {"kind": "video", "stem": video_stem, "time_s": 1.4, "paused": True},
            "scope": "video",
            "section": "0:01 · Weighted edges · Graphs Visual Walkthrough",
            "place": "Graphs Visual Walkthrough",
        },
    )
    p1 = prompt_file.read_text(encoding="utf-8")
    assert "workspace: Video Notes (Lesson Video Explainer) · Graphs Visual Walkthrough" in p1
    assert "playback: paused at 0:01 / 0:02" in p1
    assert ">>> [0:01] Directed edges carry weights." in p1
    assert r"math: w(u, v) > 0" in p1
    assert "underlying authored source (app/study/units/graphs.json · blocks[1]):" in p1

    # Scrubbing back to beat 1 (0.4s) sends fresh brief packet for beat 1.
    send(
        preview,
        token,
        {
            "chat": first[0]["id"],
            "text": "And earlier?",
            "media": {"kind": "video", "stem": video_stem, "time_s": 0.4, "paused": True},
            "scope": "video",
            "section": "0:00 · Nodes · Graphs Visual Walkthrough",
        },
    )
    p2 = prompt_file.read_text(encoding="utf-8")
    assert ">>> [0:00] Vertices hold states." in p2
    assert r"math: w(u, v) > 0" not in p2


def test_video_same_chapter_beat_switch_reloads_new_authored_block(
    preview: str, project: Path, tmp_path: Path
) -> None:
    import hashlib
    from datetime import UTC, datetime

    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media.video_content import (
        BeatTiming,
        ChapterBound,
        Cue,
        FileReceipt,
        Manifest,
        Receipt,
        unit_revision,
    )
    from tum_mcp.course.project.store import load_state

    fixtures = Path(__file__).parents[1] / "fixtures"
    course_key = load_state(project).course.key
    graphs = next(u for u in read_content(project).units if u.key == "graphs")
    rev = unit_revision(graphs)
    zero_sha = "0" * 64
    stem = "02_same-ch-video"

    def write_video(rel: str, raw: bytes) -> FileReceipt:
        path = project / "videos" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return FileReceipt(path=rel, sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))

    v_files = {
        "track": write_video(f"tracks/{stem}.mp4", (fixtures / "video/clip.mp4").read_bytes()),
        "captions": write_video(f"captions/{stem}.vtt", b"WEBVTT\n"),
        "chapters": write_video(f"chapters/{stem}.vtt", b"WEBVTT\n"),
        "chapter_index": write_video(f"chapters/{stem}.json", b"[]"),
        "poster": write_video(f"posters/{stem}.jpg", (fixtures / "video/poster.jpg").read_bytes()),
        "transcript": write_video(f"narration/{stem}.txt", b"Intro then paths.\n"),
    }
    sb_raw = json.dumps(
        {
            "chapters": [
                {
                    "key": "c01",
                    "beats": [
                        {
                            "key": "b01",
                            "kind": "hook",
                            "locators": [{"kind": "block", "ref": "blocks[0]"}],
                        },
                        {
                            "key": "b02",
                            "kind": "mechanism",
                            "locators": [{"kind": "block", "ref": "blocks[1]"}],
                        },
                    ],
                }
            ]
        }
    ).encode()
    sb_path = project / "videos" / f"storyboards/{stem}.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_bytes(sb_raw)
    receipt = Receipt(
        stem=stem,
        title="Same Chapter Beats",
        language="en",
        made_for_revision=rev,
        inputs={
            "storyboard": hashlib.sha256(sb_raw).hexdigest(),
            "scene": zero_sha,
            "style": zero_sha,
            "timing": zero_sha,
            "voice": zero_sha,
        },
        render_profile="standard",
        narrated=True,
        duration=2.0,
        files=v_files,
        checks=("ok",),
        teaching_review="ok",
        visual_review="performed",
        run="r-abcdef02",
        published_at=datetime.now(UTC),
        unit="graphs",
        unit_hash=zero_sha,
        chapters=(ChapterBound(key="c01", title="Overview", start=0.0, end=2.0),),
        objectives=(graphs.objectives[0].key,) if graphs.objectives else ("o1",),
        beats=(
            BeatTiming(
                key="b01",
                chapter="c01",
                start=0.0,
                duration=1.0,
                cues=(Cue(start=0.0, end=0.9, text="First beat covers block zero."),),
            ),
            BeatTiming(
                key="b02",
                chapter="c01",
                start=1.0,
                duration=1.0,
                cues=(Cue(start=1.0, end=2.0, text="Second beat moves to block one."),),
            ),
        ),
    )
    (project / "videos/manifest.json").write_text(
        Manifest(course_key=course_key, videos={stem: receipt}).model_dump_json(indent=1),
        encoding="utf-8",
    )

    token = call(preview, "status")["token"]
    prompt_file = tmp_path / "prompt.txt"
    first = send(
        preview,
        token,
        {
            "text": "Explain beat 1",
            "media": {"kind": "video", "stem": stem, "time_s": 0.3, "paused": True},
            "scope": "video",
            "section": "0:00 · Overview · Same Chapter Beats",
            "place": "Same Chapter Beats",
        },
    )
    assert "underlying authored source (app/study/units/graphs.json · blocks[0]):" in (
        prompt_file.read_text(encoding="utf-8")
    )

    # Moving to beat 2 within the SAME chapter reloads blocks[1] because source_label changed.
    send(
        preview,
        token,
        {
            "chat": first[0]["id"],
            "text": "Now beat 2?",
            "media": {"kind": "video", "stem": stem, "time_s": 1.4, "paused": True},
            "scope": "video",
            "section": "0:01 · Overview · Same Chapter Beats",
        },
    )
    p2 = prompt_file.read_text(encoding="utf-8")
    assert ">>> [0:01] Second beat moves to block one." in p2
    assert "underlying authored source (app/study/units/graphs.json · blocks[1]):" in p2


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_ask_tracks_audio_note_pause_read_along_and_video_note_in_browser(
    preview: str, project: Path, tmp_path: Path, course_browser: Browser
) -> None:
    audio_stem, _ = _install_sample_media(project)
    prompt_file = tmp_path / "prompt.txt"

    with course_browser.new_page(viewport={"width": 1200, "height": 760}) as page:
        # 1. Dedicated Audio Note page: seek/pause mid-sentence at ~6.2s (sentence starts at 5.0s)
        # -> Ask preserves exact playback timestamp 0:06 while anchoring transcript to [0:05].
        page.goto(f"{preview}/#audio/{audio_stem}")
        expect(page.locator(".audio-player")).to_be_visible()
        page.locator(".audio-chapter-go").nth(1).click()
        page.locator(".audio-player .audio-main").click()
        seek_box = page.locator(".audio-player .audio-seek").bounding_box()
        assert seek_box is not None
        page.mouse.click(
            seek_box["x"] + seek_box["width"] * (6.3 / 10.4),
            seek_box["y"] + seek_box["height"] / 2,
        )
        page.get_by_role("button", name="Ask agent", exact=True).click()
        ctx = page.locator(".ask-context-slot .ask-context.is-audio")
        expect(ctx).to_be_visible()
        expect(ctx).to_contain_text("Paused 0:06")
        expect(ctx).to_contain_text("Paths and cycles")

        box = page.get_by_role("textbox", name="Message")
        box.fill("Explain paths here")
        box.press("Enter")
        expect(page.locator(".ask-thread .ask-context.is-audio.is-sent")).to_contain_text(
            "0:06 · Paths and cycles"
        )
        expect(page.locator(".ask-answer")).to_be_visible()
        prompt = prompt_file.read_text(encoding="utf-8")
        assert "workspace: Audio Notes (Lesson) · Graphs Audio Walkthrough" in prompt
        assert "playback: paused at 0:06 / 0:10" in prompt
        assert ">>> [0:05] A path follows edges step by step." in prompt

        # 2. Read-Along text selection on Audio page pins exact quote + timestamp without playing;
        # closing Ask without sending and collapsing selection clears stale selection on reopen.
        page.evaluate(
            """() => {
              const span = document.querySelectorAll('.audio-sentence')[3];
              const range = document.createRange();
              range.selectNodeContents(span);
              const sel = getSelection();
              sel.removeAllRanges();
              sel.addRange(range);
              document.dispatchEvent(new Event('selectionchange'));
            }"""
        )
        expect(page.locator(".ask-context-slot .ask-context-quote")).to_contain_text(
            "A cycle returns to its start."
        )
        expect(page.locator(".ask-context-slot .ask-context-place")).to_contain_text("0:07")
        page.get_by_role("button", name="Close", exact=True).click()
        page.evaluate("() => getSelection().removeAllRanges()")
        page.get_by_role("button", name="Ask agent", exact=True).click()
        expect(page.locator(".ask-context-slot .ask-context-quote")).to_have_count(0)
        expect(page.locator(".ask-context-slot .ask-context.is-audio")).to_contain_text(
            "Paused 0:06"
        )

        # 3. Embedded Study Video Note + paused mini-player dock priority on a reading page:
        # Navigating from the paused Audio track to #graphs/content yields to the Study section
        # (neither the stale paused dock nor the untouched video hijacks the reading view).
        page.goto(f"{preview}/#graphs/content")
        expect(page.locator(".video-note video")).to_be_visible()
        expect(page.locator(".audio-dock")).to_be_visible()
        page.get_by_role("button", name="New chat", exact=True).click()
        expect(page.locator(".ask-context-slot .ask-context.is-section")).to_be_visible()

        # Clicking the Audio mini-player dock (Play then Pause) immediately hands Ask back to Audio.
        page.locator(".audio-dock .audio-main").click()
        page.locator(".audio-dock .audio-main").click()
        expect(page.locator(".ask-context-slot .ask-context.is-audio")).to_be_visible()

        # A late seeked or pause from a different player cannot steal this choice.
        page.locator(".video-note video").evaluate(
            """video => {
                video.dispatchEvent(new Event('seeked'));
                video.dispatchEvent(new Event('pause'));
            }"""
        )
        expect(page.locator(".ask-context-slot .ask-context.is-audio")).to_be_visible()
        # Use the actual seek control to move to the second chapter.
        page.locator(".video-note video").evaluate("video => video.load()")
        page.wait_for_function("() => document.querySelector('.video-note video').readyState >= 1")
        page.locator(".player-seek").press("PageUp")
        vctx = page.locator(".ask-context-slot .ask-context.is-video")
        expect(vctx).to_be_visible()
        expect(vctx).to_contain_text("Paused 0:01")
        expect(vctx).to_contain_text("Weighted edges")

        box = page.get_by_role("textbox", name="Message")
        box.fill("Why do edges carry weights?")
        box.press("Enter")
        expect(page.locator(".ask-thread .ask-context.is-video.is-sent")).to_contain_text(
            "0:01 · Weighted edges"
        )
        expect(page.locator(".ask-answer")).to_be_visible()
        vprompt = prompt_file.read_text(encoding="utf-8")
        assert (
            "workspace: Video Notes (Lesson Video Explainer) · Graphs Visual Walkthrough" in vprompt
        )
        assert ">>> [0:01] Directed edges carry weights." in vprompt
        assert r"math: w(u, v) > 0" in vprompt

        # 4. Reloading #graphs/content with saved Audio playback (> 5s, triggering async restore
        # seek on loadedmetadata) must NOT hijack Ask away from the Study section.
        page.evaluate(
            """(stem) => {
              const key = Object.keys(localStorage).find(
                k => k.includes(':audio') && !k.endsWith(':prefs')
              );
              const saved = JSON.parse(localStorage.getItem(key) || '{"tracks":{}}');
              saved.last = stem;
              saved.closed = false;
              saved.tracks[stem] = { ...(saved.tracks[stem] || {}), time: 8, done: false };
              localStorage.setItem(key, JSON.stringify(saved));
            }""",
            audio_stem,
        )
        page.reload()
        expect(page.locator(".audio-dock")).to_be_visible()
        # Waiting for "Paths and cycles" (starts at 5.0s) proves the async restore seek (8 - 3 = 5s)
        # has actually completed on loadedmetadata; Ask must still keep the Study section.
        expect(page.locator(".audio-dock")).to_contain_text("Paths and cycles")
        page.get_by_role("button", name="Ask agent", exact=True).click()
        expect(page.locator(".ask-context-slot .ask-context.is-section")).to_be_visible()

        # Navigating to #home with that stale paused dock open must not reattach paused audio —
        # even when Ask was closed during navigation and reopened on #home.
        page.get_by_role("button", name="Close", exact=True).click()
        page.locator(".audio-dock .audio-main").click()
        page.locator(".audio-dock .audio-main").click()
        page.goto(f"{preview}/#home")
        page.get_by_role("button", name="Ask agent", exact=True).click()
        expect(page.locator(".ask-context-slot .ask-context")).to_have_count(0)

        # Closing the dock, replaying that same track from its page, and navigating away while
        # playing reopens the dock and preserves live playing Audio context in Ask.
        page.locator(".audio-dock").get_by_role("button", name="Close player").click()
        expect(page.locator(".audio-dock")).to_be_hidden()
        page.goto(f"{preview}/#audio/{audio_stem}")
        page.locator(".audio-player .audio-main").click()
        page.goto(f"{preview}/#home")
        expect(page.locator(".audio-dock")).to_be_visible()
        expect(page.locator(".ask-context-slot .ask-context.is-audio")).to_be_visible()
        page.locator(".audio-dock .audio-main").click()


def test_ask_checks_sheet_mock_and_lecture_children_together():
    from tum_mcp.course.app.ask_edits import _items

    routes = [
        "exam/sheet",
        "exam/mock/m/q1",
        "exam/mock/m/q2",
        "lecture/topic",
        "lecture/topic/intro",
        "lecture/topic/end",
    ]
    assert set(
        _items(
            routes + ["study/topic", "exam/mock/other/q1"],
            [
                "app/exam/concepts/queue.json",
                "app/exam/mocks/m.json",
                "app/lectures/lectures/topic.json",
            ],
        )
    ) == set(routes)


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
@pytest.mark.parametrize("failure", ["read", "write", "corrupt"])
def test_tab_storage_does_not_interrupt_ask(preview, course_browser, failure):
    with course_browser.new_page() as page:
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script(
            """(() => {
            const failure='FAILURE';
            const blocked=()=>{throw new DOMException('unavailable','SecurityError')};
            if (failure==='read') Object.defineProperty(window,'sessionStorage',{get:blocked});
            else if (failure==='write') {
                Object.defineProperty(Storage.prototype,'setItem',{value:blocked});
            } else Object.defineProperty(Storage.prototype,'getItem',{
                value:key=>key.endsWith(':ask-restore')?'{':null
            });
        })()""".replace("FAILURE", failure)
        )
        page.goto(preview + "/#graphs/content")
        page.get_by_role("button", name="Ask agent", exact=True).click(timeout=3000)
        box = page.get_by_role("textbox", name="Message")
        box.fill("Why?", timeout=2500)
        box.press("Enter")
        expect(page.locator(".ask-answer")).to_contain_text("orders the frontier", timeout=4500)
        assert not errors


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_antigravity_only_reuses_private_existing_fallback_on_mac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app.ask_antigravity import _environment

    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    path = home / ".gemini" / "antigravity-acp" / "antigravity-oauth-token"
    path.parent.mkdir(parents=True)
    flag = "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"
    monkeypatch.setattr(sys, "platform", "darwin")
    assert flag not in _environment(home)
    path.touch(mode=0o600)
    assert _environment(home)[flag] == "true"
    path.chmod(0o644)
    assert flag not in _environment(home)
    path.chmod(0o600)
    monkeypatch.setattr(sys, "platform", "linux")
    assert flag not in _environment(home)


def test_practice_edit_summary_uses_question_position_instead_of_local_path() -> None:
    from tum_mcp.course.app import ask_edits

    def unit(prompt: str) -> bytes:
        return json.dumps(
            {
                "title": "Search methods",
                "blocks": [{"title": "Another section"}],
                "questions": [{"prompt": "First"}, {"prompt": prompt}],
            }
        ).encode()

    changes = {"app/study/units/search.json": (unit("Why?"), unit("Which method?"))}
    assert ask_edits.sections(changes) == ["Search methods"]
    assert (
        ask_edits.change_summary(changes, "Updated [file](file:///course/search.json)")
        == "Updated practice question 2 in Search methods."
    )


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_recording_proposal_in_preview(
    project: Path, preview: str, course_browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_audio_notes import editable_audio

    from tum_mcp.course.app.ask_media import _receipts, revision

    (project / "audio").mkdir()
    (project / "audio/voice.json").write_text(
        json.dumps(
            {
                "profiles": {
                    "narrator": {
                        "provider": "kokoro",
                        "route": "local",
                        "voice": "af_heart",
                        "language": "en-us",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    stem, _ = editable_audio(project, monkeypatch)
    before = _receipts(project, "audio")[stem]
    with course_browser.new_context(viewport={"width": 1350, "height": 850}) as context:
        page = context.new_page()
        page.goto(f"{preview}/#audio/{stem}")
        page.locator(".audio-sentence").first.click()
        page.locator(".audio-player .audio-main").click()
        page.get_by_role("button", name="Ask agent", exact=True).click()
        box = page.locator(".ask-input textarea")
        box.fill("Change this pause to 1.4 seconds")
        box.press("Enter")
        proposal = page.locator(".ask-recording")
        expect(proposal).to_contain_text("from the default to 1.4 seconds?", timeout=10000)
        assert _receipts(project, "audio")[stem] == before
        proposal.get_by_text("Apply edit").click()
        expect(proposal).to_contain_text("is now 1.4 seconds", timeout=15000)
        proposal.get_by_text("Replay change").click()
        expect(page.locator(".audio-player .audio-main")).to_have_attribute("aria-label", "Pause")
        page.locator(".audio-player .audio-main").click()
        saved_revision = """stem => {
            const key = Object.keys(localStorage).find(k => k.endsWith(':audio:v1'));
            return JSON.parse(localStorage.getItem(key)).tracks[stem].mediaRevision;
        }"""
        assert page.evaluate(saved_revision, stem) == revision(_receipts(project, "audio")[stem])
        proposal.get_by_text("Undo").click()
        expect(proposal).to_contain_text("Restored the pause")
        assert _receipts(project, "audio")[stem] == before
        # A fresh tab after Undo can save the restored revision. A late pause in the
        # older tab must not overwrite that progress.
        with page.context.new_page() as restored:
            restored.goto(f"{preview}/#audio/{stem}")
            restored.locator(".audio-sentence").first.click()
            restored.locator(".audio-player .audio-main").click()
            assert restored.evaluate(saved_revision, stem) == revision(before)
            page.locator(".audio-player .audio-main").click()
            page.locator(".audio-player .audio-main").click()
            assert page.evaluate(saved_revision, stem) == revision(before)
        page.reload()
        page.get_by_role("button", name="Ask agent", exact=True).click()
        proposal.get_by_text("Redo").click()
        expect(proposal).to_contain_text("is now 1.4 seconds")


def test_dictation_preview_validates_the_request_before_recognition(
    preview: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app.ask_dictation import MAX_BYTES, Dictation

    token = call(preview, "status")["token"]
    assert request(preview, "dictation")[0] == 403
    assert request(preview, "dictation/setup", {})[0] == 403
    assert call(preview, "dictation", token=token) == {"state": "new"}
    assert request(preview, "dictation/setup", {"url": "bad"}, {"X-Ask-Token": token})[0] == 400
    assert request(preview, "dictation", {}, {"X-Ask-Token": token})[0] == 400
    seen = []

    def recognize(self, audio):
        seen.append(len(audio))
        return {"text": "Question?"}

    monkeypatch.setattr(Dictation, "recognize", recognize)

    def upload(size: int, origin: str = preview) -> int:
        connection = HTTPConnection(preview.removeprefix("http://"), timeout=5)
        try:
            headers = {
                "Origin": origin,
                "X-Ask-Token": token,
                "Content-Type": "application/octet-stream",
                "Content-Length": str(size),
            }
            connection.request(
                "POST",
                "/_study/agent/dictation",
                bytes(size) if size <= MAX_BYTES else b"",
                headers,
            )
            return connection.getresponse().status
        finally:
            connection.close()

    assert upload(4, "https://example.org") == 403
    for size in (0, 3, MAX_BYTES + 2):
        assert upload(size) == 400
    assert upload(MAX_BYTES) == 200
    assert seen == [MAX_BYTES]


# Send a generated waveform through the actual browser audio graph and worklet. No device prompt.
_MICROPHONE = """
  window.calls = 0;
  window.mic = () => {
    const ctx = new AudioContext({ sampleRate: 16000 });
    const output = ctx.createMediaStreamDestination();
    const tone = ctx.createOscillator();
    if (!window.silent) tone.connect(output);
    tone.start();
    ctx.resume();
    window.track = output.stream.getAudioTracks()[0];
    return output.stream;
  };
  window.testCapture = async () => {
    window.calls++;
    if (window.deny === true) throw new DOMException('Denied', 'NotAllowedError');
    if (window.delay) return new Promise(resolve => { window.grant = () => resolve(mic()); });
    return mic();
  };
  Object.defineProperty(navigator, 'mediaDevices', { value: { getUserMedia: window.testCapture } });
"""


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_dictation_setup_edit_cancel_and_permission_recovery(
    preview: str, course_browser: Browser, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from tum_mcp.course.app.ask_dictation import Dictation

    state = {"state": "new"}
    seen = []

    def setup(self):
        state.update(state="ready")
        return {"state": "installing", "message": "Downloading dictation", "percent": 62}

    def recognize(self, audio):
        if audio is not None:
            seen.append(audio)
        return {"text": "What is a path?"}

    monkeypatch.setattr(Dictation, "status", lambda self: state)
    monkeypatch.setattr(Dictation, "setup", setup)
    monkeypatch.setattr(Dictation, "recognize", recognize)
    with course_browser.new_page(viewport={"width": 1060, "height": 704}) as page:
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(_MICROPHONE)
        page.goto(preview + "/#graphs/content")
        assert page.evaluate("navigator.mediaDevices.getUserMedia === window.testCapture")

        def control(name):
            return page.get_by_role("button", name=name, exact=True)

        control("Ask agent").click()
        box = page.get_by_role("textbox", name="Message")

        def button_size(name):
            return control(name).evaluate("""button => {
              const style = getComputedStyle(button);
              const inset = parseFloat(style.borderLeftWidth);
              return [button.offsetWidth, button.offsetHeight, button.offsetWidth - 2*inset,
                      parseFloat(style.borderRadius) - inset];
            }""")

        control("Dictate").hover()
        assert button_size("Dictate") == button_size("Send") == [44, 44, 32, 6]
        box.fill("Before old after")
        box.evaluate("(el) => el.setSelectionRange(7, 10)")
        control("Dictate").click()
        expect(control("Set up dictation")).to_be_visible()
        assert state["state"] == "new" and page.evaluate("calls") == 0
        control("Set up dictation").click()
        expect(page.locator(".dictation-info")).to_contain_text("62%")
        finish = control("Finish dictation")
        expect(finish).to_be_visible()
        expect(control("Cancel dictation")).to_have_count(0)
        expect(finish).to_be_focused()
        assert button_size("Finish dictation") == [44, 44, 32, 16]
        box.press("Enter")
        expect(page.locator(".dictation-time")).to_have_text("0:01")
        finish.click()
        expect(box).to_have_value("Before What is a path? after")
        expect(box).to_be_focused()
        assert page.evaluate("track.readyState") == "ended"
        assert len(seen) == 1 and len(seen[0]) >= 32000 and any(seen[0])
        box.press("ControlOrMeta+z")
        expect(box).to_have_value("Before old after")
        box.press("ControlOrMeta+Shift+z")
        expect(box).to_have_value("Before What is a path? after")

        control("Dictate").click()
        expect(finish).to_be_visible()
        box.fill("I changed this")
        expect(page.locator(".dictation-time")).to_have_text("0:01")
        finish.click()
        expect(control("Insert at cursor")).to_be_visible()
        expect(box).to_have_value("I changed this")
        control("Insert at cursor").click()
        expect(box).to_have_value("I changed this What is a path?")

        page.evaluate("window.deny = true")
        control("Dictate").click()
        expect(page.locator(".dictation-info")).to_contain_text("Allow microphone access")
        page.evaluate("window.deny = false; window.delay = true")
        control("Dictate").click()
        page.wait_for_function("() => !!window.grant")
        control("Cancel dictation").click()
        page.evaluate("grant()")
        page.wait_for_function("() => track.readyState === 'ended'")
        page.evaluate("window.delay = false")
        control("Dictate").click()
        expect(finish).to_be_visible()
        page.keyboard.press("Escape")
        expect(box).to_have_value("I changed this What is a path?")
        assert page.evaluate("track.readyState") == "ended"
        control("Dictate").click()
        expect(finish).to_be_visible()
        control("New chat").click()
        page.wait_for_function("() => track.readyState === 'ended'")
        assert len(seen) == 2
        assert not (tmp_path / "prompt.txt").exists()
        assert not errors


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_dictation_holds_playback_context_and_obeys_manual_seek(
    project: Path, preview: str, course_browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app.ask_dictation import Dictation

    stem, _ = _install_sample_media(project)
    monkeypatch.setattr(Dictation, "status", lambda self: {"state": "ready"})
    monkeypatch.setattr(Dictation, "recognize", lambda self, audio: {"text": "Why?"})
    with course_browser.new_page(viewport={"width": 1350, "height": 800}) as page:
        page.add_init_script(_MICROPHONE)
        page.goto(f"{preview}/#audio/{stem}")
        assert page.evaluate("navigator.mediaDevices.getUserMedia === window.testCapture")
        play = page.locator(".audio-player .audio-main")
        play.click()
        expect(play).to_have_attribute("aria-label", "Pause")
        page.get_by_role("button", name="Ask agent", exact=True).click()
        mic = page.get_by_role("button", name="Dictate", exact=True)
        finish = page.get_by_role("button", name="Finish dictation")
        mic.click()
        expect(finish).to_be_visible()
        expect(play).to_have_attribute("aria-label", "Play")
        chip = page.locator(".ask-context-slot .ask-context")
        moment = chip.inner_text()
        assert "Selected" in moment
        expect(page.locator(".dictation-time")).to_have_text("0:01")
        finish.click()
        expect(play).to_have_attribute("aria-label", "Pause")
        box = page.get_by_role("textbox", name="Message")
        expect(box).to_have_value("Why?")
        assert chip.inner_text() == moment

        mic.click()
        expect(finish).to_be_visible()
        seek = page.locator(".audio-player .audio-seek")
        seek.click()
        finish.press("Escape")
        expect(play).to_have_attribute("aria-label", "Play")
        expect(box).to_have_value("Why?")
        page.get_by_role("button", name="Remove context").click()
        page.evaluate("window.silent = true")
        mic.click()
        expect(finish).to_be_visible()
        finish.click()
        expect(page.locator(".dictation-info")).to_contain_text("No speech detected")
        expect(chip).to_have_count(0)
        expect(box).to_have_value("Why?")
        mic.click()
        expect(finish).to_be_visible()
        page.evaluate("track.dispatchEvent(new Event('ended'))")
        expect(page.locator(".dictation-info")).to_contain_text("Microphone disconnected")
        assert page.evaluate("track.readyState") == "ended"

        # Continuous speech shares one second. Repeats around a real pause survive.
        assert page.evaluate("""async () => {
          const { phrases } = await import('/runtime/ask/dictation.mjs');
          const lengths = [], words = ['Is A star', 'a star very', 'very useful?'];
          const recognize = async (path, data) => {
            if (path === 'dictation/warm') return;
            lengths.push(data.length / 16000);
            return { text: words.shift() };
          };
          const audio = phrases(recognize, new AbortController().signal, e => { throw e; });
          for (const [seconds, level] of [[38, 800], [16, 0], [1, 800]]) {
            for (let n = 0; n < seconds * 20; n++) audio.add(new Int16Array(800).fill(level));
          }
          return [await audio.finish(), lengths];
        }""") == ["Is A star very very useful?", [24, 15.35, 1.65]]


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_dictation_hint_only_follows_retained_speech_to_the_provider(
    preview: str, course_browser: Browser, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from tum_mcp.course.app.ask_dictation import Dictation

    question = "A fair die has sick faces. A fair die has sick faces."
    monkeypatch.setattr(Dictation, "status", lambda self: {"state": "ready"})
    monkeypatch.setattr(Dictation, "recognize", lambda self, audio: {"text": question})
    log = tmp_path / "prompt.txt"
    with course_browser.new_page() as page:
        page.add_init_script(_MICROPHONE)
        page.goto(preview + "/#graphs/content")
        page.get_by_role("button", name="Ask agent", exact=True).click()
        box = page.get_by_role("textbox", name="Message")
        mic = page.get_by_role("button", name="Dictate", exact=True)

        def dictate():
            mic.click()
            expect(page.locator(".dictation-time")).to_have_text("0:01")
            page.get_by_role("button", name="Finish dictation").click()
            expect(box).to_have_value(question)

        dictate()
        box.press("ControlOrMeta+z")
        expect(box).to_have_value("")
        box.press("ControlOrMeta+Shift+z")
        expect(box).to_have_value(question)
        page.keyboard.insert_text(" What is P(4)?")
        raw = question + " What is P(4)?"
        expect(box).to_have_value(raw)
        assert not log.exists()
        box.press("Enter")
        expect(page.locator(".ask-answer")).to_have_count(1)
        expect(page.get_by_role("button", name="Send", exact=True)).to_be_enabled()
        prompt = log.read_text(encoding="utf-8")
        assert "This message includes dictation" in prompt
        assert "ask one focused question" in prompt
        assert "negations" in prompt
        assert prompt.rstrip().endswith(raw)
        expect(page.locator(".ask-user")).to_have_text(raw)
        token = call(preview, "status")["token"]
        chat_id = call(preview, "chats", token=token)["chats"][0]["id"]
        history = call(preview, f"chats/{chat_id}", token=token)
        assert history["messages"][0]["text"] == raw
        assert "This message includes dictation" not in json.dumps(history)

        dictate()
        box.select_text()
        page.keyboard.insert_text("A fair die has seven faces in this example.")
        box.press("Enter")
        expect(page.locator(".ask-answer")).to_have_count(2)
        expect(page.get_by_role("button", name="Send", exact=True)).to_be_enabled()
        prompt = log.read_text(encoding="utf-8")
        assert "seven faces" in prompt
        assert "This message includes dictation" not in prompt


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
@pytest.mark.parametrize("width,stop_agent_first", [(320, True), (1060, False)])
def test_dictation_and_agent_stop_independently(
    preview, course_browser, monkeypatch, width, stop_agent_first
):
    from threading import Event

    from tum_mcp.course.app.ask_api import Service
    from tum_mcp.course.app.ask_dictation import Dictation

    interrupted = Event()
    started = Event()

    def reply(self, *args):
        yield {"type": "status", "text": "Reading"}
        started.set()
        interrupted.wait(15)
        yield {"type": "done", "edited": False}

    monkeypatch.setattr(Service, "_run", reply)
    monkeypatch.setattr(Service, "interrupt", lambda self, chat: interrupted.set())
    monkeypatch.setattr(Dictation, "status", lambda self: {"state": "ready"})
    monkeypatch.setattr(Dictation, "recognize", lambda self, audio: {"text": "Next question"})
    with course_browser.new_page(viewport={"width": width, "height": 704}) as page:
        page.add_init_script(_MICROPHONE)
        page.goto(preview + "/#graphs/content")

        def control(name):
            return page.get_by_role("button", name=name, exact=True)

        control("Ask agent").click()
        box = page.get_by_role("textbox", name="Message")
        mic, send = control("Dictate"), control("Send")
        positions = [item.bounding_box()["x"] for item in (mic, send)]
        box.fill("First question")
        send.click()
        assert started.wait(5)
        stop = control("Stop agent")
        expect(stop).to_be_visible()
        mic.click()
        finish = control("Finish dictation")
        expect(page.locator(".dictation-time")).to_have_text("0:01")
        assert [item.bounding_box()["x"] for item in (finish, stop)] == positions
        box.press("Enter")
        assert not interrupted.is_set()
        if stop_agent_first:
            stop.click()
            expect(send).to_be_disabled()
            assert page.evaluate("track.readyState") == "live"
        finish.click()
        expect(box).to_have_value("Next question")
        if not stop_agent_first:
            assert not interrupted.is_set()
            stop.click()
        expect(send).to_be_enabled()
        assert interrupted.is_set()
        expect(mic).to_be_visible()
        expect(box).to_have_value("Next question")
        expect(page.locator(".ask-user")).to_have_count(1)


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_ask_keeps_a_deliberate_choice_until_send(preview, course_browser, tmp_path):
    with course_browser.new_page(viewport={"width": 1280, "height": 720}) as page:
        page.goto(preview + "/#graphs/content")
        first = page.locator(".read-section .reading-material").first
        second = page.locator(".read-section .reading-material").nth(1)
        title = "A small language for connections"
        first.locator("p").first.click()
        launch = page.locator(".ask-launch")
        launch.click()
        slot = page.locator(".ask-context-slot")
        expect(slot.locator(".ask-context-title")).to_have_text(title)
        expect(slot.get_by_role("button", name="Follow page")).to_be_visible()
        second.scroll_into_view_if_needed()
        second.hover()
        draft = page.get_by_role("textbox", name="Message")
        draft.fill("Why?")
        second.locator("p").first.click()
        expect(slot.get_by_role("button", name="Use ", exact=False)).to_be_visible()
        expect(slot.locator(".ask-context-title")).to_have_text(title)
        page.locator(".ask-head").get_by_role("button", name="Close", exact=True).click()
        launch.click()
        expect(draft).to_have_value("Why?")
        with page.expect_request("**/_study/agent/send") as sent:
            draft.press("Enter")
        body = sent.value.post_data_json
        assert body["anchor"]["block_index"] == 0
        assert body["quote"] == "" and body["scope"] == "section"
        expect(page.locator(".ask-answer").last).to_contain_text("g(n)")
        prompt = (tmp_path / "prompt.txt").read_text(encoding="utf-8")
        assert "app/study/units/graphs.json · blocks[0]" in prompt
        page.reload()
        launch.click()
        expect(page.locator(".ask-thread .is-sent")).to_contain_text(title)


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
@pytest.mark.parametrize("width", [390, 1280])
def test_audio_dock_can_choose_a_moment_from_a_lesson(preview, project, course_browser, width):
    stem, _ = _install_sample_media(project)
    with course_browser.new_page(viewport={"width": width, "height": 780}, has_touch=True) as page:
        page.goto(f"{preview}/#audio/{stem}")
        page.locator(".audio-player .audio-main").tap()
        page.goto(f"{preview}/#graphs/content")
        dock = page.locator(".audio-dock")
        title = page.locator(".unit-summary").first
        title.tap()
        dock.locator(".audio-main").tap()
        page.locator(".ask-launch").tap()
        slot = page.locator(".ask-context-slot")
        expect(slot).to_contain_text("Paused")
        close = page.locator(".ask-head").get_by_role("button", name="Close", exact=True)
        if width > 800:
            assert dock.evaluate("""el => el.getBoundingClientRect().right <=
                document.querySelector('.ask-panel').getBoundingClientRect().left""")
        close.tap()
        title.tap()
        page.locator(".ask-launch").tap()
        expect(slot).to_contain_text("Think in graphs")
        box = page.get_by_role("textbox", name="Message")
        box.fill("Explain that again")
        close.tap()
        dock.get_by_role("button", name="Ask about this audio").tap()
        expect(page).to_have_url(f"{preview}/#graphs/content")
        expect(slot).to_contain_text("Think in graphs")
        slot.locator(".ask-use").tap()
        expect(slot).to_contain_text("Selected")
        with page.expect_request("**/_study/agent/send") as sent:
            page.locator(".ask-send").tap()
        payload = sent.value.post_data_json
        assert payload["media"]["stem"] == stem and payload["anchor"] is None
        assert payload["view"]["route"] == "graphs/content"
        expect(page.locator(".ask-answer").last).to_contain_text("g(n)")


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_ask_removal_and_reattachment_survive_browsing(preview, course_browser):
    with course_browser.new_page(viewport={"width": 1300, "height": 720}) as page:
        page.goto(preview + "/#graphs/content")
        expect(page.locator(".ask-launch")).to_be_visible()
        page.keyboard.press("Control+Alt+k")
        slot = page.locator(".ask-context-slot")
        slot.get_by_role("button", name="Remove context").click()
        page.locator(".reading-material").last.scroll_into_view_if_needed()
        page.locator(".ask-head").get_by_role("button", name="Close", exact=True).click()
        page.locator(".ask-launch").click()
        box = page.get_by_role("textbox", name="Message")
        box.fill("No attachment")
        expect(slot.locator(".ask-context")).to_have_count(0)
        with page.expect_request("**/_study/agent/send") as sent:
            box.press("Enter")
        body = sent.value.post_data_json
        assert not any(
            body[name] for name in ("anchor", "media", "quote", "section", "place", "view")
        )
        expect(page.locator(".ask-answer").last).to_contain_text("g(n)")
        slot.get_by_role("button", name="Remove context").click()
        page.locator(".read-section p").first.click()
        slot.get_by_role("button", name="Add context").click()
        expect(slot).to_contain_text("A small language for connections")
        slot.get_by_role("button", name="Follow page").click()
        expect(slot.get_by_role("button", name="Follow page")).to_have_count(0)


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_ask_rejects_a_stale_draft_without_losing_it(preview, project, course_browser, tmp_path):
    with course_browser.new_page(viewport={"width": 1280, "height": 720}) as page:
        page.goto(preview + "/#graphs/content")
        page.locator(".read-section p").first.click()
        page.locator(".ask-launch").click()
        box = page.get_by_role("textbox", name="Message")
        box.fill("Why?")
        unit = project / "app/study/units/graphs.json"
        value = json.loads(unit.read_bytes())
        value["title"] += " updated"
        unit.write_text(json.dumps(value))
        box.press("Enter")
        expect(page.locator(".ask-error").last).to_contain_text("changed")
        expect(box).to_have_value("Why?")
        expect(page.locator(".ask-context-slot")).to_contain_text("A small language")
        assert not (tmp_path / "prompt.txt").exists()
        page.get_by_role("button", name="Remove context").click()
        box.press("Enter")
        expect(page.locator(".ask-answer").last).to_contain_text("g(n)")


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_ask_sends_visible_card_and_choice_without_unrevealed_answers(
    preview, project, course_browser, tmp_path
):
    prompt = tmp_path / "prompt.txt"
    unit = json.loads((project / "app/study/units/graphs.json").read_bytes())
    with course_browser.new_page(viewport={"width": 1280, "height": 740}) as page:
        page.goto(preview + "/#graphs/flashcards")
        page.locator(".flashcard").click()
        page.locator(".ask-launch").click()
        slot = page.locator(".ask-context-slot")
        box = page.get_by_role("textbox", name="Message")
        expect(slot).to_contain_text("Card 1 · Answer")
        box.fill("Explain")
        page.locator(".flashcard").click()
        expect(slot.locator(".ask-use")).to_contain_text("Use Card 1")
        with page.expect_request("**/_study/agent/send") as sent:
            box.press("Enter")
        assert sent.value.post_data_json["view"]["face"] == "back"
        expect(page.locator(".ask-answer").last).to_contain_text("g(n)")
        assert "flashcard face: back" in prompt.read_text(encoding="utf-8")
        page.locator("#tab-practice").click()
        page.locator(".practice-question label.option").first.click()
        expect(slot).to_contain_text("Question 1")
        box.fill("Give me a hint")
        with page.expect_request("**/_study/agent/send") as sent:
            box.press("Enter")
        assert sent.value.post_data_json["view"]["chosen"]
        expect(page.locator(".ask-answer")).to_have_count(2)
        expect(page.locator(".ask-answer").last).to_contain_text("g(n)")
        packet = prompt.read_text(encoding="utf-8")
        assert unit["questions"][0]["key"] in packet
        assert '"correct":' not in packet and '"feedback":' not in packet


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_ask_scopes_a_paper_and_a_mock_to_the_clicked_task(
    preview, project, course_browser, tmp_path
):
    from material_fixture import exam_document, exam_project

    from tum_mcp.course.app.build import data_module
    from tum_mcp.course.content.exam import ExamContent
    from tum_mcp.course.content.exam_data import render_exam
    from tum_mcp.course.content.store import write_document

    (tmp_path / "exam").mkdir()
    exam = exam_document(exam_project(tmp_path / "exam"))
    mock = exam["mocks"][0]
    question = mock["questions"][0]
    mock["contexts"] = [{"key": "chat", "blocks": [question["statement"].pop()]}]
    question["context"] = "chat"
    question["parts"] = ["(a) Describe the loop.", "(b) Name the recipients."]
    answers = question["solution"]["answers"]
    answers[0]["label"] = "a"
    answers.append({"label": "b", "blocks": answers[0]["blocks"]})
    write_document(project, "exam", exam)
    module = project / "app/data.mjs"
    data = json.loads(
        module.read_text(encoding="utf-8").removeprefix("export default ").rstrip(";\n")
    )
    data["exam"] = render_exam(ExamContent.model_validate(exam))
    data["workspaces"].append("exam")
    module.write_bytes(data_module(data))
    prompt = tmp_path / "prompt.txt"
    with course_browser.new_page(viewport={"width": 1360, "height": 780}) as page:
        page.set_default_timeout(5000)
        page.goto(preview + "/#exam/mock/forecast-1")
        page.locator(".exam-parts > li").nth(1).click(position={"x": 8, "y": 8})
        page.locator(".ask-launch").click()
        slot = page.locator(".ask-context-slot")
        expect(slot).to_contain_text("Question 1(b)")
        box = page.get_by_role("textbox", name="Message")
        box.fill("Hint?")
        box.press("Enter")
        expect(page.locator(".ask-answer").last).to_contain_text("g(n)")
        packet = prompt.read_text(encoding="utf-8")
        assert "Name the recipients" in packet and "Chat room" in packet
        assert "Describe the loop" not in packet and "Loop over members" not in packet
        assert "logging decorator" not in packet
        page.goto(preview + "/#exam/paper/ws23-a")
        page.locator(".exam-card").first.click()
        page.locator('[data-field$="statement:0"]').first.click()
        expect(slot).to_contain_text("Question 1")
        box.fill("What about this one?")
        with page.expect_request("**/_study/agent/send") as sent:
            box.press("Enter")
        expect(page.locator(".ask-answer").last).to_contain_text("g(n)")
        packet = prompt.read_text(encoding="utf-8")
        assert "weather station" in packet and "The station is the subject" not in packet
        body = sent.value.post_data_json
        body["view"]["paper"] = "ws23-b"
        rejected = send(preview, call(preview, "status")["token"], body)
        assert rejected[0]["type"] == "error" and "changed" in rejected[0]["text"]


@pytest.fixture
def exercise_preview(exercise_project, tmp_path, monkeypatch):
    yield from _serve_preview(exercise_project, tmp_path, monkeypatch)


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
@pytest.mark.parametrize("exercise_project", ["responses"], indirect=True)
def test_ask_from_the_editor_attaches_location_without_private_work(
    exercise_preview, course_browser, tmp_path
):
    with course_browser.new_page(viewport={"width": 1440, "height": 780}) as page:
        page.set_default_timeout(5000)
        page.goto(exercise_preview + "/#exercises/responses/project-files/write")
        editor = page.get_by_label("Edit src/Counter.java", exact=True)
        editor.fill("first line\nprivate work in progress")
        page.locator(".ide-ask").click()
        slot = page.locator(".ask-context-slot")
        expect(slot).to_contain_text("src/Counter.java · 2")
        box = page.get_by_role("textbox", name="Message")
        box.fill("Explain the task")
        with page.expect_request("**/_study/agent/send") as sent:
            box.press("Enter")
        expect(page.locator(".ask-answer").last).to_contain_text("g(n)")
        prompt = (tmp_path / "prompt.txt").read_text(encoding="utf-8")
        assert "src/Counter.java" in prompt and "lines: 2–2" in prompt
        assert "private work" not in sent.value.post_data and "private work" not in prompt
        assert '"solution":' not in prompt


@pytest.fixture
def combined_preview(lecture_project, tmp_path, monkeypatch):
    from study_explore_fixture import add_explore

    from tum_mcp.course.app.build import build

    add_explore(lecture_project)
    build(lecture_project, publish=False)
    yield from _serve_preview(lecture_project, tmp_path, monkeypatch)


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)
def test_ask_resolves_lecture_notes_explore_and_steps(combined_preview, course_browser, tmp_path):
    with course_browser.new_page(viewport={"width": 1360, "height": 780}) as page:
        page.set_default_timeout(5000)
        box = page.get_by_role("textbox", name="Message")
        for index, (route, selector, title, source) in enumerate(
            (
                (
                    "lectures/bfs-lecture",
                    ".lecture-note-text",
                    "Counting adjacency entries",
                    "section n-adjacency",
                ),
                (
                    "bfs/explore",
                    ".explore-item .reading-material p",
                    "Historical context",
                    "explore item origin · block history",
                ),
                (
                    "exercises/sheet-1/sample-relaxation/candidate",
                    "[data-step-prompt]",
                    "Step 1",
                    "What is the cost through A?",
                ),
            )
        ):
            page.goto(f"{combined_preview}/#{route}")
            page.locator(selector).first.click()
            if not index:
                page.locator(".ask-launch").click()
            expect(page.locator(".ask-context-slot")).to_contain_text(title)
            box.fill("Explain this")
            box.press("Enter")
            expect(page.locator(".ask-answer")).to_have_count(index + 1)
            expect(page.locator(".ask-answer").last).to_contain_text("g(n)")
            assert source in (tmp_path / "prompt.txt").read_text(encoding="utf-8")
