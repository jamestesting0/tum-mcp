"""Cross-platform Manim board, theme, exercise and formula checks (Linux CI + opt-in local)."""

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from documents import content_file
from video_native_fixture import (
    EXPLAINED,
    LINUX_LAYOUT_MARKS,
    SCENE,
    STEM,
    course,
    ensure_installed_runtime,
    speak,
    speech_like,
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


def test_pulsing_a_filled_node_keeps_its_label_readable(installed: Path, tmp_path: Path) -> None:
    scene = SCENE.replace(
        "self.play(Indicate(node), run_time=cue.share(0.5))",
        """node.set_fill(self.color("wash"), opacity=1)
                from vnotes import style
                glyph = next(m for m in label.get_family() if m.has_points())
                width, samples = node.width, []
                def sample(dt):
                    ink = glyph.get_fill_color().to_hex()
                    fill = node.get_fill_color().to_hex()
                    samples.append((node.width, style.contrast(ink, fill)))
                self.add_updater(sample)
                self.play(AnimationGroup(Indicate(VGroup(node, label))), run_time=cue.share(0.5))
                self.remove_updater(sample)
                assert max(samples)[0] > width * 1.05
                assert min(r for _, r in samples) >= 4.5, 'label vanished during emphasis'""",
    )
    root = course(tmp_path, scene)
    draft = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert draft["ok"], draft.get("failures") or draft


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_colour_only_pulse_stays_visible_on_each_theme(
    installed: Path, tmp_path: Path, theme: str
) -> None:
    scene = SCENE.replace(
        "self.play(Indicate(node), run_time=cue.share(0.5))",
        'node.set_color(self.color("ink"))\n'
        "                pulse = Indicate(node, scale_factor=1)\n"
        "                self.play(pulse, run_time=cue.share(0.5))\n"
        + (
            "                assert pulse.color == PURE_YELLOW"
            if theme == "dark"
            else '                assert pulse.color == self.color("emphasis")'
        ),
    )
    root = course(tmp_path, scene)
    style_path = root / "videos/style.json"
    style = json.loads(style_path.read_bytes())
    style["theme"] = theme
    style_path.write_text(json.dumps(style), encoding="utf-8")
    draft = project.render(root, STEM, quality="draft", jobs=2, max_minutes=None, run=None)
    assert draft["ok"], draft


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
    made_before(exercise_project, stem)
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
    again = project.recheck(root, STEM, result["run"])
    assert any("symbols.introduced" in failure for failure in again.failed)


@pytest.mark.skipif(
    shutil.which("latex") is None, reason="The LaTeX math style needs a TeX installation."
)
def test_a_latex_styled_board_renders_and_traces_its_symbols(
    installed: Path, tmp_path: Path
) -> None:
    scene = SCENE.replace(
        '            formula = self.math("rule").to_edge(UP, buff=1)\n',
        '            key = self.place(self.legend("d", "u", "v"), region="main")\n'
        "            self.play(FadeIn(key), run_time=b.share(0.1))\n"
        '            board = self.board("right")\n'
        '            formula = board.step("rule")\n'
        '            board.step("chain")\n',
    ).replace("Write(formula), FadeIn(names),\n                      ", "")
    legend = '            names = self.legend("u", "v")\n'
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
    board["chapters"][0]["beats"][0]["narration"] += EXPLAINED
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
    scene = SCENE.replace(
        '            formula = self.math("rule").to_edge(UP, buff=1)\n',
        '            board = self.board("right")\n'
        '            formula = board.step("rule")\n'
        '            chained = board.step("chain", why="because")\n'
        "            assert max(m.get_fill_opacity() for m in formula.get_family()\n"
        "                       if m.has_points()) > 0.95\n"
        "            first, second = formula.vnotes_relation, chained.vnotes_relation\n"
        "            assert abs(first.get_center()[0] - second.get_center()[0]) < 0.02\n"
        "            assert chained.get_top()[1] < formula.get_bottom()[1]\n"
        '            board.step("closed", why="zero", keep=(formula,))\n'
        "            def opacity(o):\n"
        "                return max(m.get_fill_opacity() for m in o.get_family()\n"
        "                           if m.has_points())\n"
        "            assert opacity(formula) > 0.95 and opacity(chained) < 0.45\n"
        "            old = VGroup(Dot(), Dot(RIGHT))\n"
        "            self.add(*old)\n"
        "            new = self.replace_state(old, Dot())\n"
        "            assert new in self.mobjects and not any(m in self.mobjects for m in old)\n"
        "            assert abs(new.get_x() - 0.5) < 0.01\n"
        "            self.remove(new)\n"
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
    board["chapters"][0]["beats"][0]["narration"] += EXPLAINED
    beat["on_screen"] += [
        {"key": "chain", "kind": "math", "typst": "= d(u) + 1 + 0", "cue": 2},
        {"key": "because", "kind": "label", "text": "adding zero"},
        {"key": "closed", "kind": "math", "typst": "= d(u) + 1", "cue": 2},
        {"key": "zero", "kind": "math", "typst": "1 + 0 = 1", "cue": 2},
    ]
    path.write_text(json.dumps(board), encoding="utf-8")
    speak(root)
    project.timing(root, STEM, profile="tone", silent=False)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    assert result["teaching"]["formula_beats_pointed"] == 1
    issues = [i for i in result["layout"] if i["rule"] == "cue.static"]
    # The final sentence asks the viewer to predict on the existing working.
    assert not issues


def test_unlinked_formula_reports_the_lost_input_and_result(
    installed: Path, tmp_path: Path
) -> None:
    scene = SCENE.replace(
        '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))',
        '            result = self.math("total").move_to(formula)\n'
        "            self.play(FadeOut(formula), FadeIn(result), run_time=b.share(0.2))",
    )

    def add_result(board: dict) -> None:
        chapter = board["chapters"][0]
        chapter["beats"][0]["narration"] += EXPLAINED
        chapter["beats"][1]["on_screen"].append(
            {"key": "total", "kind": "math", "typst": "d(v) = 2", "cue": 1}
        )

    root = course(tmp_path, scene, add_result)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    lost = next(i for i in result["layout"] if i["rule"] == "visual.replaced_working")
    assert "rule → total" in lost["detail"]


@pytest.mark.parametrize("retire", ["reference", "dimmed", "formula"])
def test_board_continuity_depends_on_the_previous_line(
    installed: Path, tmp_path: Path, retire: str
) -> None:
    target = "formula" if retire == "formula" else "reference"
    keep = "()" if retire == "dimmed" else "None"
    scene = (
        SCENE.replace(
            '            formula = self.math("rule").to_edge(UP, buff=1)',
            '            board = self.board("right")\n'
            '            formula = board.step("rule")\n'
            '            reference = self.math("given").to_edge(LEFT, buff=1)',
        )
        .replace("Write(formula)", "FadeIn(reference)")
        .replace(
            '            self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))',
            f"            self.play(FadeOut({target}), run_time=b.share(0.12))\n"
            f'            board.step("total", keep={keep})',
        )
    )

    def add_lines(board: dict) -> None:
        chapter = board["chapters"][0]
        chapter["beats"][0]["narration"] += [
            *EXPLAINED,
            "The starting node has depth one and the next edge adds one more.",
        ]
        chapter["beats"][1]["on_screen"].extend(
            [
                {"key": "given", "kind": "math", "typst": "d(u) = 1", "cue": 1},
                {"key": "total", "kind": "math", "typst": "d(v) = 2", "cue": 1},
            ]
        )

    root = course(tmp_path, scene, add_lines)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    lost = [i for i in result["layout"] if i["rule"] == "visual.replaced_working"]
    if retire == "formula":
        assert lost and "rule → total" in lost[0]["detail"]
    else:
        assert not lost


def test_highlighting_a_new_term_keeps_it_visible_inside_the_original_cue(
    installed: Path, tmp_path: Path
) -> None:
    scene = (
        SCENE.replace("from vnotes import NotesScene", "from vnotes import NotesScene, style")
        .replace(
            '            names = self.legend("u", "v")',
            '            names = self.legend("u", "v")\n'
            '            term = self.part(formula, "d")\n'
            '            term.set_color(self.color("positive"))\n'
            "            width, samples = term.width, []\n"
            "            def sample(dt):\n"
            "                if self._visible(term):\n"
            "                    glyph = next(m for m in term.get_family() if m.has_points())\n"
            "                    ink = glyph.get_fill_color().to_hex()\n"
            '                    contrast = style.contrast(ink, self.color("background"))\n'
            "                    samples.append((term.width, contrast, ink))\n"
            "            self.add_updater(sample)\n"
            "            start_time = self.time",
        )
        .replace(
            "Write(formula), FadeIn(names),",
            "FadeIn(formula), Indicate(term), FadeIn(names),",
        )
        .replace(
            '            self.name(formula, "d",',
            "            self.remove_updater(sample)\n"
            "            assert abs(self.time - start_time - b.share(0.25)) <= 1 / 15\n"
            "            peak, contrast, ink = max(samples, key=lambda pair: pair[0])\n"
            '            assert peak > width * 1.05, "missing emphasis"\n'
            '            assert contrast >= 4.5, f"unreadable highlight at peak {contrast}"\n'
            '            assert ink == self.color("positive"), f"changed symbol colour to {ink}"\n'
            "            assert all(m.get_fill_opacity() > 0.9 for m in term.get_family()\n"
            '                       if m.has_points()), "highlight erased the operand"\n'
            '            self.name(formula, "d",',
        )
    )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert result["ok"], result.get("failures") or result.get("layout") or result


def test_scrolling_moves_the_dimming_operand_clear_of_the_new_line(
    installed: Path, tmp_path: Path
) -> None:
    scene = SCENE.replace(
        '            formula = self.math("rule").to_edge(UP, buff=1)\n',
        '            board = self.board("right")\n'
        '            formula = board.step("rule")\n'
        '            previous = board.step("second")\n'
        "            board.bottom = previous.get_bottom()[1] - 0.1\n"
        "            gaps = []\n"
        "            def sample(dt):\n"
        "                for item in self._shown_items():\n"
        '                    if item.vnotes_key == "third":\n'
        "                        gaps.append(previous.get_bottom()[1] - item.get_top()[1])\n"
        "            self.add_updater(sample)\n"
        '            last = board.step("third")\n'
        "            self.remove_updater(sample)\n"
        '            assert len(gaps) >= 2 and min(gaps) > 0, f"mid-scroll gaps: {gaps}"\n'
        "            assert previous in board.lines\n"
        '            assert last.get_top()[1] < previous.get_bottom()[1], "scroll collision"\n',
    ).replace("Write(formula), ", "")
    root = course(tmp_path, scene)
    path = root / f"videos/storyboards/{STEM}.json"
    board = json.loads(path.read_bytes())
    items = board["chapters"][0]["beats"][1]["on_screen"]
    items.extend(
        {"key": key, "kind": "math", "typst": "= 3", "cue": 1} for key in ("second", "third")
    )
    board["chapters"][0]["beats"][0]["narration"] += EXPLAINED
    path.write_text(json.dumps(board), encoding="utf-8")
    speak(root)
    project.timing(root, STEM, profile="tone", silent=False)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    assert not result.get("lint") and not result.get("failures"), result
    assert not [item for item in result["layout"] if item["rule"] == "visual.replaced_working"]


def test_a_storyboard_from_before_the_current_rules_rebuilds_unchanged(
    installed: Path, tmp_path: Path
) -> None:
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
    scene = SCENE.replace("Write(formula), ", "FadeIn(formula.copy()), ").replace(
        'self.name(formula, "d", direction=RIGHT, run_time=b.share(0.2))', "pass"
    )
    root = course(tmp_path, scene)
    result = project.render(root, STEM, quality="draft", jobs=1, max_minutes=None, run=None)
    rules = {(issue["beat"], issue["rule"]) for issue in result["layout"]}
    assert ("b02", "symbols.introduced") in rules
    assert result["teaching"]["symbols_shown"] == 3


def test_cached_chapters_follow_actual_cross_chapter_reads(installed: Path, tmp_path: Path) -> None:
    root = course(tmp_path, SCENE)

    def draft() -> dict:
        result = project.render(root, STEM, quality="draft", jobs=2, max_minutes=None, run=None)
        assert not result.get("failures") and not result.get("lint"), result
        return {key: row["cached"] for key, row in result["chapters"].items()}

    def change_label(text: str) -> None:
        path = root / f"videos/storyboards/{STEM}.json"
        data = json.loads(path.read_bytes())
        data["chapters"][0]["beats"][0]["on_screen"][0]["text"] = text
        path.write_text(json.dumps(data), encoding="utf-8")
        project.timing(root, STEM, profile="tone", silent=False)

    assert draft() == {"c01": False, "c02": False}
    change_label("t")
    assert draft() == {"c01": False, "c02": True}
    scene = root / f"videos/scenes/{STEM}/chapters.py"
    scene.write_text(
        SCENE.replace(
            "            code = self.code",
            '            self.add(self.label("start").to_edge(RIGHT))\n'
            "            code = self.code",
        ),
        encoding="utf-8",
    )
    assert draft() == {"c01": True, "c02": False}
    change_label("u")
    assert draft() == {"c01": False, "c02": False}
