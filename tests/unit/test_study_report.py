import json
import re
from copy import deepcopy
from importlib.resources import files
from pathlib import Path

import pytest
from pydantic import JsonValue, ValidationError

from tum_mcp.course.checks import report
from tum_mcp.course.checks.report import arithmetic_errors, quality_flags
from tum_mcp.course.content.exercises import ExerciseContent
from tum_mcp.course.content.study import StudyContent

FIXTURES = Path(__file__).parents[1] / "fixtures"


def study() -> dict:
    return json.loads((FIXTURES / "course_app/content.json").read_bytes())


def exercises() -> dict:
    return json.loads((FIXTURES / "exercises.json").read_bytes())


@pytest.mark.parametrize(
    ("field", "text", "matched"),
    [
        ("statement", "In the table below, enter both distances.", ""),
        ("statement", "Use the lecture notes (figure 2) to find the edge.", ""),
        ("statement", "The lecture notes that the bound is strict.", "The lecture notes"),
        ("statement", "The lecture gives the following problem.", "The lecture gives"),
        ("statement", "This problem was uploaded by a tutor.", "uploaded by"),
        ("hint", "The lecture checks the goal first.", "The lecture checks"),
        ("check", "The lecture explains this update.", "The lecture explains"),
        ("solution", "This answer was imported from the draft.", "imported from"),
    ],
)
def test_exercise_prose_distinguishes_source_instructions_from_narration(
    field: str, text: str, matched: str
) -> None:
    payload = exercises()
    record = payload["sets"][0]["exercises"][0]
    if field == "statement":
        record["statement"][0]["paragraphs"] = [text]
    elif field == "hint":
        record["steps"][0]["hints"] = [text]
    elif field == "check":
        step = next(s for s in record["steps"] if s["check"]["kind"] == "self_check")
        step["check"]["model_answer"][0]["paragraphs"] = [text]
    else:
        record["solution"]["answers"][0]["blocks"][0]["paragraphs"] = [text]
    content = ExerciseContent.model_validate(payload)

    flags = [
        str(flag["detail"])
        for flag in quality_flags(None, content)
        if flag["flag"] == "meta_reference" and flag["item"] == record["key"]
    ]
    if matched:
        (detail,) = flags
        assert field in detail
        assert matched in detail
    else:
        assert flags == []


@pytest.mark.parametrize(
    ("name", "stage", "marks"),
    [
        (
            "Search",
            {
                "kind": "diagram",
                "layout": "tree",
                "description": "The search input.",
                "nodes": [{"key": "a", "label": "A"}, {"key": "b", "label": "B"}],
                "edges": [{"start": "a", "end": "b", "directed": True}],
            },
            [{"active": ["a"]}, {"active": ["b"]}],
        ),
        (
            "Derivation",
            {"kind": "derivation", "groups": [{"lines": [{"latex": "1+1"}, {"latex": "2"}]}]},
            [{"shown": 1}, {"shown": 2}],
        ),
    ],
)
def test_report_and_lint_hold_source_states_and_phase_gaps(
    tmp_path: Path, name: str, stage: dict, marks: list[dict]
) -> None:
    from types import SimpleNamespace

    from tum_mcp.course.checks.plans import Plan
    from tum_mcp.course.cli import lint_item
    from tum_mcp.course.review.models import INVARIANT_FLAGS

    value = study()
    unit = value["units"][0]
    block = {
        "key": "process",
        "kind": "walkthrough",
        "sources": [unit["sources"][0]["key"]],
        "stage": stage,
        "steps": [
            {"action": "Prepare.", "why": "Use the input.", "subgoal": "Prepare"} | marks[0],
            {"action": "Compute.", "why": "Apply the rule.", "subgoal": "Compute"} | marks[1],
        ],
    }
    unit["blocks"] = [block]
    current = Plan.model_validate(
        {
            "item": f"study/{unit['key']}",
            "concepts": [
                {
                    "name": name,
                    "kind": "algorithm",
                    "instance": "Compute the stated input.",
                    "blocks": ["process"],
                    "example": {
                        "origin": "source",
                        "source": unit["sources"][0]["key"],
                        "pages": "1-3",
                        "shows": "The source run.",
                        "endpoint": "Its computed result.",
                        "block": "process",
                        "states": 3,
                        "phases": ["Prepare", "Compute"],
                    },
                }
            ],
        }
    )
    path = tmp_path / f".tum-mcp/plans/{current.item}.json"
    path.parent.mkdir(parents=True)
    for count, grouped, states, expected in [
        (2, True, None, {"source_states_missing"}),
        (2, True, 3, {"source_states_missing"}),
        (3, False, 3, {"source_phases_missing"}),
        (4, True, 3, set()),
    ]:
        planned = current.model_dump(mode="json")
        if states is None:
            planned["concepts"][0]["example"].pop("states")
        else:
            planned["concepts"][0]["example"]["states"] = states
        path.write_text(json.dumps(planned))
        block["steps"] = [block["steps"][0]] + [
            {"action": "Compute.", "why": "Apply the rule.", "subgoal": "Compute"} | marks[1]
            for _ in range(count - 1)
        ]
        if not grouped:
            block["steps"][-1].pop("subgoal")
        content = StudyContent.model_validate(value)
        found = [
            flag
            for flag in quality_flags(content, None, root=tmp_path)
            if flag["flag"] in {"source_states_missing", "source_phases_missing"}
        ]
        assert {flag["flag"] for flag in found} == expected
        assert all(flag["item"] == f"{unit['key']}/process" for flag in found)
        assert all(flag["flag"] in INVARIANT_FLAGS for flag in found)
        context = SimpleNamespace(
            flags_by_item={current.item: found},
            items={current.item: SimpleNamespace(value=unit)},
            answer_keys=[],
        )
        assert lint_item(tmp_path, context, current.item, None)["passed"] is (not expected)


def test_walkthrough_quality_signals_and_visibility_boundaries() -> None:
    catalogue = json.loads((files("tum_mcp") / "bundled/exemplars/blocks.json").read_bytes())
    value = study()
    unit = value["units"][0]
    source = unit["sources"][0]["key"]
    walk = deepcopy(catalogue["walkthrough-tree"])
    walk.update(key="trace", sources=[source])
    walk["steps"] = [
        {
            "action": "Start.",
            "why": r"Use \(A\).",
            "visible_nodes": ["a"],
            "node_values": {"a": "1"},
        },
        {"action": "Next.", "why": "use $A$.", "visible_nodes": ["a", "b"]},
        {"action": "Finish.", "why": r"USE \[A\].", "visible_nodes": ["b"]},
    ]
    diagram = deepcopy(catalogue["diagram-tree"])
    diagram.update(key="input", sources=[source])
    trace = {
        "kind": "table",
        "key": "trace-table",
        "sources": [source],
        "caption": "Search trace",
        "columns": ["Step number", "Frontier state"],
        "rows": [["1", "A"], ["2", "B"], ["3", "C"]],
    }
    unit["blocks"] = [diagram, walk, trace]
    flags = quality_flags(StudyContent.model_validate(value), None)
    relevant = [
        f
        for f in flags
        if f["flag"]
        in {
            "untitled_opening",
            "duplicate_stage",
            "trace_as_table",
            "repeated_step_reason",
            "dropped_node_value",
        }
    ]
    assert [f["flag"] for f in relevant].count("dropped_node_value") == 1
    assert {f["flag"] for f in relevant} == {
        "untitled_opening",
        "duplicate_stage",
        "trace_as_table",
        "repeated_step_reason",
        "dropped_node_value",
    }
    assert next(f["item"] for f in relevant if f["flag"] == "dropped_node_value") == (
        f"{unit['key']}/trace"
    )


def test_a_long_trace_whose_instance_is_not_on_screen_is_flagged() -> None:
    # RtS scheduling (F1): the EDD, EDF and Bratley traces ran without ever showing their
    # task set, so a student could not follow the first step.
    catalogue = json.loads((files("tum_mcp") / "bundled/exemplars/blocks.json").read_bytes())
    value = study()
    unit = value["units"][0]
    source = unit["sources"][0]["key"]
    opener = {
        "kind": "text",
        "title": "Earliest due date",
        "sources": [source],
        "paragraphs": ["Run the task whose deadline comes first."],
    }
    trace = {
        "kind": "walkthrough",
        "key": "edd-trace",
        "title": "EDD on five tasks",
        "sources": [source],
        "steps": [
            {"action": f"Run task {n}.", "why": f"Task {n} has the earliest deadline left."}
            for n in range(1, 6)
        ],
    }
    task_set = {
        "kind": "table",
        "sources": [source],
        "caption": "The task set",
        "columns": ["Task", "Computation time", "Deadline"],
        "rows": [[f"\\(J_{n}\\)", str(n), str(2 * n)] for n in range(1, 6)],
    }
    other_case = {
        "kind": "example",
        "sources": [source],
        "given": ["Two tasks with deadlines 3 and 5."],
        "steps": ["Run the task with deadline 3 first."],
        "result": "Both deadlines are met.",
    }

    def flagged(*blocks: dict) -> bool:
        unit["blocks"] = list(blocks)
        flags = quality_flags(StudyContent.model_validate(value), None)
        return f"{unit['key']}/edd-trace" in {
            f["item"] for f in flags if f["flag"] == "trace_without_inputs"
        }

    assert flagged(opener, trace)
    # Another worked case is not this trace's instance.
    assert flagged(opener, other_case, trace)
    # The task set right before the trace, or just before its section opens, is on screen.
    assert not flagged(opener, task_set, trace)
    assert not flagged(task_set, opener, trace)
    # A definition shows no heading, so the task set stays in view, whatever its title.
    remark = {"kind": "text", "sources": [source], "paragraphs": ["Read the deadlines first."]}
    bound = {
        "kind": "definition",
        "title": "Utilisation",
        "term": "Utilisation",
        "statement": "The share of time the tasks need.",
        "sources": [source],
    }
    assert not flagged(opener, task_set, remark, bound, trace)
    assert not flagged(opener, task_set, remark, bound | {"title": "Utilisation bound"}, trace)
    # A short run is not a trace that needs its instance first.
    five = trace["steps"]
    trace["steps"] = trace["steps"][:4]
    assert not flagged(opener, trace)
    # Gate review: a variant is a trace of its own; a long one needs the instance too.
    variant = {
        "label": "LLF",
        "steps": [{**step, "action": f"Pick {step['action']}"} for step in five],
    }
    trace.update(steps=five[:2], label="EDD", contrast="LLF runs longer.", variant=variant)
    assert flagged(opener, trace)
    trace["steps"] = five[:4]
    for extra in ("label", "contrast", "variant"):
        del trace[extra]
    # A graph stage shows its instance only if the first step reveals every node; revealing
    # some is a search tree being built.
    stage = deepcopy(catalogue["walkthrough-tree"]["stage"])
    building = {"action": "Expand A.", "why": "A is the root.", "visible_nodes": ["a"]}
    grown = {"action": "Expand B.", "why": "B is next.", "visible_nodes": ["a", "b"]}
    trace.update(stage=stage, steps=[building, *[grown] * 4])
    assert flagged(opener, trace)
    trace["steps"] = [grown] * 5
    assert not flagged(opener, trace)
    # Gate review: a plot stage whose first step draws no series shows empty axes.
    plot = deepcopy(catalogue["stage-plot"]) | {"series": deepcopy(catalogue["plot"]["series"])}
    empty = {"action": "Set up the axes.", "why": "Nothing is drawn yet.", "series": []}
    drawn = {"action": "Draw the cost.", "why": "It grows with depth.", "series": ["cost"]}
    trace.update(stage=plot, steps=[empty, *[drawn] * 4])
    assert flagged(opener, trace)
    trace["steps"] = [drawn] * 5
    assert not flagged(opener, trace)
    # A step without its own list draws the stage's series: none on a stage without any.
    bare = {"action": "Set up the axes.", "why": "Nothing is drawn yet."}
    trace.update(stage=deepcopy(catalogue["stage-plot"]), steps=[bare] * 5)
    assert flagged(opener, trace)
    trace.update(stage=plot)
    assert not flagged(opener, trace)
    # Layers are an SVG drawing's: an image stage shows whole from step 1 whatever they say.
    image = {"kind": "figure", "image": "figures/map.png", "alt": "A map of the cities."}
    trace.update(stage=image, steps=[{**bare, "layers": []}] * 5)
    assert not flagged(opener, trace)


def test_walkthrough_variant_is_checked_as_a_separate_run() -> None:
    catalogue = json.loads((files("tum_mcp") / "bundled/exemplars/blocks.json").read_bytes())
    value = study()
    unit = value["units"][0]
    walk = deepcopy(catalogue["walkthrough-tree"])
    walk.update(key="trace", sources=[unit["sources"][0]["key"]])
    walk["label"] = "Primary"
    walk["contrast"] = "The variant starts with a different move."
    walk["variant"] = {
        "label": "Variant",
        "steps": [
            {"action": "Start.", "why": "Same reason.", "node_values": {"a": "1"}},
            {"action": "Expand.", "why": "Same reason."},
            {"action": "Pop M, then L.", "why": "Same reason."},
        ],
    }
    unit["blocks"].append(walk)
    flags = quality_flags(StudyContent.model_validate(value), None)
    found = [f["flag"] for f in flags if f["item"] == f"{unit['key']}/trace"]
    assert found.count("repeated_step_reason") == 1
    assert found.count("dropped_node_value") == 1
    assert found.count("merged_step_operations") == 1


@pytest.mark.parametrize(
    "action, flagged",
    [
        ("Pop leaf O, then leaf N.", True),
        ("Pop M; then L.", True),
        ("Pop O. Then pop N.", True),
        ("Subtract three, then divide by two.", True),
        ("Advance one tick; then advance the next.", True),
        ("Apply the row operation. Then swap the rows.", True),
        ("Check the stack. If empty, then stop.", False),
        ("If the limit is reached, then cut off.", False),
        ("If the limit is reached; then cut off.", False),
        ("If the time exceeds 0.5, then stop.", False),
        ("If the limit is reached, or the queue is empty, then cut off.", False),
        ("If the limit is reached, then cut off; then pop N.", True),
        ("Check if the stack is empty, then pop N.", True),
        ("Expand A and push B, C.", False),
        ("Apply one row operation to all entries.", False),
        ("Then pop O.", False),
        ("Pop O.", False),
    ],
)
def test_merged_operations_flag_preserves_atomic_and_conditional_actions(
    action: str, flagged: bool
) -> None:
    value = study()
    unit = value["units"][0]
    unit["blocks"] = [
        {
            "kind": "walkthrough",
            "key": "process",
            "sources": [unit["sources"][0]["key"]],
            "steps": [
                {"action": "Start.", "why": "Use the given initial state."},
                {"action": action, "why": "Apply the process rule."},
            ],
        }
    ]

    flags = quality_flags(StudyContent.model_validate(value), None)

    merged = [flag for flag in flags if flag["flag"] == "merged_step_operations"]
    assert [flag["item"] for flag in merged] == ([f"{unit['key']}/process"] if flagged else [])


@pytest.mark.parametrize("show_all", ["hidden", "default", "variant"])
def test_graph_stage_nodes_must_be_shown_in_a_step(show_all: str) -> None:
    catalogue = json.loads((files("tum_mcp") / "bundled/exemplars/blocks.json").read_bytes())
    value = study()
    unit = value["units"][0]
    walk = deepcopy(catalogue["walkthrough-tree"])
    walk.update(key="trace", sources=[unit["sources"][0]["key"]])
    walk["stage"]["nodes"].append({"key": "c", "label": "C"})
    walk["stage"]["edges"].append({"start": "b", "end": "c", "directed": True})
    walk["steps"] = [
        {"action": "Start.", "why": "Begin at A.", "visible_nodes": ["a"]},
        {"action": "Cut off.", "why": "B reaches the limit.", "visible_nodes": ["a", "b"]},
    ]
    if show_all == "default":
        walk["steps"][-1].pop("visible_nodes")
    if show_all == "variant":
        walk.update(label="Primary", contrast="The variant reveals the cut-off branch.")
        walk["variant"] = {
            "label": "Variant",
            "steps": [
                {"action": "Start at A.", "why": "A is initial.", "visible_nodes": ["a"]},
                {"action": "Reveal C.", "why": "C is cut off.", "visible_nodes": ["a", "b", "c"]},
            ],
        }
    unit["blocks"] = [walk]
    flags = quality_flags(StudyContent.model_validate(value), None)
    hidden = [flag for flag in flags if flag["flag"] == "never_shown_nodes"]
    assert bool(hidden) is (show_all == "hidden")
    if hidden:
        from tum_mcp.course.review.models import INVARIANT_FLAGS

        assert "never_shown_nodes" in INVARIANT_FLAGS
        assert hidden[0]["item"] == f"{unit['key']}/trace"


@pytest.mark.parametrize(
    "flag, owner",
    [
        ("repeated_step_reason", "intuition.reasons"),
        ("merged_step_operations", "representation.process_shown"),
    ],
)
def test_walkthrough_signals_require_judgment_without_lowering_the_teaching_bar(
    flag: str, owner: str
) -> None:
    from tum_mcp.course.review import registry
    from tum_mcp.course.review.models import INVARIANT_FLAGS, RULED_FLAGS

    assert RULED_FLAGS[flag] == owner
    assert flag not in INVARIANT_FLAGS
    check = registry.checks()[owner]
    assert check.default_fail and check.teaching


@pytest.mark.parametrize(
    "reasons, flagged",
    [
        (["B is a leaf.", "C is a leaf.", "D is a leaf."], True),
        (
            ["Tile 1 moves to its goal.", "Tile 2 moves to its goal.", "Tile 3 moves to its goal."],
            True,
        ),
        (
            [
                "Sample 1 follows the reaction rule.",
                "Sample 2 follows the reaction rule.",
                "Sample 3 follows the reaction rule.",
            ],
            True,
        ),
        (
            [
                "Article 4 satisfies the legal test.",
                "Article 5 satisfies the legal test.",
                "Article 6 satisfies the legal test.",
            ],
            True,
        ),
        (["B is a leaf.", "C is a leaf."], False),
        (
            [
                "Tile 1: |2-0| + |1-2| = 3.",
                "Tile 2: |1-0| + |0-0| = 1.",
                "Tile 3: |1-2| + |0-2| = 3.",
            ],
            False,
        ),
        (
            [
                r"Sample 1: \(2 \cdot 3 = 6\) mol by the reaction ratio.",
                r"Sample 2: \(4 \cdot 3 = 12\) mol by the reaction ratio.",
                r"Sample 3: \(5 \cdot 3 = 15\) mol by the reaction ratio.",
            ],
            False,
        ),
        (
            [
                "Article 4 applies because the seller is a business.",
                "Article 5 fails because the buyer is acting professionally.",
                "Article 6 is excluded by the signed waiver.",
            ],
            False,
        ),
    ],
)
def test_repeated_reason_threshold_keeps_distinct_working(
    reasons: list[str], flagged: bool
) -> None:
    catalogue = json.loads((files("tum_mcp") / "bundled/exemplars/blocks.json").read_bytes())
    value = study()
    unit = value["units"][0]
    walk = deepcopy(catalogue["walkthrough-tree"])
    walk.update(key="trace", sources=[unit["sources"][0]["key"]])
    walk["steps"] = [{"action": "Expand.", "why": why} for why in reasons]
    unit["blocks"] = [walk]
    flags = quality_flags(StudyContent.model_validate(value), None)
    assert any(flag["flag"] == "repeated_step_reason" for flag in flags) is flagged


def test_trace_table_is_not_flagged_in_question_context() -> None:
    value = study()
    unit = value["units"][0]
    source = unit["sources"][0]["key"]
    unit["questions"][0]["blocks"] = [
        {
            "kind": "table",
            "sources": [source],
            "caption": "Trace",
            "columns": ["Iteration", "Queue"],
            "rows": [["1", "A"], ["2", "B"], ["3", "C"]],
        }
    ]
    assert "trace_as_table" not in {
        f["flag"] for f in quality_flags(StudyContent.model_validate(value), None)
    }


@pytest.mark.parametrize(
    "columns,rows,flagged",
    [
        (
            ["Iteration", "Estimate", "Residual"],
            [["1", "2", "1"], ["2", "1.5", ".25"], ["3", "1.4", ".04"]],
            True,
        ),
        (
            ["Step", "Established facts", "Applicable provision"],
            [
                ["1", "Offer", "Formation"],
                ["2", "Acceptance", "Formation"],
                ["3", "Breach", "Remedy"],
            ],
            True,
        ),
        (
            ["Phase", "Molecular state"],
            [["Binding", "Bound"], ["Catalysis", "Intermediate"], ["Release", "Free"]],
            True,
        ),
        (["Time", "Temperature"], [["0", "20"], ["1", "21"], ["2", "22"]], False),
        (
            ["Method", "State"],
            [["Explicit", "Known"], ["Implicit", "Solved"], ["Mixed", "Both"]],
            False,
        ),
        (
            ["Step", "Instruction"],
            [["1", "Read the claim"], ["2", "Identify the rule"], ["3", "State the conclusion"]],
            False,
        ),
        (["Iteration", "Estimate"], [["1", "2"], ["2", "1.5"]], False),
        (["Step", "State"], [["1", "Same"], ["2", "Same"], ["3", "Same"]], False),
    ],
)
def test_process_table_signal_distinguishes_states_from_observations_and_instructions(
    columns: list[str], rows: list[list[str]], flagged: bool
) -> None:
    value = study()
    unit = value["units"][0]
    unit["blocks"] = [
        {
            "kind": "table",
            "key": "process",
            "title": "Working",
            "sources": [unit["sources"][0]["key"]],
            "caption": "Successive records",
            "columns": columns,
            "rows": rows,
        }
    ]
    found = quality_flags(StudyContent.model_validate(value), None)
    assert any(flag["flag"] == "trace_as_table" for flag in found) is flagged


@pytest.mark.parametrize(
    "stage,steps",
    [
        (
            {
                "kind": "table",
                "caption": "Mass balance",
                "columns": ["Species", "Moles"],
                "rows": [["Reactant", "2"], ["Product", "4"]],
            },
            [
                {"action": "Record reactant.", "why": "The input is two moles.", "shown": 1},
                {"action": "Record product.", "why": "The ratio doubles it.", "shown": 2},
            ],
        ),
        (
            {"kind": "code", "language": "python", "code": "state = 'ready'\nstate = 'done'"},
            [
                {"action": "Initialize.", "why": "No request has run.", "lines": "1"},
                {"action": "Complete.", "why": "The request returned.", "lines": "2"},
            ],
        ),
    ],
)
def test_reused_stages_are_ruled_on_across_representations(
    stage: dict[str, JsonValue], steps: list[dict[str, JsonValue]]
) -> None:
    value = study()
    unit = value["units"][0]
    sources = [unit["sources"][0]["key"]]
    static = stage | {"key": "reference", "title": "Input", "sources": sources}
    if stage["kind"] == "code":
        static["explanation"] = "The object's lifecycle."
    walk = {
        "kind": "walkthrough",
        "key": "worked",
        "sources": sources,
        "stage": stage,
        "steps": steps,
    }
    unit["blocks"] = [static, walk, walk | {"key": "replayed"}]
    found = quality_flags(StudyContent.model_validate(value), None)
    assert {str(flag["flag"]) for flag in found} >= {"duplicate_stage", "repeated_example"}
    assert any(
        flag["flag"] == "duplicate_stage" and flag["item"] == f"{unit['key']}/replayed"
        for flag in found
    )
    # A different input on the same representation is a comparison, not a fragmented run.
    other_stage = deepcopy(stage)
    if stage["kind"] == "table":
        other_stage["rows"] = [["Reactant", "3"], ["Product", "6"]]
    else:
        other_stage["code"] = "state = 'waiting'\nstate = 'cancelled'"
    unit["blocks"] = [walk, walk | {"key": "other-input", "stage": other_stage}]
    found = quality_flags(StudyContent.model_validate(value), None)
    assert "duplicate_stage" not in {flag["flag"] for flag in found}
    unit["blocks"] = [walk]
    found = quality_flags(StudyContent.model_validate(value), None)
    assert not {str(flag["flag"]) for flag in found} & {"duplicate_stage", "repeated_example"}


@pytest.mark.parametrize("verb", ["points", "marks", "refers"])
def test_meta_reference_includes_indirect_lecture_verbs(verb: str) -> None:
    value = study()
    value["units"][0]["blocks"][0]["paragraphs"] = [f"The lecture {verb} to this case."]
    assert "meta_reference" in {
        f["flag"] for f in quality_flags(StudyContent.model_validate(value), None)
    }


def test_a_graph_walkthrough_cannot_change_only_its_text() -> None:
    from importlib.resources import files

    value = json.loads((files("tum_mcp") / "bundled/course_app/example/content.json").read_bytes())
    unit = value["units"][0]
    graph = next(b for b in unit["blocks"] if b.get("key") == "walkthrough-graph")
    graph.pop("variant", None)
    graph.pop("label", None)
    graph.pop("contrast", None)
    for step in graph["steps"]:
        for mark in ("active", "frontier", "visited", "edges"):
            step.pop(mark, None)
    content = StudyContent.model_validate(value)
    assert any(flag["flag"] == "static_walkthrough" for flag in quality_flags(content, None))

    graph["steps"][0]["active"] = [graph["stage"]["nodes"][0]["key"]]
    graph["steps"][1]["active"] = [graph["stage"]["nodes"][1]["key"]]
    assert not any(
        flag["flag"] == "static_walkthrough"
        for flag in quality_flags(StudyContent.model_validate(value), None)
    )


def test_arithmetic_in_prose_is_recomputed_outside_math_and_code() -> None:
    # The MDP return that a generated lesson once stated as 4.5.
    assert arithmetic_errors("B returns 1 + 0.5 × 6 = 4.5 in total.") == [
        "1 + 0.5 × 6 = 4.5 (computes to 4)"
    ]
    assert arithmetic_errors("B returns 1 + 0.5 × 6 = 4, less than 5.") == []
    assert arithmetic_errors(r"Code `2*2 = 5` stays unread.") == []
    assert arithmetic_errors(r"Continue gives \(1 + 0.5 \times 3 = 2.5\).") == []
    assert arithmetic_errors(r"Continue gives \(1 + 0.5 \times 3 = 3.5\).") != []
    assert arithmetic_errors("Lecture 2 = slides 1-8 and 200 × 0.8 = 160.") == []
    assert arithmetic_errors("Party: 0.6×(−100)+0.4×500 = 140.") == []
    assert arithmetic_errors("Party: 0.6×(−100)+0.4×500 = 150.") != []


def test_flags_point_at_dense_prose_unanswered_tables_and_large_steps() -> None:
    # Given a lesson paragraph of one long run-on and a step whose table Compare never answers.
    content = study()
    content["units"][0]["blocks"][0]["paragraphs"] = ["Word " * 130]
    payload = exercises()
    step = payload["sets"][0]["exercises"][0]["steps"][0]
    step["blocks"] = [
        {
            "kind": "table",
            "title": "Cases",
            "sources": [],
            "caption": "Fill in each case",
            "columns": ["Case", "Cost"],
            "rows": [["Via A", "?"], ["Direct", "5"]],
        }
    ]
    source = payload["sets"][0]["exercises"][0]["sources"][0]["key"]
    step["blocks"][0]["sources"] = [source]
    # When the report derives its flags.
    flags = quality_flags(
        StudyContent.model_validate(content), ExerciseContent.model_validate(payload)
    )
    kinds = {(flag["flag"], flag["item"].split("#")[0].split("/")[0]) for flag in flags}
    # Then each finding names its item, and clean content raises none of these flags.
    assert ("dense_paragraph", content["units"][0]["key"]) in kinds
    assert ("unanswered_table", payload["sets"][0]["exercises"][0]["key"]) in kinds

    # A released statement pasted as one block, with several parts, is flagged for structure.
    statement = payload["sets"][0]["exercises"][0]["statement"]
    first = next(b for b in statement if b["kind"] == "text")
    first["paragraphs"] = ["Problem 1.1: Trace it. Problem 1.2: Compare it."]
    walls = quality_flags(None, ExerciseContent.model_validate(payload))
    assert "dense_statement" in {flag["flag"] for flag in walls}
    # A question that carries two pictures no longer fits one phone screen.
    question = content["units"][0]["questions"][0]
    picture = next(b for b in content["units"][0]["blocks"] if b["kind"] == "formula")
    question["blocks"] = [picture, picture]
    # A slide number in a title belongs in pages, where the citation opens.
    picture["title"] = "Weighted sum · slides 4–6"
    long = quality_flags(StudyContent.model_validate(content), None)
    found = {(flag["flag"], flag["item"]) for flag in long}
    assert ("long_question", f"{content['units'][0]['key']}/{question['key']}") in found
    assert ("citation_in_title", content["units"][0]["key"]) in found
    # A table repeats givens already stated in the prompt.
    question["prompt"] = "The cost is 6. Which action should the agent choose?"
    question["blocks"] = [
        {
            "kind": "table",
            "title": "The state",
            "sources": picture["sources"],
            "caption": "Given.",
            "columns": ["Quantity", "Value"],
            "rows": [["Cost", "6"]],
        }
    ]
    restated = quality_flags(StudyContent.model_validate(content), None)
    assert "restated_context" in {flag["flag"] for flag in restated}
    # A sentence about the material, not the subject, is flagged for rewriting.
    content["units"][0]["blocks"][0]["paragraphs"] = ["The lecture groups methods by cost."]
    narrated = quality_flags(StudyContent.model_validate(content), None)
    assert "meta_reference" in {flag["flag"] for flag in narrated}
    content["units"][0]["blocks"][0]["paragraphs"] = ["The lecture gives a bound of n squared."]
    narrated = quality_flags(StudyContent.model_validate(content), None)
    assert "meta_reference" in {flag["flag"] for flag in narrated}
    guided = exercises()
    exercise = guided["sets"][0]["exercises"][0]
    step = next(step for step in exercise["steps"] if step["check"]["kind"] == "self_check")
    # A Compare answer listing several computed results in one sentence asks for working.
    step["check"]["model_answer"][0]["paragraphs"] = [
        r"\(a+b = 5+3i\), \(ab = 10+5i\), \(1/a = (3-4i)/25\) and \(|a| = 5\)."
    ]
    assert "compressed_working" in {
        flag["flag"] for flag in quality_flags(None, ExerciseContent.model_validate(guided))
    }
    clean = quality_flags(
        StudyContent.model_validate(study()), ExerciseContent.model_validate(exercises())
    )
    assert not {flag["flag"] for flag in clean} & {
        "compressed_working",
        "dense_paragraph",
        "unanswered_table",
        "arithmetic",
        "long_question",
        "citation_in_title",
        "restated_context",
        "meta_reference",
        "long_section",
        "dense_statement",
    }


@pytest.mark.parametrize(
    "prompt, repeats",
    [
        ("Which action does the program return?", False),
        ("At B the status is Dirty. Which action does the program return?", True),
        ("At A the status is Dirty. Which action does the program return?", False),
    ],
)
def test_context_repetition_depends_on_givens_not_the_number_of_rows(
    prompt: str, repeats: bool
) -> None:
    content = study()
    unit = content["units"][0]
    question = unit["questions"][0]
    question["prompt"] = prompt
    question["blocks"] = [
        {
            "kind": "table",
            "sources": [unit["sources"][0]["key"]],
            "caption": "Current percept",
            "columns": ["Location", "Status"],
            "rows": [["B", "Dirty"]],
        }
    ]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert (
        any(
            flag["flag"] == "restated_context"
            and flag["item"] == f"{unit['key']}/{question['key']}"
            for flag in flags
        )
        is repeats
    )


def test_a_case_sentence_in_a_table_and_shared_option_feedback_are_flagged() -> None:
    # A trial's templated questions put each case sentence in a one-row table and gave every
    # wrong option the same feedback.
    content = study()
    unit = content["units"][0]
    question = unit["questions"][0]
    item = f"{unit['key']}/{question['key']}"
    case = "A chess program imitates one player's moves and mistakes; only similarity counts."
    question["blocks"] = [
        {
            "kind": "table",
            "sources": [unit["sources"][0]["key"]],
            "caption": "Use these conditions.",
            "columns": ["Feature", "Details"],
            "rows": [["System", case]],
        }
    ]
    for option in question["options"]:
        if option["key"] != question["correct"]:
            option["feedback"] = "Recheck the relevant condition. Outward behaviour is judged."
    flags = {
        (flag["flag"], flag["item"])
        for flag in quality_flags(StudyContent.model_validate(content), None)
    }
    assert ("text_only_question", item) in flags
    assert ("repeated_feedback", item) in flags

    question["blocks"][0]["rows"] = [["B", "Dirty"]]
    question["options"] = study()["units"][0]["questions"][0]["options"]
    wrong = next(o for o in question["options"] if o["key"] != question["correct"])
    wrong["feedback"] = f"Recheck the condition. {question['explanation']}"
    flags = {
        (flag["flag"], flag["item"])
        for flag in quality_flags(StudyContent.model_validate(content), None)
    }
    assert ("repeated_feedback", item) in flags

    question["options"] = study()["units"][0]["questions"][0]["options"]
    flags = {
        (flag["flag"], flag["item"])
        for flag in quality_flags(StudyContent.model_validate(content), None)
    }
    assert ("text_only_question", item) not in flags
    assert ("repeated_feedback", item) not in flags


def test_a_numeric_question_is_reported_without_option_flags_or_a_crash() -> None:
    # F4: report checks read a question's options and correct key; a question that asks for a
    # computed value has neither and must neither crash the report nor be flagged for them.
    from tum_mcp.course.checks.structure import structure_flags

    content = study()
    unit = content["units"][0]
    question = unit["questions"][0]
    del question["options"], question["correct"]
    question["answer"] = {"kind": "numeric", "answer": 12, "feedback": "Each edge adds two."}
    model = StudyContent.model_validate(content)
    item = f"{unit['key']}/{question['key']}"
    flags = {(flag["flag"], flag["item"]) for flag in quality_flags(model, None)}
    assert not {kind for kind, where in flags if where == item} & {
        "thin_feedback",
        "repeated_feedback",
        "all_of_above",
        "key_longest",
        "stem_key_overlap",
    }
    structure_flags(model, None, None, None)


def test_flags_flowing_procedures_and_calculation_chains_in_prose() -> None:
    # Given the value-iteration paragraph a student could not study: three sentences of
    # procedure, and a policy evaluation computed inside a sentence.
    content = study()
    content["units"][0]["blocks"][0]["paragraphs"] = [
        "In the one-state example, continue is initially valued at 1. After the first backup, "
        "the continuation value becomes 2.5, still below stopping at 3. Because the next backup "
        "again returns 3, the value has reached its fixed point.",
        "A policy that always continues has value V = 1 + 0.5V = 2, so it switches to stop.",
    ]
    # When the report derives its flags.
    flags = quality_flags(StudyContent.model_validate(content), None)
    found = {flag["flag"] for flag in flags if flag["item"].startswith(content["units"][0]["key"])}
    # Then both the run-on procedure and the inline calculation chain are flagged.
    assert {"dense_paragraph", "prose_calculation"} <= found


def test_terms_definitions_and_question_context_are_checked_by_the_schema() -> None:
    content = study()
    unit = content["units"][0]
    source = unit["sources"][0]["key"]
    unit["blocks"].insert(
        0,
        {
            "kind": "definition",
            "key": "degree",
            "sources": [source],
            "term": "Degree",
            "statement": "The number of edges incident to a vertex.",
        },
    )
    unit["blocks"][1]["paragraphs"].append("Each {{degree}} counts edge ends.")
    parsed = StudyContent.model_validate(content)
    assert parsed.definitions()["Degree"]["block"] == "degree"
    # A marked term with no definition, a repeated block key or a text-only question fails.
    for change in (
        lambda c: c["units"][0]["blocks"][1]["paragraphs"].append("A {{loop}} closes a path."),
        lambda c: c["units"][0]["blocks"][1].update(key="degree"),
        lambda c: c["units"][0]["questions"][0].update(blocks=[c["units"][0]["blocks"][1]]),
    ):
        broken = json.loads(json.dumps(content))
        change(broken)
        with pytest.raises(ValidationError):
            StudyContent.model_validate(broken)


def test_solutions_answer_each_part_once_and_say_each_thing_once() -> None:
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    exercise["parts"] = ["(a) Compute the cost.", "(b) Explain the update."]
    with pytest.raises(ValidationError, match="one solution answer for each original part"):
        ExerciseContent.model_validate(payload)
    answer = exercise["solution"]["answers"][0]
    exercise["solution"]["answers"] = [answer | {"label": "(a)"}, answer | {"label": "(b)"}]
    ExerciseContent.model_validate(payload)
    step = next(s for s in exercise["steps"] if s.get("check", {}).get("kind") == "self_check")
    step["explanation"] = " ".join(step["check"]["model_answer"][0]["paragraphs"])
    with pytest.raises(ValidationError, match="repeats its model answer"):
        ExerciseContent.model_validate(payload)
    # A proof's lines live in the model answer; working that shows them again is rejected.
    sources = step["check"]["model_answer"][0]["sources"]
    lines = [{"latex": "a = b", "reason": "Given."}, {"latex": "= c", "reason": "Rule."}]
    proof = {"kind": "derivation", "sources": sources, "groups": [{"lines": lines}]}
    step["check"]["model_answer"] = [proof]
    step["explanation"] = [proof | {"groups": [{"lines": [lines[0] | {"latex": "a  =  b"}]}]}]
    with pytest.raises(ValidationError, match="repeats its model answer"):
        ExerciseContent.model_validate(payload)
    note = {
        "kind": "text",
        "sources": sources,
        "paragraphs": ["The case \\(b = 0\\) needs no rule."],
    }
    step["explanation"] = [note]
    ExerciseContent.model_validate(payload)


def test_study_that_copies_a_released_exercise_case_is_flagged_for_a_ruling() -> None:
    from tum_mcp.course.checks.structure import structure_flags

    content, payload = study(), exercises()
    exercise = payload["sets"][0]["exercises"][0]
    case = "A courier visits the depot, then the bakery, then the station and returns by noon."
    statement = next(b for b in exercise["statement"] if b["kind"] == "text")
    statement["paragraphs"] = [case]
    unit = content["units"][0]

    def replays() -> set[str]:
        flags = structure_flags(
            StudyContent.model_validate(content),
            ExerciseContent.model_validate(payload),
            None,
            None,
        )
        return {str(f["item"]) for f in flags if f["flag"] == "exercise_case_in_study"}

    # Study on its own cases passes; a passage that copies the statement is flagged.
    assert not replays()
    block = next(b for b in unit["blocks"] if b["kind"] == "text" and b.get("paragraphs"))
    block["paragraphs"] = [case]
    assert replays() == {f"study/{unit['key']}"}


def test_a_long_part_guided_by_one_step_asks_for_a_ruling() -> None:
    from tum_mcp.course.checks.report import item_block_flags

    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    sources = [exercise["sources"][0]["key"]]
    lines = [{"latex": f"x_{n} = {n}", "reason": "Rule."} for n in range(5)]
    working = [{"kind": "derivation", "sources": sources, "groups": [{"lines": lines}]}]
    exercise.update(parts=[], part_blocks={})
    exercise["solution"]["answers"] = exercise["solution"]["answers"][:1]
    exercise["steps"] = [exercise["steps"][0] | {"part": None, "explanation": working}]
    exercise["steps"][0].pop("check", None)

    def flagged() -> bool:
        model = ExerciseContent.model_validate(payload).sets[0].exercises[0]
        return any(
            f["flag"] == "single_step_part" for f in item_block_flags(exercise["key"], model)
        )

    # Five operations in the only step of a part ask whether to split it at its subgoals.
    assert flagged()
    # Two steps, each reaching an intermediate result, do not.
    second = exercise["steps"][0] | {"key": "second", "explanation": "The sum follows."}
    exercise["steps"].append(second)
    assert not flagged()


def test_a_programming_part_answered_in_words_asks_for_a_ruling() -> None:
    from tum_mcp.course.checks.report import code_answer_flags

    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    source = exercise["sources"][0]["key"]

    def flagged(programming: frozenset[str]) -> list[str]:
        model = ExerciseContent.model_validate(payload).sets[0].exercises[0]
        return [str(f["item"]) for f in code_answer_flags(model, programming)]

    # A non-programming source asks for nothing; a programming one wants each part in code.
    assert not flagged(frozenset())
    words = flagged(frozenset({source}))
    assert words
    code = {"kind": "code", "sources": [source], "language": "java", "code": "int x = 1;\n"}
    code["explanation"] = "Sets the counter."
    for answer in exercise["solution"]["answers"]:
        answer["blocks"] = [code]
    assert not flagged(frozenset({source}))


def test_step_working_can_be_blocks_that_are_cited_and_checked() -> None:
    from tum_mcp.course.checks.report import item_block_flags

    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    step = exercise["steps"][0]
    block = deepcopy(
        next(b for b in exercise["solution"]["answers"][0]["blocks"] if b["kind"] == "text")
    )
    # A working written as blocks loads; a prose wall in it is flagged like any other block.
    paragraphs = [f"Sentence {n} of the working says one more thing." for n in range(8)]
    step["explanation"] = [block | {"paragraphs": paragraphs}]
    model = ExerciseContent.model_validate(payload).sets[0].exercises[0]
    flags = item_block_flags(exercise["key"], model)
    assert any(f["flag"] == "prose_run" and "/explanation" in str(f["item"]) for f in flags)
    # A worked answer whose Compare gives one sentence asks for a ruling; blocks clear it.
    numeric = {"kind": "numeric", "answer": 9, "feedback": "Add all three costs."}
    step["check"] = numeric
    model = ExerciseContent.model_validate(payload).sets[0].exercises[0]
    assert not [
        f for f in item_block_flags(exercise["key"], model) if f["flag"] == "step_without_working"
    ]
    step["explanation"] = "Add the three costs."
    model = ExerciseContent.model_validate(payload).sets[0].exercises[0]
    assert [
        f for f in item_block_flags(exercise["key"], model) if f["flag"] == "step_without_working"
    ]
    step["explanation"] = [block | {"paragraphs": paragraphs}]
    # Its sources must be declared, as for any step content.
    step["explanation"][0]["sources"] = ["undeclared"]
    with pytest.raises(ValidationError, match="Step working cites an undeclared source"):
        ExerciseContent.model_validate(payload)


def test_a_guide_step_without_a_check_is_flagged() -> None:
    # QC (F5): 73 of 80 guide steps had no check, so the student had nothing to compare.
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    step = exercise["steps"][0]
    owner = f"{exercise['key']}/{step['key']}"

    def unchecked() -> set[str]:
        flags = quality_flags(None, ExerciseContent.model_validate(payload))
        return {str(f["item"]) for f in flags if f["flag"] == "step_without_check"}

    assert owner not in unchecked()
    del step["check"]
    assert owner in unchecked()


def test_mathematics_typed_as_plain_text_is_flagged_and_latex_passes() -> None:
    # Given one lesson that types a discount, a conditional and an equation as plain characters.
    content = study()
    key = content["units"][0]["key"]
    content["units"][0]["blocks"][0]["paragraphs"] = ["With γ = 0.5, P(A|B) gives V = 3."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    # Then the unit is flagged once, and the same sentence in inline LaTeX passes.
    assert key in {f["item"] for f in flags if f["flag"] == "plain_math"}
    content["units"][0]["blocks"][0]["paragraphs"] = [
        r"With \(\gamma = 0.5\), \(P(A \mid B)\) gives \(V = 3\)."
    ]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key not in {f["item"] for f in flags if f["flag"] == "plain_math"}
    # A sum worked in plain digits is an equation too; the same sum in LaTeX passes.
    content["units"][0]["blocks"][0]["paragraphs"] = ["The path costs 3+1+5=9 in total."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key in {f["item"] for f in flags if f["flag"] == "plain_math"}
    content["units"][0]["blocks"][0]["paragraphs"] = [r"The path costs \(3+1+5=9\) in total."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key not in {f["item"] for f in flags if f["flag"] == "plain_math"}
    # A paper size is not a subscripted variable; setting it in LaTeX made it italic.
    content["units"][0]["blocks"][0]["paragraphs"] = ["Bring one handwritten A4 sheet."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key not in {f["item"] for f in flags if f["flag"] == "plain_math"}
    # Forms a pilot's reviewers found: sets, predicates, middle-dot products, split formulas.
    for typed in ("X={1,2}", "Resolve with P(a).", "Use 0.6·200.", r"Then \(C_2\)=3."):
        content["units"][0]["blocks"][0]["paragraphs"] = [typed]
        flags = quality_flags(StudyContent.model_validate(content), None)
        assert key in {f["item"] for f in flags if f["flag"] == "plain_math"}, typed
    content["units"][0]["blocks"][0]["paragraphs"] = [r"Compare \(x\) and \(y\)."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key not in {f["item"] for f in flags if f["flag"] == "plain_math"}


def test_spelled_out_objects_and_large_inline_matrices_are_flagged() -> None:
    # Given a lesson that describes a matrix in words and puts a 3x3 matrix inside a sentence.
    content = study()
    key = content["units"][0]["key"]
    content["units"][0]["blocks"][0]["paragraphs"] = [
        r"The diagonal matrix with entries \(1, 0\) keeps \(|0\rangle\).",
        r"Here \(\begin{pmatrix}1&0&0\\0&1&0\\0&0&1\end{pmatrix}\) is the identity.",
    ]
    flags = quality_flags(StudyContent.model_validate(content), None)
    found = {f["flag"] for f in flags if f["item"] == key}
    assert {"described_object", "tall_inline_math"} <= found
    # Then showing the matrix itself, a 2x2 inline matrix and a column vector pass.
    content["units"][0]["blocks"][0]["paragraphs"] = [
        r"\(P = \begin{pmatrix}1 & 0\\ 0 & 0\end{pmatrix}\) keeps \(|0\rangle\).",
        r"The state \(\begin{pmatrix}1\\0\\0\end{pmatrix}\) is a basis vector.",
    ]
    flags = quality_flags(StudyContent.model_validate(content), None)
    found = {f["flag"] for f in flags if f["item"] == key}
    assert not {"described_object", "tall_inline_math"} & found


def test_markdown_bold_is_flagged_outside_code_and_math() -> None:
    content = study()
    key = content["units"][0]["key"]
    content["units"][0]["blocks"][0]["paragraphs"] = [
        "The car does **not** serve requests in order."
    ]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key in {f["item"] for f in flags if f["flag"] == "markdown_markup"}
    content["units"][0]["blocks"][0]["paragraphs"] = [r"Compute `a ** b` or \(x^{**}\) here."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key not in {f["item"] for f in flags if f["flag"] == "markdown_markup"}


def test_exercise_lint_redirects_solution_notes_even_without_a_heading() -> None:
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    exercise["solution"]["notes"] = [
        {
            "kind": "text",
            "sources": exercise["statement"][0]["sources"],
            "paragraphs": ["Worked solution follows the method shown in the tutor slides."],
        }
    ]
    flags = quality_flags(None, ExerciseContent.model_validate(payload))
    assert (exercise["key"], "solution_notes") in {(f["item"], f["flag"]) for f in flags}
    clean = quality_flags(None, ExerciseContent.model_validate(exercises()))
    assert not any(f["flag"] == "solution_notes" for f in clean)


def test_flags_a_flat_outline_a_shared_guide_and_assumption_asides() -> None:
    # Given a five-unit course without groups and a two-part exercise with one guide.
    content = study()
    for unit in content["units"]:
        unit.pop("path", None)
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    exercise["parts"] = ["(a)", "(b)"]
    answer = exercise["solution"]["answers"][0]
    exercise["solution"]["answers"] = [{**answer, "label": "(a)"}, {**answer, "label": "(b)"}]
    exercise["solution"]["notes"] = [
        {
            "kind": "text",
            "title": "Assumptions and sources",
            "sources": exercise["statement"][0]["sources"],
            "paragraphs": ["Dirt does not return."],
        }
    ]
    # When the report reads them.
    flags = {
        item["flag"]
        for item in quality_flags(
            StudyContent.model_validate(content), ExerciseContent.model_validate(payload)
        )
    }
    # Then each structural gap is named.
    assert {"flat_outline", "shared_guide", "assumption_aside"} <= flags
    grouped = quality_flags(
        StudyContent.model_validate(study()), ExerciseContent.model_validate(exercises())
    )
    assert not {"flat_outline", "shared_guide", "assumption_aside"} & {
        item["flag"] for item in grouped
    }


def test_a_dense_opening_and_a_worked_case_without_its_rule_are_flagged() -> None:
    # Given a unit that opens with three new symbols and a term before any picture.
    content = study()
    unit = content["units"][0]
    key, sources = unit["key"], unit["blocks"][0]["sources"]
    unit["blocks"][0]["paragraphs"] = [
        r"A state uses angles \(\theta\) and \(\varphi\) and a phase \(\gamma\)."
    ]
    unit["blocks"].insert(
        1,
        {
            "kind": "definition",
            "term": "Relative phase",
            "statement": "The angle.",
            "sources": sources,
        },
    )
    found = {
        f["flag"]
        for f in quality_flags(StudyContent.model_validate(content), None)
        if f["item"] == key
    }
    assert "dense_introduction" in found
    # Then the same notation after a concrete picture is not flagged as a dense opening.
    figure = next(
        b for u in study()["units"] for b in u["blocks"] if b["kind"] in {"table", "diagram"}
    )
    unit["blocks"].insert(0, figure | {"sources": sources, "title": "A first case"})
    found = {
        f["flag"]
        for f in quality_flags(StudyContent.model_validate(content), None)
        if f["item"] == key
    }
    assert "dense_introduction" not in found


def test_a_summary_that_repeats_an_objective_is_flagged() -> None:
    # QC's Bloch-sphere unit shipped with its only objective copied as the summary.
    content = study()
    unit = content["units"][0]
    unit["summary"] = unit["objectives"][0]["text"].upper().rstrip(".")
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert ("summary_repeats_objective", unit["key"]) in {(f["flag"], f["item"]) for f in flags}
    unit["summary"] = "Which direction does a qubit point in, and what does its phase change?"
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert ("summary_repeats_objective", unit["key"]) not in {(f["flag"], f["item"]) for f in flags}


def test_a_lesson_with_too_few_words_for_its_minutes_is_flagged() -> None:
    # QC (F2): eleven recipe lessons gave 12-29 words per stated minute and passed, because
    # thin_unit only compares a lesson with the course median.
    value = study()
    unit = value["units"][0]
    words = " ".join(["word"] * 59)
    unit["blocks"] = [
        {
            "kind": "text",
            "key": "only",
            "title": "Edges",
            "sources": [unit["sources"][0]["key"]],
            "pages": "1-2",
            "paragraphs": [words],
        }
    ]

    def thin(minutes: int) -> bool:
        unit["minutes"] = minutes
        flags = quality_flags(StudyContent.model_validate(value), None)
        return unit["key"] in {f["item"] for f in flags if f["flag"] == "thin_for_minutes"}

    # 60 words (title and paragraph; keys and citations are not teaching text).
    assert thin(3)
    assert not thin(2)
    # A drawing's SVG markup is not teaching text either.
    drawing = '<line class="ink" x1="0" y1="0" x2="10" y2="10"/>' * 20
    unit["blocks"].append(
        {
            "kind": "figure",
            "key": "sketch",
            "sources": [unit["sources"][0]["key"]],
            "pages": "1",
            "alt": "Sketch",
            "svg": f'<svg viewBox="0 0 320 200">{drawing}</svg>',
        }
    )
    assert thin(3)
    # Gate review: nor are a diagram's labels.
    catalogue = json.loads((files("tum_mcp") / "bundled/exemplars/blocks.json").read_bytes())
    diagram = deepcopy(catalogue["diagram"]) | {
        "key": "queue",
        "sources": [unit["sources"][0]["key"]],
    }
    diagram["nodes"] = [
        {"key": f"n{n}", "label": "Ready queue entry", "shape": "box", "row": n // 6, "col": n % 6}
        for n in range(30)
    ]
    diagram["edges"] = []
    unit["blocks"].append(diagram)
    assert thin(3)
    unit["blocks"].pop()
    # Code and a project's files are read differently from teaching prose, and LaTeX command
    # names are notation, so none of them make up for missing explanation.
    unit["blocks"].append(
        {
            "kind": "code",
            "key": "loop",
            "sources": [unit["sources"][0]["key"]],
            "language": "python",
            "code": "for node in graph.nodes:\n    visit(node)\n" * 10,
            "explanation": "Visit each node.",
        }
    )
    unit["blocks"][0]["paragraphs"].append(r"\(\mathrm{a} \cdot \mathrm{b}\)" * 10)
    assert thin(3)
    # Gate review: nor does inline code, a project file's solved code, or the authoring note
    # on why rebuilt files were rebuilt, which the student never sees.
    unit["blocks"][0]["paragraphs"].append("`" + "; ".join(["x = x + 1"] * 24) + "`")
    assert thin(3)
    unit["blocks"].append(
        {
            "kind": "files",
            "key": "project",
            "sources": [unit["sources"][0]["key"]],
            "description": "A counter.",
            "origin": "rebuilt",
            "rebuilt_because": " ".join(["note"] * 200),
            "files": [
                {
                    "path": "main.py",
                    "code": "count = 0\n",
                    "editable": True,
                    "solution": "count += 1\n" * 400,
                }
            ],
        }
    )
    assert thin(3)
    # The words around the code still count.
    unit["blocks"][0]["paragraphs"].append(" ".join(["word"] * 27))
    assert not thin(3)


def test_a_lesson_stated_above_ninety_minutes_is_flagged() -> None:
    # FAI (F3): four lessons of 120-180 minutes, one of 12,170 words, passed every check.
    value = study()
    unit = value["units"][0]

    def long(minutes: int) -> bool:
        unit["minutes"] = minutes
        flags = quality_flags(StudyContent.model_validate(value), None)
        return unit["key"] in {f["item"] for f in flags if f["flag"] == "long_lesson"}

    assert long(91)
    assert not long(90)


def test_generic_road_inventory_does_not_pass_for_a_search_graph() -> None:
    from tum_mcp.course.checks.report import generic_table, graph_as_table
    from tum_mcp.course.content.study import TableBlock

    table = TableBlock(
        kind="table",
        sources=["roads"],
        caption="Search inputs",
        columns=["Given", "Value"],
        rows=[["Roads from P", "Q costs 3, R costs 2"], ["Other directed roads", "R to T costs 1"]],
    )
    assert generic_table(table) and graph_as_table(table)
    timings = table.model_copy(
        update={"columns": ("Process", "Time (ms)"), "rows": (("P", "3"), ("Q", "7"))}
    )
    assert not generic_table(timings) and not graph_as_table(timings)


def test_a_graph_listed_as_edge_rows_is_flagged() -> None:
    content = study()
    unit = content["units"][0]
    sources = unit["blocks"][0]["sources"]
    unit["blocks"].append(
        {
            "kind": "table",
            "key": "edges",
            "sources": sources,
            "caption": "Road costs.",
            "columns": ["From", "To", "Cost"],
            "rows": [["A", "B", "2"], ["A", "C", "3"]],
        }
    )
    unit["blocks"].append(
        {
            "kind": "table",
            "key": "schedule",
            "sources": sources,
            "caption": "Weekly sessions.",
            "columns": ["Session", "Start", "End"],
            "rows": [["Lecture", "10:00", "11:30"]],
        }
    )
    flags = {
        (f["flag"], f["item"]) for f in quality_flags(StudyContent.model_validate(content), None)
    }
    assert ("graph_as_table", f"{unit['key']}#{len(unit['blocks']) - 2}") in flags
    assert ("graph_as_table", f"{unit['key']}#{len(unit['blocks']) - 1}") not in flags


def test_a_table_walkthrough_showing_every_result_up_front_is_flagged() -> None:
    content = study()
    unit = content["units"][0]
    rows = [[str(tile), str(distance)] for tile, distance in enumerate([3, 1, 2, 2, 2, 3, 3, 2], 1)]
    walk = {
        "kind": "walkthrough",
        "key": "tiles",
        "sources": unit["blocks"][0]["sources"],
        "stage": {
            "kind": "table",
            "caption": "Tile distances.",
            "columns": ["Tile", "Distance"],
            "rows": rows,
        },
        "steps": [
            {"action": "Measure tile 1.", "why": "Two rows and one column away.", "cells": ["1:1"]},
            {"action": "Add the distances.", "why": "The blank is not counted."},
        ],
    }
    unit["blocks"].append(walk)
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert "unstepped_table" in {f["flag"] for f in flags}
    walk["steps"] = [
        {
            "action": f"Measure tile {n}.",
            "why": "Rows plus columns away.",
            "shown": n,
            "cells": [f"{n}:1"],
        }
        for n in range(1, 9)
    ]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert "unstepped_table" not in {f["flag"] for f in flags}


def test_two_walkthroughs_over_the_same_drawing_are_flagged() -> None:
    from importlib.resources import files

    example = json.loads(
        (files("tum_mcp") / "bundled/course_app/example/content.json").read_bytes()
    )
    content = study()
    unit = content["units"][0]
    walk = next(b for b in example["units"][0]["blocks"] if b.get("key") == "walkthrough-graph")
    walk["sources"] = unit["blocks"][0]["sources"]
    unit["blocks"].append(walk)
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert "repeated_example" not in {f["flag"] for f in flags}
    unit["blocks"].append(walk | {"key": "replayed", "title": "Compare your trace"})
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert ("repeated_example", unit["key"]) in {(f["flag"], f["item"]) for f in flags}


def test_a_worked_calculation_without_a_general_rule_is_flagged() -> None:
    content = study()
    unit = content["units"][0]
    unit["blocks"] = [b for b in unit["blocks"] if b["kind"] != "formula"]
    unit["blocks"].append(
        {
            "kind": "text",
            "sources": unit["blocks"][0]["sources"],
            "steps": [r"Multiply by the conjugate: \(1/(3+4i) = (3-4i)/25\)."],
        }
    )
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert ("example_without_rule", unit["key"]) in {(f["flag"], f["item"]) for f in flags}


def test_a_symbol_dense_identity_in_a_sentence_is_flagged_and_a_formula_block_is_not() -> None:
    content = study()
    unit = content["units"][0]
    unit["blocks"][0]["paragraphs"] = [
        r"For product states, \((\langle a|\otimes\langle b|)(|c\rangle\otimes|d\rangle)"
        r"=\langle a|c\rangle\langle b|d\rangle\)."
    ]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert ("unexplained_identity", unit["key"]) in {(f["flag"], f["item"]) for f in flags}
    unit["blocks"][0]["paragraphs"] = [r"The first factors give \(\langle 0|1\rangle = 0\)."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert ("unexplained_identity", unit["key"]) not in {(f["flag"], f["item"]) for f in flags}


def test_mathematics_read_aloud_in_words_is_flagged_but_names_are_not() -> None:
    content = study()
    key = content["units"][0]["key"]
    content["units"][0]["blocks"][0]["paragraphs"] = ["Reflect at angle theta over two."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key in {f["item"] for f in flags if f["flag"] == "plain_math"}
    content["units"][0]["blocks"][0]["paragraphs"] = ["A beta distribution spreads over two days."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key not in {f["item"] for f in flags if f["flag"] == "plain_math"}


def test_a_derivation_line_listing_several_statements_is_flagged() -> None:
    content = study()
    unit = content["units"][0]
    sources = unit["blocks"][0]["sources"]
    line = {"latex": r"N=4,\quad M=1", "reason": "The givens."}
    unit["blocks"].append(
        {"kind": "derivation", "title": "Work", "sources": sources, "groups": [{"lines": [line]}]}
    )
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert unit["key"] in {f["item"] for f in flags if f["flag"] == "listed_derivation_line"}
    line["latex"] = r"N=4"
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert unit["key"] not in {f["item"] for f in flags if f["flag"] == "listed_derivation_line"}
    assert unit["key"] not in {f["item"] for f in flags if f["flag"] == "unaligned_line"}
    line["latex"] = r"\tfrac12(I+Z)"
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert unit["key"] in {f["item"] for f in flags if f["flag"] == "unaligned_line"}


def test_an_action_hidden_in_a_noun_is_flagged() -> None:
    content = study()
    key = content["units"][0]["key"]
    content["units"][0]["blocks"][0]["paragraphs"] = ["We perform the computation of the trace."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key in {f["item"] for f in flags if f["flag"] == "nominalisation"}
    content["units"][0]["blocks"][0]["paragraphs"] = ["We compute the trace."]
    flags = quality_flags(StudyContent.model_validate(content), None)
    assert key not in {f["item"] for f in flags if f["flag"] == "nominalisation"}


def test_an_exercise_statement_that_frames_instead_of_giving_is_flagged() -> None:
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    source = exercise["sources"][0]["key"]
    framing = {
        "kind": "text",
        "sources": [source],
        "paragraphs": [
            "This exercise should refresh your knowledge of graphs.",
            "The section explains graphs.",
        ],
    }
    exercise["statement"] = [framing, *exercise["statement"]]
    flags = quality_flags(
        StudyContent.model_validate(study()), ExerciseContent.model_validate(payload)
    )
    assert exercise["key"] in {f["item"] for f in flags if f["flag"] == "statement_framing"}
    assert exercise["key"] in {f["item"] for f in flags if f["flag"] == "meta_reference"}


def test_traces_results_and_snapshots_must_show_their_steps() -> None:
    # Given a lesson whose objective asks students to trace, with only a finished table.
    content = study()
    unit = content["units"][0]
    unit["objectives"][0]["text"] = "Trace a degree count over the edge list."
    sources = unit["blocks"][0]["sources"]
    flags = lambda: {  # noqa: E731
        flag["flag"] for flag in quality_flags(StudyContent.model_validate(content), None)
    }
    assert "static_trace" in flags() and "untraced_procedure" not in flags()
    # When the table becomes a walkthrough with a reason per step, the trace is taught.
    table = next(b for b in unit["blocks"] if b["kind"] == "table")
    walk = {
        "kind": "walkthrough",
        "sources": sources,
        "stage": {k: table[k] for k in ("kind", "columns", "rows", "caption")},
        "steps": [
            {"action": "Fill the first row.", "why": "It has no dependency.", "shown": 1},
            {"action": "Fill the rest.", "why": "Each row reuses the first.", "shown": 2},
        ],
    }
    unit["blocks"][unit["blocks"].index(table)] = walk
    assert not {"static_trace", "untraced_procedure"} & flags()
    # A computed result in prose needs working in its section; a given does not.
    unit["blocks"][0]["paragraphs"] = [r"With \(n = 4\) vertices, \(2 \cdot 3 = 6\) ends."]
    assert "unworked_result" in flags()
    unit["blocks"].insert(
        1,
        {
            "kind": "derivation",
            "sources": sources,
            "groups": [{"lines": [{"latex": r"2 \cdot 3 = 6", "reason": "Two ends per edge."}]}],
        },
    )
    assert "unworked_result" not in flags()
    # One frame of a traversal is a snapshot of a process.
    unit["blocks"].append(
        {
            "kind": "diagram",
            "title": "Midway",
            "sources": sources,
            "description": "Two vertices, one reached.",
            "nodes": [
                {"key": "a", "label": "A", "row": 0, "col": 0},
                {"key": "b", "label": "B", "row": 0, "col": 1},
            ],
            "edges": [{"start": "a", "end": "b"}],
            "frames": [{"caption": "A is done.", "visited": ["a"], "frontier": ["b"]}],
        }
    )
    assert "single_frame_diagram" in flags()


def test_bookkeeping_in_set_summaries_and_exam_labels_is_flagged() -> None:
    from importlib.resources import files

    from tum_mcp.course.content.exam import ExamContent
    from tum_mcp.course.content.exam_data import meta_flags

    payload = exercises()
    payload["sets"][0]["summary"] = "User-provided sheet with the official solution."
    flags = quality_flags(None, ExerciseContent.model_validate(payload))
    first = payload["sets"][0]["exercises"][0]["key"]
    assert ("meta_reference", first) in {(flag["flag"], flag["item"]) for flag in flags}
    payload["sets"][0]["summary"] = "The Moodle folder is marked subject to change."
    flags = quality_flags(None, ExerciseContent.model_validate(payload))
    assert ("meta_reference", first) in {(flag["flag"], flag["item"]) for flag in flags}
    # Provenance inside a statement is narration too.
    payload["sets"][0]["summary"] = None
    statement = next(
        b for b in payload["sets"][0]["exercises"][0]["statement"] if b["kind"] == "text"
    )
    statement["points"] = ["Assume no new dirt, as in the official solution."]
    flags = quality_flags(None, ExerciseContent.model_validate(payload))
    assert ("meta_reference", first) in {(flag["flag"], flag["item"]) for flag in flags}
    exam = json.loads((files("tum_mcp") / "bundled/course_app/example/exam.json").read_bytes())
    assert meta_flags(ExamContent.model_validate(exam)) == []
    exam["sittings"][0]["label"] += " (user-provided)"
    flagged = meta_flags(ExamContent.model_validate(exam))
    assert flagged and all(flag["item"].startswith("exam/pattern/") for flag in flagged)


DENSE = " ".join(["The candidate distance through A is two plus one, which is three."] * 5)


def test_typed_maths_in_a_guide_step_stays_with_its_exercise() -> None:
    from tum_mcp.course.review.models import _flagged_items

    # Given an exercise whose first guide step types an equation as plain text.
    guided = exercises()
    exercise = guided["sets"][0]["exercises"][0]
    exercise["steps"][0]["prompt"] = "Show that x = 1 holds."
    content = ExerciseContent.model_validate(guided)
    # Then the flag names the step under its exercise, and review routes it there.
    typed = [flag for flag in quality_flags(None, content) if flag["flag"] == "plain_math"]
    owner = f"{exercise['key']}/{exercise['steps'][0]['key']}"
    assert owner in {flag["item"] for flag in typed}
    assert _flagged_items(owner, None, content) == [
        f"exercises/{guided['sets'][0]['key']}/{exercise['key']}"
    ]


def test_a_code_answer_is_read_as_code_not_as_maths() -> None:
    # Given a code self-check whose model answer assigns a variable.
    guided = exercises()
    exercise = guided["sets"][0]["exercises"][0]
    step = next(step for step in exercise["steps"] if step["check"]["kind"] == "self_check")
    step["check"] = {
        "kind": "self_check",
        "format": "code",
        "language": "java",
        "rubric": ["Returns the stored value."],
        "model_answer": "int x = 1;\nreturn x;",
    }
    flags = quality_flags(None, ExerciseContent.model_validate(guided))
    # Then no maths flag lands on that step.
    owner = f"{exercise['key']}/{step['key']}"
    assert not [f for f in flags if f["item"] == owner and f["flag"] in {"plain_math", "math_word"}]
    # And crowded code in that answer is still flagged as code.
    step["check"]["model_answer"] = "int x = 1; return x;"
    flags = quality_flags(None, ExerciseContent.model_validate(guided))
    assert any(
        f["flag"] == "compressed_code" and str(f["item"]).startswith(f"{exercise['key']}/")
        for f in flags
    )


def test_solved_files_and_part_labels_are_not_read_as_maths() -> None:
    # RtS (F7): lint read the loop variables of a solved C file and the sheet's part labels
    # δ, θ and ΔT as untypeset maths, so the author renamed code and relabelled the parts.
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    source = exercise["statement"][0]["sources"][0]

    def typed() -> list[dict[str, JsonValue]]:
        flags = quality_flags(None, ExerciseContent.model_validate(payload))
        return [f for f in flags if f["flag"] == "plain_math"]

    before = typed()
    solved = (
        "/* Returns the Fibonacci number f(n), with f(0) = 0 and f(1) = 1. */\n"
        "int sum_distinct(const int array[], int size)\n{\n    int sum = 0;\n\n"
        "    for (int i = 0; i < size; i++) {\n        for (int j = 0; j < i; j++) {\n"
        "            sum += array[j];\n        }\n    }\n    return sum;\n}\n"
    )
    exercise["statement"].append(
        {
            "kind": "files",
            "key": "project",
            "sources": [source],
            "description": "Single-file C program; compile it with gcc main.c -o main.",
            "origin": "authored",
            "files": [
                {"path": "main.c", "code": "/* TODO */\n", "editable": True, "solution": solved}
            ],
        }
    )
    labels = ["δ", "θ", "ΔT"]
    exercise["parts"] = labels
    # Each part opens with a statement block titled by its label, as on the sheet.
    exercise["part_blocks"] = {label: f"part-{n}" for n, label in enumerate(labels)}
    exercise["statement"][1:1] = [
        {
            "kind": "text",
            "key": f"part-{n}",
            "title": label,
            "sources": [source],
            "paragraphs": ["Compute this quantity from the four readings."],
        }
        for n, label in enumerate(labels)
    ]
    answer = exercise["solution"]["answers"][0]
    exercise["solution"]["answers"] = [answer | {"label": label} for label in labels]
    for step, label in zip(exercise["steps"], labels, strict=True):
        step["part"] = label
    # The fixture's own typed maths is reported as before, and nothing more.
    assert typed() == before
    # The same characters in a guide's prose are still untypeset maths.
    step = exercise["steps"][1]
    step["prompt"] = "Compute δ for i = 0."
    assert f"{exercise['key']}/{step['key']}" in {str(f["item"]) for f in typed()}


def test_guide_prose_that_is_exactly_a_part_label_is_still_maths() -> None:
    # Release gate: the part-label exemption hid an authored hint reading exactly "δ" while a
    # "λ" hint in the same field was flagged. Only the fields that render part labels skip.
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    source = exercise["statement"][0]["sources"][0]
    labels = ["δ", "θ"]
    exercise["parts"] = labels
    exercise["part_blocks"] = {label: f"part-{n}" for n, label in enumerate(labels)}
    exercise["statement"][1:1] = [
        {
            "kind": "text",
            "key": f"part-{n}",
            "title": label,
            "sources": [source],
            "paragraphs": ["Compute this quantity from the four readings."],
        }
        for n, label in enumerate(labels)
    ]
    answer = exercise["solution"]["answers"][0]
    exercise["solution"]["answers"] = [answer | {"label": label} for label in labels]
    steps = exercise["steps"][: len(labels)]
    exercise["steps"] = steps
    for step, label in zip(steps, labels, strict=True):
        step["part"] = label

    def typed(hint: str) -> set[str]:
        steps[1]["hints"] = [hint]
        flags = quality_flags(None, ExerciseContent.model_validate(payload))
        return {str(f["item"]) for f in flags if f["flag"] == "plain_math"}

    owner = f"{exercise['key']}/{steps[1]['key']}"
    assert owner not in typed("Start from the first reading.")
    assert owner in typed("λ")
    assert owner in typed("θ")


def test_a_part_named_with_its_instruction_is_still_checked_as_prose() -> None:
    # Release gate: a part may be named with its instruction, "(a) Compute δ for i = 0.", which
    # also titles its statement heading; exempting it as a label hid that prose from
    # plain_math and markdown_markup. Only a bare identifier is exempt.
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    source = exercise["statement"][0]["sources"][0]

    def found(name: str) -> tuple[int, set[str]]:
        exercise["parts"] = [name]
        exercise["part_blocks"] = {name: "part-a"}
        exercise["statement"][1:] = [
            {
                "kind": "text",
                "key": "part-a",
                "title": name,
                "sources": [source],
                "paragraphs": ["Use the four readings."],
            }
        ]
        exercise["solution"]["answers"] = [exercise["solution"]["answers"][0] | {"label": name}]
        exercise["steps"] = exercise["steps"][:1]
        exercise["steps"][0]["part"] = name
        flags = quality_flags(None, ExerciseContent.model_validate(payload))
        typed = sum(
            int(str(f["detail"]).split(" ", 1)[0]) for f in flags if f["flag"] == "plain_math"
        )
        return typed, {str(f["flag"]) for f in flags}

    # The fixture already types some maths as plain text; a bare label adds none, while the
    # same label inside an instruction is counted in each field that shows it.
    bare, _ = found("δ")
    named, _ = found("(a) Compute δ for i = 0.")
    assert named > bare
    assert "markdown_markup" in found("(a) **Estimate the cost**.")[1]
    # A short name is not a label either when it is markup or a formula.
    assert "markdown_markup" in found("**Cost**")[1]
    assert found("x=0")[0] > bare
    # Gate review: nor is an exponent or index written with Unicode, which 0.29.1 flagged.
    assert found("x²")[0] > bare
    assert found("x₁")[0] > bare
    assert found("xᵈ")[0] > bare and found("xⁿ")[0] > bare


def test_guide_working_is_checked_but_a_released_statement_keeps_its_words() -> None:
    guided = exercises()
    exercise = guided["sets"][0]["exercises"][0]
    key = exercise["key"]
    step = next(step for step in exercise["steps"] if step["check"]["kind"] == "self_check")
    # A dense paragraph in a Compare answer is flagged on the exercise's step.
    step["check"]["model_answer"][0]["paragraphs"] = [DENSE]
    flags = quality_flags(None, ExerciseContent.model_validate(guided))
    assert any(
        f["flag"] == "dense_paragraph" and str(f["item"]).startswith(f"{key}/steps/") for f in flags
    )
    # The same paragraph in the released statement is the sheet's wording: no prose flag.
    guided = exercises()
    exercise = guided["sets"][0]["exercises"][0]
    exercise["statement"][0]["paragraphs"] = [DENSE]
    flags = quality_flags(None, ExerciseContent.model_validate(guided))
    assert not [f for f in flags if f["flag"] == "dense_paragraph"]


def _shortest_route() -> dict:
    payload = json.loads((files("tum_mcp") / "bundled/exemplars/exercises.json").read_bytes())
    payload["sets"] = [s for s in payload["sets"] if s["key"] == "search"]
    payload["sets"][0]["exercises"] = [
        e for e in payload["sets"][0]["exercises"] if e["key"] == "shortest-route"
    ]
    return payload


def test_each_anchored_part_needs_its_own_visual() -> None:
    # Given a two-part exercise whose only visual is in part (a)'s guide.
    payload = _shortest_route()
    exercise = payload["sets"][0]["exercises"][0]
    exercise["statement"] = [b for b in exercise["statement"] if b["kind"] == "text"]
    for step in exercise["steps"]:
        step["blocks"] = []
        if step["part"] == "(a)":
            step["blocks"] = [
                {
                    "kind": "formula",
                    "latex": "f = g + h",
                    "plain": "f equals g plus h",
                    "symbols": [{"symbol": "f", "meaning": "estimated total route cost"}],
                    "sources": exercise["statement"][0]["sources"],
                }
            ]
    flags = quality_flags(None, ExerciseContent.model_validate(payload))
    # Neither part shows its input with Guide closed.
    text_only = {f["item"] for f in flags if f["flag"] == "text_only_question"}
    assert text_only == {f"{exercise['key']}/(a)", f"{exercise['key']}/(b)"}


def test_solution_answers_follow_the_parts_in_order() -> None:
    payload = _shortest_route()
    answers = payload["sets"][0]["exercises"][0]["solution"]["answers"]
    answers[0]["label"], answers[1]["label"] = answers[1]["label"], answers[0]["label"]
    with pytest.raises(ValidationError, match="in the order of the parts"):
        ExerciseContent.model_validate(payload)


def test_exam_patterns_get_the_shared_block_checks() -> None:
    from tum_mcp.course.checks.report import exam_block_flags
    from tum_mcp.course.content.exam import ExamContent

    exam = json.loads((files("tum_mcp") / "bundled/course_app/example/exam.json").read_bytes())
    assert not [
        f
        for f in exam_block_flags(ExamContent.model_validate(exam))
        if f["flag"] == "dense_paragraph"
    ]
    # A guide answer written as a dense paragraph is flagged on its pattern.
    pattern = exam["patterns"][0]
    pattern["examples"][0]["steps"][0]["answer"][0]["paragraphs"] = [DENSE]
    flags = exam_block_flags(ExamContent.model_validate(exam))
    assert any(
        f["flag"] == "dense_paragraph"
        and str(f["item"]).startswith(f"exam/pattern/{pattern['key']}/examples/")
        for f in flags
    )


def test_a_cited_page_past_the_end_of_its_source_is_flagged(monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace

    from tum_mcp.course.checks.report import citation_flags
    from tum_mcp.course.sources import text

    # Given a current source whose read text has 12 pages.
    source = SimpleNamespace(
        status="current", sha256="a" * 64, resource=SimpleNamespace(key="slides")
    )
    monkeypatch.setattr(text, "cached_record", lambda root, sha: SimpleNamespace(pages=[None] * 12))
    state = SimpleNamespace(resources=[source])
    block = {"kind": "text", "sources": ["slides"], "pages": "11-12"}
    assert citation_flags(tmp_path, state, {"graphs": {"blocks": [block]}}) == []
    block["pages"] = "12-14"
    assert [
        flag["item"] for flag in citation_flags(tmp_path, state, {"graphs": {"blocks": [block]}})
    ] == ["graphs"]


def test_a_linked_cheatsheet_fact_no_card_asks_for_is_flagged() -> None:
    from importlib.resources import files

    from tum_mcp.course.content.exam import ExamContent
    from tum_mcp.course.content.exam_data import retrieval_flags

    folder = files("tum_mcp") / "bundled/course_app/example"
    raw = json.loads((folder / "exam.json").read_bytes())
    study = json.loads((folder / "content.json").read_bytes())
    entry = next(c for c in raw["concepts"] if c["kind"] == "definition")
    entry["units"] = [study["units"][0]["key"]]
    exam = ExamContent.model_validate(raw)
    concept = next(c for c in exam.concepts if c.kind == "definition")
    flagged = {flag["item"] for flag in retrieval_flags(exam, StudyContent.model_validate(study))}
    assert f"concept:{concept.key}" in flagged
    card = study["units"][0]["flashcards"][0]
    card["front"] = f"What is a {concept.title}?"
    asked = {flag["item"] for flag in retrieval_flags(exam, StudyContent.model_validate(study))}
    assert f"concept:{concept.key}" not in asked


def test_a_section_cannot_run_three_paragraphs_even_across_untitled_blocks() -> None:
    # Trial units split a six-paragraph section into short untitled blocks to pass length checks.
    content = study()
    unit = content["units"][0]
    source = unit["blocks"][0]["sources"]
    lead = {"kind": "text", "title": "Choosing a method", "sources": source}
    blocks = [
        lead | {"paragraphs": ["Pick the method from what is given.", "Each method needs input."]},
        {"kind": "text", "sources": source, "paragraphs": ["Search needs a goal test."]},
    ]
    unit["blocks"] = blocks + unit["blocks"]

    def runs() -> list[str]:
        found = quality_flags(StudyContent.model_validate(content), None)
        return [flag["item"] for flag in found if flag["flag"] == "prose_run"]

    assert runs() == [f"{unit['key']}#0"]
    blocks[1]["points"] = ["Inference needs premises."]
    blocks[1]["paragraphs"] = []
    unit["blocks"] = blocks + unit["blocks"][2:]
    assert runs() == []


def test_a_worked_case_told_as_prose_is_raised_and_an_example_block_is_valid() -> None:
    content = study()
    unit = content["units"][0]
    source = unit["blocks"][0]["sources"]
    case = "Suppose a test is positive with probability 0.8 given the disease."
    unit["blocks"].append({"kind": "text", "sources": source, "paragraphs": [case]})
    found = quality_flags(StudyContent.model_validate(content), None)
    assert any(flag["flag"] == "example_in_prose" for flag in found)

    unit["blocks"][-1] = {
        "kind": "example",
        "sources": source,
        "given": ["\\(P(+ \\mid d) = 0.8\\)"],
        "steps": ["Weigh by the prior."],
        "result": "The posterior.",
    }
    found = quality_flags(StudyContent.model_validate(content), None)
    assert not any(flag["flag"] == "example_in_prose" for flag in found)
    pitfall = {"kind": "callout", "sources": source, "tone": "pitfall", "text": "Mixed."}
    unit["blocks"].append(pitfall)
    with pytest.raises(ValidationError, match="situation, wrong, right and why"):
        StudyContent.model_validate(content)


def test_item_writing_cues_and_placeholder_tables_are_raised() -> None:
    # A trial's questions all sat on 'Case / Feature / Information' tables; one key ran long.
    content = study()
    unit = content["units"][0]
    question = unit["questions"][0]
    source = unit["blocks"][0]["sources"]
    wrapper = {
        "kind": "table",
        "sources": source,
        "caption": "Case",
        "columns": ["Feature", "Information"],
        "rows": [["Observation", "A chatbot improved twice."]],
    }
    question["blocks"] = [wrapper]

    item = f"{unit['key']}/{question['key']}"

    def raised() -> set[str]:
        found = quality_flags(StudyContent.model_validate(content), None)
        return {flag["flag"] for flag in found if flag["item"] == item}

    assert "generic_table" in raised()
    # A pilot lesson used 'Case / What it illustrates' three times beside its own prose.
    wrapper.update(caption="A time-sensitive choice", columns=["Case", "What it illustrates"])
    assert "generic_table" in raised()
    wrapper.update(caption="Readings", columns=["Variable", "Value"])
    assert "generic_table" not in raised()
    wrong = next(o for o in question["options"] if o["key"] != question["correct"])
    wrong["text"] = "All of the above"
    key = next(o for o in question["options"] if o["key"] == question["correct"])
    key["text"] += " because the condition holds for every reachable state of the search"
    assert {"all_of_above", "key_longest"} <= raised()


def test_summarised_code_and_long_dense_lists_are_flagged() -> None:
    # A State walkthrough typed each class on one line as plain text; a Taylor section ran
    # eight dense points in one list.
    content = study()
    unit = content["units"][0]
    source = unit["blocks"][0]["sources"]
    code = {
        "kind": "code",
        "sources": source,
        "language": "java",
        "code": (
            "class Closed implements FileState {\n    void open(File f) {\n"
            "        f.openResource();\n    }\n}"
        ),
        "explanation": "Opening a closed file opens its resource.",
    }
    unit["blocks"].append(code)
    points = [
        f"Point {n} states one more consequence of the approach in a full sentence."
        for n in range(8)
    ]
    unit["blocks"].append({"kind": "text", "sources": source, "points": points[:4]})

    def raised() -> set[str]:
        return {f["flag"] for f in quality_flags(StudyContent.model_validate(content), None)}

    assert not {"compressed_code", "long_list"} & raised()
    code["code"] = (
        "interface A {\n    void a();\n}\nclass B implements A {\n    public void a() {}\n}"
    )
    assert "compressed_code" in raised(), "two classes back to back"
    code["code"] = "void open(File f) { f.openResource(); f.setState(OPEN); }"
    assert "compressed_code" in raised(), "two statements on one line"
    code["language"] = "text"
    code["code"] = (
        "Initial: File { state; open(){switch(state)}; close(){switch(state)} }\n"
        "Interface: FileState { open(File); close(File); }"
    )
    unit["blocks"][-1]["points"] = points
    assert {"compressed_code", "long_list"} <= raised()


def test_a_shared_function_word_is_no_answer_cue_in_german_or_english() -> None:
    from types import SimpleNamespace as Option

    from tum_mcp.course.checks.report import option_flags

    prompt = "Welche Begründung widerlegt eine zulässige Zerlegung?"
    options = [
        Option(key="a", text="Abpumpen entfernt eine Klammer."),
        Option(key="b", text="Aufpumpen ändert nichts."),
        Option(key="c", text="Das Wort bleibt gleich lang."),
    ]

    def cues() -> list[object]:
        found = option_flags("u/q", prompt, options, "a")
        return [flag["detail"] for flag in found if flag["flag"] == "stem_key_overlap"]

    assert cues() == []
    options[0].text = "Jede Zerlegung entfernt eine Klammer."
    assert cues() and "zerlegung" in str(cues()[0]), "a shared content word is still a cue"


def test_a_sentence_copied_from_an_exemplar_is_ruled_on() -> None:
    from importlib.resources import files

    folder = files("tum_mcp") / "bundled/exemplars"
    exemplar = StudyContent.model_validate_json((folder / "study.json").read_bytes())
    copied = [f for f in quality_flags(exemplar, None) if f["flag"] == "exemplar_copy"]
    assert "bfs" in {f["item"] for f in copied}
    own = StudyContent.model_validate(study())
    assert not [f for f in quality_flags(own, None) if f["flag"] == "exemplar_copy"]


def test_a_part_heading_that_repeats_its_own_text_is_flagged() -> None:
    # A pilot sheet titled a part "1. Playing football" above the paragraph "Playing football".
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    block = next(b for b in exercise["statement"] if b["kind"] == "text")
    block.update(title="1. Playing football", paragraphs=["Playing football"])

    def flagged() -> bool:
        found = quality_flags(None, ExerciseContent.model_validate(payload))
        return any(f["flag"] == "repeated_title" for f in found if f["item"] == exercise["key"])

    assert flagged()
    block["title"] = "1."
    assert not flagged()


def test_a_workflow_step_that_computes_shows_its_formula() -> None:
    # A pilot's decision pattern said "multiply utilities by probabilities" with no formula.
    from importlib.resources import files

    from tum_mcp.course.content.exam import ExamContent
    from tum_mcp.course.content.exam_data import exam_item_flags

    exam = json.loads((files("tum_mcp") / "bundled/course_app/example/exam.json").read_bytes())
    pattern = exam["patterns"][0]
    step = pattern["workflow"][-1]
    step.pop("cases", None)
    step["do"] = "Compute the expected utility of each action."
    step["apply"] = {"text": "Multiply each utility by its probability and sum."}

    def flagged() -> bool:
        found = exam_item_flags(ExamContent.model_validate(exam))
        item = f"exam/pattern/{pattern['key']}"
        return any(f["flag"] == "bare_workflow" and f["item"] == item for f in found)

    assert flagged()
    step["apply"] = {"text": r"Use \(EU(a) = \sum_s P(s \mid a)\,U(s)\)."}
    assert not flagged()
    # An inline formula in the text carries its variables' meanings too.
    from tum_mcp.course.content.exam import Apply

    meaning = {"symbol": "EU(a)", "meaning": "the expected utility of action a"}
    _ = Apply.model_validate({"text": r"Use \(EU(a) = \sum_s P(s)\,U(s)\).", "symbols": [meaning]})
    with pytest.raises(ValidationError, match="Only an applied formula"):
        _ = Apply.model_validate({"text": "Weigh each outcome.", "symbols": [meaning]})
    # A wholly verbal workflow, such as choosing a design pattern, needs no `apply`.
    for each in pattern["workflow"]:
        each.pop("apply", None)
        each.pop("cases", None)
        each["do"] = "Name the force that changes between the two designs."
    assert not flagged()


def test_exam_answers_cite_declared_sources_and_mock_parts_have_answers() -> None:
    from importlib.resources import files

    from tum_mcp.course.content.exam import ExamContent

    exam = json.loads((files("tum_mcp") / "bundled/course_app/example/exam.json").read_bytes())
    ExamContent.model_validate(exam)
    # A self-check's model answer inside a drill cites only the pattern's sources.
    broken = deepcopy(exam)
    item = broken["patterns"][0]["drill"][0]
    answer = {"kind": "text", "sources": ["undeclared"], "paragraphs": ["An answer."]}
    item["check"] = {"kind": "self_check", "rubric": ["States it."], "model_answer": [answer]}
    with pytest.raises(ValidationError, match="cites only the pattern's sources"):
        ExamContent.model_validate(broken)
    # A forecast question with parts answers each of them.
    broken = deepcopy(exam)
    question = broken["mocks"][0]["questions"][0]
    question["parts"] = ["(a)", "(b)", "(c)", "(d)"][: len(question["solution"]["answers"]) + 1]
    with pytest.raises(ValidationError, match="one answer per part"):
        ExamContent.model_validate(broken)


def test_the_cheatsheet_needs_a_semester_map_with_every_idea_linked() -> None:
    # Three pilot exams drew no links, so the app showed no semester map at all.
    from importlib.resources import files

    from tum_mcp.course.content.exam import ExamContent
    from tum_mcp.course.content.exam_data import exam_item_flags

    exam = json.loads((files("tum_mcp") / "bundled/course_app/example/exam.json").read_bytes())

    def flagged() -> bool:
        found = exam_item_flags(ExamContent.model_validate(exam))
        return any(f["flag"] == "unlinked_map" and f["item"] == "exam/sheet" for f in found)

    assert not flagged()
    lone = exam["concepts"][0] | {"key": "lone-idea", "basis": "untested_core", "on_map": True}
    exam["concepts"].append(lone)
    assert flagged()
    lone["on_map"] = False
    assert not flagged()


def test_a_word_in_math_mode_is_flagged_and_text_or_a_matrix_passes() -> None:
    # A pilot's exam patterns wrote P(A=true) and P(pass real | warning) in math mode.
    content = study()
    key = content["units"][0]["key"]
    block = content["units"][0]["blocks"][0]

    def flagged(paragraph: str) -> bool:
        block["paragraphs"] = [paragraph]
        found = quality_flags(StudyContent.model_validate(content), None)
        return any(f["flag"] == "math_word" and f["item"] == key for f in found)

    assert flagged(r"Here \(P(A=true)\) holds.")
    assert not flagged(r"Here \(P(A=\mathrm{true})\) holds.")
    assert not flagged(r"Here \(\begin{pmatrix}1 & 0\end{pmatrix}\) is a row.")


def test_a_part_instruction_is_checked_when_only_its_label_is_reused() -> None:
    # Gate review: with an ungrouped guide the instruction appears only in `parts`, and the
    # answer is labelled "(a)"; exempting the labels dropped the whole parts field.
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]

    def typed(part: str) -> int:
        exercise["parts"] = [part]
        exercise["solution"]["answers"] = [exercise["solution"]["answers"][0] | {"label": "(a)"}]
        flags = quality_flags(None, ExerciseContent.model_validate(payload))
        return sum(
            int(str(f["detail"]).split(" ", 1)[0]) for f in flags if f["flag"] == "plain_math"
        )

    assert typed("(a) Compute ΔT using the two readings.") > typed("(a)")


def test_a_solved_file_is_still_checked_for_wrong_arithmetic() -> None:
    # Pre-gate review: exempting solved files from maths notation must not hide a wrong
    # result in their comments, which blocks on 0.29.1.
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    source = exercise["statement"][0]["sources"][0]
    exercise["statement"].append(
        {
            "kind": "files",
            "key": "project",
            "sources": [source],
            "description": "Single-file C program.",
            "origin": "authored",
            "files": [
                {
                    "path": "main.c",
                    "code": "/* TODO */\n",
                    "editable": True,
                    "solution": "/* Expected count after three ticks: 2 + 3 = 6 */\n",
                }
            ],
        }
    )
    flags = quality_flags(None, ExerciseContent.model_validate(payload))
    assert [f["detail"] for f in flags if f["flag"] == "arithmetic"] == [
        "2 + 3 = 6 (computes to 5)"
    ]
    # Gate review: so are words set in maths, and markup, which block on 0.29.1.
    project = exercise["statement"][-1]["files"][0]
    project["solution"] = "/* The actual condition is \\(P(A=true)\\). */\n"
    flags = quality_flags(None, ExerciseContent.model_validate(payload))
    assert any(f["flag"] == "math_word" for f in flags)
    project = exercise["statement"][-1]["files"][0]
    project["solution"] = "# **Loop invariant**\nint main(void) { return 0; }\n"
    flags = quality_flags(None, ExerciseContent.model_validate(payload))
    assert any(f["flag"] == "markdown_markup" for f in flags)


def test_part_labels_are_read_by_every_check_but_untypeset_maths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Gate review: a German sheet's part named "IN" is a word for the language check, which
    # 0.29.1 read it in; only the untypeset-maths scan skips part labels.
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    exercise["parts"] = ["IN"]
    exercise["solution"]["answers"] = [exercise["solution"]["answers"][0] | {"label": "IN"}]
    read: list[str] = []
    monkeypatch.setattr(report, "foreign_language", lambda text, _: read.append(text))
    report.language_flags({"exercises": "de"}, None, ExerciseContent.model_validate(payload), None)
    assert re.search(r"\bIN\b", read[0])


def test_a_heading_is_a_part_label_only_on_its_own_part() -> None:
    # Gate review: part (a)'s heading titled "δ" is untypeset maths, even though another
    # part is named δ; only the block a part starts at carries that part's label.
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    source = exercise["statement"][0]["sources"][0]
    steps = exercise["steps"]

    def typed(first_title: str) -> int:
        exercise["parts"] = ["(a) Compute voltage.", "δ"]
        exercise["part_blocks"] = {"(a) Compute voltage.": "part-a", "δ": "part-b"}
        exercise["statement"][1:] = [
            {
                "kind": "text",
                "key": key,
                "title": title,
                "sources": [source],
                "paragraphs": ["Use the four readings."],
            }
            for key, title in (("part-a", first_title), ("part-b", "Reading"))
        ]
        answer = exercise["solution"]["answers"][0]
        exercise["solution"]["answers"] = [
            answer | {"label": "(a)"},
            answer | {"label": "δ"},
        ]
        exercise["steps"] = steps[:2]
        for step, part in zip(exercise["steps"], exercise["parts"], strict=True):
            step["part"] = part
        flags = quality_flags(None, ExerciseContent.model_validate(payload))
        return sum(
            int(str(f["detail"]).split(" ", 1)[0]) for f in flags if f["flag"] == "plain_math"
        )

    assert typed("δ") > typed("Voltage")


def test_a_definition_title_study_does_not_show_is_reported() -> None:
    # RtS (F1): definitions carried section titles that Study never shows, so 4 of 10
    # headings were lost. Study renders as 0.29.1 does; the report names each such title.
    value = study()
    unit = value["units"][0]
    source = unit["blocks"][0]["sources"][0]
    definition = {
        "kind": "definition",
        "term": "Utilisation",
        "statement": "The share of time the tasks need.",
        "sources": [source],
    }
    unit["blocks"] += [
        definition | {"title": "Utilisation"},
        definition | {"term": "Capacity", "title": "Bounds"},
    ]
    flags = quality_flags(StudyContent.model_validate(value), None)
    hidden = [f for f in flags if f["flag"] == "definition_title_unshown"]
    assert [f["item"] for f in hidden] == [f"{unit['key']}/Bounds"]
    assert "'Bounds'" in hidden[0]["detail"]


def test_a_heading_no_part_starts_at_is_not_a_part_label() -> None:
    # Gate review: with no part_blocks, an unkeyed statement heading titled like a part
    # matched "no mapping" to "no key" and skipped plain_math.
    payload = exercises()
    exercise = payload["sets"][0]["exercises"][0]
    source = exercise["statement"][0]["sources"][0]
    exercise["parts"] = ["δ"]
    exercise["solution"]["answers"] = [exercise["solution"]["answers"][0] | {"label": "δ"}]

    def typed(title: str) -> int:
        exercise["statement"][1:] = [
            {"kind": "text", "title": title, "sources": [source], "paragraphs": ["Use it."]}
        ]
        flags = quality_flags(None, ExerciseContent.model_validate(payload))
        return sum(
            int(str(f["detail"]).split(" ", 1)[0]) for f in flags if f["flag"] == "plain_math"
        )

    assert typed("δ") > typed("Data")


def test_only_a_files_block_has_solved_code() -> None:
    # Gate review: a walkthrough's nodes keyed `path` and `solution` matched the solved-file
    # exemption, which hid the untypeset maths in the node value.
    assert report.plain_math({"node_values": {"path": "visited", "solution": "δ = 4"}})
    files = {"kind": "files", "files": [{"path": "main.c", "solution": "int δ = 4;"}]}
    assert not report.plain_math(files)


def test_drawn_walkthrough_values_are_no_teaching_words() -> None:
    # Gate review: three-word node values on every step cleared thin_for_minutes without any
    # teaching prose; they are labels drawn on the stage.
    step = {
        "action": "Relax the edge.",
        "node_values": {f"n{n}": "d equals four" for n in range(10)},
    }
    assert report._words({"steps": [step] * 5}) == 3 * 5
    marks = [{"cell": f"{n}:0", "label": "start cell"} for n in range(10)]
    assert report._words({"steps": [{"action": "Move.", "grid_marks": marks}] * 2}) == 2
    series = ["observed-estimated-worst-case-end-to-end-response-time-by-job"]
    assert report._words({"steps": [{"action": "Plot.", "series": series}] * 2}) == 2
    # A code stage's step marks the lines running as "12-18".
    assert report._words({"steps": [{"action": "Run it.", "lines": "12-18"}] * 10}) == 20
    # Nor is a list's marker style.
    assert report._words({"steps": ["Go."], "steps_marker": "lower-alpha"}) == 1
    # Nor is the file a project opens with.
    assert report._words({"kind": "files", "description": "A counter.", "open": "main.py"}) == 2


def test_practice_comparison_is_solvable_without_answers_or_grid_alt_text() -> None:
    value = study()
    unit = value["units"][0]
    q = unit["questions"][0]
    q["prompt"] = "Which search should you use for this puzzle, and why?"
    q["blocks"] = [
        {
            "kind": "grid",
            "sources": [unit["sources"][0]["key"]],
            "description": "Compare tree search or graph search. Slide the tiles to the goal.",
            "grids": [{"key": "start", "cells": [["3", "1"], ["", "2"]]}],
        }
    ]
    q["options"][0]["text"] = "Either: both generate the same nodes."
    q["options"][1]["text"] = "Neither applies to sliding puzzles."

    def flagged() -> bool:
        return any(
            f["flag"] == "practice_context"
            for f in quality_flags(StudyContent.model_validate(value), None)
        )

    assert flagged()
    q["prompt"] = "Which search suits this puzzle, tree search or graph search?"
    assert flagged()
    q["prompt"] = (
        "Slide an adjacent tile into the blank to reach 1, 2 above 3, blank. "
        "Memory fits all boards. Which avoids expanding a board twice, "
        "tree search or graph search?"
    )
    assert not flagged()
    solved = q["prompt"]
    q["prompt"] = "Using the previous question, which method avoids repetition?"
    assert flagged()
    q["prompt"] = solved
    q["recall"] = [{"block": "missing-section", "label": "Search", "cue": "What is remembered?"}]
    with pytest.raises(ValidationError, match="recall must name"):
        StudyContent.model_validate(value)
    other = value["units"][1]
    other["blocks"][0]["key"] = "earlier-method"
    ref = q["recall"][0]
    ref["unit"] = other["key"]
    with pytest.raises(ValidationError, match="unknown Recall passage"):
        StudyContent.model_validate(value)
    ref["block"] = "earlier-method"
    StudyContent.model_validate(value)
    q["recall"].append(dict(ref))
    with pytest.raises(ValidationError, match="distinct target"):
        StudyContent.model_validate(value)
