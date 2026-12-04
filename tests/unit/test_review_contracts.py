import json
from dataclasses import replace
from string import Formatter

import pytest

from tum_mcp.course.review import loop, registry, runner
from tum_mcp.course.review.items import ReviewItem
from tum_mcp.course.review.ledger import Verdict
from tum_mcp.errors import CampusError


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


def test_the_passage_file_keeps_one_line_per_passage_with_line_breaks_in_paths() -> None:
    # Gate review: a part's own text names its statement block, so a path may hold a line
    # break; written raw, it split one passage over two lines and shifted its location.
    lines = [
        ("part_blocks.(a) Compute the time.\nUse two readings.", "part-a"),
        ("caption", "Next\u0085line and\tmore"),
    ]
    rows = loop._passage_file(lines).decode().splitlines()
    assert [tuple(json.loads(f'"{cell}"') for cell in row.split("\t")) for row in rows] == lines


@pytest.mark.parametrize("field", ["checks", "findings"])
def test_a_repair_replaces_a_malformed_part_of_the_original_answer(field: str) -> None:
    # Gate review: a reply with `checks: null` was sent for repair, then merging the repaired
    # answer called update() on null and stopped the run before recording it.
    original = {"packet": "p", "items": [{"item": "study/a", "checks": {}, "findings": []}]}
    original["items"][0][field] = None
    repair = {
        "items": [
            {
                "item": "study/a",
                "checks": {"clarity.one_reading": {"verdict": "pass"}},
                "findings": [{"check": "clarity.one_reading", "why": "w", "fix": "f"}],
            }
        ]
    }
    (merged,) = runner.merge_answers(original, repair)["items"]
    assert merged["checks"] == {"clarity.one_reading": {"verdict": "pass"}}
    assert merged["findings"] == [{"check": "clarity.one_reading", "why": "w", "fix": "f"}]


def test_a_repair_that_leaves_a_malformed_field_out_keeps_it_for_refusal() -> None:
    # Gate review: filling a left-out malformed field with an empty one recorded the answer
    # and dropped what the field held; kept as given, recording refuses it again.
    original = {"packet": "p", "items": [{"item": "study/a", "checks": {}, "findings": {}}]}
    verdict = {"verdict": "pass"}
    repair = {"items": [{"item": "study/a", "checks": {"clarity.one_reading": verdict}}]}
    (merged,) = runner.merge_answers(original, repair)["items"]
    assert merged["findings"] == {}
    assert merged["checks"] == {"clarity.one_reading": verdict}


def test_a_malformed_repair_is_not_merged() -> None:
    original = {"packet": "p", "items": [{"item": "study/a", "checks": {}, "findings": []}]}
    with pytest.raises(CampusError, match="malformed"):
        runner.merge_answers(original, {"items": [{"item": "study/a", "findings": {}}]})
