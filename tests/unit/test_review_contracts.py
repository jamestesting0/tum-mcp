from dataclasses import replace
from string import Formatter

import pytest

from tum_mcp.course.review import loop, registry, runner
from tum_mcp.course.review.items import ReviewItem, blocks_of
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
    "keys",
    [("1", None), ("1", "2", None), (None, "0"), ("a", "a", "1")],
    ids=["key-1-then-unkeyed", "keys-1-2-then-unkeyed", "unkeyed-then-key-0", "repeated-key"],
)
def test_every_list_element_keeps_its_own_fingerprint(keys: tuple[str | None, ...]) -> None:
    # PR 86 review: block keys are optional and "1" is a valid key, so a keyed block and a later
    # unkeyed block at index 1 shared the block name "blocks:1". The later element's fingerprint
    # replaced the keyed one's, and an edit to the keyed block left every verdict current.
    def value(edited: int | None) -> dict:
        return {
            "blocks": [
                {"text": f"Block {index}" + (" edited" if index == edited else "")}
                | ({"key": key} if key is not None else {})
                for index, key in enumerate(keys)
            ]
        }

    names = [name for name in blocks_of(value(None)) if not name.startswith("@")]
    assert len(names) == len(keys)
    for index in range(len(keys)):
        assert blocks_of(value(index)) != blocks_of(value(None))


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
