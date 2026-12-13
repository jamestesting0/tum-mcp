"""Evidence/side-effect checks support, but cannot grade, proposed tutoring decisions."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from relations_fixture import linked_project

from tum_mcp.course.relations.packet import encoded
from tum_mcp.course.relations.query import context, impact

CASES = json.loads(
    (Path(__file__).parents[1] / "fixtures/course_relations/use-cases.json").read_bytes()
)


pytestmark = pytest.mark.usefixtures("lecture_extension")


@pytest.fixture(scope="module")
def linked_projects(
    tmp_path_factory: pytest.TempPathFactory,
) -> Callable[[frozenset[str]], Path]:
    cache: dict[frozenset[str], Path] = {}

    def get(workspaces: frozenset[str]) -> Path:
        root = cache.get(workspaces)
        if root is None:
            label = "-".join(sorted(workspaces)) or "empty"
            root = linked_project(
                tmp_path_factory.mktemp(f"relations-{label}"), workspaces=workspaces
            )
            cache[workspaces] = root
        return root

    return get


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_tutoring_use_case_evidence_and_read_only_scope(
    linked_projects: Callable[[frozenset[str]], Path], case
):
    root = linked_projects(frozenset(case["available_workspaces"]))
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    selector = case["selector"]
    packet = impact(root, selector["source"]) if "source" in selector else context(root, **selector)
    ids = {item["id"] for item in packet["items"]}
    assert set(case["expected_refs"]) <= ids
    if case["id"] == "U1":
        assert packet["status"] == "empty" and packet["scope"]["present"] == []
    if case["id"] == "U12":
        selected = next(item for item in packet["items"] if item["id"] in case["expected_refs"])
        assert selected["tags"]["role"] == "enrichment"
    assert b"SOLUTION_SECRET" not in encoded(packet)
    assert "mastery" not in packet and "readiness" not in packet
    assert before == {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
