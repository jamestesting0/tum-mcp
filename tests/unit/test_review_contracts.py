import json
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


def test_the_passage_file_keeps_one_line_per_passage_with_line_breaks_in_paths() -> None:
    # Gate review: a part's own text names its statement block, so a path may hold a line
    # break; written raw, it split one passage over two lines and shifted its location.
    lines = [
        ("part_blocks.(a) Compute the time.\nUse two readings.", "part-a"),
        ("caption", "Next\u0085line and\tmore"),
    ]
    rows = loop._passage_file(lines).decode().splitlines()
    assert [tuple(json.loads(f'"{cell}"') for cell in row.split("\t")) for row in rows] == lines


def test_passage_files_of_nested_items_never_overlap() -> None:
    # Gate review: a lecture note keyed like its lecture's passage file name made that file the
    # note's folder too, and the round could not open. The files lie side by side.
    body = b"title\tLecture\n"
    lecture = loop._passages_name("lecture/one", body)
    note = loop._passages_name(f"lecture/one/{lecture.rsplit('/', 1)[-1]}", body)
    assert lecture != note and lecture.rsplit("/", 1)[0] == note.rsplit("/", 1)[0]
