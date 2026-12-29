import json
import os
import shutil
import stat
from pathlib import Path

import pytest
from documents import content_file
from filelock import FileLock
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app.build import read_content
from tum_mcp.course.media import video_project as project
from tum_mcp.course.media.video_content import Storyboard
from tum_mcp.course.media.video_runtime import RuntimeStatus
from tum_mcp.course.media.video_sources import read_sources
from tum_mcp.errors import CampusError

FIXTURES = Path(__file__).parents[1] / "fixtures"
CLIP = FIXTURES / "video/clip.mp4"
TONE = FIXTURES / "video/tone.wav"
POSTER = FIXTURES / "video/poster.jpg"
STEM = "01_follow-the-frontier"
SCENE = """from manim import *
from vnotes import NotesScene


class C01(NotesScene):
    def construct(self):
        with self.beat("b01") as b:
            self.play(FadeIn(self.label("start")), run_time=b.share(0.5))
        with self.beat("b02") as b:
            self.wait(b.share(0.5))
        with self.beat("b03") as b:
            self.wait(b.share(0.5))
"""


class FakeRuntime:
    def __init__(self) -> None:
        self.layout: list[dict] = []
        self.renders = 0
        self.frame_requests: list[dict] = []
        self.frame_batch_requests: list[dict] = []
        self.assembly_requests: list[dict] = []
        self.seconds = 1.6

    def __call__(self, request: dict, **_: object) -> dict:
        action = request["action"]
        if action == "measure":
            return {"ok": True, "durations": {name: self.seconds for name in request["files"]}}
        if action == "render":
            run = Path(request["run"])
            timing = json.loads((run / "timing.json").read_text(encoding="utf-8"))
            beats = [b for b in timing["beats"] if b["chapter"] == request["chapter"]]
            fps = 15 if request["quality"] == "draft" else 30
            frames = round((beats[-1]["start"] + beats[-1]["duration"]) * fps) - round(
                beats[0]["start"] * fps
            )
            target = run / "chapters" / f"{request['chapter']}.mp4"
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(CLIP, target)
            self.renders += 1
            board = json.loads((run / "storyboard.json").read_text(encoding="utf-8"))
            waived = {
                beat["key"]
                for chapter in board["chapters"]
                for beat in chapter["beats"]
                if beat.get("layout_waiver")
            }
            layout = [
                {**item, "rule": item["rule"] + (".waived" if item["beat"] in waived else "")}
                for item in self.layout
            ]
            return {
                "ok": True,
                "chapter": request["chapter"],
                "frames": frames,
                "duration": frames / fps,
                "layout": layout,
            }
        if action == "assemble":
            self.assembly_requests.append(request)
            shutil.copyfile(CLIP, request["output"])
            shutil.copyfile(POSTER, request["poster"])
            final = request["quality"] == "final"
            fps = 30 if final else 15
            duration = sum(item["frames"] for item in request["chapters"]) / fps
            probe = {
                "container": "mov,mp4,m4a,3gp,3g2,mj2",
                "video_codec": "h264",
                "pix_fmt": "yuv420p",
                "width": 1920 if final else 854,
                "height": 1080 if final else 480,
                "fps": float(fps),
                "video_duration": duration,
            }
            if request["audio"]:
                probe.update(
                    audio_codec="aac",
                    sample_rate=48000,
                    channels=1,
                    audio_duration=duration,
                    loudness_lufs=-16.1,
                    true_peak_dbtp=-2.0,
                )
            return {"ok": True, "probe": probe}
        if action == "frames":
            self.frame_requests.append(request)
            Path(request["output"]).write_bytes(b"\x89PNG\r\n\x1a\n")
            return {"ok": True, "sheet": request["output"]}
        if action == "frames_batch":
            self.frame_batch_requests.append(request)
            sheets = []
            for spec in request["sheets"]:
                self.frame_requests.append({"action": "frames", "file": request["file"], **spec})
                Path(spec["output"]).write_bytes(b"\x89PNG\r\n\x1a\n")
                sheets.append({"sheet": spec["output"], "count": len(spec["times"])})
            return {"ok": True, "sheets": sheets}
        raise AssertionError(action)


@pytest.fixture
def course(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "course"
    (root / "app").mkdir(parents=True)
    content_file(root, "study").write_bytes((FIXTURES / "course_app/content.json").read_bytes())
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    return root


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeRuntime:
    fake = FakeRuntime()
    ready = RuntimeStatus(supported=True, installed=True, profile="test", reason="ready")
    from tum_mcp.course.media import video_runtime

    monkeypatch.setattr(video_runtime, "call_worker", fake)
    monkeypatch.setattr(video_runtime, "status", lambda: ready)
    monkeypatch.setattr(video_runtime, "python_path", lambda: tmp_path / "python")
    monkeypatch.setattr(video_runtime, "render_profile", lambda: "test-0-aaaaaaaaaaaa-bbbbbbbbbbbb")
    return fake


def content_json(root: Path) -> dict:
    return json.loads((content_file(root, "study")).read_text(encoding="utf-8"))


def write_content(root: Path, value: dict) -> None:
    (content_file(root, "study")).write_text(json.dumps(value), encoding="utf-8")


def leave_rest_to_page(board: dict, item: object) -> dict:
    """The fixture's beats show a few parts; the rest of the source item goes to the page."""
    from tum_mcp.course.media.sources import parts

    shown = {
        (loc["kind"], loc["ref"])
        for c in board["chapters"]
        for b in c["beats"]
        for loc in b["locators"]
    }
    board["left_to_page"] = [
        {"locator": part, "reason": "reference: the fixture keeps this part on the page."}
        for part in parts(item)
        if (part["kind"], part["ref"]) not in shown
    ]
    return board


def made_before(root: Path, stem: str) -> None:
    """These fixtures are projects made before the current rules (no `rules` field). Such a
    project has timing composed under the first pace on disk, which keeps its first rules."""
    from tum_mcp.course.media.video_content import StoryboardFile, compose_timing, sha256

    data = (root / f"videos/storyboards/{stem}.json").read_bytes()
    board = StoryboardFile.model_validate_json(data).root
    durations = {
        f"{beat.key}/{index}": (1.0, None)
        for beat in board.beats()
        for index in range(1, len(beat.narration) + 1)
    }
    timing = compose_timing(board, sha256(data), "silent", durations)
    assert timing.policy == 1
    target = root / f"videos/.build/{stem}/timing.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(timing.model_dump_json(), encoding="utf-8")


def prepare(root: Path, tmp_path: Path) -> None:
    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps(
            {
                "units": [
                    {
                        "unit": "bfs",
                        "decision": "video",
                        "reason": "The traversal is a moving process.",
                    },
                    {
                        "unit": "dfs",
                        "decision": "text-first",
                        "reason": "Mostly a comparison table.",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    plan = project.plan(root, selection)
    assert [item.stem for item in plan.videos] == [STEM, None]
    info = project.unit_locators(root, "bfs")
    refs = {item["ref"]: item for item in info["locators"]}
    question = next(item for item in info["locators"] if item["kind"] == "question")
    objective = content_json(root)["units"][1]["questions"][0]["objective"]
    board = {
        "video": STEM,
        "unit": "bfs",
        "unit_hash": info["unit_hash"],
        "title": "Breadth-first search",
        "language": "en",
        "objectives": [objective],
        "chapters": [
            {
                "key": "c01",
                "title": "Layers",
                "beats": [
                    {
                        "key": "b01",
                        "kind": "overview",
                        "narration": ["Where does the search go first?"],
                        "intent": "Start node.",
                        "locators": [
                            {k: refs["summary"][k] for k in ("kind", "ref", "fingerprint")}
                        ],
                        "on_screen": [{"key": "start", "kind": "label", "text": "s"}],
                    },
                    {
                        "key": "b02",
                        "kind": "question",
                        "point": "Queue order",
                        "narration": ["Pause and choose an answer."],
                        "pause_s": 2,
                        "question": question["ref"],
                        "intent": "Ask.",
                        "locators": [{k: question[k] for k in ("kind", "ref", "fingerprint")}],
                    },
                    {
                        "key": "b03",
                        "kind": "recap",
                        "narration": ["The queue preserves the traversal order."],
                        "intent": "Connect the result to the rule.",
                        "locators": [
                            {k: refs["summary"][k] for k in ("kind", "ref", "fingerprint")}
                        ],
                    },
                ],
            }
        ],
    }
    unit = next(u for u in read_content(root).units if u.key == "bfs")
    (root / "videos/storyboards").mkdir(parents=True)
    (root / f"videos/storyboards/{STEM}.json").write_text(
        json.dumps(leave_rest_to_page(board, unit)), encoding="utf-8"
    )
    made_before(root, STEM)
    (root / f"videos/scenes/{STEM}").mkdir(parents=True)
    (root / f"videos/scenes/{STEM}/chapters.py").write_text(SCENE, encoding="utf-8")
    voice = json.loads((root / "videos/voice.json").read_text(encoding="utf-8"))
    voice["profiles"] = {
        "narrator": {"provider": "kokoro", "route": "local", "voice": "af_heart", "language": "en"}
    }
    (root / "videos/voice.json").write_text(json.dumps(voice), encoding="utf-8")


def narrate(root: Path) -> None:
    for item in project.narration(root, STEM, "narrator"):
        target = root / item["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TONE, target)
    project.timing(root, STEM, profile="narrator", silent=False)


def review(tmp_path: Path) -> Path:
    path = tmp_path / "review.md"
    path.write_text("Every beat traced to its locator; no added claims.\n", encoding="utf-8")
    return path


def test_full_flow_publishes_a_checked_final_video(
    built_project: Path,
    course: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tum_mcp.course.media import listening, video_cli
    from tum_mcp.course.workflow import tasks

    runtime.seconds = 2.1
    shutil.copytree(built_project, course, dirs_exist_ok=True)
    prepare(course, tmp_path)
    assert project.check(course, STEM).errors == ()
    working = course / f"videos/.build/{STEM}/transcript.txt"
    assert working.read_text(encoding="utf-8").startswith("Breadth-first search")
    assert not (course / f"videos/narration/{STEM}.txt").exists()
    narrate(course)
    draft = project.render(course, STEM, quality="draft", jobs=2, max_minutes=None, run=None)
    assert draft["ok"], draft
    with pytest.raises(CampusError, match="final-quality"):
        project.publish(
            course, STEM, draft["run"], teaching_review=review(tmp_path), visual_review="performed"
        )
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    assert final["ok"] and "layout.clear" in final["check"]["passed"]
    receipt = project.publish(
        course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="performed"
    )
    track = course / f"videos/tracks/{STEM}.mp4"
    assert track.read_bytes() == CLIP.read_bytes()
    if os.name != "nt":
        assert stat.S_IMODE(track.stat().st_mode) == 0o600
    assert receipt.narrated and receipt.files["captions"].path == f"captions/{STEM}.vtt"
    state = project.inspect(course, verify=True)
    rows = {row["unit"]: row for row in state["units"]}
    assert rows["bfs"]["published"] == "current" and rows["dfs"]["decision"] == "text-first"
    assert f"tracks/{STEM}.mp4" in (course / "videos/playlist.m3u").read_text(encoding="utf-8")
    assert "text-first (Mostly a comparison table.)" in (course / "videos/COVERAGE.md").read_text(
        encoding="utf-8"
    )
    owner = "codex:video-author"
    tasks.begin(course, None, owner=owner, media=(f"video/{STEM}",))
    with pytest.raises(CampusError, match="Listening report is missing"):
        tasks.finish(course, owner=owner)
    heard: list[listening.TimedWord] = []
    for beat in receipt.beats:
        for cue in beat.cues:
            spoken = cue.text.split()
            step = (cue.end - cue.start) / len(spoken)
            heard.extend(
                {"word": word, "start": cue.start + i * step, "end": cue.start + (i + 0.8) * step}
                for i, word in enumerate(spoken)
            )
    monkeypatch.setattr(listening, "_recognize", lambda *_: (heard, receipt.duration))
    monkeypatch.setattr(video_cli, "require_video_notes", lambda: None)
    listened = CliRunner().invoke(app, ["video-notes", "listen", str(course), STEM])
    assert listened.exit_code == 0, listened.output or listened.exception
    result = json.loads(listened.output)
    assert result["flags"] == []
    assert (course / result["speech_aligned_frames"]).is_file()
    assert tasks.finish(course, owner=owner)["ready"]
    hook = CliRunner().invoke(
        app,
        ["study", "task", "hook"],
        input=json.dumps({"session_id": "video-author", "cwd": str(course)}),
    )
    assert hook.exit_code == 0, hook.output or hook.exception
    task = tasks.read_task(course)
    assert json.loads(hook.output) == {} and task is not None and task.phase == "complete"
    before = runtime.renders
    again = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    assert again["ok"] and runtime.renders == before
    assert all(item["cached"] for item in again["chapters"].values())
    # Revising and checking the storyboard never touches the published transcript.
    board_path = course / f"videos/storyboards/{STEM}.json"
    board = json.loads(board_path.read_text(encoding="utf-8"))
    board["title"] = "Breadth-first search, revised"
    board_path.write_text(json.dumps(board), encoding="utf-8")
    made_before(course, STEM)  # an edited fixture is still a project made before
    assert project.check(course, STEM).errors == ()
    row = project.inspect(course, stem=STEM, verify=True)["units"][0]
    assert row["published"] == "current" and row["edited_since_publication"]


def test_crlf_scenes_render_publish_and_stay_current(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    # Windows editors save CRLF; render, publish and inspect must fingerprint the same bytes.
    prepare(course, tmp_path)
    scene = course / f"videos/scenes/{STEM}/chapters.py"
    scene.write_bytes(SCENE.replace("\n", "\r\n").encode())
    narrate(course)
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    assert final["ok"], final
    project.publish(
        course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="performed"
    )
    row = project.inspect(course, stem=STEM, verify=True)["units"][0]
    assert row["published"] == "current" and not row["edited_since_publication"]


def test_content_edits_are_classified_and_acknowledged(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    prepare(course, tmp_path)
    narrate(course)
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    project.publish(
        course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="not_performed"
    )
    data = content_json(course)
    question = data["units"][1]["questions"][0]
    original = question["prompt"]
    question["prompt"] += " A changed case."
    write_content(course, data)
    # This storyboard explicitly teaches the question.
    assert project.inspect(course, stem=STEM)["units"][0]["published"] == "teaching_changed"
    question["prompt"] = original
    data["units"][1]["minutes"] += 1
    write_content(course, data)
    row = project.inspect(course, stem=STEM)["units"][0]
    assert row["published"] == "revision_changed_acknowledge_or_render"
    updated = project.acknowledge(course, STEM, review(tmp_path))
    assert project.inspect(course, stem=STEM)["units"][0]["published"] == "current"
    assert updated.reviews
    data["units"][1]["summary"] = data["units"][1]["summary"] + " A new caveat."
    write_content(course, data)
    assert project.inspect(course, stem=STEM)["units"][0]["published"] == "teaching_changed"
    with pytest.raises(CampusError, match="changed"):
        project.acknowledge(course, STEM, review(tmp_path))
    assert any(e.startswith("unit.stale") for e in project.check(course, STEM).errors)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_palette_drift_preserves_published_files_and_narration(
    course: Path, runtime: FakeRuntime, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, theme: str
) -> None:
    from tum_mcp.course.media import video_style
    from tum_mcp.course.media.video_content import StyleProfile

    prepare(course, tmp_path)
    project._write_json(course / "videos/style.json", StyleProfile(theme=theme))
    narrate(course)
    before = project.narration(course, STEM, "narrator")
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    project.publish(
        course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="performed"
    )
    staged = json.loads(
        (course / f"videos/.build/{STEM}/runs/{final['run']}/style.json").read_bytes()
    )
    assert (
        staged["theme"] == theme
        and staged["tokens"] == video_style.resolve(StyleProfile(theme=theme))["tokens"]
    )
    css = video_style.STYLESHEET.read_text(encoding="utf-8")
    path = tmp_path / "styles.css"
    path.write_text(css.replace("--s1: 4px", "--s1: 7px"), encoding="utf-8")
    monkeypatch.setattr(
        project,
        "staged_bytes",
        lambda profile: video_style.canonical(video_style.resolve(profile, stylesheet=path)),
    )
    assert project.inspect(course, stem=STEM)["units"][0]["published"] == "current"
    path.write_text(
        css.replace("--accent: #3070b3", "--accent: #205080").replace(
            "--accent: #8cbffa", "--accent: #aaccff"
        ),
        encoding="utf-8",
    )
    assert project.inspect(course, stem=STEM)["units"][0]["published"] == "style_changed"
    assert project.narration(course, STEM, "narrator") == before
    assert (course / f"videos/tracks/{STEM}.mp4").read_bytes() == CLIP.read_bytes()


def test_publication_refuses_stale_silent_or_failing_runs(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    prepare(course, tmp_path)
    project.timing(course, STEM, profile=None, silent=True)
    silent = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    assert not silent["ok"]
    with pytest.raises(CampusError, match="failing checks"):
        project.publish(
            course, STEM, silent["run"], teaching_review=review(tmp_path), visual_review="performed"
        )
    narrate(course)
    runtime.layout = [
        {"chapter": "c01", "beat": "b01", "rule": "layout.overlap", "detail": "a x b"}
    ]
    overlapping = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    assert not overlapping["ok"] and any("layout" in f for f in overlapping["check"]["failed"])
    board_path = course / f"videos/storyboards/{STEM}.json"
    board = json.loads(board_path.read_text(encoding="utf-8"))
    board["chapters"][0]["beats"][0]["layout_waiver"] = "The label deliberately sits on its node."
    board_path.write_text(json.dumps(board), encoding="utf-8")
    made_before(course, STEM)  # an edited fixture is still a project made before
    project.timing(course, STEM, profile="narrator", silent=False)
    waived = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    assert waived["ok"]
    scene = course / f"videos/scenes/{STEM}/chapters.py"
    scene.write_text(scene.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(CampusError, match="Inputs changed"):
        project.publish(
            course, STEM, waived["run"], teaching_review=review(tmp_path), visual_review="performed"
        )


def test_a_unit_series_is_planned_listed_and_played_in_order(
    course: Path, runtime: FakeRuntime, tmp_path: Path, built_project: Path
) -> None:
    from tum_mcp.course.media.inventory import MediaItem, discover
    from tum_mcp.course.media.video_content import Manifest
    from tum_mcp.course.project.store import load_state

    runtime.seconds = 2.1
    shutil.copytree(built_project, course, dirs_exist_ok=True)
    prepare(course, tmp_path)
    selection = tmp_path / "series.json"
    selection.write_text(
        json.dumps(
            {
                "units": [
                    {"unit": "bfs", "decision": "video", "reason": "Two mechanisms.", "parts": 2}
                ]
            }
        ),  # fmt: skip
        encoding="utf-8",
    )
    plan = project.plan(course, selection)
    stems = [item.stem for item in plan.videos if item.unit == "bfs"]
    assert stems[0] == STEM and len(stems) == 2 and stems[1]
    rows = [row for row in project.inspect(course)["units"] if row.get("unit") == "bfs"]
    assert [(row["stem"], row.get("part")) for row in rows] == [(STEM, None), (stems[1], 2)]
    narrate(course)
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    project.publish(
        course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="performed"
    )
    # The second part as published: its own stem, part and copies of the first's files.
    path = course / "videos/manifest.json"
    manifest = Manifest.model_validate_json(path.read_bytes())
    first = manifest.videos[STEM]
    files = {}
    for name, item in first.files.items():
        copy = item.path.replace(STEM, stems[1])
        shutil.copyfile(course / "videos" / item.path, course / "videos" / copy)
        files[name] = item.model_copy(update={"path": copy})
    second = first.model_copy(update={"stem": stems[1], "part": 2, "files": files})
    manifest = manifest.model_copy(update={"videos": {**manifest.videos, stems[1]: second}})
    path.write_text(manifest.model_dump_json(), encoding="utf-8")
    entry = project.preview_index(course)["videos"]["bfs"]
    assert entry["part"] == 1 and [part["part"] for part in entry["series"]] == [1, 2]
    inventory = discover(course, load_state(course), read_content(course))
    assert not inventory.invalid
    for stem in stems:
        item = inventory.requested(f"video/{stem}")
        assert isinstance(item, MediaItem), item
    project._write_documents(course)
    assert "study/bfs#2" in (course / "videos/SOURCES.md").read_text()


def test_the_player_lists_the_key_ideas_to_know_before_watching(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    # Pre-training: a viewer reads the names and meanings of the video's concepts first,
    # with a link to the lesson that defines a course term.
    runtime.seconds = 2.1
    prepare(course, tmp_path)
    path = course / f"videos/storyboards/{STEM}.json"
    board = json.loads(path.read_bytes())
    board["concepts"] = [
        {"term": "Tentative distance", "meaning": "The best distance found so far",
         "kind": "recall", "beat": "b01"},
        {"term": "queue", "meaning": "A line where the first in is the first out", "kind": "new",
         "beat": "b01"},
        {"term": "fraction", "meaning": "One number over another", "kind": "assumed"},
        {"term": "graph", "meaning": "Nodes joined by edges", "kind": "recall", "beat": "b01",
         "unit": "graphs"},
    ]  # fmt: skip
    path.write_text(json.dumps(board), encoding="utf-8")
    made_before(course, STEM)  # an edited fixture is still a project made before
    narrate(course)
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    project.publish(
        course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="performed"
    )
    ideas = project.preview_index(course)["videos"]["bfs"]["concepts"]
    assert ideas == [
        {"term": "Tentative distance", "meaning": "The best distance found so far",
         "kind": "recall", "unit": "weighted", "block": "tentative-distance"},
        {"term": "queue", "meaning": "A line where the first in is the first out", "kind": "new"},
        {"term": "graph", "meaning": "Nodes joined by edges", "kind": "recall", "unit": "graphs"},
    ]  # fmt: skip


def test_a_new_storyboard_without_rules_does_not_skip_the_current_checks(
    course: Path, tmp_path: Path
) -> None:
    # A lab author wrote a storyboard from scratch without `rules` and so passed under the
    # first rules: no concepts, no named symbols, no series coverage.
    prepare(course, tmp_path)
    project.work(course, STEM, "timing.json").unlink()  # never timed or published
    errors = project.check(course, STEM).errors
    assert errors and errors[0].startswith("rules.missing")


def test_a_run_checked_before_the_upgrade_still_publishes(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    # Before timing had a policy field, a run recorded the hash of the timing without it.
    from tum_mcp.course.media.video_content import sha256

    runtime.seconds = 2.1
    prepare(course, tmp_path)
    narrate(course)
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    stored = json.loads(project.work(course, STEM, "timing.json").read_bytes())
    stored.pop("policy")
    before = sha256(json.dumps(stored, separators=(",", ":"), ensure_ascii=False).encode())
    folder = project.work(course, STEM, f"runs/{final['run']}")
    pending = json.loads((folder / "pending.json").read_bytes())
    assert pending["inputs"]["timing"] == before
    project.publish(
        course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="performed"
    )


def test_a_rewritten_storyboard_on_an_old_stem_takes_the_current_rules(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    runtime.seconds = 2.1
    prepare(course, tmp_path)
    narrate(course)
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    project.publish(
        course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="performed"
    )
    assert project.check(course, STEM).errors == ()  # the published revision keeps its rules
    path = course / f"videos/storyboards/{STEM}.json"
    board = json.loads(path.read_bytes())
    board["chapters"][0]["beats"][0]["narration"] = ["Where does the search go next?"]
    path.write_text(json.dumps(board), encoding="utf-8")
    assert project.check(course, STEM).errors[0].startswith("rules.missing")


def test_video_selection_shows_whole_goals_and_each_direction_before_planning(course: Path):
    content = content_json(course)
    unit = next(u for u in content["units"] if u["key"] == "bfs")
    task = (
        "Use the given distance labels to find the next layer in the graph and explain "
        "why the traversal visits these nodes together. Prove the converse."
    )
    unit["objectives"][0]["text"] = task
    unit["blocks"].append(
        {
            "kind": "derivation",
            "title": "Layer argument",
            "groups": [
                {"label": "Forward", "lines": [{"latex": "a=b"}, {"latex": "b=c"}]},
                {"label": "Converse", "lines": [{"latex": "c=a"}]},
            ],
            "sources": [unit["sources"][0]["key"]],
        }
    )
    write_content(course, content)
    report = project.unit_locators(course, "bfs")
    refs = {(item["kind"], item["ref"]): item["preview"] for item in report["locators"]}
    assert refs["objective", unit["objectives"][0]["key"]] == task
    proof = refs["block", f"blocks[{len(unit['blocks']) - 1}]"]
    assert "Forward (2 lines)" in proof and "Converse (1 line)" in proof
    assert "c=a" not in proof
    assert report["derivations"] == {"blocks": 1, "groups": 2, "lines": 3}
    assert not (course / "videos/plan.json").exists()


def test_outline_lists_exact_working_without_filling_in_the_draft(course: Path, tmp_path: Path):
    from tum_mcp.course.media import outline

    content = content_json(course)
    unit = next(u for u in content["units"] if u["key"] == "bfs")
    index = len(unit["blocks"])
    sources = [unit["sources"][0]["key"]]
    unit["blocks"].extend(
        [
            {
                "kind": "example",
                "given": [r"Start at \(d(u)=7\)."],
                "result": r"The next layer is \(d(v)=8\).",
                "sources": sources,
            },
            {
                "kind": "derivation",
                "groups": [{"lines": [{"latex": "d(v)=d(u)+1", "reason": r"Use \(d(u)=2\)."}]}],
                "sources": sources,
            },
        ]
    )
    write_content(course, content)
    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps({"units": [{"unit": "bfs", "decision": "video", "reason": "Follow each edge."}]})
    )
    project.plan(course, selection)
    result = outline.video(course, STEM)
    assert result["working"] == [
        {"kind": "block", "ref": f"blocks[{index}]", "derivation": [], "inline": ["d(v)=8"]},
        {
            "kind": "block",
            "ref": f"blocks[{index + 1}]",
            "derivation": ["d(v)=d(u)+1"],
            "inline": ["d(u)=2"],
        },
    ]
    draft = (course / f"videos/storyboards/{STEM}.json").read_text()
    assert "d(v)=8" not in draft and '"source_latex"' not in draft


def test_the_outline_of_a_later_part_is_that_part_of_the_series(
    course: Path, tmp_path: Path
) -> None:
    from tum_mcp.course.media import outline

    selection = tmp_path / "series.json"
    selection.write_text(
        json.dumps(
            {
                "units": [
                    {"unit": "bfs", "decision": "video", "reason": "Two mechanisms.", "parts": 2}
                ]
            }
        ),  # fmt: skip
        encoding="utf-8",
    )
    plan = project.plan(course, selection)
    second = next(item.stem for item in plan.videos if item.part == 2)
    outline.video(course, second)
    board = json.loads((course / f"videos/storyboards/{second}.json").read_bytes())
    assert board["part"] == 2 and board["rules"] == 2


def test_first_rules_timing_is_kept_and_a_stripped_rules_field_is_refused(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    # The fixture storyboard has no `rules`, so it keeps the first pace (policy 1): a timing
    # record from before policies existed is still its own, one under another pace is not.
    prepare(course, tmp_path)
    project.timing(course, STEM, profile=None, silent=True)
    stored = project.work(course, STEM, "timing.json")
    record = json.loads(stored.read_text(encoding="utf-8"))
    assert record["policy"] == 1
    del record["policy"]
    stored.write_text(json.dumps(record), encoding="utf-8")
    assert project.render(course, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    # Timing under the current pace cannot belong to a storyboard without `rules`: one whose
    # `rules` was removed after timing is refused as a new storyboard, not let off the checks.
    record["policy"] = 3
    stored.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(CampusError, match="rules.missing"):
        project.render(course, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    record["policy"] = 1
    stored.write_text(json.dumps(record), encoding="utf-8")
    project.timing(course, STEM, profile=None, silent=True)
    assert project.render(course, STEM, quality="draft", jobs=1, max_minutes=None, run=None)


def test_interrupted_publication_rolls_back(
    course: Path, runtime: FakeRuntime, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepare(course, tmp_path)
    narrate(course)
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    original = project._write_json

    def crash(path: Path, value: object) -> bytes:
        if path.name == "manifest.json":
            raise OSError("disk full")
        return original(path, value)

    monkeypatch.setattr(project, "_write_json", crash)
    with pytest.raises(OSError):
        project.publish(
            course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="performed"
        )
    assert (course / f"videos/tracks/{STEM}.mp4").exists()
    monkeypatch.setattr(project, "_write_json", original)
    state = project.inspect(course)
    assert state["interrupted_publication"]
    with project.locked(course):
        pass
    assert not (course / f"videos/tracks/{STEM}.mp4").exists()
    assert not (course / f"videos/narration/{STEM}.txt").exists()
    assert project.load_manifest(course) is None


def test_foreign_folders_locks_and_lint_failures_stop_work(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    (course / "videos").mkdir()
    (course / "videos/holiday.mp4").write_bytes(b"personal")
    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps({"units": [{"unit": "bfs", "decision": "video", "reason": "Trace."}]}),
        encoding="utf-8",
    )
    with pytest.raises(CampusError, match="did not create"):
        project.plan(course, selection)
    (course / "videos/holiday.mp4").unlink()
    prepare(course, tmp_path)
    narrate(course)
    with FileLock(str(course / "videos/.build/video.lock")):
        with pytest.raises(CampusError, match="Another Video Notes command"):
            project.render(course, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    scene = course / f"videos/scenes/{STEM}/chapters.py"
    scene.write_text(SCENE.replace('self.label("start")', 'Text("start")'), encoding="utf-8")
    blocked = project.render(course, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not blocked["ok"] and blocked["lint"]
    assert runtime.renders == 0


def test_prune_keeps_rendering_runs_and_removes_abandoned_ones(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    prepare(course, tmp_path)
    narrate(course)
    first = project.render(course, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    runs_dir = course / f"videos/.build/{STEM}/runs"
    for name in ("r-00000000", "r-11111111"):
        (runs_dir / name).mkdir()
        (runs_dir / name / "pending.json").write_text(
            json.dumps({"stage": "render"}), encoding="utf-8"
        )
    second = project.render(course, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    review = tmp_path / "review.md"
    review.write_text("Teaching review.", encoding="utf-8")
    rendering = FileLock(str(runs_dir / "r-11111111/run.lock"), timeout=0)
    with rendering:
        with pytest.raises(CampusError, match="still rendering"):
            project.publish(
                course,
                STEM,
                "r-11111111",
                teaching_review=review,
                visual_review="performed",
            )
        result = project.prune(course, keep=1)
    runs = {path.name for path in runs_dir.iterdir()}
    assert runs == {"r-11111111", second["run"]} and first["run"] not in runs
    assert result["freed_bytes"] > 0
    cache = runs_dir.parent / "cache"
    shared = next(cache.rglob("*.mp4"))
    link = tmp_path / "retained.mp4"
    link.hardlink_to(shared)
    preview = project.prune(course, keep=1, include_current=True, preview=True)
    assert preview["candidates"] and shared.exists()
    assert preview["logical_bytes"] > preview["reclaimable_bytes"]
    removed = project.prune(course, keep=1, include_current=True)
    assert not shared.exists() and link.exists()
    assert removed["freed_bytes"] == preview["reclaimable_bytes"]
    with pytest.raises(CampusError, match="not a render run id"):
        project.recheck(course, STEM, "../plan")
    assert Storyboard.model_validate_json((course / f"videos/storyboards/{STEM}.json").read_bytes())


def test_optional_reading_does_not_change_core_video_inputs(course: Path) -> None:
    before = project.unit_locators(course, "bfs")
    payload = content_json(course)
    unit = next(unit for unit in payload["units"] if unit["key"] == "bfs")
    unit["explore"] = [
        {
            "key": "history",
            "title": "Supporting history",
            "sources": unit["sources"],
            "blocks": [
                {
                    "kind": "text",
                    "key": "context",
                    "sources": [unit["sources"][0]["key"]],
                    "paragraphs": ["A synthetic optional historical detour."],
                }
            ],
        }
    ]
    write_content(course, payload)
    after = project.unit_locators(course, "bfs")
    assert after["unit_hash"] == before["unit_hash"]
    assert after["revision"] == before["revision"]
    assert after["locators"] == before["locators"]
    assert after["formulas"] == before["formulas"]


@pytest.mark.parametrize("duration", [1.0, 0.02])
def test_contact_sheets_paginate_unique_real_frames(
    course: Path, runtime: FakeRuntime, tmp_path: Path, duration: float
) -> None:
    from tum_mcp.course.media.video_content import BeatTiming, ChapterBound, Timing

    prepare(course, tmp_path)
    board, _ = project.stored_storyboard(course, STEM)
    data = board.model_dump(mode="json")
    first = data["chapters"][0]["beats"][0]
    data["chapters"][0]["beats"] = [
        {**first, "key": f"b{index:02d}", "on_screen": []} for index in range(1, 6)
    ]
    board = Storyboard.model_validate(data)
    timings = Timing(
        video=STEM,
        storyboard_sha256="0" * 64,
        voice="silent",
        total=5 * duration,
        beats=tuple(
            BeatTiming(key=f"b{i + 1:02d}", chapter="c01", start=i * duration, duration=duration)
            for i in range(5)
        ),
    )
    bound = ChapterBound(key="c01", title="Trace", start=0, end=round(5 * duration * 30) / 30)
    sheets = project._sheets(tmp_path, board, timings, [bound], tmp_path / "python", 30)
    assert len(runtime.frame_batch_requests) == 1
    samples = [t for request in runtime.frame_requests for t in request["times"]]
    assert samples == sorted(set(samples))
    assert all(0 <= t < bound.end and t * 30 == pytest.approx(round(t * 30)) for t in samples)
    assert all(len(r["times"]) <= 12 for r in runtime.frame_requests)
    assert len(sheets) == (2 if duration == 1 else 1)


def test_pause_packet_batches_all_beats_into_one_worker_call(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    prepare(course, tmp_path)
    narrate(course)
    draft = project.render(course, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert draft["ok"]
    runtime.frame_batch_requests.clear()
    runtime.frame_requests.clear()
    packet = project.pause_packet(course, STEM, draft["run"])
    assert packet["sheets"] == 3
    assert len(runtime.frame_batch_requests) == 1
    assert len(runtime.frame_requests) == 3


def prepare_walkthrough(root: Path, tmp_path: Path, parts: int = 1, *, timed: bool = True) -> str:

    path = content_file(root, "exercises")
    data = json.loads(path.read_bytes())
    exercise = data["sets"][0]["exercises"][0]
    if parts > 1:
        exercise["parts"] = [f"({i})" for i in range(1, parts + 1)]
        answer = exercise["solution"]["answers"][0]
        exercise["solution"]["answers"] = [
            {**answer, "label": label} for label in exercise["parts"]
        ]
        path.write_text(json.dumps(data), encoding="utf-8")
    ref = {"set": data["sets"][0]["key"], "exercise": exercise["key"]}
    selection = tmp_path / "walkthrough-selection.json"
    selection.write_text(
        json.dumps(
            {
                "exercises": [
                    {"exercise": ref, "decision": "video", "reason": "Work the selected problem."}
                ]
            }
        ),
        encoding="utf-8",
    )
    plan_ = project.plan(root, selection)
    stem = next(item.stem for item in plan_.videos if hasattr(item, "exercise"))
    info = project.exercise_locators(root, f"{ref['set']}/{ref['exercise']}")
    statement = next(item for item in info["locators"] if item["kind"] == "statement")
    chapters = []
    scenes = ["from manim import *\nfrom vnotes import NotesScene\n"]
    for i, answer in enumerate(info["answers"], 1):
        chapter, screen = f"c{i:02d}", f"result-{i}"
        beats = []
        scene = [f"class {chapter.upper()}(NotesScene):", "    def construct(self):"]
        for j, kind in enumerate(("setup", "strategy", "work", "verify", "answer")):
            beat = f"b{(i - 1) * 5 + j + 1:03d}"
            beats.append(
                {
                    "key": beat,
                    "kind": kind,
                    "narration": ["The candidate cost is three."],
                    # Distinct pictures, and the working holds longest, as storyboard check asks.
                    "intent": f"Show {kind} stage {j} of the path cost for answer {i}.",
                    "pause_s": 8.5 if kind == "work" else 0,
                    "locators": [statement, answer] if kind == "answer" else [statement],
                    "on_screen": (
                        [{"key": screen, "kind": "math", "typst": "2 + 1 = 3"}]
                        if kind == "answer"
                        else []
                    ),
                }
            )
            scene.append(f'        with self.beat("{beat}"):')
            if kind == "answer":
                scene.extend(
                    [
                        "            with self.cue(1) as cue:",
                        f'                self.play(Write(self.math("{screen}")), '
                        "run_time=cue.share(0.5))",
                    ]
                )
            else:
                scene.append("            pass")
        chapters.append(
            {
                "key": chapter,
                "title": f"Part {i}",
                "answer": answer,
                "beats": beats,
            }
        )
        scenes.append("\n".join(scene) + "\n")
    board = {
        "video": stem,
        "exercise": ref,
        "exercise_hash": info["exercise_hash"],
        "title": info["title"],
        "language": "en",
        "answers": info["answers"],
        "chapters": chapters,
    }
    item = read_sources(root).get(f"exercises/{ref['set']}/{ref['exercise']}").data
    (root / "videos/storyboards").mkdir(exist_ok=True)
    (root / f"videos/storyboards/{stem}.json").write_text(
        json.dumps(leave_rest_to_page(board, item)), encoding="utf-8"
    )
    made_before(root, stem)
    folder = root / f"videos/scenes/{stem}"
    folder.mkdir(parents=True)
    (folder / "chapters.py").write_text("\n".join(scenes), encoding="utf-8")
    voice = json.loads((root / "videos/voice.json").read_bytes())
    voice["profiles"] = {
        "narrator": {"provider": "kokoro", "route": "local", "voice": "af_heart", "language": "en"}
    }
    (root / "videos/voice.json").write_text(json.dumps(voice), encoding="utf-8")
    for item in project.narration(root, stem, "narrator"):
        target = root / item["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TONE, target)
    if timed:
        project.timing(root, stem, profile="narrator", silent=False)
    return stem


@pytest.mark.parametrize("mutation", ["mixed", "missing", "reordered", "unmapped"])
def test_walkthrough_rejects_mixed_identity_or_missing_part_mapping(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
    mutation: str,
) -> None:
    from pydantic import ValidationError

    from tum_mcp.course.media.video_content import StoryboardFile

    stem = prepare_walkthrough(exercise_project, tmp_path, parts=3)
    data = json.loads((exercise_project / f"videos/storyboards/{stem}.json").read_bytes())
    match mutation:
        case "mixed":
            data["unit"] = "bfs"
        case "missing":
            data["chapters"].pop()
        case "reordered":
            data["chapters"][0]["answer"], data["chapters"][2]["answer"] = (
                data["chapters"][2]["answer"],
                data["chapters"][0]["answer"],
            )
        case "unmapped":
            data["chapters"][0]["beats"][-1]["locators"].pop()
    with pytest.raises(ValidationError):
        StoryboardFile.model_validate(data)


def test_walkthrough_exposes_the_example_and_conditions_behind_a_rule(
    exercise_project: Path,
) -> None:
    study = content_file(exercise_project, "study")
    data = json.loads(study.read_bytes())
    blocks = next(u for u in data["units"] if u["key"] == "weighted")["blocks"]
    formula = next(b for b in blocks if b.get("title") == "Keep the better distance")
    formula["key"] = "better-distance"
    study.write_text(json.dumps(data), encoding="utf-8")
    exercises = content_file(exercise_project, "exercises")
    data = json.loads(exercises.read_bytes())
    exercise = data["sets"][0]["exercises"][0]
    exercise["prerequisites"] = [
        {"unit": "weighted", "block": key, "explanation": "Compare the two distances."}
        for key in ("tentative-distance", "better-distance")
    ]
    exercises.write_text(json.dumps(data), encoding="utf-8")

    info = project.exercise_locators(exercise_project, "sheet-1/sample-relaxation")
    meaning, rule = info["prerequisites"]
    assert meaning["ref"] == "weighted/tentative-distance"
    assert "cheapest complete path" in meaning["statement"]
    assert rule["ref"] == "weighted/better-distance"
    assert rule["plain"] == formula["plain"]
    assert rule["conditions"] == formula["conditions"]
    assert "min(5, 2+1)=3" in rule["conditions"]
    assert "blocks" not in rule


def test_source_variants_do_not_collide_on_bare_keys_or_cross_course(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
) -> None:

    path = content_file(exercise_project, "exercises")
    data = json.loads(path.read_bytes())
    data["sets"][0]["exercises"][0]["key"] = "bfs"
    path.write_text(json.dumps(data), encoding="utf-8")
    selection = tmp_path / "sources.json"
    selection.write_text(
        json.dumps(
            {
                "units": [{"unit": "bfs", "decision": "video", "reason": "Concept."}],
                "exercises": [
                    {
                        "exercise": {"set": "sheet-1", "exercise": "bfs"},
                        "decision": "video",
                        "reason": "Solve the problem.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    plan_ = project.plan(exercise_project, selection)
    assert len({item.stem for item in plan_.videos}) == 2
    data["course_key"] = "another-course"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(CampusError, match="identities differ"):
        project.plan(exercise_project, selection)


def test_exercise_only_walkthrough_publishes_all_thirteen_parts(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
) -> None:
    from tum_mcp.course.media.video_content import ExerciseReceipt

    content_file(exercise_project, "study").unlink()
    stem = prepare_walkthrough(exercise_project, tmp_path, parts=13)
    assert project.check(exercise_project, stem).errors == ()
    final = project.render(
        exercise_project, stem, quality="final", jobs=2, max_minutes=None, run=None
    )
    assert final["ok"], final
    receipt = project.publish(
        exercise_project,
        stem,
        final["run"],
        teaching_review=review(tmp_path),
        visual_review="not_performed",
    )
    assert isinstance(receipt, ExerciseReceipt) and len(receipt.chapters) == 13
    assert [chapter.answer.ref for chapter in receipt.chapters] == [
        f"answers[{i}]" for i in range(13)
    ]
    assert receipt.solution_origin == "authored" and receipt.source_references
    state = project.inspect(exercise_project, verify=True)
    assert state["units"] == [] and state["exercises"][0]["published"] == "current"
    assert project.preview_index(exercise_project)["exercises"]["sheet-1/sample-relaxation"]
    assert (
        project.acknowledge(exercise_project, stem, review(tmp_path)).exercise == receipt.exercise
    )


@pytest.mark.parametrize("mutation", ["answer", "statement", "origin", "hint", "unrelated"])
def test_walkthrough_freshness_tracks_only_selected_teaching_and_provenance(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
    mutation: str,
) -> None:

    stem = prepare_walkthrough(exercise_project, tmp_path)
    final = project.render(
        exercise_project, stem, quality="final", jobs=1, max_minutes=None, run=None
    )
    project.publish(
        exercise_project,
        stem,
        final["run"],
        teaching_review=review(tmp_path),
        visual_review="not_performed",
    )
    path = content_file(exercise_project, "exercises")
    value = json.loads(path.read_bytes())
    exercise = value["sets"][0]["exercises"][0]
    match mutation:
        case "answer":
            exercise["solution"]["answers"][0]["blocks"][0]["paragraphs"][0] += " Different result."
        case "statement":
            exercise["statement"][0]["paragraphs"][0] += " With a changed given."
        case "origin":
            exercise["solution"].update(
                origin="official", official_source=exercise["sources"][0]["key"]
            )
        case "hint":
            exercise["steps"][0]["hints"][0] += " A reminder."
        case "unrelated":
            value["sets"][0]["exercises"][1]["statement"][0]["paragraphs"][0] += " A caveat."
    path.write_text(json.dumps(value), encoding="utf-8")
    status = project.inspect(exercise_project, stem=stem)["exercises"][0]["published"]
    expected = (
        "current"
        if mutation in {"hint", "unrelated"}
        else ("source_changed" if mutation == "origin" else "teaching_changed")
    )
    assert status == expected
    if mutation in {"answer", "statement"}:
        with pytest.raises(CampusError, match="storyboard|changed"):
            project.publish(
                exercise_project,
                stem,
                final["run"],
                teaching_review=review(tmp_path),
                visual_review="not_performed",
            )


def test_walkthrough_used_prerequisite_and_removed_target_are_not_silently_rebound(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
) -> None:

    stem = prepare_walkthrough(exercise_project, tmp_path)
    board_path = exercise_project / f"videos/storyboards/{stem}.json"
    board = json.loads(board_path.read_bytes())
    info = project.exercise_locators(exercise_project, "sheet-1/sample-relaxation")
    prerequisite = next(item for item in info["locators"] if item["kind"] == "prerequisite")
    board["chapters"][0]["beats"][0]["locators"].append(prerequisite)
    board_path.write_text(json.dumps(board), encoding="utf-8")
    made_before(exercise_project, stem)  # an edited fixture is still a project made before
    project.timing(exercise_project, stem, profile="narrator", silent=False)
    final = project.render(
        exercise_project, stem, quality="final", jobs=1, max_minutes=None, run=None
    )
    project.publish(
        exercise_project,
        stem,
        final["run"],
        teaching_review=review(tmp_path),
        visual_review="not_performed",
    )
    study = content_file(exercise_project, "study")
    data = json.loads(study.read_bytes())
    next(u for u in data["units"] if u["key"] == "weighted")["summary"] += " A new condition."
    study.write_text(json.dumps(data), encoding="utf-8")
    assert (
        project.inspect(exercise_project, stem=stem)["exercises"][0]["published"]
        == "teaching_changed"
    )
    with pytest.raises(CampusError, match="changed"):
        project.acknowledge(exercise_project, stem, review(tmp_path))
    path = content_file(exercise_project, "exercises")
    data = json.loads(path.read_bytes())
    data["sets"][0]["exercises"].pop(0)
    path.write_text(json.dumps(data), encoding="utf-8")
    assert project.inspect(exercise_project)["orphaned_exercises"] == ["sheet-1/sample-relaxation"]
    with pytest.raises(CampusError, match="removed or moved"):
        project.check(exercise_project, stem)


def test_walkthrough_rejects_changed_source_bytes(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
) -> None:
    from tum_mcp.course.project.store import load_state

    stem = prepare_walkthrough(exercise_project, tmp_path)
    info = project.exercise_locators(exercise_project, "sheet-1/sample-relaxation")
    source_key = info["source_references"][0]["key"]
    material = next(
        r for r in load_state(exercise_project).resources if r.resource.key == source_key
    )
    path = exercise_project / material.path
    path.write_bytes(path.read_bytes() + b"\nchanged")
    with pytest.raises(CampusError, match="Source material.*changed"):
        project.check(exercise_project, stem)


def test_published_video_review_identity_survives_pruned_caches_and_detects_changed_bytes(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
) -> None:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.store import load_state

    stem = prepare_walkthrough(exercise_project, tmp_path)
    final = project.render(
        exercise_project, stem, quality="final", jobs=1, max_minutes=None, run=None
    )
    project.publish(
        exercise_project,
        stem,
        final["run"],
        teaching_review=review(tmp_path),
        visual_review="not_performed",
    )
    state, content = load_state(exercise_project), read_content(exercise_project)
    first = discover(exercise_project, state, content)
    assert not first.invalid and not first.items[0].stale and not first.items[0].technical
    assert first.items[0].profile == "exercise"
    assert first.items[0].structure["targets"] == ["exercises/sheet-1/sample-relaxation"]
    timing = project.load_timing(
        exercise_project,
        stem,
        (exercise_project / f"videos/storyboards/{stem}.json").read_bytes(),
    )
    cue = timing.beats[0].cues[0]
    assert cue.start < runtime.assembly_requests[-1]["poster_at"] < cue.end
    shutil.rmtree(exercise_project / "videos/.build")
    assert discover(exercise_project, state, content).items[0].revision == first.items[0].revision
    track = exercise_project / f"videos/tracks/{stem}.mp4"
    data = track.read_bytes()
    track.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    corrupted = discover(exercise_project, state, content)
    assert corrupted.invalid and not corrupted.items and f"video/{stem}" in corrupted.known


def test_media_discovery_cannot_count_a_stem_reassigned_to_another_source_as_complete(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
) -> None:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.workflow import tasks

    stem = prepare_walkthrough(exercise_project, tmp_path)
    final = project.render(
        exercise_project, stem, quality="final", jobs=1, max_minutes=None, run=None
    )
    project.publish(
        exercise_project,
        stem,
        final["run"],
        teaching_review=review(tmp_path),
        visual_review="not_performed",
    )
    path = exercise_project / "videos/plan.json"
    plan = json.loads(path.read_bytes())
    plan["videos"][0] = {
        "unit": "bfs",
        "stem": stem,
        "decision": "video",
        "reason": "Different source.",
    }
    path.write_text(json.dumps(plan), encoding="utf-8")
    found = discover(exercise_project, load_state(exercise_project), read_content(exercise_project))
    assert found.pending == [{"item": f"video/{stem}", "source": "study/bfs", "reason": "changed"}]
    assert found.items[0].structure["targets"] == ["exercises/sheet-1/sample-relaxation"]
    tasks.begin(exercise_project, None, owner="test", media=(f"video/{stem}",))
    with pytest.raises(CampusError, match=r"current plan changed \(study/bfs\)"):
        tasks.finish(exercise_project, owner="test")


def test_unpublished_plan_target_removed_from_the_source_is_not_new_work(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
) -> None:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.store import load_state

    stem = prepare_walkthrough(exercise_project, tmp_path)
    path = content_file(exercise_project, "exercises")
    data = json.loads(path.read_bytes())
    group = next(group for group in data["sets"] if group["key"] == "sheet-1")
    group["exercises"] = [
        exercise for exercise in group["exercises"] if exercise["key"] != "sample-relaxation"
    ]
    path.write_text(json.dumps(data), encoding="utf-8")
    found = discover(exercise_project, load_state(exercise_project), read_content(exercise_project))
    assert not found.invalid
    assert found.pending == [
        {
            "item": f"video/{stem}",
            "source": "exercises/sheet-1/sample-relaxation",
            "reason": "removed",
        }
    ]


@pytest.mark.parametrize(
    "failure", ["index", "bounds", "mapping", "duration", "snapshot", "review_map"]
)
def test_published_chapters_and_input_snapshots_are_not_unchecked_declarations(
    exercise_project: Path,
    runtime: FakeRuntime,
    tmp_path: Path,
    failure: str,
) -> None:
    import hashlib

    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.store import load_state

    stem = prepare_walkthrough(exercise_project, tmp_path, parts=2)
    final = project.render(
        exercise_project, stem, quality="final", jobs=1, max_minutes=None, run=None
    )
    project.publish(
        exercise_project,
        stem,
        final["run"],
        teaching_review=review(tmp_path),
        visual_review="not_performed",
    )
    path = exercise_project / "videos/manifest.json"
    manifest = json.loads(path.read_bytes())
    receipt = manifest["videos"][stem]
    original = discover(
        exercise_project, load_state(exercise_project), read_content(exercise_project)
    ).items[0]
    match failure:
        case "index":
            index = exercise_project / "videos" / receipt["files"]["chapter_index"]["path"]
            value = json.loads(index.read_bytes())
            value[0]["title"] = "Changed independently"
            data = json.dumps(value).encode()
            index.write_bytes(data)
            receipt["files"]["chapter_index"].update(
                sha256=hashlib.sha256(data).hexdigest(), size=len(data)
            )
        case "bounds":
            receipt["chapters"][1]["start"] = 0
        case "mapping":
            receipt["chapters"][1]["answer"] = receipt["answers"][0]
        case "duration":
            receipt["duration"] = 0
        case "snapshot":
            receipt["voice_profile"] = None
            receipt["assets_sha256"] = None
            receipt["beats"] = []
        case "review_map":
            receipt["beats"][0]["cues"][0]["text"] += " Changed mapping."
    path.write_text(json.dumps(manifest), encoding="utf-8")
    found = discover(exercise_project, load_state(exercise_project), read_content(exercise_project))
    if failure == "review_map":
        assert not found.invalid
        assert found.items[0].artifact_sha256 == original.artifact_sha256
        assert found.items[0].revision != original.revision
    elif failure == "snapshot":
        assert set(found.items[0].technical) == {
            "snapshot.voice",
            "snapshot.assets",
            "snapshot.beats",
        }
    else:
        assert found.invalid and not found.items


def test_plan_registers_only_selected_series(course, tmp_path, monkeypatch, capsys):
    from tum_mcp.course.media import video_cli
    from tum_mcp.course.workflow.tasks import Task

    monkeypatch.setattr(video_cli, "require_video_notes", lambda: None)
    path = tmp_path / "selection.json"
    for unit, parts in [("dfs", 1), ("bfs", 2)]:
        path.write_text(
            json.dumps(
                {"units": [dict(unit=unit, parts=parts, decision="video", reason="Trace it.")]}
            )
        )
        video_cli.plan(course, path)
        report = json.loads(capsys.readouterr().out)
        selected = ["video/" + item["stem"] for item in report["videos"] if item["unit"] == unit]
        assert report["media_refs"] == selected and len(selected) == parts
        assert (
            report["next_action"].count("--media ") == parts
            and "--owner OWNER" in report["next_action"]
        )
    assert len(Task(owner="test", media=tuple(f"audio/{i}" for i in range(41))).media) == 41


def test_legacy_recording_requires_proof_for_a_practice_only_edit(
    course: Path, runtime: FakeRuntime, tmp_path: Path
) -> None:
    from tum_mcp.course.app import ask_edits

    prepare(course, tmp_path)
    narrate(course)
    final = project.render(course, STEM, quality="final", jobs=1, max_minutes=None, run=None)
    project.publish(
        course, STEM, final["run"], teaching_review=review(tmp_path), visual_review="not_performed"
    )
    manifest = course / "videos/manifest.json"
    value = json.loads(manifest.read_bytes())
    recording = value["videos"][STEM]
    del recording["lesson_revision"], recording["question_keys"]
    manifest.write_text(json.dumps(value), encoding="utf-8")
    data = content_json(course)
    unit = data["units"][1]
    before = json.dumps(unit).encode()
    unit["questions"].append({**unit["questions"][0], "key": "extra-practice"})
    write_content(course, data)

    def compatible() -> bool:
        return "compatibleRevision" in project.preview_index(course)["videos"]["bfs"]

    assert not compatible()
    ask_edits.record(course, {"app/study/units/bfs.json": (before, json.dumps(unit).encode())})
    assert compatible()
    unit["questions"][0]["prompt"] += " Different case."
    write_content(course, data)
    assert not compatible()


def test_ask_rerecords_video_at_the_planned_sentence_speed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runtime: FakeRuntime
) -> None:
    import video_native_fixture as fixture

    from tum_mcp.course.media import audio_tts

    runtime.seconds = 2.8
    root = fixture.course(tmp_path, fixture.SCENE)
    voice = root / "videos/voice.json"
    profiles = json.loads(voice.read_bytes())
    profiles["profiles"]["local"] = {
        "provider": "Kokoro",
        "route": "local",
        "language": "en",
        "voice": "af_heart",
        "settings": {"speed": 0.87, "adaptive_pacing": True},
    }
    voice.write_text(json.dumps(profiles), encoding="utf-8")
    path = root / f"videos/storyboards/{STEM}.json"
    story = json.loads(path.read_bytes())
    story["chapters"][0]["beats"][0]["speech_speed"] = 0.78
    path.write_text(json.dumps(story), encoding="utf-8")
    plan = project.narration(root, STEM, "local")
    for line in plan[1:]:
        shutil.copyfile(TONE, root / line["file"])
    recorded = []

    def worker(_python: Path, job: dict) -> None:
        for item in job["items"]:
            recorded.append((Path(item["cache_path"]), item["speed"]))
            shutil.copyfile(TONE, item["cache_path"])

    monkeypatch.setattr(audio_tts, "_resolve_kokoro_assets", lambda _: (TONE, TONE, None))
    monkeypatch.setattr(audio_tts, "_find_kokoro_python", lambda: tmp_path / "python")
    monkeypatch.setattr(audio_tts, "_run_kokoro_worker", worker)
    audio_tts.synthesize_video(root, STEM, "local", project.load_voice(root).profiles["local"])
    assert recorded == [(root / plan[0]["file"], 0.78)]


def test_ask_edits_one_video_label_and_restores_the_bundle(
    built_project: Path,
    tmp_path: Path,
    runtime: FakeRuntime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from uuid import uuid4

    import video_native_fixture as fixture

    from tum_mcp.course.app import ask_media as edits
    from tum_mcp.course.app.ask_context import MediaContext
    from tum_mcp.course.media import listening

    runtime.seconds = 2.8
    stem = fixture.STEM
    root = fixture.course(tmp_path, fixture.SCENE)
    shutil.copytree(built_project, root, dirs_exist_ok=True)
    summary = (
        "The starting node is identified before the frontier expands. The diagram shows "
        "the layer being added and the queue operation is visible in the code."
    )

    def reviewer(_root: Path, _prompt: str) -> dict:
        return {
            "pause": [
                {"beat": b, "sentence": 1, "shown": True, "operation": "Trace frontier"}
                for b in ("b02", "b03")
            ],
            "viewer": [],
            "summary": summary,
        }

    final = project.render(root, stem, quality="final", jobs=1, max_minutes=None, run=None)
    assert final["ok"], final
    run = final["run"]
    project.fresh_review(root, stem, run, reviewer=reviewer)
    review_path = tmp_path / "teaching.md"
    review_path.write_text(
        f"{run}\n# Pause test\n{summary}\n# First-time viewer\n{summary}", encoding="utf-8"
    )
    receipt = project.publish(
        root, stem, run, teaching_review=review_path, visual_review="performed"
    )
    words = []
    for beat in receipt.beats:
        for cue in beat.cues:
            spoken = cue.text.split()
            step = (cue.end - cue.start) / len(spoken)
            words.extend(
                {"word": word, "start": cue.start + i * step, "end": cue.start + (i + 0.8) * step}
                for i, word in enumerate(spoken)
            )
    monkeypatch.setattr(listening, "_recognize", lambda *_: (words, receipt.duration))
    monkeypatch.setattr(edits, "_reviewer", lambda _: reviewer)
    old = edits._receipts(root, "videos")[stem]
    media = MediaContext(
        kind="video", stem=stem, time_s=receipt.beats[0].cues[0].start, revision=edits.revision(old)
    )
    target = edits.targets(root, media)
    assert target["options"]["screen/start"]["old"] == "s"
    assert "screen/rule" not in target["options"]
    chat = uuid4()
    key = edits.propose(
        root,
        chat,
        "codex",
        target,
        json.dumps({"target": "screen/start", "replacement": "Start", "review": summary}),
    )
    edits._run(root, edits._job(root, key))
    status = edits.action(root, chat, key, "status")
    assert status["phase"] == "Ready", status["error"]
    changed = edits._receipts(root, "videos")[stem]
    assert changed["inputs"]["storyboard"] != old["inputs"]["storyboard"]
    assert changed["inputs"]["scene"] == old["inputs"]["scene"]
    assert changed["beats"][0]["cues"] == old["beats"][0]["cues"]
    assert edits.action(root, chat, key, "undo")["phase"] == "Undone"
    assert edits._receipts(root, "videos")[stem] == old
