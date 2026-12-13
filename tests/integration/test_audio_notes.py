import io
import json
import os
import shutil
import zipfile
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING

import httpx2
import pytest
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app.preview import Handler, PreviewServer
from tum_mcp.course.media import audio_project
from tum_mcp.course.media.audio import AudioManifest
from tum_mcp.errors import CampusError

if TYPE_CHECKING:
    from playwright.sync_api import Page

SPEECH = Path(__file__).parents[1] / "fixtures/video/speech.wav"
# Made by `audio-notes publish` from one-second clips of speech.wav for script(); 10.45 s.
TRACK = Path(__file__).parents[1] / "fixtures/audio/structures.m4a"
browser_only = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1",
    reason="Owned browser checks require TUM_MCP_BROWSER_INTEGRATION=1.",
)


@pytest.fixture
def demo(demo_project: Path) -> Path:
    project = demo_project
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
    return project


def script(project: Path, *, stem: str = "01_structures", **changes: object) -> dict:
    found = audio_project.sources(project)
    concepts = {item["unit"]: item for item in found["exam"]["concepts"]}
    pattern = found["exam"]["patterns"][0]
    first, second = list(concepts)[:2]
    value = {
        "key": "structures",
        "stem": stem,
        "title": "Structures",
        "voice": "narrator",
        "units": [
            {"kind": "concept", "unit": first},
            {"kind": "concept", "unit": second},
            {"kind": "pattern", "unit": pattern["unit"]},
        ],
        "chapters": [
            {
                "key": key,
                "title": f"Chapter {key}",
                "covers": [{"kind": kind, "unit": key, "locator": item} for item in locators],
                "sentences": [f"The first idea of {key} names its condition.", "Then it applies."],
            }
            for key, kind, locators in (
                (first, "concept", [concepts[first]["locator"]]),
                (second, "concept", [concepts[second]["locator"]]),
                # A pattern track says each cue, step, case, pitfall and worked example.
                (pattern["unit"], "pattern", pattern["required"]),
            )
        ],
    }
    value.update(changes)
    folder = project / "audio/categories"
    folder.mkdir(exist_ok=True)
    (folder / f"{stem}.json").write_text(json.dumps(value), encoding="utf-8")
    return value


class FakeWorker:
    def __init__(
        self, loudness: float = -16.2, output: Path = SPEECH, seconds: float = 1.5
    ) -> None:
        self.loudness, self.output, self.seconds = loudness, output, seconds
        self.track: dict = {}

    def __call__(self, request: dict, **_: object) -> dict:
        if request["action"] == "measure":
            return {"ok": True, "durations": {name: self.seconds for name in request["files"]}}
        self.track = request
        shutil.copyfile(self.output, request["output"])
        return {
            "ok": True,
            "probe": {
                "container": "mov,mp4,m4a,3gp,3g2,mj2",
                "audio_codec": "aac",
                "sample_rate": 48000,
                "channels": 1,
                "decoded_samples": int(request["total"] * 48000),
                "audio_duration": request["total"],
                "loudness_lufs": self.loudness,
                "true_peak_dbtp": -2.5,
                "chapters": request["chapters"],
                "tags": request["tags"],
            },
        }


def synthesize(project: Path, stem: str = "01_structures") -> None:
    for item in audio_project.narration(project, stem):
        target = project / item["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SPEECH, target)


def test_check_reports_stale_missing_and_unspeakable_script(demo: Path) -> None:
    value = script(demo)
    assert audio_project.check(demo, "01_structures")["errors"] == []
    value["chapters"][0]["covers"][0]["locator"]["fingerprint"] = "1" * 64
    value["chapters"][1]["sentences"] = [r"It costs \(O(n)\) time, as the prepared example shows."]
    value["chapters"].pop()
    script(demo, **{key: value[key] for key in ("chapters",)})
    report = audio_project.check(demo, "01_structures")
    rules = {error.split(" ")[0] for error in report["errors"]}
    assert {"cover.changed", "speech.symbols", "coverage.missing"} <= rules
    assert any(w.startswith("speech.meta") for w in report["warnings"])
    assert any(w.startswith("reentry.pronoun") for w in report["warnings"])


def test_an_exercise_track_says_each_part_or_leaves_it_to_the_page(demo: Path) -> None:
    found = audio_project.sources(demo)
    exercise = found["exercises"][0]
    source = {"kind": "exercise", "set": exercise["set"], "unit": exercise["unit"]}
    *said, dense = exercise["required"]
    assert {part["kind"] for part in exercise["required"]} <= {"statement", "step", "answer"}
    value = {
        "key": "practice",
        "stem": "02_practice",
        "title": "Practice",
        "voice": "narrator",
        "units": [source],
        "chapters": [
            {
                "key": "working",
                "title": "Working the exercise",
                "covers": [source | {"locator": part} for part in said],
                "sentences": ["The exercise asks for the order of a traversal."],
            }
        ],
        "left_to_page": [
            source | {"locator": dense, "reason": "The full working is a table to read."}
        ],
    }
    path = demo / "audio/categories/02_practice.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    assert audio_project.check(demo, "02_practice")["errors"] == []

    value["left_to_page"] = []
    path.write_text(json.dumps(value), encoding="utf-8")
    (error,) = audio_project.check(demo, "02_practice")["errors"]
    assert error.startswith("coverage.missing") and f"{dense['kind']} {dense['ref']}" in error


def test_an_exercise_track_has_its_own_shelf_and_recalls_the_exercise(
    demo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.media import video_runtime
    from tum_mcp.course.media.audio_app import preview_index

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=1.0))
    exercise = audio_project.sources(demo)["exercises"][0]
    source = {"kind": "exercise", "set": exercise["set"], "unit": exercise["unit"]}
    value = {
        "key": "practice",
        "stem": "02_practice",
        "title": "Practice",
        "voice": "narrator",
        "units": [source],
        "chapters": [
            {
                "key": "working",
                "title": "Working the exercise",
                "covers": [source | {"locator": part} for part in exercise["required"]],
                "sentences": ["The exercise asks for the order of a traversal."],
            }
        ],
    }
    (demo / "audio/categories").mkdir()
    (demo / "audio/categories/02_practice.json").write_text(json.dumps(value), encoding="utf-8")
    for item in audio_project.narration(demo, "02_practice"):
        (demo / item["file"]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SPEECH, demo / item["file"])
    review = demo / "audio/.build/review.md"
    review.write_text("Checked.\n", encoding="utf-8")
    audio_project.publish(demo, "02_practice", review)

    [track] = preview_index(demo)["tracks"]
    assert track["kind"] == "exercises"
    target = {"kind": "exercise", "set": exercise["set"], "key": exercise["unit"]}
    assert track["chapters"][0]["recall"] == [target]


@pytest.mark.parametrize(
    "fault", ["clean", "category", "changed bytes", "deleted", "legacy", "report", "republished"]
)
def test_audio_task_requires_listening_to_the_exact_published_stem(
    demo: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    from tum_mcp.course.media import audio_cli, listening, video_runtime
    from tum_mcp.course.workflow import tasks

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=2.5))
    monkeypatch.setattr(audio_cli, "audio_notes_enabled", lambda: True)
    owner = "codex:thread-a"
    requested = "structures" if fault == "category" else "01_structures"
    sibling = ("audio/02_patterns",) if fault == "deleted" else ()
    tasks.begin(demo, None, owner=owner, media=(f"audio/{requested}", *sibling))
    with pytest.raises(CampusError, match="not published"):
        tasks.finish(demo, owner=owner)
    stop = {"session_id": owner, "cwd": str(demo)}
    blocked = tasks.stop(stop)
    assert blocked["decision"] == "block" and f"audio/{requested}" in blocked["reason"]

    original = script(demo)
    if sibling:
        script(demo, units=original["units"][:-1], chapters=original["chapters"][:-1])
        script(
            demo,
            stem="02_patterns",
            key="patterns",
            title="Patterns",
            units=original["units"][-1:],
            chapters=original["chapters"][-1:],
        )
    synthesize(demo)
    review = demo / "audio/.build/review.md"
    review.write_text("Checked.\n", encoding="utf-8")
    published_track = audio_project.publish(demo, "01_structures", review)
    if fault == "clean":
        with pytest.raises(CampusError, match="Listening report is missing"):
            tasks.finish(demo, owner=owner)

    def recognize(
        build: Path, _track: Path, _language: str
    ) -> tuple[list[listening.TimedWord], float]:
        timeline = json.loads((build / "timeline.json").read_bytes())
        heard: list[listening.TimedWord] = []
        for entry in timeline["sentences"]:
            spoken = entry["text"].split()
            if not heard and fault in {"report", "republished"}:
                spoken.insert(1, "not")
            step = (entry["end"] - entry["start"]) / len(spoken)
            heard.extend(
                {
                    "word": word,
                    "start": entry["start"] + i * step,
                    "end": entry["start"] + (i + 0.8) * step,
                }
                for i, word in enumerate(spoken)
            )
        return heard, timeline["total"]

    monkeypatch.setattr(listening, "_recognize", recognize)
    if sibling:
        synthesize(demo, "02_patterns")
        audio_project.publish(demo, "02_patterns", review)
        assert listening.listen_audio(demo, "02_patterns")["flags"] == []
    if fault in {"report", "republished"}:
        # The stand-alone recognition returns the same misread sentence.
        from types import SimpleNamespace

        from tum_mcp.lecture_processing import transcription

        worker = FakeWorker(output=TRACK, seconds=2.5)
        build = demo / "audio/.build/01_structures"
        first = json.loads((build / "timeline.json").read_bytes())["sentences"][0]
        heard, _ = recognize(build, demo / published_track["track"], "en")
        clip_start = first["start"] - 0.3
        clip_words = [
            SimpleNamespace(
                word=w["word"], start=w["start"] - clip_start, end=w["end"] - clip_start
            )
            for w in heard
            if w["start"] < first["end"]
        ]

        def listen_worker(request: dict, **options: int) -> dict:
            if request["action"] == "pcm16k":
                return {"windows": [{"file": str(SPEECH)}]}
            return worker(request, **options)

        monkeypatch.setattr(video_runtime, "call_worker", listen_worker)
        monkeypatch.setattr(
            transcription,
            "recognize",
            lambda *_, **__: SimpleNamespace(segments=[SimpleNamespace(words=clip_words)]),
        )
    command = ["audio-notes", "listen", str(demo), "01_structures"]
    listened = CliRunner().invoke(app, command)
    assert listened.exit_code == 0, listened.output or listened.exception
    result = json.loads(listened.output)
    if fault in {"report", "republished"}:
        [flagged] = result["flagged_sentences"]
        key = flagged["key"]
        assert result["flags"] == [f"added {key}: not"]
        with pytest.raises(CampusError, match="Unresolved listening flags"):
            tasks.finish(demo, owner=owner)
        for bad in ("unknown=recognizer quirk", f"{key}=   "):
            rejected = CliRunner().invoke(app, [*command, "--dispose", bad])
            assert rejected.exit_code != 0
        disposition = CliRunner().invoke(app, [*command, "--dispose", f"{key}=Recognizer quirk."])
        assert disposition.exit_code == 0, disposition.output or disposition.exception
        assert json.loads(disposition.output)["flags"] == result["flags"]
    else:
        assert result["flags"] == []
    if fault == "category":
        with pytest.raises(CampusError, match="stem"):
            tasks.finish(demo, owner=owner)
        return
    if fault == "legacy":
        report_path = demo / result["report"]
        legacy = json.loads(report_path.read_bytes())
        del legacy["method_version"]
        report_path.write_text(json.dumps(legacy), encoding="utf-8")
        with pytest.raises(CampusError, match="Listening method changed"):
            tasks.finish(demo, owner=owner)
        listening.listen_audio(demo, "01_structures")
    finished = CliRunner().invoke(app, ["study", "task", "finish", str(demo), "--owner", owner])
    assert finished.exit_code == 0, finished.output or finished.exception
    track = demo / published_track["track"]
    if fault == "changed bytes":
        track.write_bytes(b"x" + track.read_bytes()[1:])
    elif fault == "deleted":
        track.unlink()
    elif fault == "report":
        with (demo / result["report"]).open("ab") as stream:
            stream.write(b"\n")
    elif fault == "republished":
        monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(seconds=2.5))
        audio_project.publish(demo, "01_structures", review)
    hook = CliRunner().invoke(
        app,
        ["study", "task", "hook"],
        input=json.dumps({**stop, "session_id": "thread-a", "hook_event_name": "Stop"}),
    )
    assert hook.exit_code == 0, hook.output or hook.exception
    blocked = json.loads(hook.output)
    expected = {
        "changed bytes": "Media file bytes changed",
        "deleted": "Missing media file",
        "report": "Listening report changed",
        "republished": "Listening report belongs to a different artifact",
    }
    if fault in expected:
        assert blocked["decision"] == "block"
        assert f"audio/01_structures: {expected[fault]}" in blocked["reason"]
        assert "audio/02_patterns:" not in blocked["reason"]
    else:
        task = tasks.read_task(demo)
        assert blocked == {} and task is not None and task.phase == "complete"


def test_a_pattern_track_must_say_each_part_not_the_pattern_as_a_whole(demo: Path) -> None:
    # One whole-pattern locator let a track drop a workflow step or case unseen.
    pattern = audio_project.sources(demo)["exam"]["patterns"][0]
    kinds = {part["kind"] for part in pattern["required"]}
    assert {"cue", "workflow", "example"} <= kinds and "drill" not in kinds
    value = script(demo)
    value["chapters"][-1]["covers"] = value["chapters"][-1]["covers"][1:]
    script(demo, chapters=value["chapters"])
    (error,) = audio_project.check(demo, "01_structures")["errors"]
    first = pattern["required"][0]
    assert error.startswith("coverage.missing exam/patterns/")
    assert f"{first['kind']} {first['ref']}" in error


def test_publish_installs_a_track_the_course_report_reviews(
    demo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.media import video_runtime

    worker = FakeWorker()
    monkeypatch.setattr(video_runtime, "call_worker", worker)
    script(demo)
    review = demo / "audio/.build/review.md"
    review.parent.mkdir(parents=True)
    review.write_text("Script checked against each entry.\n", encoding="utf-8")
    with pytest.raises(CampusError, match="narration file"):
        audio_project.publish(demo, "01_structures", review)
    synthesize(demo)
    result = audio_project.publish(demo, "01_structures", review)

    assert [mark["title"] for mark in worker.track["chapters"]][0].startswith("Chapter")
    assert worker.track["audio"][0]["start"] == audio_project.LEAD_IN
    manifest = AudioManifest.model_validate_json((demo / "audio/manifest.json").read_bytes())
    receipt = manifest.categories["structures"]
    assert {unit.kind for unit in receipt.units} == {"concept", "pattern"}
    assert (demo / "audio" / receipt.track.path).is_file() and result["track"].endswith(".m4a")
    assert (demo / "audio/playlist.m3u").read_text(encoding="utf-8").splitlines()[1] == (
        "tracks/01_structures.m4a"
    )
    report = CliRunner().invoke(app, ["study", "report", str(demo), "--section", "review"])
    media = json.loads(report.output)["review"]["media"]
    item = next(entry for entry in media["items"] if entry["item"] == "audio/structures")
    assert item["artifact_ready"] and all(t.startswith("exam/") for t in item["source_targets"])
    assert media["invalid"] == [] and media["pending"] == []


def test_listen_flags_only_sentences_a_listener_would_miss(
    demo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.media import listening, video_runtime

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker())
    script(demo)
    synthesize(demo)
    review = demo / "audio/.build/review.md"
    review.write_text("Checked.\n", encoding="utf-8")
    audio_project.publish(demo, "01_structures", review)
    timeline = json.loads((demo / "audio/.build/01_structures/timeline.json").read_text())
    said = [sentence["text"] for sentence in timeline["sentences"]]
    said[0] = said[0].replace(" its", "")
    said[1] = "Then"
    heard = [
        {
            "word": word,
            "start": sentence["start"] + 0.1 * i,
            "end": sentence["start"] + 0.1 * i + 0.08,
        }
        for sentence, text in zip(timeline["sentences"], said, strict=True)
        for i, word in enumerate(text.split())
    ]
    monkeypatch.setattr(listening, "_recognize", lambda *_: (heard, timeline["total"]))
    monkeypatch.setattr(listening, "_recheck", lambda *_: None)

    result = listening.listen_audio(demo, "01_structures")

    first, second = (f"{s['chapter']}/{s['sentence']}" for s in timeline["sentences"][:2])
    assert [s["key"] for s in result["flagged_sentences"]] == [second]
    assert any(flag.startswith(f"unclear {second}") for flag in result["flags"])
    assert not any(first in flag for flag in result["flags"])
    [evidence] = result["evidence"]
    assert evidence["kind"] == "listening" and evidence["intervals"][0]["end"] == timeline["total"]
    assert (demo / evidence["path"]).is_file()


def test_publish_refuses_a_track_off_the_loudness_target(
    demo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.media import video_runtime

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(loudness=-21.0))
    script(demo)
    synthesize(demo)
    review = demo / "audio/.build/review.md"
    review.write_text("Checked.\n", encoding="utf-8")
    with pytest.raises(CampusError, match="loudness"):
        audio_project.publish(demo, "01_structures", review)
    assert not (demo / "audio/manifest.json").exists()
    assert not (demo / "audio/tracks/01_structures.m4a").exists()


def test_sources_and_publish_avoid_redundant_document_reloads(
    demo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app import build
    from tum_mcp.course.media import video_runtime

    study_reads = 0
    original_read_content = build.read_content

    def counting_read_content(root: Path):
        nonlocal study_reads
        study_reads += 1
        return original_read_content(root)

    monkeypatch.setattr(build, "read_content", counting_read_content)
    found = audio_project.sources(demo)
    assert len(found["study"]) >= 1
    assert study_reads == 1

    script(demo)
    synthesize(demo)
    review = demo / "audio/.build/review.md"
    review.write_text("Checked.\n", encoding="utf-8")
    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=1.0))
    study_reads = 0
    audio_project.publish(demo, "01_structures", review)
    assert study_reads == 1


@pytest.fixture
def published(demo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from tum_mcp.course.media import video_runtime

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=1.0))
    script(demo)
    synthesize(demo)
    review = demo / "audio/.build/review.md"
    review.write_text("Checked.\n", encoding="utf-8")
    audio_project.publish(demo, "01_structures", review)
    return demo


@pytest.fixture
def server(published: Path) -> Iterator[str]:
    handler = partial(Handler, directory=str(published / "app"))
    with PreviewServer(("127.0.0.1", 0), handler) as running:
        Thread(target=running.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{running.server_port}"
        finally:
            running.shutdown()


def test_preview_serves_tracks_their_index_and_the_playlist(published: Path, server: str) -> None:
    with httpx2.Client(trust_env=False, timeout=10) as client:
        [track] = client.get(server + "/audio/index.json").json()["tracks"]
        assert track["kind"] == "exam" and track["track"] == "audio/tracks/01_structures.m4a"
        assert [len(chapter["recall"]) for chapter in track["chapters"]] == [1, 1, 1]
        starts = [sentence["start"] for sentence in track["sentences"]]
        assert len(starts) == 6 and starts == sorted(starts)
        part = client.get(server + "/" + track["track"], headers={"Range": "bytes=0-9"})
        assert part.status_code == 206 and part.headers["content-type"] == "audio/mp4"
        download = client.get(server + "/audio/playlist.zip")
        assert "attachment" in download.headers["content-disposition"]
        archive = zipfile.ZipFile(io.BytesIO(download.content))
        assert archive.namelist() == ["01_structures.m4a", "playlist.m3u", "README.txt"]
        assert archive.read("01_structures.m4a") == TRACK.read_bytes()
        assert "#EXTINF:10,Structures" in archive.read("playlist.m3u").decode()
        for path in ("manifest.json", "categories/01_structures.json", "tracks/..%2Fmanifest.json"):
            assert client.get(f"{server}/audio/{path}").status_code == 404, path
        # A track changed outside publish leaves the index and the download.
        with (published / "audio/tracks/01_structures.m4a").open("ab") as stream:
            stream.write(b"0")
        assert client.get(server + "/audio/index.json").json() == {"tracks": []}
        assert client.get(server + "/audio/playlist.zip").status_code == 404


@pytest.fixture(scope="module")
def chromium() -> Iterator:
    from playwright.sync_api import sync_playwright

    from tum_mcp.moodle.browser_runtime import browser_driver, launch_loopback_browser
    from tum_mcp.moodle.browsers import discover_browsers

    choices = discover_browsers()
    assert choices, "The requested browser QA requires an existing Chromium browser."
    with browser_driver(choices[0]), sync_playwright() as playwright:
        browser = launch_loopback_browser(playwright.chromium, choices[0])
        try:
            yield browser
        finally:
            browser.close()


def check_read_along_and_seek(page: "Page") -> None:
    from playwright.sync_api import expect

    workspace = page.locator(".audio-workspace")
    player = workspace.locator(".audio-player")
    play = player.get_by_role("button", name="Play", exact=True)
    sentences = workspace.locator(".audio-sentence")
    chapters = workspace.locator(".audio-chapter")
    for action, sentence, chapter in [(play, 0, 0), (sentences.nth(2), 2, 1)]:
        action.evaluate("""button => {
            const root = button.closest('.audio-workspace');
            const pauseOnNextHighlight = new MutationObserver(changes => {
                const active = '.audio-sentence[aria-current="true"]';
                if (!changes.some(({target}) => target.matches(active))) return;
                pauseOnNextHighlight.disconnect();
                root.querySelector('.audio-player [aria-label="Pause"]').click();
            });
            button.addEventListener('click', () => {
                pauseOnNextHighlight.observe(root, {
                    subtree: true, attributeFilter: ['aria-current']
                });
            }, {capture: true, once: true});
        }""")
        action.click()
        expect(sentences.nth(sentence)).to_have_attribute("aria-current", "true", timeout=10000)
        expect(play).to_be_visible()
        expect(chapters.nth(chapter)).to_have_attribute("aria-current", "true")
        expect(workspace.locator('.audio-sentence[aria-current="true"]')).to_have_count(1)
        play.click()
        expect(player.get_by_role("button", name="Pause", exact=True)).to_be_visible()


@browser_only
def test_audio_workspace_reads_along_and_keeps_playing_elsewhere(chromium, server: str) -> None:  # noqa: ANN001
    from playwright.sync_api import expect

    context = chromium.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(server + "/#audio")
    row = page.locator(".audio-shelf .topic-row", has_text="Structures")
    row.wait_for()
    expect(page.locator(".audio-download")).to_have_attribute("href", "audio/playlist.zip")
    row.locator("a").click()
    check_read_along_and_seek(page)
    dock = page.locator(".audio-dock")
    expect(dock).to_be_hidden()
    # Elsewhere in the app the mini player keeps the track going.
    page.goto(server + "/#home")
    expect(dock).to_be_visible()
    expect(dock.locator(".audio-dock-name")).to_have_text("Structures")
    dock.get_by_role("button", name="Pause", exact=True).click()
    expect(dock.get_by_role("button", name="Play", exact=True)).to_be_visible()
    # A reload keeps it ready where it stopped; closing it keeps it closed.
    page.reload()
    expect(dock).to_be_visible()
    dock.get_by_role("button", name="Close player").click()
    expect(dock).to_be_hidden()
    page.reload()
    page.locator(".workspace-picker").wait_for()
    expect(dock).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert errors == []
    context.close()


def test_export_carries_the_installed_track_its_script_and_playlist(published: Path) -> None:
    from tum_mcp.course.app.publish_site import export_site

    site = export_site(published)
    assert {name for name in site if name.startswith("audio/")} == {
        "audio/index.json",
        "audio/playlist.zip",
        "audio/tracks/01_structures.m4a",
        "audio/scripts/01_structures.txt",
    }
    index = json.loads(site["audio/index.json"])
    [track] = index["tracks"]
    assert index["download"].endswith("-audio-notes.zip") and "provider" not in track
    assert len(track["sentences"]) == 6
    assert site["audio/tracks/01_structures.m4a"] == TRACK.read_bytes()


@browser_only
def test_a_published_site_plays_its_audio(chromium, published: Path, tmp_path: Path) -> None:  # noqa: ANN001
    from playwright.sync_api import expect
    from study_publish_fixture import serve_export

    from tum_mcp.course.app.publish_site import export_site

    site = export_site(published)
    name = json.loads(site["audio/index.json"])["download"]
    with serve_export(site, tmp_path / "pages") as hosted:
        context = chromium.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.goto(hosted + "/#audio")
        row = page.locator(".audio-shelf .topic-row", has_text="Structures")
        row.wait_for()
        expect(page.locator(".audio-download")).to_have_attribute("download", name)
        row.locator("a").click()
        check_read_along_and_seek(page)
        context.close()
