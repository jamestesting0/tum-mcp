"""The Ask agent's thread packet and chat store, on synthetic course files."""

import json
from pathlib import Path

from tum_mcp.course.app import ask_threads
from tum_mcp.course.app.ask_context import ANCHOR, LIMIT, View, packet


def course(tmp_path: Path, paragraph: str = "Edges connect nodes.") -> Path:
    root = tmp_path / "course"
    (root / ".tum-mcp").mkdir(parents=True)
    (root / ".tum-mcp/state.json").write_text("{}", encoding="utf-8")
    units = root / "app/study/units"
    units.mkdir(parents=True)
    unit = {
        "key": "graphs",
        "title": "Graphs",
        "blocks": [
            {"kind": "text", "key": "intro", "title": "Intro", "paragraphs": [paragraph]},
            {"kind": "text", "key": "degree", "title": "Degree", "paragraphs": ["d(v)"]},
        ],
    }
    (units / "graphs.json").write_text(json.dumps(unit), encoding="utf-8")
    return root


def anchor(index: int = 1) -> object:
    return ANCHOR.validate_python(
        {
            "view": "content",
            "unit_key": "graphs",
            "unit_revision": "0" * 64,
            "block_index": index,
            "block_title": "Degree",
            "quote": "d(v)",
        }
    )


class Course:
    title, semester = "Algorithms", "WS26/27"


def test_the_packet_names_the_file_section_and_student_state(tmp_path, monkeypatch) -> None:
    root = course(tmp_path)
    monkeypatch.setattr(
        "tum_mcp.course.app.ask_context.load_state", lambda _: type("S", (), {"course": Course})
    )
    monkeypatch.setattr("tum_mcp.course.app.ask_context._related", lambda *_: [])
    text = packet(root, anchor(), View(route="graphs/content", chosen="B"), ["Unclear"])

    assert "file: app/study/units/graphs.json · blocks[1] (key degree)" in text
    assert "sections: Intro | > Degree" in text
    assert '"paragraphs": [\n  "d(v)"' in text
    assert "chosen option: B" in text and "open comments here: Unclear" in text


def test_the_packet_stays_within_its_limit(tmp_path, monkeypatch) -> None:
    root = course(tmp_path, paragraph="x" * 20000)
    monkeypatch.setattr(
        "tum_mcp.course.app.ask_context.load_state", lambda _: type("S", (), {"course": Course})
    )
    monkeypatch.setattr("tum_mcp.course.app.ask_context._related", lambda *_: [])
    text = packet(root, anchor(0), View(), [])

    assert len(text) <= LIMIT + 50
    assert "truncated; read the file" in text


def test_a_codex_turn_sends_the_choice_and_reports_its_events(tmp_path) -> None:
    from tum_mcp.course.app.ask_runtime import CodexTurn

    calls = []

    class Codex:
        queues = {}

        def call(self, method, params):
            calls.append((method, params))
            return {"turn": {"id": "turn-1"}}

        def start(self, root, session):
            return "thread-1"

    codex = Codex()
    turn = CodexTurn(codex, tmp_path, None, "Why?", "gpt-6.1-terra", "high")
    method, params = calls[0]
    assert method == "turn/start"
    assert (params["model"], params["effort"]) == ("gpt-6.1-terra", "high")
    assert params["sandboxPolicy"]["writableRoots"] == [
        str(tmp_path / "app"),
        str(tmp_path / ".tum-mcp"),
    ]
    assert params["sandboxPolicy"]["networkAccess"] is False

    for method, params in (
        ("item/started", {"item": {"type": "reasoning", "id": "r1"}}),
        ("item/reasoning/summaryTextDelta", {"itemId": "r1", "delta": "Compare costs"}),
        ("item/started", {"item": {"type": "agentMessage", "id": "m1", "phase": "commentary"}}),
        ("item/agentMessage/delta", {"itemId": "m1", "delta": "Checking "}),
        (
            "item/started",
            {
                "item": {
                    "type": "fileChange",
                    "changes": [
                        {"path": "app/study/units/graphs.json"},
                        {"path": "app/study/units/bfs.json"},
                    ],
                }
            },
        ),
        ("item/started", {"item": {"type": "agentMessage", "id": "m2", "phase": "final_answer"}}),
        ("item/agentMessage/delta", {"itemId": "m2", "delta": "Depth "}),
        (
            "item/completed",
            {"item": {"type": "agentMessage", "phase": "final_answer", "text": "Depth order."}},
        ),
        ("turn/completed", {"turn": {}}),
    ):
        codex.queues["thread-1"].put({"method": method, "params": params})
    # Reasoning and commentary go to the log; only the marked final answer streams as the answer.
    assert list(turn.events()) == [
        {"type": "thinking", "text": ""},
        {"type": "thinking", "text": "Compare costs"},
        {"type": "note", "text": "Checking "},
        {"type": "status", "text": "Editing graphs.json"},
        {"type": "delta", "text": "Depth "},
        {"type": "final", "text": "Depth order."},
    ]
    assert "thread-1" not in codex.queues
    assert turn.edited_paths == {"app/study/units/graphs.json", "app/study/units/bfs.json"}


def test_model_menus_keep_the_current_model_of_each_family() -> None:
    from tum_mcp.course.app.ask_runtime import current_models

    def model(name: str, description: str = "Current", default: bool = False) -> dict:
        return {"id": name, "description": description, "default": default}

    listed = [
        model("gpt-6.1-sol", default=True),
        model("gpt-6-astra", "Previous generation model for complex work"),
        model("gpt-6-sol", "Legacy model"),
        model("gpt-6-luna", "Fast and affordable"),
        model("gpt-5.6-luna", "Legacy fast model"),
        model("codex-mini"),
        model("claude-opus-4-8"),
        model("claude-opus-4-7"),
    ]
    assert [item["id"] for item in current_models(listed)] == [
        "gpt-6.1-sol",
        "gpt-6-astra",
        "gpt-6-luna",
        "codex-mini",
        "claude-opus-4-8",
    ]


def test_the_cursor_menu_folds_effort_variants_into_one_model() -> None:
    from tum_mcp.course.app.ask_runtime import parse_cursor_models

    printed = "\n".join(
        [
            "\x1b[2mAvailable models\x1b[22m",
            "",
            "\x1b[36mauto\x1b[39m \x1b[2m- Auto\x1b[22m\x1b[2m (current, default)\x1b[22m",
            "claude-opus-5-5-low - Claude Opus 5.5 1M Low",
            "claude-opus-5-5-medium - Claude Opus 5.5 1M",
            "claude-opus-5-5-medium-fast - Claude Opus 5.5 1M Fast",
            "claude-opus-5-5-high - Claude Opus 5.5 1M High",
            "claude-opus-4-8-high - Claude Opus 4.8 1M",
            "claude-4.6-opus-high-thinking - Claude Opus 4.6 1M Thinking",
            "grok-4.7-low - Grok 4.7  Low",
            "grok-4.7-medium - Grok 4.7  Medium\u200b",
            "",
            "Tip: use --model <id> to switch.",
        ]
    )
    menu = parse_cursor_models(printed)
    assert [(m["id"], m["label"], m["default"], m["effort"], m["efforts"]) for m in menu] == [
        ("auto", "Auto", True, "", []),
        ("claude-opus-5-5", "Claude Opus 5.5 1M", False, "medium", ["low", "medium", "high"]),
        ("grok-4.7", "Grok 4.7", False, "medium", ["low", "medium"]),
    ]
    assert menu[1]["variants"]["high"] == "claude-opus-5-5-high"


def test_the_claude_menu_follows_claude_codes_list() -> None:
    from tum_mcp.course.app.ask_runtime import _menu

    efforts = ["low", "medium", "high"]
    listed = [
        {"value": "default", "resolvedModel": "claude-opus-5-5", "displayName": "Default"},
        {"value": "opus", "resolvedModel": "claude-opus-5-5", "displayName": "Opus 5.5"},
        {
            "value": "claude-fable-5-2",
            "resolvedModel": "claude-fable-5-2",
            "displayName": "Fable 5.2",
        },
        {"value": "fable", "resolvedModel": "claude-fable-5-1", "displayName": "Fable 5.1"},
        {"value": "claude-opus-4-8", "resolvedModel": "claude-opus-4-8", "displayName": "Opus 4.8"},
    ]
    for item in listed:
        item["supportedEffortLevels"] = efforts
    menu = _menu(listed)
    assert [(item["id"], item["default"]) for item in menu] == [
        ("opus", True),
        ("claude-fable-5-2", False),
    ]


def test_a_saved_model_follows_its_family_to_the_newest_version() -> None:
    from tum_mcp.course.app import ask_runtime

    def model(name: str, default: bool = False) -> dict:
        return {
            "id": name,
            "description": "Current",
            "default": default,
            "efforts": ["low", "high"],
            "effort": "low",
        }

    ask_runtime.prefer("codex", "gpt-6.1-terra", "high", "gpt-terra")
    menu = ask_runtime.current_models([model("gpt-6.2-luna", default=True), model("gpt-6.2-terra")])
    assert ask_runtime.options("codex", menu)["model"] == "gpt-6.2-terra"
    assert ask_runtime.options("codex", menu)["effort"] == "high"
    ask_runtime.prefer("codex", "gpt-6.1-sol", "high", "gpt-sol")
    assert ask_runtime.options("codex", menu)["model"] == "gpt-6.2-luna"


def test_a_work_log_keeps_steps_notes_and_thinking_but_not_the_answer() -> None:
    from tum_mcp.course.app.ask_api import LOG_TEXT, WorkLog

    log = WorkLog()
    for event in (
        {"type": "thinking", "text": ""},
        {"type": "thinking", "text": "x" * (LOG_TEXT + 50)},
        {"type": "note", "text": "Reading the   lecture "},
        {"type": "note", "text": "first."},
        {"type": "status", "text": "Reading graphs.json"},
        {"type": "status", "text": "Reading graphs.json"},
        {"type": "status", "text": "Working"},
        {"type": "note", "text": "BFS expands the shallowest node."},
    ):
        log.take(event)
    steps = log.finish("BFS expands the shallowest node. Source: p. 3")
    assert [(step.kind, step.text[:20]) for step in steps] == [
        ("thinking", "x" * 20),
        ("note", "Reading the lecture "),
        ("step", "Reading graphs.json"),
    ]
    assert len(steps[0].text) == LOG_TEXT
    assert steps[0].text.endswith("\u2026")


def test_a_runtime_that_fails_mid_turn_ends_the_stream_with_an_error() -> None:
    from tum_mcp.course.app.ask_runtime import stream

    def events():
        yield {"type": "note", "text": "Reading"}
        raise OSError("pipe closed")

    assert [event["type"] for event in stream(events())] == ["note", "error"]


def test_checks_after_the_answer_keep_the_answer_out_of_the_log() -> None:
    from tum_mcp.course.app.ask_api import WorkLog

    log = WorkLog()
    for event in (
        {"type": "status", "text": "Editing graphs.json"},
        {"type": "note", "text": "Updated the section."},
        {"type": "status", "text": "Checking the edit", "after": True},
    ):
        log.take(event)
    steps = log.finish("Updated the section.")
    assert [(step.kind, step.text) for step in steps] == [
        ("step", "Editing graphs.json"),
        ("step", "Checking the edit"),
    ]


def test_step_labels_name_the_file_on_every_system() -> None:
    from tum_mcp.course.app.ask_runtime import status_line

    assert status_line("Edit", "/course/app/study/units/graphs.json") == "Editing graphs.json"
    assert (
        status_line("fileChange", r"C:\Course\app\study\units\graphs.json") == "Editing graphs.json"
    )


def test_chats_keep_the_newest_fifty(tmp_path, monkeypatch) -> None:
    root = course(tmp_path)
    monkeypatch.setattr(ask_threads, "KEEP", 3)
    for index in range(5):
        ask_threads.create(root, "claude", title=f"Q{index}", place="", route="", anchor=None)

    assert [chat["title"] for chat in ask_threads.listing(root)] == ["Q4", "Q3", "Q2"]


def test_exam_anchor_reads_split_file_directly_and_falls_back_for_monolithic(
    tmp_path: Path, monkeypatch
) -> None:
    from tum_mcp.course.app import ask_context

    root = course(tmp_path)
    monkeypatch.setattr(
        "tum_mcp.course.app.ask_context.load_state", lambda _: type("S", (), {"course": Course})
    )
    monkeypatch.setattr("tum_mcp.course.app.ask_context._related", lambda *_: [])
    concept_dir = root / "app/exam/concepts"
    concept_dir.mkdir(parents=True)
    (concept_dir / "bfs.json").write_text(
        json.dumps({"key": "bfs", "title": "BFS", "line": "Shortest path in unweighted graphs."}),
        encoding="utf-8",
    )
    read_doc_calls = 0

    def fail_if_called(*args, **kwargs):
        nonlocal read_doc_calls
        read_doc_calls += 1
        return {
            "concepts": [{"key": "dfs", "title": "DFS", "line": "Depth-first exploration."}],
        }

    monkeypatch.setattr(ask_context, "read_document", fail_if_called)

    split_anchor = ANCHOR.validate_python(
        {
            "view": "exam",
            "item_key": "concept:bfs",
            "item_revision": "0" * 64,
            "field": "line",
            "block_title": "BFS",
            "quote": "Shortest path",
        }
    )
    split_packet = packet(root, split_anchor, View(), [])
    assert read_doc_calls == 0
    assert "workspace: Exam · concept BFS" in split_packet
    assert "Shortest path in unweighted graphs." in split_packet

    monolithic_anchor = ANCHOR.validate_python(
        {
            "view": "exam",
            "item_key": "concept:dfs",
            "item_revision": "0" * 64,
            "field": "line",
            "block_title": "DFS",
            "quote": "Depth-first",
        }
    )
    mono_packet = packet(root, monolithic_anchor, View(), [])
    assert read_doc_calls == 1
    assert "workspace: Exam · concept DFS" in mono_packet
    assert "Depth-first exploration." in mono_packet


def test_store_rejects_nonstandard_json_constants(tmp_path: Path) -> None:
    from tum_mcp.course.content.store import read_document
    from tum_mcp.errors import CampusError, Code

    root = tmp_path / "course"
    (root / "app/study").mkdir(parents=True)
    (root / "app/study/course.json").write_text('{"x": NaN}', encoding="utf-8")
    try:
        read_document(root, "study")
    except CampusError as error:
        assert error.code == Code.INVALID_RESPONSE
    else:
        raise AssertionError("Expected read_document to reject NaN")


def test_codex_turn_cleans_up_queue_on_start_error_and_notify_tolerates_missing_queue(
    tmp_path: Path,
) -> None:
    from tum_mcp.course.app.ask_runtime import Codex, CodexTurn

    class FailingCodex:
        queues: dict = {}

        def start(self, root: Path, session: str | None) -> str:
            return "thread-fail"

        def call(self, method: str, params: dict) -> dict:
            raise RuntimeError("turn/start failed")

    codex = FailingCodex()
    try:
        CodexTurn(codex, tmp_path, None, "Why?")  # type: ignore[arg-type]
    except RuntimeError:
        pass
    else:
        raise AssertionError("Expected RuntimeError")
    assert "thread-fail" not in codex.queues

    # _notify uses atomic dict.get so a popped queue never raises KeyError.
    stub = Codex.__new__(Codex)
    stub.queues = {}
    stub.login = {}
    stub._notify({"method": "item/agentMessage/delta", "params": {"threadId": "gone"}})


def test_preview_server_close_shuts_down_ask_service(tmp_path: Path) -> None:
    from functools import partial

    from tum_mcp.course.app import ask_api
    from tum_mcp.course.app.preview import Handler, PreviewServer

    closed: list[bool] = []

    class FakeSession:
        def close(self) -> None:
            closed.append(True)

    with PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(tmp_path))) as server:
        service = ask_api.Service(tmp_path)
        service.codex["codex"] = FakeSession()  # type: ignore[assignment]
        server.ask = service  # type: ignore[attr-defined]
    assert service._stop.is_set()
    assert closed == [True]
    assert service.codex == {}


def test_browser_identity_translates_wsl_windows_executable(tmp_path: Path, monkeypatch) -> None:
    from tum_mcp.course.app import browser_evidence
    from tum_mcp.moodle.browsers import BrowserChoice

    fake_exe = tmp_path / "chrome.exe"
    fake_exe.write_bytes(b"MZ-synthetic")
    monkeypatch.setattr(
        browser_evidence, "_built", lambda root: ({"data.mjs": "0" * 64}, True, "a")
    )
    monkeypatch.setattr(browser_evidence, "local_path", lambda browser, value: fake_exe)
    browser = BrowserChoice("Chrome", r"C:\Program Files\Google\Chrome\chrome.exe", True)
    identity = browser_evidence.browser_identity(tmp_path, browser)
    assert len(identity.browser) == 64


def _write_audio_fixture(root: Path) -> str:
    import hashlib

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
    from tum_mcp.course.media.video_content import Locator, SourceVersion, VoiceProfile

    stem = "01_graphs-study"

    def write_audio(rel: str, raw: bytes) -> AudioFile:
        path = root / "audio" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return AudioFile(path=rel, sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))

    chapters = [
        {"key": "intro-ch", "title": "Graph Basics", "start": 0.0, "end": 40.0},
        {"key": "degree-ch", "title": "Vertex Degree", "start": 40.0, "end": 80.0},
    ]
    sentences = [
        {
            "chapter": "intro-ch",
            "sentence": 1,
            "start": 0.0,
            "end": 5.0,
            "text": "Sentence zero opens.",
        },
        {
            "chapter": "intro-ch",
            "sentence": 2,
            "start": 5.5,
            "end": 10.0,
            "text": "Sentence one defines nodes.",
        },
        {
            "chapter": "intro-ch",
            "sentence": 3,
            "start": 10.5,
            "end": 15.0,
            "text": "Sentence two defines edges.",
        },
        {
            "chapter": "intro-ch",
            "sentence": 4,
            "start": 15.5,
            "end": 20.0,
            "text": "Sentence three is the tricky step before a long pause.",
        },
        # 3.5s thinking pause between 20.0 and 23.5
        {
            "chapter": "intro-ch",
            "sentence": 5,
            "start": 23.5,
            "end": 30.0,
            "text": "Sentence four answers it.",
        },
        {
            "chapter": "intro-ch",
            "sentence": 6,
            "start": 30.5,
            "end": 38.0,
            "text": "Sentence five wraps ch 1.",
        },
        {
            "chapter": "degree-ch",
            "sentence": 1,
            "start": 40.25,
            "end": 52.0,
            "text": "Sentence six introduces degree d of v.",
        },
        {
            "chapter": "degree-ch",
            "sentence": 2,
            "start": 53.0,
            "end": 78.0,
            "text": "Sentence seven sums edges.",
        },
    ]
    script_lines = ["Graphs Study Audio", ""]
    for ch in chapters:
        script_lines.extend(
            [ch["title"], *(s["text"] for s in sentences if s["chapter"] == ch["key"]), ""]
        )
    script = write_audio(f"scripts/{stem}.txt", "\n".join(script_lines).encode())
    track = write_audio(f"tracks/{stem}.m4a", b"synthetic-aac")
    ch_file = write_audio(f"chapters/{stem}.json", json.dumps(chapters).encode())
    timeline_file = write_audio(
        f".build/{stem}/timeline.json",
        json.dumps({"total": 80.0, "sentences": sentences}).encode(),
    )
    probe = write_audio(f".build/{stem}/probe.json", b"{}")
    signal = write_audio(f".build/{stem}/signal.txt", b"ok\n")
    review = write_audio(f".build/{stem}/candidate-review.md", b"# Review\n")
    zero_sha = "0" * 64
    measurements = AudioValidation(
        artifact_sha256=track.sha256,
        tool={"name": "ffmpeg", "version": "6"},
        duration=80.0,
        codec="aac",
        container="mp4",
        sample_rate=24000,
        channels=1,
        decoded=True,
        loudness_lufs=-16.0,
        true_peak_dbtp=-2.0,
        probe=MediaFile(path=probe.path, sha256=probe.sha256),
        decode=MediaFile(path=signal.path, sha256=signal.sha256),
        loudness=MediaFile(path=signal.path, sha256=signal.sha256),
    )
    validation_file = write_audio(
        f".build/{stem}/validation.json", measurements.model_dump_json().encode()
    )
    units = (AudioUnit(unit="graphs", semantic_sha256=zero_sha),)
    receipt = AudioReceipt(
        key="graphs-study",
        stem=stem,
        title="Graphs Study Audio",
        rules=2,
        mode="study",
        units=units,
        category_sha256=category_hash("Graphs Study Audio", units),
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
                section="degree",
                chapter="degree-ch",
                mode="spoken",
            ),
        ),
        source_references=(SourceVersion(key="slides", sha256=zero_sha),),
        script=script,
        track=track,
        chapters=ch_file,
        timeline_sha256=timeline_file.sha256,
        voice=VoiceProfile(
            route="local-cpu", provider="kokoro", voice="af_heart", language="en-us"
        ),
        chunk_inputs=({"key": "intro-ch", "sha256": script.sha256},),
        duration=80.0,
        teaching_review=TeachingReviewFile(
            path=review.path, sha256=review.sha256, guidance_sha256=zero_sha
        ),
        validation=MediaFile(path=validation_file.path, sha256=validation_file.sha256),
    )
    manifest = AudioManifest(course_key="algorithms", categories={"graphs-study": receipt})
    (root / "audio/manifest.json").write_text(manifest.model_dump_json(indent=1), encoding="utf-8")
    return stem


def test_audio_media_context_resolves_paused_sentence_window_and_underlying_block(
    tmp_path: Path, monkeypatch
) -> None:
    from pydantic import ValidationError

    from tum_mcp.course.app.ask_context import MediaContext, resolve_media

    root = course(tmp_path)
    stem = _write_audio_fixture(root)
    monkeypatch.setattr(
        "tum_mcp.course.app.ask_context.load_state", lambda _: type("S", (), {"course": Course})
    )
    monkeypatch.setattr("tum_mcp.course.app.ask_context._related", lambda *_: [])

    # Pausing at 22.0s (inside the 3.5s pause AFTER sentence 3, before sentence 4 at 23.5s)
    # anchors >>> to sentence 3, includes earlier lead-in sentences, and loads blocks[0].
    media = MediaContext(kind="audio", stem=stem, time_s=22.0, paused=True)
    text = packet(root, None, View(route=f"audio/{stem}"), [], media=media)
    assert "workspace: Audio Notes (Study Lesson) · Graphs Study Audio" in text
    assert "playback: paused at 0:22 / 1:20" in text
    assert "chapter: Graph Basics (0:00–0:40)" in text
    assert ">>> [0:15] Sentence three is the tricky step before a long pause." in text
    assert "    [0:10] Sentence two defines edges." in text
    assert "    [0:23] Sentence four answers it." in text
    assert "underlying authored source (app/study/units/graphs.json · blocks[0]):" in text
    assert "Edges connect nodes." in text

    # Pausing at 40.1s (inside the 250ms lead-in after Ch 2 starts at 40.0s, before its first
    # sentence at 40.25s) still resolves Chapter 2 and blocks[1] to match the player UI.
    ch_lead = packet(
        root,
        None,
        View(route=f"audio/{stem}"),
        [],
        media=MediaContext(kind="audio", stem=stem, time_s=40.1, paused=True),
    )
    assert "chapter: Vertex Degree (0:40–1:20)" in ch_lead
    assert "underlying authored source (app/study/units/graphs.json · blocks[1]):" in ch_lead

    # Selecting sentence 6 from Read-Along pins both the quote and Chapter 2's blocks[1].
    pinned = MediaContext(kind="audio", stem=stem, time_s=5.0, paused=True, sentence_index=6)
    pinned_text = packet(
        root, None, View(route=f"audio/{stem}"), [], media=pinned, quote="degree d of v"
    )
    assert 'selected transcript quote: "degree d of v"' in pinned_text
    assert ">>> [0:40] Sentence six introduces degree d of v." in pinned_text
    assert "underlying authored source (app/study/units/graphs.json · blocks[1]):" in pinned_text
    assert "d(v)" in pinned_text

    # Unpublished stem degrades gracefully without raising.
    missing = resolve_media(root, MediaContext(kind="audio", stem="removed-track", time_s=12.0))
    assert not missing.found
    missing_packet = packet(root, None, View(), [], resolved_media=missing)
    assert "not currently published" in missing_packet

    # MediaContext rejects path traversal stems and negative/NaN times.
    for bad in (
        {"kind": "audio", "stem": "../secret", "time_s": 1.0},
        {"kind": "audio", "stem": stem, "time_s": -1.0},
        {"kind": "video", "stem": stem, "time_s": float("nan")},
    ):
        try:
            MediaContext.model_validate(bad)
        except ValidationError:
            pass
        else:
            raise AssertionError(f"Expected ValidationError for {bad}")


def test_video_media_context_resolves_cues_verified_storyboard_on_screen_and_vtt_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    import hashlib
    from datetime import UTC, datetime

    from tum_mcp.course.app.ask_context import MediaContext
    from tum_mcp.course.media.video_content import (
        BeatTiming,
        ChapterBound,
        Cue,
        FileReceipt,
        Manifest,
        Receipt,
    )

    root = course(tmp_path)
    monkeypatch.setattr(
        "tum_mcp.course.app.ask_context.load_state", lambda _: type("S", (), {"course": Course})
    )
    monkeypatch.setattr("tum_mcp.course.app.ask_context._related", lambda *_: [])
    stem = "01_graphs-video"

    def write_video(rel: str, raw: bytes) -> FileReceipt:
        path = root / "videos" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return FileReceipt(path=rel, sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))

    vtt = (
        b"WEBVTT\n\n"
        b"1\n00:00:00.000 --> 00:00:06.000\n<c>Edges connect pairs of nodes.</c>\n\n"
        b"2\n00:00:06.500 --> 00:00:14.000\nDegree counts incident edges &amp; equals d(v).\n"
    )
    files = {
        "track": write_video(f"tracks/{stem}.mp4", b"mp4"),
        "captions": write_video(f"captions/{stem}.vtt", vtt),
        "chapters": write_video(f"chapters/{stem}.vtt", b"WEBVTT\n"),
        "chapter_index": write_video(f"chapters/{stem}.json", b"[]"),
        "poster": write_video(f"posters/{stem}.jpg", b"jpg"),
        "transcript": write_video(f"narration/{stem}.txt", b"Degree counts incident edges.\n"),
    }
    storyboard_raw = json.dumps(
        {
            "chapters": [
                {
                    "key": "c02",
                    "beats": [
                        {
                            "key": "b02",
                            "kind": "mechanism",
                            "point": "Count incident edges for vertex degree",
                            "intent": "Connect visual edges to d(v).",
                            "locators": [{"kind": "block", "ref": "blocks[1]"}],
                            "on_screen": [
                                {"kind": "label", "text": "Vertex degree"},
                                {
                                    "kind": "math",
                                    "typst": "d(v) = deg(v)",
                                    "source_latex": r"d(v) = \deg(v)",
                                },
                            ],
                        }
                    ],
                }
            ]
        }
    ).encode()
    sb_path = root / "videos" / f"storyboards/{stem}.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_bytes(storyboard_raw)
    sb_sha = hashlib.sha256(storyboard_raw).hexdigest()
    zero_sha = "0" * 64
    receipt = Receipt(
        stem=stem,
        title="Graphs Visual Explainer",
        language="en",
        made_for_revision=zero_sha,
        inputs={
            "storyboard": sb_sha,
            "scene": zero_sha,
            "style": zero_sha,
            "timing": zero_sha,
            "voice": zero_sha,
        },
        render_profile="standard",
        narrated=True,
        duration=20.0,
        files=files,
        checks=("ok",),
        teaching_review="ok",
        visual_review="performed",
        run="r-01234567",
        published_at=datetime.now(UTC),
        unit="graphs",
        unit_hash=zero_sha,
        chapters=(
            ChapterBound(key="c01", title="Intro", start=0.0, end=6.0),
            ChapterBound(key="c02", title="Degree", start=6.0, end=20.0),
        ),
        objectives=("o1",),
        beats=(
            BeatTiming(
                key="b01",
                chapter="c01",
                start=0.0,
                duration=6.0,
                cues=(Cue(start=0.0, end=5.5, text="Edges connect pairs of nodes."),),
            ),
            BeatTiming(
                key="b02",
                chapter="c02",
                start=6.0,
                duration=14.0,
                cues=(Cue(start=6.5, end=13.5, text="Degree counts incident edges."),),
            ),
        ),
    )
    manifest = Manifest(course_key="algorithms", videos={stem: receipt})
    (root / "videos/manifest.json").write_text(manifest.model_dump_json(indent=1), encoding="utf-8")

    # Verified storyboard matches hash -> includes on_screen LaTeX, beat intent, and blocks[1].
    text = packet(
        root,
        None,
        View(route="graphs/content"),
        [],
        media=MediaContext(kind="video", stem=stem, time_s=10.0),
    )
    assert "workspace: Video Notes (Study Video Explainer) · Graphs Visual Explainer" in text
    assert "playback: paused at 0:10 / 0:20" in text
    assert ">>> [0:06] Degree counts incident edges." in text
    assert "shown on screen by this cue:" in text
    assert r"math: d(v) = \deg(v)" in text
    assert "underlying authored source (app/study/units/graphs.json · blocks[1]):" in text

    # Tampered storyboard fails SHA check -> omits stale on_screen lines safely.
    sb_path.write_bytes(storyboard_raw + b" ")
    stale_text = packet(
        root,
        None,
        View(route="graphs/content"),
        [],
        media=MediaContext(kind="video", stem=stem, time_s=10.0),
    )
    assert "shown on screen by this cue:" not in stale_text
    assert ">>> [0:06] Degree counts incident edges." in stale_text

    # Video receipt without beat cues falls back cleanly to parsing captions/{stem}.vtt.
    vtt_only = receipt.model_copy(update={"beats": ()})
    manifest_vtt = Manifest(course_key="algorithms", videos={stem: vtt_only})
    (root / "videos/manifest.json").write_text(
        manifest_vtt.model_dump_json(indent=1), encoding="utf-8"
    )
    vtt_text = packet(
        root,
        None,
        View(route="graphs/content"),
        [],
        media=MediaContext(kind="video", stem=stem, time_s=10.0),
    )
    assert ">>> [0:06] Degree counts incident edges & equals d(v)." in vtt_text
    assert "    [0:00] Edges connect pairs of nodes." in vtt_text


def test_video_media_context_gates_on_screen_by_cue_and_handles_missing_cues(
    tmp_path: Path, monkeypatch
) -> None:
    import hashlib
    from datetime import UTC, datetime

    from tum_mcp.course.app.ask_context import MediaContext
    from tum_mcp.course.media.video_content import (
        BeatTiming,
        ChapterBound,
        Cue,
        FileReceipt,
        Manifest,
        Receipt,
    )

    root = course(tmp_path)
    monkeypatch.setattr(
        "tum_mcp.course.app.ask_context.load_state", lambda _: type("S", (), {"course": Course})
    )
    monkeypatch.setattr("tum_mcp.course.app.ask_context._related", lambda *_: [])
    stem = "02_cue-gated"

    def write_video(rel: str, raw: bytes) -> FileReceipt:
        path = root / "videos" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return FileReceipt(path=rel, sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))

    files = {
        "track": write_video(f"tracks/{stem}.mp4", b"mp4"),
        "captions": write_video(
            f"captions/{stem}.vtt", b"WEBVTT\n\n1\n00:00:00.000 --> 00:00:15.000\nFallback cue.\n"
        ),
        "chapters": write_video(f"chapters/{stem}.vtt", b"WEBVTT\n"),
        "chapter_index": write_video(f"chapters/{stem}.json", b"[]"),
        "poster": write_video(f"posters/{stem}.jpg", b"jpg"),
        "transcript": write_video(f"narration/{stem}.txt", b"Cue text.\n"),
    }
    storyboard_raw = json.dumps(
        {
            "chapters": [
                {
                    "key": "c01",
                    "beats": [
                        {
                            "key": "b01",
                            "kind": "mechanism",
                            "point": "Progressive formula reveal",
                            "intent": "Build the equation cue by cue.",
                            "locators": [{"kind": "block", "ref": "blocks[0]"}],
                            "on_screen": [
                                {"kind": "label", "text": "Beat title"},
                                {"kind": "math", "cue": 1, "source_latex": r"a + b"},
                                {"kind": "math", "cue": 3, "source_latex": r"\sum_{i=1}^n x_i"},
                            ],
                        }
                    ],
                }
            ]
        }
    ).encode()
    sb_path = root / "videos" / f"storyboards/{stem}.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_bytes(storyboard_raw)
    sb_sha = hashlib.sha256(storyboard_raw).hexdigest()
    zero_sha = "0" * 64
    receipt = Receipt(
        stem=stem,
        title="Cue Reveal Demo",
        language="en",
        made_for_revision=zero_sha,
        inputs={
            "storyboard": sb_sha,
            "scene": zero_sha,
            "style": zero_sha,
            "timing": zero_sha,
            "voice": zero_sha,
        },
        render_profile="standard",
        narrated=True,
        duration=15.0,
        files=files,
        checks=("ok",),
        teaching_review="ok",
        visual_review="performed",
        run="r-01234567",
        published_at=datetime.now(UTC),
        unit="graphs",
        unit_hash=zero_sha,
        chapters=(ChapterBound(key="c01", title="Setup", start=0.0, end=15.0),),
        objectives=("o1",),
        beats=(
            BeatTiming(
                key="b01",
                chapter="c01",
                start=0.0,
                duration=15.0,
                cues=(
                    Cue(start=0.22, end=4.0, text="Cue one introduces a plus b."),
                    Cue(start=5.0, end=8.0, text="Cue two pauses on the sum."),
                    Cue(start=9.0, end=14.0, text="Cue three reveals the sigma sum."),
                ),
            ),
        ),
    )
    (root / "videos/manifest.json").write_text(
        Manifest(course_key="algorithms", videos={stem: receipt}).model_dump_json(indent=1),
        encoding="utf-8",
    )

    from tum_mcp.course.app.ask_context import resolve_media

    # Before cue 1 starts (0.1s) vs during cue 1 within the same whole second (0.5s):
    # both signature and window_key must differ so follow-up dedupe never drops the first reveal.
    r_pre = resolve_media(root, MediaContext(kind="video", stem=stem, time_s=0.1))
    r_c1 = resolve_media(root, MediaContext(kind="video", stem=stem, time_s=0.5))
    assert r_pre.window_key != r_c1.window_key
    assert r_pre.signature != r_c1.signature

    # Before cue 1 starts (0.1s): only ungated beat label is shown; cue 1 & cue 3 are hidden.
    pre_cue = packet(root, None, View(), [], resolved_media=r_pre)
    assert "shown on screen by this cue:" in pre_cue
    assert "label: Beat title" in pre_cue
    assert "math: a + b" not in pre_cue
    assert r"\sum_{i=1}^n x_i" not in pre_cue

    # During cue 1 (0.5s): cue 1 is shown, cue 3 is excluded so future reveals are never spoiled.
    cue1 = packet(root, None, View(), [], resolved_media=r_c1)
    assert "shown on screen by this cue:" in cue1
    assert "math: a + b" in cue1
    assert r"\sum_{i=1}^n x_i" not in cue1

    # During cue 3 (11.0s): both cue 1 and cue 3 are shown.
    cue3 = packet(root, None, View(), [], media=MediaContext(kind="video", stem=stem, time_s=11.0))
    assert "math: a + b" in cue3
    assert r"\sum_{i=1}^n x_i" in cue3

    # Beat without cue timings labels elements honestly as planned (not claiming already visible).
    no_cues = receipt.model_copy(
        update={"beats": (BeatTiming(key="b01", chapter="c01", start=0.0, duration=15.0, cues=()),)}
    )
    (root / "videos/manifest.json").write_text(
        Manifest(course_key="algorithms", videos={stem: no_cues}).model_dump_json(indent=1),
        encoding="utf-8",
    )
    planned = packet(
        root, None, View(), [], media=MediaContext(kind="video", stem=stem, time_s=2.5)
    )
    assert "elements planned for this beat (exact reveal timing unavailable):" in planned
    assert "shown on screen by this cue:" not in planned


def test_video_media_context_resolves_exercise_receipt_answer_and_same_chapter_block_switch(
    tmp_path: Path, monkeypatch
) -> None:
    import hashlib
    from datetime import UTC, datetime

    from tum_mcp.course.app.ask_context import MediaContext, resolve_media
    from tum_mcp.course.media.video_content import (
        BeatTiming,
        ChapterBound,
        Cue,
        ExerciseChapterBound,
        ExerciseLocator,
        ExerciseReceipt,
        ExerciseRef,
        FileReceipt,
        Manifest,
        Receipt,
        SourceVersion,
    )

    root = course(tmp_path)
    monkeypatch.setattr(
        "tum_mcp.course.app.ask_context.load_state", lambda _: type("S", (), {"course": Course})
    )
    monkeypatch.setattr("tum_mcp.course.app.ask_context._related", lambda *_: [])
    ex_dir = root / "app/exercises/sheet1"
    ex_dir.mkdir(parents=True)
    (ex_dir / "q2.json").write_text(
        json.dumps(
            {
                "key": "q2",
                "label": "Exercise 2",
                "title": "Shortest Paths",
                "solution": {
                    "answers": [
                        {"part": "a", "text": "BFS handles unit weights."},
                        {"part": "b", "text": "Dijkstra requires non-negative weights."},
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    def write_video(rel: str, raw: bytes) -> FileReceipt:
        path = root / "videos" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return FileReceipt(path=rel, sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))

    zero_sha = "0" * 64
    ex_stem = "03_sheet1-q2"
    ex_files = {
        "track": write_video(f"tracks/{ex_stem}.mp4", b"mp4"),
        "captions": write_video(f"captions/{ex_stem}.vtt", b"WEBVTT\n"),
        "chapters": write_video(f"chapters/{ex_stem}.vtt", b"WEBVTT\n"),
        "chapter_index": write_video(f"chapters/{ex_stem}.json", b"[]"),
        "poster": write_video(f"posters/{ex_stem}.jpg", b"jpg"),
        "transcript": write_video(f"narration/{ex_stem}.txt", b"Part b explanation.\n"),
    }
    ans0 = ExerciseLocator(kind="answer", ref="answers[0]", fingerprint=zero_sha)
    ans1 = ExerciseLocator(kind="answer", ref="answers[1]", fingerprint=zero_sha)
    ex_receipt = ExerciseReceipt(
        stem=ex_stem,
        title="Exercise 2 Walkthrough",
        language="en",
        made_for_revision=zero_sha,
        inputs={
            "storyboard": zero_sha,
            "scene": zero_sha,
            "style": zero_sha,
            "timing": zero_sha,
            "voice": zero_sha,
        },
        render_profile="standard",
        narrated=True,
        duration=16.0,
        files=ex_files,
        checks=("ok",),
        teaching_review="ok",
        visual_review="performed",
        run="r-01234567",
        published_at=datetime.now(UTC),
        exercise=ExerciseRef(set="sheet1", exercise="q2"),
        exercise_hash=zero_sha,
        answers=(ans0, ans1),
        solution_origin="authored",
        source_references=(SourceVersion(key="sheet1", sha256=zero_sha),),
        chapters=(
            ExerciseChapterBound(key="c01", title="Part a", start=0.0, end=8.0, answer=ans0),
            ExerciseChapterBound(key="c02", title="Part b", start=8.0, end=16.0, answer=ans1),
        ),
        beats=(
            BeatTiming(
                key="b01",
                chapter="c01",
                start=0.0,
                duration=8.0,
                cues=(Cue(start=0.0, end=7.0, text="First solve part a with BFS."),),
            ),
            BeatTiming(
                key="b02",
                chapter="c02",
                start=8.0,
                duration=8.0,
                cues=(Cue(start=8.0, end=15.0, text="Part b needs non-negative weights."),),
            ),
        ),
    )

    # Second video: two beats inside ONE chapter pointing to different Study blocks.
    sc_stem = "04_same-chapter-blocks"
    sc_files = {
        "track": write_video(f"tracks/{sc_stem}.mp4", b"mp4"),
        "captions": write_video(f"captions/{sc_stem}.vtt", b"WEBVTT\n"),
        "chapters": write_video(f"chapters/{sc_stem}.vtt", b"WEBVTT\n"),
        "chapter_index": write_video(f"chapters/{sc_stem}.json", b"[]"),
        "poster": write_video(f"posters/{sc_stem}.jpg", b"jpg"),
        "transcript": write_video(f"narration/{sc_stem}.txt", b"Intro then degree.\n"),
    }
    sc_sb = json.dumps(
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
    sc_sb_path = root / "videos" / f"storyboards/{sc_stem}.json"
    sc_sb_path.parent.mkdir(parents=True, exist_ok=True)
    sc_sb_path.write_bytes(sc_sb)
    sc_receipt = Receipt(
        stem=sc_stem,
        title="Same Chapter Two Blocks",
        language="en",
        made_for_revision=zero_sha,
        inputs={
            "storyboard": hashlib.sha256(sc_sb).hexdigest(),
            "scene": zero_sha,
            "style": zero_sha,
            "timing": zero_sha,
            "voice": zero_sha,
        },
        render_profile="standard",
        narrated=True,
        duration=12.0,
        files=sc_files,
        checks=("ok",),
        teaching_review="ok",
        visual_review="performed",
        run="r-01234567",
        published_at=datetime.now(UTC),
        unit="graphs",
        unit_hash=zero_sha,
        chapters=(ChapterBound(key="c01", title="All Graphs", start=0.0, end=12.0),),
        objectives=("o1",),
        beats=(
            BeatTiming(
                key="b01",
                chapter="c01",
                start=0.0,
                duration=6.0,
                cues=(Cue(start=0.0, end=5.5, text="Edges connect nodes."),),
            ),
            BeatTiming(
                key="b02",
                chapter="c01",
                start=6.0,
                duration=6.0,
                cues=(Cue(start=6.0, end=11.5, text="Degree counts edges."),),
            ),
        ),
    )

    (root / "videos/manifest.json").write_text(
        Manifest(
            course_key="algorithms", videos={ex_stem: ex_receipt, sc_stem: sc_receipt}
        ).model_dump_json(indent=1),
        encoding="utf-8",
    )

    # Exercise video resolves app/exercises/sheet1/q2.json and solution.answers[1].
    ex_text = packet(
        root,
        None,
        View(route="exercises/sheet1/q2"),
        [],
        media=MediaContext(kind="video", stem=ex_stem, time_s=10.0),
    )
    assert "workspace: Video Notes (Exercise Video Walkthrough) · Exercise 2 Walkthrough" in ex_text
    assert (
        "underlying authored source (app/exercises/sheet1/q2.json · solution.answers[1]):"
        in ex_text
    )
    assert "Dijkstra requires non-negative weights." in ex_text

    # Two beats in the same chapter produce distinct source_label values so follow-ups refresh.
    r1 = resolve_media(root, MediaContext(kind="video", stem=sc_stem, time_s=2.0))
    r2 = resolve_media(root, MediaContext(kind="video", stem=sc_stem, time_s=8.0))
    assert r1.chapter_key == r2.chapter_key == "c01"
    assert r1.source_label == "app/study/units/graphs.json · blocks[0]"
    assert r2.source_label == "app/study/units/graphs.json · blocks[1]"
    assert r1.signature != r2.signature
