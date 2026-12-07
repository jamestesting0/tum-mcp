"""Videos that teach one mechanism with named symbols, not a fast survey of formulas.

The 5 December 2026 course videos passed every check while showing a new formula every
7 s, naming no symbol and replacing each line with the next. These tests pin the checks
that would have refused them."""

import pytest

from tum_mcp.course.media import outline
from tum_mcp.course.media.video_content import (
    READING_HOLD,
    ExerciseStoryboard,
    beat_seconds,
)
from tum_mcp.course.media.video_density import density_errors
from tum_mcp.course.media.video_lint import lint
from tum_mcp.course.media.video_parts import occurs, wrap
from tum_mcp.course.media.video_teaching import symbol_errors
from tum_mcp.course.media.video_trace import teaching_issues

SENTENCE = "Multiply the first row by the column and add the three products in order."


def board(beats_per_part: list[list[tuple[str, int]]], **extra: object) -> ExerciseStoryboard:
    """An exercise storyboard; each beat is (kind, number of formula lines on screen)."""
    answers = [
        {"kind": "answer", "ref": f"answers[{i}]", "fingerprint": "a" * 64}
        for i in range(len(beats_per_part))
    ]
    chapters, number = [], 0
    for part, beats in enumerate(beats_per_part):
        rows = []
        for kind, lines in beats:
            number += 1
            rows.append(
                {
                    "key": f"b{number:02d}",
                    "kind": kind,
                    "narration": [SENTENCE],
                    "intent": f"Picture {number}: the matrix with row {number} outlined.",
                    "locators": [answers[part]],
                    "on_screen": [
                        {"key": f"m{number}-{i}", "kind": "math", "typst": f"a_{i} + b_{i} = c"}
                        for i in range(lines)
                    ],
                }
            )
        chapters.append(
            {"key": f"c{part + 1:02d}", "title": f"Part {part}", "answer": answers[part],
             "beats": rows}
        )  # fmt: skip
    return ExerciseStoryboard.model_validate(
        {
            "video": "01_walkthrough",
            "exercise": {"set": "sheet", "exercise": "problem"},
            "exercise_hash": "b" * 64,
            "title": "Walkthrough",
            "language": "en",
            "answers": answers,
            "chapters": chapters,
            **extra,
        }
    )


STAGES = [("setup", 0), ("strategy", 0), ("work", 1), ("work", 1), ("verify", 0), ("answer", 0)]


def rules(errors: list[str]) -> set[str]:
    return {error.split(" ", 1)[0].rstrip(":") for error in errors}


def test_a_formula_every_few_seconds_is_refused_and_a_steady_pace_passes() -> None:
    survey = board([[("setup", 0), ("strategy", 0), ("work", 4), ("work", 4), ("verify", 1),
                     ("answer", 0)]])  # fmt: skip
    assert "density.formula_rate" in rules(density_errors(survey, None))
    assert "density.formula_rate" not in rules(density_errors(board([STAGES]), None))


def test_an_exercise_part_spends_most_of_its_time_on_the_working() -> None:
    frame = [("setup", 0), ("strategy", 0), ("verify", 0), ("answer", 0)]
    thin = board([[*frame[:2], ("work", 1), *frame[2:]]])
    assert "density.work_share" in rules(density_errors(thin, None))
    worked = board([[*frame[:2], *[("work", 1)] * 5, *frame[2:]]])
    assert "density.work_share" not in rules(density_errors(worked, None))


def test_a_boilerplate_intent_repeated_across_beats_is_refused() -> None:
    data = board([STAGES]).model_dump(mode="json")
    for beat in data["chapters"][0]["beats"]:
        beat["intent"] = "Advance the current visual state at each narration cue."
    repeated = ExerciseStoryboard.model_validate(data)
    assert "intent.repeated" in rules(density_errors(repeated, None))


def test_math_beats_hold_the_screen_after_each_sentence() -> None:
    working = board([STAGES]).beats()[2]
    talking = board([STAGES]).beats()[0]
    assert beat_seconds(working) - beat_seconds(talking) == pytest.approx(READING_HOLD - 0.2)


def test_formulas_need_declared_symbols_each_with_one_meaning() -> None:
    assert "symbols.none" in rules(symbol_errors(board([STAGES, STAGES])))
    two = [
        {"name": "alpha_amp", "typst": "alpha", "meaning": "Amplitude of zero"},
        {"name": "alpha_phase", "typst": "alpha", "meaning": "Global phase angle"},
    ]
    assert "symbols.rebound" in rules(symbol_errors(board([STAGES], symbols=two)))
    scoped = [two[0] | {"chapters": ["c01"]}, two[1] | {"chapters": ["c02"]}]
    errors = symbol_errors(board([STAGES, STAGES], symbols=scoped))
    assert "symbols.rebound" not in rules(errors)
    assert "symbols.unused" in rules(errors)  # alpha is spelled in no math item here


@pytest.mark.parametrize(
    ("typst", "symbols", "marked"),
    [
        (
            "R_(arrow(v)) (theta)=cos(theta/2) I",
            [("axis", "arrow(v)"), ("v", "v"), ("angle", "theta")],
            "R_({{ arrow(v) : axis }}) ({{ theta : angle }})=cos({{ theta : angle }}/2) I",
        ),
        ("vartheta + theta_1 + theta", [("t", "theta")], "vartheta + theta_1 + {{ theta : t }}"),
        ('"cost"(A) + A^2', [("a", "A")], '"cost"({{ A : a }}) + {{ A : a }}^2'),
        ("d(v) = d(u) + 1", [("d", "d")], "{{ d : d }}(v) = {{ d : d }}(u) + 1"),
        ("cos(x) + c", [("c", "c")], "cos(x) + {{ c : c }}"),
    ],
)
def test_symbols_are_marked_whole_and_never_inside_longer_names(
    typst: str, symbols: list[tuple[str, str]], marked: str
) -> None:
    assert wrap(typst, symbols)[0] == marked
    assert occurs(typst, symbols[-1][1])


@pytest.mark.parametrize(
    ("latex", "typst"),
    [
        (r"\vec v", "arrow(v)"),
        (r"\vec{\sigma}", "arrow(sigma)"),
        (r"\sigma_j", "sigma_j"),
        (r"U^{\dagger}", "U^dagger"),
        (r"\(\theta\)", "theta"),
        (r"\lvert\psi\rangle", None),
        (r"(j, k, l)", None),
    ],
)
def test_outline_seeds_simple_symbols_and_leaves_the_rest_to_the_author(
    latex: str, typst: str | None
) -> None:
    assert outline._typst(latex) == typst


def test_outline_meanings_become_plain_words() -> None:
    seeded = outline._symbols(
        {
            "symbols": [
                {"symbol": r"\sigma_j", "meaning": r"Pauli matrix \(X\) for \(j = 1\)"},
                {"symbol": "A", "meaning": "Square complex matrix"},
                {"symbol": "a", "meaning": "Real part"},
            ]
        }  # fmt: skip
    )
    assert [s["name"] for s in seeded] == ["sigma_j", "a_cap", "a"]
    assert seeded[0]["meaning"] == "Pauli matrix X for j = 1"


def test_outline_merges_only_sections_with_a_derivation_into_one_beat() -> None:
    from pathlib import Path

    from tum_mcp.course.content.study import DerivationBlock, StudyContent

    fixture = Path(__file__).parents[1] / "fixtures/course_app/content.json"
    unit = next(u for u in StudyContent.model_validate_json(fixture.read_bytes()).units
                if u.key == "weighted")  # fmt: skip
    # Its first section is a text block and an untitled definition, with no derivation.
    assert unit.blocks[0].title and not getattr(unit.blocks[1], "title", None)

    def first_section(item: object) -> tuple[list[list[str]], list[str]]:
        body = outline._unit(item, outline._Beats())  # type: ignore[arg-type]
        beats = body["chapters"][1]["beats"]
        refs = [[loc["ref"] for loc in beat["locators"]] for beat in beats]
        return refs, [entry["locator"]["ref"] for entry in body["left_to_page"]]

    # Without a derivation every block keeps its beat: merging them made beats say more than
    # their pictures showed.
    refs, left = first_section(unit)
    assert refs == [["blocks[0]"], ["blocks[1]"]] and "blocks[0]" not in left
    working = DerivationBlock.model_validate(
        {"kind": "derivation", "sources": ["sheet"],
         "groups": [{"lines": [{"latex": "d(v) = d(u) + w"}, {"latex": "= 3"}]}]}
    )  # fmt: skip
    blocks = (unit.blocks[0], working, *unit.blocks[2:])
    refs, left = first_section(unit.model_copy(update={"blocks": blocks}))
    assert refs == [["blocks[1]"]] and "blocks[0]" in left


def record(beat: str, kind: str = "work", **fields: object) -> dict:
    base = {"chapter": "c01", "beat": beat, "kind": kind, "shown": [], "named": [], "math": True,
            "drawing": False, "part_action": False, "board": False, "replaced": 0, "fill": 0.5,
            "math_size": 60, "formulas": []}  # fmt: skip
    return base | fields


def test_render_trace_finds_unnamed_symbols_static_formulas_and_replaced_working() -> None:
    from tum_mcp.course.media.video_content import compose_timing

    symbols = [{"name": "theta", "typst": "theta", "meaning": "Rotation angle"}]
    story = board([STAGES], symbols=symbols)
    timing = compose_timing(story, "a" * 64, "silent", {
        f"{b.key}/1": (6.0, None) for b in story.beats()})  # fmt: skip
    trace = [
        record("b01", "setup", math=False),
        record("b03", shown=["theta"]),  # used before it is named
        record("b04", shown=["theta"], replaced=2, fill=0.12, math_size=45),
    ]
    issues, summary = teaching_issues(story, timing, trace)
    found = {(issue["rule"], issue["beat"]) for issue in issues}
    assert ("symbols.introduced", "b03") in found
    assert ("symbols.introduced", "b04") not in found
    assert ("visual.formula_static", "b03") in found
    assert ("visual.replaced_working", "b04") in found
    assert ("layout.fill", "b04") in found and ("layout.viewing_size", "b04") in found
    assert summary["symbols_named_first"] == 0

    good = [
        record("b03", shown=["theta"], named=["theta"], part_action=True),
        record("b04", shown=["theta"], board=True, replaced=1, part_action=True),
    ]
    assert teaching_issues(story, timing, good)[0] == []


def test_formula_narration_faster_than_reading_speed_is_reported() -> None:
    from tum_mcp.course.media.video_content import compose_timing

    story = board([STAGES])
    fast = compose_timing(story, "a" * 64, "kokoro@" + "0" * 16, {
        f"{b.key}/1": (4.0, None) for b in story.beats()})  # fmt: skip
    slow = compose_timing(story, "a" * 64, "kokoro@" + "0" * 16, {
        f"{b.key}/1": (7.0, None) for b in story.beats()})  # fmt: skip
    assert any(i["rule"] == "pace.formula" for i in teaching_issues(story, fast, [])[0])
    assert not any(i["rule"] == "pace.formula" for i in teaching_issues(story, slow, [])[0])


def test_scene_helpers_take_declared_symbols_and_storyboard_keys() -> None:
    story = board([STAGES], symbols=[{"name": "theta", "typst": "a_0", "meaning": "Angle"}])
    good = (
        "from vnotes import NotesScene\n"
        "class C01(NotesScene):\n"
        "    def construct(self):\n"
        + "".join(f"        with self.beat('{b.key}'):\n            pass\n" for b in story.beats())
        + "        f = self.math('m3-0')\n"
        "        self.name(f, 'theta')\n"
        "        self.board().step('m4-0')\n"
    )
    assert not lint(good, story).errors
    bad = good.replace("'theta'", "'phi'").replace(".step('m4-0')", ".step(key)")
    errors = lint(bad, story).errors
    assert any("'phi' is not in the storyboard's symbols" in error for error in errors)
    assert any("board.step() needs a literal math key" in error for error in errors)


def test_a_presented_derivation_shows_each_of_its_worked_lines() -> None:
    from types import SimpleNamespace

    from tum_mcp.course.media.video_density import _working_shown

    lines = [
        SimpleNamespace(latex=x)
        for x in (
            "A - \\lambda I = \\begin{pmatrix}-\\lambda & 1\\end{pmatrix}",
            "\\det(A - \\lambda I) = -\\lambda^3",
        )
    ]
    step = SimpleNamespace(
        key="c1",
        blocks=(),
        explanation=(SimpleNamespace(kind="derivation", groups=(SimpleNamespace(lines=lines),)),),
        check=None,
    )
    exercise = SimpleNamespace(steps=(step,))
    data = board([STAGES]).model_dump(mode="json")
    work = data["chapters"][0]["beats"][2]
    work["locators"].append({"kind": "step", "ref": "c1", "fingerprint": "c" * 64})
    work["on_screen"] = [
        {"key": "only", "kind": "math", "typst": "det(A - lambda I) = -lambda^3",
         "source_latex": "\\det(A - \\lambda I) = -\\lambda^3"}
    ]  # fmt: skip
    from tum_mcp.course.content.exercises import Exercise

    skipped = ExerciseStoryboard.model_validate(data)
    errors = _working_shown(skipped, exercise)  # type: ignore[arg-type]
    assert errors and "worked line(s) 1 of 2" in errors[0]
    work["on_screen"].append(
        {
            "key": "first",
            "kind": "math",
            "typst": "A - lambda I = mat(-lambda, 1)",
            "source_latex": "A - \\lambda I = \\begin{pmatrix}-\\lambda & 1\\end{pmatrix}",
        }
    )
    assert not _working_shown(ExerciseStoryboard.model_validate(data), exercise)  # type: ignore[arg-type]
    assert Exercise  # the real model is what check_exercise passes


def test_a_computation_in_a_reason_is_shown_when_its_step_is_presented() -> None:
    # Two held-out videos said "(sqrt3+1)^2 = 4 + 2 sqrt3" and "140 + 253 = 393" aloud,
    # from a line's reason and a walkthrough action, and showed only the result.
    from types import SimpleNamespace

    from tum_mcp.course.content.study import DerivationBlock
    from tum_mcp.course.media.video_density import _inline_shown

    working = DerivationBlock.model_validate(
        {
            "kind": "derivation",
            "sources": ["sheet"],
            "groups": [{"lines": [
                {"latex": "\\lvert 11x\\rangle \\mapsto i\\lvert 11\\rangle (-iX\\lvert x\\rangle)",
                 "reason": "Phase: \\(T\\lvert 1\\rangle = e^{i\\pi/4}\\lvert 1\\rangle\\)."},
                {"latex": "= \\lvert 11\\bar{x}\\rangle",
                 "reason": "\\(i \\cdot (-i) = 1\\), and \\(X\\) flips the target."},
            ]}],
        }
    )  # fmt: skip
    step = SimpleNamespace(key="c3", blocks=(), explanation=(working,), check=None)
    exercise = SimpleNamespace(steps=(step,))
    data = board([STAGES]).model_dump(mode="json")
    work = data["chapters"][0]["beats"][2]
    work["locators"].append({"kind": "step", "ref": "c3", "fingerprint": "c" * 64})

    def errors() -> list[str]:
        return _inline_shown(ExerciseStoryboard.model_validate(data), exercise)  # type: ignore[arg-type]

    found = errors()
    # A bare symbol (\(X\)) is not a computation; the two equations are.
    assert len(found) == 1 and "2 of 2 equation(s)" in found[0]
    assert "i \\cdot (-i) = 1" in found[0]
    work["on_screen"] += [
        {"key": "phase", "kind": "math", "typst": "i dot (-i) = 1",
         "source_latex": "i \\cdot (-i) = 1"},
        {"key": "t1", "kind": "math", "typst": "T|1> = e^(i pi/4)|1>",
         "source_latex": "T\\lvert 1\\rangle = e^{i\\pi/4}\\lvert 1\\rangle"},
    ]  # fmt: skip
    assert not errors()
    work["on_screen"] = work["on_screen"][:-2]
    work["kind"] = "setup"  # a beat that only sets up the part owes none of its working
    assert not errors()


def test_a_layout_waiver_excuses_layout_but_not_teaching_findings() -> None:
    # A lab author waived six replaced-working findings in one video with layout waivers.
    from tum_mcp.course.media.video_content import compose_timing

    data = board([STAGES], symbols=[{"name": "d", "typst": "d", "meaning": "Depth"}])
    data = data.model_dump(mode="json")
    data["chapters"][0]["beats"][2]["layout_waiver"] = "The diagram fills the right half."
    story = ExerciseStoryboard.model_validate(data)
    timing = compose_timing(story, "a" * 64, "silent", {
        f"{b.key}/1": (6.0, None) for b in story.beats()})  # fmt: skip
    trace = [record("b03", shown=["d"], replaced=1, fill=0.1)]
    rules = {issue["rule"] for issue in teaching_issues(story, timing, trace)[0]}
    assert {"symbols.introduced", "visual.formula_static", "visual.replaced_working"} <= rules
    assert "layout.fill.waived" in rules


def test_a_diagram_on_screen_does_not_excuse_replaced_working() -> None:
    from tum_mcp.course.media.video_content import compose_timing

    story = board([STAGES])
    timing = compose_timing(story, "a" * 64, "silent", {
        f"{b.key}/1": (6.0, None) for b in story.beats()})  # fmt: skip
    trace = [record("b03", replaced=1, drawing=True, part_action=True)]
    rules = {issue["rule"] for issue in teaching_issues(story, timing, trace)[0]}
    assert "visual.replaced_working" in rules


def test_worked_source_lines_must_be_board_steps() -> None:
    story = board([STAGES])
    beats = "".join(
        f"        with self.beat('{b.key}'):\n            pass\n" for b in story.beats()
    )
    head = "from vnotes import NotesScene\nclass C01(NotesScene):\n    def construct(self):\n"
    loose = head + beats + "        self.math('m3-0')\n"
    errors = lint(loose, story, frozenset({"m3-0"})).errors
    assert any(error.startswith("working.board: 'm3-0'") for error in errors)
    stepped = head + beats + "        self.board().step('m3-0')\n"
    assert not lint(stepped, story, frozenset({"m3-0"})).errors
    # A reason may be a formula (the computation that justifies the line) or a label.
    reasoned = head + beats + "        self.board().step('m3-0', why='m4-0')\n"
    assert not lint(reasoned, story, frozenset({"m3-0"})).errors


@pytest.mark.parametrize(
    ("typst", "marked"),
    [
        ("A^2 = B = I", "A^2 {{ = : relation }} B = I"),
        ("= I", "{{ = : relation }} I"),
        ("a <= b = c", "a <= b {{ = : relation }} c"),
        ('"x = y" + z = 1', '"x = y" + z {{ = : relation }} 1'),
    ],
)
def test_the_first_relation_sign_is_marked_for_alignment(typst: str, marked: str) -> None:
    from tum_mcp.course.media.video_parts import _module

    assert _module.mark_relation(typst) == marked
