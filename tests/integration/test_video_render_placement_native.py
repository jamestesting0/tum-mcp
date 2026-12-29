"""Cross-platform Manim legend, tag, angle, hold and sheet checks (Linux CI + opt-in local)."""

import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from video_native_fixture import (
    LINUX_LAYOUT_MARKS,
    SCENE,
    STEM,
    course,
    ensure_installed_runtime,
)

from tum_mcp.course.media import video_project as project
from tum_mcp.course.media import video_runtime

pytestmark = LINUX_LAYOUT_MARKS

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


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    yield from ensure_installed_runtime(tmp_path_factory)


@pytest.fixture(autouse=True)
def installed_data(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if "installed" in request.fixturenames:
        monkeypatch.setenv("TUM_MCP_DATA_DIR", str(request.getfixturevalue("installed")))


@pytest.fixture(scope="module")
def contact_sheet_clip(installed: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    clip = tmp_path_factory.mktemp("sheet-clip") / "clip.mp4"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TUM_MCP_DATA_DIR", str(installed))
        runtime = str(video_runtime.python_path())
    subprocess.run([runtime, "-I", "-c", CLIP, str(clip)], check=True)  # noqa: S603
    return clip


@pytest.mark.parametrize(
    ("plain", "marked"),
    [
        ("[1, -i]", "[{{ 1 : first }}, {{ -i : second }}]"),
        ('[[A, B], "cost"(v)]', '[[{{ A : first }}, B], "cost"({{ v : second }})]'),
    ],
)
def test_square_row_keeps_its_shape_and_individual_entries(
    installed: Path, tmp_path: Path, plain: str, marked: str
) -> None:
    def edit(board: dict) -> None:
        board["chapters"][0]["beats"][0]["narration"].extend(
            [
                "Read the two entries separately, starting with the number on the left.",
                "The comma tells us where the first entry ends and the second entry begins.",
                "The minus sign belongs to the second entry and stays there when we highlight it.",
            ]
        )
        items = board["chapters"][0]["beats"][1]["on_screen"]
        for key, row in (("plain", plain), ("marked", marked)):
            items.append({"key": key, "kind": "math", "typst": row, "cue": 1})

    marker = '            formula = self.math("rule").to_edge(UP, buff=1)'
    scene = SCENE.replace(
        marker,
        '            plain = self.math("plain")\n'
        '            marked = self.math("marked")\n'
        '            first, second = marked.select("first"), marked.select("second")\n'
        "            assert first.get_right()[0] < second.get_left()[0]\n"
        "            assert abs(plain.width - marked.width) < 0.01\n"
        "            assert abs(plain.height - marked.height) < 0.01\n" + marker,
    )
    root = course(tmp_path, scene, edit)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result


def test_selecting_a_column_preserves_both_rows(installed: Path, tmp_path: Path) -> None:
    def edit(board: dict) -> None:
        board["chapters"][0]["beats"][0]["narration"].extend(
            [
                "The column has two entries, with the positive number at the top.",
                "At the bottom the same number has a minus sign in front of it.",
                "Both entries must stay visible when we select the whole column at once.",
            ]
        )
        items = board["chapters"][0]["beats"][1]["on_screen"]
        for key, column in (("plain", "mat(1; -1)"), ("marked", "mat({{ 1; -1 : pair }})")):
            items.append({"key": key, "kind": "math", "typst": column, "cue": 1})

    marker = '            formula = self.math("rule").to_edge(UP, buff=1)'
    scene = SCENE.replace(
        marker,
        '            plain = self.math("plain")\n'
        '            marked = self.math("marked")\n'
        '            pair = marked.select("pair")\n'
        '            assert abs(plain.height - marked.height) < 0.01, "lost a matrix row"\n'
        '            assert abs(plain.width - marked.width) < 0.01, "changed matrix width"\n'
        '            assert pair.height > 0.6 * plain.height, "selection lost an entry"\n' + marker,
    )
    root = course(tmp_path, scene, edit)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result


def test_indexed_symbol_keeps_its_subscript_but_not_its_power(
    installed: Path, tmp_path: Path
) -> None:
    def edit(board: dict) -> None:
        board["chapters"][0]["beats"][0]["narration"].extend(
            [
                "The index below the letter tells us which input to use.",
                "The small number above it tells us to square that input.",
                "Keep the letter and its index together when you point to the input.",
                "Only the power should be left outside the selection.",
            ]
        )
        items = board["chapters"][0]["beats"][1]["on_screen"]
        items.extend(
            [
                {"key": "plain", "kind": "math", "typst": "X_(+)^2 = 4", "cue": 1},
                {
                    "key": "marked",
                    "kind": "math",
                    "typst": "{{ X_(+) : term }}^{{ 2 : power }} = 4",
                    "cue": 1,
                },
            ]
        )

    marker = '            formula = self.math("rule").to_edge(UP, buff=1)'
    scene = SCENE.replace(
        marker,
        '            plain = self.math("plain")\n'
        '            marked = self.math("marked")\n'
        '            term, power = marked.select("term"), marked.select("power")\n'
        "            assert len(term) == 2 and len(power) == 1\n"
        "            assert term[1].get_top()[1] < power.get_bottom()[1]\n"
        "            assert abs(plain.height - marked.height) < 0.01\n"
        "            assert abs(plain.width - marked.width) < 0.01\n" + marker,
    )
    root = course(tmp_path, scene, edit)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result


def test_placement_keeps_a_formula_after_indicating_one_part(
    installed: Path, tmp_path: Path
) -> None:
    marker = '            names = self.legend("u", "v")'
    scene = SCENE.replace(
        marker,
        """            self.add(formula)
            part = self.part(formula, "d")
            self.play(Indicate(part, color=self.color("accent")), run_time=0.2)
            assert formula in self._texts(), "lost visible formula after highlighting"
            self.remove(part)
            assert formula not in self._texts(), "reserved space for a removed term"
            self.remove(formula)
"""
        + marker,
    )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result


def test_highlighting_does_not_hide_a_legend_collision(installed: Path, tmp_path: Path) -> None:
    scene = SCENE.replace(
        'names = self.legend("u", "v")',
        'names = self.legend("u", "v").to_edge(RIGHT, buff=0.8)',
    )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert any(
        item["rule"] == "layout.overlap"
        and "legend:u" in item["detail"]
        and "rule" in item["detail"]
        for item in result["layout"]
    ), result


def test_a_legend_and_a_name_find_free_space_by_themselves(installed: Path, tmp_path: Path) -> None:
    scene = SCENE.replace(
        '            names = self.legend("u", "v")\n',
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


@pytest.mark.parametrize(
    ("times", "shown"),
    [([0.5, 0.52], [12, 13]), ([1.62, 1.3], [40, 32]), ([1.3, 0.04], [32, 1])],
)
def test_a_contact_sheet_shows_the_frame_on_screen_at_each_time(
    installed: Path,
    contact_sheet_clip: Path,
    tmp_path: Path,
    times: list[float],
    shown: list[int],
) -> None:
    from PIL import Image

    sheet = tmp_path / "sheet.png"
    result = video_runtime.call_worker(
        {
            "action": "frames",
            "file": str(contact_sheet_clip),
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
    old = SCENE[SCENE.index('        with self.beat("b02") as b:') : SCENE.index("\n\nclass C02")]
    new = """        with self.beat("b02") as b:
            formula = self.math("rule").to_edge(UP, buff=1)
            names = self.legend("u", "v")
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


@pytest.mark.parametrize(
    ("placing", "crossed"),
    [("tag", False), ("by hand", True), ("annotation", True), ("working", False)],
)
def test_a_tagged_label_avoids_lines_drawn_with_it_and_a_crossed_one_is_reported(
    installed: Path, tmp_path: Path, placing: str, crossed: bool
) -> None:
    def edit(board: dict) -> None:
        if placing in {"annotation", "working"}:
            board["chapters"][0]["beats"][0]["narration"].append(
                "Take a number between zero and one and compare its square with the number itself."
            )
        beat = board["chapters"][0]["beats"][1]
        beat["on_screen"].append(
            {
                "key": "tilt",
                "kind": "math",
                "typst": "x^2 <= x" if placing in {"annotation", "working"} else "1/2",
                "cue": 1,
            }
        )

    corner = "LEFT * 4 + DOWN * 1.5"
    label = (
        f"self.tag(self.math('tilt'), at={corner} + RIGHT * 0.45 + UP * 0.2)"
        if placing == "tag"
        else f"self.math('tilt', annotation={placing == 'annotation'}).move_to(arm)"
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
    old = '            names = self.legend("u", "v")\n'
    scene = SCENE
    if early:
        scene = SCENE.replace(
            old, old + "            self.play(FadeIn(names), run_time=b.share(0.05))\n"
        )
    else:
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


def test_a_moving_label_cannot_disappear_behind_a_later_box(
    installed: Path, tmp_path: Path
) -> None:
    def edit(board: dict) -> None:
        beat = board["chapters"][0]["beats"][1]
        for key in ("behind", "front", "tinted"):
            beat["on_screen"].append({"key": key, "kind": "label", "text": "Job"})

    marker = '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))\n'
    extra = """
            labels = [self.label('behind'), self.label('front'), self.label('tinted')]
            labels[1].set_z_index(1)
            for i, label in enumerate(labels):
                opacity = 0.1 if i == 2 else 1.0
                box = Rectangle(width=1.6, height=0.9, fill_opacity=opacity)
                box.move_to([-4 + 2*i, -1.5, 0])
                self.add(label.move_to(box), box)
"""
    root = course(tmp_path, SCENE.replace(marker, marker + extra), edit)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    hidden = [i for i in result["layout"] if i["rule"] == "layout.covered"]
    assert {i["detail"] for i in hidden} == {"behind"}
    assert all(not i.get("waived") for i in hidden)


def test_symbol_name_does_not_draw_a_pointer_through_other_text(
    installed: Path, tmp_path: Path
) -> None:
    # Simulate the only free label position being on the other side of a wire label.
    scene = SCENE.replace(
        '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))',
        """
            start = self.part(formula, "d")[0].get_bottom()
            destination = start + DOWN * 4
            label.move_to((start + destination) / 2)
            original = self.place
            def placed(obj, **kw):
                if kw.get('buff') == 0.55:
                    return obj.move_to(destination)
                return original(obj, **kw)
            self.place = placed
            meaning = self.name(formula, "d", direction=DOWN, run_time=b.share(0.2))
            assert meaning.width > 0
""",
    )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    assert not [i for i in result["layout"] if i["rule"] == "layout.crossing"], result["layout"]


def test_symbol_pointer_cannot_cross_the_rest_of_its_own_formula(
    installed: Path, tmp_path: Path
) -> None:
    # The first d in d(v) sits inside the expression. A horizontal leader
    # to the right of the whole expression would strike through the equation.
    scene = SCENE.replace(
        '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))',
        """
            original = self.place
            def placed(obj, **kw):
                if kw.get("buff") == 0.55:
                    return obj.next_to(formula, RIGHT, buff=0.55)
                return original(obj, **kw)
            self.place = placed
            meaning = self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))
            assert meaning.vnotes_legend == ("d",)
""",
    )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    assert not [i for i in result["layout"] if i["rule"] == "layout.crossing"]
