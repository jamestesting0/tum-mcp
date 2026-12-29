import pytest

from tum_mcp.course.media.video_content import Storyboard
from tum_mcp.course.media.video_lint import lint

BOARD = Storyboard.model_validate(
    {
        "video": "01_demo",
        "unit": "demo",
        "unit_hash": "0" * 64,
        "title": "Demo",
        "language": "en",
        "objectives": ["goal"],
        "chapters": [
            {
                "key": "c01",
                "title": "Start",
                "beats": [
                    {
                        "key": "b01",
                        "kind": "hook",
                        "narration": ["Hello."],
                        "intent": "Open.",
                        "locators": [
                            {"kind": "summary", "ref": "summary", "fingerprint": "0" * 64}
                        ],
                        "on_screen": [
                            {"key": "title", "kind": "label", "text": "Demo"},
                            {"key": "n", "kind": "number", "value": 4},
                        ],
                    }
                ],
            }
        ],
    }
)

GOOD = """from manim import *
from vnotes import NotesScene


class C01(NotesScene):
    def construct(self):
        with self.beat("b01") as b:
            title = self.label("title")
            tracker = ValueTracker(0)
            tracker.set_value(self.value("n"))
            self.play(Write(title), run_time=b.share(0.5))
"""


def test_scene_using_helpers_passes() -> None:
    report = lint(GOOD, BOARD)
    assert report.ok, report.errors
    assert report.warnings == ()


def test_default_pulse_gets_one_contrast_reminder_without_blocking_legacy_scenes() -> None:
    scene = GOOD.replace("Write(title)", "Indicate(title), Indicate(tracker, scale_factor=1.1)")
    report = lint(scene, BOARD)
    assert report.ok and len(report.warnings) == 1
    assert 'color=self.color("accent")' in report.warnings[0]
    for opts in ('color=self.color("accent")', '1.1, self.color("ink")', "**options"):
        assert not lint(GOOD.replace("Write(title)", f"Indicate(title, {opts})"), BOARD).warnings


def test_inverse_ink_warns_on_plain_canvas_but_allows_a_filled_background() -> None:
    scene = GOOD.replace('label("title")', 'label("title", color="active_ink")')
    report = lint(scene, BOARD)
    assert report.ok and len(report.warnings) == 1
    assert "active_ink" in report.warnings[0]
    filled = scene.replace(
        "Write(title)", 'FadeIn(Dot(fill_color=self.color("active"))), Write(title)'
    )
    assert not lint(filled, BOARD).warnings
    panel = scene.replace(
        'self.label("title", color="active_ink")',
        'panel(self.label("title", color="active_ink"), fill_color=self.color("positive"))',
    )
    assert not lint(panel, BOARD).warnings
    assert not lint(
        panel.replace('fill_color=self.color("positive")', "fill_opacity=0.95"), BOARD
    ).warnings
    unrelated = scene.replace("ValueTracker(0)", 'Dot(color=self.color("active"))')
    assert lint(unrelated, BOARD).warnings == report.warnings
    assert not lint(scene.replace("active_ink", "emphasis"), BOARD).warnings


def test_grid_cells_are_storyboard_keys() -> None:
    scene = GOOD.replace('self.label("title")', 'self.grid([["title", None], [None, "n"]])')
    report = lint(scene, BOARD)
    assert report.ok, report.errors
    assert report.warnings == ()


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        (("from manim import *", "import os\nfrom manim import *"), "import line"),
        (("from manim import *", "from manim import *\nfrom manim import Text as T"), "Text"),
        (("from manim import *", "from subprocess import run\nfrom manim import *"), "import"),
        (('self.label("title")', 'Text("Demo")'), "text line"),
        (('self.label("title")', 'MathTex("x")'), "text line"),
        (('self.label("title")', 'self.label("missing")'), "no on-screen item"),
        (('self.label("title")', 'self.grid([["title", "missing"]])'), "no on-screen item"),
        (('self.label("title")', "self.grid(rows)"), "literal list of rows"),
        (('self.label("title")', 'self.grid([["title", name]])'), "literal keys or None"),
        (('self.label("title")', "self.label(name)"), "literal key"),
        (('self.label("title")', 'self.number("title")'), "is a label"),
        (("Write(title)", "ShowCreation(title)"), "ManimGL"),
        (('self.label("title")', 'open("/etc/passwd")'), "forbidden"),
        (('self.label("title")', 'np.load("x.npy")'), "touch files"),
        (('self.label("title")', "self.__class__"), "dunder"),
        (('self.beat("b01")', 'self.beat("b02")'), "beats appear"),
        (("class C01(NotesScene)", "class C02(NotesScene)"), "missing"),
        (('tracker.set_value(self.value("n"))', "tracker.set_value(4)"), "set_value"),
        (("tracker = ValueTracker(0)", "config.frame_rate = 60"), "forbidden"),
        (
            ('            title = self.label("title")', "            self.add_sound('x.wav')"),
            "pipeline",
        ),
    ],
)
def test_lint_rejects_unsafe_or_unsynchronised_code(change: tuple[str, str], fragment: str) -> None:
    report = lint(GOOD.replace(*change, 1), BOARD)
    assert not report.ok
    assert any(fragment in error for error in report.errors), report.errors


def test_syntax_errors_and_unused_items_are_reported() -> None:
    assert not lint("class C01(:\n", BOARD).ok
    report = lint(
        GOOD.replace('            title = self.label("title")\n', "            title = Dot()\n"),
        BOARD,
    )
    assert report.ok
    assert "title" in report.warnings[0]


@pytest.mark.parametrize("index", ["0", "2", "True", "index"])
def test_cues_require_an_existing_literal_sentence(index: str) -> None:
    source = GOOD.replace(
        '            title = self.label("title")',
        f'            with self.cue({index}):\n                title = self.label("title")',
    )
    assert any(error.startswith("cue ") for error in lint(source, BOARD).errors)


def test_cues_are_allowed_only_inside_beats() -> None:
    valid = GOOD.replace(
        '            title = self.label("title")',
        '            with self.cue(1):\n                title = self.label("title")',
    )
    assert lint(valid, BOARD).ok
    invalid = GOOD.replace(
        '        with self.beat("b01") as b:',
        "        with self.cue(1) as b:",
    )
    assert any("enclosing beat" in error for error in lint(invalid, BOARD).errors)
