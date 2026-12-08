import json
import math
import os
import shlex
import shutil
import struct
import subprocess
import wave
from collections.abc import Callable
from pathlib import Path

import pytest
from documents import content_file

from tum_mcp.course.media import video_project as project
from tum_mcp.course.media import video_runtime
from tum_mcp.errors import CampusError

FIXTURES = Path(__file__).parents[1] / "fixtures"
STEM = "01_follow-the-frontier"
SCENE = """from manim import *
from vnotes import NotesScene


class C01(NotesScene):
    def construct(self):
        with self.beat("b01") as b:
            node = Circle(radius=2.1, color=self.color("accent")).shift(DOWN * 0.9 + LEFT * 2.5)
            label = self.label("start").move_to(node)
            with self.cue(1) as cue:
                self.play(Create(node), FadeIn(label), run_time=cue.share(0.5))
            with self.cue(2) as cue:
                expected = self.beat_timing["b01"]["cues"][1]["start"] - self.chapter_start
                assert abs(self.time - expected) <= 1 / 15
                self.play(Indicate(node), run_time=cue.share(0.5))
        with self.beat("b02") as b:
            formula = self.math("rule").to_edge(UP, buff=1)
            names = self.legend("u", "v").to_edge(RIGHT, buff=0.8)
            self.play(Write(formula), FadeIn(names),
                      node.animate.set_fill(self.color("active"), opacity=1),
                      label.animate.set_color(self.color("active_ink")), run_time=b.share(0.25))
            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))


class C02(NotesScene):
    def construct(self):
        with self.beat("b03") as b:
            code = self.code("trace").to_edge(LEFT, buff=1)
            assert len(code) == 4 and code[3].get_left()[0] > code[2].get_left()[0] + 0.3
            assert code[1].get_center()[1] < code[0].get_center()[1]
            self.play(FadeIn(code), run_time=b.share(0.37))
            self.play(Indicate(code[3]), run_time=b.share(0.21))
        with self.beat("b04"):
            pass
"""

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_VIDEO_RENDER_INTEGRATION") != "1",
    reason="Installs the optional render runtime; select it explicitly.",
)


def speech_like(path: Path, seconds: float) -> None:
    rate = 24000
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        frames = bytearray()
        for index in range(int(rate * seconds)):
            envelope = 0.5 + 0.5 * math.sin(2 * math.pi * 3 * index / rate)
            value = 0.3 * envelope * math.sin(2 * math.pi * 180 * index / rate)
            frames += struct.pack("<h", int(value * 32767))
        stream.writeframes(bytes(frames))


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("video-runtime")
    previous = os.environ.get("TUM_MCP_DATA_DIR")
    os.environ["TUM_MCP_DATA_DIR"] = str(folder)
    try:
        status = video_runtime.status()
        if status.missing:
            pytest.fail("Render prerequisites missing: " + "; ".join(status.commands))
        assert video_runtime.install().installed
        yield folder
    finally:
        if previous is None:
            os.environ.pop("TUM_MCP_DATA_DIR", None)
        else:
            os.environ["TUM_MCP_DATA_DIR"] = previous


@pytest.fixture(autouse=True)
def installed_data(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The shared isolated profile must not hide this module's installed runtime."""
    if "installed" in request.fixturenames:
        monkeypatch.setenv("TUM_MCP_DATA_DIR", str(request.getfixturevalue("installed")))


def course(tmp_path: Path, scene: str, edit: Callable[[dict], None] | None = None) -> Path:
    root = tmp_path / "course"
    (root / "app").mkdir(parents=True)
    content_file(root, "study").write_bytes((FIXTURES / "course_app/content.json").read_bytes())
    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps(
            {"units": [{"unit": "bfs", "decision": "video", "reason": "Trace.", "parts": 2}]}
        ),
        encoding="utf-8",
    )
    project.plan(root, selection)
    info = project.unit_locators(root, "bfs")
    refs = {item["ref"]: item for item in info["locators"]}
    code_block = next(item["ref"] for item in info["locators"] if "code:" in item["preview"])

    def locator(ref: str) -> dict:
        return {key: refs[ref][key] for key in ("kind", "ref", "fingerprint")}

    objective = json.loads((content_file(root, "study")).read_text(encoding="utf-8"))["units"][1][
        "objectives"
    ][0]
    board = {
        "video": STEM,
        "rules": 2,
        "symbols": [
            {"name": "d", "typst": "d", "meaning": "Depth of a node"},
            {"name": "u", "typst": "u", "meaning": "The node being expanded"},
            {"name": "v", "typst": "v", "meaning": "A neighbour seen for the first time"},
        ],
        "unit": "bfs",
        "unit_hash": info["unit_hash"],
        "title": "Follow the frontier",
        "language": "en",
        "objectives": [objective["key"]],
        "chapters": [
            {
                "key": "c01",
                "title": "Start",
                "beats": [
                    {
                        "key": "b01",
                        "kind": "overview",
                        "narration": [
                            "The search starts at one node and looks outward.",
                            "This is the starting node.",
                        ],
                        "intent": "Start node.",
                        "locators": [locator("summary"), locator(objective["key"])],
                        "on_screen": [{"key": "start", "kind": "label", "text": "s"}],
                    },
                    {
                        "key": "b02",
                        "kind": "mechanism",
                        "point": "Discovery order",
                        "narration": [
                            "Which node joins the frontier next, before we go any deeper?"
                        ],
                        "intent": "Show the rule.",
                        "locators": [locator(code_block)],
                        # The viewer predicts which node the queue gives next; b03 shows it.
                        "predict": True,
                        "pause_s": 3,
                        "on_screen": [
                            {"key": "rule", "kind": "math", "typst": "d(v) = d(u) + 1", "cue": 1}
                        ],
                    },
                ],
            },
            {
                "key": "c02",
                "title": "Code",
                "beats": [
                    {
                        "key": "b03",
                        "kind": "mechanism",
                        "point": "The queue gives the oldest node",
                        "narration": ["The queue keeps the frontier in order."],
                        "intent": "Show code.",
                        "layout_waiver": "Plumbing fixture: four short lines of code.",
                        "locators": [locator(code_block)],
                        "on_screen": [
                            {
                                "key": "trace",
                                "kind": "code",
                                "language": "python",
                                "code": (
                                    "queue = deque([s])\n\nwhile queue:\n"
                                    '    u = queue.popleft()  # "next"'
                                ),
                            }
                        ],
                    },
                    {
                        "key": "b04",
                        "kind": "recap",
                        "narration": ["So the oldest node always comes out first."],
                        "intent": "Close on the order rule.",
                        "locators": [locator(code_block)],
                    },
                ],
            },
        ],
    }
    from test_video_pipeline import leave_rest_to_page

    from tum_mcp.course.app.build import read_content

    unit = next(item for item in read_content(root).units if item.key == "bfs")
    (root / "videos/storyboards").mkdir()
    board = leave_rest_to_page(board, unit)
    for item in board["left_to_page"]:
        item["part"] = 2  # the second video of the unit's series teaches the rest
    if edit is not None:
        edit(board)
    (root / f"videos/storyboards/{STEM}.json").write_text(json.dumps(board), encoding="utf-8")
    (root / f"videos/scenes/{STEM}").mkdir(parents=True)
    (root / f"videos/scenes/{STEM}/chapters.py").write_text(scene, encoding="utf-8")
    voice = json.loads((root / "videos/voice.json").read_text(encoding="utf-8"))
    voice["profiles"] = {
        "tone": {"provider": "synthetic", "route": "test", "voice": "tone", "language": "en"}
    }
    (root / "videos/voice.json").write_text(json.dumps(voice), encoding="utf-8")
    speak(root)
    project.timing(root, STEM, profile="tone", silent=False)
    return root


# Reading time is earned with explanation, not silence (pace.hold allows 2 s after a beat).
EXPLAINED = [
    "Each round of the search looks exactly one layer further out from the start.",
    "So a node that sits closer to the start is always reached before a farther one.",
]


def speak(root: Path) -> None:
    """Synthetic speech for every narration sentence that has none yet."""
    for item in project.narration(root, STEM, "tone"):
        target = root / item["file"]
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            speech_like(target, len(item["text"].split()) / 2.2)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_real_render_mixes_checks_and_publishes(
    installed: Path, tmp_path: Path, theme: str
) -> None:
    root = course(tmp_path, SCENE)
    style_path = root / "videos/style.json"
    style = json.loads(style_path.read_bytes())
    style["theme"] = theme
    style_path.write_text(json.dumps(style), encoding="utf-8")
    draft = project.render(root, STEM, quality="draft", jobs=2, max_minutes=None, run=None)
    assert draft["ok"], draft
    final = project.render(root, STEM, quality="final", jobs=2, max_minutes=None, run=None)
    assert final["ok"], final
    probe = json.loads(
        (root / f"videos/.build/{STEM}/runs/{final['run']}/probe.json").read_text(encoding="utf-8")
    )
    assert probe["width"] == 1920 and abs(probe["loudness_lufs"] + 16) <= 1
    assert abs(probe["audio_duration"] - probe["video_duration"]) <= 0.1
    # Beat padding and per-chapter frame counts must add up to the timing, frame for frame.
    timing = json.loads((root / f"videos/.build/{STEM}/timing.json").read_text(encoding="utf-8"))
    assert probe["video_duration"] == pytest.approx(round(timing["total"] * 30) / 30, abs=1e-3)
    review = tmp_path / "review.md"
    review.write_text("Synthetic narration; every beat traced.\n", encoding="utf-8")
    # The current rules publish only with a fresh pause test and first-time viewer pass.
    with pytest.raises(CampusError, match="Pause test"):
        project.publish(
            root, STEM, final["run"], teaching_review=review, visual_review="not_performed"
        )
    packet = project.pause_packet(root, STEM, final["run"])
    folder = root / packet["packet"]
    # Every beat, so the newcomer pass reads overviews and definitions; working beats marked.
    items = (folder / "items.md").read_text()
    assert packet["sheets"] == len(list(folder.glob("*.png"))) >= 4
    assert "## b01 (b01.png)" in items and "## b03 (b03.png, working)" in items
    assert "- S1: Which node joins the frontier next" in items
    review.write_text(
        # The pause test ran on the draft run, whose content the final run renders again.
        f"Synthetic narration; every beat traced. Run {draft['run']}.\n\n## Pause test\n\n"
        "A fresh reviewer read both sheets: the rule is written as its sentence ends and the "
        "code is on screen when the queue is named. Nothing needed changing.\n",
        encoding="utf-8",
    )
    with pytest.raises(CampusError, match="First-time viewer"):
        project.publish(
            root, STEM, final["run"], teaching_review=review, visual_review="not_performed"
        )

    # The fresh review is run and recorded by the harness, on the draft with the same content;
    # a stand-in checker command answers here instead of a model.
    def checker(judged: list[str]) -> str:
        pause = [
            {"beat": key.split()[0], "sentence": int(key.split()[1][1:]), "shown": True}
            for key in judged
        ]
        answer = json.dumps({"pause": pause, "viewer": [], "summary": "Fine."})
        return f"python3 -c {shlex.quote(f'print({answer!r})')}"

    # A reviewer that could not open the packet judged nothing; its empty lists are no pass.
    sentences = packet["working_sentences"]
    with pytest.raises(CampusError, match=f"judged 0 of {len(sentences)}"):
        project.fresh_review(root, STEM, draft["run"], command=checker([]))
    assert not (project._run_folder(root, STEM, draft["run"]) / "fresh-review.json").exists()
    checked = project.fresh_review(root, STEM, draft["run"], command=checker(sentences))
    assert checked["sentences_not_shown"] == 0 and checked["review"].endswith("fresh-review.json")
    review.write_text(
        review.read_text(encoding="utf-8") + "\n## First-time viewer\n\n"
        "d, u and v are named by the legend and the label before b02 uses them; the queue is "
        "shown as code before the recap says it.\n",
        encoding="utf-8",
    )
    receipt = project.publish(
        root, STEM, final["run"], teaching_review=review, visual_review="not_performed"
    )
    assert receipt.duration == pytest.approx(probe["video_duration"])


def test_transient_rich_speech_stays_below_the_decoded_true_peak_ceiling(
    installed: Path, tmp_path: Path
) -> None:
    # Actual synthetic speech from the gallery recipe exposes AAC transient overshoot
    # that the sinusoidal codec fixture cannot. No course or account data is used.
    speech = FIXTURES / "video/speech.wav"
    measured = video_runtime.call_worker({"action": "measure", "files": [str(speech)]})
    duration = measured["durations"][str(speech)]
    result = video_runtime.call_worker(
        {
            "action": "assemble",
            "quality": "draft",
            "chapters": [{"file": str(FIXTURES / "video/clip.mp4"), "frames": 30}] * 7,
            "audio": [{"file": str(speech), "start": 0, "end": duration}],
            "output": str(tmp_path / "speech.mp4"),
            "poster": str(tmp_path / "poster.jpg"),
            "poster_at": 0,
        },
        timeout=180,
    )
    assert result["ok"], result
    assert result["probe"]["true_peak_dbtp"] <= -1.5
    assert abs(result["probe"]["loudness_lufs"] + 16) <= 1


def test_audio_track_embeds_chapters_at_the_loudness_target(
    installed: Path, tmp_path: Path
) -> None:
    speech = FIXTURES / "video/speech.wav"
    duration = video_runtime.call_worker({"action": "measure", "files": [str(speech)]})[
        "durations"
    ][str(speech)]
    total = 2 * duration + 1.5
    result = video_runtime.call_worker(
        {
            "action": "track",
            "audio": [
                {"file": str(speech), "start": 0.4, "end": 0.4 + duration},
                {"file": str(speech), "start": duration + 1.1, "end": 2 * duration + 1.1},
            ],
            "total": total,
            "output": str(tmp_path / "track.m4a"),
            "chapters": [
                {"title": "First", "start": 0, "end": duration + 0.9},
                {"title": "Second", "start": duration + 0.9, "end": total},
            ],
            "tags": {"title": "Revision", "artist": "Synthetic narration"},
        },
        timeout=180,
    )
    probe = result["probe"]
    assert probe["audio_codec"] == "aac" and "m4a" in probe["container"].split(",")
    assert [mark["title"] for mark in probe["chapters"]] == ["First", "Second"]
    assert abs(probe["audio_duration"] - total) <= 0.15
    assert abs(probe["loudness_lufs"] + 16) <= 1 and probe["true_peak_dbtp"] <= -1.5
    assert probe["tags"]["title"] == "Revision"


def test_labels_wrap_at_measured_width_without_shrinking_the_type(
    installed: Path, tmp_path: Path
) -> None:
    wrapped = SCENE.replace(
        'label = self.label("start").move_to(node)',
        'label = self.label("start", width=3.2).move_to(node)\n'
        '            natural = self.label("start")\n'
        "            assert label.width <= 3.22\n"
        "            assert label.height > natural.height * 1.5\n"
        "            assert label.vnotes_font == natural.vnotes_font == 32",
    )
    root = course(tmp_path, wrapped)
    path = root / f"videos/storyboards/{STEM}.json"
    board = json.loads(path.read_bytes())
    board["chapters"][0]["beats"][0]["on_screen"][0]["text"] = (
        "Wrap the explanation onto readable lines without making its letters smaller."
    )
    path.write_text(json.dumps(board), encoding="utf-8")
    speak(root)
    project.timing(root, STEM, profile="tone", silent=False)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert result["ok"], result
    assert not [i for i in result["layout"] if not i["rule"].endswith(".waived")]


SLIDES = """from manim import *
from vnotes import NotesScene


class C01(NotesScene):
    def construct(self):
        with self.beat("b01") as b:
            start = self.label("start")
            self.play(FadeIn(start), run_time=b.share(0.3))
        with self.beat("b02") as b:
            first = self.label("first")
            frame = SurroundingRectangle(first)
            self.play(FadeOut(start), FadeIn(first), Create(frame), run_time=b.share(0.3))
        with self.beat("b03") as b:
            BODY


class C02(NotesScene):
    def construct(self):
        with self.beat("b04") as b:
            self.play(FadeIn(self.code("trace")), run_time=b.share(0.3))
        with self.beat("b05"):
            pass
"""


def slides(tmp_path: Path, body: str) -> Path:
    root = course(tmp_path, SLIDES.replace("BODY", body))
    path = root / f"videos/storyboards/{STEM}.json"
    board = json.loads(path.read_bytes())
    first, second = board["chapters"]
    locators = first["beats"][1]["locators"]
    first["beats"][1]["on_screen"] = [{"key": "first", "kind": "label", "text": "Queue"}]
    first["beats"].append(
        {
            "key": "b03",
            "kind": "mechanism",
            "point": "Discovery order",
            "narration": ["Each layer is discovered before the next one."],
            "intent": "Compare layers.",
            "locators": locators,
            "on_screen": [
                {"key": "near", "kind": "label", "text": "Layer one"},
                {"key": "far", "kind": "label", "text": "Layer two"},
            ],
        }
    )
    second["beats"][0]["key"] = "b04"
    second["beats"][1]["key"] = "b05"
    path.write_text(json.dumps(board), encoding="utf-8")
    for item in project.narration(root, STEM, "tone"):
        target = root / item["file"]
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            speech_like(target, len(item["text"].split()) / 2.2)
    project.timing(root, STEM, profile="tone", silent=False)
    return root


def test_label_slides_are_reported_and_a_grid_is_a_drawing(installed: Path, tmp_path: Path) -> None:
    replaced = (
        'later = self.label("near")\n'
        "            self.play(FadeOut(first, frame), FadeIn(later), run_time=b.share(0.3))"
    )
    result = project.render(
        slides(tmp_path, replaced), STEM, quality="draft", jobs=1, max_minutes=None, run=None
    )
    rules = {(issue["beat"], issue["rule"]) for issue in result["layout"]}
    assert {("b02", "visual.text_only"), ("b03", "visual.text_only")} <= rules
    assert ("b03", "visual.no_thread") in rules
    assert not result["ok"]
    shutil.rmtree(tmp_path / "course")
    grid = (
        'table = self.grid([["near"], ["far"]]).shift(RIGHT * 3)\n'
        "            assert table.cell(0, 0).get_top()[1] > table.cell(1, 0).get_top()[1]\n"
        "            left = [table.cell(row, 0).get_left()[0] for row in (0, 1)]\n"
        "            assert abs(left[0] - left[1]) < 1e-6\n"
        "            band = table.highlight(1)\n"
        "            self.play(FadeIn(table), FadeIn(band), run_time=b.share(0.3))"
    )
    result = project.render(
        slides(tmp_path, grid), STEM, quality="draft", jobs=1, max_minutes=None, run=None
    )
    slides_only = [i["beat"] for i in result["layout"] if i["rule"].startswith("visual.")]
    assert slides_only == ["b02"]


def test_real_probe_reports_overlap_and_overrun(installed: Path, tmp_path: Path) -> None:
    overlap = (
        SCENE.replace(
            'label = self.label("start").move_to(node)',
            'label = self.label("start").move_to(node)\n'
            '            self.add(self.math("rule").move_to(node))',
        )
        .replace('formula = self.math("rule").to_edge(UP, buff=1)', "formula = Dot()")
        .replace('self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))', "pass")
    )
    root = course(tmp_path, overlap)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result["ok"]
    assert any(issue["rule"] == "layout.overlap" for issue in result["layout"])
    slow = SCENE.replace("run_time=b.share(0.37)", "run_time=b.duration + 2")
    shutil.rmtree(tmp_path / "course")
    root = course(tmp_path, slow)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result["ok"]
    assert "past the narration" in json.dumps(result["failures"])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("self.cue(1)", "self.cue(3)"), "literal sentence index"),
        (("self.cue(2)", "self.cue(1)"), "out of order"),
        (("run_time=cue.share(0.5)", "run_time=cue.duration + 1"), "past cue 1"),
        (('with self.beat("b01") as b:', "with self.cue(1) as b:"), "enclosing beat"),
    ],
)
def test_sentence_cue_failures_are_precise(
    installed: Path, tmp_path: Path, change: tuple[str, str], message: str
) -> None:
    root = course(tmp_path, SCENE.replace(*change, 1))
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result["ok"]
    assert message in json.dumps(result)


def test_exercise_source_uses_the_same_native_worker_without_study(
    installed: Path,
    exercise_project: Path,
    tmp_path: Path,
) -> None:
    from test_video_pipeline import made_before, prepare_walkthrough

    content_file(exercise_project, "study").unlink()
    stem = prepare_walkthrough(exercise_project, tmp_path, parts=2, timed=False)
    path = exercise_project / f"videos/storyboards/{stem}.json"
    board = json.loads(path.read_bytes())
    for chapter in board["chapters"]:
        for beat in chapter["beats"]:
            beat["layout_waiver"] = "Plumbing fixture: its beats deliberately draw nothing."
    path.write_text(json.dumps(board), encoding="utf-8")
    made_before(exercise_project, stem)  # the edited revision is still a project made before
    for item in project.narration(exercise_project, stem, "narrator"):
        speech_like(exercise_project / item["file"], 2.0)
    project.timing(exercise_project, stem, profile="narrator", silent=False)
    final = project.render(
        exercise_project,
        stem,
        quality="final",
        jobs=2,
        max_minutes=None,
        run=None,
    )
    assert final["ok"], final
    review = tmp_path / "exercise-review.md"
    review.write_text("Synthetic source and measured cues checked; no speech-quality claim.")
    receipt = project.publish(
        exercise_project,
        stem,
        final["run"],
        teaching_review=review,
        visual_review="not_performed",
    )
    assert len(receipt.answers) == 2 and receipt.chapters[1].answer.ref == "answers[1]"


def test_named_symbols_and_a_board_pass_where_a_bare_formula_is_reported(
    installed: Path, tmp_path: Path
) -> None:
    # The December 2026 course videos showed whole formulas while the voice named their
    # terms. The trace sees a formula written in, its unnamed symbol and nothing pointed at.
    root = course(tmp_path, SCENE)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert result["ok"], result.get("check")
    assert result["teaching"]["symbols_named_first"] == 3
    assert result["teaching"]["formula_beats_pointed"] == 1
    shutil.rmtree(tmp_path / "course")
    bare = SCENE.replace('self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))', "pass")
    bare = bare.replace(
        'node = Circle(radius=2.1, color=self.color("accent")).shift(DOWN * 0.9 + LEFT * 2.5)',
        'node = Square(side_length=4.2, color=self.color("accent")).shift(DOWN * 0.9)',
    )
    root = course(tmp_path, bare)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    rules = {(issue["beat"], issue["rule"]) for issue in result["layout"]}
    assert ("b02", "symbols.introduced") in rules
    assert not result["ok"]
    # A standalone recheck rewrites the report publish reads; it keeps the teaching finding.
    again = project.recheck(root, STEM, result["run"])
    assert any("symbols.introduced" in failure for failure in again.failed)


@pytest.mark.skipif(
    shutil.which("latex") is None, reason="The LaTeX math style needs a TeX installation."
)
def test_a_latex_styled_board_renders_and_traces_its_symbols(
    installed: Path, tmp_path: Path
) -> None:
    # Board steps always ask for "=" alignment, which only Typst formulas can select.
    # The legend names d, u and v before the first line shows them, during its sentence.
    scene = SCENE.replace(
        '            formula = self.math("rule").to_edge(UP, buff=1)\n',
        '            key = self.place(self.legend("d", "u", "v"), region="main")\n'
        "            self.play(FadeIn(key), run_time=b.share(0.1))\n"
        '            board = self.board("right")\n'
        '            formula = board.step("rule")\n'
        '            board.step("chain")\n',
    ).replace("Write(formula), FadeIn(names),\n                      ", "")
    legend = '            names = self.legend("u", "v").to_edge(RIGHT, buff=0.8)\n'
    scene = scene.replace(legend, "")
    scene = scene.replace(
        '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))\n', ""
    )
    root = course(tmp_path, scene)
    (root / "videos/style.json").write_text(json.dumps({"math": "latex"}), encoding="utf-8")
    path = root / f"videos/storyboards/{STEM}.json"
    board = json.loads(path.read_bytes())
    beat = board["chapters"][0]["beats"][1]
    beat["on_screen"] = [
        {"key": "rule", "kind": "math", "typst": "d(v) = d(u) + 1",
         "source_latex": "d(v) = d(u) + 1", "cue": 1},
        {"key": "chain", "kind": "math", "typst": "= d(u) + 1 + 0",
         "source_latex": "= d(u) + 1 + 0", "cue": 1},
    ]  # fmt: skip
    board["chapters"][0]["beats"][0]["narration"] += EXPLAINED  # time to read two formula lines
    path.write_text(json.dumps(board), encoding="utf-8")
    speak(root)
    project.timing(root, STEM, profile="tone", silent=False)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    assert result["teaching"]["symbols_shown"] == 3
    assert result["teaching"]["symbols_named_first"] == 3


def test_board_keeps_worked_lines_and_aligns_an_equality_chain(
    installed: Path, tmp_path: Path
) -> None:
    # A candidate video stacked "= I" under the wrong matrix; board lines share one "=".
    scene = SCENE.replace(
        '            formula = self.math("rule").to_edge(UP, buff=1)\n',
        '            board = self.board("right")\n'
        '            formula = board.step("rule")\n'
        '            chained = board.step("chain", why="because")\n'
        "            first, second = formula.vnotes_relation, chained.vnotes_relation\n"
        "            assert abs(first.get_center()[0] - second.get_center()[0]) < 0.02\n"
        "            assert chained.get_top()[1] < formula.get_bottom()[1]\n"
        '            board.step("closed", why="zero")\n'
        '            assert board.notes[-1].vnotes_kind == "math"\n',
    ).replace("Write(formula), ", "")
    root = course(tmp_path, scene)
    path = root / f"videos/storyboards/{STEM}.json"
    board = json.loads(path.read_bytes())
    beat = board["chapters"][0]["beats"][1]
    beat["narration"] = [
        "Every neighbour joins the frontier before we go deeper, one layer at a time.",
        "So the depth of a node is one more than the depth of the node that found it.",
        "Adding zero to the right side changes nothing, so the chain still holds exactly.",
        "Which line do we get back when we drop that zero again?",
    ]
    board["chapters"][0]["beats"][0]["narration"] += EXPLAINED  # time to read four formula lines
    beat["on_screen"] += [
        {"key": "chain", "kind": "math", "typst": "= d(u) + 1 + 0", "cue": 2},
        {"key": "because", "kind": "label", "text": "adding zero"},
        # A reason that computes is a small formula beside its line.
        {"key": "closed", "kind": "math", "typst": "= d(u) + 1", "cue": 2},
        {"key": "zero", "kind": "math", "typst": "1 + 0 = 1", "cue": 2},
    ]
    path.write_text(json.dumps(board), encoding="utf-8")
    for item in project.narration(root, STEM, "tone"):
        target = root / item["file"]
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            speech_like(target, len(item["text"].split()) / 2.2)
    project.timing(root, STEM, profile="tone", silent=False)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    assert result["teaching"]["formula_beats_pointed"] == 1
    # Sentences 3 and 4 are spoken while nothing moves: the runtime's own waits for their
    # cues must not count as showing something.
    issues = [i for i in result["layout"] if i["rule"] == "cue.static"]
    assert issues and "sentence(s) 4" in issues[0]["detail"]


def test_a_storyboard_from_before_the_current_rules_rebuilds_unchanged(
    installed: Path, tmp_path: Path
) -> None:
    # A project made before named symbols and visible working: no `rules`, no symbols, a
    # bare formula at the old 40 pt default. It must still render, with no new findings.
    scene = SCENE.replace(
        'self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))',
        "assert formula.vnotes_font == 40",
    )
    root = course(tmp_path, scene)
    path = root / f"videos/storyboards/{STEM}.json"
    board = json.loads(path.read_bytes())
    board.pop("rules")
    board["chapters"][0]["beats"][1]["on_screen"][0].pop("cue")
    path.write_text(json.dumps(board), encoding="utf-8")
    # Such a project has timing composed under the first pace on disk.
    stored = root / f"videos/.build/{STEM}/timing.json"
    from tum_mcp.course.media.video_content import sha256

    stored.write_text(
        json.dumps(
            json.loads(stored.read_bytes())
            | {"policy": 1, "storyboard_sha256": sha256(path.read_bytes())}
        )
    )
    project.timing(root, STEM, profile="tone", silent=False)
    timing = json.loads((root / f"videos/.build/{STEM}/timing.json").read_bytes())
    assert timing["policy"] == 1
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert result["ok"], result.get("check") or result.get("failures")
    assert result["teaching"]["rules"] == 1
    assert not [i for i in result["layout"] if not i["rule"].startswith("layout.")]


def test_a_copied_formula_is_traced_as_the_item_it_copies(installed: Path, tmp_path: Path) -> None:
    # Only the original's glyphs were registered, so a displayed copy escaped the checks.
    scene = SCENE.replace("Write(formula), ", "FadeIn(formula.copy()), ").replace(
        'self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))', "pass"
    )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    rules = {(issue["beat"], issue["rule"]) for issue in result["layout"]}
    assert ("b02", "symbols.introduced") in rules
    assert result["teaching"]["symbols_shown"] == 3


def test_dirac_brackets_stay_line_height_and_crossed_labels_are_reported(
    installed: Path, tmp_path: Path
) -> None:
    # A user saw "(" pair with a ket's "⟩": one bracket stretched over two lines and the real
    # ")" left small. Kets now set as self-contained brackets and cos(θ/2) inline, so the
    # whole formula keeps one line's height. A caption written across a drawing is reported.
    scene = SCENE.replace(
        '            label = self.label("start").move_to(node)\n',
        '            label = self.label("start").move_to(node)\n'
        '            ket = self.math("ket")\n'
        '            plain = self.math("plain")\n'
        "            assert ket.height < plain.height * 1.3, (ket.height, plain.height)\n"
        "            self.add(Line(label.get_left() + LEFT, label.get_right() + RIGHT))\n",
    )
    root = course(tmp_path, scene)
    path = root / f"videos/storyboards/{STEM}.json"
    board = json.loads(path.read_bytes())
    board["chapters"][0]["beats"][0]["on_screen"] += [
        {"key": "ket", "kind": "math", "typst": "Z (cos(theta/2) | 0 ⟩ + sin(theta/2) | 1 ⟩)"},
        {"key": "plain", "kind": "math", "typst": "Z (c s)"},
    ]
    board["chapters"][0]["beats"][0]["narration"] += EXPLAINED  # time for the extra line
    path.write_text(json.dumps(board), encoding="utf-8")
    speak(root)
    project.timing(root, STEM, profile="tone", silent=False)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    assert ("b01", "layout.crossing") in {(i["beat"], i["rule"]) for i in result["layout"]}
    # A layout waiver cannot excuse text that lines run through.
    board["chapters"][0]["beats"][0]["layout_waiver"] = "The label sits on its node on purpose."
    path.write_text(json.dumps(board), encoding="utf-8")
    speak(root)
    project.timing(root, STEM, profile="tone", silent=False)
    again = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert ("b01", "layout.crossing") in {(i["beat"], i["rule"]) for i in again["layout"]}


def test_a_legend_and_a_name_find_free_space_by_themselves(installed: Path, tmp_path: Path) -> None:
    # An unplaced legend once sat at the frame's centre, across the diagram drawn there.
    # place() puts it, and each symbol's name, where nothing is drawn.
    scene = SCENE.replace(
        '            names = self.legend("u", "v").to_edge(RIGHT, buff=0.8)\n',
        "            sphere = Circle(radius=2.4, color=self.color('line'))\n"
        "            self.add(sphere)\n"
        '            names = self.legend("u", "v")\n'
        "            box = (names.get_left()[0], names.get_right()[0],\n"
        "                   names.get_bottom()[1], names.get_top()[1])\n"
        "            ring = sphere.get_all_points()\n"
        "            assert not any(box[0] < x < box[1] and box[2] < y < box[3]\n"
        "                           for x, y, _ in ring), box\n",
    )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    crossed = [i for i in result["layout"] if i["rule"] == "layout.crossing"]
    assert not crossed, crossed


CLIP = """import sys
import av
import numpy as np

with av.open(sys.argv[1], "w") as container:
    stream = container.add_stream("libx264", rate=25, options={"qp": "0", "g": "25"})
    stream.width = stream.height = 64
    stream.pix_fmt = "yuv420p"
    for index in range(50):
        image = np.full((64, 64, 3), 5 * index, np.uint8)
        frame = av.VideoFrame.from_ndarray(image, format="rgb24")
        container.mux(stream.encode(frame))
    container.mux(stream.encode())
"""


@pytest.mark.parametrize(
    ("times", "shown"),
    [([0.5, 0.52], [12, 13]), ([1.62, 1.3], [40, 32]), ([1.3, 0.04], [32, 1])],
)
def test_a_contact_sheet_shows_the_frame_on_screen_at_each_time(
    installed: Path, tmp_path: Path, times: list[float], shown: list[int]
) -> None:
    # Sheets seek to the keyframe before their first sample instead of decoding the track
    # from its start; each tile must still be the frame on screen at its time. Frame i of
    # the 25 fps clip is grey 5 * i, with keyframes at 0 s and 1 s.
    from PIL import Image

    clip = tmp_path / "clip.mp4"
    runtime = str(video_runtime.python_path())
    subprocess.run([runtime, "-I", "-c", CLIP, str(clip)], check=True)  # noqa: S603
    sheet = tmp_path / "sheet.png"
    result = video_runtime.call_worker(
        {
            "action": "frames",
            "file": str(clip),
            "times": times,
            "labels": [str(t) for t in times],
            "output": str(sheet),
        }
    )
    assert result["count"] == len(times)
    image = Image.open(sheet).convert("L")
    tile = image.height - 28
    greys = [image.getpixel((480 * i + 240, 28 + tile // 2)) for i in range(len(times))]
    assert greys == pytest.approx([5 * i for i in shown], abs=2)


def test_a_beat_that_ends_by_clearing_keeps_its_working_through_the_hold(
    installed: Path, tmp_path: Path
) -> None:
    # A lab series cleared the working right after the last sentence in 17 of 43 beats with a
    # hold, so the seconds meant for reading it showed an empty screen. The closing fade now
    # runs at the end of the hold; a fade followed by new drawing still runs at once.
    old = SCENE[SCENE.index('        with self.beat("b02") as b:') : SCENE.index("\n\nclass C02")]
    new = """        with self.beat("b02") as b:
            formula = self.math("rule").to_edge(UP, buff=1)
            names = self.legend("u", "v").to_edge(RIGHT, buff=0.8)
            with self.cue(1) as cue:
                self.play(Write(formula), FadeIn(names), run_time=cue.share(0.4))
                self.name(formula, "d", direction=RIGHT, run_time=cue.share(0.3))
            self.play(FadeOut(node), run_time=0.1)
            self.play(FadeIn(Dot(DOWN * 2, color=self.color("accent"))), run_time=0.1)
            assert node not in self.mobjects
            shown = {id(m) for m in self.mobjects for m in m.get_family()}
            self.play(FadeOut(formula), FadeOut(names), run_time=0.2)
            assert {id(m) for m in self.mobjects for m in m.get_family()} == shown
            hold_start = self.time
        after = {id(m) for m in self.mobjects for m in m.get_family()}
        assert names not in self.mobjects and len(after) < len(shown)
        end = self.beat_timing["b02"]["start"] + self.beat_timing["b02"]["duration"]
        assert abs(self.time - (end - self.chapter_start)) <= 1 / 15
        assert self.time - hold_start >= 2.5"""
    root = course(tmp_path, SCENE.replace(old, new))
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    assert result["chapters"]["c01"]["frames"] > 0


@pytest.mark.parametrize(("placing", "crossed"), [("tag", False), ("by hand", True)])
def test_a_tagged_label_avoids_lines_drawn_with_it_and_a_crossed_one_is_reported(
    installed: Path, tmp_path: Path, placing: str, crossed: bool
) -> None:
    # A lab video set ½θ, α and β at chosen points across its own triangle; the user could not
    # read them. tag() places a label beside its point when it is played, avoiding lines drawn
    # in the same play; math labels crossed by lines are now reported like text labels.
    def edit(board: dict) -> None:
        beat = board["chapters"][0]["beats"][1]
        beat["on_screen"].append({"key": "tilt", "kind": "math", "typst": "1/2", "cue": 1})

    corner = "LEFT * 4 + DOWN * 1.5"
    label = (
        f"self.tag(self.math('tilt'), at={corner} + RIGHT * 0.45 + UP * 0.2)"
        if placing == "tag"
        else "self.math('tilt').move_to(arm)"
    )
    extra = (
        f"            arm = Arrow({corner}, {corner} + RIGHT * 1.2 + UP * 0.9, buff=0)\n"
        f"            tilt = {label}\n"
        "            self.play(Create(arm), FadeIn(tilt), run_time=b.share(0.1))\n"
    )
    marker = '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))\n'
    root = course(tmp_path, SCENE.replace(marker, marker + extra), edit)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    crossings = [i for i in result["layout"] if i["rule"] == "layout.crossing"]
    found = [i for i in crossings if i["detail"] == "tilt"]
    assert bool(found) == crossed, [(i["beat"], i["rule"], i["detail"]) for i in result["layout"]]


@pytest.mark.parametrize(("labelled", "reported"), [(True, False), (False, True)])
def test_an_angle_mark_needs_its_name_beside_it(
    installed: Path, tmp_path: Path, labelled: bool, reported: bool
) -> None:
    # A review found θ and φ arcs on a Bloch sphere with no letters at them.
    def edit(board: dict) -> None:
        beat = board["chapters"][0]["beats"][1]
        beat["on_screen"].append({"key": "tilt", "kind": "math", "typst": "1/2", "cue": 1})

    corner = "LEFT * 4 + DOWN * 1.5"
    shown = "FadeIn(self.tag(self.math('tilt'), at=mark))" if labelled else "Wait(0.01)"
    extra = (
        f"            mark = Arc(radius=0.5, angle=0.7, arc_center={corner})\n"
        f"            self.play(Create(mark), {shown}, run_time=b.share(0.1))\n"
    )
    marker = '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))\n'
    root = course(tmp_path, SCENE.replace(marker, marker + extra), edit)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    angles = [i for i in result["layout"] if i["rule"].startswith("layout.unlabelled_angle")]
    assert bool(angles) == reported, result["layout"]


@pytest.mark.parametrize("early", [False, True])
def test_a_legend_sits_beside_the_formula_using_its_symbols(
    installed: Path, tmp_path: Path, early: bool
) -> None:
    # A review found legends in a free corner 500 px from their symbols, and one listing θ
    # long before anything with θ was shown.
    old = '            names = self.legend("u", "v").to_edge(RIGHT, buff=0.8)\n'
    new = (
        '            names = self.legend("u", "v")\n'
        "            self.play(FadeIn(names), run_time=b.share(0.05))\n"
        if early
        else '            names = self.legend("u", "v")\n'
    )
    scene = SCENE.replace(old, new)
    if not early:
        scene = scene.replace(
            '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))\n',
            '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))\n'
            "            gap = max(names.get_left()[0] - formula.get_right()[0],\n"
            "                      formula.get_left()[0] - names.get_right()[0],\n"
            "                      names.get_bottom()[1] - formula.get_top()[1],\n"
            "                      formula.get_bottom()[1] - names.get_top()[1])\n"
            "            assert gap < 0.8, gap\n",
        )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    found = [i for i in result["layout"] if i["rule"].startswith("layout.legend_early")]
    assert bool(found) == early, result["layout"]
