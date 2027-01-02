import json
from pathlib import Path

import pytest
from material_fixture import exam_document, exam_project, pdf_bytes

from tum_mcp.course.content.exam import Concept, ExamContent
from tum_mcp.course.content.exam_data import (
    exam_item_flags,
    exam_report,
    exam_statistics,
    render_exam,
    stale_exam,
)
from tum_mcp.course.content.exam_layout import NODE_GAP, NODE_WIDTH, layout
from tum_mcp.course.project.store import load_state


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return exam_project(tmp_path_factory.mktemp("exam-data"))


@pytest.fixture(scope="module")
def content(project: Path) -> ExamContent:
    return ExamContent.model_validate(exam_document(project))


def test_current_past_questions_need_prepared_guidance(project: Path) -> None:
    from material_fixture import with_guided_paper

    from tum_mcp.course.content.exam_data import practice_flags

    raw = exam_document(project)
    before = practice_flags(ExamContent.model_validate(raw))
    assert any("ws23-a-1" in flag["detail"] for flag in before)
    after = practice_flags(ExamContent.model_validate(with_guided_paper(raw)))
    assert not any("ws23-a-1" in flag["detail"] for flag in after)


def test_report_checks_the_displayed_case_options_in_examples_and_guides(project: Path) -> None:
    raw = exam_document(project)
    pattern = raw["patterns"][0]
    step = pattern["examples"][0]["steps"][1]
    first, second = pattern["workflow"][1]["cases"]
    first["when"], second["when"] = "BFS", "DFS"
    step["prompt"] = "Using bfs, which move follows?"
    pattern["drill"][0]["guide"] = [step.copy()]

    def paths() -> list:
        return [
            row["value"]
            for row in exam_report(ExamContent.model_validate(raw))["targets"]
            if row["measure"] == "prompt repeats only the correct case option"
        ]

    assert paths() == [["examples[0].steps[1]", "drill[0].guide[0]"]]
    step["case_options"] = "then"
    guide = pattern["drill"][0]["guide"][0]
    for prompt in ("BFS or DFS?", "Which move follows ABFS?", "Which move follows DFS?"):
        guide["prompt"] = prompt
        assert not paths()
    step["prompt"] = "Should we push it?"
    assert paths() == [["examples[0].steps[1]"]]


def test_report_checks_sheet_steps_and_linked_paragraphs_separately(project: Path) -> None:
    raw = exam_document(project)
    pattern = raw["patterns"][0]
    entry = next(c for c in raw["concepts"] if c["key"] in pattern["concepts"])
    dense = "Read the queue. Select a node. Stop when empty."
    split = "Read the queue. Select a node.\n\nStop when empty. Report failure."
    entry["line"] = dense
    entry["details"] = [
        {"kind": "text", "steps": [split, dense], "sources": [entry["sources"][0]["key"]]}
    ]
    pattern["workflow"][0]["apply"] = {"text": dense}
    cases = pattern["workflow"][1]["cases"]
    cases[0]["apply"] = {"text": split}
    cases[1]["apply"] = {"text": dense}

    def warnings() -> dict:
        return {
            row["item"]: row["value"]
            for row in exam_report(ExamContent.model_validate(raw))["targets"]
            if row["measure"] == "dense sheet instructions"
        }

    for concept in raw["concepts"]:
        concept.pop("workflow_from", None)
    assert warnings()[f"concept:{entry['key']}"] == ["line", "details[0].steps[1]"]
    key = f"pattern:{pattern['key']}"
    assert key not in warnings()
    entry["workflow_from"] = pattern["key"]
    assert warnings()[key] == ["workflow[0].apply.text", "workflow[1].cases[1].apply.text"]


def test_report_locates_stray_periods_without_removing_paper_text(content: ExamContent) -> None:
    raw = content.model_dump(mode="json")
    question = raw["sittings"][0]["variants"][0]["questions"][0]
    question["statement"][0]["points"] = ["An instruction.", ".", "Example: a.b"]
    report = exam_report(ExamContent.model_validate(raw))
    warnings = [r for r in report["targets"] if r["measure"] == "isolated period in question list"]
    assert len(warnings) == 1
    assert warnings[0]["item"] == f"question:{question['key']}"
    assert warnings[0]["value"] == ["statement[0].points[1]"]


def test_report_warns_when_the_guide_question_already_shows_the_solution_trace(
    project: Path,
) -> None:
    from material_fixture import with_guided_paper

    raw = with_guided_paper(exam_document(project))
    question = raw["sittings"][0]["variants"][0]["questions"][0]
    step = question["guidance"]["steps"][0]
    trace = {
        "kind": "diagram",
        "description": "Trace the notification.",
        "nodes": [{"key": "a", "label": "S", "row": 0, "col": 0}],
        "edges": [],
        "frames": [{"caption": "Begin."}, {"caption": "The station sends the update."}],
        "sources": ["exam-ws23"],
    }
    question["solution"]["answers"][0]["blocks"].append(trace)

    def warnings() -> list:
        return [
            row
            for row in exam_report(ExamContent.model_validate(raw))["targets"]
            if row["measure"] == "solution walkthrough visible before Compare"
        ]

    step["blocks"] = [dict(trace, frames=trace["frames"][:1])]
    assert not warnings()
    step["blocks"] = [dict(trace, title="Try it")]
    assert warnings()[0]["value"] == [step["key"]]
    question["statement"].append(trace)
    assert not warnings()


def test_workflow_expansions_must_add_to_the_step_or_case(project: Path) -> None:
    from tum_mcp.course.content.exam_data import practice_flags

    raw = exam_document(project)
    steps = raw["patterns"][0]["workflow"]
    steps[0]["apply"] = {"text": steps[0]["do"] + "."}
    case = steps[1]["cases"][0]
    case["apply"] = {"text": case["then"]}
    flags = practice_flags(ExamContent.model_validate(raw))
    repeats = [flag for flag in flags if flag["flag"] == "redundant_workflow_detail"]
    assert len(repeats) == 2
    assert all(flag["item"] == "exam/pattern/observer-design" for flag in repeats)

    steps[0]["apply"] = {"text": "The subject owns state; observers react to its changes."}
    case["apply"] = {"text": case["then"], "code": "o.update(state)", "language": "java"}
    assert not any(
        flag["flag"] == "redundant_workflow_detail"
        for flag in practice_flags(ExamContent.model_validate(raw))
    )


def test_exam_retrieval_does_not_expand_a_bounded_study_request(project: Path) -> None:
    from material_fixture import minimal_unit

    from tum_mcp.course.content.exam_data import retrieval_flags
    from tum_mcp.course.content.study import StudyContent

    raw = exam_document(project)
    raw["concepts"][0]["units"] = ["observer"]
    slides = raw["concepts"][0]["sources"][0]
    unit = minimal_unit("observer", slides["key"], slides["sha256"])
    study = {
        "course_key": raw["course_key"],
        "organization": "topics",
        "introduction": "Observer only.",
        "units": [unit],
    }
    flags = retrieval_flags(ExamContent.model_validate(raw), StudyContent.model_validate(study))
    assert {flag["item"] for flag in flags} == {"concept:observer"}
    unit["flashcards"][0].update(
        front="What does Observer mean?",
        back="Subjects notify registered observers when state changes.",
    )
    assert (
        retrieval_flags(ExamContent.model_validate(raw), StudyContent.model_validate(study)) == []
    )


def test_frequencies_count_each_exam_once_and_skip_outdated_sittings(content: ExamContent) -> None:
    stats = exam_statistics(content)
    observer = stats["patterns"]["observer-design"]
    assert (observer["sittings_seen"], observer["sittings_considered"]) == (2, 2)
    assert (observer["variants_seen"], observer["variants_considered"]) == (3, 3)
    assert observer["last_seen"] == "2024-02" and observer["last_label"] == "Endterm WS23/24"
    strategy = stats["patterns"]["strategy-swap"]
    assert (strategy["sittings_seen"], strategy["variants_seen"]) == (1, 2)
    assert stats["pattern_order"] == ["observer-design", "composite-tree", "strategy-swap"]
    assert stats["points_known"] is False and observer["points_share"] is None
    assert stats["sittings_outdated"] == 1 and stats["years"] == ["2023", "2024"]
    assert stats["topic_shares"] == {
        "basis": "questions",
        "shares": {"behavioral": 0.75, "structural": 0.25},
    }
    assert stats["concepts"]["observer"]["sittings_seen"] == 2
    instances = {item["question"] for item in observer["instances"]}
    assert instances == {"ws23-a-1", "ws23-b-1", "ws22-1"}


def test_report_flags_targets_and_review_items_without_enforcing_them(content: ExamContent) -> None:
    report = exam_report(content)
    flags = {(item["item"], item["measure"]) for item in report["targets"]}
    assert ("mock:forecast-1", "estimated minutes vs duration") in flags
    assert ("mock:forecast-1", "points vs the real exam") in flags
    assert ("mock:forecast-1", "topic share gap (behavioral)") in flags
    # Every pattern now has practice, so only the unpatterned concept stays uncovered.
    assert report["uncovered_core"] == ["cohesion"]
    assert {item["question"] for item in report["review"]} == {"ws22-2", "ss19-1"}
    mock = report["blueprint"]["mocks"][0]
    assert mock["points"] == 18 and mock["novelty"] == {"variant": 1, "untested": 1}
    json.dumps(report)


def test_report_distinguishes_copied_numbers_from_reusable_rules(content: ExamContent) -> None:
    raw = content.model_dump(mode="json")
    pattern = raw["patterns"][0]
    drill = pattern["drill"][0]
    pattern["pitfalls"] = [
        {"situation": "Compare routes", "wrong": "First found", "right": "Cheapest", "why": ""}
    ]

    def warnings(reason: str, feedback: str) -> list:
        pattern["pitfalls"][0]["why"] = reason
        drill["explanation"] = feedback
        return [
            row
            for row in exam_report(ExamContent.model_validate(raw))["targets"]
            if row["measure"] == "numeric pitfall reused as drill feedback"
        ]

    repeated = warnings("The next route costs 7.", "The next route  costs 7.")
    assert len(repeated) == 1
    assert repeated[0]["item"] == f"pattern:{pattern['key']}"
    assert repeated[0]["value"] == [drill["key"]]
    assert not warnings("The next route costs 7.", "The next route costs 6.")
    assert not warnings("Compare both routes.", "Compare both routes.")


def test_blueprint_lists_each_topic_by_date_with_its_recurring_patterns(
    content: ExamContent,
) -> None:
    topics = exam_report(content)["blueprint"]["topics"]
    assert [topic["topic"] for topic in topics] == ["behavioral", "structural"]
    behavioral, structural = topics
    # Sittings run by date; the outdated retake is left out.
    assert [row["held"] for row in behavioral["sittings"]] == ["2023-02", "2024-02"]
    assert behavioral["last_seen"] == "2024-02" and structural["last_seen"] == "2023-02"
    parts = {
        item["pattern"]: (item["sittings_seen"], item["of"]) for item in behavioral["patterns"]
    }
    assert parts == {"observer-design": (2, 2), "strategy-swap": (1, 2)}
    # A sitting with an unmarked question has shares but no points.
    assert structural["sittings"][0]["points"] is None
    assert structural["sittings"][0]["share"] > 0


def test_a_mock_out_of_lecture_order_is_flagged(project: Path) -> None:
    raw = exam_document(project)
    in_order = exam_report(ExamContent.model_validate(raw))
    assert not any(item["measure"] == "topic order" for item in in_order["targets"])
    questions = raw["mocks"][0]["questions"]
    questions.reverse()
    flags = [
        item
        for item in exam_report(ExamContent.model_validate(raw))["targets"]
        if item["measure"] == "topic order"
    ]
    assert flags == [
        {
            "item": "mock:forecast-1",
            "measure": "topic order",
            "value": ["structural", "behavioral"],
            "target": ["behavioral", "structural"],
        }
    ]


def test_a_mock_missing_a_recurring_pattern_is_flagged(project: Path) -> None:
    raw = exam_document(project)
    measure = "recurring patterns not practised"
    full = exam_report(ExamContent.model_validate(raw))
    assert not any(item["measure"] == measure for item in full["targets"])
    # Observer design appears in both sittings; the strategy swap in only one. Naming it
    # after the main pattern is only a label, so it still counts as not practised.
    raw["mocks"][0]["questions"][0].update(
        patterns=["strategy-swap", "observer-design"], varies_from=["ws23-a-2"]
    )
    flags = [
        item
        for item in exam_report(ExamContent.model_validate(raw))["targets"]
        if item["measure"] == measure
    ]
    assert [(item["item"], item["value"]) for item in flags] == [
        ("mock:forecast-1", ["observer-design"])
    ]


def test_practice_sets_do_not_enter_the_exam_blueprint(project: Path) -> None:
    from tum_mcp.course.review.items import collect

    raw = exam_document(project)
    before = exam_report(ExamContent.model_validate(raw))
    practice = json.loads(json.dumps(raw["mocks"][0]))
    practice.update(key="core-practice", kind="practice", duration_minutes=1)
    del practice["instructions"]
    practice["questions"] = [practice["questions"][1]]
    practice["questions"][0].update(key="core-1", concepts=["cohesion"])
    raw["mocks"].append(practice)
    content = ExamContent.model_validate(raw)

    report = exam_report(content)

    assert report["blueprint"] == before["blueprint"]
    repeats = [t for t in report["targets"] if t["measure"] == "same task and inputs"]
    assert [(t["item"], t["value"]) for t in repeats] == [
        ("mock:core-practice/core-1", "mock:forecast-1/f1-2")
    ]
    assert [t for t in report["targets"] if t not in repeats] == before["targets"]
    assert report["uncovered_core"] == []
    assert report["practice"] == [{"key": "core-practice", "questions": 1, "points": 8.0}]
    rendered = render_exam(content)
    assert rendered["statistics"]["mock_exams"] == 1
    assert rendered["statistics"]["practice_sets"] == 1
    assert "duration_minutes" not in rendered["mocks"][1]
    assert rendered["mocks"][1]["kind"] == "practice"
    assert "exam/mock/core-practice/core-1" in collect(project, exam=content)


def test_workflow_from_names_a_pattern_that_lists_the_concept(project: Path) -> None:
    document = exam_document(project)
    pattern = document["patterns"][0]
    listed = pattern["concepts"][0]
    other = next(c for c in document["concepts"] if c["key"] not in pattern["concepts"])
    for concept in document["concepts"]:
        if concept["key"] in {listed, other["key"]}:
            concept["workflow_from"] = pattern["key"]
    with pytest.raises(ValueError, match="does not list it"):
        ExamContent.model_validate(document)
    other.pop("workflow_from")
    assert ExamContent.model_validate(document)


def test_one_line_fact_passes_but_a_method_without_steps_is_flagged(
    content: ExamContent,
) -> None:
    # A pattern merely listing a procedure no longer counts as its steps: only details or
    # workflow_from put steps in the entry.
    concept = next(
        concept
        for concept in content.concepts
        if any(concept.key in pattern.concepts for pattern in content.patterns)
    )
    bare = {"formula": None, "trigger": None, "pitfall": None, "details": ()}
    fact = concept.model_copy(update={**bare, "kind": "fact"})
    method = concept.model_copy(update={**bare, "kind": "procedure", "workflow_from": None})
    measures = {
        kind: {
            flag["measure"]
            for flag in exam_report(
                content.model_copy(
                    update={
                        "concepts": tuple(
                            item if c.key == concept.key else c for c in content.concepts
                        )
                    }
                )
            )["targets"]
            if flag["item"] == f"concept:{concept.key}"
        }
        for kind, item in (("fact", fact), ("method", method))
    }
    assert "procedure entry without steps" not in measures["fact"]
    assert "procedure entry without steps" in measures["method"]


def test_layout_is_deterministic_layered_and_non_overlapping(content: ExamContent) -> None:
    first, second = layout(content), layout(content)
    assert first == second
    nodes = {node["key"]: node for node in first["nodes"]}
    assert set(nodes) == {"observer", "loose-coupling", "strategy", "composite", "decorator"}
    assert nodes["loose-coupling"]["depth"] == 0 and nodes["observer"]["depth"] == 1
    assert nodes["decorator"]["depth"] == 0
    regions = first["regions"]
    assert [region["topic"] for region in regions] == ["behavioral", "structural"]
    # Each idea sits inside its topic's region, below the title band, and regions never overlap.
    for one, other in zip(regions, regions[1:], strict=False):
        assert one["x"] + one["width"] <= other["x"] or one["y"] + one["height"] <= other["y"]
    rows: dict[tuple[int, int], list[int]] = {}
    for node in first["nodes"]:
        rows.setdefault((node["column"], node["y"]), []).append(node["x"])
        box = regions[node["column"]]
        assert box["x"] <= node["x"] and node["x"] + NODE_WIDTH <= box["x"] + box["width"]
        assert box["y"] + first["header"] <= node["y"]
        assert node["y"] + first["node_height"] <= box["y"] + box["height"] <= first["height"]
    for xs in rows.values():
        xs.sort()
        assert all(
            right - left >= NODE_WIDTH + NODE_GAP for left, right in zip(xs, xs[1:], strict=False)
        )
    assert first["overview"]["links"] == []


def test_a_wrapped_band_keeps_a_link_clear_of_other_cards() -> None:
    # A pilot map wrapped four first-row ideas into two rows and drew an arrow through the
    # second row; the idea with a link below now sits in the band's last row.
    from importlib.resources import files

    exam = json.loads((files("tum_mcp") / "bundled/course_app/example/exam.json").read_bytes())
    for concept in exam["concepts"]:
        if concept["key"] in {"operation-costs", "removal-matrix"}:
            concept["on_map"] = True
    nodes = {node["key"]: node for node in layout(ExamContent.model_validate(exam))["nodes"]}
    source, target = nodes["fifo"], nodes["queue"]
    assert source["depth"] == 0 and target["depth"] == 1
    between = [
        key
        for key, node in nodes.items()
        if node["column"] == source["column"] and source["y"] < node["y"] < target["y"]
    ]
    assert between == []


def test_changed_sources_mark_only_dependent_items_stale(tmp_path: Path) -> None:
    root = exam_project(tmp_path)
    content = ExamContent.model_validate(exam_document(root))
    assert stale_exam(root, load_state(root), content) == ()
    (root / "materials/exams/material-exam-ws22-upload.pdf").write_bytes(pdf_bytes(["Edited"]))
    assert stale_exam(root, load_state(root), content) == ("variant:ws22-a",)


def test_cheatsheet_typed_math_and_slash_quotients_are_prompts(content: ExamContent) -> None:
    # The FAI pilot typed λ and ≥ into pitfalls and wrote displayed quotients with slashes;
    # nothing reported either. Units and derivatives keep their slash.
    from tum_mcp.course.checks.report import slash_quotients
    from tum_mcp.course.content.exam_data import sheet_flags

    concept = next(c for c in content.concepts if c.formula)
    typed = concept.model_copy(
        update={
            "pitfall": "Only for λ > 0.",
            "formula": concept.formula.model_copy(update={"latex": "v = d/n"}),
            "line": "Speed: \\(v = d/n\\).",
        }
    )
    changed = content.model_copy(
        update={"concepts": tuple(typed if c.key == concept.key else c for c in content.concepts)}
    )
    flags = {(f["item"], f["flag"]) for f in sheet_flags(changed)}
    assert (f"concept:{concept.key}", "sheet_plain_math") in flags
    assert (f"concept:{concept.key}", "slash_quotient") in flags
    assert (f"concept:{concept.key}", "line_repeats_formula") in flags
    assert slash_quotients(r"v = 3\,\mathrm{m/s},\quad \frac{d}{dx} = d/dx") == []


def test_entry_meanings_and_prose_prompts_for_non_formula_entries(content: ExamContent) -> None:
    # The FAI pilot typed its variable meanings as a dense sentence beside a table, and nothing
    # reported it; a non-formula entry had no way to list them.
    from tum_mcp.course.content.exam_data import sheet_flags
    from tum_mcp.course.content.study import Symbol, TextBlock

    concept = next(c for c in content.concepts if not c.formula)
    source = concept.sources[0].key
    legend = TextBlock(
        kind="text",
        sources=(source,),
        paragraphs=(
            "\\(b\\): maximum branching, \\(d\\): shallowest goal depth. These bounds assume "
            "\\(b \\ge 2\\). Memory bounds assume tree search. Here c is any step cost.",
        ),
    )
    data = concept.model_dump(mode="json") | {"details": [legend.model_dump(mode="json")]}
    listed = Concept.model_validate(
        data | {"symbols": [{"symbol": "\\(b\\)", "meaning": "maximum branching factor"}]}
    )
    assert listed.symbols == (Symbol(symbol="\\(b\\)", meaning="maximum branching factor"),)
    with pytest.raises(ValueError, match="does not appear"):
        Concept.model_validate(data | {"symbols": [{"symbol": "\\(q\\)", "meaning": "x"}]})
    changed = content.model_copy(
        update={"concepts": tuple(listed if c.key == concept.key else c for c in content.concepts)}
    )
    flags = {f["flag"] for f in sheet_flags(changed) if f["item"] == f"concept:{concept.key}"}
    assert {"sheet_dense_paragraph", "prose_legend"} <= flags


def test_a_workflow_that_mostly_shows_no_rule_is_flagged(content: ExamContent) -> None:
    def rules(exam: ExamContent) -> set[str]:
        return {f["item"] for f in exam_item_flags(exam) if f["flag"] == "bare_rules"}

    pattern = next(p for p in content.patterns if all(s.apply or s.cases for s in p.workflow))
    assert f"exam/pattern/{pattern.key}" not in rules(content)
    bare = pattern.model_copy(
        update={"workflow": tuple(s.model_copy(update={"apply": None}) for s in pattern.workflow)}
    )
    others = tuple(p for p in content.patterns if p.key != pattern.key)
    stripped = content.model_copy(update={"patterns": (bare, *others)})
    assert f"exam/pattern/{pattern.key}" in rules(stripped)


@pytest.mark.parametrize(
    "rules",
    [
        "For DFS completeness, look for an infinite branch. If costs differ, use UCS.",
        "Tree treated uniformly: Composite. Swap an algorithm: Strategy.",
    ],
)
def test_a_step_hiding_cases_in_its_apply_is_flagged(content: ExamContent, rules: str) -> None:
    def hidden(exam: ExamContent) -> list[dict]:
        return [f for f in exam_item_flags(exam) if f["flag"] == "hidden_cases"]

    pattern = content.patterns[0]
    step = next(s for s in pattern.workflow if s.apply and not s.cases)
    assert hidden(content) == []
    mixed = step.model_copy(update={"apply": step.apply.model_copy(update={"text": rules})})
    workflow = tuple(mixed if s is step else s for s in pattern.workflow)
    changed = pattern.model_copy(update={"workflow": workflow})
    flagged = content.model_copy(update={"patterns": (changed, *content.patterns[1:])})
    assert [f["item"] for f in hidden(flagged)] == [f"exam/pattern/{pattern.key}"]


def test_partial_variant_and_mock_preserve_shared_inputs_and_flag_repeats(project: Path) -> None:
    from material_fixture import with_guided_paper

    document = with_guided_paper(exam_document(project))
    variant = document["sittings"][0]["variants"][0]
    variant["total_points"] = 99
    shared = variant["questions"][0]["statement"][0]
    variant["contexts"] = [{"key": "parent", "blocks": [shared]}]
    variant["questions"][1]["context"] = "parent"
    mock = document["mocks"][0]
    mock["questions"].append(dict(mock["questions"][0], key="another", number="3"))
    content = ExamContent.model_validate(document)
    rendered = render_exam(content)["sittings"][0]["variants"][0]
    assert "contexts" not in rendered
    assert rendered["questions"][1]["context_count"] == 1
    assert rendered["questions"][1]["statement"][0] == rendered["questions"][0]["statement"][0]
    measures = [item["measure"] for item in exam_report(content)["targets"]]
    assert "same task and inputs" in measures
    assert "check choices and bonus marks against printed total" in measures


def test_timeline_counts_variants_without_the_topic_as_zero(project: Path) -> None:
    document = exam_document(project)
    sitting = document["sittings"][0]
    first = sitting["variants"][1]["questions"][0]
    first.update(patterns=["composite-tree"], points=8)
    report = exam_report(ExamContent.model_validate(document))
    topic = next(t for t in report["blueprint"]["topics"] if t["topic"] == "structural")
    row = next(r for r in topic["sittings"] if r["sitting"] == sitting["key"])
    assert row["variants_seen"] == 1 and row["variants_counted"] == 2
    assert row["share"] == round(first["points"] / 18 / 2, 4)


def test_reused_questions_keep_paper_findings(project: Path) -> None:
    from material_fixture import with_guided_paper

    from tum_mcp.course.review.loop import load

    document = with_guided_paper(exam_document(project))
    variant = document["sittings"][0]["variants"][0]
    question = variant["questions"][0]
    issue = {
        "item": f"exam/paper/{variant['key']}/{question['key']}#statement",
        "flag": "graph_as_table",
        "detail": "Restore the drawing.",
    }
    context = load(
        project,
        exam=ExamContent.model_validate(document),
        precomputed_flags={"exam_block": [issue]},
        run_answers=False,
    )
    for pattern in question["patterns"]:
        assert issue in context.flags_by_item.get(f"exam/pattern/{pattern}", [])


def test_legacy_mock_choices_open_but_missing_options_hold_review(project: Path) -> None:
    from tum_mcp.course.content.exam_data import practice_flags
    from tum_mcp.course.review.models import INVARIANT_FLAGS

    document = exam_document(project)
    question = document["mocks"][0]["questions"][0]
    question["format"] = "choice"

    def missing():
        return any(
            f["flag"] == "missing_choices"
            for f in practice_flags(ExamContent.model_validate(document))
        )

    assert missing()
    assert "missing_choices" in INVARIANT_FLAGS
    question["printed_options"] = ["A. Publisher", "B. Reader"]
    assert not missing()
