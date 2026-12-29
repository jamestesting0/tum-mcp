"""Cross-platform Manim layout, cue, wrapping and bracket checks (Linux CI + opt-in local)."""

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from video_native_fixture import (
    EXPLAINED,
    LINUX_LAYOUT_MARKS,
    SCENE,
    STEM,
    course,
    ensure_installed_runtime,
    slides,
    speak,
)

from tum_mcp.course.media import video_project as project

pytestmark = LINUX_LAYOUT_MARKS


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    yield from ensure_installed_runtime(tmp_path_factory)


@pytest.fixture(autouse=True)
def installed_data(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if "installed" in request.fixturenames:
        monkeypatch.setenv("TUM_MCP_DATA_DIR", str(request.getfixturevalue("installed")))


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


def test_two_half_cue_actions_fit_an_odd_frame_count(installed: Path, tmp_path: Path) -> None:
    scene = SCENE.replace(
        "self.play(Create(node), FadeIn(label), run_time=cue.share(0.5))",
        "self.play(Create(node), run_time=cue.share(0.5))\n"
        "                self.play(FadeIn(label), run_time=cue.share(0.5))",
    )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert result["ok"], result.get("failures")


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


def test_dirac_brackets_stay_line_height_and_crossed_labels_are_reported(
    installed: Path, tmp_path: Path
) -> None:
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
    board["chapters"][0]["beats"][0]["narration"] += EXPLAINED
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
