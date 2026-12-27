import copy
from collections.abc import Callable
from pathlib import Path

import pytest
from material_fixture import exam_document, exam_project
from pydantic import ValidationError

from tum_mcp.course.content.exam import ExamContent, concept_revision, pattern_revision


@pytest.fixture(scope="module")
def document(tmp_path_factory: pytest.TempPathFactory) -> dict:
    return exam_document(exam_project(tmp_path_factory.mktemp("exam")))


def test_the_synthetic_exam_document_is_valid(document: dict) -> None:
    content = ExamContent.model_validate(document)
    assert len(content.past_questions()) == 7
    assert content.concept_coverage()["observer"] == {"ws23", "ws22"}
    assert "composite" in content.concept_coverage()


def test_only_mock_exams_carry_a_duration_and_instructions(document: dict) -> None:
    from tum_mcp.course.content.exam import Mock

    value = copy.deepcopy(document["mocks"][0])
    assert Mock.model_validate(value).kind == "exam"
    value.pop("duration_minutes")
    with pytest.raises(ValidationError, match="duration"):
        Mock.model_validate(value)
    value["kind"] = "practice"
    with pytest.raises(ValidationError, match="practice set has no instructions"):
        Mock.model_validate(value)
    value.pop("instructions")
    practice = Mock.model_validate(value)
    assert practice.duration_minutes is None
    assert practice.kind == "practice"
    value["kind"] = "exam"
    value["duration_minutes"] = 60
    with pytest.raises(ValidationError, match="cover instructions"):
        Mock.model_validate(value)


def test_optional_drill_guides_are_source_bound_and_do_not_change_legacy_revisions(
    document: dict,
) -> None:
    value = copy.deepcopy(document)
    original = ExamContent.model_validate(value).patterns[0]
    pattern = value["patterns"][0]
    pattern["drill"][0]["guide"] = []
    assert pattern_revision(ExamContent.model_validate(value).patterns[0]) == pattern_revision(
        original
    )
    pattern["drill"][0]["guide"] = copy.deepcopy(pattern["examples"][0]["steps"])
    guided = ExamContent.model_validate(value).patterns[0]
    assert guided.drill[0].guide
    assert pattern_revision(guided) != pattern_revision(original)

    guide = pattern["drill"][0]["guide"][0]
    guide["step"] = len(pattern["workflow"]) + 1
    with pytest.raises(ValidationError, match="guide.*workflow"):
        ExamContent.model_validate(value)
    guide["step"] = 1
    guide["answer"][0]["sources"] = ["not-a-pattern-source"]
    with pytest.raises(ValidationError, match="pattern's sources"):
        ExamContent.model_validate(value)


def change(document: dict, mutate: Callable[[dict], None]) -> dict:
    value = copy.deepcopy(document)
    mutate(value)
    return value


def sitting(value: dict, key: str) -> dict:
    return next(item for item in value["sittings"] if item["key"] == key)


def mock_question(value: dict, index: int = 0) -> dict:
    return value["mocks"][0]["questions"][index]


def cohesion(value: dict) -> dict:
    return next(c for c in value["concepts"] if c["key"] == "cohesion")["formula"]


def decision(value: dict) -> dict:
    return value["patterns"][0]["workflow"][1]


def which_case(value: dict, example: int) -> dict:
    return value["patterns"][0]["examples"][example]["steps"][1]


def test_case_options_keep_legacy_revisions_and_require_distinct_actions(document: dict) -> None:
    value = copy.deepcopy(document)
    original = pattern_revision(ExamContent.model_validate(value).patterns[0])
    step = which_case(value, 0)
    step["case_options"] = "when"
    assert pattern_revision(ExamContent.model_validate(value).patterns[0]) == original
    step["case_options"] = "then"
    assert pattern_revision(ExamContent.model_validate(value).patterns[0]) != original
    cases = decision(value)["cases"]
    cases[1]["then"] = cases[0]["then"].replace(" ", "   ")
    with pytest.raises(ValidationError, match="distinct actions"):
        ExamContent.model_validate(value)
    step.pop("case_options")
    value["patterns"][0]["examples"][0]["steps"][0]["case_options"] = "then"
    with pytest.raises(ValidationError, match="needs a case"):
        ExamContent.model_validate(value)


def parts(value: dict, *names: str) -> None:
    for step, name in zip(value["patterns"][0]["examples"][1]["steps"], names, strict=True):
        step["part"] = name


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda v: sitting(v, "ss19")["variants"][0]["sources"].append(
                copy.deepcopy(sitting(v, "ws22")["variants"][0]["sources"][0])
            ),
            "appears in several sittings",
        ),
        (
            lambda v: v["concepts"][4].update(basis="tested"),
            "marked tested but no current past question",
        ),
        (lambda v: v["concepts"][0].update(basis="untested_core"), "marked untested but past"),
        (
            lambda v: v.update(links=[link for link in v["links"] if link["kind"] == "contrasts"]),
            "must link to a tested",
        ),
        (
            lambda v: v["links"].append(
                {"start": "observer", "end": "loose-coupling", "kind": "requires"}
            ),
            "form a cycle: loose-coupling -> observer -> loose-coupling",
        ),
        (lambda v: mock_question(v).update(varies_from=["ws22-2"]), "same pattern"),
        (
            lambda v: mock_question(v, 1).update(concepts=["observer"]),
            "marked untested but past exams",
        ),
        (
            lambda v: mock_question(v)["statement"].__setitem__(
                0, copy.deepcopy(sitting(v, "ws23")["variants"][0]["questions"][0]["statement"][0])
            ),
            "cites only the exam's sources",
        ),
        (lambda v: mock_question(v)["marking"][0].update(points=7), "add up"),
        (
            lambda v: sitting(v, "ws23")["variants"][0]["questions"][0]["solution"].update(
                official_source="exam-ws23"
            ),
            "official solution source",
        ),
        (lambda v: sitting(v, "ss19").pop("relevance_note"), "Explain partial or outdated"),
        (
            lambda v: v["patterns"][0]["examples"][0].update(question="ws23-b-1"),
            "without a stored statement",
        ),
        (
            lambda v: v["patterns"][0]["examples"][0]["steps"].pop(1),
            "applies every workflow step, in order",
        ),
        (lambda v: v["concepts"][0].update(topic="missing"), "declared topic"),
        (
            lambda v: v["patterns"][0]["workflow"][2]["apply"].pop("symbols"),
            "gives the meaning of its variables",
        ),
        (lambda v: cohesion(v).update(symbols=[]), "at least 1 item"),
        (
            lambda v: cohesion(v).update(symbols=[{"symbol": "R", "meaning": "a ratio"}]),
            "does not appear in its formula",
        ),
        (
            lambda v: v["patterns"][0]["workflow"][0].update(apply={}),
            "shows a rule, a formula or code",
        ),
        (
            lambda v: decision(v)["cases"][0].update(apply={"code": "push(x)"}),
            "names its language",
        ),
        (lambda v: decision(v)["cases"].pop(), "at least two cases"),
        (
            lambda v: v["patterns"][0]["examples"].pop(),
            "Step 2 case 2 is missing from the examples",
        ),
        (lambda v: which_case(v, 1).update(case=1), "covers no case an earlier example left open"),
        (lambda v: v["patterns"][0]["drill"][1].update(cases=[]), "missing from the drill"),
        (
            lambda v: v["patterns"][0]["drill"][1].update(cases=[{"step": 1, "case": 1}]),
            "does not have",
        ),
        (lambda v: which_case(v, 0)["case_feedback"].pop(), "feedback for every case"),
        (
            lambda v: which_case(v, 0).update(
                check={"kind": "text", "answer": "x", "feedback": "y"}
            ),
            "has no check",
        ),
        (lambda v: parts(v, "a", "a", "b"), "part a applies every workflow step"),
        (lambda v: parts(v, "a", "b", "a"), "each part's steps stay together"),
        (lambda v: v["patterns"][0]["pitfalls"][0].update(step=9), "names a step of the workflow"),
        (
            lambda v: v["concepts"][0].update(kind="formula", formula=None),
            "formula entry carries its formula",
        ),
        (
            lambda v: v["patterns"][1]["examples"].append(v["patterns"][1]["examples"][0]),
            "without a decision step has one example",
        ),
        (lambda v: v["patterns"][1].update(drill=[]), "at least 1 item"),
        (lambda v: v.update(count=3), "Extra inputs are not permitted"),
        (lambda v: mock_question(v)["statement"].pop(), "needs a figure, code snippet, diagram"),
        (
            lambda v: v["patterns"][0]["drill"][0].pop("blocks"),
            "Drill d1 needs a figure, code snippet",
        ),
        (
            lambda v: v["patterns"][1]["examples"][0]["blocks"].pop(),
            "worked practice question needs a figure, code snippet",
        ),
        (
            lambda v: v["patterns"][0]["examples"][0]["steps"][1].update(
                answer=[{"kind": "text", "title": "I", "sources": ["slides"], "paragraphs": ["x"]}]
            ),
            "the past question is text only",
        ),
    ],
)
def test_hard_rules_reject_wrong_data(document: dict, mutate: Callable, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ExamContent.model_validate(change(document, mutate))


def test_one_validation_lists_every_cross_check_problem(document: dict) -> None:
    def break_three(value: dict) -> None:
        value["concepts"][4].update(basis="tested")
        value["concepts"][0].update(basis="untested_core")
        value["links"].append({"start": "observer", "end": "loose-coupling", "kind": "requires"})

    with pytest.raises(ValidationError) as caught:
        ExamContent.model_validate(change(document, break_three))
    message = str(caught.value)
    assert "marked tested but no current past question" in message
    assert "marked untested but past" in message
    assert "form a cycle" in message


def test_bundled_files_may_serve_several_sittings_through_disjoint_pages(document: dict) -> None:
    def bundle(value: dict) -> None:
        shared = sitting(value, "ws22")["variants"][0]["sources"][0]
        shared["pages"] = "1-2"
        moved = copy.deepcopy(shared) | {"pages": "3-4"}
        sitting(value, "ss19")["variants"][0]["sources"].append(moved)

    ExamContent.model_validate(change(document, bundle))

    def overlap(value: dict) -> None:
        bundle(value)
        sitting(value, "ss19")["variants"][0]["sources"][-1]["pages"] = "2-5"

    with pytest.raises(ValidationError, match="overlap"):
        ExamContent.model_validate(change(document, overlap))


def test_a_near_verbatim_forecast_is_rejected_but_a_variant_is_not(document: dict) -> None:
    past = sitting(document, "ws23")["variants"][0]["questions"][0]["statement"][0]

    def copied(value: dict) -> None:
        block = copy.deepcopy(past) | {"sources": ["slides"]}
        mock_question(value)["statement"][0] = block

    with pytest.raises(ValidationError, match="nearly copies past question ws23-a-1"):
        ExamContent.model_validate(change(document, copied))


def test_concept_progress_survives_detail_edits(document: dict) -> None:
    base = ExamContent.model_validate(document).concepts[0]
    edited = ExamContent.model_validate(
        change(document, lambda v: v["concepts"][0]["details"][0].update(paragraphs=["Edited."]))
    ).concepts[0]
    assert concept_revision(base) == concept_revision(edited)
    reworded = ExamContent.model_validate(
        change(
            document, lambda v: v["concepts"][0].update(line="Observers subscribe to a subject.")
        )
    ).concepts[0]
    assert concept_revision(base) != concept_revision(reworded)


def test_empty_exam_prep_is_rejected(document: dict, tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="needs past exams"):
        ExamContent.model_validate({"course_key": document["course_key"]})


def test_a_past_question_names_one_subquestion(document: dict) -> None:
    merged = copy.deepcopy(document)
    merged["sittings"][0]["variants"][0]["questions"][0]["number"] = "1 e\u2013f"
    with pytest.raises(ValidationError, match="merges several subquestions"):
        ExamContent.model_validate(merged)
    single = copy.deepcopy(document)
    single["sittings"][0]["variants"][0]["questions"][0]["number"] = "2-1"
    ExamContent.model_validate(single)
