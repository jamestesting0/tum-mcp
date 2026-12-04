import json
from collections import deque
from importlib.resources import files
from pathlib import Path
from typing import get_args

import httpx2
import pytest
from pydantic import TypeAdapter, ValidationError

from tum_mcp.artemis import Artemis
from tum_mcp.course.content.latex import safe_mathml
from tum_mcp.course.content.study import Block, Objective, Stage, StudyContent
from tum_mcp.course.project.models import Resource
from tum_mcp.credentials import Credential
from tum_mcp.errors import CampusError, Code
from tum_mcp.settings import Account, Provider
from tum_mcp.transport import API


def test_example_catalogue_validates_and_covers_block_and_stage_kinds() -> None:
    from tum_mcp.course.content import exam
    from tum_mcp.course.content.exercises import GuidanceStep
    from tum_mcp.course.content.responses import Check
    from tum_mcp.course.lecture.content import Chapter, Highlight, Note
    from tum_mcp.course.lecture.selection import Decision

    catalogue = json.loads((files("tum_mcp") / "bundled/exemplars/blocks.json").read_bytes())
    adapters = {
        "stage": TypeAdapter(Stage),
        "check": TypeAdapter(Check),
        "step": TypeAdapter(GuidanceStep),
        "lecture-note": TypeAdapter(Note),
        "lecture-highlight": TypeAdapter(Highlight),
        "lecture-chapter": TypeAdapter(Chapter),
        "selection": TypeAdapter(Decision),
        "exam-concept": TypeAdapter(exam.Concept),
        "exam-formula": TypeAdapter(exam.CompactFormula),
        "exam-step": TypeAdapter(exam.PatternStep),
        "exam-pitfall": TypeAdapter(exam.Pitfall),
        "exam-drill": TypeAdapter(exam.DrillItem),
        "exam-guided-step": TypeAdapter(exam.GuidedStep),
    }
    blocks = TypeAdapter(Block)
    for name, value in catalogue.items():
        adapters.get(name, adapters.get(name.split("-")[0], blocks)).validate_python(value)
    assert {name.removeprefix("check-") for name in catalogue if name.startswith("check-")} == {
        cls.model_fields["kind"].annotation.__args__[0] for cls in get_args(get_args(Check)[0])
    }
    block_kinds = {
        value["kind"]
        for name, value in catalogue.items()
        if name not in adapters and name.split("-")[0] not in adapters
    }
    assert block_kinds == {
        cls.model_fields["kind"].annotation.__args__[0] for cls in get_args(get_args(Block)[0])
    }
    assert {value["kind"] for name, value in catalogue.items() if name.startswith("stage-")} == {
        cls.model_fields["kind"].annotation.__args__[0] for cls in get_args(get_args(Stage)[0])
    }


def test_explore_preserves_legacy_core_progress_but_changes_teaching_review() -> None:
    from tum_mcp.course.app.build import unit_revision
    from tum_mcp.course.review.models import revision

    payload = json.loads(
        (Path(__file__).parents[1] / "fixtures/course_app/content.json").read_bytes()
    )
    before = StudyContent.model_validate(payload).units[1]
    assert before.key == "bfs"
    assert (
        unit_revision(before) == "399388f355693c1e285725ecb19ee3d54f37533a8b4dbe136ba3f6daf5e844a1"
    )
    assert revision(before) == "5d634d65707b01aa"
    material = {
        "key": "origin",
        "title": "Where the idea came from",
        "sources": payload["units"][1]["sources"],
        "blocks": [
            {
                "key": "history",
                "kind": "text",
                "sources": [before.sources[0].key],
                "title": "Historical context",
                "paragraphs": ["A synthetic supporting passage."],
            }
        ],
    }
    payload["units"][1]["explore"] = [material]
    after = StudyContent.model_validate(payload).units[1]
    assert unit_revision(after) == unit_revision(before)
    assert revision(after) != revision(before)
    payload["units"][1]["explore"] = []
    empty = StudyContent.model_validate(payload).units[1]
    assert empty.model_dump_json() == before.model_dump_json()
    assert revision(empty) == revision(before)
    payload["units"][1]["blocks"][0]["title"] = "Changed core explanation"
    assert unit_revision(StudyContent.model_validate(payload).units[1]) != unit_revision(before)


@pytest.mark.parametrize("invalid", ["empty", "missing_key", "duplicate_key", "undeclared_source"])
def test_explore_blocks_have_scoped_keys_and_sources(invalid: str) -> None:
    payload = json.loads(
        (Path(__file__).parents[1] / "fixtures/course_app/content.json").read_bytes()
    )
    unit = payload["units"][0]
    block = {
        "kind": "text",
        "key": "background",
        "sources": [unit["sources"][0]["key"]],
        "paragraphs": ["A synthetic optional explanation."],
    }
    material = {"key": "origin", "title": "Origins", "sources": unit["sources"], "blocks": [block]}
    match invalid:
        case "empty":
            material["blocks"] = []
        case "missing_key":
            block.pop("key")
        case "duplicate_key":
            material["blocks"].append(block.copy())
        case "undeclared_source":
            block["sources"] = ["not-declared"]
    unit["explore"] = [material]
    with pytest.raises(ValidationError):
        StudyContent.model_validate(payload)


@pytest.mark.parametrize("text", [r"Use \(x", r"Use x\)", r"Use \(\href{https://x}{x}\)"])
def test_invalid_inline_math_is_rejected_without_treating_prose_as_html(text: str) -> None:
    with pytest.raises(ValidationError):
        Objective(key="notation", text=text)
    assert Objective(key="cost", text="Cost $5 < $10.").text == "Cost $5 < $10."


def test_mathml_refuses_script_links_foreign_xml_and_entity_expansion() -> None:
    for markup in (
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><script>bad()</script></math>',
        '<math xmlns="http://www.w3.org/1998/Math/MathML" href="https://external.invalid"/>',
        "<math><mi>x</mi></math>",
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><mi xmlns="">x</mi></math>',
        '<!DOCTYPE math [<!ENTITY a "expanded">]><math xmlns="http://www.w3.org/1998/Math/MathML">&a;</math>',
    ):
        with pytest.raises(ValueError):
            safe_mathml(markup)


def test_sample_frontier_and_answer_match_an_independent_bfs() -> None:
    path = Path(__file__).parents[1] / "fixtures/course_app/content.json"
    content = StudyContent.model_validate_json(path.read_bytes())
    unit = next(unit for unit in content.units if unit.key == "bfs")
    diagram = next(block for block in unit.blocks if block.kind == "diagram")
    adjacency = {node.key: [] for node in diagram.nodes}
    for edge in diagram.edges:
        adjacency[edge.start].append(edge.end)
        adjacency[edge.end].append(edge.start)
    queue, seen = deque(["a"]), {"a"}
    expected = [tuple(queue)]
    while queue:
        vertex = queue.popleft()
        for neighbor in sorted(adjacency[vertex]):
            if neighbor not in seen:
                seen.add(neighbor)
                queue.append(neighbor)
        expected.append(tuple(queue))
    assert tuple(frame.frontier for frame in diagram.frames[:-1]) == tuple(expected)
    question = next(q for q in unit.questions if q.key == "frontier")
    answer = next(option for option in question.options if option.key == question.correct)
    assert answer.text == ", ".join(key.upper() for key in expected[2])


def test_question_schema_rejects_an_answer_key_missing_from_its_options() -> None:
    path = files("tum_mcp") / "bundled/course_app/example/content.json"
    content = json.loads(path.read_bytes())
    content["units"][0]["questions"][0]["correct"] = "missing"
    with pytest.raises(ValidationError):
        StudyContent.model_validate(content)


def test_a_question_asks_for_a_computed_value_or_a_choice_but_not_both() -> None:
    # F4: every practice question was multiple choice because a question required options,
    # so a lesson that computes a value could only ask the student to pick among values.
    path = files("tum_mcp") / "bundled/course_app/example/content.json"
    content = json.loads(path.read_bytes())
    question = content["units"][0]["questions"][0]
    choice = {"options": question.pop("options"), "correct": question.pop("correct")}
    answer = {"kind": "numeric", "answer": 12, "unit": "ms", "feedback": "Count both ends."}

    question["answer"] = answer
    numeric = StudyContent.model_validate(content).units[0].questions[0]
    assert numeric.answer is not None and numeric.answer.answer == "12"
    assert not numeric.options and numeric.correct is None

    question.update(choice)
    with pytest.raises(ValidationError, match="not both"):
        StudyContent.model_validate(content)
    del question["answer"], question["options"], question["correct"]
    with pytest.raises(ValidationError, match="numeric answer"):
        StudyContent.model_validate(content)


def test_source_links_cannot_embed_credentials() -> None:
    with pytest.raises(ValidationError):
        Resource(
            key="s",
            binding="moodle",
            kind="content",
            title="Source",
            url="https://student:password@example.invalid/source",
        )


@pytest.mark.parametrize("kind", ["programming", "text", "modeling", "file-upload"])
def test_released_non_quiz_statement_types_are_read_without_creating_participation(
    kind: str,
) -> None:
    account = Account(
        provider=Provider.ARTEMIS, origin="https://artemis.tum.de", principal="7", courses=(9,)
    )
    exercise = {
        "id": 4,
        "type": kind,
        "title": "Statement",
        "course": {"id": 9},
        "releaseDate": "2020-01-01T00:00:00Z",
        "problemStatement": "Read the model.",
    }
    visited = []

    def request(req: httpx2.Request) -> httpx2.Response:
        visited.append((req.method, req.url.path))
        routes = {
            "/api/core/public/account": {"id": 7, "login": "synthetic"},
            "/api/course/courses/9/exercises-for-overview": {"exercises": [exercise]},
            "/api/exercise/exercises/4/details": {"exercise": exercise},
        }
        return httpx2.Response(200, json=routes[req.url.path])

    provider = Artemis(
        API(account, Credential(account_id=account.id), httpx2.MockTransport(request))
    )
    result = provider.exercise(9, 4)
    assert result.exercise.type == kind
    assert all(method == "GET" for method, _ in visited)


def test_even_internal_start_is_denied_before_loading_credentials_or_sending_http() -> None:
    account = Account(provider=Provider.ARTEMIS, origin="https://artemis.tum.de", principal="7")
    api = API(account)
    with pytest.raises(CampusError) as error:
        api._start_once(4, practice=False)
    assert error.value.code == Code.CAPABILITY_UNSUPPORTED
    with pytest.raises(CampusError) as error:
        api._request("POST", "/api/core/public/account", None)
    assert error.value.code == Code.SCOPE_DENIED


def _headed(levels: list[int | None]) -> dict:
    content = json.loads(
        (Path(__file__).parents[1] / "fixtures/course_app/content.json").read_bytes()
    )
    unit = content["units"][0]
    template = next(block for block in unit["blocks"] if block["kind"] == "text")
    blocks = []
    for index, level in enumerate(levels):
        block = {
            key: value for key, value in template.items() if key not in {"title", "level", "key"}
        }
        if level is not None:
            block.update(title=f"Heading {index}", level=level)
        blocks.append(block)
    unit["blocks"] = blocks
    return content


def test_titled_blocks_form_an_outline_and_untitled_blocks_continue_a_section() -> None:
    # Sections, subsections and untitled continuations descend one level at a time.
    StudyContent.model_validate(_headed([1, None, 2, 3, None, 2, 1]))
    # A lesson may open with an untitled passage before its first heading.
    StudyContent.model_validate(_headed([None, 1, 2]))


def test_an_insight_needs_the_section_title_it_opens_from() -> None:
    content = _headed([1, None])
    blocks = content["units"][0]["blocks"]
    blocks[0]["insight"] = "Used again in later topics."
    StudyContent.model_validate(content)
    # The app draws the light bulb after a heading; an untitled block has none to show it.
    blocks[1]["insight"] = "Hidden with nowhere to open."
    with pytest.raises(ValidationError, match="give the block a title"):
        StudyContent.model_validate(content)


@pytest.mark.parametrize("levels", [[2], [1, 3], [1, None, 3]])
def test_a_skipped_heading_level_is_rejected(levels: list[int | None]) -> None:
    with pytest.raises(ValidationError, match="one level deeper at a time"):
        StudyContent.model_validate(_headed(levels))


def test_derivations_align_lines_label_results_and_walk_through_with_visuals() -> None:
    from tum_mcp.course.content.study import DerivationBlock, render_blocks

    line = {"latex": r"\frac{1}{3+4i} = \frac{3-4i}{25}", "reason": "Multiply by the conjugate."}
    block = DerivationBlock.model_validate(
        {"kind": "derivation", "sources": ["s"], "groups": [{"lines": [line]}]}
    )
    rendered = render_blocks((block,))[0]
    assert rendered["groups"][0]["lines"][0]["mathml"].startswith("<math")
    # Several requested results each carry a label, so the reader can find each one.
    with pytest.raises(ValidationError, match="Label each group"):
        DerivationBlock.model_validate(
            {"kind": "derivation", "sources": ["s"], "groups": [{"lines": [line]}] * 2}
        )
    # A walkthrough steps through at least two lines; per-line pictures belong to one.
    with pytest.raises(ValidationError, match="at least two lines"):
        DerivationBlock.model_validate(
            {
                "kind": "derivation",
                "sources": ["s"],
                "walkthrough": True,
                "groups": [{"lines": [line]}],
            }
        )
    table = {
        "kind": "table",
        "sources": ["s"],
        "columns": ["State", "Amplitude"],
        "rows": [["0", "1"]],
        "caption": "Amplitudes after this line",
    }
    with pytest.raises(ValidationError, match="belong to a walkthrough"):
        DerivationBlock.model_validate(
            {
                "kind": "derivation",
                "sources": ["s"],
                "groups": [{"lines": [line | {"visual": table}]}],
            }
        )
    stepped = DerivationBlock.model_validate(
        {
            "kind": "derivation",
            "sources": ["s"],
            "walkthrough": True,
            "groups": [{"lines": [line | {"visual": table}, {"latex": "= 1"}]}],
        }
    )
    assert render_blocks((stepped,))[0]["groups"][0]["lines"][0]["visual"]["kind"] == "table"
    with pytest.raises(ValidationError):
        DerivationBlock.model_validate(
            {
                "kind": "derivation",
                "sources": ["s"],
                "groups": [{"lines": [{"latex": r"\frac{1}"}]}],
            }
        )


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        (9007199254740993, "9007199254740993"),
        (2**60, "1152921504606846976"),
        ("4e-324", "4e-324"),
        ("10000000000000001.0", "10000000000000001.0"),
        (" 0.25 ", "0.25"),
    ],
)
def test_a_practice_answer_keeps_its_authored_digits(answer: object, kept: str) -> None:
    # Gate review: stored as a double, 9007199254740993 became ...992, 4e-324 became 5e-324
    # and the exact digits of 2^60 were marked wrong. Practice keeps the authored digits.
    path = files("tum_mcp") / "bundled/course_app/example/content.json"
    content = json.loads(path.read_bytes())
    question = content["units"][0]["questions"][0]
    del question["options"], question["correct"]
    question["answer"] = {"kind": "numeric", "answer": answer, "feedback": "Count."}
    assert StudyContent.model_validate(content).units[0].questions[0].answer.answer == kept


@pytest.mark.parametrize(
    "answer", [0.25, "1/4", "1e400", True, "١.٥", "1" * 101, "1e-400"], ids=str
)
def test_a_practice_answer_must_be_digits_the_app_can_show(answer: object) -> None:
    # A JSON decimal is already rounded when read, so it must be written as a string; the
    # digits are ASCII, fit Practice's 200-character field, and are a double's range.
    path = files("tum_mcp") / "bundled/course_app/example/content.json"
    content = json.loads(path.read_bytes())
    question = content["units"][0]["questions"][0]
    del question["options"], question["correct"]
    question["answer"] = {"kind": "numeric", "answer": answer, "feedback": "Count."}
    with pytest.raises(ValidationError, match="answer"):
        StudyContent.model_validate(content)


def test_an_exercise_numeric_check_keeps_any_answer_0_29_1_took() -> None:
    # Gate review: the digit limit is Practice's; a saved exercise check is read as before.
    from tum_mcp.course.content.responses import NumericCheck

    check = {"kind": "numeric", "answer": 9007199254740993, "feedback": "Count."}
    assert NumericCheck.model_validate(check).answer == 9007199254740992
