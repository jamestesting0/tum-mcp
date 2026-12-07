import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from tum_mcp.course.content.study import StudyContent
from tum_mcp.course.media.sources import required_parts
from tum_mcp.course.media.video_content import (
    Locator,
    Selection,
    Storyboard,
    StoryboardFile,
    VideoPlan,
    VoiceProfile,
    allocate,
    check_storyboard,
    chunk_name,
    compose_timing,
    locator_fingerprint,
    semantic_hash,
    source_key,
    voice_tag,
)

FIXTURE = Path(__file__).parents[1] / "fixtures/course_app/content.json"


@pytest.fixture
def content() -> StudyContent:
    return StudyContent.model_validate_json(FIXTURE.read_bytes())


def locate(content: StudyContent, unit: str, kind: str, ref: str) -> dict:
    target = next(item for item in content.units if item.key == unit)
    probe = Locator(kind=kind, ref=ref, fingerprint="0" * 64)
    return {"kind": kind, "ref": ref, "fingerprint": locator_fingerprint(target, probe)}


def storyboard(content: StudyContent, **changes: object) -> dict:
    unit = next(item for item in content.units if item.key == "bfs")
    question = unit.questions[0]
    value = {
        "video": "01_breadth-first-search",
        "unit": "bfs",
        "unit_hash": semantic_hash(unit),
        "title": "Breadth-first search",
        "language": "en",
        "objectives": [question.objective],
        "chapters": [
            {
                "key": "c01",
                "title": "Layers",
                "beats": [
                    {
                        "key": "b01",
                        "kind": "overview",
                        "narration": ["Which node does the search reach next?"],
                        "intent": "Show the start node.",
                        "locators": [locate(content, "bfs", "summary", "summary")],
                        "on_screen": [{"key": "start", "kind": "label", "text": "s"}],
                    },
                    {
                        "key": "b02",
                        "kind": "question",
                        "point": "Queue order",
                        "narration": ["Pause and decide."],
                        "pause_s": 3,
                        "question": question.key,
                        "intent": "Ask the practice question.",
                        "locators": [locate(content, "bfs", "question", question.key)],
                    },
                    {
                        "key": "b03",
                        "kind": "recap",
                        "narration": ["The queue preserves the breadth first order."],
                        "intent": "Connect the queue to the traversal order.",
                        "locators": [locate(content, "bfs", "summary", "summary")],
                    },
                ],
            }
        ],
    }
    # The beats show the summary and one question; the unit's blocks and other objectives
    # stay on the page.
    value["left_to_page"] = [
        {"locator": locate(content, "bfs", kind, ref), "reason": "Read this part on the page."}
        for kind, ref in required_parts(unit)
        if (kind, ref) != ("objective", question.objective)
    ]
    value.update(changes)
    return value


def test_teaching_hash_ignores_layout_provenance_and_navigation(content: StudyContent) -> None:
    unit = next(item for item in content.units if item.key == "bfs")
    original = semantic_hash(unit)
    data = unit.model_dump(mode="json")
    data["minutes"] += 5
    data["path"] = ["Moved"]
    data["label"] = "Renamed eyebrow"
    for block in data["blocks"]:
        if block["kind"] == "diagram":
            shift = 5 - max(node["row"] for node in block["nodes"])
            for node in block["nodes"]:
                node["row"] += shift
    moved = type(unit).model_validate(data)
    assert semantic_hash(moved) == original
    data["summary"] = data["summary"] + " Changed meaning."
    assert semantic_hash(type(unit).model_validate(data)) != original


def test_valid_storyboard_maps_objectives_and_estimates_length(content: StudyContent) -> None:
    report = check_storyboard(Storyboard.model_validate(storyboard(content)), content)
    assert report.errors == ()
    assert report.estimated_seconds > 3 and report.words == 17


def test_every_block_and_objective_is_shown_or_left_to_the_page(content: StudyContent) -> None:
    # A lesson video covered three ideas of a unit in two minutes and said nothing of the rest.
    board = storyboard(content)
    dropped = board["left_to_page"].pop(0)["locator"]
    stale = board["left_to_page"][0]["locator"]
    stale["fingerprint"] = "1" * 64
    errors = check_storyboard(Storyboard.model_validate(board), content).errors
    assert any(
        e.startswith("coverage.missing") and f"{dropped['kind']} {dropped['ref']}" in e
        for e in errors
    )
    assert f"locator.changed left_to_page: {stale['kind']} {stale['ref']}" in errors


def test_storyboard_reports_stale_units_changed_locators_and_unknown_items(
    content: StudyContent,
) -> None:
    value = storyboard(content, unit_hash="1" * 64, objectives=["missing-objective"])
    value["chapters"][0]["beats"][0]["locators"][0]["fingerprint"] = "2" * 64
    value["chapters"][0]["beats"][1]["question"] = "no-such-question"
    report = check_storyboard(Storyboard.model_validate(value), content)
    rules = {error.split(":")[0].split(" ")[0] for error in report.errors}
    assert {"unit.stale", "locator.changed", "question.missing", "objective.missing"} <= rules


@pytest.mark.parametrize(
    ("path", "replacement", "message"),
    [
        (("beats", 1, "question"), None, "Question beats"),
        (("beats", 1, "pause_s"), 1, "Question beats"),
        (("beats", 0, "narration"), [], "intentional pause"),
        (("beats", 1, "key"), "b01", "Beat keys"),
        (("beats", 0, "on_screen"), [{"key": "m", "kind": "math", "typst": "#read(x)"}], "#"),
        (("beats", 0, "on_screen"), [{"key": "m", "kind": "label", "typst": "x"}], "exactly"),
    ],
)
def test_storyboard_rejects_unsafe_or_inconsistent_beats(
    content: StudyContent, path: tuple, replacement: object, message: str
) -> None:
    value = storyboard(content)
    target = value["chapters"][0]
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = replacement
    with pytest.raises(ValidationError, match=message):
        Storyboard.model_validate(value)


def test_storyboard_file_reports_only_the_lesson_contract(content: StudyContent) -> None:
    value = storyboard(content)
    value["chapters"][0]["beats"][1]["key"] = "b01"
    with pytest.raises(ValidationError) as raised:
        StoryboardFile.model_validate(value)
    assert "Beat keys" in str(raised.value)
    assert "exercise_hash" not in str(raised.value)


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("0.8 \u00d7 1 + 0.2 \u00d7 0 = 0.8", True),
        ("(2 + 1.5) / 2 = 1.75", True),
        ("Initially dirty: 1/2", True),
        ("Learning \u2192 autonomy", False),
        ("Clean dirt: +3", False),
        ("Slides 4-35", False),
    ],
)
def test_calculations_typed_as_labels_must_be_math(
    content: StudyContent, text: str, flagged: bool
) -> None:
    value = storyboard(content)
    value["chapters"][0]["beats"][0]["on_screen"] = [{"key": "sum", "kind": "label", "text": text}]
    report = check_storyboard(Storyboard.model_validate(value), content)
    calculation = [error for error in report.errors if error.startswith("screen.calculation b01")]
    assert bool(calculation) is flagged


def test_stems_stay_stable_and_new_videos_take_unused_numbers(content: StudyContent) -> None:
    first = allocate(
        None, (Selection(unit="bfs", decision="video", reason="Trace."),), content, frozenset()
    )
    plan = VideoPlan(course_key=content.course_key, content_sha256="0" * 64, videos=first)
    selections = (
        Selection(unit="graphs", decision="video", reason="Structure."),
        Selection(unit="dfs", decision="text-first", reason="Mostly a table."),
        Selection(unit="bfs", decision="video", reason="Still a trace."),
    )
    second = allocate(plan, selections, content, frozenset({"02_taken"}))
    stems = {item.unit: item.stem for item in second}
    assert stems["bfs"] == first[0].stem and stems["bfs"].startswith("01_")
    assert stems["graphs"].startswith("03_") and stems["dfs"] is None
    assert [item.unit for item in second] == [
        unit.key for unit in content.units if unit.key in stems
    ]
    # A unit set to text-first and later re-selected keeps its published stem.
    paused = VideoPlan(course_key=content.course_key, content_sha256="0" * 64, videos=second)
    again = allocate(
        paused,
        (Selection(unit="dfs", decision="video", reason="Now a trace."),),
        content,
        frozenset({"02_taken", "04_depth-first"}),
        {"study/dfs": "04_depth-first"},
    )
    assert {item.unit: item.stem for item in again}["dfs"] == "04_depth-first"


def test_timing_lays_out_measured_sentences_and_pauses(content: StudyContent) -> None:
    board = Storyboard.model_validate(storyboard(content))
    timing = compose_timing(
        board,
        "a" * 64,
        "silent",
        {"b01/1": (2.0, None), "b02/1": (1.0, None), "b03/1": (2.0, None)},
    )
    first, second, third = timing.beats
    assert first.cues[0].start == 0.25 and first.duration == 2.45
    assert second.start == 2.45 and second.duration == pytest.approx(0.25 + 1 + 0.2 + 3)
    assert third.start == pytest.approx(second.start + second.duration)
    assert timing.total == pytest.approx(third.start + third.duration)


def test_chunk_names_change_with_text_and_voice_settings() -> None:
    profile = VoiceProfile(provider="kokoro", route="local", voice="af_heart", language="en")
    faster = profile.model_copy(update={"settings": {"speed": 1.1}})
    tag, other = voice_tag("narrator", profile), voice_tag("narrator", faster)
    assert tag != other
    assert chunk_name("b01", 1, "A sentence.", tag) != chunk_name("b01", 1, "A sentence!", tag)
    assert chunk_name("b01", 1, "A sentence.", tag) != chunk_name("b01", 1, "A sentence.", other)
    assert json.dumps(chunk_name("b01", 1, "x", tag)).startswith('"b01_01-')


def test_long_question_free_explanations_need_no_duration_or_question_waiver(
    content: StudyContent,
) -> None:
    value = storyboard(content)
    first = value["chapters"][0]["beats"][0]
    first["locators"].append(locate(content, "bfs", "objective", value["objectives"][0]))
    first["narration"] = ["A prepared mechanism with enough reasoning to follow each change."] * 12
    ending = value["chapters"][0]["beats"][-1]
    value["chapters"][0]["beats"] = [
        first,
        *[
            {
                **first,
                "key": f"b{index:02d}",
                "kind": "mechanism",
                "point": "A sustained construction",
                "on_screen": [],
            }
            for index in range(2, 22)
        ],
        {**ending, "key": "b22"},
    ]
    report = check_storyboard(Storyboard.model_validate(value), content)
    assert not report.errors and report.estimated_seconds > 600
    assert not any(w.split(":")[0] in {"length.long", "retrieval.none"} for w in report.warnings)


def test_lesson_cannot_skip_orientation_knowledge_points_and_closure(
    content: StudyContent,
) -> None:
    value = storyboard(content)
    value["chapters"][0]["beats"][0]["kind"] = "bridge"
    value["chapters"][0]["beats"][1].pop("point")
    value["chapters"][0]["beats"][-1]["kind"] = "pitfall"
    board = Storyboard.model_validate(value)
    rules = {error.split()[0].rstrip(":") for error in check_storyboard(board, content).errors}
    assert {"lesson.overview", "lesson.point", "lesson.closure"} <= rules


def test_a_long_unit_becomes_a_numbered_series_that_keeps_its_stems(
    content: StudyContent,
) -> None:
    # A lab video covered 3 minutes of a lecture and left the rest to the page; a series
    # gives the rest its own short videos, numbered right after the first part.
    selections = (
        Selection(unit="bfs", decision="video", reason="Two mechanisms.", parts=3),
        Selection(unit="graphs", decision="video", reason="Structure."),
    )
    first = allocate(None, selections, content, frozenset())
    series = [item for item in first if item.unit == "bfs"]
    assert [item.part for item in series] == [1, 2, 3]
    assert [source_key(item) for item in series] == ["study/bfs", "study/bfs#2", "study/bfs#3"]
    assert len({item.stem for item in first}) == len(first)
    assert series[1].stem and "part-2" in series[1].stem
    plan = VideoPlan(course_key=content.course_key, content_sha256="0" * 64, videos=first)
    shorter = allocate(
        plan, (Selection(unit="bfs", decision="video", reason="One less.", parts=2),), content
    )
    kept = {source_key(item): item.stem for item in shorter if item.unit == "bfs"}
    assert kept == {source_key(i): i.stem for i in series[:2]}


def test_a_part_left_out_of_one_video_is_taught_by_another_part(content: StudyContent) -> None:
    from tum_mcp.course.media.video_content import Storyboard, series_errors

    board = storyboard(content, rules=2)
    board["left_to_page"] = [
        item | {"reason": "table: read on the page"} for item in board["left_to_page"]
    ]
    left = next(i for i in board["left_to_page"] if i["locator"]["kind"] == "block")
    left["reason"] = "scope: belongs to another mechanism of this lecture"
    errors, _ = series_errors(Storyboard.model_validate(board), 1, {})
    assert errors and errors[0].startswith("series.left")
    left["reason"] = "table: the comparison is read row by row"
    assert series_errors(Storyboard.model_validate(board), 1, {}) == ([], [])
    left["part"] = 2
    errors, notes = series_errors(Storyboard.model_validate(board), 2, {2: None})
    assert not errors and notes[0].startswith("series.pending")
    second = Storyboard.model_validate(board | {"part": 2})  # presents none of it
    errors, _ = series_errors(Storyboard.model_validate(board), 2, {2: second})
    assert errors[0].startswith("series.uncovered")
    errors, _ = series_errors(Storyboard.model_validate(board), 1, {})
    assert errors[0].startswith("series.part")  # no part 2 in a one-video plan


def test_a_derivation_in_a_presented_section_is_not_sent_to_the_page(
    content: StudyContent,
) -> None:
    # A lab video walked through a section's procedure and left the derivation that works
    # it to the page; the state changes it skipped were the steps viewers lost.
    from tum_mcp.course.content.study import DerivationBlock
    from tum_mcp.course.media.video_content import series_errors

    unit = next(item for item in content.units if item.key == "bfs")
    working = DerivationBlock.model_validate(
        {"kind": "derivation", "sources": list(unit.blocks[0].sources),
         "groups": [{"lines": [{"latex": "d(v) = d(u) + 1", "reason": "One edge further."}]}]}
    )  # fmt: skip
    unit = unit.model_copy(update={"blocks": (unit.blocks[0], working, *unit.blocks[1:])})
    board = storyboard(content, rules=2)
    board["chapters"][0]["beats"][0]["locators"].append(
        {"kind": "block", "ref": "blocks[0]", "fingerprint": "0" * 64}
    )
    board["left_to_page"] = [
        {"locator": {"kind": "block", "ref": "blocks[1]", "fingerprint": "0" * 64},
         "reason": "proof: read the derivation at your own pace."}
    ]  # fmt: skip
    errors, _ = series_errors(Storyboard.model_validate(board), 1, {}, unit)
    assert [e.split(" ", 1)[0] for e in errors] == ["series.derivation"]
    board["chapters"][0]["beats"][0]["locators"].pop()
    assert series_errors(Storyboard.model_validate(board), 1, {}, unit) == ([], [])


def test_the_outline_links_a_recalled_concept_to_the_lesson_that_first_uses_it(
    content: StudyContent,
) -> None:
    # Lab authors left 50 recalled concepts without the lesson that teaches them; the outline
    # now seeds it: a course definition's unit, else the earliest earlier lesson using the term.
    from tum_mcp.course.media.outline import _concepts

    probability = next(unit for unit in content.units if unit.key == "probability")
    later = probability.model_copy(update={"key": "bayes-later"})
    study = content.model_copy(update={"units": (*content.units, later)})
    seeds = {seed["term"]: seed for seed in _concepts(later, study, "bayes-later")}
    assert seeds["posterior"]["kind"] == "recall" and seeds["posterior"]["unit"] == "probability"
    first = {seed["term"]: seed for seed in _concepts(probability, study, "probability")}
    assert first["posterior"]["kind"] == "new" and "unit" not in first["posterior"]


def test_a_lesson_video_longer_than_twelve_minutes_becomes_a_series(
    content: StudyContent,
) -> None:
    from tum_mcp.course.media.video_content import Storyboard, series_errors

    board = storyboard(content, rules=2)
    board["left_to_page"] = [item | {"part": 2} for item in board["left_to_page"]]
    beats = board["chapters"][0]["beats"]
    long_beat = {"key": "b02", "kind": "mechanism", "point": "Queue order",
                 "narration": ["The queue holds the frontier in the order it was found."] * 12,
                 "intent": "Trace the queue.", "locators": beats[0]["locators"]}  # fmt: skip
    board["chapters"][0]["beats"] = (
        [beats[0]]
        + [long_beat | {"key": f"b{i:02d}", "intent": f"Trace step {i}."} for i in range(2, 22)]
        + [beats[-1] | {"key": "b22"}]
    )
    errors, _ = series_errors(Storyboard.model_validate(board), 2, {2: None})
    assert any(e.startswith("series.length") for e in errors)


def test_a_video_with_more_than_six_new_concepts_becomes_a_series(
    content: StudyContent,
) -> None:
    from tum_mcp.course.media.video_content import Storyboard, series_errors

    board = storyboard(content, rules=2)
    board["left_to_page"] = [item | {"part": 2} for item in board["left_to_page"]]
    board["concepts"] = [
        {"term": f"idea {i}", "meaning": "A new idea", "kind": "new", "beat": "b01"}
        for i in range(7)
    ]
    errors, _ = series_errors(Storyboard.model_validate(board), 2, {2: None})
    assert any(e.startswith("series.load") for e in errors)
    board["concepts"] = board["concepts"][:6]
    errors, _ = series_errors(Storyboard.model_validate(board), 2, {2: None})
    assert not any(e.startswith("series.load") for e in errors)
