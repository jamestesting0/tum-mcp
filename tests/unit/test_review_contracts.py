from dataclasses import replace
from string import Formatter

import pytest

from tum_mcp.course.review import loop, registry, runner
from tum_mcp.course.review.items import ReviewItem
from tum_mcp.course.review.ledger import Verdict


@pytest.mark.parametrize("check", registry.checks().values(), ids=list(registry.checks()))
def test_a_changed_check_version_invalidates_an_unchanged_content_verdict(
    check: registry.Check,
) -> None:
    value = {"title": "Synthetic teaching"}
    item = ReviewItem("study/topic", check.profiles[0], "Topic", value)
    verdict = Verdict(
        verdict="pass",
        method="read",
        round=1,
        provenance="fresh",
        fingerprint=loop.covered(item, ("*",), check.id),
        version=check.version,
    )
    assert loop.is_current(verdict, check, item)
    assert not loop.is_current(verdict, replace(check, version=check.version + 1), item)


@pytest.mark.parametrize(
    ("template", "fields"),
    [
        (runner.PROMPT, {"packet", "tools"}),
        (runner.REPAIR_PROMPT, {"packet", "answer", "problems", "tools"}),
        (runner.PLAN_PROMPT, {"packet"}),
    ],
    ids=["review", "repair", "plan"],
)
def test_checker_templates_accept_only_the_fields_supplied_by_the_runner(
    template: str, fields: set[str]
) -> None:
    parsed = {field for _, field, _, _ in Formatter().parse(template) if field is not None}
    assert parsed == fields
    _ = template.format(**dict.fromkeys(fields, "synthetic-packet.json"))


def test_the_passage_file_keeps_node_values_named_like_structure_fields() -> None:
    # Gate review: a node may be named `active`, so its shown value is text a student reads,
    # while a step's own `active` field only names nodes and stays out of the passage file.
    step = {"caption": "Expand the cheapest node.", "active": "n1", "frontier": ["n2"]}
    value = {"steps": [step | {"node_values": {"active": "Cost 42", "n2": "Cost 7"}}]}
    item = ReviewItem("study/topic", "study-unit", "Topic", value)
    assert loop._passages(item) == [
        ("steps[0].caption", "Expand the cheapest node."),
        ("steps[0].node_values.active", "Cost 42"),
        ("steps[0].node_values.n2", "Cost 7"),
    ]
