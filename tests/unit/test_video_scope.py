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


def test_storyboard_error_explains_how_to_split_a_beat_without_echoing_text(tmp_path: Path) -> None:
    import json

    from tum_mcp.course.media.video_project import stored_storyboard

    story = board([STAGES])
    path = tmp_path / "videos" / "storyboards" / f"{story.video}.json"
    path.parent.mkdir(parents=True)
    data = story.model_dump(mode="json")
    beats = data["chapters"][0]["beats"]
    beats[2]["narration"] = ["Private example."] * 13
    beats[2]["on_screen"][0]["cue"] = 13
    path.write_text(json.dumps(data))
    with pytest.raises(CampusError) as limits:
        stored_storyboard(tmp_path, story.video)
    detail = str(limits.value)
    assert "narration" in detail and "12" in detail and "cue" in detail
    assert "Private example" not in detail

    beats[2]["narration"].pop()
    beats[2]["on_screen"][0]["cue"] = 12
    beats[2]["key"] = "b07"
    path.write_text(json.dumps(data))
    with pytest.raises(CampusError, match="Beat keys must be unique and ascend"):
        stored_storyboard(tmp_path, story.video)


def rules(errors: list[str]) -> set[str]:
    return {error.split(" ", 1)[0].rstrip(":") for error in errors}


def test_a_formula_every_few_seconds_is_refused_and_a_steady_pace_passes() -> None:
    survey = board([[("setup", 0), ("strategy", 0), ("work", 4), ("work", 4), ("verify", 1),
                     ("answer", 0)]])  # fmt: skip
    assert "density.formula_rate" in rules(density_errors(survey, None))
    assert any("94.0 s" in message for message in density_errors(survey, None))
    assert "density.formula_rate" not in rules(density_errors(board([STAGES]), None))


def test_labeling_a_given_does_not_turn_it_into_a_new_calculation() -> None:
    from tum_mcp.course.media.video_density import formula_lines

    def lines(typst: str) -> int:
        beat = board([[("work", 1)]]).beats()[0]
        item = beat.on_screen[0].model_copy(update={"typst": typst})
        return formula_lines(beat.model_copy(update={"on_screen": (item,)}))

    for given in (
        '"Group A" quad 1/4',
        '3/4 "litres"',
        '"pre-test" quad 3',
        '"north-west"',
        '"Group A" quad {{ 1/4 : share }}',
    ):
        assert lines(given) == lines("1/4") == 0
    for step in (
        '"Group A" = 1/4',
        "1/4 + 1/2",
        "1/4 dot 1",
        '"A" quad x/y',
        '"A" = "B"',
        '"x = 2"',
        '"2 + 3"',
        '"x-y" quad 1/4',
        '"P" quad 1/2 quad 1/4',
        '"Group A" quad {{ 1/4 + 1/2 : share }}',
    ):
        assert lines(step) == 1


def test_formula_repair_reports_the_deficit_and_protects_separate_reveals() -> None:
    story = board([[("work", 4), ("work", 4)]])
    error = next(e for e in density_errors(story, None) if "density.formula_rate" in e)
    assert "more explanation" in error and "separate" in error and "cue" in error


def test_an_exercise_part_spends_most_of_its_time_on_the_working() -> None:
    frame = [("setup", 0), ("strategy", 0), ("verify", 0), ("answer", 0)]
    thin = board([[*frame[:2], ("work", 1), *frame[2:]]])
    assert "density.work_share" in rules(density_errors(thin, None))
    worked = board([[*frame[:2], *[("work", 1)] * 5, *frame[2:]]])
    assert "density.work_share" not in rules(density_errors(worked, None))


@pytest.mark.parametrize("signal", ["number", "check", "statement", "label", "bare", "words"])
def test_a_calculation_cannot_use_the_single_reading_allowance(signal):
    from tum_mcp.course.content.exercises import Exercise
    from tum_mcp.course.media.video_sources import VideoSource, check_exercise

    step = {
        "key": "divide",
        "purpose": "Determine how many crates.",
        "prompt": "How many crates?",
        "explanation": "Divide twelve by three.",
    }
    if signal == "check":
        step["check"] = {
            "kind": "numeric",
            "answer": 4,
            "unit": "crates",
            "feedback": "Divide by capacity.",
        }
    prompt = (
        r"Evaluate \(12/3\) for the number of crates."
        if signal == "statement"
        else "Pack twelve bottles in crates of three. How many crates?"
    )
    source = Exercise.model_validate(
        {
            "key": "problem",
            "label": "1",
            "title": "Packing bottles",
            "objectives": ["Determine the required capacity."],
            "sources": [{"key": "handout", "sha256": "c" * 64}],
            "statement": [{"kind": "text", "paragraphs": [prompt], "sources": ["handout"]}],
            "steps": [step],
            "solution": {
                "answers": [
                    {
                        "blocks": [
                            {"kind": "text", "paragraphs": ["Four crates."], "sources": ["handout"]}
                        ]
                    }
                ]
            },
        }
    )
    if signal in {"bare", "label"}:
        record = source.model_dump(mode="json")
        record["solution"]["answers"][0]["blocks"][0]["paragraphs"] = ["4 crates."]
        source = Exercise.model_validate(record)
    item = VideoSource("exercises/sheet/problem", source)
    statement, work, answer = [loc.model_dump(mode="json") for loc in item.locators()]
    data = board(
        [[(kind, 0) for kind in ("setup", "strategy", "work", "verify", "answer")]]
    ).model_dump(mode="json")
    data.update(answers=[answer], exercise_hash=item.teaching_hash)
    chapter = data["chapters"][0]
    chapter["answer"] = answer
    beats = chapter["beats"]
    for beat, locator, words in zip(
        beats,
        [statement, work, work, work, answer],
        [
            "We have twelve bottles and three spaces per crate.",
            "Pause and try it, how many crates?",
            "Divide the total of twelve bottles by the three spaces in each crate "
            "to get four full crates.",
            "Four groups of three hold twelve bottles, which uses every bottle exactly once.",
            "We need four crates.",
        ],
        strict=True,
    ):
        beat.update(narration=[words], locators=[locator])
    beats[1].update(predict=True, pause_s=2)
    if signal == "number":
        beats[2]["on_screen"] = [
            {"kind": "number", "value": 4, "key": "result", "cue": 1, "reveal": True}
        ]
    elif signal == "label":
        beats[2]["on_screen"] = [{"kind": "label", "text": "Four crates", "key": "result"}]
    errors = check_exercise(ExerciseStoryboard.model_validate(data), item).errors
    assert len(errors) == 1 and errors[0].startswith("density.work_share")


def test_a_one_step_reading_can_spend_time_on_the_counterexample() -> None:
    from tum_mcp.course.content.exercises import Exercise
    from tum_mcp.course.media.video_sources import VideoSource, check_exercise

    source = Exercise.model_validate(
        {
            "key": "problem",
            "label": "1",
            "title": "Compare the promises",
            "sources": [{"key": "handout", "sha256": "c" * 64}],
            "statement": [
                {"kind": "text", "paragraphs": ["Compare must and may."], "sources": ["handout"]}
            ],
            "objectives": ["Identify an obligation."],
            "steps": [
                {
                    "key": "compare",
                    "purpose": "Distinguish a duty from permission.",
                    "prompt": "Which word creates a duty?",
                    "explanation": "Must rules out refusal.",
                }
            ],
            "solution": {
                "answers": [
                    {"blocks": [{"kind": "text", "paragraphs": ["Must."], "sources": ["handout"]}]}
                ]
            },
        }
    )
    item = VideoSource("exercises/sheet/problem", source)
    statement, step, answer = [loc.model_dump(mode="json") for loc in item.locators()]
    data = board(
        [[("setup", 0), ("strategy", 0), ("work", 0), ("verify", 0), ("answer", 0)]]
    ).model_dump(mode="json")
    data.update(answers=[answer], exercise_hash=item.teaching_hash)
    chapter = data["chapters"][0]
    chapter["answer"] = answer
    beats = chapter["beats"]
    for beat, locator, words in zip(
        beats,
        [statement, step, step, step, answer],
        [
            "Compare the two promises.",
            "Pause and decide which word imposes a duty?",
            "Must creates an obligation because it rules out refusing the request.",
            "With may, refusal would still be possible.",
            "Only the first promise binds.",
        ],
        strict=True,
    ):
        beat.update(narration=[words], locators=[locator])
    beats[1].update(predict=True, pause_s=2)
    beats[2]["narration"].append(
        "The second version lets the witness decide whether to reply to a request."
    )
    assert not check_exercise(ExerciseStoryboard.model_validate(data), item).errors
    story = ExerciseStoryboard.model_validate(data)
    mixed = source.model_dump(mode="json")
    mixed.update(parts=["a", "b"], part_blocks={"a": "reading", "b": "count"})
    mixed["statement"][0].update(key="reading", title="Reading")
    mixed["statement"].append(
        {
            "key": "count",
            "title": "Count",
            "kind": "text",
            "paragraphs": [r"Calculate \(12/3\)."],
            "sources": ["handout"],
        }
    )
    mixed["steps"][0]["part"] = "a"
    mixed["steps"].append(
        {
            "part": "b",
            "key": "count",
            "purpose": "Divide.",
            "prompt": "How many crates?",
            "explanation": "Divide twelve by three.",
        }
    )
    mixed["solution"]["answers"][0]["label"] = "a"
    mixed["solution"]["answers"].append(
        {
            "label": "b",
            "blocks": [{"kind": "text", "paragraphs": ["Four."], "sources": ["handout"]}],
        }
    )
    assert not density_errors(story, Exercise.model_validate(mixed))
    algebra = source.model_dump(mode="json")
    algebra["steps"][0]["explanation"] = r"Divide by two to get \(x=2\)."
    assert "density.work_share" in rules(density_errors(story, Exercise.model_validate(algebra)))
    algebra = source.model_dump(mode="json")
    algebra["solution"]["answers"][0]["blocks"][0]["paragraphs"] = [r"\(x=2\)."]
    assert "density.work_share" in rules(density_errors(story, Exercise.model_validate(algebra)))
    extra_step = source.steps[0].model_copy(update={"key": "contrast"})
    multi = source.model_copy(update={"steps": (*source.steps, extra_step)})
    assert "density.work_share" in rules(density_errors(story, multi))
    beats[3]["locators"] = [answer]
    assert "density.work_share" in rules(
        density_errors(ExerciseStoryboard.model_validate(data), source)
    )
    beats[3]["locators"] = [step]
    beats[2]["on_screen"] = [{"key": "value", "kind": "math", "typst": "x=1", "cue": 1}]
    assert "density.work_share" in rules(
        density_errors(ExerciseStoryboard.model_validate(data), source)
    )
    beats[2]["on_screen"] = []
    beats[2]["narration"] = ["Read it."]
    assert "density.work_share" in rules(
        density_errors(ExerciseStoryboard.model_validate(data), source)
    )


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
    opening = outline._unit(unit, outline._Beats())["chapters"][0]["beats"][0]
    assert "blocks[2] (diagram)" in opening["intent"]
    assert "first sentence" in opening["intent"]
    assert all(loc["kind"] in {"summary", "objective"} for loc in opening["locators"])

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


def test_timing_warns_about_fast_working_before_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from tum_mcp.course.media import video_cli, video_project
    from tum_mcp.course.media.video_content import compose_timing

    story = board([STAGES])
    monkeypatch.setattr(video_cli, "require_video_notes", lambda: None)
    monkeypatch.setattr(video_project, "stored_storyboard", lambda *_: (story, b""))
    for seconds in (4.0, 5.8):
        measured = compose_timing(story, "a" * 64, "kokoro@" + "0" * 16, {
            f"{b.key}/1": (seconds, None) for b in story.beats()})  # fmt: skip
        monkeypatch.setattr(video_project, "timing", lambda *a, value=measured, **k: value)
        video_cli.timing(tmp_path, "example", "voice", False)
        action = json.loads(capsys.readouterr().out)["next_action"]
        if seconds == 4:
            assert "pace.formula" in action and "b03" in action and "b04" in action
            assert "b01" not in action
        else:
            assert "render --draft" in action and "pace.formula" not in action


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
    trace[0]["first_replacement"] = "cue 1, inputs → total"
    issues = teaching_issues(story, timing, trace)[0]
    lost = next(issue for issue in issues if issue["rule"] == "visual.replaced_working")
    assert "cue 1, inputs → total" in lost["detail"]


def test_size_finding_names_every_small_operand_in_one_pass() -> None:
    story = board([STAGES])
    sizes = {f"factor-{i}": 42 for i in range(7)}
    trace = [record("b03", introduced={**sizes, "sum": 37, "full": 56})]
    issues, _ = teaching_issues(story, timed(story), trace)
    detail = next(issue["detail"] for issue in issues if issue["rule"] == "layout.viewing_size")
    assert all(f"{key} 42 pt" in detail for key in sizes)
    assert "sum 37 pt" in detail and "full" not in detail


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


@pytest.mark.parametrize(
    ("term", "first", "second"),
    [
        ("deadline", "Soft deadline", "Firm deadline"),
        ("source", "Primary source", "Secondary source"),
        ("phase", "global phase", "relative phase"),
    ],
)
def test_related_course_terms_prompt_a_comparison_without_blocking(
    term: str, first: str, second: str
) -> None:
    from tum_mcp.course.media.video_concepts import concept_errors

    intro = ("mechanism", [f"Start with a {term}.", "Check the example."])
    declaration = [{"term": term, "meaning": "Object to compare", "kind": "new", "beat": "b01"}]
    comparison = f"Compare a {first} with a {second}."
    story = lesson([intro, ("bridge", [f"Take a {first}."]), ("recap", [comparison])], declaration)
    warnings = []
    assert not concept_errors(story, [term, second, first], warnings=warnings)
    assert len(warnings) == 1
    assert f"{first} (b02)" in warnings[0] and f"{second} (b03)" in warnings[0]
    assert warnings[0].count(first) == 1
    warnings.clear()
    together = lesson([intro, ("bridge", [comparison])], declaration)
    assert not concept_errors(together, [term, first, second], warnings=warnings)
    assert not concept_errors(story, [term, first], warnings=warnings)
    assert not warnings
    assert "concepts.undeclared" in concept_errors(lesson([intro], []), [term])[0]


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
        {"key": "place", "kind": "label", "text": "Αθήνα και Σπάρτη"},
        {"key": "city", "kind": "label", "text": "η πόλη"},
        {"key": "river", "kind": "label", "text": "Ο ποταμός"},
        {"key": "angle", "kind": "label", "text": "Angle θ"},
    ]
    story = ExerciseStoryboard.model_validate(data)
    errors = [e for e in screen_errors(story.beats(), 2) if e.startswith("screen.notation")]
    assert len(errors) == 1 and "β₀₀" in errors[0] and "q₁" in errors[0]
    assert "Angle θ" in errors[0]
    assert "Alice measures" not in errors[0] and "Αθήνα" not in errors[0]
    assert "πόλη" not in errors[0] and "ποταμός" not in errors[0]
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
    comparison = record("b03", plays=[first], grid_only=True)
    assert not any(
        i["rule"] == "cue.static" for i in teaching_issues(story, timing, [comparison])[0]
    )
    assert any(
        i["rule"] == "cue.static"
        for i in teaching_issues(story, timing, [comparison | {"plays": []}])[0]
    )
    data["chapters"][0]["beats"][2].update(
        predict=True, pause_s=2, narration=[SENTENCE, "Which entry changes?"]
    )
    story = ExerciseStoryboard.model_validate(data)
    assert not static([first])
    assert "sentence(s) 1" in static([])[0]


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


def test_assumed_notation_still_needs_a_first_use_check() -> None:
    from tum_mcp.course.media.video_concepts import notation_warnings

    story = board(
        [[("setup", 0), ("work", 2), ("verify", 0)]],
        concepts=[
            {"term": "complex exponential", "meaning": "Unit circle factor", "kind": "assumed"},
            {"term": "fraction", "meaning": "A ratio", "kind": "assumed"},
        ],
    )
    setup, work, verify = story.beats()

    def warnings(formula: str) -> list[str]:
        items = tuple(item.model_copy(update={"typst": formula}) for item in work.on_screen)
        revised = work.model_copy(update={"on_screen": items})
        chapter = story.chapters[0].model_copy(update={"beats": (setup, revised, verify)})
        return notation_warnings(story.model_copy(update={"chapters": (chapter,)}))

    assert not warnings("frac(1,2)")
    assert not warnings('"e^(i phi)"')
    notes = warnings("e^(i phi) sin(theta/2)")
    assert len(notes) == 1
    assert all(t in notes[0] for t in ("assumed", "complex exponential", "b02", "m2-0"))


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
    for question in ("次の積は何ですか？", "ما هو الناتج؟", "Which term follows?”"):
        beats[2]["narration"] = [SENTENCE, question]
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
        ("[A, B] = 0", "commutator"),
        ("[A, B] != 0", "commutator"),
        ("[X, Y] = 2 i Z", "commutator"),
        ("[sigma_x, sigma_y] = 2 i sigma_z", "commutator"),
        ("bracket.l X, S bracket.r = X S - S X", "commutator"),
        ("[A, B] = [0, 1]", None),
        ("A[I, J] = 0", None),
        ("P[A, B] = 1 - p", None),
        ("Cov[X, Y] = 0", None),
        ("[A, B] = (1, -1)", None),
        ("[{{ X : x }}, {{ Y : y }}] = X Y - Y X", "commutator"),
        ("{{ [X, S] : pair }} = X S - S X", "commutator"),
        ("v_1, dots, v_n != 0", None),
        ("x_1 != x_2, ..., x_n", None),
        ("n! = 1 * 2 * ... * n", None),
        ("n! = n dot (n - 1) dots 1", None),
        ("n! = n (n - 1) (n - 2) ... 1", None),
        ("1 + x + x^2/2! + dots", "power series"),
        ("A = mat(a, dots, b; dots.v, dots.down, dots.v; c, dots, d)", None),
        ("mat(0,1,dots,1;1,0,dots,1;dots.v,dots.v,dots.down,dots.v;1,1,dots,0)", None),
        ("mat(1,0,b;0,dots.down,0;c,0,1)", None),
        ("mat(a,0,dots;0,dots.down,0;dots,0,b)", "diagonal matrix"),
        ("A = U mat(lambda_1, 0; 0, dots.down) U^(†)", "diagonal matrix"),
        ("abs(1 + i)^(2) = 1^(2) + 1^(2)", "complex number"),
        ("mat(overline(alpha), overline(beta))", "complex conjugate"),
        ("vec(overline(alpha), overline(beta))", "complex conjugate"),
        ("vec(1, 2) + overline(v)", None),
        ("f^*(i) = g(i) + h^*(i)", None),
        ("abs(x - x^*)^2", None),
        ("x^* := arg min_x abs(A x - b)^2", None),
        ("x^* in arg min_x abs(A x - b)^2", None),
        ("z^ast = a - b i", "complex conjugate"),
        ("|psi angle.r ≃ |phi angle.r", "equal up to a phase"),
        ("alpha^* alpha = abs(alpha)^2", "complex conjugate"),
        ("abs(alpha)^2 = alpha alpha^ast", "complex conjugate"),
        ("overline(z) z = abs(z)^2", "complex conjugate"),
        ("abs(z)^2 = z dot overline(z)", "complex conjugate"),
        ("z^* z = |z|^2", "complex conjugate"),
        ("z^*z = |z|^2", "complex conjugate"),
        ("overline(z) times z = abs(z)^2", "complex conjugate"),
        ("lr(|z|)^2 = z * z^(ast)", "complex conjugate"),
        ("|x|^2 >= |x^ast|^2", None),
        ("abs(x)^2 >= abs(x^ast)^2", None),
        ("abs(x^*)^2 <= abs(x)^2", None),
        ("abs(x)^2 + overline(y)", None),
        ("e^(i gamma) lr(|psi⟩) ≃ lr(|psi⟩)", "complex exponential"),
        ("lr(|psi⟩) ≃ lr(|phi⟩)", "equal up to a phase"),
        ("pi ≃ 3.14", None),
        ("b^* = 1.92", None),
        ("overline(x) = sum_(j=1)^n x_j / n", None),
        ("x^(ast) = arg min f(x)", None),
        ("x^* = arg min_i f(i)", None),
        ("i^ast = arg min_i abs(x_i - x^ast)^2", None),
        ("i^ast = arg min_i abs(x^ast - i)^2", None),
        ("j^ast = arg min_j abs(x^ast - j)^2", None),
        ("i^ast = arg min_(i in S) abs(x^ast - i)^2", None),
        ("i^ast = arg min_i abs(x^ast - i)^2 quad i^2 = -1", "complex number"),
        ("k^* = arg max_k abs(z_(k))^2 quad abs(z_(k))^2 = z_(k) z_(k)^*", "complex conjugate"),
        ("abs(z_(k))^2 = z_k^* z_(k)", "complex conjugate"),
        ("abs(z_(k))^2 = z_j^* z_(j)", None),
        ("j^ast = arg min_j abs(x_j - x^ast)^2", None),
        ("k^* = arg max_k abs(z_k)^2 quad abs(z_k)^2 = z_k z_k^*", "complex conjugate"),
        ("k^* = arg max_k abs(z_k)^2 quad abs(z_k)^2 = z_k^* z_k", "complex conjugate"),
        ("arg max_i abs(x_i)^2 = i^*", None),
        ("x^* = arg min_i abs(overline(z) - i)^2", "complex conjugate"),
        ("i^2 = -1, sum_(i=1)^n x_i", "complex number"),
        ("sum_(i=1)^n x_i + e^(i theta)", "complex exponential"),
        ("sum_(i in S) i^2, i^2 = -1", "complex number"),
        ("sum_(n=1)^oo 1/n^2", None),
        ("sum_(n=1)^oo a_n x^n", "power series"),
        ("sum_(k=0)^oo x^(2 k) / (2 k)!", "power series"),
        ("sum_(k=0)^oo x^(2 k+1) / (2 k+1)!", "power series"),
        ("sum_(k=0)^oo 1 / (2 k+1)^2", None),
        ("x in [a, b]", None),  # an interval is not a commutator
        ("x in [A, B]", None),
        ("x ∈ [A, B]", None),
        ("x in [A, B], [X,Y] = X Y - Y X", "commutator"),
        ("Q = [S, A]", None),
        ("I = [A, B]", None),
        ("sum_(i=1)^n i^2", None),
        ("sum_(i=1)^n (1 + i)", None),
        ("sum_(i=1)^n (n - i^2)", None),
        ("sum_(i=1)^n (i^2 + (n-i)^2)", None),
        ("sum_(i=1)^n [(n-i)^2 + i^2]", None),
        ("sum_(i=1)^n {x_i + [i^2 - 1]}", None),
        ("sum_(i=1)^n [(n-i)^2 + i^2] + i^2", "complex number"),
        ("prod_(i in S) ((1+i) (1-i)) + i^2 = -1", "complex number"),
        ("sum_(i=1)^n ((i^2 + (n-i)^2)) + e^(i theta)", "complex exponential"),
        ("sum_(i=1)^n e^(-i)", None),
        ("sum_(i=1)^n (n - i^2) + e^(i theta)", "complex exponential"),
        ("sum_(i in S) i^2", None),
        ("sum_(i ∈ S) i^2", None),
        ("sum_(i=1)^(oo) a_i x^i", "power series"),
        ("a_(1 + i)", None),
        ("i^2 = -1", "complex number"),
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
    if term:
        assert any(f"'{term}' (b02)" in error for error in errors), errors
    else:
        assert not errors, errors


def test_branching_does_not_teach_a_bra_or_complex_conjugation() -> None:
    from tum_mcp.course.media.video_concepts import concept_errors
    from tum_mcp.course.media.video_content import Storyboard

    story = lesson(
        [("mechanism", ["Compare the branching factor.", "Count the children."])],
        [{"term": "branching factor", "kind": "new", "beat": "b01", "meaning": "Child count"}],
    )
    data = story.model_dump(mode="json")
    beat = data["chapters"][0]["beats"][0]
    beat["on_screen"] = [{"key": "line", "kind": "math", "typst": "b^* = 1.92", "cue": 1}]
    assert not concept_errors(Storyboard.model_validate(data))
    beat["on_screen"][0]["typst"] = "mat(overline(alpha), overline(beta))"
    assert any("complex conjugate" in e for e in concept_errors(Storyboard.model_validate(data)))


@pytest.mark.parametrize(
    "signal", ["|psi⟩", "|psi angle.r", "chevron.l x |", "A^dagger", "e^(i gamma)", "i^2 = -1"]
)
def test_conjugate_in_a_different_beat_from_complex_notation(signal: str) -> None:
    from tum_mcp.course.media.video_concepts import concept_errors
    from tum_mcp.course.media.video_content import Storyboard

    data = lesson(
        [("overview", ["Start here."]), ("mechanism", ["Multiply the entries."])], []
    ).model_dump(mode="json")
    intro, work = data["chapters"][0]["beats"]
    intro["on_screen"] = [{"key": "given", "kind": "math", "typst": signal, "cue": 1}]
    work["on_screen"] = [{"key": "pair", "kind": "math", "typst": "overline(alpha) beta", "cue": 1}]
    assert any(
        "'complex conjugate' (b02)" in e for e in concept_errors(Storyboard.model_validate(data))
    )


@pytest.mark.parametrize(
    ("words", "formula"),
    [
        ("Compare the estimates.", "b^* = 1.92"),
        ("Read the winning index.", "i^ast = 3"),
        ("Use the two means.", "vec(overline(x), overline(y))"),
        ("Use these two means.", "vec(overline(x), overline(y))"),
        ("Compare group means.", "mat(overline(x), overline(y))"),
        ("Compare distances to the mean.", "i^* = arg min_i abs(overline(z) - i)^2"),
        ("Find the centroid from both means.", "vec(overline(x), overline(y))"),
    ],
)
def test_graph_and_average_notation_dont_require_conjugation(words: str, formula: str) -> None:
    from tum_mcp.course.media.video_concepts import concept_errors
    from tum_mcp.course.media.video_content import Storyboard

    data = lesson([("overview", ["Start here."]), ("mechanism", [words])], []).model_dump(
        mode="json"
    )
    intro, work = data["chapters"][0]["beats"]
    intro["on_screen"] = [{"key": "given", "kind": "math", "typst": "G = ⟨V, E⟩", "cue": 1}]
    work["on_screen"] = [{"key": "pair", "kind": "math", "typst": formula, "cue": 1}]
    assert not concept_errors(Storyboard.model_validate(data))
    if "overline" in formula:
        work["narration"] = ["The bar means conjugate each entry."]
        assert "'complex conjugate' (b02)" in concept_errors(Storyboard.model_validate(data))[0]


@pytest.mark.parametrize(
    ("term", "said", "refused"),
    [
        ("inner product", "conjugate", True),  # a lab author never taught the conjugate
        ("ket", "basis", True),
        ("Eigenvalue", "eigenvector", True),
        ("Matrix exponential", "power series", True),
        ("normalization", "normalized", False),  # another spelling of the same term
        ("unitary", "unitarity", False),
        ("linearity", "linear", False),
        ("singular", "singularities", False),
        ("unitary", "unit", True),
        ("linear", "nonlinearity", True),
        ("unitarity", "Hermitian", True),
        ("parity", "par", True),
        ("seminar", "seminary", True),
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


@pytest.mark.parametrize(("term", "form"), [("unitarity", "unitary"), ("linear", "linearity")])
def test_spoken_property_still_needs_teaching(term, form):
    from tum_mcp.course.media.video_concepts import concept_errors

    spoken = [("overview", [f"Consider {form}."]), ("mechanism", ["Apply it.", "Check it."])]
    concept = {"term": term, "meaning": "A property.", "said": [form]}
    assumed = lesson(spoken, [concept | {"kind": "assumed"}])
    late = lesson(spoken, [concept | {"kind": "new", "beat": "b02"}])
    assert any(e.startswith("concepts.assumed") for e in concept_errors(assumed))
    assert any(e.startswith("concepts.early") for e in concept_errors(late))


@pytest.mark.parametrize(
    ("term", "phrase"),
    [
        ("prior", "Multiply the prior odds by three."),
        ("prior", "Multiply the prior by the likelihood."),
        ("prior", "Set the prior to one half."),
        ("norm", "Divide by the norm of the vector."),
        ("norm", "Divide by the norm of our vector."),
        ("norm", "Divide by the Euclidean norm."),
        ("determinant", "Take the determinant of the matrix."),
        ("determinant", "Take the determinant of the square matrix."),
        ("determinant", "Compute the matrix determinant."),
    ],
)
def test_technical_uses_without_study_definitions(term, phrase):
    from tum_mcp.course.media.video_concepts import concept_errors

    beats = [("mechanism", [phrase, "Use this value to check the result."])]
    assert "concepts.undeclared" in rules(concept_errors(lesson(beats, [])))
    concept = {"kind": "assumed", "term": term, "meaning": "Technical meaning"}
    assert "concepts.assumed" in rules(concept_errors(lesson(beats, [concept])))
    concept.update(kind="new", beat="b01")
    assert not concept_errors(lesson(beats, [concept]))


def test_common_words_are_not_math_prerequisites_but_course_terms_still_count() -> None:
    from tum_mcp.course.media.video_concepts import concept_errors

    text = [
        "On the basis of this letter, the second phase challenges the social norm.",
        "This loop spans four lines and uses the plus operator.",
        "The judge found the evidence admissible.",
        "The projector casts a shadow.",
        "The characters are entangled in a dispute.",
        "The treaty aimed to normalize relations and avoid political entanglement.",
        "The treaty normalized relations. Normalization followed.",
        "Income was the primary determinant of access to care.",
        "The zoning variance allows a steeper gradient here.",
        "Check the prior agreement prior to the vote.",
        "This social norm of our community changed.",
    ]
    story = lesson([("overview", ["Which passage?"]), ("mechanism", text)], [])
    assert not concept_errors(story)
    assert "'phase' (b02)" in concept_errors(story, ["phase"])[0]
    assert "'admissible' (b02)" in concept_errors(story, ["admissible"])[0]
    assert "'determinant' (b02)" in concept_errors(story, ["determinant"])[0]
    assert "'normalized' (b02)" in concept_errors(story, ["normalized"])[0]
    for phrase in (
        "admissible heuristic",
        "entangled state",
        "orthogonal projector",
        "quantum entanglement",
        "gradient descent",
        "sample variance",
        "matrix determinant",
        "normalized vector",
    ):
        technical = lesson([("mechanism", [f"Use the {phrase}."])], [])
        assert concept_errors(technical), phrase
    technical = lesson([("mechanism", ["A global phase leaves the probabilities alone."])], [])
    assert "'global phase'" in concept_errors(technical)[0]
    prior = lesson([("mechanism", ["Prior to the draw, check the label."])], [])
    assert not concept_errors(prior, ["prior"])
    ordinary = lesson([("mechanism", ["The promise was unconditional prior to the signing."])], [])
    assert not concept_errors(ordinary, ["prior"])
    personal = lesson([("mechanism", ["We told her prior to the signing."])], [])
    assert not concept_errors(personal, ["prior"])
    both = lesson([("mechanism", ["Prior to sampling, set the prior to one half."])], [])
    assert "'prior'" in concept_errors(both, ["prior"])[0]
    mixed = lesson([("mechanism", ["Prior to the draw, set the prior."])], [])
    assert "'prior'" in concept_errors(mixed, ["prior"])[0]
    technical = lesson([("mechanism", ["Set the prior to one half."])], [])
    assert any("'prior'" in e for e in concept_errors(technical, ["prior"]))
    taught = lesson(
        [
            ("overview", ["Prior to the draw, check the label."]),
            ("mechanism", ["Set the prior to one half.", "Both outcomes start equally likely."]),
        ],
        [{"term": "prior", "kind": "new", "beat": "b02", "meaning": "Starting probability"}],
    )
    assert not concept_errors(taught, ["prior"])


def test_review_dispositions_are_specific_to_the_finding_and_the_fresh_session() -> None:
    from tum_mcp.course.media import video_project

    review = {
        "run": "r-abcdef01",
        "recorded_at": "2026-01-01T10:00:00+00:00",
        "pause": [{"beat": "b02", "sentence": 3, "missing": "Both branches."}],
        "viewer": [],
    }
    (key,) = video_project._findings(review)
    reason = f"False alarm {key} | b02 S3 displays both branches beside the evidence."
    for bad in (
        reason.replace("b02", "b03"),
        reason.replace("S3", "S2"),
        f"False alarm {key} | b02 everything looks fine to me.",
        reason + "\n" + reason,
    ):
        with pytest.raises(CampusError, match="unresolved"):
            video_project._resolve_findings(bad.encode(), review)
    assert b"Both branches." in video_project._resolve_findings(reason.encode(), review)
    newer = review | {"recorded_at": "2026-01-01T10:00:01+00:00"}
    with pytest.raises(CampusError, match="unresolved"):
        video_project._resolve_findings(reason.encode(), newer)


def test_a_bridge_only_lesson_still_gets_a_pause_review() -> None:
    from tum_mcp.course.media.video_project import _review_beats

    story = lesson([("overview", ["Which difference?"]), ("bridge", ["Find the clause."])], [])
    assert _review_beats(story) == {"b02"}


def test_newcomer_evidence_refers_to_the_beat_even_with_a_null_sentence() -> None:
    from tum_mcp.course.media import video_project

    viewer = {"beat": "b01", "sentence": None, "term": "depth", "kind": "unexplained"}
    review = {"run": "r-abcdef01", "pause": [], "viewer": [viewer]}
    (key,) = video_project._findings(review)
    evidence = f"False alarm {key} | b01 labels depth as the number of edges from the root."
    assert b"depth" in video_project._resolve_findings(evidence.encode(), review)


@pytest.mark.parametrize("index", ["(+)", "-", "i", "12", '"out"', "(i+1)"])
def test_power_stays_outside_the_selected_indexed_symbol(index):
    from tum_mcp.course.media.video_parts import _module

    term = f"X_{index}"
    marked, names = wrap(f"{term}^2 = {term}", [("term", term)])
    fixed, exclude = _module.grouped_powers(marked)
    assert names == ["term"] and exclude == {"term": "_power-term"}
    assert fixed == ("{{ " + term + "^{{ 2 : _power-term }} : term }} = {{ " + term + " : term }}")
    for literal in ('"{{ x_i : term }}^2"', "{{ x_i : term }}", "{{ x : term }}^2"):
        assert _module.grouped_powers(literal) == (literal, {})


def test_named_matrix_entries_keep_delimiters_and_nested_functions() -> None:
    from tum_mcp.course.media.video_parts import _module

    group = _module.grouped_rows
    assert group("mat(1, 0; {{ frac(1, 2), -1 : row }})") == (
        "mat(1, 0; {{ frac(1, 2) : row }}, {{ -1 : row }})"
    )
    assert group('vec({{ "a,b", 2 : pair }})') == 'vec({{ "a,b" : pair }}, {{ 2 : pair }})'
    assert group("mat({{ 1; -1; : pair }})") == "mat({{ 1 : pair }}; {{ -1 : pair }}; )"
    for literal in (
        '"mat({{ 1; -1 : pair }})"',
        "mat({{ 1 : a }}; {{ -1 : b }})",
        "{{ mat(1; -1) : column }}",
        "mat({{ (x,y) : point }}; 2)",
        "mat({{ [1,2] : range }}; 2)",
        "mat(f({{ a, b : args }}); 0)",
        "[0, 1) union {{ A : a }} union (2, 3]",
        "mat({{ ]0, 1[; ]1, 2[ : iv }})",
    ):
        assert group(literal) == literal


def test_nested_and_quoted_rows_preserve_named_parts() -> None:
    from tum_mcp.course.media.video_parts import _module

    group = _module.grouped_rows
    assert group('[[{{ A : a }}, B], "cost"(v)]') == (
        'lr(bracket.l lr(bracket.l {{ A : a }}, B bracket.r), "cost"(v) bracket.r)'
    )
    assert group('[{{ x : a }}, "]"]') == 'lr(bracket.l {{ x : a }}, "]" bracket.r)'


def test_grouped_comparison_preserves_literal_separator_and_nested_calls() -> None:
    from tum_mcp.course.media.video_parts import _module

    text = "{{ frac(1,2) = x, quad (1, 2) : pair }}"
    fixed = _module.grouped_rows(text)
    assert fixed == '{{ frac(1,2) = x"," quad (1, 2) : pair }}'
    assert _module.grouped_rows(fixed) == fixed


def test_only_explicit_reveals_forbid_showing_a_result_before_its_cue() -> None:
    data = board([STAGES]).model_dump(mode="json")
    work = data["chapters"][0]["beats"][2]
    work["narration"] = [SENTENCE, SENTENCE]
    item = work["on_screen"][0]
    item["cue"] = 2
    for protected in (False, True):
        item["reveal"] = protected
        story = ExerciseStoryboard.model_validate(data)
        timing = timed(story, sentences=2)
        for beat, cue in (("b02", 1), ("b03", 1), ("b03", 2)):
            trace = [record(beat, appear={"m3-0": during(timing, beat, cue)})]
            issues, _ = teaching_issues(story, timing, trace)
            assert any(i["rule"] == "cue.early" for i in issues) == (
                protected and (beat, cue) != ("b03", 2)
            )


def test_pause_review_keeps_every_endpoint_and_shows_the_state_between_updates() -> None:
    from tum_mcp.course.media.video_content import BeatTiming, Cue
    from tum_mcp.course.media.video_project import _review_frames

    beat = BeatTiming(
        key="b01",
        chapter="c01",
        start=10,
        duration=15,
        cues=tuple(Cue(start=t, end=t + 5, text=SENTENCE) for t in (10, 15, 20)),
    )
    frames = _review_frames(beat, [[10, 11], [13, 14], [16, 17]], {3})
    assert frames == [
        ("b01 M1", 12),
        ("b01 S1", 14.9),
        ("b01 S2", 19.9),
        ("b01 M3", 22.45),
        ("b01 S3", 24.9),
    ]
    # Two brief pointers followed by a long sentence hold. A sample halfway
    # through the sentence would duplicate the endpoint and miss both.
    frames = _review_frames(beat, [[10, 11], [11, 12], [15, 17], [17, 19]], set())
    assert frames == [
        ("b01 M1", 11.5),
        ("b01 S1", 14.9),
        ("b01 M2", 17.45),
        ("b01 S2", 19.9),
        ("b01 S3", 24.9),
    ]


def test_outline_points_at_prepared_updates_without_writing_the_answer() -> None:
    from tum_mcp.course.content.study import WalkthroughBlock
    from tum_mcp.course.media.speech import PLACEHOLDER

    walk = WalkthroughBlock.model_validate(
        {
            "kind": "walkthrough",
            "sources": ["sheet"],
            "stage": {
                "kind": "grid",
                "description": "Two cells.",
                "grids": [{"key": "g", "cells": [["A", "B"]]}],
            },
            "steps": [
                {
                    "action": "Visit A.",
                    "why": "It is first.",
                    "grid_values": [{"grid": "g", "cell": "1:1", "value": "1"}],
                },
                {
                    "action": "Clear A.",
                    "why": "Start again.",
                    "grid_values": [{"grid": "g", "cell": "1:1", "value": ""}],
                },
            ],
        }
    )
    hint = outline._step_picture("compare", (walk,))
    assert "compare explanation[0]" in hint and "grid_values" in hint and "clears" in hint
    assert "Visit A" not in hint
    assert outline._Beats()("work", [], "a step", intent=f"{PLACEHOLDER} {hint}")[
        "intent"
    ].startswith(PLACEHOLDER)


def _returns_exercise(where="model"):
    from tum_mcp.course.content.exercises import Exercise

    text = {"kind": "text", "paragraphs": ["Only the remaining share."], "sources": ["sheet"]}
    calculation = {
        "kind": "derivation",
        "groups": [{"lines": [{"latex": "x=17-5=12", "reason": "Remove returns."}]}],
        "sources": ["sheet"],
    }
    answer, explanation = (calculation, text) if where == "model" else (text, calculation)
    return Exercise.model_validate(
        {
            "key": "returns",
            "label": "1",
            "title": "Returns",
            "sources": [{"key": "sheet", "sha256": "a" * 64}],
            "objectives": ["Find the number kept."],
            "statement": [
                {
                    "kind": "text",
                    "paragraphs": ["Five of seventeen were returned."],
                    "sources": ["sheet"],
                }
            ],
            "steps": [
                {
                    "key": "count",
                    "purpose": "Count the rest.",
                    "prompt": "How many remain?",
                    "explanation": [explanation],
                    "check": {
                        "kind": "self_check",
                        "rubric": ["Use the difference."],
                        "model_answer": [answer],
                    },
                }
            ],
            "solution": {"answers": [{"blocks": [calculation]}]},
        }
    )


def test_single_answer_starts_on_the_problem_without_a_second_setup():
    exercise = _returns_exercise()
    draft = outline._exercise(exercise, "returns", outline._Beats())
    (chapter,) = draft["chapters"]
    assert chapter["answer"] == draft["answers"][0]
    assert [b["kind"] for b in chapter["beats"]] == [
        "setup",
        "strategy",
        "work",
        "verify",
        "answer",
    ]
    assert [loc["ref"] for loc in chapter["beats"][0]["locators"]] == ["statement[0]"]


def test_long_problem_keeps_every_given_and_step_in_the_same_part():
    exercise = _returns_exercise()
    data = exercise.model_dump(mode="json")
    data["statement"] *= 40
    data["steps"] = [dict(data["steps"][0], key=f"step{i}") for i in range(36)]
    exercise = type(exercise).model_validate(data)
    draft = outline._exercise(exercise, "returns", outline._Beats())
    for chapter in draft["chapters"]:
        assert chapter["answer"] == draft["answers"][0]
        assert len(chapter["beats"]) <= 40
    beats = [b for chapter in draft["chapters"] for b in chapter["beats"]]
    assert all(1 <= len(b["locators"]) <= 20 for b in beats)
    assert [loc["ref"] for b in beats if b["kind"] == "setup" for loc in b["locators"]] == [
        f"statement[{i}]" for i in range(40)
    ]
    assert [b["locators"][0]["ref"] for b in beats if b["kind"] == "work"] == [
        f"step{i}" for i in range(36)
    ]


@pytest.mark.parametrize("where", ["model", "explanation"])
def test_exercise_outline_finds_the_work_in_either_half_of_compare(where):
    exercise = _returns_exercise(where)
    draft = outline._exercise(exercise, "returns", outline._Beats())
    beats = [b for chapter in draft["chapters"] for b in chapter["beats"]]
    (work,) = [b for b in beats if b["kind"] == "work"]
    expected = "check.model_answer" if where == "model" else "explanation"
    assert f"count {expected}[0] (derivation)" in work["intent"]
    assert "check.model_answer" in work["intent"] and "explanation" in work["intent"]
    assert work["locators"][0]["ref"] == "count"
    assert all("model_answer" not in b["intent"] for b in beats if b["kind"] != "work")
    assert "17-5" not in str(beats) and "Only the remaining" not in str(beats)
    both = outline._step_picture(
        "count", (exercise.solution.answers[0].blocks[0],), exercise.steps[0].check
    )
    if where == "model":
        assert "check.model_answer[0]" in both and "explanation[0]" in both
        assert "source_latex" in both and "reason" in both


@pytest.mark.parametrize("file", [False, True])
def test_outline_points_to_solved_code_without_inserting_it(file):
    from tum_mcp.course.content.exercises import SelfCheck

    solution = (
        {"file": "sum.py", "solution_code": [{"path": "sum.py", "lines": "5-6"}]}
        if file
        else {"model_answer": "return left + right"}
    )
    check = SelfCheck.model_validate(
        {"kind": "self_check", "format": "code", "rubric": ["Returns a sum."], **solution}
    )
    hint = outline._step_picture("total", "The caller needs the result.", check)
    assert ("check.solution_code" if file else "check.model_answer") in hint
    assert "return left" not in hint and "sum.py" not in hint


def test_text_hints_follow_the_source_without_inventing_a_calculation() -> None:
    from tum_mcp.course.content.study import TextBlock

    text = TextBlock(kind="text", sources=("sheet",), paragraphs=("A competing reading.",))
    for hint in (
        outline._picture(text, "blocks[1]"),
        outline._step_picture("read", (text,)),
        outline._step_picture("read", "A competing reading."),
    ):
        assert "evidence" in hint and "A competing reading" not in hint
        assert "wrong method" not in hint
    process = text.model_copy(update={"steps": ("Start.", "Finish.")})
    assert "order" in outline._picture(process, "blocks[1]")


def test_comparison_hint_points_to_a_shared_case_without_giving_away_the_result() -> None:
    from tum_mcp.course.content.study import TableBlock

    table = TableBlock(
        kind="table",
        sources=("sheet",),
        caption="Compare dispatch rules.",
        columns=("Rule", "First dispatch", "Next dispatch"),
        rows=(("A", "north", "east"), ("B", "west", "east"), ("C", "north", "south")),
    )
    for hint in (outline._picture(table, "blocks[2]"), outline._step_picture("job", (table,))):
        assert "rows 1 and 3" in hint and "column 2" in hint and "column 3" in hint
        assert "east" not in hint and "south" not in hint
    identical = table.model_copy(update={"rows": (table.rows[0], table.rows[0])})
    assert "rows 1 and 2" not in outline._picture(identical, "blocks[2]")
    for source in (table, identical):
        instruction = outline._step_picture("job", (source,))
        assert "wrong method diverges and why" in instruction
        assert "Build unfamiliar notation" in instruction


def test_adaptive_narration_measures_the_files_it_requested(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tum_mcp.course.media import video_project as project
    from tum_mcp.course.media import video_runtime
    from tum_mcp.course.media.video_content import VoiceFile, VoiceProfile

    story = board([[("setup", 0), ("work", 1), ("verify", 0)]])
    chapter = story.chapters[0]
    start, work, check = chapter.beats
    start = start.model_copy(
        update={
            "narration": (
                "Here is the puzzle.",
                "Three times four equals twelve.",
                "Where would you draw the line?",
            ),
            "predict": True,
            "pause_s": 2.5,
        }
    )
    work = work.model_copy(update={"narration": ("Subtract four from twelve.", "Keep the row.")})
    check = check.model_copy(update={"narration": ("Check the output.",)})
    chapter = chapter.model_copy(update={"beats": (start, work, check)})
    story = story.model_copy(update={"chapters": (chapter,)})
    key = "local"
    profile = VoiceProfile(
        provider="Kokoro",
        route="local",
        language="en-US",
        voice="af_heart",
        settings={"speed": 0.87},
    )
    voices = VoiceFile(profiles={key: profile})
    monkeypatch.setattr(project, "load_voice", lambda root: voices)
    monkeypatch.setattr(project, "stored_storyboard", lambda *_: (story, b"story"))
    monkeypatch.setattr(project, "_ready_storyboard", lambda *_: (story, b"story", None))
    original = project.narration(tmp_path, story.video, key)
    assert all("speed" not in item for item in original)
    profile.settings["adaptive_pacing"] = True
    items = project.narration(tmp_path, story.video, key)
    assert [a["pace"] for a in items[:3]] == ["brisk", "measured", "measured"]
    assert items[0]["speed"] > 0.87 > items[1]["speed"]
    assert items[0]["gap_after"] >= 0.4
    assert items[3]["gap_after"] == items[4]["gap_after"] == 0.87
    assert items[4]["speed"] == 0.87
    for new, old in zip(items, original, strict=True):
        assert (new["file"] == old["file"]) == (new["speed"] == 0.87)
        path = tmp_path / new["file"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    def measure(job, **kwargs):
        return {"ok": True, "durations": {f: 2.0 for f in job["files"]}}

    monkeypatch.setattr(video_runtime, "call_worker", measure)
    measured = project.timing(tmp_path, story.video, profile=key, silent=False)
    first, second, third = measured.beats
    assert first.cues[1].start - first.cues[0].end == pytest.approx(items[0]["gap_after"])
    assert second.start - first.cues[-1].end == pytest.approx(0.17 + 2.5)
    assert second.cues[1].start - second.cues[0].end == pytest.approx(0.87)
    assert third.start - second.cues[-1].end == pytest.approx(0.87)
    assert third.start + third.duration - third.cues[-1].end == pytest.approx(0.48)
    del profile.settings["adaptive_pacing"]
    with pytest.raises(CampusError, match="voice profile changed"):
        project.load_timing(tmp_path, story.video, b"story", storyboard=story)
    silent = project.timing(tmp_path, story.video, profile=None, silent=True)
    assert silent.beats[0].cues[1].start - silent.beats[0].cues[0].end == pytest.approx(0.26)


def test_adaptive_video_flags_ambiguous_spoken_letters_without_rewriting_captions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.media import video_project as project
    from tum_mcp.course.media.video_content import VoiceFile, VoiceProfile

    story = board([STAGES])
    lines = (
        "A square matrix has the same number of rows and columns.",
        "Multiply by A and then by B.",
        "A star uses the estimate.",
        "A fixed priority puts B first and makes A late.",
        "After a wait, choose B. A new task arrives.",
        "A dagger reverses the order.",
        "A-star compares estimated totals.",
        "A squared gives the identity.",
        "Write the answer as a plus i b.",
        "The second term carries a minus sign.",
        "Compare a times b with b times a.",
        "Now subtract a minus i b.",
    )
    chapter = story.chapters[0]
    opening = chapter.beats[0].model_copy(update={"narration": lines})
    chapter = chapter.model_copy(update={"beats": (opening, *chapter.beats[1:])})
    story = story.model_copy(update={"chapters": (chapter,)})
    profile = VoiceProfile(
        provider="Kokoro",
        route="local",
        language="en-US",
        voice="af_heart",
        settings={"speed": 0.87, "adaptive_pacing": True},
    )
    monkeypatch.setattr(project, "load_voice", lambda _: VoiceFile(profiles={"local": profile}))
    monkeypatch.setattr(project, "stored_storyboard", lambda *_: (story, b"story"))
    items = project.narration(tmp_path, story.video, "local")[: len(lines)]
    assert tuple(item["text"] for item in items) == lines
    assert [item["sentence"] for item in items if item.get("pronunciation_review")] == [
        2,
        3,
        4,
        6,
        7,
        8,
        9,
        11,
        12,
    ]
    profile.settings.pop("adaptive_pacing")
    assert all(
        "pronunciation_review" not in item
        for item in project.narration(tmp_path, story.video, "local")
    )


def test_adaptive_video_keeps_unvalidated_profiles_and_legacy_rules_fixed() -> None:
    from tum_mcp.course.media.video_content import VoiceProfile
    from tum_mcp.course.media.video_pacing import delivery_plan

    story = board([STAGES])
    profile = VoiceProfile(
        provider="kokoro-onnx",
        route="local",
        voice="af_heart",
        language="en",
        settings={"adaptive_pacing": True, "speed": 0.83},
    )
    assert delivery_plan(story, profile)
    for change in ({"rules": 1}, {"language": "de"}):
        assert not delivery_plan(story.model_copy(update=change), profile)
    for change in (
        {"route": "web"},
        {"provider": "external"},
        {"language": "fr"},
        {"settings": {"adaptive_pacing": "false", "speed": 0.83}},
        {"settings": {"adaptive_pacing": True, "speed": 0.75}},
    ):
        assert not delivery_plan(story, profile.model_copy(update=change))


def test_a_question_gets_thinking_time_without_double_counting_the_next_lead() -> None:
    from tum_mcp.course.media.video_content import VoiceProfile
    from tum_mcp.course.media.video_pacing import delivery_plan

    story = board([[("setup", 0), ("work", 1)]])
    chapter = story.chapters[0]
    start, work = chapter.beats
    start = start.model_copy(update={"narration": ("What happens next?", "Which row wins?")})
    story = story.model_copy(
        update={"chapters": (chapter.model_copy(update={"beats": (start, work)}),)}
    )
    profile = VoiceProfile(
        provider="kokoro",
        route="local",
        language="en",
        voice="af_heart",
        settings={"speed": 0.87, "adaptive_pacing": True},
    )
    plan = delivery_plan(story, profile)
    assert plan["b01/1"].gap == 1.25
    assert plan["b01/2"].gap + PACE[2].lead_in == pytest.approx(1.25)
    assert plan["b01/2"].speed <= 0.87


def test_literal_text_size_fails_before_rendering_unrelated_chapters() -> None:
    story = board([STAGES])
    scene = """from vnotes import NotesScene
class C01(NotesScene):
    def construct(self):
        self.label("first", size=22)
        self.label("second", size=23)
        self.math("m3-0", size=30)
        self.number("total", size=24)
        self.code("program", size=20)
"""
    errors = [e for e in lint(scene, story).errors if e.startswith("size ")]
    assert len(errors) == 2
    assert "line 4" in errors[0] and "line 5" in errors[1]
    assert all("at least 24" in error for error in errors)


@pytest.mark.parametrize("provider", ["Kokoro", "Kokoro ONNX", "kokoro-onnx"])
def test_split_reuses_only_identical_timed_speech(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    from tum_mcp.course.media import video_project as project
    from tum_mcp.course.media.video_content import (
        VoiceFile,
        VoiceProfile,
        compose_timing,
        voice_tag,
    )

    original = board([[("setup", 0), ("work", 1), ("verify", 0)]])
    chapter = original.chapters[0]

    def lines(*sentences):
        first = chapter.beats[0].model_copy(update={"narration": sentences})
        return original.model_copy(
            update={"chapters": (chapter.model_copy(update={"beats": (first,)}),)}
        )

    story = lines(
        "Keep the top wire.", "Change the sign.", "Keep the top wire.", "Read the lower bit."
    )
    profile = VoiceProfile(
        provider=provider,
        route="local",
        language="en-US",
        voice="af_heart",
        settings={"speed": 0.87},
    )
    monkeypatch.setattr(project, "load_voice", lambda root: VoiceFile(profiles={"local": profile}))
    monkeypatch.setattr(project, "stored_storyboard", lambda *_: (story, b"story"))
    monkeypatch.setattr(
        project,
        "_planned",
        lambda root, stem: {
            original.video: "study/a",
            "02_second": "study/a#2",
            "03_other": "study/b",
        }[stem],
    )
    old = project.narration(tmp_path, original.video, "local")
    durations = {}
    for i, item in enumerate(old):
        path = tmp_path / item["file"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes([i]))
        durations[f"{item['beat']}/{item['sentence']}"] = (2.0, path.name)
    timing = compose_timing(story, "a" * 64, voice_tag("local", profile), durations)
    project._write_json(project.work(tmp_path, original.video, "timing.json"), timing)
    story = lines(
        "Change the sign.", "Keep the top wire.", "Read the upper bit.", "Read the lower bit."
    )

    def copy():
        return project.narration(tmp_path, "02_second", "local", reuse_from=original.video)

    assert not any(i["present"] for i in project.narration(tmp_path, "02_second", "local"))
    with pytest.raises(CampusError, match="same"):
        project.narration(tmp_path, "03_other", "local", reuse_from=original.video)
    profile.settings["speed"] = 0.91
    assert not any(i["present"] for i in copy())
    profile.settings["speed"] = 0.87
    alternate = (tmp_path / old[1]["file"]).with_suffix(".mp3")
    alternate.write_bytes(b"other take")
    assert not copy()[0]["present"]
    alternate.unlink()
    items = copy()
    assert [i["present"] for i in items] == [True, False, False, True]
    reused = tmp_path / items[0]["file"]
    assert reused.read_bytes() == bytes([1])
    reused.write_bytes(b"edited")
    copy()
    assert reused.read_bytes() == b"edited"
    assert (tmp_path / old[1]["file"]).read_bytes() == bytes([1])


def test_measured_speech_correction_changes_only_that_beat() -> None:
    from pydantic import ValidationError

    from tum_mcp.course.media.video_content import VoiceProfile
    from tum_mcp.course.media.video_pacing import delivery_plan, recording_name

    base = board([STAGES])
    profile = VoiceProfile(
        provider="Kokoro",
        route="local",
        language="en-US",
        voice="af_heart",
        settings={"speed": 0.87, "adaptive_pacing": True},
    )
    data = base.model_dump(mode="json")
    assert "speech_speed" not in str(data)
    step = data["chapters"][0]["beats"][2]
    step["speech_speed"] = 0.78
    edited = type(base).model_validate(data)
    before, after = delivery_plan(base, profile), delivery_plan(edited, profile)
    assert before.keys() == after.keys()
    for b in base.beats():
        for j, text in enumerate(b.narration, 1):
            k = f"{b.key}/{j}"
            if b.key != step["key"]:
                assert before[k] == after[k]
                continue
            assert after[k].speed == 0.78 and after[k].gap == before[k].gap
            assert recording_name(b.key, j, text, "local", profile, before[k]) != recording_name(
                b.key, j, text, "local", profile, after[k]
            )
    for value in (True, 0.55, 1.15):
        step["speech_speed"] = value
        with pytest.raises(ValidationError):
            type(base).model_validate(data)
    profile.settings.pop("adaptive_pacing")
    with pytest.raises(CampusError, match="adaptive"):
        delivery_plan(edited, profile)


@pytest.mark.parametrize(
    ("separator", "reveal", "static"),
    [(",", False, False), (",", True, True), ("-", False, True), ("=", False, True)],
)
def test_separator_between_explained_entries_needs_no_separate_gesture(
    separator: str, reveal: bool, static: bool
) -> None:
    data = board([STAGES]).model_dump(mode="json")
    data["chapters"][0]["beats"][2]["on_screen"] = [
        {"key": "left", "kind": "math", "typst": "x"},
        {"key": "mark", "kind": "math", "typst": separator, "cue": 1, "reveal": reveal},
        {"key": "right", "kind": "math", "typst": "y"},
    ]
    story = ExerciseStoryboard.model_validate(data)
    trace = record("b03", introduced={"left": 56, "mark": 56, "right": 56}, acted=["left", "right"])
    issues, summary = teaching_issues(story, timed(story), [trace])
    assert any(i["rule"] == "visual.formula_static" for i in issues) is static
    assert summary["formula_beats_pointed"] == int(not static)
    issues, _ = teaching_issues(story, timed(story), [trace], frozenset({"mark"}))
    assert any(i["rule"] == "visual.formula_static" for i in issues)
    trace["acted"] = ["left"]
    issues, _ = teaching_issues(story, timed(story), [trace])
    assert any(i["rule"] == "visual.formula_static" and "right" in i["detail"] for i in issues)


def test_render_diagnoses_all_static_items_and_near_limit_speed_in_one_pass() -> None:
    from tum_mcp.course.media.video_content import compose_timing

    story = board([STAGES])
    timing = compose_timing(story, "a" * 64, "kokoro@" + "0" * 16, {
        f"{b.key}/1": (5.08, None) for b in story.beats()})  # fmt: skip
    names = {f"x{i}": 60 for i in range(7)}
    issues, _ = teaching_issues(story, timing, [record("b03", introduced=names)])
    details = {i["rule"]: i["detail"] for i in issues}
    assert all(name in details["visual.formula_static"] for name in names)
    assert "165.4" in details["pace.formula"]


def test_notation_before_its_operation_is_reviewed_once_without_blocking() -> None:
    from tum_mcp.course.media.video_concepts import notation_warnings

    story = board(
        [[("setup", 0), ("work", 2), ("verify", 0)]],
        concepts=[
            {
                "term": "outer product",
                "meaning": "Keeps a matching input.",
                "kind": "new",
                "beat": "b03",
            }
        ],
    )
    setup, work, verify = story.beats()

    def showing(
        text: str, term: str = "outer product", *, home: str = "b03", rules: int = 2
    ) -> list[str]:
        terms = tuple(m.model_copy(update={"typst": text, "cue": 1}) for m in work.on_screen)
        revised = work.model_copy(update={"on_screen": terms})
        chapter = story.chapters[0].model_copy(update={"beats": (setup, revised, verify)})
        return notation_warnings(
            story.model_copy(
                update={
                    "rules": rules,
                    "chapters": (chapter,),
                    "concepts": (
                        story.concepts[0].model_copy(update={"beat": home, "term": term}),
                    ),
                }
            )
        )

    notes = showing("|0⟩ ⟨0|")
    assert len(notes) == 1 and all(t in notes[0] for t in ("outer product", "b02", "b03", "m2-0"))
    assert not showing("⟨0|1⟩")
    assert not showing('"|0⟩⟨0|"')
    assert not showing("|0⟩⟨0|", rules=1)
    assert not showing("|0⟩⟨0|", home="b01")
    assert showing("a times.o b", "tensor product")
    assert showing("P(A | B)", "conditional probability")
    assert not showing("P(|0⟩)", "conditional probability")
    assert not showing("x ⊗ y", "tensor product", home="b02")
    assert showing("|psi⟩", "ket")
    assert showing("[A,B] ≠ 0", "commutator")
    assert not showing("Q = [S,A]", "commutator")
    assert showing("⟨0|1⟩", "bra")
    assert showing("U^(dagger) U", "adjoint")
    assert showing("U† U", "conjugate transpose")
    assert not showing("⟨u,v⟩", "bra")
    assert not showing("P(A | B)", "ket")
    assert not showing('"|0⟩" + |x|', "ket")
    assert not showing("daggerboard", "adjoint")
