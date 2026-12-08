"""Videos that teach one mechanism with named symbols, not a fast survey of formulas.

The 5 December 2026 course videos passed every check while showing a new formula every
7 s, naming no symbol and replacing each line with the next. These tests pin the checks
that would have refused them."""

from pathlib import Path

import pytest

from tum_mcp.course.media import outline
from tum_mcp.course.media.video_content import (
    PACE,
    ExerciseStoryboard,
    beat_seconds,
)
from tum_mcp.course.media.video_density import density_errors
from tum_mcp.course.media.video_lint import lint
from tum_mcp.course.media.video_parts import occurs, wrap
from tum_mcp.course.media.video_teaching import symbol_errors
from tum_mcp.course.media.video_trace import teaching_issues
from tum_mcp.errors import CampusError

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
            "rules": 2,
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
    pace = PACE[2]
    assert beat_seconds(working) - beat_seconds(talking) == pytest.approx(pace.hold - pace.tail)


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
            "math_size": 60, "formulas": [], "shown_at": {}, "named_at": {}, "appear": {},
            "introduced": {}, "acted": [], "steps": []}  # fmt: skip
    return base | fields


def timed(story: ExerciseStoryboard, seconds: float = 6.0, sentences: int = 1):
    from tum_mcp.course.media.video_content import compose_timing

    return compose_timing(story, "a" * 64, "silent", {
        f"{b.key}/{i}": (seconds, None) for b in story.beats()
        for i in range(1, sentences + 1)})  # fmt: skip


def during(timing, beat: str, cue: int = 1, into: float = 1.0) -> float:
    """An absolute time `into` seconds after sentence `cue` of a beat starts."""
    return next(b for b in timing.beats if b.key == beat).cues[cue - 1].start + into


def test_render_trace_finds_unnamed_symbols_static_formulas_and_replaced_working() -> None:
    symbols = [{"name": "theta", "typst": "theta", "meaning": "Rotation angle"}]
    story = board([STAGES], symbols=symbols)
    timing = timed(story)
    trace = [
        record("b01", "setup", math=False),
        # theta appears in the first sentence of b03 and is never named
        record("b03", shown=["theta"], shown_at={"theta": during(timing, "b03")},
               introduced={"m3-0": 60}),
        record("b04", shown=["theta"], shown_at={"theta": during(timing, "b04")}, replaced=2,
               fill=0.12, introduced={"m4-0": 45}, acted=["m4-0"]),
    ]  # fmt: skip
    issues, summary = teaching_issues(story, timing, trace)
    found = {(issue["rule"], issue["beat"]) for issue in issues}
    assert ("symbols.introduced", "b03") in found
    assert ("symbols.introduced", "b04") not in found
    assert ("visual.formula_static", "b03") in found
    assert ("visual.formula_static", "b04") not in found
    assert ("visual.replaced_working", "b04") in found
    assert ("layout.fill", "b04") in found and ("layout.viewing_size", "b04") in found
    assert summary["symbols_named_first"] == 0

    good = [
        record("b03", shown=["theta"], shown_at={"theta": during(timing, "b03")},
               named_at={"theta": during(timing, "b03", into=2.0)},
               introduced={"m3-0": 60}, acted=["m3-0"]),
        record("b04", shown=["theta"], introduced={"m4-0": 56}, acted=["m4-0"]),
    ]  # fmt: skip
    assert teaching_issues(story, timing, good)[0] == []


def test_a_symbol_named_after_its_sentence_ends_is_late() -> None:
    # Whole-beat sets accepted a name in the last sentence for a symbol used in the first.
    data = board([STAGES], symbols=[{"name": "u", "typst": "U", "meaning": "Target gate"}])
    data = data.model_dump(mode="json")
    data["chapters"][0]["beats"][2]["narration"] = [SENTENCE, SENTENCE]
    story = ExerciseStoryboard.model_validate(data)
    timing = timed(story, sentences=2)
    shown = {"U": during(timing, "b03", 1)}

    def found(named: float) -> set[str]:
        trace = [record("b03", shown=["U"], shown_at=shown, named_at={"U": named})]
        return {issue["rule"] for issue in teaching_issues(story, timing, trace)[0]}

    assert "symbols.introduced" in found(during(timing, "b03", 2))
    assert "symbols.introduced" not in found(during(timing, "b03", 1, into=3.0))


def test_an_item_is_on_screen_by_the_end_of_the_sentence_that_says_it() -> None:
    # A held-out exercise said the absolute value in one beat and showed it a beat later.
    data = board([STAGES]).model_dump(mode="json")
    work = data["chapters"][0]["beats"][2]
    work["narration"] = [SENTENCE, SENTENCE]
    work["on_screen"][0]["cue"] = 1
    story = ExerciseStoryboard.model_validate(data)
    timing = timed(story, sentences=2)

    def rules(appear: dict) -> set[str]:
        trace = [record("b03", appear=appear)]
        return {issue["rule"] for issue in teaching_issues(story, timing, trace)[0]}

    assert "cue.unshown" in rules({})
    assert "cue.late" in rules({"m3-0": during(timing, "b03", 2)})
    assert not {"cue.late", "cue.unshown"} & rules({"m3-0": during(timing, "b03", 1)})


def test_a_worked_line_must_be_a_board_step_in_the_render() -> None:
    story = board([STAGES])
    timing = timed(story)
    trace = [record("b03")]
    issues = teaching_issues(story, timing, trace, frozenset({"m3-0"}))[0]
    assert any(i["rule"] == "working.board" for i in issues)
    trace = [record("b03", steps=["m3-0"])]
    issues = teaching_issues(story, timing, trace, frozenset({"m3-0"}))[0]
    assert not any(i["rule"] == "working.board" for i in issues)


def test_a_storyboard_under_the_first_rules_keeps_its_checks_and_pace() -> None:
    # Projects made before named symbols and visible working must still rebuild.
    from tum_mcp.course.media.video_content import compose_timing

    legacy = board([STAGES, STAGES], rules=1)
    assert legacy.rules == 1
    assert symbol_errors(legacy) == [] and density_errors(legacy, None) == []
    timing = compose_timing(legacy, "a" * 64, "silent", {
        f"{b.key}/1": (6.0, None) for b in legacy.beats()})  # fmt: skip
    assert timing.policy == PACE[1].policy
    # The first pace: 0.25 s lead-in, 6 s sentence, 0.2 s tail, whatever the beat shows.
    assert all(b.duration == pytest.approx(6.45) for b in timing.beats)
    trace = [record("b03", shown=["theta"], replaced=3, fill=0.05)]
    assert teaching_issues(legacy, timing, trace)[0] == []


def test_formula_narration_faster_than_reading_speed_is_reported() -> None:
    from tum_mcp.course.media.video_content import compose_timing

    story = board([STAGES])

    def paced(seconds: float) -> bool:
        timing = compose_timing(story, "a" * 64, "kokoro@" + "0" * 16, {
            f"{b.key}/1": (seconds, None) for b in story.beats()})  # fmt: skip
        return any(i["rule"] == "pace.formula" for i in teaching_issues(story, timing, [])[0])

    # 14 words: 4 s is 210 words a minute, 5.8 s about 145 (the chosen pace), 7 s 120.
    assert paced(4.0) and not paced(5.8) and paced(7.0)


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
    exercise = SimpleNamespace(steps=(step,), solution=SimpleNamespace(answers=()))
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
    exercise = SimpleNamespace(steps=(step,), solution=SimpleNamespace(answers=()))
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
    trace = [record("b03", shown=["d"], replaced=1, fill=0.1, introduced={"m3-0": 60})]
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
    # A step outside the beat that lists the line, or never reached, does not count.
    outside = head + beats + "        self.board().step('m3-0')\n"
    assert any("working.board" in e for e in lint(outside, story, frozenset({"m3-0"})).errors)
    inside = "with self.beat('b03'):\n            pass\n"
    stepped = head + beats.replace(inside, inside.replace(
        "pass", "self.board().step('m3-0')"))  # fmt: skip
    assert not lint(stepped, story, frozenset({"m3-0"})).errors
    # A reason may be a formula (the computation that justifies the line) or a label.
    reasoned = stepped.replace("step('m3-0')", "step('m3-0', why='m4-0')")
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


def test_a_fragment_of_a_worked_line_does_not_stand_in_for_it() -> None:
    from tum_mcp.course.media.video_density import _covered, _same

    line = _same("x = 1 + 2 = 3")
    assert not _covered(line, [_same("x = 1 + 2")])  # half of it
    assert not _covered(_same("x = 1"), [_same("2x = 10")])  # inside other terms
    assert _covered(line, [_same("y = x = 1 + 2 = 3")])  # within a longer chain
    assert _covered(line, [_same("x = 1 + 2"), _same("= 3")])  # split across two lines


def test_the_answer_a_step_reaches_is_working_to_show() -> None:
    # Exercise 5.2: the condition V^2 = U was the correct choice of a step's check, and the
    # video never showed it.
    from types import SimpleNamespace

    from tum_mcp.course.media.video_density import _inline_lines

    check = SimpleNamespace(kind="choice", correct="a", options=(
        SimpleNamespace(key="a", text="\\(V^2 = U\\)"),
        SimpleNamespace(key="b", text="\\(V\\) Hermitian")))  # fmt: skip
    step = SimpleNamespace(key="a2", blocks=(), explanation="", check=check)
    answer = SimpleNamespace(blocks=(SimpleNamespace(kind="formula", latex="V^2 = U"),))
    exercise = SimpleNamespace(steps=(step,), solution=SimpleNamespace(answers=(answer,)))
    found = _inline_lines(exercise)  # type: ignore[arg-type]
    assert found[("step", "a2")] == ["V^2 = U"]
    assert found[("answer", "answers[0]")] == ["V^2 = U"]


def test_symbol_checks_skip_numbers_and_respect_chapter_scope() -> None:
    from tum_mcp.course.media.video_teaching import symbolic

    assert not symbolic("sqrt(3) + 1 = 2.73") and not symbolic('"cost" = 4 dot 2')
    assert symbolic("V^2 = U") and symbolic("alpha + 1")
    data = board([STAGES, STAGES]).model_dump(mode="json")
    for beat in data["chapters"][0]["beats"] + data["chapters"][1]["beats"]:
        for item in beat["on_screen"]:
            item["typst"] = "140 + 253 = 393"
    numeric = ExerciseStoryboard.model_validate(data)
    assert "symbols.none" not in rules(symbol_errors(numeric))
    # 'c' appears only in c02's formulas, so a symbol limited to c01 is unused there.
    data["chapters"][1]["beats"][2]["on_screen"][0]["typst"] = "c = 1"
    data["symbols"] = [{"name": "c", "typst": "c", "meaning": "Cost", "chapters": ["c01"]}]
    assert "symbols.unused" in rules(symbol_errors(ExerciseStoryboard.model_validate(data)))
    data["symbols"][0]["chapters"] = ["c02"]
    assert "symbols.unused" not in rules(symbol_errors(ExerciseStoryboard.model_validate(data)))


def test_a_symbol_the_source_explains_is_declared_when_a_formula_shows_it() -> None:
    from tum_mcp.course.media.video_teaching import undeclared

    source = {"blocks": [{"kind": "formula", "latex": "V^2 = U", "symbols": [
        {"symbol": "V", "meaning": "Gate of the construction"},
        {"symbol": "U", "meaning": "Target gate"}]}]}  # fmt: skip
    data = board([STAGES]).model_dump(mode="json")
    data["chapters"][0]["beats"][2]["on_screen"][0]["typst"] = "V^2 = U"
    data["symbols"] = [{"name": "v", "typst": "V", "meaning": "Gate of the construction"}]
    errors = undeclared(ExerciseStoryboard.model_validate(data), source)
    assert len(errors) == 1 and "U (Target gate)" in errors[0] and "V (" not in errors[0]


def test_working_formulas_say_which_sentence_speaks_them() -> None:
    from tum_mcp.course.media.video_teaching import cue_errors

    story = board([STAGES])
    assert "cue.missing" in rules(cue_errors(story))
    data = story.model_dump(mode="json")
    for beat in data["chapters"][0]["beats"]:
        for item in beat["on_screen"]:
            item["cue"] = 1
    assert cue_errors(ExerciseStoryboard.model_validate(data)) == []
    data["chapters"][0]["beats"][2]["on_screen"][0]["cue"] = 2
    assert "cue.range" in rules(cue_errors(ExerciseStoryboard.model_validate(data)))


def lesson(beats: list[tuple[str, list[str]]], concepts: list[dict]):
    """A lesson storyboard from (kind, narration) beats with declared concepts."""
    from tum_mcp.course.media.video_content import Storyboard

    loc = {"kind": "summary", "ref": "summary", "fingerprint": "a" * 64}
    rows = [
        {"key": f"b{i:02d}", "kind": kind, "narration": said, "point": "Measuring",
         "intent": f"Picture {i}.", "locators": [loc]}
        for i, (kind, said) in enumerate(beats, 1)
    ]  # fmt: skip
    return Storyboard.model_validate(
        {"video": "01_measure", "rules": 2, "unit": "measurements", "unit_hash": "b" * 64,
         "title": "Measuring", "language": "en", "objectives": ["o1"], "concepts": concepts,
         "chapters": [{"key": "c01", "title": "Measure", "beats": rows}]}
    )  # fmt: skip


def test_a_term_the_narration_leans_on_is_declared_and_taught_first() -> None:
    # A viewer lost track at "orthonormal" and "eigenvalue", each said once, never explained.
    from tum_mcp.course.media.video_concepts import concept_errors

    said = ["Each term pairs an eigenvalue with its outcome.", "The two arrows are orthonormal."]
    story = lesson([("overview", ["What does a measurement tell us?"]), ("mechanism", said),
                    ("recap", ["So a measurement reads one eigenvalue."])], [])  # fmt: skip
    errors = concept_errors(story, ["Projective measurement"])
    assert len(errors) == 1 and errors[0].startswith("concepts.undeclared")
    assert "'eigenvalue' (b02)" in errors[0] and "'orthonormal' (b02)" in errors[0]

    eigen = {"term": "eigenvalue", "meaning": "How much a matrix stretches a direction it keeps",
             "kind": "new", "beat": "b03"}  # fmt: skip
    ortho = {"term": "orthonormal", "meaning": "At right angles and of length one",
             "kind": "recall", "beat": "b02", "unit": "qubits"}  # fmt: skip
    taught = lesson([("overview", ["What does a measurement tell us?"]), ("mechanism", said),
                     ("bridge", ["The arrow stays on its line.", "That factor is an eigenvalue."]),
                     ("recap", ["So a measurement reads one eigenvalue."])],
                    [eigen, ortho])  # fmt: skip
    rules = {error.split(" ", 1)[0] for error in concept_errors(taught)}
    assert rules == {"concepts.early"}  # b02 says it before b03 teaches it
    eigen["beat"] = "b02"
    rules = {error.split(" ", 1)[0] for error in concept_errors(lesson(
        [("overview", ["What does a measurement tell us?"]), ("mechanism", said[:1]),
         ("recap", ["So a measurement reads one eigenvalue."])], [eigen]))}  # fmt: skip
    assert rules == {"concepts.thin"}  # one sentence for a new concept


def test_two_new_concepts_in_one_beat_are_refused() -> None:
    from tum_mcp.course.media.video_concepts import concept_errors

    said = ["The arrow keeps its line, so it is an eigenvector.", "Its stretch is the eigenvalue."]
    concepts = [
        {"term": "eigenvector", "meaning": "A direction the matrix keeps", "kind": "new",
         "beat": "b02"},
        {"term": "eigenvalue", "meaning": "The stretch along that direction", "kind": "new",
         "beat": "b02"},
    ]  # fmt: skip
    story = lesson([("overview", ["Which directions survive?"]), ("mechanism", said),
                    ("recap", ["Directions and stretches."])], concepts)  # fmt: skip
    assert {e.split(" ", 1)[0] for e in concept_errors(story)} == {"concepts.dense"}


def test_concept_terms_match_plurals_and_hyphens_but_not_other_words() -> None:
    from tum_mcp.course.media.video_concepts import pattern

    assert pattern("eigenvalue").search("two Eigenvalues remain")
    assert pattern("inner product").search("the inner-product of the two")
    assert pattern("Measurement operators").search("one measurement operator per outcome")
    assert not pattern("trace").search("retrace the path")
    assert not pattern("norm").search("the normal vector")


def test_mathematics_typed_as_label_text_must_be_a_math_item() -> None:
    # A lab author wrote a whole teleportation derivation as labels, which no symbol,
    # working or formula check could see.
    from tum_mcp.course.media.video_teaching import screen_errors

    data = board([STAGES]).model_dump(mode="json")
    data["chapters"][0]["beats"][2]["on_screen"] += [
        {"key": "bell", "kind": "label", "text": "β₀₀   (|00⟩ + |11⟩) / √2"},
        {"key": "wire", "kind": "label", "text": "q₁"},
        {"key": "plain", "kind": "label", "text": "Alice measures both wires"},
    ]
    story = ExerciseStoryboard.model_validate(data)
    errors = [e for e in screen_errors(story.beats(), 2) if e.startswith("screen.notation")]
    assert len(errors) == 1 and "β₀₀" in errors[0] and "q₁" in errors[0]
    assert "Alice measures" not in errors[0]
    assert not [e for e in screen_errors(story.beats(), 1) if e.startswith("screen.notation")]


def test_a_working_sentence_said_over_a_still_screen_is_reported() -> None:
    data = board([STAGES]).model_dump(mode="json")
    data["chapters"][0]["beats"][2]["narration"] = [SENTENCE, SENTENCE]
    story = ExerciseStoryboard.model_validate(data)
    timing = timed(story, sentences=2)
    first = (during(timing, "b03", 1, 0.5), during(timing, "b03", 1, 1.5))
    second = (during(timing, "b03", 2, 0.5), during(timing, "b03", 2, 1.5))

    def static(plays: list) -> list[str]:
        trace = [record("b03", plays=plays)]
        return [i["detail"] for i in teaching_issues(story, timing, trace)[0]
                if i["rule"] == "cue.static"]  # fmt: skip

    assert static([first]) and "sentence(s) 2" in static([first])[0]
    assert not static([first, second])


def test_page_reasons_fit_the_kind_of_part_they_excuse() -> None:
    from tum_mcp.course.content.study import StudyContent
    from tum_mcp.course.media.video_content import Storyboard, series_errors

    fixture = Path(__file__).parents[1] / "fixtures/course_app/content.json"
    study = StudyContent.model_validate_json(fixture.read_bytes())
    unit = next(item for item in study.units if item.key == "bfs")
    text = next(i for i, b in enumerate(unit.blocks) if b.kind == "text")
    left = [{"locator": {"kind": "block", "ref": f"blocks[{text}]", "fingerprint": "0" * 64},
             "reason": "reference: the explanation is on the Study page"}]  # fmt: skip
    data = lesson([("overview", ["Where next?"]), ("recap", ["Layers."])], [])
    data = data.model_dump(mode="json") | {"left_to_page": left, "unit": "bfs"}
    errors, _ = series_errors(Storyboard.model_validate(data), 1, {}, unit)
    assert errors and "fit a text: 'list:'" in errors[0]


def test_a_university_concept_cannot_be_assumed() -> None:
    from tum_mcp.course.media.video_concepts import concept_errors

    said = ["The inner product of the two arrows is one.", "So the measurement operators fit."]
    concepts = [
        {"term": "inner product", "meaning": "Sum of products of coordinates", "kind": "assumed"},
        {"term": "measurement operators", "meaning": "One per outcome", "kind": "assumed"},
        {"term": "fraction", "meaning": "One number over another", "kind": "assumed"},
    ]
    story = lesson([("overview", ["What is measured?"]), ("mechanism", said),
                    ("recap", ["Measured."])], concepts)  # fmt: skip
    errors = concept_errors(story, ["Measurement operators"])
    assert [e.split(" ", 1)[0] for e in errors] == ["concepts.assumed"] * 2


def test_a_video_asks_the_viewer_to_work_out_a_step_before_showing_it() -> None:
    # Across the vq6 and vq7 lab videos no beat ever asked the viewer anything.
    from tum_mcp.course.media.video_teaching import predict_errors

    data = board([STAGES]).model_dump(mode="json")
    assert rules(predict_errors(ExerciseStoryboard.model_validate(data))) == {"predict.missing"}
    beats = data["chapters"][0]["beats"]
    beats[2].update(predict=True, pause_s=2)  # the first work beat asks; the next shows
    assert rules(predict_errors(ExerciseStoryboard.model_validate(data))) == {"predict.ask"}
    beats[2]["narration"] = [SENTENCE, "What is the next product?"]
    assert predict_errors(ExerciseStoryboard.model_validate(data)) == []
    beats[2]["predict"] = False
    beats[3].update(predict=True, pause_s=2, narration=["Which entry comes next?"])
    # The beat after b04 presents another part, so nothing shows the asked step.
    beats[4]["locators"] = [{"kind": "statement", "ref": "statement[0]", "fingerprint": "c" * 64}]
    assert rules(predict_errors(ExerciseStoryboard.model_validate(data))) == {"predict.reveal"}
    beats[3]["pause_s"] = 8  # a long silent hold: the viewer pauses the video instead
    with pytest.raises(ValueError, match="predict beat"):
        ExerciseStoryboard.model_validate(data)


@pytest.mark.parametrize(
    ("line", "shown", "covered"),
    [
        ("x = 1", ["x = 1 + 2"], False),  # a prefix of a longer side is not the line
        ("x = 1", ["2x = 1"], False),
        ("x = 1 + 2 = 3", ["y = x = 1 + 2 = 3"], True),
        ("= C", ["A = B = C"], True),  # a continuation line inside the chain
        ("= C", ["A = B + C"], False),
        ("a \\le b", ["c = a \\le b"], True),
    ],
)
def test_worked_lines_match_whole_sides_of_a_relation(
    line: str, shown: list[str], covered: bool
) -> None:
    from tum_mcp.course.media.video_density import _covered, _same

    assert _covered(_same(line), [_same(item) for item in shown]) is covered


def test_each_piece_of_a_split_worked_line_must_be_a_board_step() -> None:
    from types import SimpleNamespace

    from tum_mcp.course.media.video_density import worked_keys

    lines = [SimpleNamespace(latex="x = 1 + 2 = 3")]
    step = SimpleNamespace(key="c1", blocks=(), check=None, explanation=(
        SimpleNamespace(kind="derivation", groups=(SimpleNamespace(lines=lines),)),))  # fmt: skip
    exercise = SimpleNamespace(steps=(step,), solution=SimpleNamespace(answers=()))
    data = board([STAGES]).model_dump(mode="json")
    work = data["chapters"][0]["beats"][2]
    work["locators"].append({"kind": "step", "ref": "c1", "fingerprint": "c" * 64})
    work["on_screen"] = [
        {"key": "head", "kind": "math", "typst": "x = 1 + 2", "source_latex": "x = 1 + 2"},
        {"key": "tail", "kind": "math", "typst": "= 3", "source_latex": "= 3"},
    ]
    keys = worked_keys(ExerciseStoryboard.model_validate(data), exercise)  # type: ignore[arg-type]
    assert keys == {"head", "tail"}


def test_symbol_names_never_collide_whatever_the_source_spells() -> None:
    # "a", "a_2" and "{a}" once made the name allocator loop forever.
    symbols = outline._symbols({"symbols": [
        {"symbol": "a", "meaning": "x"}, {"symbol": "a_2", "meaning": "y"},
        {"symbol": "{a}", "meaning": "z"}]})  # fmt: skip
    names = [item["name"] for item in symbols]
    assert len(names) == len(set(names)) == 3


def test_board_steps_follow_the_source_order_and_a_predict_pause_stays_still() -> None:
    data = board([STAGES]).model_dump(mode="json")
    work = data["chapters"][0]["beats"][2]
    work["on_screen"].append({"key": "m3-1", "kind": "math", "typst": "c = d + e", "cue": 1})
    work.update(predict=True, pause_s=2, narration=["Which line comes next?"])
    story = ExerciseStoryboard.model_validate(data)
    timing = timed(story)
    end = next(b for b in timing.beats if b.key == "b03").cues[0].end
    worked = frozenset({"m3-0", "m3-1"})

    def found(**fields: object) -> set[str]:
        return {i["rule"] for i in teaching_issues(story, timing, [record("b03", **fields)],
                                                    worked)[0]}  # fmt: skip

    assert "working.order" in found(steps=["m3-1", "m3-0"])
    assert "working.order" not in found(steps=["m3-0", "m3-1"])
    assert "predict.hold" in found(steps=["m3-0", "m3-1"], plays=[[end + 1, end + 2]])
    assert "predict.hold" not in found(steps=["m3-0", "m3-1"], plays=[[end - 2, end - 1]])


def test_a_short_declared_word_does_not_cover_a_longer_term() -> None:
    from tum_mcp.course.media.video_concepts import concept_errors

    said = ["The eigenvalue is two.", "So the value doubles."]
    story = lesson([("overview", ["What doubles?"]), ("mechanism", said),
                    ("recap", ["Doubled."])],
                   [{"term": "value", "meaning": "A number", "kind": "assumed"}])  # fmt: skip
    errors = concept_errors(story)
    assert errors and "'eigenvalue'" in errors[0]


def test_a_legacy_scene_may_call_its_own_step_helpers() -> None:
    legacy = board([STAGES], rules=1)
    beats = "".join(
        f"        with self.beat('{b.key}'):\n            pass\n" for b in legacy.beats()
    )
    scene = (
        "from vnotes import NotesScene\nclass C01(NotesScene):\n    def construct(self):\n"
        + beats
        + "        tracker.step(0.5)\n"
    )
    assert not [e for e in lint(scene, legacy).errors if "step" in e]
    assert [e for e in lint(scene, board([STAGES])).errors if "step" in e]


@pytest.mark.parametrize(
    ("typst", "set_as"),
    [
        # A "(" once paired with a ket's "⟩": one giant bracket and a small real ")".
        ("Z (cos(theta/2) | 0 ⟩ + sin(theta/2) | 1 ⟩)",
         "Z (cos(theta\\/2) lr(|0⟩) + sin(theta\\/2) lr(|1⟩))"),
        ("⟨+ | psi⟩ = 1/sqrt(2)", "\\⟨+\\|psi\\⟩ = 1/sqrt(2)"),
        ("⟨psi | M | psi⟩", "\\⟨psi\\|M\\|psi\\⟩"),
        ("| 1 ⟩ ⟨ 0 | = A", "lr(|1⟩) \\⟨0\\| = A"),
        ("abs(alpha)^2 + |beta|^2 = 1", "abs(alpha)^2 + |beta|^2 = 1"),  # not Dirac notation
        # Spaced bars were set as two loose bars, 40% wider than an absolute value.
        ("p(0) = | alpha |^(2)", "p(0) = abs(alpha)^(2)"),
        ("| e^(i gamma) alpha |^(2) + | 0 ⟩", "abs(e^(i gamma) alpha)^(2) + lr(|0⟩)"),
        ("P(A | B) = P(B | A)", "P(A | B) = P(B | A)"),  # a single bar stays
        ("{x | x > 0}", "{x | x > 0}"),
        ("|alpha|^2 + |beta|^2 = 1", "|alpha|^2 + |beta|^2 = 1"),  # tight pairs stay paired
        ("angle.l psi | psi angle.r = | alpha |^(2)", "\\⟨psi\\|psi\\⟩ = abs(alpha)^(2)"),
        ("\\⟨ psi | M_m | psi \\⟩", "\\⟨ psi | M_m | psi \\⟩"),  # escaped by the author
        ("T|1⟩ = i X|x⟩", "T lr(|1⟩) = i X lr(|x⟩)"),  # "Tlr(" was an unknown variable
        ("| 0 ⟩ ⟨ 0 | = A , M = | 1 ⟩", "lr(|0⟩) \\⟨0\\| = A , M = lr(|1⟩)"),  # not one bracket
        ("p = || M_m | psi ⟩ ||^(2)", "p = norm(M_m lr(|psi⟩))^(2)"),  # spaced norm bars
        ("||x||^2", "||x||^2"),
    ],
)  # fmt: skip
def test_dirac_notation_is_set_in_self_contained_brackets(typst: str, set_as: str) -> None:
    from tum_mcp.course.media.video_parts import _module

    assert _module.dirac(typst) == set_as


def test_a_reason_beside_a_worked_line_is_not_taken_for_part_of_it() -> None:
    from types import SimpleNamespace

    from tum_mcp.course.media.video_density import worked_keys

    lines = [SimpleNamespace(latex="x = 1 + 2"), SimpleNamespace(latex="= 3")]
    step = SimpleNamespace(key="c1", blocks=(), check=None, explanation=(
        SimpleNamespace(kind="derivation", groups=(SimpleNamespace(lines=lines),)),))  # fmt: skip
    exercise = SimpleNamespace(steps=(step,), solution=SimpleNamespace(answers=()))
    data = board([STAGES]).model_dump(mode="json")
    work = data["chapters"][0]["beats"][2]
    work["locators"].append({"kind": "step", "ref": "c1", "fingerprint": "c" * 64})
    work["on_screen"] = [
        {"key": "first", "kind": "math", "typst": "x = 1 + 2", "source_latex": "x = 1 + 2"},
        {"key": "why", "kind": "math", "typst": "1 + 2 = 3", "source_latex": "1 + 2 = 3"},
        {"key": "second", "kind": "math", "typst": "= 3", "source_latex": "= 3"},
    ]
    keys = worked_keys(ExerciseStoryboard.model_validate(data), exercise)  # type: ignore[arg-type]
    assert keys == {"first", "second"}


def test_a_concept_no_lesson_teaches_is_taught_not_recalled() -> None:
    # A lab video "recalled" eigenvalues; the course never teaches them.
    from tum_mcp.course.media.video_concepts import concept_errors

    said = ["The arrow keeps its line.", "Its stretch factor is the eigenvalue."]
    eigen = {"term": "eigenvalue", "meaning": "How much a direction is stretched",
             "kind": "recall", "beat": "b02"}  # fmt: skip
    story = lesson([("overview", ["What stretches?"]), ("mechanism", said),
                    ("recap", ["Stretched."])], [eigen])  # fmt: skip
    assert rules(concept_errors(story)) == {"concepts.recall_from"}
    taught = lesson([("overview", ["What stretches?"]), ("mechanism", said),
                     ("recap", ["Stretched."])], [eigen | {"kind": "new"}])  # fmt: skip
    assert concept_errors(taught) == []
    # A term the course defines is recalled from its definition without naming the unit.
    defined = lesson([("overview", ["What stretches?"]), ("mechanism", said),
                      ("recap", ["Stretched."])], [eigen])  # fmt: skip
    assert concept_errors(defined, ["Eigenvalue"]) == []


@pytest.mark.parametrize(
    ("line", "refused"),
    [
        # A lab author placed eight legends at [4.25, -0.83, 0], where the Bloch sphere was.
        ("self.label('m3-0').move_to([4.25, -0.83, 0])", True),
        # Another set ½θ, α and β at computed points across their own triangle.
        ("self.legend('d').move_to(RIGHT * 3.9 + DOWN * 1.65)", True),
        ("self.math('tilt').move_to(origin + RIGHT * 0.5)", True),
        ("self.math('tilt').shift(UP)", True),
        ("self.legend('d')\n        key.move_to(RIGHT * 3.9)", True),  # named, then moved
        ("self.math('m1-0').move_to(LEFT * 3)", False),  # a formula, not a symbol label
        ("self.label('m3-0').move_to(node)", False),  # a label set on its own node
        ("self.place(self.label('m3-0'), region='left')", False),
        ("self.tag(self.math('tilt'), at=origin)", False),
    ],
)
def test_text_set_at_a_chosen_point_is_refused_before_rendering(line: str, refused: bool) -> None:
    from tum_mcp.course.media.video_content import ExerciseStoryboard

    data = board([STAGES]).model_dump(mode="json")
    data["chapters"][0]["beats"][0]["on_screen"].append(
        {"key": "tilt", "kind": "math", "typst": "1/2 theta"}
    )
    story = ExerciseStoryboard.model_validate(data)
    beats = "".join(
        f"        with self.beat('{b.key}'):\n            pass\n" for b in story.beats()
    )
    head = "from vnotes import NotesScene\nclass C01(NotesScene):\n    def construct(self):\n"
    errors = lint(head + beats + f"        key = {line}\n", story).errors
    assert any("chosen point" in e for e in errors) == refused, errors


def test_a_review_names_the_published_run_or_a_draft_with_the_same_content() -> None:
    from tum_mcp.course.media.video_project import _check_review

    body = "A fresh reviewer checked every sentence against its frame and found nothing missing."
    review = f"## Pause test\n\n{body}\n\n## First-time viewer\n\n{body}\n\nReviewed r-0000draft."
    _check_review(review, "r-00final", ("r-0000draft",))  # a draft run with the same content
    with pytest.raises(CampusError, match="must name the run"):
        _check_review(review, "r-00final", ())  # the draft was a different video
    with pytest.raises(CampusError, match="Pause test"):
        _check_review("## Pause test\n\nok\n\nr-00final", "r-00final")  # a heading alone


def test_a_series_shown_only_in_formulas_is_a_concept_to_declare() -> None:
    # A lab video turned a power series into cosine and sine; no sentence named the series.
    from tum_mcp.course.media.video_concepts import concept_errors

    story = lesson([("overview", ["What does the exponential do?"]),
                    ("mechanism", ["Sort the terms.", "They regroup."]),
                    ("recap", ["Regrouped."])], [])  # fmt: skip
    data = story.model_dump(mode="json")
    data["chapters"][0]["beats"][1]["on_screen"] = [
        {"key": "sum", "kind": "math", "typst": "1 - x^2/2! + x^4/4! - dots", "cue": 1}
    ]
    from tum_mcp.course.media.video_content import Storyboard

    errors = concept_errors(Storyboard.model_validate(data))
    assert errors and "'power series' (b02)" in errors[0]


@pytest.mark.parametrize(
    ("host", "command", "brief"),
    [
        ("claude", None, "Your only tools are Read, Grep and Glob"),
        ("codex", None, "read-only shell"),
        # The lab runs the trial's own checker: a Codex session briefed as Claude read nothing.
        ("claude", "/opt/bin/codex exec -s read-only {prompt}", "read-only shell"),
        ("codex", "claude -p {prompt} --allowedTools Read", "Your only tools are Read"),
    ],
)
def test_a_fresh_review_briefs_the_tools_of_the_session_that_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, host: str, command: str | None, brief: str
) -> None:
    from tum_mcp.course.media import video_project
    from tum_mcp.course.review import runner

    asked: list[str] = []
    packet = {
        "packet": "videos/.build/x/runs/r-00000000/pause",
        "working_sentences": ["b02 S1", "b02 S2", "b03 S1"],
    }
    monkeypatch.setattr(video_project, "pause_packet", lambda *_: packet)

    def ask(root: Path, prompt: str, host: str, command: str | None) -> dict:
        asked.append(prompt)
        # A prose answer for a sentence carries no verdict; only b02 S1 is judged.
        pause = [
            {"beat": "b02", "sentence": 1, "shown": True},
            {"beat": "b02", "sentence": 2, "missing": "All visible."},
        ]
        return {"pause": pause, "summary": "I could not open every sheet."}

    monkeypatch.setattr(runner, "_ask", ask)
    # It also judged one of three sentences, which records nothing.
    with pytest.raises(CampusError, match="judged 1 of 3 working sentences .*b02 S2"):
        video_project.fresh_review(tmp_path, "s", "r-00000000", host=host, command=command)
    assert brief in asked[0]


def test_silence_after_a_narrated_beat_is_short_and_a_question_holds_a_little_longer() -> None:
    # A lab series held 10 s after most formula beats, meeting the reading time with silence;
    # the viewer found every pause after a concept too long and can pause the video instead.
    from tum_mcp.course.media.video_content import Storyboard
    from tum_mcp.course.media.video_density import _holds

    story = lesson([("overview", ["What does a measurement tell us?"]),
                    ("mechanism", ["Apply the matrix.", "Which entry survives?"]),
                    ("mechanism", ["The first one."]), ("mechanism", ["Watch."])], [])  # fmt: skip
    data = story.model_dump(mode="json")
    beats = data["chapters"][0]["beats"]
    beats[0]["pause_s"] = 2  # at the limit
    beats[1].update(predict=True, pause_s=3)  # a question holds up to 3 s
    beats[2]["pause_s"] = 10
    beats[3].update(narration=[], pause_s=6)  # a silent animation needs its time
    errors = _holds(Storyboard.model_validate(data))
    assert len(errors) == 1 and errors[0].startswith("pace.hold b03: 10 s")


def test_a_letter_keeps_its_meaning_across_the_videos_watched_before() -> None:
    # A review of a lab series found α a weight in the first video and a phase in the second.
    from tum_mcp.course.media.video_content import Storyboard, symbol_drift

    def with_symbols(*pairs: tuple[str, str]) -> Storyboard:
        data = lesson([("overview", ["What is a qubit?"])], []).model_dump(mode="json")
        data["symbols"] = [{"name": n, "typst": n, "meaning": m} for n, m in pairs]
        return Storyboard.model_validate(data)

    first = with_symbols(("alpha", "Weight of zero"), ("theta", "Tilt from the north pole"))
    later = with_symbols(
        ("alpha", "Weight of zero in the input"),  # a refinement keeps the meaning
        ("theta", "Rotation angle"),
        ("lambda", "Eigenvalue"),  # new letters are free
    )
    errors = symbol_drift(later, [("01_qubits", first)])
    assert len(errors) == 1 and errors[0].startswith("symbols.series 'theta'")


@pytest.mark.parametrize(
    ("typst", "term"),
    [
        ("e^(A) = sum_(k = 0)^(oo) frac(1, k!) A^(k)", "power series"),
        ("alpha = e^(i gamma) cos(theta/2)", "complex exponential"),
        ("⟨ u_j | u_(j') ⟩ = delta_(j j')", "kronecker delta"),
        ("[ X , S ] = X S - S X", "commutator"),
        ("A = U mat(lambda_1, 0; 0, dots.down) U^(†)", "diagonal matrix"),
        ("abs(1 + i)^(2) = 1^(2) + 1^(2)", "complex number"),
        ("mat(overline(alpha), overline(beta))", "complex conjugate"),
        ("e^(i gamma) lr(|psi⟩) ≃ lr(|psi⟩)", "complex exponential"),
        ("lr(|psi⟩) ≃ lr(|phi⟩)", "equal up to a phase"),
        ("x in [a, b]", None),  # an interval is not a commutator
        ("delta_(x) = 0.1", None),  # one index is not a Kronecker delta
    ],
)
def test_notation_a_formula_shows_is_a_concept_to_declare(typst: str, term: str | None) -> None:
    # An independent review of a lab series found the newcomer lost at each of these, shown in
    # formulas that no sentence named.
    from tum_mcp.course.media.video_concepts import concept_errors
    from tum_mcp.course.media.video_content import Storyboard

    story = lesson([("overview", ["What happens next?"]),
                    ("mechanism", ["Look at this line.", "It holds."]),
                    ("recap", ["So it holds."])], [])  # fmt: skip
    data = story.model_dump(mode="json")
    data["chapters"][0]["beats"][1]["on_screen"] = [
        {"key": "line", "kind": "math", "typst": typst, "cue": 1}
    ]
    errors = concept_errors(Storyboard.model_validate(data))
    assert (term is not None and f"'{term}' (b02)" in errors[0]) if term else not errors, errors


@pytest.mark.parametrize(
    ("term", "said", "refused"),
    [
        ("inner product", "conjugate", True),  # a lab author never taught the conjugate
        ("ket", "basis", True),
        ("Eigenvalue", "eigenvector", True),
        ("Matrix exponential", "power series", True),
        ("normalization", "normalized", False),  # another spelling of the same term
        ("Eigenvalue", "eigenvalues", False),
        ("Orthogonal projection", "projector", False),
    ],
)
def test_spoken_forms_of_a_concept_are_spellings_of_its_term(
    term: str, said: str, refused: bool
) -> None:
    from tum_mcp.course.media.video_concepts import concept_errors

    concept = {"term": term, "meaning": "What it is.", "kind": "new", "beat": "b02",
               "said": [said]}  # fmt: skip
    story = lesson([("overview", ["What comes next?"]),
                    ("mechanism", [f"This is the {term}.", "It works like this."])],
                   [concept])  # fmt: skip
    aliases = [e for e in concept_errors(story) if e.startswith("concepts.alias")]
    assert bool(aliases) == refused, aliases


def test_each_sentence_the_fresh_review_found_unshown_is_answered_before_publishing() -> None:
    # Lab authors published with five sentences a video whose step the screen skipped.
    from tum_mcp.course.media.video_project import _check_answers

    unseen = [{"beat": "b05", "sentence": 2, "shown": False},
              {"beat": "b07", "sentence": 1, "shown": False}]  # fmt: skip
    answered = "## Pause test\n\nb05 S2: the product is now written out.\nb07 S1: kept, recap.\n"
    _check_answers(answered, unseen)
    with pytest.raises(CampusError, match="Not answered: b07 S1"):
        _check_answers("## Pause test\n\nb05 S2: written out.\n\n## Other\n\nb07 S1\n", unseen)
    _check_answers("## Pause test\n\nNothing to answer.\n", [])
