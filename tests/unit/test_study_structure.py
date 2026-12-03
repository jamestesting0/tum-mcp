import copy
import json
from importlib.resources import files
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from tum_mcp.course.app.build import unit_revision
from tum_mcp.course.checks import report, structure
from tum_mcp.course.checks.structure import course_map, structure_flags, structure_revision
from tum_mcp.course.content.exam import Concept, ExamContent, variant_revision
from tum_mcp.course.content.exercises import ExerciseContent, exercise_revision
from tum_mcp.course.content.study import Block, StudyContent
from tum_mcp.course.lecture.content import LectureContent
from tum_mcp.course.review.models import INVARIANT_FLAGS

FIXTURES = Path(__file__).parents[1] / "fixtures"
PASSAGE = (
    "Relaxation keeps the cheaper of two routes: the distance already stored for a node, or the "
    "distance of its neighbour plus the cost of the edge between them, so every update can only "
    "lower a stored value and never raise it again."
)


def study() -> dict:
    return json.loads((FIXTURES / "course_app/content.json").read_bytes())


def exercises() -> dict:
    return json.loads((FIXTURES / "exercises.json").read_bytes())


def flags(content: dict, sheets: dict | None = None, **others) -> set[tuple[str, str]]:
    found = structure_flags(
        StudyContent.model_validate(content),
        ExerciseContent.model_validate(sheets) if sheets else None,
        others.get("exam"),
        others.get("lectures"),
    )
    return {(entry["flag"], entry["item"]) for entry in found}


def test_flags_terms_used_too_early_and_groups_that_do_not_help_find_a_unit() -> None:
    # Given the synthetic course: one unit under Foundations beside three under Algorithms,
    # which split again into two subgroups, and a lone unit under Mathematics / Probability.
    content = study()
    found = flags(content)
    # Then lone units beside larger groups, and small groups split again, are flagged.
    assert ("singleton_category", "study/graphs") in found
    assert ("singleton_category", "study/weighted") in found
    assert ("deep_category", "outline") in found
    assert not {kind for kind, _ in found} & {"forward_term", "near_duplicate_passage"}
    # Lecture groups follow the calendar, so a lecture with one unit is not flagged.
    lectures = flags(content | {"organization": "lectures"})
    assert "singleton_category" not in {kind for kind, _ in lectures}
    # When an earlier unit marks a term that only a later unit defines.
    bfs = next(unit for unit in content["units"] if unit["key"] == "bfs")
    bfs["blocks"][0]["paragraphs"] = ["Each node keeps a {{tentative distance}} from the start."]
    assert ("forward_term", "study/bfs") in flags(content)
    # A catch-all label and a unit outside every group are flagged too.
    bfs["path"] = ["Misc"]
    content["units"][-1]["path"] = []
    found = flags(content)
    assert ("catch_all_category", "outline") in found
    assert ("ungrouped_unit", "outline") in found


def test_flags_a_section_that_returns_to_much_earlier_source_pages() -> None:
    # Given a unit whose sections follow the lecture's pages, then one appended from its start.
    content = study()
    unit = next(unit for unit in content["units"] if unit["key"] == "weighted")
    titled = [block for block in unit["blocks"] if block.get("title")]
    for index, block in enumerate(titled):
        block["pages"] = f"{20 + 10 * index}-{21 + 10 * index}"
    assert ("source_order", "study/weighted") not in flags(content)
    # When the last section cites page 4.
    titled[-1]["pages"] = "4-7"
    # Then the unit is flagged; a small step back stays quiet.
    assert ("source_order", "study/weighted") in flags(content)
    titled[-1]["pages"] = str(int(titled[-2]["pages"].split("-")[0]) - 5)
    assert ("source_order", "study/weighted") not in flags(content)


def test_long_flat_outlines_are_reviewed_and_heading_edits_stale_the_course() -> None:
    content = study()
    unit = content["units"][0]
    source = unit["sources"][0]["key"]
    unit["blocks"] = [
        {
            "kind": "text",
            "title": f"Topic {index}",
            "sources": [source],
            "paragraphs": [f"The case uses value {index}."],
        }
        for index in range(8)
    ]
    parsed = StudyContent.model_validate(content)
    before = structure_revision(parsed, None, None, None)
    assert ("flat_sections", f"study/{unit['key']}") in flags(content)
    unit["blocks"][1]["level"] = 2
    nested = StudyContent.model_validate(content)
    assert ("flat_sections", f"study/{unit['key']}") not in flags(content)
    assert structure_revision(nested, None, None, None) != before
    mapped = course_map(nested, None, None, None)["study"]["units"][0]
    assert mapped["headings"][1] == {"title": "Topic 1", "level": 2}
    unit["blocks"] = unit["blocks"][:3]
    for block in unit["blocks"]:
        block["level"] = 1
    assert ("flat_sections", f"study/{unit['key']}") not in flags(content)


@pytest.mark.parametrize(
    ("title", "opens"), [("Keeping the cheaper route", True), ("Relaxation", False), (None, False)]
)
def test_a_definition_opens_a_section_only_under_a_title_apart_from_its_term(
    title: str | None, opens: bool
) -> None:
    # The app gives such a definition its own heading (opensSection in shell/dom.mjs), so the
    # outline, the section checks and the heading levels must see the same sections.
    content = study()
    unit = content["units"][0]
    source = unit["sources"][0]["key"]
    definition = {
        "kind": "definition",
        "sources": [source],
        "term": "Relaxation",
        "statement": PASSAGE,
        "level": 2,
    } | ({"title": title} if title else {})
    unit["blocks"] = [
        {"kind": "text", "title": "Shortest paths", "sources": [source], "paragraphs": [PASSAGE]},
        definition,
    ]
    parsed = StudyContent.model_validate(content)
    blocks = parsed.units[0].blocks
    headings = course_map(parsed, None, None, None)["study"]["units"][0]["headings"]
    assert [heading["title"] for heading in headings] == ["Shortest paths"] + [title] * opens
    assert structure._sections(blocks) == [0, int(opens)]
    assert [len(members) for _, members in report._sections(blocks)] == ([1, 1] if opens else [2])
    # Lessons saved before definition headings may give a definition any level, so a level-3
    # definition straight after level 1 stays valid. Its heading shows one level below the
    # one above, so the outline the app and the course map show never skips a level.
    definition["level"] = 3
    parsed = StudyContent.model_validate(content)
    headings = course_map(parsed, None, None, None)["study"]["units"][0]["headings"]
    assert [heading["level"] for heading in headings] == [1] + [2] * opens
    # A skipped level opens no room below it, so a level-3 heading after it is still rejected.
    unit["blocks"].append(
        {"kind": "text", "title": "Deeper", "sources": [source], "paragraphs": [PASSAGE]}
        | {"level": 3}
    )
    with pytest.raises(ValidationError, match="one level deeper at a time"):
        StudyContent.model_validate(content)


def test_a_legacy_definition_heading_never_narrows_the_outline_after_it() -> None:
    # Saved lessons often put a titled definition at the default level 1 inside a subsection;
    # its title used to be no heading, so the level-3 heading after it must stay valid.
    content = study()
    unit = content["units"][0]
    source = unit["sources"][0]["key"]
    text = {"kind": "text", "sources": [source], "paragraphs": [PASSAGE]}
    unit["blocks"] = [
        text | {"title": "Shortest paths", "level": 1},
        text | {"title": "Relaxing edges", "level": 2},
        {"kind": "definition", "title": "Keeping the cheaper route", "term": "Relaxation"}
        | {"statement": PASSAGE, "sources": [source]},
        text | {"title": "Why it ends", "level": 3},
    ]
    parsed = StudyContent.model_validate(content)
    # Its heading shows no shallower than one level above the next heading, so the app's
    # outline stays a hierarchy (1, 2, 2, 3) instead of jumping back to 1 and skipping to 3.
    headings = course_map(parsed, None, None, None)["study"]["units"][0]["headings"]
    assert [heading["level"] for heading in headings] == [1, 2, 2, 3]
    assert [block.level for block in parsed.units[0].blocks] == [1, 2, 2, 3]
    # Two such definitions in a row stay siblings: both show one level above the next heading,
    # rather than the first jumping back to level 1 above the second.
    unit["blocks"].insert(3, unit["blocks"][2] | {"title": "Never raising a distance"})
    parsed = StudyContent.model_validate(content)
    assert [block.level for block in parsed.units[0].blocks] == [1, 2, 2, 2, 3]
    del unit["blocks"][3]
    # When the next heading leaves room for it, the definition keeps its authored level.
    unit["blocks"][3]["level"] = 2
    parsed = StudyContent.model_validate(content)
    assert [block.level for block in parsed.units[0].blocks] == [1, 2, 1, 2]


def test_showing_a_legacy_definition_at_another_level_keeps_the_unit_revision() -> None:
    # Flashcard and question ratings and comment anchors are stored under the unit revision,
    # so showing an unchanged saved definition at another level must not change it.
    content = study()
    unit = content["units"][0]
    source = unit["sources"][0]["key"]
    text = {"kind": "text", "sources": [source], "paragraphs": [PASSAGE]}
    unit["blocks"] = [
        text | {"title": "Shortest paths", "level": 1},
        text | {"title": "Relaxing edges", "level": 2},
        {"kind": "definition", "title": "Keeping the cheaper route", "term": "Relaxation"}
        | {"statement": PASSAGE, "sources": [source]},
        text | {"title": "Why it ends", "level": 3},
    ]
    parsed = StudyContent.model_validate(content).units[0]
    assert [block.level for block in parsed.blocks] == [1, 2, 2, 3]
    authored = tuple(TypeAdapter(Block).validate_python(block) for block in unit["blocks"])
    assert unit_revision(parsed) == unit_revision(parsed.model_copy(update={"blocks": authored}))


@pytest.mark.parametrize(
    ("levels", "shown"),
    [
        # A shallow definition before a deeper heading, as in a saved lesson.
        ((1, 2, 1, 3), (1, 2, 2, 3)),
        # A definition that skips a level shows one level below the heading above it.
        ((1, 3, 2), (1, 2, 2)),
    ],
)
def test_an_exercise_statement_shows_definition_headings_in_a_valid_outline(
    levels: tuple[int, ...], shown: tuple[int, ...]
) -> None:
    # Exercise statements, guide steps and solution notes accept the same saved definition
    # levels as lessons, so they must render the same corrected outline as the authored one.
    sheets = exercises()
    exercise = sheets["sets"][0]["exercises"][0]
    source = exercise["statement"][0]["sources"]
    definition = {"kind": "definition", "term": "Relaxation", "statement": PASSAGE}
    blocks = [
        (
            definition | {"title": f"Heading {index}"}
            if index == len(levels) - 2
            else {"kind": "text", "title": f"Heading {index}", "paragraphs": [PASSAGE]}
        )
        | {"level": level, "sources": source}
        for index, level in enumerate(levels)
    ]
    exercise["statement"] = exercise["steps"][0]["blocks"] = exercise["solution"]["notes"] = blocks
    parsed = ExerciseContent.model_validate(sheets)
    exercise = parsed.sets[0].exercises[0]
    for outline in (exercise.statement, exercise.steps[0].blocks, exercise.solution.notes):
        assert tuple(block.level for block in outline) == shown
    # Saved attempts are stored under the exercise revision, so showing a saved definition at
    # another level must leave the revision as it was for the authored blocks. The authored
    # blocks are parsed on their own, so they carry nothing the outline check recorded, and
    # model_copy swaps them in without running it.
    authored = tuple(TypeAdapter(Block).validate_python(block) for block in blocks)
    assert tuple(block.level for block in authored) == levels
    saved = exercise.model_copy(
        update={
            "statement": authored,
            "steps": (
                exercise.steps[0].model_copy(update={"blocks": authored}),
                *exercise.steps[1:],
            ),
            "solution": exercise.solution.model_copy(update={"notes": authored}),
        }
    )
    assert exercise_revision(exercise) == exercise_revision(saved)


def test_exam_guides_and_solutions_keep_their_saved_outline() -> None:
    # Exam questions reuse the exercise guide and solution models, but their outline was never
    # checked. Saved exams must keep validating, and a definition keeps its saved level,
    # because guided past-question attempts are stored under the variant's revision.
    exam = json.loads((files("tum_mcp") / "bundled/course_app/example/exam.json").read_bytes())
    question = exam["sittings"][0]["variants"][0]["questions"][0]
    sources = question["statement"][0]["sources"]
    steps = question["guidance"]["steps"]
    steps[0]["blocks"] = [
        {"kind": "text", "title": "Setting up", "level": 2, "sources": sources}
        | {"paragraphs": [PASSAGE]}
    ]
    steps.append(
        copy.deepcopy(steps[0])
        | {
            "key": "with-definition",
            "blocks": [
                {"kind": "text", "title": "Queues", "level": 1, "sources": sources}
                | {"paragraphs": [PASSAGE]},
                {"kind": "definition", "title": "First in, first out", "term": "Queue"}
                | {"level": 3, "statement": PASSAGE, "sources": sources},
            ],
        }
    )
    variant = ExamContent.model_validate(exam).sittings[0].variants[0]
    guidance = variant.questions[0].guidance
    assert guidance is not None
    assert [block.level for block in guidance.steps[-1].blocks] == [1, 3]
    authored = tuple(TypeAdapter(Block).validate_python(block) for block in steps[-1]["blocks"])
    saved = guidance.model_copy(
        update={
            "steps": (
                *guidance.steps[:-1],
                guidance.steps[-1].model_copy(update={"blocks": authored}),
            )
        }
    )
    shown = variant.model_copy(
        update={
            "questions": (
                variant.questions[0].model_copy(update={"guidance": saved}),
                *variant.questions[1:],
            )
        }
    )
    assert variant_revision(variant) == variant_revision(shown)


def test_flags_teaching_and_practice_repeated_across_units() -> None:
    # Given one passage taught in two units and one question copied into another unit.
    content = study()
    first, second = content["units"][0], content["units"][3]
    for unit in (first, second):
        unit["blocks"].append(
            {"kind": "text", "title": "Relaxation", "sources": [], "paragraphs": [PASSAGE]}
        )
        unit["blocks"][-1]["sources"] = [unit["sources"][0]["key"]]
    question = copy.deepcopy(second["questions"][0])
    question["key"] = "copied"
    question["objective"] = first["questions"][0]["objective"]
    question["sources"] = [first["sources"][0]["key"]]
    for block in question["blocks"]:
        block["sources"] = [first["sources"][0]["key"]]
    first["questions"].append(question)
    # When the structure is checked, both repetitions point at the first place they occur.
    found = flags(content)
    assert ("near_duplicate_passage", "study/graphs") in found
    assert ("near_duplicate_practice", "study/graphs") in found


def test_flags_exercises_concepts_and_lectures_that_do_not_link_their_teaching() -> None:
    # Given exercises that name no passage or only a unit, and a set that runs against the
    # unit order, a cheatsheet concept without a unit and a lecture no unit links.
    content, sheets = study(), exercises()
    later = copy.deepcopy(sheets["sets"][0])
    later["key"], later["title"] = "sheet-2", "Sheet 2"
    for exercise in later["exercises"]:
        exercise["key"] += "-2"
        exercise["prerequisites"] = [{"unit": "graphs", "explanation": "Graphs first."}]
    sheets["sets"].append(later)
    concept = Concept.model_construct(key="relaxation", title="Relaxation", units=(), details=())
    exam = ExamContent.model_construct(concepts=(concept,), topics=(), patterns=(), links=())
    lectures = LectureContent.model_validate_json(
        (FIXTURES / "course_app/lectures.json").read_bytes()
    )
    found = flags(content, sheets, exam=exam, lectures=lectures)
    # Then each missing link and the order clash is named where it can be fixed; only the
    # exercise whose sources a Study unit teaches must link it before the draft is ready.
    assert ("unlinked_exercise", "exercises/sheet-1/sample-minimum-proof") in found
    assert ("unit_only_link", "exercises/sheet-1/sample-relaxation") in found
    # Readiness holds on the link decisions instead (undecided_link); these stay prompts.
    assert "undecided_link" in INVARIANT_FLAGS and "unlinked_exercise" not in INVARIANT_FLAGS
    assert ("order_mismatch", "exercises") in found
    assert ("unlinked_concept", "exam") in found
    assert ("unlinked_lecture", "lectures") in found


def test_course_map_and_revision_follow_the_outline_not_the_wording() -> None:
    # Given the course and its exercises.
    content, sheets = study(), exercises()
    revision = structure_revision(
        StudyContent.model_validate(content), ExerciseContent.model_validate(sheets), None, None
    )
    mapped = course_map(
        StudyContent.model_validate(content), ExerciseContent.model_validate(sheets), None, None
    )
    # Then the map lists both workspaces and which exercises need each unit.
    assert mapped["workspaces"] == ["study", "exercises"] and mapped["revision"] == revision
    weighted = next(u for u in mapped["study"]["units"] if u["item"] == "study/weighted")
    assert weighted["exercises"] == ["exercises/sheet-1/sample-relaxation"]
    assert weighted["defines"] == ["tentative distance"]
    # When a summary is reworded the revision stays; when units swap places it changes.
    content["units"][0]["summary"] += " Revised."
    reworded = structure_revision(
        StudyContent.model_validate(content), ExerciseContent.model_validate(sheets), None, None
    )
    content["units"][:2] = content["units"][1::-1]
    reordered = structure_revision(
        StudyContent.model_validate(content), ExerciseContent.model_validate(sheets), None, None
    )
    assert reworded == revision and reordered != revision
