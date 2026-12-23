"""Shared runtime and synthetic scene fixtures for native Video Notes rendering tests."""

import json
import math
import os
import shutil
import struct
import sys
import wave
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from documents import content_file
from filelock import FileLock

from tum_mcp.course.media import video_project as project
from tum_mcp.course.media import video_runtime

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

# Reading time is earned with explanation, not silence (pace.hold allows 2 s after a beat).
EXPLAINED = [
    "Each round of the search looks exactly one layer further out from the start.",
    "So a node that sits closer to the start is always reached before a farther one.",
]

NATIVE_MARKS = [
    pytest.mark.skipif(
        os.environ.get("TUM_MCP_VIDEO_RENDER_INTEGRATION") != "1",
        reason="Installs the optional render runtime; select it explicitly.",
    )
]

LINUX_LAYOUT_MARKS = [
    *NATIVE_MARKS,
    pytest.mark.skipif(
        sys.platform != "linux" and os.environ.get("TUM_MCP_VIDEO_RENDER_ALL") != "1",
        reason=(
            "Cross-platform Manim layout suite runs on Linux CI; "
            "set TUM_MCP_VIDEO_RENDER_ALL=1 to run locally."
        ),
    ),
]


def ensure_installed_runtime(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Install the video runtime once across xdist workers (reusing CI cache when set)."""
    shared = os.environ.get("TUM_MCP_VIDEO_RUNTIME_DATA_DIR")
    if shared:
        folder = Path(shared)
    else:
        folder = tmp_path_factory.getbasetemp().parent / "video-runtime-shared"
    folder.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(folder / ".install.lock"))
    previous = os.environ.get("TUM_MCP_DATA_DIR")
    os.environ["TUM_MCP_DATA_DIR"] = str(folder)
    try:
        with lock:
            status = video_runtime.status()
            if status.missing:
                pytest.fail("Render prerequisites missing: " + "; ".join(status.commands))
            if not status.installed:
                stale = video_runtime.runtime_root()
                if stale.exists():
                    shutil.rmtree(stale)
                assert video_runtime.install().installed
        yield folder
    finally:
        if previous is None:
            os.environ.pop("TUM_MCP_DATA_DIR", None)
        else:
            os.environ["TUM_MCP_DATA_DIR"] = previous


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


def speak(root: Path) -> None:
    """Synthetic speech for every narration sentence that has none yet."""
    for item in project.narration(root, STEM, "tone"):
        target = root / item["file"]
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            speech_like(target, len(item["text"].split()) / 2.2)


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
        item["part"] = 2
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
    speak(root)
    project.timing(root, STEM, profile="tone", silent=False)
    return root
