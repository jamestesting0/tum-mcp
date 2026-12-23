"""Walkthrough, guide and interaction checks split from test_study_visuals for xdist balance."""

import json
import os
from pathlib import Path

import pytest
from documents import content_file
from playwright.sync_api import Page
from test_study_visuals import CORPUS, invoke

from tum_mcp.course.app.build import build, read_content
from tum_mcp.course.app.visuals import report_path

browser = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1",
    reason="Owned browser checks require TUM_MCP_BROWSER_INTEGRATION=1.",
)
pytestmark = pytest.mark.usefixtures("reuse_visuals_browser")


@browser
def test_walkthrough_stages_are_measured_without_losing_their_authored_geometry(
    demo_project: Path,
) -> None:
    # A real trial crashed by comparing its painted graph to the walkthrough wrapper,
    # which has no nodes or edges; plot marks live in the stage as well.
    project = demo_project
    invoke("visuals", str(project), "--unit", "components", "--json")
    content = read_content(project)
    unit = next(unit for unit in content.units if unit.key == "components")
    record = json.loads(report_path(project).read_bytes())["items"]["study/components"]
    by_id = {entry["id"]: entry for entry in record["visuals"]}
    for index, block in enumerate(unit.blocks):
        if block.kind != "walkthrough" or block.stage.kind not in {"diagram", "plot"}:
            continue
        measured = by_id[f"block:{index}"]["widths"]["desktop"]
        assert measured["facts"]["minTextPx"] >= 12
        assert not any(f["code"] == "fidelity" for f in measured["findings"])
    assert any(
        block.kind == "walkthrough" and block.stage.kind == "diagram" for block in unit.blocks
    )


@browser
@pytest.mark.parametrize("long", [False, True], ids=["dots", "jump-menu"])
def test_walkthrough_last_steps_are_measured_and_captured(
    demo_project: Path, monkeypatch: pytest.MonkeyPatch, long: bool
) -> None:
    from tum_mcp.course.app import visuals

    project = demo_project
    if long:
        path = content_file(project, "study")
        content = json.loads(path.read_bytes())
        walk = next(
            block
            for block in content["units"][0]["blocks"]
            if block.get("key") == "walkthrough-graph"
        )
        for count, run in ((8, walk), (9, walk["variant"])):
            steps = run["steps"]
            steps[-1:-1] = [
                steps[-2] | {"action": f"Inspect pending branch {index}."}
                for index in range(count - len(steps))
            ]
        path.write_text(json.dumps(content), encoding="utf-8")
        build(project, publish=False)
    css = project / "app" / "styles.css"
    clean_css = css.read_text(encoding="utf-8")
    css.write_text(
        clean_css
        + '\n.graph g.active[data-node-key="g"] text { font-size: 6px !important; }\n'
        + '.graph-region:has([data-node-key="g"]) { width: 120px !important; }\n',
        encoding="utf-8",
    )
    captions: list[str] = []
    original = visuals._sheets

    def sheets(page: Page, shots: list[tuple[str, bytes]], width: int, stem: Path) -> list[Path]:
        captions.extend(caption for caption, _ in shots)
        return original(page, shots, width, stem)

    monkeypatch.setattr(visuals, "_sheets", sheets)
    result = invoke("visuals", str(project), "--unit", "components", "--json")
    unit = next(unit for unit in read_content(project).units if unit.key == "components")
    index = next(i for i, block in enumerate(unit.blocks) if block.key == "walkthrough-graph")
    visual_id = f"block:{index}"
    assert any(
        defect["visual"] == visual_id
        and defect["code"] == "tiny_text"
        and defect["detail"].endswith(" (last step)")
        for defect in result["defects"]
    )
    assert (
        sum(
            f" · {visual_id} · " in caption and caption.endswith(" · last step")
            for caption in captions
        )
        == 2
    )
    assert (
        sum(
            f" · {visual_id} · " in caption and caption.endswith(" · last step · whole drawing")
            for caption in captions
        )
        == 2
    )
    assert any(note["visual"] == visual_id for note in result["notes"])
    assert all(defect["code"] != "scrolls" for defect in result["defects"])
    if long:
        # The interaction checker must count menu entries rather than absent dots too.
        css.write_text(clean_css, encoding="utf-8")
        interacted = invoke("visuals", str(project), "--unit", "components", "--interact", "--json")
        assert interacted["problems"] == []


@browser
def test_grid_walkthroughs_receive_first_and_last_step_captures(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app import visuals

    path = content_file(project, "study")
    content = json.loads(path.read_bytes())
    unit = content["units"][0]
    scenario = json.loads((CORPUS.parent / "grid_scenarios.json").read_bytes())["walkthroughs"][0]
    scenario["sources"] = [unit["sources"][0]["key"]]
    unit["blocks"] = [scenario]
    path.write_text(json.dumps(content), encoding="utf-8")
    build(project, publish=False)
    captions: list[str] = []
    original = visuals._sheets

    def sheets(page: Page, shots: list[tuple[str, bytes]], width: int, stem: Path) -> list[Path]:
        captions.extend(caption for caption, _ in shots)
        return original(page, shots, width, stem)

    monkeypatch.setattr(visuals, "_sheets", sheets)
    result = invoke("visuals", str(project), "--unit", unit["key"], "--json")

    assert result["passed"], result["defects"]
    record = json.loads(report_path(project).read_bytes())["items"][f"study/{unit['key']}"]
    assert [(entry["id"], entry["kind"]) for entry in record["visuals"]] == [("block:0", "grid")]
    assert sum(caption.endswith(" · last step") for caption in captions) == 1
    assert len(captions) == 2


@browser
def test_every_stepper_pill_and_search_on_the_demo_responds(demo_project: Path) -> None:
    # Given the component demo, which shows every stepper, pill and the search.
    project = demo_project
    # When the smoke uses each control as a student would.
    result = invoke("visuals", str(project), "--interact", "--json")
    # Then every control responds, with no script errors.
    assert result["problems"] == [] and result["controls"] >= 10


@browser
def test_an_open_guide_of_another_part_keeps_its_own_step_id(exercise_project: Path) -> None:
    # Part (a)'s guide stays open while the check visits part (b)'s step, so its diagram is
    # painted beside (b)'s table at the same block index; also covers nested per-part guides.
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    source = exercise["sources"][0]["key"]
    text = exercise["statement"][0]
    exercise["statement"] = [{**text, "key": "question-a"}, {**text, "key": "question-b"}]
    exercise["parts"] = ["(a)", "(b)"]
    exercise["part_blocks"] = {"(a)": "question-a", "(b)": "question-b"}
    answer = exercise["solution"]["answers"][0]
    exercise["solution"]["answers"] = [{**answer, "label": "(a)"}, {**answer, "label": "(b)"}]
    first, second, third = exercise["steps"]
    first["part"], second["part"], third["part"] = "(a)", "(b)", "(b)"
    first["blocks"] = [
        {
            "kind": "diagram",
            "title": "Two states",
            "sources": [source],
            "description": "State S leads to state G.",
            "nodes": [
                {"key": "s", "label": "S", "row": 0, "col": 0, "shape": "circle"},
                {"key": "g", "label": "G", "row": 0, "col": 1, "shape": "circle"},
            ],
            "edges": [{"start": "s", "end": "g", "directed": True}],
            "frames": [{"caption": "S is expanded first; its only successor is G."}],
            "state_labels": "caption",
        }
    ]
    second["blocks"] = [
        {
            "kind": "table",
            "caption": "Path costs",
            "sources": [source],
            "columns": ["Existing", "Candidate"],
            "rows": [["5", "3"]],
        }
    ]
    path.write_text(json.dumps(payload), encoding="utf-8")
    build(exercise_project, publish=False)

    result = invoke(
        "visuals", str(exercise_project), "--exercise", "sheet-1/sample-relaxation", "--json"
    )
    assert result["passed"], result["defects"]
    record = json.loads(report_path(exercise_project).read_bytes())["items"][
        "exercises/sheet-1/sample-relaxation"
    ]
    kinds = {visual["id"]: visual["kind"] for visual in record["visuals"]}
    assert kinds[f"step:{first['key']}:0"] == "diagram"
    assert kinds[f"step:{second['key']}:0"] == "table"


@browser
def test_the_interaction_check_answers_numeric_practice_questions(project: Path) -> None:
    # Covers both plain-text and math-prompt numeric practice questions: each answered numeric
    # question adds one exercised control while plain choice questions stay on reading checks.
    path = content_file(project, "study")
    content = json.loads(path.read_bytes())
    question = content["units"][0]["questions"][0]
    del question["blocks"]
    question["explanation"] = "Each of the six edges adds two to the degree sum, so it is 12."
    unit = content["units"][0]["key"]

    def controls() -> int:
        path.write_text(json.dumps(content), encoding="utf-8")
        build(project, publish=False)
        result = invoke("visuals", str(project), "--unit", unit, "--interact", "--json")
        assert result["problems"] == []
        return result["controls"]

    as_choice = controls()
    del question["options"], question["correct"]
    question["answer"] = {"kind": "numeric", "answer": 12, "feedback": "Each edge adds two."}
    math_question = {
        **question,
        "key": f"{question['key']}-math",
        "prompt": r"A simple graph has \(|E| = 6\). What is the sum of all degrees?",
    }
    content["units"][0]["questions"].append(math_question)
    assert controls() == as_choice + 2
