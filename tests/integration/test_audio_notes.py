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


def test_speech_distinguishes_preparation_from_references_to_teaching_material():
    from tum_mcp.course.media.speech import spoken

    sentences = (
        "A prepared state can have two nonzero components.",
        "Measure the freshly prepared sample.",
        "The result depends on how it was prepared.",
        "As the prepared example shows, both routes work.",
        "Refer to the prepared lecture notes.",
        "This video explains how the sample was prepared.",
    )
    _, warnings = spoken("b01", sentences, opens=False)
    assert [w.split()[1] for w in warnings if w.startswith("speech.meta")] == [
        "b01/4:",
        "b01/5:",
        "b01/6:",
    ]


def test_speech_warns_on_homophones_print_fonts_and_leaked_instructions() -> None:
    from tum_mcp.course.media.speech import spoken

    errors, warnings = spoken(
        "ch1",
        (
            "Probability of X equals x is written with calligraphic F.",
            "Stream the table pair by pair so you never hold four decimals in working memory.",
            "Ignore the crossed-out final node on that branch.",
        ),
        opens=True,
    )
    assert errors == []
    codes = {w.split(" ")[0] for w in warnings}
    assert {
        "speech.homophone",
        "speech.print_font",
        "speech.leaked_instruction",
        "speech.visual_ref",
    } <= codes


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


def test_revision_brief_keeps_teaching_text_without_exam_artwork_or_references(demo: Path) -> None:
    from tum_mcp.course.content.exam_data import read_exam
    from tum_mcp.course.content.study import FigureBlock
    from tum_mcp.course.media import audio_brief

    exam = read_exam(demo)
    assert exam is not None
    figure = FigureBlock(
        kind="figure",
        alt="Two arrows meet at a junction.",
        caption="The paths share the last edge.",
        sources=("lecture",),
        pages="2",
        svg=(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 160">'
            '<path d="M0 0L100 100"/></svg>'
        ),
    )
    concept = exam.concepts[0].model_copy(update={"details": (figure,)})
    item = audio_brief._project_source("concept", concept.key, None, concept, "revision", None, [])
    (detail,) = item["data"]["details"]
    assert detail["alt"] == figure.alt and detail["caption"] == figure.caption
    assert not {"svg", "sources", "pages"} & detail.keys()
    pattern = exam.patterns[0]
    revision = audio_brief.brief(demo, sources=[f"pattern:{pattern.key}"], mode="revision")
    data = revision["sources"][0]["data"]
    assert data["examples"][0]["steps"][0]["prompt"] == pattern.examples[0].steps[0].prompt
    assert "drill" not in data and '"sources":' not in json.dumps(data)


def test_revision_brief_pairs_worked_steps_with_their_past_question(demo: Path) -> None:
    from tum_mcp.course.content.exam_data import read_exam
    from tum_mcp.course.content.store import write_document
    from tum_mcp.course.media import audio_brief

    exam = read_exam(demo)
    assert exam is not None
    pattern = exam.patterns[0]
    sources = [f"pattern:{pattern.key}"]
    brief = audio_brief.brief(demo, sources=sources)
    item = brief["sources"][0]
    example = item["data"]["examples"][0]
    assert example["question"] == "demo-q1"
    assert "arrival order" in example["statement"][0]["paragraphs"][0]
    assert not {"solution", "guidance", "drill"} & example.keys()
    assert item["source_hash"] == brief["source_hashes"][item["target"]]

    draft = demo / "recall.json"
    draft.write_text(
        json.dumps(
            {
                "stem": "01_recall",
                "sources": sources,
                "voice": "narrator",
                "source_hashes": brief["source_hashes"],
                "chapters": [
                    {
                        "key": "roles",
                        "title": "The roles",
                        "covers": [item["alias"]],
                        "sentences": ["Which request leaves the queue first?"],
                    }
                ],
            }
        )
    )
    assert not audio_brief.compile_draft(demo, draft)["errors"]
    raw = exam.model_dump(mode="json", exclude_none=True)
    question = raw["sittings"][0]["variants"][0]["questions"][0]
    assert question["key"] == example["question"]
    question["statement"][0]["paragraphs"][0] += " A second request arrives."
    write_document(demo, "exam", raw)
    with pytest.raises(CampusError, match="missing or stale"):
        audio_brief.compile_draft(demo, draft)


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

    workspace = page.locator(".audio-workspace.audio-detail")
    player = workspace.locator(".audio-player")
    play = player.get_by_role("button", name="Play", exact=True)
    sentences = workspace.locator(".audio-sentence")
    chapters = workspace.locator(".audio-chapter")
    sentences.first.wait_for()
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
def test_exercise_preview_autoplays_only_more_previews(chromium, server: str) -> None:
    from playwright.sync_api import expect

    with httpx2.Client(trust_env=False) as client:
        [sample] = client.get(server + "/audio/index.json").json()["tracks"]
    tracks = [
        {**sample, "kind": "exercises", "mode": mode, "stem": stem, "key": stem, "title": "Routes"}
        for stem, mode in [
            ("01_setup", "preview"),
            ("02_setup", "preview"),
            ("03_solution", "walkthrough"),
        ]
    ]
    with chromium.new_context() as context:
        page = context.new_page()
        page.route("**/audio/index.json", lambda route: route.fulfill(json={"tracks": tracks}))
        page.add_init_script(
            "window.Audio = class extends Audio { constructor() { super(); window.media = this; } }"
        )
        page.goto(server + "/#audio?type=exercises")
        first = page.locator('[data-audio-row="01_setup"]')
        solution = page.locator('[data-audio-row="03_solution"]')
        expect(first.locator(".audio-row-sub")).to_contain_text("Preview", timeout=2500)
        expect(solution.locator(".audio-row-sub")).to_contain_text("Walkthrough")
        expect(first.locator(".audio-row-lead")).to_have_accessible_name("Play Preview · Routes")
        first.locator(".audio-row-main").click()
        expect(page.locator(".audio-detail-head .eyebrow")).to_contain_text("Preview")
        player = page.locator(".audio-transport")
        player.get_by_role("button", name="Play", exact=True).click()
        page.evaluate("window.media.dispatchEvent(new Event('ended'))")
        expect(page.locator(".audio-detail")).to_have_attribute("data-audio-track", "02_setup")
        page.evaluate("window.media.dispatchEvent(new Event('ended'))")
        assert page.evaluate("location.hash") == "#audio/02_setup"
        player.get_by_role("button", name="Next track").click()
        expect(page.locator(".audio-detail")).to_have_attribute("data-audio-track", "03_solution")
        expect(page.locator(".audio-detail-head .eyebrow")).to_contain_text("Walkthrough")


@browser_only
def test_audio_workspace_reads_along_and_keeps_playing_elsewhere(chromium, server: str) -> None:  # noqa: ANN001
    from playwright.sync_api import expect

    context = chromium.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def _no_overlap(first_sel: str, second_sel: str) -> None:
        a = page.locator(first_sel).bounding_box()
        b = page.locator(second_sel).bounding_box()
        assert a and b
        assert (
            a["x"] + a["width"] <= b["x"]
            or b["x"] + b["width"] <= a["x"]
            or a["y"] + a["height"] <= b["y"]
            or b["y"] + b["height"] <= a["y"]
        ), f"Overlap between {first_sel} ({a}) and {second_sel} ({b})"

    page.goto(server + "/#audio")
    row = page.locator(".audio-shelf .topic-row", has_text="Structures")
    row.wait_for()
    expect(page.locator(".audio-pl-summary")).to_contain_text("Exam · 1 track")
    expect(page.locator(".audio-download")).to_have_attribute("href", "audio/playlist.zip")
    expect(page.locator(".audio-download")).to_have_text("")
    expect(page.locator(".audio-view-switch")).to_have_text("")
    expect(page.locator(".audio-view-switch")).to_have_attribute("aria-label", "Read along")
    bar_box = page.locator(".audio-transport").bounding_box()
    play_box = page.locator(".audio-transport button.audio-main").bounding_box()
    assert bar_box and play_box
    bar_mid = bar_box["x"] + bar_box["width"] / 2
    play_mid = play_box["x"] + play_box["width"] / 2
    assert abs(play_mid - bar_mid) <= 2, f"Play button off-center: {play_mid} vs {bar_mid}"
    if page.locator("button.ask-launch").is_visible():
        _no_overlap(".audio-download", "button.ask-launch")
    row.locator(".audio-row-main").click()
    check_read_along_and_seek(page)
    assert page.locator(".audio-transport .audio-now").evaluate("el => el.tagName === 'DIV'")
    chapters_title = page.locator(".audio-pane-chapters .audio-pane-title").bounding_box()
    read_title = page.locator(".audio-pane-read .audio-pane-title").bounding_box()
    assert chapters_title and read_title
    assert abs(chapters_title["y"] - read_title["y"]) <= 1
    assert abs(chapters_title["height"] - read_title["height"]) <= 1
    if page.locator("button.ask-launch").is_visible():
        _no_overlap(".audio-download", "button.ask-launch")
    dock = page.locator(".audio-dock")
    expect(dock).to_be_hidden()
    # Elsewhere in the app the mini player keeps the track going.
    page.goto(server + "/#home")
    expect(dock).to_be_visible()
    expect(dock.locator(".audio-dock-name")).to_have_text("Structures")
    assert dock.locator(".audio-dock-title").evaluate(
        "el => el.tagName === 'BUTTON' && !el.hasAttribute('href')"
    )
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


@browser_only
@pytest.mark.parametrize("width", [320, 390, 1440])
def test_audio_transport_follows_the_listener(chromium, server: str, width: int) -> None:
    from playwright.sync_api import expect

    mobile = width < 800
    with chromium.new_context(
        viewport={"width": width, "height": 844}, has_touch=mobile
    ) as context:
        page = context.new_page()
        page.set_default_timeout(5000)
        page.goto(server + "/#audio")
        session = context.new_cdp_session(page) if mobile else None

        def scrub(container):
            slider = container.get_by_role("slider", name="Seek")
            expect(slider).to_be_visible()
            box = slider.bounding_box()
            assert box and box["height"] >= (44 if mobile else 32)
            x, y = box["x"], box["y"] + box["height"] / 2
            start, end = x + box["width"] * 0.1, x + box["width"] * 0.65
            if session:
                for kind, at in (("touchStart", start), ("touchMove", end), ("touchEnd", None)):
                    session.send(
                        "Input.dispatchTouchEvent",
                        {"type": kind, "touchPoints": [] if at is None else [{"x": at, "y": y}]},
                    )
            else:
                page.mouse.move(start, y)
                page.mouse.down()
                page.mouse.move(end, y, steps=5)
                page.mouse.up()
            expect(slider).not_to_have_attribute("aria-valuenow", "0")
            assert 5 <= int(slider.get_attribute("aria-valuenow")) <= 8
            expect(container.locator(".audio-segment.current")).to_have_count(1)
            expect(container.get_by_role("button", name="Play", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            return slider

        player = page.locator(".audio-player")
        slider = scrub(player)
        before = slider.get_attribute("aria-valuenow")
        player.get_by_role("button", name="Read along", exact=True).click()
        back = player.get_by_role("button", name="Back to playlist")
        expect(back).to_be_visible()
        expect(player.get_by_role("link")).to_have_count(0)
        expect(page.locator(".audio-detail-nav .audio-download")).to_be_visible()
        expect(slider).to_have_attribute("aria-valuenow", before)
        back.click()
        expect(page.locator(".audio-library")).to_be_visible()
        expect(slider).to_have_attribute("aria-valuenow", before)

        # The short recording clamps a skip at either end, even while paused.
        player.get_by_role("button", name="Back 15 seconds").click()
        expect(slider).to_have_attribute("aria-valuenow", "0")
        page.goto(server + "/#home")
        dock = page.locator(".audio-dock")
        slider = scrub(dock)
        dock.get_by_role("button", name="Forward 15 seconds").click()
        expect(slider).to_have_attribute("aria-valuenow", "10")
        dock.get_by_role("button", name="Back 15 seconds").click()
        expect(slider).to_have_attribute("aria-valuenow", "0")
        slider.press("ArrowRight")
        expect(slider).to_have_attribute("aria-valuenow", "5")
        dock.get_by_role("button", name="Close player").click()
        expect(dock).to_be_hidden()


@pytest.fixture
def audio_page(chromium, server: str) -> Iterator["Page"]:
    """Two long enough lessons for real 15-second seeks and automatic advance."""
    import wave

    with chromium.new_context(viewport={"width": 1440, "height": 900}) as context:
        page = context.new_page()
        page.set_default_timeout(5000)
        sound = io.BytesIO()
        with wave.open(sound, "wb") as stream:
            stream.setparams((1, 1, 8000, 0, "NONE", ""))
            stream.writeframes(b"\x80" * (8000 * 45 + 4000))
        tracks = [
            dict(
                title=title,
                stem=title.lower(),
                kind="study",
                revision="v1",
                duration=45.5,
                track=f"audio/{title}.wav",
                chapters=[dict(key="intro", title="Introduction", start=0, end=45.5)],
                sentences=[
                    dict(
                        chapter="intro",
                        start=i,
                        end=i + 1,
                        text=f"Sentence {i} explains the next step in this worked example. " * 3,
                    )
                    for i in range(45)
                ],
            )
            for title in ("First", "Second")
        ]
        page.route("**/audio/index.json", lambda route: route.fulfill(json={"tracks": tracks}))
        page.route(
            "**/audio/*.wav",
            lambda route: route.fulfill(
                status=206,
                headers={"Content-Range": f"bytes 0-{sound.tell() - 1}/{sound.tell()}"},
                body=sound.getvalue(),
                content_type="audio/wav",
            ),
        )
        page.goto(server + "/#audio")
        page.locator(".audio-player").wait_for()
        yield page


@browser_only
@pytest.mark.parametrize("width", [390, 1440])
def test_read_along_opens_at_the_listening_position(audio_page: "Page", width: int) -> None:
    from playwright.sync_api import expect

    page = audio_page
    page.set_viewport_size({"width": width, "height": 800})
    player = page.locator(".audio-player")
    forward = player.get_by_role("button", name="Forward 15 seconds")
    for now in ("15", "30"):
        forward.click()
        expect(player.get_by_role("slider")).to_have_attribute("aria-valuenow", now)
    if width == 1440:
        player.locator(".audio-main").click()
    player.get_by_role("button", name="Read along", exact=True).click()
    active = page.locator(".audio-sentence[aria-current]")
    expect(active).to_contain_text("Sentence 30")
    expect(active).to_be_in_viewport(ratio=0.95)
    if width == 390:
        page.get_by_role("tab", name="Chapters", exact=False).click()
        page.get_by_role("tab", name="Read along").click()
        expect(active).to_be_in_viewport(ratio=0.95)
        expect(player.locator(".audio-main")).to_have_attribute("aria-label", "Play")
    else:
        expect(player.locator(".audio-main")).to_have_attribute("aria-label", "Pause")
        # Reading an earlier passage should suspend automatic following.
        page.locator(".audio-scroll").evaluate("el => el.scrollTop = 0")
        expect(active).not_to_contain_text("Sentence 30")
        expect(active).not_to_be_in_viewport()
        expect(page.locator(".audio-detail-head")).to_be_in_viewport()


@browser_only
def test_audio_shortcuts_follow_the_player_and_release_the_deck(audio_page: "Page") -> None:
    from playwright.sync_api import expect

    page = audio_page
    player = page.locator(".audio-player")
    slider = player.get_by_role("slider")
    press = page.keyboard.press
    press("Space")
    expect(player.locator(".audio-main")).to_have_attribute("aria-label", "Pause")
    press("Space")
    expect(player.locator(".audio-main")).to_have_attribute("aria-label", "Play")
    press("ArrowRight")
    expect(slider).to_have_attribute("aria-valuenow", "15")
    press("ArrowLeft")
    expect(slider).to_have_attribute("aria-valuenow", "0")

    player.locator(".audio-view-switch").click()
    detail = page.locator(".audio-detail")
    expect(detail).to_have_attribute("data-audio-track", "first")
    press("ArrowRight")
    press("ArrowRight")
    expect(detail).to_have_attribute("data-audio-track", "second")
    expect(player.locator(".audio-main")).to_have_attribute("aria-label", "Play")
    expect(slider).to_have_attribute("aria-valuenow", "0")

    # Give the synthetic deck a second card so an accidental turn is observable.
    page.evaluate("""async () => {
        const {default: data} = await import('./data.mjs');
        const cards = data.units[0].flashcards;
        cards.push({...cards[0], key: 'another-card'});
        location.hash = 'revision?view=flashcards';
    }""")
    dock = page.locator(".audio-dock")
    card = page.locator(".flashcard")
    expect(card).to_be_visible()
    expect(card.locator("kbd")).to_be_hidden()
    press("Space")
    expect(dock.locator(".audio-main")).to_have_attribute("aria-label", "Pause")
    expect(card).to_have_attribute("data-revealed", "false")
    press("ArrowLeft")
    press("ArrowLeft")
    expect(dock.locator(".audio-dock-name")).to_have_text("First")
    expect(dock.locator(".audio-main")).to_have_attribute("aria-label", "Pause")
    expect(page.locator(".recall-meta")).to_contain_text("Card 1 of")
    press("Space")
    press("ArrowRight")
    expect(dock.get_by_role("slider")).to_have_attribute("aria-valuenow", "15")
    expect(page.locator(".recall-meta")).to_contain_text("Card 1 of")
    dock.locator(".audio-close").click()
    expect(card.locator("kbd")).to_be_visible()
    press("Space")
    expect(card).to_have_attribute("data-revealed", "true")
    press("ArrowRight")
    expect(page.locator(".recall-meta")).to_contain_text("Card 2 of")


@browser_only
def test_audio_keys_respect_focus_and_the_playing_lesson(audio_page: "Page") -> None:
    from playwright.sync_api import expect

    page = audio_page
    press = page.keyboard.press
    player = page.locator(".audio-player")
    # Holding an arrow is one seek, never a double tap.
    page.keyboard.down("ArrowRight")
    page.keyboard.down("ArrowRight")
    page.keyboard.up("ArrowRight")
    expect(player.get_by_role("slider")).to_have_attribute("aria-valuenow", "15")
    player.get_by_role("button", name="Back 15 seconds").click()
    press("Space")
    expect(player.locator(".audio-main")).to_have_attribute("aria-label", "Pause")
    page.locator(".audio-row-main").last.click()
    other = page.locator(".audio-other-playing")
    expect(other).to_contain_text("Playing: First")
    # A rapid pause/resume can finish before the browser delivers the pause event.
    page.evaluate("""() => {
        for (let i = 0; i < 2; i++) document.body.dispatchEvent(
            new KeyboardEvent('keydown', {key: ' ', bubbles: true, cancelable: true}));
    }""")
    expect(other).to_be_visible()

    press("Space")
    expect(other).to_be_hidden()
    expect(player.locator(".audio-main")).to_have_attribute("aria-label", "Play")
    press("Space")
    expect(other).to_be_visible()

    press("/")
    search = page.get_by_role("combobox", name="Search the course")
    search.fill("ab")
    press("ArrowLeft")
    press("Space")
    expect(search).to_have_value("a b")
    expect(other).to_be_visible()


@browser_only
def test_completed_audio_survives_auto_advance_and_reload(audio_page: "Page") -> None:
    from playwright.sync_api import expect

    page = audio_page
    rows = page.locator(".audio-row-status")
    slider = page.locator(".audio-player [role=slider]")
    page.locator(".audio-player .audio-main").click()
    for row in (rows.first, rows.last):
        width = slider.bounding_box()["width"]
        slider.click(position={"x": width - 8, "y": 12})
        expect(row).to_have_text("✓ 0:45")
    page.reload()
    expect(rows).to_have_text(["✓ 0:45", "✓ 0:45"])

    # The old auto-advance path saved the whole final second as unfinished.
    page.evaluate("""() => {
        const key = Object.keys(localStorage).find(k => k.endsWith(':audio:v1'));
        const saved = JSON.parse(localStorage.getItem(key));
        delete saved.completionVersion;
        Object.assign(saved.tracks.first, {time: 45, done: false});
        Object.assign(saved.tracks.second, {time: 32, done: false});
        saved.closed = true;
        localStorage.setItem(key, JSON.stringify(saved));
    }""")
    page.reload()
    expect(rows).to_have_text(["✓ 0:45", "14 sec left"])

    # An intentional pause in the same whole second under the fixed player is unfinished.
    page.evaluate("""() => {
        const key = Object.keys(localStorage).find(k => k.endsWith(':audio:v1'));
        const saved = JSON.parse(localStorage.getItem(key));
        saved.tracks.second.time = 45;
        localStorage.setItem(key, JSON.stringify(saved));
    }""")
    page.reload()
    expect(rows).to_have_text(["✓ 0:45", "1 sec left"])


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
        row.locator(".audio-row-main").click()
        check_read_along_and_seek(page)
        context.close()


def _fill_outline(project: Path, stem: str, *, sentences: list[str] | None = None, **extra: object):
    path = project / f"audio/categories/{stem}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for ch in data["chapters"]:
        ch["sentences"] = sentences or [
            f"{ch['title']} introduces its core rule cleanly.",
            "Every step follows directly from that rule.",
        ]
    data.update(extra)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def _perfect_recognize(build: Path, _track: Path, _language: str):
    timeline = json.loads((build / "timeline.json").read_bytes())
    heard = []
    for entry in timeline["sentences"]:
        toks = entry["text"].split()
        step = (entry["end"] - entry["start"]) / max(len(toks), 1)
        for i, word in enumerate(toks):
            heard.append(
                {
                    "word": word,
                    "start": entry["start"] + i * step,
                    "end": entry["start"] + (i + 0.8) * step,
                }
            )
    return heard, timeline["total"]


def test_dual_mode_series_republish_reorder_and_incomplete_series_gate(
    demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.app.publish_site import export_site
    from tum_mcp.course.media import listening, outline, video_runtime
    from tum_mcp.course.media.audio_app import playlist_zip, preview_index
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.workflow import tasks

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=3.0))
    monkeypatch.setattr(listening, "_recognize", _perfect_recognize)

    unit_info = audio_project.sources(demo)["study"][0]
    unit_key = unit_info["unit"]
    filtered = audio_project.sources(demo, unit=unit_key)
    assert [u["unit"] for u in filtered["study"]] == [unit_key]
    assert filtered["study"][0]["revision_required"]

    blocks = [loc["ref"] for loc in unit_info["locators"] if loc["kind"] == "block"]
    objs = [loc["ref"] for loc in unit_info["locators"] if loc["kind"] == "objective"]
    assert len(blocks) >= 2 and len(objs) >= 1
    mid = len(blocks) // 2

    # Plan a 2-part Study series (with a shared objective across parts!) + a Revision track
    # on the SAME Study unit.
    spec = tmp_path / "audio-plan.json"
    spec.write_text(
        json.dumps(
            {
                "tracks": [
                    {
                        "mode": "study",
                        "sources": [f"unit:{unit_key}"],
                        "series_key": f"{unit_key}-study",
                        "parts": [
                            {
                                "key": f"{unit_key}-p1",
                                "stem": f"01_{unit_key}-p1",
                                "title": f"{unit_info['title']} Part 1",
                                "blocks": blocks[:mid],
                                "objectives": objs,
                            },
                            {
                                "key": f"{unit_key}-p2",
                                "stem": f"02_{unit_key}-p2",
                                "title": f"{unit_info['title']} Part 2",
                                "blocks": blocks[mid:],
                                "objectives": objs,
                            },
                        ],
                    },
                    {
                        "key": f"{unit_key}-rev",
                        "stem": f"03_{unit_key}-rev",
                        "title": f"{unit_info['title']} Quick Revision",
                        "mode": "revision",
                        "sources": [f"unit:{unit_key}"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    planned = audio_project.plan_tracks(demo, spec)
    assert planned["category_order"] == [f"{unit_key}-p1", f"{unit_key}-p2", f"{unit_key}-rev"]
    assert planned["series_stems"] == {
        f"{unit_key}-study": [f"audio/01_{unit_key}-p1", f"audio/02_{unit_key}-p2"]
    }

    p1_stem, p2_stem, rev_stem = f"01_{unit_key}-p1", f"02_{unit_key}-p2", f"03_{unit_key}-rev"
    for stem in (p1_stem, p2_stem, rev_stem):
        outlined = outline.audio(demo, stem)
        assert outlined["rules"] == 2
        _fill_outline(demo, stem)
        assert audio_project.check(demo, stem)["errors"] == []

    # Deferring a Study objective is a hard error; terminal or revision predict pauses are rejected.
    p1_path = demo / f"audio/categories/{p1_stem}.json"
    p1_data = json.loads(p1_path.read_text(encoding="utf-8"))
    obj_ch_idx, obj_cover = next(
        (ci, c)
        for ci, ch in enumerate(p1_data["chapters"])
        for c in ch["covers"]
        if c["locator"]["kind"] == "objective"
    )
    bad_p1 = json.loads(json.dumps(p1_data))
    bad_p1["chapters"][obj_ch_idx]["covers"] = [
        c for c in bad_p1["chapters"][obj_ch_idx]["covers"] if c != obj_cover
    ]
    bad_p1["left_to_page"] = [{**obj_cover, "reason": "Leaving objective on the page instead."}]
    p1_path.write_text(json.dumps(bad_p1), encoding="utf-8")
    assert any(
        e.startswith("coverage.objective_deferred")
        for e in audio_project.check(demo, p1_stem)["errors"]
    )
    p1_path.write_text(json.dumps(p1_data), encoding="utf-8")

    # Terminal predict pause is rejected by schema; predict pause in revision is rejected by check.
    bad_predict = json.loads(json.dumps(p1_data))
    bad_predict["chapters"][0]["pauses"] = [{"after": 2, "seconds": 3.0, "kind": "predict"}]
    with pytest.raises(ValueError, match="predict pause"):
        audio_project.CategoryScript.model_validate(bad_predict)

    rev_path = demo / f"audio/categories/{rev_stem}.json"
    rev_data = json.loads(rev_path.read_text(encoding="utf-8"))
    rev_bad = json.loads(json.dumps(rev_data))
    rev_bad["chapters"][0]["pauses"] = [{"after": 1, "seconds": 2.5, "kind": "predict"}]
    rev_path.write_text(json.dumps(rev_bad), encoding="utf-8")
    assert any(
        e.startswith("pause.revision_predict")
        for e in audio_project.check(demo, rev_stem)["errors"]
    )
    rev_path.write_text(json.dumps(rev_data), encoding="utf-8")

    # Publish Part 1 only -> series is incomplete and a single-part task is blocked!
    review = demo / "audio/.build/review.md"
    review.parent.mkdir(parents=True, exist_ok=True)
    review.write_text("Reviewed.\n", encoding="utf-8")
    synthesize(demo, p1_stem)
    audio_project.publish(demo, p1_stem, review)
    listening.listen_audio(demo, p1_stem)

    inv_partial = discover(demo, load_state(demo), read_content(demo))
    series_entry = next(s for s in inv_partial.structure if s.get("series") == f"{unit_key}-study")
    assert series_entry["complete"] is False
    assert f"audio/{unit_key}-p2" in series_entry["incomplete_parts"]

    owner = "codex:series-test"
    tasks.begin(demo, None, owner=owner, media=(f"audio/{p1_stem}",))
    with pytest.raises(CampusError, match="incomplete series"):
        tasks.finish(demo, owner=owner)
    tasks.pause(demo, "Need full series.", owner=owner)

    # Publish Part 2 and Study-unit Revision -> full series + dual mode pass cleanly.
    for stem in (p2_stem, rev_stem):
        synthesize(demo, stem)
        audio_project.publish(demo, stem, review)
        listening.listen_audio(demo, stem)

    inv_full = discover(demo, load_state(demo), read_content(demo))
    assert inv_full.invalid == [] and inv_full.pending == []
    series_full = next(s for s in inv_full.structure if s.get("series") == f"{unit_key}-study")
    assert series_full["complete"] is True

    tasks.begin(
        demo, None, owner=owner, media=(f"audio/{p1_stem}", f"audio/{p2_stem}", f"audio/{rev_stem}")
    )
    assert tasks.finish(demo, owner=owner)["ready"] is True

    # Republish Part 1 only -> Part 2 & Revision remain unchanged and valid.
    before_manifest = json.loads((demo / "audio/manifest.json").read_text(encoding="utf-8"))
    audio_project.publish(demo, p1_stem, review)
    after_manifest = json.loads((demo / "audio/manifest.json").read_text(encoding="utf-8"))
    assert (
        after_manifest["categories"][f"{unit_key}-p2"]
        == before_manifest["categories"][f"{unit_key}-p2"]
    )
    assert (
        after_manifest["categories"][f"{unit_key}-rev"]
        == before_manifest["categories"][f"{unit_key}-rev"]
    )

    # Reorder via plan -> unified order across M3U, preview_index, playlist_zip, and hosted export!
    reordered = tmp_path / "audio-reorder.json"
    reordered.write_text(
        json.dumps(
            {
                "replace": True,
                "tracks": [
                    {
                        "key": f"{unit_key}-rev",
                        "stem": rev_stem,
                        "title": f"{unit_info['title']} Quick Revision",
                        "mode": "revision",
                        "sources": [f"unit:{unit_key}"],
                    },
                    {
                        "mode": "study",
                        "sources": [f"unit:{unit_key}"],
                        "series_key": f"{unit_key}-study",
                        "parts": [
                            {
                                "key": f"{unit_key}-p1",
                                "stem": p1_stem,
                                "title": f"{unit_info['title']} Part 1",
                                "blocks": blocks,
                                "objectives": objs,
                            }
                        ],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    audio_project.plan_tracks(demo, reordered)
    expected_order = [rev_stem, p1_stem]
    m3u_stems = [
        line.removeprefix("tracks/").removesuffix(".m4a")
        for line in (demo / "audio/playlist.m3u").read_text(encoding="utf-8").splitlines()[1:]
    ]
    assert m3u_stems == expected_order
    assert [t["stem"] for t in preview_index(demo)["tracks"]] == expected_order
    _, zip_bytes = playlist_zip(demo)
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        zip_m3u = [
            line.removesuffix(".m4a")
            for line in zf.read("playlist.m3u").decode().splitlines()
            if line.endswith(".m4a")
        ]
        zip_names = set(zf.namelist())
    from tum_mcp.course.media.audio_app import hosted_playlists

    volumes = hosted_playlists(demo, len(zip_bytes) - 1)
    assert len(volumes) == 2
    included = []
    for _, body in volumes:
        assert len(body) < len(zip_bytes)
        with zipfile.ZipFile(io.BytesIO(body)) as volume:
            included.extend(Path(n).stem for n in volume.namelist() if n.endswith(".m4a"))
    assert included == expected_order
    from tum_mcp.course.app import publish_media, publish_site

    with pytest.MonkeyPatch.context() as override:
        override.setattr(publish_site, "FILE_BUDGET", len(zip_bytes) - 1)
        split = publish_media.media_files(demo)
    assert json.loads(split["audio/index.json"])["volumes"] == 2
    assert "audio/playlist.zip" not in split
    for i, (_, payload) in enumerate(volumes, 1):
        path = f"audio/playlist-{i}.zip"
        assert publish_media.MEDIA.fullmatch(path) and split[path] == payload
    with pytest.raises(CampusError, match="Split the track"):
        hosted_playlists(demo, 1)
    assert zip_m3u == expected_order
    assert f"{p2_stem}.m4a" not in zip_names
    exported = export_site(demo)
    exported_index = json.loads(exported["audio/index.json"])
    assert [t["stem"] for t in exported_index["tracks"]] == expected_order
    assert f"audio/tracks/{p2_stem}.m4a" not in exported
    # Retired part 2 is marked removed in plan without deleting its previously published track file.
    inv_resized = discover(demo, load_state(demo), read_content(demo))
    assert any(
        p == {"item": f"audio/{unit_key}-p2", "reason": "removed"} for p in inv_resized.pending
    )
    assert (demo / f"audio/tracks/{p2_stem}.m4a").is_file()
    # Retired part 2 cannot silently reactivate through check or publish.
    assert any(e.startswith("plan.removed") for e in audio_project.check(demo, p2_stem)["errors"])


def test_collision_and_staged_publish_failure_preserve_prior_publication(
    demo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.media import video_runtime

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=1.0))
    script(demo)
    synthesize(demo)
    review = demo / "audio/.build/review.md"
    review.parent.mkdir(parents=True, exist_ok=True)
    review.write_text("Checked.\n", encoding="utf-8")
    audio_project.publish(demo, "01_structures", review)

    tracked = [
        demo / "audio/tracks/01_structures.m4a",
        demo / "audio/scripts/01_structures.txt",
        demo / "audio/chapters/01_structures.json",
        demo / "audio/.build/01_structures/validation.json",
        demo / "audio/.build/01_structures/timeline.json",
        demo / "audio/manifest.json",
        demo / "audio/plan.json",
        demo / "audio/playlist.m3u",
    ]
    snapshot = {p: p.read_bytes() for p in tracked}

    # 1. Duplicate stem under a different key is rejected before touching any files.
    script(demo, key="different-key", stem="01_structures")
    with pytest.raises(CampusError, match="already published|plan.conflict|Fix the category"):
        audio_project.publish(demo, "01_structures", review)
    assert {p: p.read_bytes() for p in tracked} == snapshot

    # 2. Mid-commit OSError on LIVE audio/manifest.json (after earlier live files already mutated)
    # restores BOTH installed files and .build evidence byte-for-byte with no leaked temp files.
    script(demo, key="structures", stem="01_structures", title="Structures Revised")
    real_replace = os.replace
    live_manifest = (demo / "audio/manifest.json").resolve()
    live_script = demo / "audio/scripts/01_structures.txt"
    live_mutated_before_fail = False
    failed_once = False

    def failing_replace(src: object, dst: object) -> None:
        nonlocal live_mutated_before_fail, failed_once
        src_path = Path(str(src))
        dst_path = Path(str(dst)).resolve()
        if not failed_once and dst_path == live_manifest and ".tmp-" in src_path.name:
            live_mutated_before_fail = live_script.read_bytes() != snapshot[live_script]
            failed_once = True
            raise OSError("Simulated mid-publish disk failure")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="Simulated mid-publish disk failure"):
        audio_project.publish(demo, "01_structures", review)
    monkeypatch.setattr(os, "replace", real_replace)
    assert failed_once and live_mutated_before_fail
    assert {p: p.read_bytes() for p in tracked} == snapshot
    assert not list((demo / "audio").rglob("*.tmp-*"))
    assert not list((demo / "audio/.build/01_structures").glob(".backup-*"))


def test_immutable_v1_receipt_and_listening_evidence_survive_v2_upgrade(
    media_audio: Path,
) -> None:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media import listening
    from tum_mcp.course.media.audio import V1_RECEIPT_FIELDS
    from tum_mcp.course.media.audio_app import playlist_zip, preview_index
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.media.video_content import canonical, sha256
    from tum_mcp.course.project.store import load_state

    # Strip every v2 field from manifest.json to produce a genuine pre-change v1 fixture.
    raw_manifest = json.loads((media_audio / "audio/manifest.json").read_bytes())
    v1_receipt = {
        k: v for k, v in raw_manifest["categories"]["graphs"].items() if k in V1_RECEIPT_FIELDS
    }
    raw_manifest["categories"]["graphs"] = v1_receipt
    (media_audio / "audio/manifest.json").write_text(json.dumps(raw_manifest), encoding="utf-8")
    expected_pub_sha = sha256(canonical(v1_receipt))

    # Write a pre-change method_version=2 listening report & receipt bound to expected_pub_sha.
    report_rel = ".tum-mcp/media-review/audio-graphs-listening.json"
    report_path = media_audio / report_rel
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_bytes = (
        json.dumps(
            {
                "item": "audio/graphs",
                "artifact_sha256": v1_receipt["track"]["sha256"],
                "duration": v1_receipt["duration"],
                "method_version": 2,
                "flags": [],
                "sentence_flags": {},
                "track_flags": [],
            }
        )
        + "\n"
    ).encode()
    report_path.write_bytes(report_bytes)
    receipt_path = media_audio / ".tum-mcp/media-review/audio-graphs-listening.receipt.json"
    receipt_path.write_text(
        json.dumps(
            {
                "evidence": {
                    "kind": "listening",
                    "path": report_rel,
                    "sha256": sha256(report_bytes),
                    "artifact_sha256": v1_receipt["track"]["sha256"],
                    "intervals": [{"start": 0, "end": v1_receipt["duration"]}],
                },
                "publication_sha256": expected_pub_sha,
                "dispositions": {},
            }
        ),
        encoding="utf-8",
    )

    inv = discover(media_audio, load_state(media_audio), read_content(media_audio))
    assert inv.invalid == [] and len(inv.items) == 1
    item = inv.items[0]
    assert item.publication_sha256 == expected_pub_sha
    assert listening.verify_listening(media_audio, item)
    assert len(preview_index(media_audio)["tracks"]) == 1
    _, zip_data = playlist_zip(media_audio)
    assert zip_data


def test_pause_only_edit_reuses_tts_chunks_and_invalidates_listening(
    demo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media import listening, outline, video_runtime
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.store import load_state

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=3.2))
    monkeypatch.setattr(listening, "_recognize", _perfect_recognize)

    unit_key = audio_project.sources(demo)["study"][0]["unit"]
    stem = f"01_{unit_key}"
    outline.audio(demo, stem, [f"unit:{unit_key}"], mode="study")
    data = _fill_outline(
        demo,
        stem,
        sentences=[
            "The key equation connects speed, distance, and time.",
            "Double the speed and the travel time drops in half.",
        ],
    )
    synthesize(demo, stem)
    review = demo / "audio/.build/review.md"
    review.parent.mkdir(parents=True, exist_ok=True)
    review.write_text("Reviewed.\n", encoding="utf-8")
    audio_project.publish(demo, stem, review)
    listening.listen_audio(demo, stem)

    inv1 = discover(demo, load_state(demo), read_content(demo))
    assert listening.verify_listening(demo, inv1.items[0])
    pub_sha_1 = inv1.items[0].publication_sha256

    # Add an explicit 1.4s pause without editing a single spoken word -> chunks 100% reused!
    data["chapters"][0]["pauses"] = [{"after": 1, "seconds": 1.4, "kind": "equation"}]
    (demo / f"audio/categories/{stem}.json").write_text(
        json.dumps(data, indent=2), encoding="utf-8"
    )
    chunks_after = audio_project.narration(demo, stem)
    assert all(chunk["present"] for chunk in chunks_after)

    audio_project.publish(demo, stem, review)
    timeline = json.loads((demo / f"audio/.build/{stem}/timeline.json").read_text(encoding="utf-8"))
    s1, s2 = timeline["sentences"][0], timeline["sentences"][1]
    # Explicit 1.4s pause REPLACES default 0.35s SENTENCE_GAP (never stacks to 1.75s).
    assert round(s2["start"] - s1["end"], 4) == 1.4
    assert s1["pause_after"] == {"seconds": 1.4, "kind": "equation"}

    inv2 = discover(demo, load_state(demo), read_content(demo))
    assert inv2.items[0].publication_sha256 != pub_sha_1
    with pytest.raises(CampusError, match="Published narration receipt changed"):
        listening.verify_listening(demo, inv2.items[0])


def test_outline_namespaces_matching_concept_and_pattern_chapter_keys(demo: Path) -> None:
    from tum_mcp.course.content.exam_data import read_exam
    from tum_mcp.course.content.store import write_document
    from tum_mcp.course.media import outline

    # Rename the first Exam pattern to share the exact key of an Exam concept (as in FAI Decisions).
    exam = read_exam(demo)
    assert exam is not None and exam.patterns and exam.concepts
    shared_key = exam.concepts[0].key
    old_pat_key = exam.patterns[0].key
    raw_exam = json.loads(
        json.dumps(exam.model_dump(mode="json", exclude_none=True)).replace(
            f'"{old_pat_key}"', f'"{shared_key}"'
        )
    )
    write_document(demo, "exam", raw_exam)

    outlined = outline.audio(
        demo,
        "01_shared",
        [f"concept:{shared_key}", f"pattern:{shared_key}"],
        mode="revision",
    )
    assert outlined["chapters"] == 2
    created = json.loads((demo / "audio/categories/01_shared.json").read_text(encoding="utf-8"))
    assert [c["key"] for c in created["chapters"]] == [
        f"concept-{shared_key}",
        f"pattern-{shared_key}",
    ]


def test_stale_plan_rejects_appended_reordered_and_changed_sources(
    demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.content.exam_data import read_exam
    from tum_mcp.course.content.store import write_document
    from tum_mcp.course.media import listening, outline, video_runtime
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.store import load_state

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=2.0))
    monkeypatch.setattr(listening, "_recognize", _perfect_recognize)

    # Spoiler check: Study sources must never expose practice question previews.
    unit_info = audio_project.sources(demo)["study"][0]
    assert all(loc["kind"] != "question" for loc in unit_info["locators"])

    unit_key = unit_info["unit"]
    blocks = [loc["ref"] for loc in unit_info["locators"] if loc["kind"] == "block"]
    objs = [loc["ref"] for loc in unit_info["locators"] if loc["kind"] == "objective"]
    mid = len(blocks) // 2
    pattern_key = audio_project.sources(demo)["exam"]["patterns"][0]["unit"]

    spec = tmp_path / "c1-plan.json"
    spec.write_text(
        json.dumps(
            {
                "tracks": [
                    {
                        "mode": "study",
                        "sources": [f"unit:{unit_key}"],
                        "series_key": f"{unit_key}-s",
                        "parts": [
                            {
                                "key": f"{unit_key}-p1",
                                "stem": f"01_{unit_key}-p1",
                                "title": "Part 1",
                                "blocks": blocks[:mid],
                                "objectives": objs,
                            },
                            {
                                "key": f"{unit_key}-p2",
                                "stem": f"02_{unit_key}-p2",
                                "title": "Part 2",
                                "blocks": blocks[mid:],
                                "objectives": objs,
                            },
                        ],
                    },
                    {
                        "key": "pat-rev",
                        "stem": "03_pat-rev",
                        "title": "Pattern Rev",
                        "mode": "revision",
                        "sources": [f"pattern:{pattern_key}"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    audio_project.plan_tracks(demo, spec)
    for stem in (f"01_{unit_key}-p1", f"02_{unit_key}-p2", "03_pat-rev"):
        outline.audio(demo, stem)
        _fill_outline(demo, stem)
        assert audio_project.check(demo, stem)["errors"] == []

    # C1a: Claiming a non-objective block assigned to Part 2 inside Part 1 is rejected.
    p1_path = demo / f"audio/categories/01_{unit_key}-p1.json"
    p2_path = demo / f"audio/categories/02_{unit_key}-p2.json"
    p1_orig = json.loads(p1_path.read_text(encoding="utf-8"))
    p2_orig = json.loads(p2_path.read_text(encoding="utf-8"))
    p2_block_cover = next(
        c for c in p2_orig["chapters"][0]["covers"] if c["locator"]["kind"] == "block"
    )
    bad_claim = json.loads(json.dumps(p1_orig))
    bad_claim["chapters"][0]["covers"].append(p2_block_cover)
    p1_path.write_text(json.dumps(bad_claim), encoding="utf-8")
    assert any(
        e.startswith("coverage.outside_part")
        for e in audio_project.check(demo, f"01_{unit_key}-p1")["errors"]
    )
    p1_path.write_text(json.dumps(p1_orig), encoding="utf-8")

    # Publish all three tracks so inventory sees them current.
    review = demo / "audio/.build/candidate-review.md"
    review.parent.mkdir(parents=True, exist_ok=True)
    review.write_text("Reviewed.\n", encoding="utf-8")
    for stem in (f"01_{unit_key}-p1", f"02_{unit_key}-p2", "03_pat-rev"):
        synthesize(demo, stem)
        audio_project.publish(demo, stem, review)

    unit_file = demo / f"app/study/units/{unit_key}.json"
    orig_unit_bytes = unit_file.read_bytes()

    # C1b: Append a new block -> check AND inventory reject the stale plan immediately!
    target_unit = json.loads(orig_unit_bytes)
    new_block = json.loads(json.dumps(target_unit["blocks"][0]))
    new_block["key"] = "appended-extra-block"
    if "paragraphs" in new_block:
        new_block["paragraphs"] = ["Brand new critical rule added after planning."]
    target_unit["blocks"].append(new_block)
    unit_file.write_text(json.dumps(target_unit), encoding="utf-8")
    errs_block = audio_project.check(demo, f"01_{unit_key}-p1")["errors"]
    assert any(e.startswith("plan.stale") for e in errs_block)
    assert any(e.startswith("plan.incomplete_series") for e in errs_block)
    inv_stale = discover(demo, load_state(demo), read_content(demo))
    assert any(
        p == {"item": f"audio/{unit_key}-p1", "reason": "changed"} for p in inv_stale.pending
    )

    # C1c: Append a new objective (+ matching practice question) -> rejected as stale & incomplete!
    target_unit = json.loads(orig_unit_bytes)
    target_unit["objectives"].append({"key": "new-obj", "text": "Explain the appended rule."})
    new_q = json.loads(json.dumps(target_unit["questions"][0]))
    new_q["key"] = "q-new-obj"
    new_q["objective"] = "new-obj"
    target_unit["questions"].append(new_q)
    unit_file.write_text(json.dumps(target_unit), encoding="utf-8")
    errs_obj = audio_project.check(demo, f"01_{unit_key}-p1")["errors"]
    assert any(e.startswith("plan.stale") for e in errs_obj)
    assert any(e.startswith("plan.incomplete_series") for e in errs_obj)

    # C1d: Reorder blocks -> rejected as stale & cover.changed!
    target_unit = json.loads(orig_unit_bytes)
    target_unit["blocks"][0], target_unit["blocks"][1] = (
        target_unit["blocks"][1],
        target_unit["blocks"][0],
    )
    unit_file.write_text(json.dumps(target_unit), encoding="utf-8")
    errs_reorder = audio_project.check(demo, f"01_{unit_key}-p1")["errors"]
    assert any(e.startswith("plan.stale") for e in errs_reorder)
    assert any(e.startswith("cover.changed") for e in errs_reorder)
    unit_file.write_bytes(orig_unit_bytes)

    # C1e: Appended Exam workflow case -> rejected on standalone planned Exam pattern!
    exam = read_exam(demo)
    assert exam is not None
    raw_exam = exam.model_dump(mode="json", exclude_none=True)
    pat = next(p for p in raw_exam["patterns"] if p["key"] == pattern_key)
    step_idx = next((i for i, st in enumerate(pat["workflow"]) if st.get("cases")), 0)
    had_cases = bool(pat["workflow"][step_idx].get("cases"))
    added_cases = (
        [{"when": "Edge case added later", "then": "Apply the extra boundary check."}]
        if had_cases
        else [
            {"when": "Edge case A added later", "then": "Apply the extra boundary check."},
            {"when": "Edge case B added later", "then": "Fallback to the standard path."},
        ]
    )
    pat["workflow"][step_idx].setdefault("cases", []).extend(added_cases)
    n_cases = len(pat["workflow"][step_idx]["cases"])
    for ex in pat.get("examples", ()):
        if len(ex.get("steps", ())) > step_idx:
            step = ex["steps"][step_idx]
            step.pop("check", None)
            step.setdefault("case", 1)
            fb = list(step.get("case_feedback") or [])
            while len(fb) < n_cases:
                fb.append("Matches the added boundary condition.")
            step["case_feedback"] = fb
    if pat.get("examples"):
        extra_ex = json.loads(json.dumps(pat["examples"][0]))
        extra_ex["steps"][step_idx]["case"] = n_cases
        pat["examples"].append(extra_ex)
    if pat.get("drill"):
        for d in pat["drill"]:
            d.setdefault("cases", []).append({"step": step_idx + 1, "case": 1})
            for g in d.get("guide", ()):
                if g.get("step") == step_idx + 1:
                    g.pop("check", None)
                    g.setdefault("case", 1)
                    fb = list(g.get("case_feedback") or [])
                    while len(fb) < n_cases:
                        fb.append("Matches the added boundary condition.")
                    g["case_feedback"] = fb
        extra_d = json.loads(json.dumps(pat["drill"][0]))
        extra_d["key"] = "d-added-case"
        extra_d["cases"] = [{"step": step_idx + 1, "case": n_cases}]
        for g in extra_d.get("guide", ()):
            if g.get("step") == step_idx + 1:
                g["case"] = n_cases
        pat["drill"].append(extra_d)
    write_document(demo, "exam", raw_exam)
    errs_case = audio_project.check(demo, "03_pat-rev")["errors"]
    assert any(e.startswith("plan.stale") for e in errs_case)
    assert any(e.startswith("plan.stale_assignment") for e in errs_case)
    assert any(e.startswith("coverage.missing") for e in errs_case)


def test_tampered_timeline_blocked_by_inventory_listening_and_app(
    demo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media import listening, outline, video_runtime
    from tum_mcp.course.media.audio_app import preview_index
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.workflow import tasks

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=2.0))
    monkeypatch.setattr(listening, "_recognize", _perfect_recognize)

    unit_key = audio_project.sources(demo)["study"][0]["unit"]
    stem = f"01_{unit_key}"
    outline.audio(demo, stem, [f"unit:{unit_key}"], mode="study")
    data = _fill_outline(
        demo,
        stem,
        sentences=[
            "The latency bound equals twenty milliseconds.",
            "Double the period and utilization drops in half.",
        ],
    )
    data["chapters"][0]["pauses"] = [{"after": 1, "seconds": 1.4, "kind": "equation"}]
    (demo / f"audio/categories/{stem}.json").write_text(
        json.dumps(data, indent=2), encoding="utf-8"
    )
    synthesize(demo, stem)
    review = demo / f"audio/.build/{stem}/candidate-review.md"
    review.parent.mkdir(parents=True, exist_ok=True)
    review.write_text("Checked.\n", encoding="utf-8")
    audio_project.publish(demo, stem, review)
    listening.listen_audio(demo, stem)

    timeline_path = demo / f"audio/.build/{stem}/timeline.json"
    orig_bytes = timeline_path.read_bytes()
    orig_doc = json.loads(orig_bytes)

    # Try all 3 C2 tamperings while preserving the exact `total` duration:
    # 1) delete one sentence, 2) alter a number, 3) remove planned pause_after.
    tamperings = []
    t_del = json.loads(orig_bytes)
    t_del["sentences"] = [t_del["sentences"][0]]
    tamperings.append(t_del)

    t_num = json.loads(orig_bytes)
    t_num["sentences"][0]["text"] = "The latency bound equals ninety milliseconds."
    tamperings.append(t_num)

    t_pause = json.loads(orig_bytes)
    t_pause["sentences"][0].pop("pause_after", None)
    tamperings.append(t_pause)

    for variant in tamperings:
        assert variant["total"] == orig_doc["total"]
        timeline_path.write_text(json.dumps(variant, indent=2) + "\n", encoding="utf-8")
        inv = discover(demo, load_state(demo), read_content(demo))
        assert inv.invalid and inv.items == []
        with pytest.raises(
            CampusError, match="timeline.json|Timeline|does not match|bytes changed"
        ):
            listening.listen_audio(demo, stem)
        assert preview_index(demo)["tracks"][0]["sentences"] == []
        problems = tasks.media_problems(demo, (f"audio/{stem}",))
        assert problems

    # Restoring the genuine timeline bytes restores clean verification.
    timeline_path.write_bytes(orig_bytes)
    assert discover(demo, load_state(demo), read_content(demo)).invalid == []
    assert len(preview_index(demo)["tracks"][0]["sentences"]) == len(orig_doc["sentences"])


def test_incremental_plan_order_partial_overlap_voice_and_review_path(
    demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.media import outline, video_runtime

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=6.0))

    # Add a second voice profile to verify M6 planned voice selection & enforcement.
    voice_path = demo / "audio/voice.json"
    voices = json.loads(voice_path.read_text(encoding="utf-8"))
    voices["profiles"]["alt_voice"] = {
        "provider": "kokoro",
        "route": "local",
        "voice": "am_michael",
        "language": "en-us",
    }
    voice_path.write_text(json.dumps(voices, indent=2), encoding="utf-8")

    found = audio_project.sources(demo)
    c1, c2 = found["exam"]["concepts"][0]["unit"], found["exam"]["concepts"][1]["unit"]
    pat = found["exam"]["patterns"][0]["unit"]
    unit_key = found["study"][0]["unit"]

    # M4: Plan [A, B], then refresh A and add C -> order MUST stay [A, B, C] (never [B, A, C]).
    plan1 = tmp_path / "p1.json"
    plan1.write_text(
        json.dumps(
            {
                "tracks": [
                    {
                        "key": "track-a",
                        "stem": "01_track-a",
                        "title": "Family AB",
                        "mode": "revision",
                        "voice": "alt_voice",
                        "sources": [f"concept:{c1}", f"concept:{c2}"],
                    },
                    {
                        "key": "track-b",
                        "stem": "02_track-b",
                        "title": "Study Unit",
                        "mode": "study",
                        "sources": [f"unit:{unit_key}"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    r1 = audio_project.plan_tracks(demo, plan1)
    assert r1["category_order"] == ["track-a", "track-b"]

    # M5: Replanning only concept c1 from existing family [c1, c2] without replace=True MUST fail.
    partial = tmp_path / "partial.json"
    partial.write_text(
        json.dumps(
            {
                "tracks": [
                    {
                        "key": "only-c1",
                        "stem": "03_only-c1",
                        "title": "Only C1",
                        "mode": "revision",
                        "sources": [f"concept:{c1}"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(CampusError, match="silently drop"):
        audio_project.plan_tracks(demo, partial)

    # M4 continued: refresh track-a in place AND add track-c -> [track-a, track-b, track-c].
    plan2 = tmp_path / "p2.json"
    plan2.write_text(
        json.dumps(
            {
                "tracks": [
                    {
                        "key": "track-a",
                        "stem": "01_track-a",
                        "title": "Family AB Refreshed",
                        "mode": "revision",
                        "voice": "alt_voice",
                        "sources": [f"concept:{c1}", f"concept:{c2}"],
                    },
                    {
                        "key": "track-c",
                        "stem": "03_track-c",
                        "title": "Pattern Track",
                        "mode": "revision",
                        "sources": [f"pattern:{pat}"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    r2 = audio_project.plan_tracks(demo, plan2)
    assert r2["category_order"] == ["track-a", "track-b", "track-c"]

    # M6: outline honors planned voice 'alt_voice', and check rejects voice or title drift.
    outline.audio(demo, "01_track-a")
    draft_path = demo / "audio/categories/01_track-a.json"
    draft = _fill_outline(demo, "01_track-a")
    assert draft["voice"] == "alt_voice"
    assert audio_project.check(demo, "01_track-a")["errors"] == []

    drifted = {**draft, "voice": "narrator", "title": "Wrong Title"}
    draft_path.write_text(json.dumps(drifted), encoding="utf-8")
    drift_errors = audio_project.check(demo, "01_track-a")["errors"]
    assert any(e.startswith("plan.voice_mismatch") for e in drift_errors)
    assert any(e.startswith("plan.title_mismatch") for e in drift_errors)
    draft_path.write_text(json.dumps(draft), encoding="utf-8")

    # M7: passing the live committed teaching-review.md path is rejected before touching files.
    synthesize(demo, "01_track-a")
    live_review = demo / "audio/.build/01_track-a/teaching-review.md"
    live_review.parent.mkdir(parents=True, exist_ok=True)
    live_review.write_text("Should not pass live path.\n", encoding="utf-8")
    with pytest.raises(CampusError, match="candidate-review.md"):
        audio_project.publish(demo, "01_track-a", live_review)


@browser_only
def test_dual_mode_series_browser_shelves_navigation_concepts_and_retired_exclusion(
    chromium, demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    from playwright.sync_api import expect
    from study_publish_fixture import serve_export

    from tum_mcp.course.app.publish_site import export_site
    from tum_mcp.course.media import outline, video_runtime

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=1.0))

    unit_info = audio_project.sources(demo)["study"][0]
    unit_key = unit_info["unit"]
    blocks = [loc["ref"] for loc in unit_info["locators"] if loc["kind"] == "block"]
    objs = [loc["ref"] for loc in unit_info["locators"] if loc["kind"] == "objective"]
    mid = len(blocks) // 2
    p1_stem, p2_stem, rev_stem = f"01_{unit_key}-p1", f"02_{unit_key}-p2", f"03_{unit_key}-rev"
    retired_stem = "04_retired-track"

    # First publish a standalone track that we will then retire via plan(replace=True).
    pat_key = audio_project.sources(demo)["exam"]["patterns"][0]["unit"]
    outline.audio(
        demo, retired_stem, [f"pattern:{pat_key}"], mode="revision", title="Retired Old Track"
    )
    _fill_outline(demo, retired_stem)
    synthesize(demo, retired_stem)
    review = demo / "audio/.build/candidate-review.md"
    review.parent.mkdir(parents=True, exist_ok=True)
    review.write_text("Reviewed.\n", encoding="utf-8")
    audio_project.publish(demo, retired_stem, review)

    # Plan a 2-part Study series + Study-unit Quick Revision, retiring `retired_stem`.
    spec = tmp_path / "browser-plan.json"
    spec.write_text(
        json.dumps(
            {
                "replace": True,
                "tracks": [
                    {
                        "mode": "study",
                        "sources": [f"unit:{unit_key}"],
                        "series_key": f"{unit_key}-study",
                        "parts": [
                            {
                                "key": f"{unit_key}-p1",
                                "stem": p1_stem,
                                "title": f"{unit_info['title']} Part 1",
                                "blocks": blocks[:mid],
                                "objectives": objs,
                            },
                            {
                                "key": f"{unit_key}-p2",
                                "stem": p2_stem,
                                "title": f"{unit_info['title']} Part 2",
                                "blocks": blocks[mid:],
                                "objectives": objs,
                            },
                        ],
                    },
                    {
                        "key": f"{unit_key}-rev",
                        "stem": rev_stem,
                        "title": f"{unit_info['title']} Quick Revision",
                        "mode": "revision",
                        "sources": [f"unit:{unit_key}"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    audio_project.plan_tracks(demo, spec)
    for stem in (p1_stem, p2_stem, rev_stem):
        outline.audio(demo, stem)
        extra = (
            {
                "concepts": [
                    {
                        "term": "Marginalization",
                        "meaning": "Summing out variables you do not need.",
                    },
                    {
                        "term": "Normalization",
                        "meaning": "Scaling entries so probabilities sum to one.",
                    },
                ]
            }
            if stem == p1_stem
            else {}
        )
        _fill_outline(demo, stem, **extra)
        synthesize(demo, stem)
        audio_project.publish(demo, stem, review)

    site = export_site(demo)
    assert f"audio/tracks/{retired_stem}.m4a" not in site
    with serve_export(site, tmp_path / "pages") as hosted:
        context = chromium.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(hosted + "/#audio")

        # Dual-mode playlist tabs render cleanly as buttons (no browser URL tooltip) and retired
        # track is completely absent.
        pl_tabs = page.get_by_role("tablist", name="Audio playlists")
        expect(pl_tabs.get_by_role("tab", name="Lessons 2")).to_have_attribute(
            "aria-selected", "true"
        )
        expect(pl_tabs.get_by_role("tab", name="Exam 1")).to_have_attribute(
            "aria-selected", "false"
        )
        expect(page.locator("body")).not_to_contain_text("Retired Old Track")
        p1_row = page.locator(f'[data-audio-row="{p1_stem}"]')
        p1_row.wait_for()
        expect(p1_row).to_contain_text("Part 1/2")
        expect(page.locator(f'[data-audio-row="{p2_stem}"]')).to_contain_text("Part 2/2")

        # Track navigation is available before the first press of Play.
        player = page.locator(".audio-player")
        player.get_by_role("button", name="Next track").click()
        expect(player.get_by_role("button", name="Next track")).to_be_disabled()
        player.get_by_role("button", name="Previous track").click()
        # Keep the first lesson loaded while browsing another playlist.
        page.locator(".audio-player [role=slider]").press("ArrowRight")
        expect(page.locator(".audio-player [role=slider]")).to_have_attribute("aria-valuenow", "5")
        # Switching to Exam playlist via ?type=exam preserves audio workspace routing.
        pl_tabs.get_by_role("tab", name="Exam 1").click()
        expect(pl_tabs.get_by_role("tab", name="Exam 1")).to_have_attribute("aria-selected", "true")
        expect(page.locator(f'[data-audio-row="{rev_stem}"]')).to_be_visible()
        page.locator(".audio-view-switch").click()
        expect(page.locator(".audio-detail")).to_have_attribute("data-audio-track", p1_stem)
        page.get_by_role("button", name="Back to playlist").click()
        expect(pl_tabs.get_by_role("tab", name="Exam 1")).to_have_attribute("aria-selected", "true")
        # Icon-only download stays clean with accessible label and no visible text clutter.
        expect(page.locator(".audio-download")).to_have_text("")
        expect(page.locator(".audio-download")).to_have_attribute(
            "aria-label", "Download all audio (.zip)"
        )
        pl_tabs.get_by_role("tab", name="Lessons 2").click()
        p1_row.wait_for()

        # Open Part 1: check series nav, split Chapters + Read along, Key ideas tab, 0.75× speed,
        # icon-only download (no redundant Playlist pill), and Next/Previous track navigation.
        p1_row.locator(".audio-row-main").click()
        expect(page.locator(".audio-series [aria-current='page']")).to_have_text("Part 1")
        expect(page.locator(".audio-series .audio-series-part")).to_have_count(2)
        expect(page.locator(".audio-chapters")).to_be_visible()
        expect(page.locator(".audio-transcript")).to_be_visible()
        expect(page.locator(".audio-view-switch")).to_have_attribute(
            "aria-label", "Back to playlist"
        )
        expect(page.locator(".audio-transport .audio-download")).to_have_count(0)
        expect(page.locator(".audio-download")).to_have_text("")
        expect(page.locator(".audio-download")).to_have_attribute("aria-label", "Download audio")
        expect(page.locator(".audio-detail-head > .eyebrow")).not_to_contain_text("Part 1 of 2")
        expect(page.locator(".audio-detail-head > .eyebrow")).not_to_contain_text("Lesson")

        ideas_tab = page.get_by_role("tab", name="Key ideas · 2")
        expect(ideas_tab).to_be_visible()
        ideas_tab.click()
        ideas_pane = page.locator(".audio-pane-ideas")
        expect(ideas_pane).to_contain_text("Marginalization")
        expect(ideas_pane).to_contain_text("Normalization")

        # Speed selector supports slower 0.75× listening and persists playback rate.
        speed_trigger = page.locator(".audio-speed-trigger")
        speed_trigger.click()
        page.get_by_role("menuitemradio", name="0.75×").click()
        expect(speed_trigger).to_have_text("0.75×")

        # Next track button advances to Part 2 and updates route.
        page.locator(".audio-player").get_by_role("button", name="Next track").click()
        expect(page.locator(".audio-series [aria-current='page']")).to_have_text("Part 2")
        page.locator(".audio-player").get_by_role("button", name="Previous track").click()
        expect(page.locator(".audio-series [aria-current='page']")).to_have_text("Part 1")

        # Mobile (390px): Header sits above Player, which sits above Tabs; zero horizontal overflow.
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator(".audio-detail-inner > .audio-transport.is-detail")).to_be_visible()
        header_box = page.locator(".audio-detail-head").bounding_box()
        player_box = page.locator(".audio-transport.is-detail").bounding_box()
        tabs_box = page.locator(".audio-sub-tabs").bounding_box()
        assert header_box and player_box and tabs_box
        assert header_box["y"] < player_box["y"] < tabs_box["y"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.goto(hosted + "/#audio")
        expect(page.locator(".audio-library .audio-transport")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert errors == []
        context.close()


def test_brief_compile_section_outline_spoilers_density_and_tts_cache(
    demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.media import audio_brief, audio_tts, listening, outline, video_runtime

    unit_info = audio_project.sources(demo)["study"][0]
    unit_key = unit_info["unit"]

    # 1. Section-grouped outline creates multiple chapters (not one giant 34-block chapter).
    outlined = outline.audio(demo, f"01_{unit_key}-out", [f"unit:{unit_key}"], mode="study")
    assert outlined["chapters"] >= 2

    # 2. Spoiler-free brief excludes practice questions & Explore and emits walkthrough skeletons.
    b = audio_brief.brief(demo, sources=[f"unit:{unit_key}"], mode="study")
    assert b["mode"] == "study"
    src = b["sources"][0]
    assert "questions" not in src and "explore" not in src
    assert any("practice question" in note for note in src["excluded_from_brief"])
    assert src["blocks"] and src["objectives"]
    walkthrough_blocks = [blk for blk in src["blocks"] if blk["kind"] == "walkthrough"]
    if walkthrough_blocks:
        skel = walkthrough_blocks[0]["walkthrough_skeleton"]
        assert skel["shape"] in {
            "protocol_ladder",
            "scheduling_gantt",
            "search_tree",
            "cache_or_table",
        }
        assert skel["suggested_phases"] and skel["endpoint"]

    # 3. Compact draft compile expands aliases + inline pauses and checks stale source hashes.
    n_blocks = len(src["blocks"])
    n_objs = len(src["objectives"])
    draft_path = tmp_path / "draft.json"
    draft_obj = {
        "stem": f"02_{unit_key}-compiled",
        "mode": "study",
        "title": "Compiled Study Lesson",
        "sources": [f"unit:{unit_key}"],
        "source_hashes": b["source_hashes"],
        "chapters": [
            {
                "key": "intro-and-walk",
                "title": "Introduction and Core Steps",
                "covers": [f"b0..b{n_blocks - 1}", *(f"o{i}" for i in range(1, n_objs + 1))],
                "sentences": [
                    "Reusable components divide a lesson into clear visual building blocks.",
                    {
                        "say": "What happens when you change one shared component definition?",
                        "pause": ["predict", 3.0],
                    },
                    "Every passage referencing that component reflects the same structure.",
                ],
            }
        ],
    }
    if walkthrough_blocks:
        wb = walkthrough_blocks[0]
        w_steps = wb["walkthrough_skeleton"]["step_count"]
        wp = {
            "block": wb["id"],
            "ranges": [
                {"steps": [1, w_steps], "treatment": "explicit", "note": "Teach every step."}
            ],
        }
        if "variant" in wb["walkthrough_skeleton"]:
            v_steps = wb["walkthrough_skeleton"]["variant"]["step_count"]
            wp["ranges"].append(
                {
                    "steps": [1, v_steps],
                    "treatment": "explicit",
                    "run": "variant",
                    "note": "Walk variant steps.",
                }
            )
        draft_obj["chapters"][0]["walkthrough_plan"] = [wp]

    draft_path.write_text(json.dumps(draft_obj, indent=2), encoding="utf-8")
    compiled = audio_brief.compile_draft(demo, draft_path)
    assert compiled["errors"] == []
    assert compiled["diagnostics"]["predict_pauses"] == 1
    assert compiled["diagnostics"]["planned_pause_seconds"] == 3.0

    # Stale source_hash is rejected immediately by compile_draft.
    stale_draft = {**draft_obj, "source_hashes": {f"study/{unit_key}": "0" * 64}}
    stale_path = tmp_path / "stale-draft.json"
    stale_path.write_text(json.dumps(stale_draft), encoding="utf-8")
    with pytest.raises(CampusError, match="missing or stale"):
        audio_brief.compile_draft(demo, stale_path)

    # 4. Experimental pacing.dense_stretch + deterministic speech.possible_spoiler warnings.
    unit_raw = json.loads((demo / f"app/study/units/{unit_key}.json").read_text(encoding="utf-8"))
    q0 = unit_raw["questions"][0]
    # Inject a unique synthetic numeric practice question to test spoiler detection.
    q0["prompt"] = (
        "A factory sensor has defect rate 0.047 and false alarm rate 0.139; find posterior."
    )
    (demo / f"app/study/units/{unit_key}.json").write_text(json.dumps(unit_raw), encoding="utf-8")
    script_path = demo / f"audio/categories/02_{unit_key}-compiled.json"
    compiled_script = json.loads(script_path.read_text(encoding="utf-8"))
    compiled_script["chapters"][0]["pauses"] = []
    compiled_script["chapters"][0]["sentences"] = [
        "Suppose a factory sensor has defect rate zero point zero four seven "
        "and false alarm zero point one three nine.",
        "Step one sets deadline five and preempts task two with remaining work two cycles.",
        "Step two checks deadline four minus arrival one equals three cycles remaining.",
        "Step three compares offset plus three against transit delay six divided by two.",
        "Step four updates cache line dirty bit and evicts victim zero after thirty four cycles.",
        "Step five prunes prefix two four three because task one misses deadline seven.",
        "Step six sums marginal zero point one two plus zero point zero eight to zero point two.",
        "Step seven multiplies alpha five times zero point one two to get zero point six.",
        "Step eight verifies final latency zero across every scheduled task.",
    ]
    script_path.write_text(json.dumps(compiled_script), encoding="utf-8")
    warn_report = audio_project.check(demo, f"02_{unit_key}-compiled")
    assert any(w.startswith("speech.possible_spoiler") for w in warn_report["warnings"])
    assert any(w.startswith("pacing.dense_stretch") for w in warn_report["warnings"])
    outline.audio(demo, "03_before", [f"unit:{unit_key}"])
    _fill_outline(demo, "03_before", sentences=compiled_script["chapters"][0]["sentences"][:1])
    warnings = audio_project.check(demo, "03_before")["warnings"]
    assert any(w.startswith("speech.possible_spoiler") for w in warnings)

    # 5. Built-in synthesize amortizes one worker across stems and reuses text-keyed chunk cache.
    worker_calls: list[dict] = []

    def fake_worker(_py: Path, job: dict) -> dict:
        worker_calls.append(job)
        for item in job["items"]:
            dst = Path(item["cache_path"])
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SPEECH, dst)
        return {
            "ok": True,
            "synthesized": len(job["items"]),
            "model_load_seconds": 0.1,
            "synthesis_seconds": 0.2,
        }

    fake_model = tmp_path / "kokoro.onnx"
    fake_voices = tmp_path / "voices.bin"
    fake_model.write_bytes(b"m")
    fake_voices.write_bytes(b"v")
    monkeypatch.setattr(
        audio_tts, "_resolve_kokoro_assets", lambda _p: (fake_model, fake_voices, None)
    )
    monkeypatch.setattr(audio_tts, "_find_kokoro_python", lambda: tmp_path / "python")
    monkeypatch.setattr(audio_tts, "_run_kokoro_worker", fake_worker)

    stem_a = f"02_{unit_key}-compiled"
    res1 = audio_tts.synthesize(demo, [stem_a])
    assert len(worker_calls) == 1
    assert res1["stems"][0]["synthesized"] == 9
    assert res1["stems"][0]["reused_exact"] == 0

    # Insert a new sentence at position 1 -> shifts indices of all 9 existing sentences,
    # yet ALL 9 unchanged sentences come 100% from .chunk-cache/ and only 1 synthesizes!
    compiled_script["chapters"][0]["sentences"].insert(
        0, "Brand new opening sentence inserted at the start."
    )
    script_path.write_text(json.dumps(compiled_script), encoding="utf-8")
    res2 = audio_tts.synthesize(demo, [stem_a])
    assert len(worker_calls) == 2
    assert res2["stems"][0]["synthesized"] == 1
    assert res2["stems"][0]["reused_cache"] == 9

    # 6. Batched listen shares a single worker_session across multiple stems.
    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=6.0))
    monkeypatch.setattr(listening, "_recognize", _perfect_recognize)
    review = demo / "audio/.build/candidate-review.md"
    review.parent.mkdir(parents=True, exist_ok=True)
    review.write_text("Reviewed.\n", encoding="utf-8")
    audio_project.publish(demo, stem_a, review)
    batch = listening.listen_audio_batch(demo, [stem_a])
    assert len(batch["results"]) == 1 and batch["total_flags"] == 0


def test_speech_code_syntax_and_brief_code_prep() -> None:
    from tum_mcp.course.content.study import CodeBlock
    from tum_mcp.course.media import audio_brief, speech

    errs, warns = speech.spoken(
        "c1",
        (
            "Check whether x != y before updating arr[i].",
            "Call getUID in O(t) time on macOS.",
            "Check whether x is not equal to y in linear time, big O of t, on macOS.",
        ),
        opens=True,
    )
    assert any("speech.code_syntax c1/1: '!='" in e for e in errs)
    assert any("speech.code_syntax c1/1: 'arr[i]'" in w for w in warns)
    assert any("speech.code_syntax c1/2: 'getUID'" in w for w in warns)
    assert any("speech.code_syntax c1/2: 'O(t)'" in w for w in warns)
    assert not any("macOS" in w for w in warns)
    assert not any("c1/3" in m for m in (*errs, *warns))

    blk = CodeBlock(
        kind="code",
        sources=("slides",),
        language="python",
        explanation="Forward-backward sweep over evidence.",
        code=(
            "def forward_backward(ev, prior):\n"
            "    for k in range(1, len(ev)):\n"
            "        if getState(k) != 0:\n"
            "            out[k] = ev[k]\n"
            "    return out\n"
        ),
    )
    prep = audio_brief._code_prep(blk)
    assert prep["line_count"] == 5
    assert prep["indent_levels"] == 4
    assert [s["line"] for s in prep["structural_stages"]] == [1, 2, 3, 5]
    assert "forward_backward" in prep["identifiers_to_translate"]
    assert "getState" in prep["identifiers_to_translate"]
    assert "!=" in prep["operators_to_verbalize"]
    assert "out[k]" in prep["operators_to_verbalize"]


def test_struggling_student_speech_pause_and_mode_gap_checks(demo: Path) -> None:
    from tum_mcp.course.media import audio_project, speech

    errs, warns = speech.spoken(
        "c1",
        (
            "Filtering uses order 1 space and updates zero point five six four five, or 0.5645.",
            "U of s equals the maximum over actions a in A of s of the sum over s prime "
            "of P of s prime given s and a.",
            "Compute f from one to t plus one and p hat on the right-hand side of the five-tuple.",
            "Constant memory, written big O of one, holds one running guess of about "
            "eighty-eight percent.",
        ),
        opens=True,
    )
    assert errs == []
    assert any("speech.ambiguous_big_o c1/1" in w for w in warns)
    assert any("speech.four_decimal_noise c1/1" in w for w in warns)
    assert any("speech.symbol_soup c1/2" in w for w in warns)
    assert any("speech.subscript_jargon c1/3" in w for w in warns)
    assert any("speech.visual_ref c1/3" in w for w in warns)
    assert not any("c1/4" in w for w in warns)

    # Mode-aware adaptive prosodic pacing defaults (steady tier gaps + chapter gaps)
    # plus signpost pause detector.
    assert audio_project.MODE_SENTENCE_GAP["study"] == 0.36
    assert audio_project.MODE_CHAPTER_GAP["study"] == 1.8
    assert audio_project.MODE_SENTENCE_GAP["revision"] == 0.32
    assert audio_project.MODE_CHAPTER_GAP["revision"] == 1.6
    assert audio_project._SIGNPOST_PAUSE_RE.search("Let us map all four tasks along the timeline.")
    assert audio_project._SIGNPOST_PAUSE_RE.search("Now watch what happens when Task 2 arrives.")
    assert not audio_project._SIGNPOST_PAUSE_RE.search(
        "Filtering tracks your belief about today using constant memory."
    )


def test_preview_default_speed_cannot_reuse_a_study_recording(demo: Path) -> None:
    from tum_mcp.course.media import outline
    from tum_mcp.course.media.video_content import VoiceProfile

    unit = audio_project.sources(demo)["study"][0]["unit"]
    outline.audio(demo, "01_intro", sources=[f"unit:{unit}"], mode="preview")
    _fill_outline(demo, "01_intro")
    script = audio_project.load_script(demo, "01_intro")
    profile = VoiceProfile(
        provider="kokoro",
        route="local-cpu",
        voice="af_heart",
        language="en-us",
        settings={"adaptive_pacing": False},
    )
    preview = audio_project._chunks(demo, script, profile=profile)[0]
    study = audio_project._chunks(
        demo, script.model_copy(update={"mode": "study"}), profile=profile
    )[0]
    assert preview["speed"] != study["speed"]
    assert preview["file"] != study["file"]


def test_preview_pace_leaves_room_for_first_listen_without_stretching() -> None:
    from tum_mcp.course.media import audio_pacing
    from tum_mcp.course.media.audio import SpeechPace

    base = audio_pacing.base_speed_for("preview", None)
    plans = audio_pacing.plan_chapter_pacing(
        "opening",
        ("Picture a bridge.", "Both roads reach the bridge.", "The second trip costs less."),
        pauses=(),
        overrides=(
            SpeechPace(sentence=1, pace="brisk"),
            SpeechPace(sentence=2, pace="steady"),
            SpeechPace(sentence=3, pace="measured"),
        ),
        mode="preview",
        base_speed=base,
    )
    assert [plan.speed for plan in plans] == [0.86, 0.82, 0.80]
    assert audio_pacing.base_speed_for("study", None) == 0.91


def test_adaptive_prosodic_pacing_smoothing_overrides_and_kokoro_patches(demo: Path) -> None:
    from tum_mcp.course.media import audio_brief, audio_pacing, audio_project, audio_tts
    from tum_mcp.course.media.audio import SpeechPace
    from tum_mcp.course.media.video_content import VoiceProfile

    # 1. Context/framing lines run brisk, definitions steady, active arithmetic/traps measured,
    # and transitions ramp smoothly without isolated brisk spikes inside math.
    sentences = (
        "Picture yourself working as a guard in a windowless basement.",
        "Your only daily clue is whether the director carries an umbrella.",
        "First, imagine guessing tomorrow's weather before the door opens.",
        "Suppose today is twenty percent rain and eighty percent dry.",
        "Rain staying rain keeps seventy percent of twenty, giving fourteen points.",
        "Dry flipping to rain keeps thirty percent of eighty, giving twenty-four points.",
        "That chance of staying or flipping is called a transition probability.",
        "Notice that each new day simply reuses yesterday's answer.",
        "You never need to start over from scratch.",
    )
    plans = audio_pacing.plan_chapter_pacing(
        "ch1",
        sentences,
        pauses=(),
        overrides=(),
        mode="study",
        base_speed=0.91,
        adaptive=True,
    )
    assert plans[0].tier == "brisk" and plans[0].speed == 0.99 and plans[0].gap == 0.24
    assert plans[1].tier == "brisk"
    # S3 ramps cleanly from brisk -> steady right before S4's measured numbers.
    assert plans[2].tier == "steady" and plans[2].speed == 0.91
    assert plans[3].tier == "measured" and plans[3].speed == 0.84 and plans[3].gap == 0.54
    assert plans[4].tier == "measured"
    assert plans[5].tier == "measured"
    assert plans[6].tier == "steady"
    assert plans[7].tier == "brisk"
    assert plans[8].tier == "brisk"

    # Explicit author override locks a plain-English insight at `measured`.
    locked_plans = audio_pacing.plan_chapter_pacing(
        "ch1",
        sentences,
        pauses=(),
        overrides=(SpeechPace(sentence=8, pace="measured"),),
        mode="study",
        base_speed=0.91,
        adaptive=True,
    )
    assert locked_plans[7].tier == "measured" and locked_plans[7].locked is True

    # Disabling adaptive_pacing holds every sentence at base speed and steady gap.
    fixed_plans = audio_pacing.plan_chapter_pacing(
        "ch1",
        sentences,
        pauses=(),
        overrides=(),
        mode="study",
        base_speed=0.91,
        adaptive=False,
    )
    assert all(p.speed == 0.91 and p.tier == "steady" and p.gap == 0.36 for p in fixed_plans)

    # 2. Kokoro text normalization & word-gated pronunciation revision tags.
    kokoro_en = VoiceProfile(
        provider="kokoro",
        route="local-cpu",
        voice="af_heart",
        language="en-us",
        settings={"speed": 0.91},
    )
    assert audio_tts.normalize_kokoro_text("Reach a plus-ten dock in single-step moves.") == (
        "Reach a plus ten dock in single step moves."
    )
    assert audio_tts.chunk_tts_revision("Outcomes are stochastic.", kokoro_en) is not None
    assert audio_tts.chunk_tts_revision("A Poisson process.", kokoro_en) is not None
    assert audio_tts.chunk_tts_revision("The ISR reads a GPIO pin.", kokoro_en) is not None
    assert audio_tts.chunk_tts_revision("Shared globals live in RAM.", kokoro_en) is not None
    assert (
        audio_tts.chunk_tts_revision("Apply Pauli X and CNOT to the eigenstate.", kokoro_en)
        is not None
    )
    assert audio_tts.chunk_tts_revision("Do not drink poison.", kokoro_en) is None

    # Cross-domain pacing: short C/hardware/quantum mechanisms NEVER rush at `brisk`,
    # while Zoom-Lens hooks and chapter bridges stay `brisk`.
    xdomain = audio_pacing.plan_chapter_pacing(
        "xd",
        (
            "How can you send a fragile quantum state to a friend miles away?",
            "Marking counter volatile forces the compiler to reread memory every loop pass.",
            "To stop that bug, the test and reset must be atomic.",
            "When the switch closes, the path to ground overpowers the pull-up resistor.",
        ),
        pauses=(),
        overrides=(),
        mode="study",
        base_speed=0.91,
        adaptive=True,
    )
    assert xdomain[0].tier == "brisk"
    assert xdomain[1].tier in {"steady", "measured"}
    assert xdomain[2].tier == "measured"
    assert xdomain[3].tier == "measured"

    from tum_mcp.course.media import speech

    _, vis_warns = speech.spoken(
        "xd",
        ("Inspect the C listing and ignore the slide caption.",),
        opens=True,
    )
    assert any("speech.visual_ref" in w for w in vis_warns)

    # 3. Compact draft compiles inline `pace` overrides into `chapter.pacing`, emits pacing
    # diagnostics, and warns if a local Kokoro rules=2 voice sets speed < 0.85.
    unit_key = audio_project.sources(demo)["study"][0]["unit"]
    stem = f"04_{unit_key}"
    brief_doc = audio_brief.brief(demo, sources=[f"unit:{unit_key}"], mode="study")
    assert "Zoom-Lens Macro-to-Micro Opening" in brief_doc["sources"][0]["teaching_order_note"]
    target_id = f"study/{unit_key}"
    req_aliases = [b["id"] for b in brief_doc["sources"][0]["blocks"]]
    req_aliases += [o["id"] for o in brief_doc["sources"][0]["objectives"]]
    draft_path = demo / f"audio/.build/{stem}-draft.json"
    draft_path.parent.mkdir(parents=True, exist_ok=True)
    draft_path.write_text(
        json.dumps(
            {
                "stem": stem,
                "mode": "study",
                "title": "Adaptive Pace Demo",
                "sources": [f"unit:{unit_key}"],
                "source_hashes": {target_id: brief_doc["source_hashes"][target_id]},
                "chapters": [
                    {
                        "key": "intro",
                        "title": "Intro",
                        "covers": req_aliases,
                        "sentences": [
                            "Picture a quick motivating setup with zero formulas.",
                            {
                                "say": "Once today is known, older clues drop right out.",
                                "pace": "measured",
                                "pause": ["reset", 1.2],
                            },
                            "Seventy percent of twenty gives fourteen points.",
                        ],
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    report = audio_brief.compile_draft(demo, draft_path)
    assert report["errors"] == []
    assert report["diagnostics"]["pacing"]["measured"] >= 2
    compiled = audio_project.load_script(demo, stem)
    assert compiled.chapters[0].pacing == (SpeechPace(sentence=2, pace="measured"),)

    # Slow Kokoro base speed triggers voice.slow_base_speed warning.
    vpath = demo / "audio/voice.json"
    vdata = json.loads(vpath.read_text(encoding="utf-8"))
    vdata["profiles"]["slow_kokoro"] = {
        "provider": "kokoro",
        "route": "local-cpu",
        "voice": "af_heart",
        "language": "en-us",
        "settings": {"speed": 0.78},
    }
    vpath.write_text(json.dumps(vdata, indent=2), encoding="utf-8")
    slow_script = compiled.model_copy(update={"voice": "slow_kokoro"})
    (demo / f"audio/categories/{stem}.json").write_text(
        slow_script.model_dump_json(indent=2), encoding="utf-8"
    )
    slow_report = audio_project.check(demo, stem)
    assert any("voice.slow_base_speed" in w for w in slow_report["warnings"])


def test_playlist_bytes_depend_on_content_not_file_times(published):
    import os

    from tum_mcp.course.media.audio_app import playlist_zip

    track = published / "audio/tracks/01_structures.m4a"
    _, before = playlist_zip(published)
    os.utime(track, (1000000000, 1000000000))
    _, after = playlist_zip(published)
    assert before == after
    with zipfile.ZipFile(io.BytesIO(after)) as archive:
        assert all(member.date_time == (1980, 1, 1, 0, 0, 0) for member in archive.infolist())
        assert archive.read(track.name) == track.read_bytes()


def editable_audio(demo: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, dict]:
    from tum_mcp.course.media import audio_tts, listening, outline, video_runtime

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=3.2))
    monkeypatch.setattr(listening, "_recognize", _perfect_recognize)
    monkeypatch.setattr(audio_tts, "synthesize", lambda root, stems: synthesize(root, stems[0]))
    unit = audio_project.sources(demo)["study"][0]["unit"]
    stem = f"01_{unit}"
    outline.audio(demo, stem, [f"unit:{unit}"], mode="study")
    data = _fill_outline(
        demo,
        stem,
        sentences=[
            "The key equation connects speed, distance, and time.",
            "Double the speed and the travel time drops in half.",
        ],
    )
    synthesize(demo, stem)
    review = demo / "audio/.build/review.md"
    review.write_text("Reviewed.", encoding="utf-8")
    audio_project.publish(demo, stem, review)
    listening.listen_audio(demo, stem)
    return stem, data


def test_ask_recording_change(demo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from uuid import uuid4

    from tum_mcp.course.app import ask_media as edits
    from tum_mcp.course.app.ask_context import MediaContext

    stem, data = editable_audio(demo, monkeypatch)
    old = edits._receipts(demo, "audio")[stem]
    revision = edits.revision(old)
    first = json.loads((demo / f"audio/.build/{stem}/timeline.json").read_bytes())["sentences"][0]
    media = MediaContext(
        kind="audio", stem=stem, time_s=first["start"], sentence_index=0, revision=revision
    )
    target = edits.targets(demo, media)
    assert target["options"]["sentence"]["old"] == data["chapters"][0]["sentences"][0]
    assert not edits.targets(demo, media.model_copy(update={"revision": "0" * 64}))
    chat = uuid4()
    key = edits.propose(
        demo,
        chat,
        "codex",
        target,
        json.dumps(
            {
                "target": "seconds",
                "replacement": 1.4,
                "review": "Allow time to recall the units before doubling the speed.",
            }
        ),
    )
    job = edits._job(demo, key)
    with pytest.raises(CampusError):
        edits.action(demo, uuid4(), key, "apply")
    assert edits.action(demo, chat, key, "status")["phase"] == "Proposed"
    edits._run(demo, job)
    status = edits.action(demo, chat, key, "status")
    assert status["phase"] == "Ready", status["error"]
    assert status["revision"] != revision
    assert not edits.targets(demo, media)
    timeline = demo / f"audio/.build/{stem}/timeline.json"
    assert json.loads(timeline.read_bytes())["sentences"][0]["pause_after"]["seconds"] == 1.4
    with edits.open_version(demo, f"audio/tracks/{stem}.m4a", revision) as stream:
        assert stream.read() == TRACK.read_bytes()
    assert edits.action(demo, chat, key, "undo")["phase"] == "Undone"
    assert edits._receipts(demo, "audio")[stem] == old
    source = demo / f"audio/categories/{stem}.json"
    assert json.loads(source.read_bytes()) == data
    assert edits.action(demo, chat, key, "redo")["phase"] == "Ready"
    source.write_bytes(source.read_bytes() + b" ")
    with pytest.raises(CampusError, match="changed"):
        edits.action(demo, chat, key, "undo")


@browser_only
def test_practice_arrows_and_enter_with_audio(audio_page: "Page") -> None:
    from playwright.sync_api import expect

    page = audio_page
    press = page.keyboard.press
    press("Space")
    page.evaluate("""async () => {
        const {default: data} = await import('./data.mjs');
        const unit = data.units[0];
        unit.questions = [unit.questions[0], {...unit.questions[0], key: 'other'}];
        location.hash = unit.key + '/practice';
    }""")
    dock = page.locator(".audio-dock")
    expect(dock.locator(".audio-main")).to_have_attribute("aria-label", "Pause")
    meta = page.locator(".practice-meta p.small").first
    expect(meta).to_contain_text("Question 1 of 2")
    press("ArrowLeft")
    option = page.locator(".practice-question input[type=radio]").first
    option.check()
    press("ArrowRight")
    expect(meta).to_contain_text("Question 2 of 2")
    press("ArrowRight")
    press("ArrowLeft")
    expect(option).to_be_checked()
    option.focus()
    press("Enter")
    expect(page.locator(".practice-question")).to_have_attribute("data-checked", "true")
    expect(meta).to_contain_text("Question 1 of 2")
    dock.locator(".audio-main").click()
    press("ArrowRight")
    page.locator(".practice-question legend").focus()
    page.wait_for_timeout(350)
    assert int(dock.get_by_role("slider").get_attribute("aria-valuenow") or "0") < 10
    expect(dock.locator(".audio-dock-name")).to_have_text("First")


@pytest.mark.parametrize("failure", ["cancel", "disk", "switch", "source", "restart"])
def test_failed_recording_edit_keeps_the_entire_original(
    demo: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    from uuid import uuid4

    from tum_mcp.course.app import ask_media as edits
    from tum_mcp.course.app.ask_context import MediaContext

    stem, _ = editable_audio(demo, monkeypatch)
    receipt = edits._receipts(demo, "audio")[stem]
    lines = edits._read(demo / f"audio/.build/{stem}/timeline.json")["sentences"]
    media = MediaContext(
        kind="audio", stem=stem, time_s=lines[0]["start"], revision=edits.revision(receipt)
    )
    target = edits.targets(demo, media)
    assert not edits.targets(demo, media.model_copy(update={"time_s": lines[0]["end"] + 0.001}))
    chat = uuid4()
    proposal = {
        "target": "sentence",
        "replacement": "The equation links distance and time.",
        "review": "Keep the units consistent with the example that follows.",
    }
    with pytest.raises(CampusError):
        edits.propose(demo, chat, "codex", target, json.dumps(proposal | {"target": "../file"}))
    key = edits.propose(demo, chat, "codex", target, json.dumps(proposal))
    job = edits._job(demo, key)
    if failure == "cancel":
        edits.action(demo, chat, key, "cancel")
        assert edits.action(demo, chat, key, "apply")["phase"] == "Cancelled"
    if failure == "disk":
        monkeypatch.setattr(edits, "LIMIT", 1)
    if failure == "source":
        source = demo / f"audio/categories/{stem}.json"
        source.write_bytes(source.read_bytes() + b" ")
    calls = []
    if failure == "switch":
        install = edits._install

        def fail_once(source: Path, dest: Path, digest: str | None) -> None:
            calls.append(dest)
            if dest.name == "manifest.json" and calls.count(dest) == 1:
                raise OSError("locked manifest")
            install(source, dest, digest)

        monkeypatch.setattr(edits, "_install", fail_once)
    paths = edits._outputs(demo, "audio", stem, receipt)
    before = {name: edits._hash(demo / name) for name in paths}
    if failure == "restart":
        edits._status(job, "Rendering")
        os.utime(job / "state.json", (1, 1))
    else:
        edits._run(demo, job)
    state = edits.action(demo, chat, key, "status")
    assert state["phase"] == ("Cancelled" if failure == "cancel" else "Failed")
    assert {name: edits._hash(demo / name) for name in paths} == before
    assert not (edits._home(demo) / "switch.json").exists()
    if failure == "switch":
        assert demo / "audio/manifest.json" in calls and len(calls) > 2


def test_lesson_preview_plans_objectives_and_keeps_study_separate(
    demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.media import audio_app, audio_brief, listening, outline, video_runtime

    unit = audio_project.sources(demo)["study"][0]["unit"]
    sources = [f"unit:{unit}"]
    brief = audio_brief.brief(demo, sources=sources)
    assert brief["mode"] == "preview"
    assert brief["equation_prep"] == []
    src = brief["sources"][0]
    assert src["blocks"] and src["objectives"]
    assert "questions" not in src and "flashcards" not in src
    assert "walkthrough_skeleton" not in json.dumps(src)
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "tracks": [
                    {"stem": "01_before", "mode": "preview", "sources": sources},
                    {"stem": "02_full", "mode": "study", "sources": sources},
                ]
            }
        )
    )
    audio_project.plan_tracks(demo, plan)
    assert audio_brief.brief(demo, stem="01_before")["sources"] == brief["sources"]
    assert audio_brief.brief(demo, stem="02_full")["mode"] == "study"
    with pytest.raises(CampusError, match="mode"):
        audio_brief.brief(demo, stem="02_full", mode="preview")
    saved = (demo / "audio/plan.json").read_bytes()
    collision = {"stem": "02_full", "key": "full", "mode": "preview", "sources": sources}
    plan.write_text(json.dumps({"tracks": [collision]}))
    with pytest.raises(CampusError, match="distinct"):
        audio_project.plan_tracks(demo, plan)
    assert (demo / "audio/plan.json").read_bytes() == saved
    outline.audio(demo, "01_before")
    payload = _fill_outline(demo, "01_before")
    assert {cover["locator"]["kind"] for ch in payload["chapters"] for cover in ch["covers"]} == {
        "objective"
    }
    assert audio_project.check(demo, "01_before")["errors"] == []

    monkeypatch.setattr(video_runtime, "call_worker", FakeWorker(output=TRACK, seconds=3.0))
    monkeypatch.setattr(listening, "_recognize", _perfect_recognize)
    review = demo / "audio/.build/review.md"
    review.parent.mkdir(parents=True, exist_ok=True)
    review.write_text("Reviewed setup and reading cue.")
    synthesize(demo, "01_before")
    audio_project.publish(demo, "01_before", review)
    listening.listen_audio(demo, "01_before")
    (track,) = audio_app.preview_index(demo)["tracks"]
    assert (track["mode"], track["kind"]) == ("preview", "study")
    assert track["chapters"][0]["recall"] == [{"kind": "unit", "unit": unit}]
