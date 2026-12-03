import json
import re
import shlex
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest
from documents import content_file
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app.browser_evidence import BrowserBuild, build_files, save_receipt
from tum_mcp.course.review import loop, registry
from tum_mcp.course.review.models import CRITERIA
from tum_mcp.errors import CampusError

RULED = "The situation is one plain fact the prompt states."


@pytest.fixture(autouse=True)
def one_packet_per_item(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the fixture lesson in one packet; batching tests set their own smaller bound."""
    monkeypatch.setattr(loop, "PACKET_VERDICTS", 100)


def read_packet(project: Path, name: str) -> dict:
    """A packet with each item's passages read from its passage file, as a checker reads them."""
    packet = json.loads((project / name).read_text(encoding="utf-8"))
    for entry in packet["items"]:
        lines = (project / entry["passages"]["path"]).read_text(encoding="utf-8")
        entry["passages"] = [
            {"path": path, "text": json.loads(f'"{text}"')}
            for path, _, text in (line.partition("\t") for line in lines.splitlines())
        ]
    return packet


def packets(project: Path, opened: dict) -> list[dict]:
    return [read_packet(project, entry["path"]) for entry in opened["packets"]]


def answer(packet: dict, fail: dict[str, str] | None = None, covers: dict | None = None) -> dict:
    """A synthetic checker: it quotes each item's first passage for every verdict."""
    items = []
    for entry in packet["items"]:
        first = next(
            (
                p
                for p in entry["passages"]
                if re.fullmatch(r"blocks\[\d+\]\.paragraphs\[0\]", p["path"])
            ),
            entry["passages"][0],
        )
        quote, location = first["text"][:40], first["path"]
        checks, findings = {}, []
        for check in entry["needs"]:
            if (fail or {}).get(entry["item"]) == check:
                checks[check] = {"verdict": "fail", "method": "read"}
                findings.append(
                    {
                        "check": check,
                        "quote": quote,
                        "location": location,
                        "why": "Synthetic defect.",
                        "fix": "Rewrite the passage.",
                    }
                )
                continue
            checks[check] = {
                "verdict": "pass",
                "method": "read",
                "quote": quote,
                "location": location,
                "reason": "The closest call still passes.",
                "evidence": "Synthetic script output.",
            } | (
                {"covers": covers[entry["item"]][check]}
                if covers and check in covers.get(entry["item"], {})
                else {}
            )
        items.append(
            {
                "item": entry["item"],
                "checks": checks,
                "findings": findings,
                "verify": [
                    {
                        "finding": f["id"],
                        "resolved": True,
                        "reason": "Changed.",
                        "quote": next(
                            p["text"][:40] for p in entry["passages"] if p["path"] == f["location"]
                        ),
                    }
                    for f in entry["verify"]
                ],
                "flags": [
                    {"key": flag["key"], "ruling": "not_applicable", "reason": RULED}
                    for flag in entry["report"]
                    if flag.get("needs_ruling")
                ],
                "visuals": [
                    {"visual": key, "scores": dict.fromkeys(CRITERIA, 3)}
                    for key in entry["visuals"]
                ],
            }
        )
    return {"packet": packet["id"], "items": items}


def check_all(project: Path, **options) -> list[dict]:
    opened = loop.next_round(project)
    sent = packets(project, opened)
    for packet in sent:
        loop.record(project, answer(packet, **options), "fresh")
    return sent


def edit_first_block(project: Path) -> str:
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    unit = document["units"][0]
    block = unit["blocks"][0]
    block["paragraphs"] = [block["paragraphs"][0] + " Each step names its reason."]
    path.write_text(json.dumps(document))
    return f"study/{unit['key']}"


@pytest.mark.parametrize("layout", ["single", "owner_first", "owner_last"])
def test_one_defect_can_fail_four_checks_without_multiple_scores(
    project: Path, layout: str
) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    response = answer(packet)
    item = response["items"][0]
    checks = (
        "clarity.one_reading",
        "cohesion.linked",
        "intuition.reasons",
        "representation.shape_fits",
    )
    for check in checks:
        item["checks"][check] = {"verdict": "fail", "method": "read"}
    passage = packet["items"][0]["passages"][0]
    finding = {
        "check": checks[0],
        "location": passage["path"],
        "quote": passage["text"],
        "why": "The student encounters an unclear step.",
        "fix": "Explain the step.",
        "score": 2,
    }
    if layout != "single":
        item["findings"] = [
            finding | {"also": list(checks[1:])},
            *[
                finding | {"check": check, "why": f"Another description {index}.", "score": 1}
                for index, check in enumerate(checks[1:], 1)
            ],
        ]
        if layout == "owner_last":
            item["findings"].append(item["findings"].pop(0))
    else:
        item["findings"] = [finding | {"also": list(checks[1:])}]

    result = loop.record(project, response, "fresh")

    record = loop.load(project).record(item["item"])
    assert result["opened"] == 1
    assert len(record.findings) == 1
    stored = record.findings[0]
    assert stored.check == checks[0] and stored.also == checks[1:]
    assert stored.why == finding["why"] and stored.fix == finding["fix"]
    assert stored.score == (2 if layout == "single" else 1)
    scores = record.scores(registry.dimensions("study-unit"))
    assert scores["clarity"] == stored.score
    assert {scores[name] for name in ("cohesion", "intuition", "representation")} == {3}
    assert all(record.checks[check].verdict == "fail" for check in checks)
    assert all(record.checks[check].finding_ids == (stored.id,) for check in checks)
    assert loop.record(project, response, "fresh")["opened"] == 0
    assert loop.load(project).record(item["item"]) == record


@pytest.mark.parametrize("answer_check", ["clarity.one_reading", "intuition.reasons"])
def test_record_item_adds_explicit_links_to_existing_owner(
    tmp_path: Path, answer_check: str
) -> None:
    from tum_mcp.course.review.items import ReviewItem, blocks_of
    from tum_mcp.course.review.ledger import ItemRecord

    owner, linked = "clarity.one_reading", "intuition.reasons"
    quote = "The next step follows."
    value = {"blocks": [{"kind": "prose", "paragraphs": [quote]}]}
    item = ReviewItem("study/steps", "study-unit", "Steps", value, blocks_of(value))
    context = loop.Context(
        tmp_path,
        {item.key: item},
        [],
        {},
        records={item.key: ItemRecord(item=item.key)},
    )
    finding = {
        "check": owner,
        "quote": quote,
        "location": "blocks[0].paragraphs[0]",
        "why": "The step omits the rule explaining the transition.",
        "fix": "Explain the transition using the rule and its current inputs.",
    }
    asked = {"needs": [owner], "verify": [], "visuals": [], "rule": [], "report": []}
    checks = {owner: {"verdict": "fail", "method": "read"}}
    initial = {
        "findings": [finding],
        "checks": checks,
    }
    problems: list[dict[str, str]] = []
    assert loop._record_item(context, item, asked, initial, 1, "fresh", problems) == (1, 0)
    assert problems == []
    original = context.record(item.key).findings[0]
    asked["needs"] = [owner, linked]
    checks[linked] = {"verdict": "fail", "method": "read"}
    response = {
        "checks": checks,
        "findings": [
            finding | {"check": answer_check, "also": [linked if answer_check == owner else owner]}
        ],
    }

    result = loop._record_item(context, item, asked, response, 2, "fresh", problems)

    assert result == (0, 0)
    assert problems == []
    record = context.record(item.key)
    assert record.findings == (original.model_copy(update={"also": (linked,)}),)
    assert all(record.checks[check].verdict == "fail" for check in (owner, linked))
    assert all(record.checks[check].finding_ids == (original.id,) for check in (owner, linked))
    assert loop._record_item(context, item, asked, response, 2, "fresh", problems) == (0, 0)
    assert problems == []
    assert context.record(item.key) == record


@pytest.mark.parametrize(
    "linked", [["clarity.one_reading"], ["clarity.case_observable"], ["cohesion.linked"]]
)
def test_finding_keeps_owner_and_drops_invalid_linked_check(
    project: Path, linked: list[str]
) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    response["items"][0]["findings"][0]["also"] = linked

    loop.record(project, response, "fresh")

    findings = loop.load(project).record(key).findings
    assert [(f.check, f.also) for f in findings] == [("clarity.one_reading", ())]


def test_finding_refuses_malformed_also(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    response["items"][0]["findings"][0]["also"] = "clarity.case_observable"

    with pytest.raises(CampusError, match="also"):
        loop.record(project, response, "fresh")

    assert not loop.load(project).record(key).findings


@pytest.mark.parametrize("also", [1, "clarity.case_observable"], ids=["number", "text"])
def test_a_changed_pending_finding_with_malformed_also_is_refused_for_repair(
    project: Path, also: object
) -> None:
    # Release gate: when a pending packet's block changed, a finding with "also": 1 crashed
    # recording while its stale finding was dropped.
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    finding = response["items"][0]["findings"][0]
    assert finding["location"].startswith("blocks[0].")
    finding["also"] = also
    assert edit_first_block(project) == key

    # A malformed answer on a changed item is refused whole, as before partial recording.
    with pytest.raises(loop.AnswerError, match="content changed since the packet") as refused:
        loop.record(project, response, "fresh")
    assert [problem["kind"] for problem in refused.value.problems] == ["item"]
    assert not loop.load(project).record(key).findings

    # The repaired answer records: the finding on the edited block is asked again.
    finding["also"] = []
    loop.record(project, response, "fresh")
    assert not loop.load(project).record(key).findings


def test_also_drops_current_profile_check_not_asked_in_packet(project: Path) -> None:
    from tum_mcp.course.review.ledger import read_record

    loop.start(project, workspaces=("study",))
    original = packets(project, loop.next_round(project))
    entry = original[0]["items"][0]
    key = entry["item"]
    current = "correctness.source_match"
    unchanged = [block for block in entry["blocks"] if block.startswith("blocks:")][-1]
    for packet in original:
        loop.record(project, answer(packet, covers={key: {current: [unchanged]}}), "fresh")
    edit_first_block(project)
    packet = next(
        p
        for p in packets(project, loop.verify_round(project))
        if any(item["item"] == key for item in p["items"])
    )
    entry = next(item for item in packet["items"] if item["item"] == key)
    assert current not in entry["needs"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    next(item for item in response["items"] if item["item"] == key)["findings"][0]["also"] = [
        current
    ]

    loop.record(project, response, "fresh")

    stored = read_record(project, key).findings[-1]
    assert stored.check == "clarity.one_reading" and stored.also == ()


def test_old_review_record_without_also_still_loads(project: Path) -> None:
    from tum_mcp.course.review.ledger import read_record

    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    loop.record(project, answer(packet, fail={key: "clarity.one_reading"}), "fresh")
    path = project / f".tum-mcp/review/items/{key}.json"
    stored = json.loads(path.read_bytes())
    stored["findings"][0].pop("also", None)
    path.write_text(json.dumps(stored))

    assert read_record(project, key).findings[0].also == ()


def test_findings_with_different_quotes_are_not_merged(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    original = response["items"][0]["findings"][0]
    other = next(
        passage
        for passage in packet["items"][0]["passages"]
        if passage["path"] == original["location"]
    )
    assert len(other["text"]) > len(original["quote"])
    response["items"][0]["findings"].append(original | {"quote": other["text"]})

    assert loop.record(project, response, "fresh")["opened"] == 2
    assert len(loop.load(project).record(key).findings) == 2


@pytest.mark.parametrize("separate_answers", [False, True])
def test_independent_defects_with_same_quote_keep_both_repairs(
    project: Path, separate_answers: bool
) -> None:
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    document["units"][0]["blocks"][0]["paragraphs"] = ["The probability of Q is 1.4."]
    path.write_text(json.dumps(document))
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    owner, other = "correctness.source_match", "clarity.terms_defined"
    response = answer(packet, fail={key: owner})
    item = response["items"][0]
    first = item["findings"][0]
    first.update(
        why="A probability above one is mathematically wrong.",
        fix="Correct 1.4 to the source probability 0.4.",
    )
    if separate_answers:
        loop.record(project, response, "fresh")
    item["checks"][other] = {"verdict": "fail", "method": "read"}
    second = first | {
        "check": other,
        "why": "The symbol Q has no definition.",
        "fix": "Define Q before giving its probability.",
    }
    item["findings"].append(second)

    result = loop.record(project, response, "fresh")

    record = loop.load(project).record(key)
    assert result["opened"] == (1 if separate_answers else 2)
    assert [(f.check, f.why, f.fix, f.also) for f in record.findings] == [
        (f["check"], f["why"], f["fix"], ()) for f in (first, second)
    ]
    assert record.checks[owner].finding_ids == ("F1",)
    assert record.checks[other].finding_ids == (record.findings[1].id,)
    assert loop.record(project, response, "fresh")["opened"] == 0
    assert loop.load(project).record(key) == record


def test_verifying_owner_clears_linked_teaching_failures(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    original = packets(project, loop.next_round(project))
    key = original[0]["items"][0]["item"]
    owner, linked = "clarity.one_reading", "intuition.reasons"
    for packet in original:
        response = answer(packet, fail={key: owner})
        if packet is original[0]:
            item = response["items"][0]
            item["checks"][linked] = {"verdict": "fail", "method": "read"}
            item["findings"][0]["also"] = [linked]
        loop.record(project, response, "fresh")
    finding = loop.load(project).record(key).findings[0]
    edit_first_block(project)
    loop.change(project, key, finding.id, "fixed")
    verify = packets(project, loop.verify_round(project))
    for packet in verify:
        loop.record(project, answer(packet), "fresh")
    context = loop.load(project)
    record = context.record(key)
    assert record.findings[0].status == "verified"
    assert record.findings[0].verified_provenance == "fresh"
    # A current failing teaching verdict linked only to this verified finding has no open defect.
    checks = dict(record.checks)
    checks[linked] = checks[linked].model_copy(
        update={"verdict": "fail", "finding_ids": (finding.id,)}
    )
    context.records[key] = record.model_copy(update={"checks": checks})

    assert not any(linked in issue for issue in loop.item_gate(context, key))
    old_rejection = record.findings[0].model_copy(
        update={"id": "F2", "status": "rejected", "reason": "The old case was correct."}
    )
    context.records[key] = record.model_copy(
        update={"checks": checks, "findings": (*record.findings, old_rejection)}
    )
    assert not any(linked in issue for issue in loop.item_gate(context, key))
    checks[linked] = checks[linked].model_copy(update={"provenance": "user"})
    context.records[key] = record.model_copy(update={"checks": checks})
    assert any(
        issue == f"{linked}: teaching check not passed" for issue in loop.item_gate(context, key)
    )
    checks[linked] = checks[linked].model_copy(update={"round": 2, "provenance": "fresh"})
    context.records[key] = record.model_copy(update={"checks": checks})
    assert any(
        issue == f"{linked}: teaching check not passed" for issue in loop.item_gate(context, key)
    )


def test_linked_failure_still_blocks_if_another_finding_is_open(project: Path) -> None:
    from tum_mcp.course.review.ledger import Finding, Verdict

    context = loop.load(project)
    key = next(key for key in context.items if key.startswith("study/"))
    item = context.items[key]
    linked = "intuition.reasons"
    check = registry.checks()[linked]
    verdict = Verdict(
        verdict="fail",
        method="read",
        round=1,
        provenance="fresh",
        fingerprint=loop.covered(item, ("*",), linked),
        version=check.version,
        finding_ids=("F1", "F2"),
    )
    resolved = Finding(
        id="F1",
        check="clarity.one_reading",
        also=(linked,),
        quote="One sentence.",
        location="title",
        why="A defect.",
        fix="Fix it.",
        status="verified",
        opened=1,
        closed=1,
        verified_provenance="fresh",
        block="title",
    )
    active = resolved.model_copy(update={"id": "F2", "status": "open", "closed": None})
    record = context.record(key)
    context.records[key] = record.model_copy(
        update={"checks": {**record.checks, linked: verdict}, "findings": (resolved, active)}
    )

    assert any(
        issue == f"{linked}: teaching check not passed" for issue in loop.item_gate(context, key)
    )


def test_provisional_verification_does_not_clear_a_teaching_failure(project: Path) -> None:
    from tum_mcp.course.review.ledger import Finding, Verdict

    context = loop.load(project)
    key = next(key for key in context.items if key.startswith("study/"))
    item = context.items[key]
    linked = "intuition.reasons"
    check = registry.checks()[linked]
    verdict = Verdict(
        verdict="fail",
        method="read",
        round=1,
        provenance="fresh",
        fingerprint=loop.covered(item, ("*",), linked),
        version=check.version,
        finding_ids=("F1",),
    )
    finding = Finding(
        id="F1",
        check="clarity.one_reading",
        also=(linked,),
        quote="One sentence.",
        location="title",
        why="A defect.",
        fix="Fix it.",
        status="verified",
        opened=1,
        closed=1,
        verified_provenance="same",
        block="title",
    )
    record = context.record(key)
    context.records[key] = record.model_copy(
        update={"checks": {**record.checks, linked: verdict}, "findings": (finding,)}
    )

    assert any(
        issue == f"{linked}: teaching check not passed" for issue in loop.item_gate(context, key)
    )


def test_flag_ruling_accepts_a_linked_finding(project: Path) -> None:
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    unit = document["units"][0]
    unit["questions"][0].update(level="apply", blocks=[])
    path.write_text(json.dumps(document))
    key = f"study/{unit['key']}"
    loop.start(project, workspaces=("study",))
    packet = next(
        p
        for p in packets(project, loop.next_round(project))
        if any(entry["item"] == key for entry in p["items"])
    )
    response = answer(packet, fail={key: "clarity.one_reading"})
    item = next(entry for entry in response["items"] if entry["item"] == key)
    linked = "representation.picture_carries_data"
    item["checks"][linked] = {"verdict": "fail", "method": "read"}
    item["findings"][0]["also"] = [linked]
    flag = next(entry for entry in item["flags"] if entry["key"].startswith("text_only_question@"))
    flag["ruling"] = "finding"

    loop.record(project, response, "fresh")

    record = loop.load(project).record(key)
    assert record.rulings[flag["key"]].ruling == "finding"
    assert record.findings[0].also == (linked,)


def test_new_failed_verdict_cannot_be_resolved_by_the_same_finding(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    original = packets(project, loop.next_round(project))
    key = original[0]["items"][0]["item"]
    owner, linked = "clarity.one_reading", "intuition.reasons"
    for packet in original:
        response = answer(packet, fail={key: owner})
        if packet is original[0]:
            response["items"][0]["checks"][linked] = {"verdict": "fail", "method": "read"}
            response["items"][0]["findings"][0]["also"] = [linked]
        loop.record(project, response, "fresh")
    finding = loop.load(project).record(key).findings[0]
    edit_first_block(project)
    loop.change(project, key, finding.id, "fixed")
    packet = next(
        p
        for p in packets(project, loop.verify_round(project))
        if any(entry["item"] == key for entry in p["items"])
    )
    response = answer(packet)
    item = next(entry for entry in response["items"] if entry["item"] == key)
    item["checks"][linked] = {"verdict": "fail", "method": "read"}
    item["findings"].append(
        {
            "check": owner,
            "also": [linked],
            "location": finding.location,
            "quote": finding.quote,
            "why": finding.why,
            "fix": finding.fix,
            "score": finding.score,
        }
    )

    with pytest.raises(CampusError, match="cannot be resolved while its checks fail"):
        loop.record(project, response, "fresh")

    assert loop.load(project).record(key).findings[0].status == "fixed"


def test_new_loop_does_not_reuse_an_old_verified_finding(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    original = packets(project, loop.next_round(project))
    key = original[0]["items"][0]["item"]
    owner, linked = "clarity.one_reading", "intuition.reasons"
    for packet in original:
        response = answer(packet, fail={key: owner})
        if packet is original[0]:
            response["items"][0]["checks"][linked] = {"verdict": "fail", "method": "read"}
            response["items"][0]["findings"][0]["also"] = [linked]
        loop.record(project, response, "fresh")
    finding = loop.load(project).record(key).findings[0]
    edit_first_block(project)
    loop.change(project, key, finding.id, "fixed")
    for packet in packets(project, loop.verify_round(project)):
        loop.record(project, answer(packet), "fresh")
    loop.close_round(project)
    edit_first_block(project)
    loop.start(project, workspaces=("study",))
    packet = next(
        p
        for p in packets(project, loop.next_round(project))
        if any(entry["item"] == key for entry in p["items"])
    )
    response = answer(packet, fail={key: owner})
    item = next(entry for entry in response["items"] if entry["item"] == key)
    item["checks"][linked] = {"verdict": "fail", "method": "read"}
    item["findings"][0]["also"] = [linked]

    result = loop.record(project, response, "fresh")

    assert result["opened"] == 1
    record = loop.load(project).record(key)
    assert [f.status for f in record.findings] == ["verified", "open"]
    assert any(linked in issue for issue in loop.item_gate(loop.load(project), key))


def test_same_round_verify_waits_for_packets_and_rechecks_repairs(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    original = packets(project, loop.next_round(project))
    key = original[0]["items"][0]["item"]
    with pytest.raises(CampusError, match="Record all original packets"):
        loop.verify_round(project)
    for packet in original:
        loop.record(project, answer(packet, fail={key: "clarity.one_reading"}), "fresh")
    finding = loop.load(project).record(key).findings[0]
    assert edit_first_block(project) == key
    loop.change(project, key, finding.id, "fixed")

    verification = packets(project, loop.verify_round(project))

    assert all(packet["id"].startswith("r1v-") for packet in verification)
    entry = next(e for p in verification for e in p["items"] if e["item"] == key)
    assert [f["id"] for f in entry["verify"]] == [finding.id]
    assert "clarity.one_reading" in entry["needs"]
    assert entry["changed"]
    with pytest.raises(CampusError, match="unanswered packets"):
        loop.close_round(project)
    with pytest.raises(CampusError, match="Record all.*packets"):
        loop.verify_round(project)
    for packet in verification:
        loop.record(project, answer(packet), "fresh")
    assert loop.load(project).record(key).findings[0].status == "verified"
    assert loop.read_state(project).round == 1


def test_second_verify_scopes_all_stale_tasks_to_changed_items(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    document["units"][0]["questions"][0].update(level="apply", blocks=[])
    path.write_text(json.dumps(document))
    loop.start(project, workspaces=("study",))
    check_all(project)
    key = edit_first_block(project)
    first = packets(project, loop.verify_round(project))
    for packet in first:
        loop.record(project, answer(packet, fail={key: "clarity.one_reading"}), "fresh")
    finding = loop.load(project).record(key).findings[0]
    edit_first_block(project)
    loop.change(project, key, finding.id, "fixed")
    expected = loop.item_tasks(loop.load(project), key)
    assert all(expected[task] for task in ("needs", "visuals", "verify", "rule"))
    monkeypatch.setattr(loop, "PACKET_VERDICTS", 8)

    second = packets(project, loop.verify_round(project))

    assert {e["item"] for p in second for e in p["items"]} == {key}
    assert {p["id"] for p in first}.isdisjoint(p["id"] for p in second)
    for task in ("needs", "visuals", "rule"):
        assert [v for p in second for e in p["items"] for v in e[task]] == expected[task]
    assert [f["id"] for p in second for e in p["items"] for f in e["verify"]] == [finding.id]
    for packet in second:
        loop.record(project, answer(packet), "fresh")
    assert loop.load(project).record(key).findings[0].status == "verified"
    assert loop.read_state(project).round == 1
    with pytest.raises(CampusError, match="student.*another round"):
        loop.verify_round(project)


def test_second_verify_does_not_retry_unchanged_uncertainty(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    check_all(project)
    key = edit_first_block(project)
    for packet in packets(project, loop.verify_round(project)):
        response = answer(packet)
        check = next(iter(response["items"][0]["checks"]))
        response["items"][0]["checks"][check].update(
            verdict="uncertain", missing="slides.pdf page 4 cannot be opened: file missing."
        )
        loop.record(project, response, "fresh")

    assert loop.verify_round(project)["packets"] == []
    assert loop.item_tasks(loop.load(project), key)["needs"] == [check]
    with pytest.raises(CampusError, match="student.*another round"):
        loop.verify_round(project)


def test_bulk_fix_validates_all_before_changing_any(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    loop.record(project, answer(packet, fail={key: "clarity.one_reading"}), "fresh")
    finding = loop.load(project).record(key).findings[0]
    edit_first_block(project)
    with pytest.raises(CampusError, match="no finding"):
        loop.fix_many(project, key, (finding.id, "F999"))
    assert loop.load(project).record(key).findings[0].status == "open"


def test_unique_mislocated_finding_quote_is_relocated(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    finding = response["items"][0]["findings"][0]
    original_location = finding["location"]
    finding["location"] = "title"
    loop.record(project, response, "fresh")
    assert loop.load(project).record(key).findings[0].location == original_location


def test_uncertain_verdict_is_asked_again_in_verify_pass(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    original = packets(project, loop.next_round(project))
    key = original[0]["items"][0]["item"]
    check = original[0]["items"][0]["needs"][0]
    for packet in original:
        response = answer(packet)
        if packet is original[0]:
            response["items"][0]["checks"][check]["verdict"] = "uncertain"
            response["items"][0]["checks"][check]["missing"] = (
                "slides/search.pdf page 4: the cached image and PDF cannot be opened."
            )
        loop.record(project, response, "fresh")
    assert loop.load(project).record(key).checks[check].missing == (
        "slides/search.pdf page 4: the cached image and PDF cannot be opened."
    )
    verification = packets(project, loop.verify_round(project))
    entry = next(e for p in verification for e in p["items"] if e["item"] == key)
    assert check in entry["needs"]


def test_close_names_late_fixed_findings_and_stale_items(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    for packet in packets(project, loop.next_round(project)):
        loop.record(project, answer(packet), "fresh")
    key = edit_first_block(project)
    for packet in packets(project, loop.verify_round(project)):
        loop.record(project, answer(packet, fail={key: "clarity.one_reading"}), "fresh")
    finding = loop.load(project).record(key).findings[0]
    edit_first_block(project)
    loop.change(project, key, finding.id, "fixed")

    card = loop.close_round(project)

    assert card["fixed_unverified"] == [
        {
            "item": key,
            "finding": finding.id,
            "check": finding.check,
            "location": finding.location,
            "why": finding.why,
        }
    ]
    assert key in card["stale_items"]
    assert next(row for row in card["items"] if row["item"] == key)["scores"] == {}
    markdown = (project / ".tum-mcp/loop/scorecard.md").read_text()
    assert f"{key} {finding.id}" in markdown
    assert f"Stale or incomplete verdicts: {key}" in markdown


def test_verify_reports_added_and_removed_blocks(project: Path) -> None:
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    document["units"][0]["blocks"][0]["key"] = "old-block"
    path.write_text(json.dumps(document))
    loop.start(project, workspaces=("study",))
    original = packets(project, loop.next_round(project))
    for packet in original:
        loop.record(project, answer(packet), "fresh")
    document["units"][0]["blocks"][0]["key"] = "new-block"
    path.write_text(json.dumps(document))

    verification = packets(project, loop.verify_round(project))

    key = f"study/{document['units'][0]['key']}"
    changed = next(e["changed"] for p in verification for e in p["items"] if e["item"] == key)
    assert {"blocks:old-block", "blocks:new-block"} <= set(changed)


def test_partial_checker_repair_preserves_other_verdicts_and_logs_problems(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.review import runner

    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    complete = answer(packet)
    first = complete["items"][0]
    missing = next(iter(first["checks"]))
    partial = {"items": [{"item": first["item"], "checks": {missing: first["checks"][missing]}}]}
    del first["checks"][missing]
    replies = iter((complete, partial))
    monkeypatch.setattr(runner, "_ask", lambda *args: next(replies))

    runner.run(project, packet["id"], "codex")

    stored = loop.load(project).record(first["item"])
    assert set(stored.checks) == set(packet["items"][0]["needs"])
    history = json.loads(
        (project / f".tum-mcp/review/packets/{packet['id']}.problems.json").read_bytes()
    )
    assert {(p["item"], p["kind"], p["id"]) for p in history[0]} == {
        (first["item"], "check", missing)
    }


def test_the_claude_checker_is_told_which_tools_it_has(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # R2 (FAI round): about 390 of 850 failed checker tool calls were python, jq or compound
    # shell that the Claude host never allows; the brief did not say which tools exist.
    from tum_mcp.course.review import runner

    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    prompts = []

    def checker(_root, prompt, _host, _command):
        prompts.append(prompt)
        return answer(packet)

    monkeypatch.setattr(runner, "_ask", checker)
    runner.run(project, packet["id"], "claude")

    template = runner.HOSTS["claude"]
    available = template[template.index("--tools") + 1].split(",")
    assert all(re.search(rf"\b{tool}\b", prompts[0]) for tool in available)


def test_the_claude_checker_launch_loads_only_read_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # PR 86 gate: --allowedTools only preapproves Read, Grep and Glob; a host configured to
    # allow writes, shell or MCP servers still handed them to the checker. The launch must set
    # the tool set itself. A real `claude -p` with this argv listed only Glob, Grep and Read
    # and could not create a file (checked once by hand; CI has no Claude login).
    # Second PR 86 gate: configured command hooks still ran in the checker session. By hand
    # (2.1.326), a project .claude/settings.json whose SessionStart and UserPromptSubmit hooks
    # touch marker files wrote both under the earlier argv and neither under this one, which
    # still read a file in the project.
    from tum_mcp.course.review import runner

    launched = []

    def fake_run(argv, **options):
        launched.append((argv, options))
        return subprocess.CompletedProcess(argv, 0, stdout='{"items": []}', stderr="")

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    runner._ask(tmp_path, "Check the packet.", "claude", None)

    ((argv, options),) = launched
    assert argv == [
        "claude",
        "-p",
        "Check the packet.",
        "--restricted",
        "--settings",
        '{"disableAllHooks": true}',
        "--disable-slash-commands",
        "--tools",
        "Read,Grep,Glob",
        "--allowedTools",
        "Read,Grep,Glob",
        "--strict-mcp-config",
        "--permission-mode",
        "dontAsk",
    ]
    assert "--mcp-config" not in argv and options["cwd"] == tmp_path
    assert options["stdin"] == subprocess.DEVNULL


def test_the_codex_checker_launch_loads_no_user_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # PR 86 review: --sandbox read-only only confines the shell. The user's config.toml still
    # loaded MCP servers (the tum server offers logout and downloads), plugins and connected
    # apps, which run outside that sandbox. A real `codex exec` (0.172.0) with this argv saw
    # no MCP server and could not create a file (checked once by hand; CI has no Codex login).
    # Second PR 86 gate: hooks still load from the remaining config layers and run outside the
    # sandbox. By hand, a CODEX_HOME hooks.json (trust bypassed) wrote its SessionStart and
    # UserPromptSubmit markers under the earlier argv and none with --disable hooks. Codex
    # also appends a piped stdin to the prompt and waits for it to close.
    # Third PR 86 review: the user's execpolicy rules (~/.codex/rules/*.rules) still loaded,
    # and a command an allow rule matches runs outside the sandbox. By hand, with a real
    # `mkdir -p` allow rule, this argv without --ignore-rules created a directory in the
    # working directory; with it, mkdir exited 1 and nothing was created.
    from tum_mcp.course.review import runner

    launched = []

    def fake_run(argv, **options):
        launched.append((argv, options))
        return subprocess.CompletedProcess(argv, 0, stdout='{"items": []}', stderr="")

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    runner._ask(tmp_path, "Check the packet.", "codex", None)

    ((argv, options),) = launched
    assert argv == [
        "codex",
        "exec",
        "--ignore-user-config",
        "--ignore-rules",
        "--disable",
        "hooks",
        "--disable",
        "plugins",
        "--disable",
        "apps",
        "--sandbox",
        "read-only",
        "--skip-git-repo-check",
        "Check the packet.",
    ]
    assert options["cwd"] == tmp_path and options["stdin"] == subprocess.DEVNULL


@pytest.mark.parametrize(
    "missing",
    [
        None,
        "",
        "not independently verified",
        "did not inspect every cited page",
    ],
)
def test_uncertain_requires_specific_unavailable_evidence(
    project: Path, missing: str | None
) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    response = answer(packet)
    check = next(iter(response["items"][0]["checks"]))
    response["items"][0]["checks"][check].update(verdict="uncertain", missing=missing)
    with pytest.raises(loop.AnswerError, match="likeliest failures pass"):
        loop.record(project, response, "fresh")


@pytest.mark.parametrize("complete_second_repair", [True, False])
def test_checker_uses_two_targeted_repairs_and_saves_valid_remainder(
    project: Path, monkeypatch: pytest.MonkeyPatch, complete_second_repair: bool
) -> None:
    from copy import deepcopy

    from tum_mcp.course.review import runner

    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    complete = answer(packet)
    first = complete["items"][0]
    key = first["item"]
    checks = list(first["checks"])[:2]
    initial = deepcopy(complete)
    for check in checks:
        initial["items"][0]["checks"].pop(check)
    repair = {"items": [{"item": key, "checks": {checks[0]: first["checks"][checks[0]]}}]}
    last = (
        {"items": [{"item": key, "checks": {checks[1]: first["checks"][checks[1]]}}]}
        if complete_second_repair
        else {"items": []}
    )
    replies = iter((initial, repair, last))
    prompts = []

    def checker(_root, prompt, _host, _command):
        prompts.append(prompt)
        return next(replies)

    monkeypatch.setattr(runner, "_ask", checker)
    if complete_second_repair:
        result = runner.run(project, packet["id"], "codex")
        assert not result.get("problems")
    else:
        with pytest.raises(loop.AnswerError) as refused:
            runner.run(project, packet["id"], "codex")

    stored = loop.load(project).record(key)
    expected = set(first["checks"]) - (set() if complete_second_repair else {checks[1]})
    assert set(stored.checks) == expected
    assert len(prompts) == 3
    if not complete_second_repair:
        assert [(p["item"], p["kind"], p["id"]) for p in refused.value.problems] == [
            (key, "check", checks[1])
        ]
        assert packet["id"] in loop.read_state(project).rounds[-1].pending_packets
        assert f"{checks[1]}: no current verdict" in loop.item_gate(loop.load(project), key)


def test_packet_renders_cited_pages_and_supplies_prior_definitions(tmp_path: Path) -> None:
    from material_fixture import material_project, minimal_unit, pdf_bytes

    from tum_mcp.course.project.store import load_state

    project = material_project(
        tmp_path, {"slides": ("content", pdf_bytes([f"Page {i}" for i in range(1, 14)]))}
    )
    state = load_state(project)
    source = state.resources[0].sha256
    first = minimal_unit("first", "slides", source)
    first["blocks"][0] = {
        "kind": "definition",
        "title": "A term",
        "term": "Previous term",
        "statement": "An earlier definition.",
        "sources": ["slides"],
    }
    second = minimal_unit("second", "slides", source)
    second["blocks"][0]["pages"] = "1-14"
    content_file(project, "study").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "course_key": state.course.key,
                "organization": "topics",
                "introduction": "Synthetic content.",
                "units": [first, second],
            }
        )
    )
    loop.start(project, workspaces=("study",))

    sent = packets(project, loop.next_round(project))

    item = next(e for p in sent for e in p["items"] if e["item"] == "study/second")
    assert item["outline"] == [{"title": "Idea", "level": 1}]
    assert item["earlier_terms"] == ["Previous term"]
    pages = item["source_pages"][0]
    assert set(pages["cached"]) == {str(i) for i in range(1, 14)}
    assert set(pages["failed"]) == {"14"}
    assert all((project / path).is_file() for path in pages["cached"].values())


@pytest.mark.parametrize(
    ("material", "availability", "status", "locator"),
    [
        ("present", "available", "current", "in_bounds"),
        ("changed", "available", "stale", "unverified"),
        ("missing", "unavailable", "unavailable", "unverified"),
    ],
    ids=["present", "changed", "missing"],
)
def test_checker_packet_classifies_source_with_historical_cache(
    tmp_path: Path, material: str, availability: str, status: str, locator: str
) -> None:
    from material_fixture import material_project, minimal_unit, pdf_bytes

    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.sources.text import document_text

    project = material_project(tmp_path, {"slides": ("content", pdf_bytes(["Worked example."]))})
    state = load_state(project)
    (source,) = state.resources
    assert source.path and source.sha256
    document_text(project, "slides")
    examples = [{"pages": "1", "text": "Worked example."}]
    saved = project / ".tum-mcp/digests/slides.json"
    saved.parent.mkdir(exist_ok=True)
    saved.write_text(
        json.dumps({"source": "slides", "sha256": source.sha256, "examples": examples}),
        encoding="utf-8",
    )
    content_file(project, "study").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "course_key": state.course.key,
                "organization": "topics",
                "introduction": "Synthetic content.",
                "units": [minimal_unit("lesson", "slides", source.sha256)],
            }
        ),
        encoding="utf-8",
    )
    if material == "missing":
        (project / source.path).unlink()
    elif material == "changed":
        (project / source.path).write_bytes(pdf_bytes(["Revised example."]))

    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))

    lesson = next(
        item for packet in sent for item in packet["items"] if item["item"] == "study/lesson"
    )
    (evidence,) = lesson["digests"]
    assert (evidence["availability"], evidence["status"], evidence["locator_status"]) == (
        availability,
        status,
        locator,
    )
    if material == "present":
        assert evidence["examples"] == examples
    else:
        assert "examples" not in evidence


@pytest.mark.parametrize("evidence", ["current", "stale-draft", "missing-phone"])
def test_visual_packet_links_the_current_captures(project: Path, evidence: str) -> None:
    from test_lecture_highlight_cli import frame_png

    key = next(key for key, visuals in loop.load(project).visuals.items() if visuals)
    build, managed = build_files(project)
    identity = BrowserBuild(
        build=build, shell="c" * 64, checks="a" * 64, browser="b" * 64, managed=managed
    )
    directory = project / ".tum-mcp/visuals"
    directory.mkdir()
    sheets = {}
    png = frame_png()
    for width in ("phone", "desktop"):
        sheet = directory / f"{width}.png"
        _ = sheet.write_bytes(png)
        sheets[f"visual/{width}/{key}"] = (sheet.relative_to(project).as_posix(),)
    save_receipt(project, identity, dict.fromkeys(sheets, True), captures=sheets)
    if evidence == "stale-draft":
        edit_first_block(project)
    if evidence == "missing-phone":
        (directory / "phone.png").unlink()

    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))

    entry = next(e for packet in sent for e in packet["items"] if e["item"] == key)
    assert entry["visuals"]
    expected = {
        state.split("/")[1]: list(paths)
        for state, paths in sheets.items()
        if (project / paths[0]).is_file()
    }
    assert entry.get("visual_sheets", {}) == ({} if evidence == "stale-draft" else expected)


def test_reordering_named_blocks_voids_the_item_wide_verdicts_of_an_open_packet(
    project: Path,
) -> None:
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    blocks = document["units"][0]["blocks"]
    for index in (0, 1):
        blocks[index].setdefault("key", f"block-{index}")
    path.write_text(json.dumps(document))
    loop.start(project, workspaces=("study",))
    packet = next(
        p for p in packets(project, loop.next_round(project)) if p["profile"] == "study-unit"
    )
    response = answer(packet)
    for entry, reply in zip(packet["items"], response["items"], strict=True):
        unchanged = next(p for p in entry["passages"] if p["path"] == "title")
        for check in reply["checks"].values():
            check.update(quote=unchanged["text"], location=unchanged["path"])
    blocks[0], blocks[1] = blocks[1], blocks[0]
    path.write_text(json.dumps(document))
    loop.record(project, response, "fresh")
    assert not loop.load(project).record(f"study/{document['units'][0]['key']}").checks


def test_an_edit_keeps_pending_verdicts_on_unchanged_blocks(project: Path) -> None:
    # R4 (FAI round): edits made while packets were pending voided whole answers, so the round
    # could not finish. Only verdicts covering a changed block need asking again.
    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    entry = sent[0]["items"][0]
    key, pinned = entry["item"], "correctness.source_match"
    untouched = [block for block in entry["blocks"] if block.startswith("blocks:")][-1]
    response = answer(sent[0], covers={key: {pinned: [untouched]}})
    assert edit_first_block(project) == key
    first = json.loads(content_file(project, "study").read_bytes())["units"][0]["blocks"][0]
    edited = f"blocks:{first.get('key', 0)}"
    assert edited != untouched

    loop.record(project, response, "fresh")
    for packet in sent[1:]:
        loop.record(project, answer(packet), "fresh")

    needs = loop.item_tasks(loop.load(project), key)["needs"]
    assert pinned not in needs and "clarity.one_reading" in needs
    assert "stale_packets" not in loop.status(project)
    # The edit made while the packet was pending was never reviewed, so it still counts as
    # changed for the verify pass.
    verification = packets(project, loop.verify_round(project))
    changed = next(e["changed"] for p in verification for e in p["items"] if e["item"] == key)
    assert edited in changed


def test_a_verify_pass_keeps_new_findings_outside_changed_blocks_as_advice(
    project: Path,
) -> None:
    # R3 (FAI round): the verification pass opened 338 new findings, many on blocks nobody had
    # changed, so the round never converged. A verify pass judges what changed.
    loop.start(project, workspaces=("study",))
    for packet in packets(project, loop.next_round(project)):
        loop.record(project, answer(packet), "fresh")
    key = edit_first_block(project)
    verification = packets(project, loop.verify_round(project))
    packet = next(p for p in verification if any(e["item"] == key for e in p["items"]))
    entry = next(e for e in packet["items"] if e["item"] == key)
    assert "title" not in entry["changed"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    item = next(i for i in response["items"] if i["item"] == key)
    title = next(p for p in entry["passages"] if p["path"] == "title")
    # A teaching check, whose fail verdict would otherwise hold the gate.
    item["checks"]["intuition.reasons"] = {"verdict": "fail", "method": "read"}
    item["findings"].append(
        {
            "check": "intuition.reasons",
            "quote": title["text"],
            "location": "title",
            "why": "Synthetic defect in a block the repair did not touch.",
            "fix": "Rename the unit.",
        }
    )
    for other in verification:
        if other is not packet:
            loop.record(project, answer(other), "fresh")

    result = loop.record(project, response, "fresh")

    assert result["opened"] == 1
    findings = loop.load(project).record(key).findings
    assert {f.check: f.status for f in findings} == {
        "clarity.one_reading": "open",
        "intuition.reasons": "advice",
    }
    assert not any("intuition.reasons" in p for p in loop.item_gate(loop.load(project), key))
    loop.close_round(project, incomplete=True)
    assert loop.load(project).record(key).history[-1].opened == 1


@pytest.mark.parametrize("before", ["uncertain", "reordered"])
def test_a_verify_pass_opens_findings_of_a_check_nothing_settled(
    project: Path, before: str
) -> None:
    # Review of R3: advice is only for a check an earlier pass judged on the unchanged blocks.
    # A check left uncertain is first judged by the verify pass, and a reorder changes no block a
    # finding can sit on; their findings were stored as advice and the item passed the gate.
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    blocks = document["units"][0]["blocks"]
    for index, block in enumerate(blocks):
        block.setdefault("key", f"block-{index}")
    path.write_text(json.dumps(document))
    key, check = f"study/{document['units'][0]['key']}", "intuition.reasons"
    loop.start(project, workspaces=("study",))
    for packet in packets(project, loop.next_round(project)):
        response = answer(packet)
        for reply in response["items"]:
            if reply["item"] == key and before == "uncertain":
                reply["checks"][check] |= {
                    "verdict": "uncertain",
                    "missing": "The cited recording at 12:00 cannot be opened offline.",
                }
        loop.record(project, response, "fresh")
    if before == "uncertain":
        assert edit_first_block(project) == key
    else:
        blocks[0], blocks[1] = blocks[1], blocks[0]
        path.write_text(json.dumps(document))
    verification = packets(project, loop.verify_round(project))
    packet = next(p for p in verification if any(e["item"] == key for e in p["items"]))
    entry = next(e for e in packet["items"] if e["item"] == key)
    assert check in entry["needs"] and "title" not in entry["changed"]
    response = answer(packet)
    item = next(i for i in response["items"] if i["item"] == key)
    item["checks"][check] = {"verdict": "fail", "method": "read"}
    title = next(p for p in entry["passages"] if p["path"] == "title")
    item["findings"].append(
        {
            "check": check,
            "quote": title["text"],
            "location": "title",
            "why": "Synthetic defect the earlier pass never judged.",
            "fix": "Rename the unit.",
        }
    )

    assert loop.record(project, response, "fresh")["opened"] == 1
    (finding,) = loop.load(project).record(key).findings
    assert finding.status == "open"
    assert any(finding.id in p for p in loop.item_gate(loop.load(project), key))


def test_a_verify_pass_opens_a_finding_on_a_block_the_earlier_verdict_never_covered(
    project: Path,
) -> None:
    # PR 86 gate: a source_match pass covering only the first block was settled once that block
    # was edited, and a source mismatch on the second block, which no checker had ever judged,
    # became advice and passed the gate.
    check = "correctness.source_match"
    loop.start(project, workspaces=("study",))
    for packet in packets(project, loop.next_round(project)):
        first = {
            entry["item"]: {check: [next(b for b in entry["blocks"] if b.startswith("blocks:"))]}
            for entry in packet["items"]
        }
        loop.record(project, answer(packet, covers=first), "fresh")
    key = edit_first_block(project)
    verification = packets(project, loop.verify_round(project))
    packet = next(p for p in verification if any(e["item"] == key for e in p["items"]))
    entry = next(e for e in packet["items"] if e["item"] == key)
    first_block = next(b for b in entry["blocks"] if b.startswith("blocks:"))
    second = next(p for p in entry["passages"] if p["path"].startswith("blocks[1]."))
    response = answer(packet)
    item = next(i for i in response["items"] if i["item"] == key)
    item["checks"][check] = {"verdict": "fail", "method": "read"}
    item["findings"].append(
        {
            "check": check,
            "quote": second["text"][:40],
            "location": second["path"],
            "why": "Synthetic source mismatch on a block no checker judged.",
            "fix": "Match the cited page.",
        }
    )
    for other in verification:
        if other is not packet:
            loop.record(project, answer(other), "fresh")

    loop.record(project, response, "fresh")

    (finding,) = loop.load(project).record(key).findings
    assert finding.block != first_block and finding.status == "open"
    assert any(finding.id in p for p in loop.item_gate(loop.load(project), key))
    # The packet names what the earlier verdict covered, so the checker sees the same limit.
    assert entry["settled"][check] == [first_block]


@pytest.mark.parametrize("open_first", [False, True])
def test_merging_an_advice_finding_with_an_open_one_keeps_it_open(
    project: Path, open_first: bool
) -> None:
    # PR 86 gate: two findings on the same unchanged quote, one advice and one open because it
    # linked a check that never judged the block, merged into one advice finding and nothing
    # held the gate, in either answer order.
    settled, unjudged = "intuition.reasons", "correctness.source_match"
    loop.start(project, workspaces=("study",))
    for packet in packets(project, loop.next_round(project)):
        first = {
            entry["item"]: {unjudged: [next(b for b in entry["blocks"] if b.startswith("blocks:"))]}
            for entry in packet["items"]
        }
        loop.record(project, answer(packet, covers=first), "fresh")
    key = edit_first_block(project)
    verification = packets(project, loop.verify_round(project))
    packet = next(p for p in verification if any(e["item"] == key for e in p["items"]))
    entry = next(e for e in packet["items"] if e["item"] == key)
    assert {settled, unjudged} <= set(entry["needs"]) and "title" not in entry["changed"]
    title = next(p for p in entry["passages"] if p["path"] == "title")
    response = answer(packet)
    item = next(i for i in response["items"] if i["item"] == key)
    for check in (settled, unjudged):
        item["checks"][check] = {"verdict": "fail", "method": "read"}
    defect = {
        "check": settled,
        "quote": title["text"],
        "location": "title",
        "why": "Synthetic defect on an unchanged block.",
        "fix": "Rename the unit.",
    }
    advice, opened = defect, defect | {"also": [unjudged]}
    item["findings"].extend([opened, advice] if open_first else [advice, opened])
    for other in verification:
        if other is not packet:
            loop.record(project, answer(other), "fresh")

    assert loop.record(project, response, "fresh")["opened"] == 1

    (finding,) = loop.load(project).record(key).findings
    assert (finding.status, finding.check, finding.also) == ("open", settled, (unjudged,))
    assert any(finding.id in p for p in loop.item_gate(loop.load(project), key))


def test_a_gloss_added_while_a_packet_is_pending_drops_only_glossed_verdicts(
    project: Path,
) -> None:
    # Review of R4: the packet-time item had no glossary terms; reading its fingerprint looked
    # up the current item's annotations block and record crashed with KeyError '@annotations'.
    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    entry = sent[0]["items"][0]
    key = entry["item"]
    prose = next(p["text"] for p in entry["passages"] if p["path"].endswith("paragraphs[0]"))
    term = max(re.findall(r"[A-Za-z]+", prose), key=len)
    (project / "app/terms.json").write_text(
        json.dumps({"glosses": [{"term": term, "meaning": "A synthetic gloss."}]})
    )
    assert loop.load(project).items[key].annotations
    block = next(block for block in entry["blocks"] if block.startswith("blocks:"))
    kept, glossed = "representation.shown_not_described", "correctness.source_match"

    loop.record(
        project, answer(sent[0], covers={key: dict.fromkeys((kept, glossed), [block])}), "fresh"
    )

    checks = loop.load(project).record(key).checks
    assert kept in checks and glossed not in checks


def test_a_pending_fail_whose_finding_sits_on_an_edited_block_is_asked_again(
    project: Path,
) -> None:
    # Review of R4: the verdict covered an unchanged block, so it was kept, but its finding on
    # the edited block was dropped; record then refused the answer for a fail with no finding.
    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    entry = sent[0]["items"][0]
    key, pinned = entry["item"], "correctness.source_match"
    untouched = [block for block in entry["blocks"] if block.startswith("blocks:")][-1]
    response = answer(sent[0], fail={key: pinned})
    reply = next(i for i in response["items"] if i["item"] == key)
    reply["checks"][pinned]["covers"] = [untouched]
    assert edit_first_block(project) == key

    loop.record(project, response, "fresh")

    record = loop.load(project).record(key)
    assert pinned not in record.checks and not record.findings
    assert pinned in loop.item_tasks(loop.load(project), key)["needs"]


def test_a_repair_replaces_the_finding_its_problem_names_after_a_pending_edit(
    project: Path,
) -> None:
    # PR 86 gate: an edit while the packet was pending dropped finding 0, so the invalid
    # finding 1 was reported as index 0; the repair then overwrote finding 0 and the invalid
    # finding stayed. Problems name findings by their index in the checker's own answer.
    from tum_mcp.course.review import runner

    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    entry = sent[0]["items"][0]
    key, pinned = entry["item"], "correctness.source_match"
    assert "blocks:1" in entry["blocks"]
    second = next(p for p in entry["passages"] if p["path"].startswith("blocks[1]."))
    response = answer(sent[0], fail={key: "clarity.one_reading"})
    reply = next(i for i in response["items"] if i["item"] == key)
    reply["checks"][pinned] = {"verdict": "fail", "method": "read", "covers": ["blocks:1"]}
    invalid = {
        "check": pinned,
        "quote": second["text"][:40],
        "location": second["path"],
        "why": "Synthetic source mismatch.",
    }
    reply["findings"].append(invalid)
    assert reply["findings"][0]["location"].startswith("blocks[0].")
    assert edit_first_block(project) == key

    with pytest.raises(loop.AnswerError) as refused:
        loop.record(project, response, "fresh")

    (problem,) = [p for p in refused.value.problems if p["kind"] == "finding"]
    assert problem["id"] == "1"
    repair = {"items": [{"item": key, "findings": [invalid | {"_index": 1, "fix": "Match it."}]}]}
    loop.record(project, runner.merge_answers(response, repair), "fresh")
    (finding,) = loop.load(project).record(key).findings
    assert (finding.check, finding.fix) == (pinned, "Match it.")


@pytest.mark.parametrize("verdict", ["pass", "fail"])
def test_inserting_a_block_while_pending_keeps_verdicts_on_the_moved_block(
    project: Path, verdict: str
) -> None:
    # Review of R4: a pending answer names passages by packet-time index. Inserting a block
    # ahead shifts them, so a kept verdict's quote or finding was looked up in the new block and
    # the whole answer was refused.
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    blocks = document["units"][0]["blocks"]
    for index, block in enumerate(blocks):
        block.setdefault("key", f"block-{index}")
    path.write_text(json.dumps(document))
    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    key, pinned = sent[0]["items"][0]["item"], "correctness.source_match"
    covers = [f"blocks:{blocks[0]['key']}"]
    response = answer(sent[0], fail={key: pinned} if verdict == "fail" else None)
    reply = next(i for i in response["items"] if i["item"] == key)
    reply["checks"][pinned]["covers"] = covers
    inserted = json.loads(json.dumps(blocks[0])) | {
        "key": "inserted",
        "paragraphs": ["A new opening paragraph."],
    }
    blocks.insert(0, inserted)
    path.write_text(json.dumps(document))

    loop.record(project, response, "fresh")
    for packet in sent[1:]:
        loop.record(project, answer(packet), "fresh")

    record = loop.load(project).record(key)
    assert record.checks[pinned].verdict == verdict
    if verdict == "fail":
        (finding,) = record.findings
        assert (finding.location, finding.status) == ("blocks[1].paragraphs[0]", "open")
    else:
        assert record.checks[pinned].closest.location == "blocks[1].paragraphs[0]"


@pytest.mark.parametrize("legacy", [False, True])
def test_swapping_identical_blocks_while_pending_keeps_a_finding_on_its_block(
    project: Path, legacy: bool
) -> None:
    # PR 86 gate: two keyed blocks with the same text were swapped while a packet waited. The
    # finding on the first block stayed at its packet-time index and was recorded against the
    # other block. A packet written before it kept block keys cannot trace the index, so it is
    # refused for the changed item and its check asked again, never moved.
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    blocks = document["units"][0]["blocks"]
    for index, block in enumerate(blocks):
        block.setdefault("key", f"block-{index}")
    blocks[1] = json.loads(json.dumps(blocks[0])) | {"key": "twin"}
    original = f"blocks:{blocks[0]['key']}"
    path.write_text(json.dumps(document))
    loop.start(project, workspaces=("study",))
    opened = loop.next_round(project)
    sent = packets(project, opened)
    key, pinned = sent[0]["items"][0]["item"], "correctness.source_match"
    response = answer(sent[0], fail={key: pinned})
    reply = next(i for i in response["items"] if i["item"] == key)
    reply["checks"][pinned]["covers"] = [original]
    assert reply["findings"][0]["location"] == "blocks[0].paragraphs[0]"
    if legacy:
        name = project / opened["packets"][0]["path"]
        stored = json.loads(name.read_text(encoding="utf-8"))
        for entry in stored["items"]:
            del entry["block_keys"]
        name.write_text(json.dumps(stored), encoding="utf-8")
    blocks[0], blocks[1] = blocks[1], blocks[0]
    path.write_text(json.dumps(document))

    if legacy:
        with pytest.raises(loop.AnswerError, match="close-round PROJECT --incomplete"):
            loop.record(project, response, "fresh")
    else:
        loop.record(project, response, "fresh")

    record = loop.load(project).record(key)
    if legacy:
        assert record.findings == ()
        assert pinned not in record.checks
    else:
        (finding,) = record.findings
        assert finding.status == "open"
        assert (finding.location, finding.block) == ("blocks[1].paragraphs[0]", original)


def test_an_untraceable_pending_finding_is_never_recorded_as_advice(project: Path) -> None:
    # PR 86 gate follow-up: a verify packet written before block keys were kept cannot tell
    # which block a reordered index named, so a finding that would be advice on a settled,
    # unchanged block is refused with the changed item and its check asked again.
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    blocks = document["units"][0]["blocks"]
    for index, block in enumerate(blocks):
        block.setdefault("key", f"block-{index}")
    # A quote no other passage holds, so only the text can place it after the swap.
    blocks[1]["title"] = "A title no other passage shares"
    path.write_text(json.dumps(document))
    loop.start(project, workspaces=("study",))
    for packet in packets(project, loop.next_round(project)):
        loop.record(project, answer(packet), "fresh")
    key, check = edit_first_block(project), "intuition.reasons"
    opened = loop.verify_round(project)
    verification = packets(project, opened)
    index = next(i for i, p in enumerate(verification) if any(e["item"] == key for e in p["items"]))
    packet = verification[index]
    entry = next(e for e in packet["items"] if e["item"] == key)
    assert entry["settled"][check] == ["*"]
    assert f"blocks:{blocks[1]['key']}" not in entry["changed"]
    second = next(p for p in entry["passages"] if p["path"] == "blocks[1].title")
    response = answer(packet)
    item = next(i for i in response["items"] if i["item"] == key)
    item["checks"][check] = {"verdict": "fail", "method": "read"}
    item["findings"].append(
        {
            "check": check,
            "quote": second["text"][:40],
            "location": second["path"],
            "why": "Synthetic defect on a settled, unchanged block.",
            "fix": "Give the reason.",
        }
    )
    for other in verification:
        if other is not packet:
            loop.record(project, answer(other), "fresh")
    name = project / opened["packets"][index]["path"]
    stored = json.loads(name.read_text(encoding="utf-8"))
    for stored_entry in stored["items"]:
        del stored_entry["block_keys"]
    name.write_text(json.dumps(stored), encoding="utf-8")
    document = json.loads(path.read_bytes())
    blocks = document["units"][0]["blocks"]
    blocks[0], blocks[1] = blocks[1], blocks[0]
    path.write_text(json.dumps(document))

    with pytest.raises(loop.AnswerError, match="close-round PROJECT --incomplete"):
        loop.record(project, response, "fresh")

    assert [f for f in loop.load(project).record(key).findings if f.check == check] == []
    assert check in loop.item_tasks(loop.load(project), key)["needs"]


# Block keys: named, numeric keys that look like list positions, no keys at all, and a first
# block keyed "1" before unkeyed blocks, whose second block sits at index 1.
KEYINGS = {
    "named": ("block-0", "twin"),
    "numeric": ("0", "1"),
    "unkeyed": (None, None),
    "clash": ("1", None),
}


def twin_blocks(project: Path, keying: str = "named") -> tuple[Path, dict, list]:
    """A study unit whose first two blocks have the same text."""
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    blocks = document["units"][0]["blocks"]
    first, second = KEYINGS[keying]
    for index, block in enumerate(blocks):
        block.pop("key", None)
        if second is not None:
            block["key"] = str(index) if keying == "numeric" else f"block-{index}"
    blocks[0] = blocks[0] | ({"key": first} if first is not None else {})
    twin = {k: v for k, v in json.loads(json.dumps(blocks[0])).items() if k != "key"}
    blocks[1] = twin | ({"key": second} if second else {})
    path.write_text(json.dumps(document))
    return path, document, blocks


@pytest.mark.parametrize("keying", sorted(KEYINGS))
@pytest.mark.parametrize("change", ["delete", "rewrite", "delete-append"])
def test_a_pending_finding_on_a_gone_block_never_moves_to_its_twin(
    project: Path, change: str, keying: str
) -> None:
    # PR 86 review: once a finding's block was traced by its key, a block deleted or rewritten
    # while the packet waited left the quote to be searched for anywhere, and it was recorded
    # against the untouched block with the same text. Its checks are asked again instead. Keys
    # such as "0" and "1" look like list positions, and unkeyed blocks are named by position.
    path, document, blocks = twin_blocks(project, keying)
    original = "blocks:" + str(blocks[0].get("key", 0))
    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    key, pinned = sent[0]["items"][0]["item"], "correctness.source_match"
    response = answer(sent[0], fail={key: pinned})
    reply = next(i for i in response["items"] if i["item"] == key)
    reply["checks"][pinned]["covers"] = [original]
    assert reply["findings"][0]["location"] == "blocks[0].paragraphs[0]"
    # Deleting a block and appending another keeps the list's length, so unkeyed blocks keep
    # the same names and the twin moves to the gone block's index.
    if change.startswith("delete"):
        del blocks[0]
    else:
        blocks[0]["paragraphs"] = ["A rewritten paragraph no other block holds."]
    if change == "delete-append":
        blocks.append(distinct_block(blocks[-1]))
    path.write_text(json.dumps(document))

    loop.record(project, response, "fresh")

    record = loop.load(project).record(key)
    assert [f for f in record.findings if f.check == pinned] == []
    assert pinned not in record.checks


def distinct_block(like: dict) -> dict:
    """A copy of a block with text no other block holds and no key."""
    block = {k: v for k, v in json.loads(json.dumps(like)).items() if k != "key"}
    block["paragraphs"] = ["An appended paragraph no other block holds."]
    return block


def test_editing_a_block_keyed_like_a_later_index_reopens_its_checks(project: Path) -> None:
    # PR 86 review: a first block keyed "1" and an unkeyed block at index 1 shared one block
    # name, so the later block's fingerprint hid every edit to the keyed one: its verdicts
    # stayed current and the gate passed on them.
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    for block in document["units"][0]["blocks"]:
        block.pop("key", None)
    document["units"][0]["blocks"][0]["key"] = "1"
    path.write_text(json.dumps(document))
    loop.start(project, workspaces=("study",))
    check_all(project)
    key = "study/" + document["units"][0]["key"]
    assert loop.item_tasks(loop.load(project), key)["needs"] == []

    edit_first_block(project)

    assert "intuition.reasons" in loop.item_tasks(loop.load(project), key)["needs"]


@pytest.mark.parametrize("keying", sorted(KEYINGS))
def test_a_verify_finding_on_a_deleted_block_is_not_advice_on_its_twin(
    project: Path, keying: str
) -> None:
    # PR 86 review: a verify-pass finding on the edited block would be open. Deleting that block
    # while the packet waited moved it to the untouched twin, where its settled check made it
    # advice and the gate opened nothing. It is dropped and its check is asked again. Third
    # gate: keys "0" and "1" looked like positions, so the packet kept no trace of them and the
    # finding again became advice on the twin; unkeyed twins did the same.
    path, _, blocks = twin_blocks(project, keying)
    # The twin's block name once the first block is deleted: unkeyed blocks are renamed by
    # their new index.
    twin = "blocks:" + str(blocks[1].get("key", 0))
    loop.start(project, workspaces=("study",))
    for packet in packets(project, loop.next_round(project)):
        loop.record(project, answer(packet), "fresh")
    key, check = edit_first_block(project), "intuition.reasons"
    opened = loop.verify_round(project)
    verification = packets(project, opened)
    packet = next(p for p in verification if any(e["item"] == key for e in p["items"]))
    entry = next(e for e in packet["items"] if e["item"] == key)
    assert entry["settled"][check] == ["*"]
    first = next(p for p in entry["passages"] if p["path"] == "blocks[0].paragraphs[0]")
    response = answer(packet)
    item = next(i for i in response["items"] if i["item"] == key)
    item["checks"][check] = {"verdict": "fail", "method": "read"}
    item["findings"].append(
        {
            "check": check,
            "quote": first["text"][:40],
            "location": first["path"],
            "why": "Synthetic defect on the edited block.",
            "fix": "Give the reason.",
        }
    )
    for other in verification:
        if other is not packet:
            loop.record(project, answer(other), "fresh")
    document = json.loads(path.read_bytes())
    del document["units"][0]["blocks"][0]
    path.write_text(json.dumps(document))

    loop.record(project, response, "fresh")

    findings = [f for f in loop.load(project).record(key).findings if f.check == check]
    assert [f for f in findings if f.block == twin] == []
    assert [f for f in findings if f.status == "advice"] == []
    assert check in loop.item_tasks(loop.load(project), key)["needs"]


@pytest.mark.parametrize("older", [False, True], ids=["current", "older-packet"])
@pytest.mark.parametrize("append", [False, True], ids=["delete", "delete-append"])
def test_a_finding_under_verification_stays_open_when_its_block_cannot_be_traced(
    project: Path, append: bool, older: bool
) -> None:
    # PR 86 third gate: unkeyed blocks are named by position. Deleting the first of two
    # identical blocks while a verify packet waited left the twin at the finding's index with
    # the same fingerprint, so the verdict on the gone block was recorded against the twin.
    # Appending another block as well keeps the list's length, so its keys look unchanged.
    # Fourth gate: a packet written before block keys were kept (the d65ad4ff format) still
    # verified the finding on the twin; it is refused for the changed item instead.
    path, _, _ = twin_blocks(project, "unkeyed")
    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    key = sent[0]["items"][0]["item"]
    for packet in sent:
        loop.record(project, answer(packet, fail={key: "clarity.one_reading"}), "fresh")
    assert edit_first_block(project) == key
    (finding,) = loop.load(project).record(key).findings
    assert finding.block == "blocks:0"
    document = json.loads(path.read_bytes())
    blocks = document["units"][0]["blocks"]
    blocks[1] = json.loads(json.dumps(blocks[0]))
    path.write_text(json.dumps(document))
    loop.change(project, key, finding.id, "fixed")
    verification = packets(project, loop.verify_round(project))
    assert [f["id"] for p in verification for e in p["items"] for f in e["verify"]] == [finding.id]
    if older:
        for name in (project / ".tum-mcp/review/packets").glob("*.json"):
            stored = json.loads(name.read_text(encoding="utf-8"))
            if "items" in stored:
                for entry in stored["items"]:
                    del entry["block_keys"]
                name.write_text(json.dumps(stored), encoding="utf-8")
    del blocks[0]
    if append:
        blocks.append(distinct_block(blocks[-1]))
    path.write_text(json.dumps(document))
    if older:
        assert "close-round PROJECT --incomplete" in loop.status(project)["next"]

    for packet in verification:
        if older and any(e["item"] == key for e in packet["items"]):
            with pytest.raises(loop.AnswerError, match="close-round PROJECT --incomplete"):
                loop.record(project, answer(packet), "fresh")
        else:
            loop.record(project, answer(packet), "fresh")

    (kept,) = loop.load(project).record(key).findings
    assert kept.status == "fixed"
    assert any(finding.id in p for p in loop.item_gate(loop.load(project), key))


def test_every_v1_check_is_kept_merged_or_retired_with_a_reason() -> None:
    data = registry.registry()
    active = set(registry.checks())
    replaced = {old for entry in data["checks"] for old in entry.get("replaces", [])}
    retired = {entry["id"] for entry in data["retired"] if entry["reason"]}
    assert set(data["v1_checks"]) <= active | replaced | retired
    for check in registry.checks().values():
        assert check.passing and check.failing and check.rule
        assert set(check.profiles) <= set(registry.PROFILES)
    teaching = {check.id for check in registry.checks().values() if check.teaching}
    assert {"representation.process_shown", "intuition.reasons"} <= teaching


def test_round_one_asks_everything_and_later_rounds_only_what_changed(project: Path) -> None:
    # Given a loop over the built course, with one block-scoped verdict pinned to a block
    # the coming edit does not touch.
    loop.start(project, budget=5)
    first = loop.next_round(project)
    sent = packets(project, first)
    for packet in sent:
        # A packet carries its own profile's guidance, not every workspace's.
        guidance = packet["guidance"]
        if packet["profile"] == "course":
            assert guidance == files("tum_mcp.bundled").joinpath(
                "skills/review-course/references/course.md"
            ).read_text(encoding="utf-8")
        else:
            own = loop.PROFILE_SECTIONS[packet["profile"].split("-")[0]]
            sections = set(re.findall(r"(?m)^## (.+)$", guidance))
            assert sections == {"Study", own} and guidance.startswith("# Workspace profiles")
    example = sent[0]["answer"]["items"][0]["visuals"][0]
    weak_visual = {**example, "scores": {**example["scores"], "legibility": 2}}
    assert loop.VisualReview.model_validate(weak_visual).note
    unit_entry = next(e for p in sent for e in p["items"] if e["item"].startswith("study/"))
    untouched = [b for b in unit_entry["blocks"] if b.startswith("blocks:")][-1]
    for packet in sent:
        loop.record(
            project,
            answer(packet, covers={unit_entry["item"]: {"correctness.source_match": [untouched]}}),
            "fresh",
        )
    loop.close_round(project)
    # When one paragraph of the first unit changes and a later loop starts.
    key = edit_first_block(project)
    loop.start(project, budget=5)
    second = packets(project, loop.next_round(project))
    # Then only that unit is asked again, its item-wide checks but not the pinned one.
    asked = {entry["item"]: entry for packet in second for entry in packet["items"]}
    assert set(asked) == {key}
    assert "clarity.one_reading" in asked[key]["needs"]
    if key == unit_entry["item"]:
        assert "correctness.source_match" not in asked[key]["needs"]


def test_a_fix_is_refused_until_its_passage_changes_and_is_then_verified(project: Path) -> None:
    loop.start(project, budget=5)
    opened = packets(project, loop.next_round(project))
    unit = next(e["item"] for p in opened for e in p["items"] if e["item"].startswith("study/"))
    for packet in opened:
        loop.record(project, answer(packet, fail={unit: "clarity.one_reading"}), "fresh")
    record = loop.load(project).record(unit)
    finding = record.findings[0]
    assert finding.status == "open"
    assert "clarity.one_reading" in " ".join(loop.item_gate(loop.load(project), unit))
    with pytest.raises(CampusError, match="unchanged"):
        loop.change(project, unit, finding.id, "fixed")
    loop.close_round(project)
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    target = next(u for u in document["units"] if f"study/{u['key']}" == unit)
    head = finding.location.split(".", 1)[0]
    field, index = head.split("[")[0], int(head.split("[")[1].rstrip("]"))
    entry = target[field][index]
    entry["paragraphs"] = [entry["paragraphs"][0] + " A clearer reading."]
    path.write_text(json.dumps(document))
    loop.change(project, unit, finding.id, "fixed")
    # A fix made after the item's last check waits for the next round to verify it.
    assert loop.status(project)["fixes_to_verify"] == 1
    second = packets(project, loop.next_round(project))
    verify = [f["id"] for p in second for e in p["items"] if e["item"] == unit for f in e["verify"]]
    assert verify == [finding.id]
    sent = next(f for p in second for e in p["items"] for f in e["verify"] if f["id"] == finding.id)
    assert "blocks_at_open" not in sent
    assert sent["quote"] == finding.quote and sent["fix"] == finding.fix
    assert loop.load(project).record(unit).findings[0].blocks_at_open == finding.blocks_at_open
    for packet in second:
        loop.record(project, answer(packet), "fresh")
    assert loop.load(project).record(unit).findings[0].status == "verified"


@pytest.mark.parametrize("damage", ["quote", "missing", "evidence", "unbacked_fail"])
def test_answers_that_skip_evidence_are_refused(project: Path, damage: str) -> None:
    loop.start(project, budget=5)
    packet = packets(project, loop.next_round(project))[0]
    answers = answer(packet)
    item = answers["items"][0]
    default_fail = next(check for check in item["checks"] if registry.checks()[check].default_fail)
    match damage:
        case "quote":
            item["checks"]["clarity.one_reading"]["quote"] = "A sentence the item never says."
        case "missing":
            del item["checks"]["clarity.one_reading"]
        case "evidence":
            item["checks"][default_fail].pop("evidence")
        case "unbacked_fail":
            item["checks"]["clarity.one_reading"] = {"verdict": "fail"}
    with pytest.raises(CampusError, match="Answers need fixing"):
        loop.record(project, answers, "fresh")


def test_recording_an_answered_packet_again_cannot_duplicate_findings(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    loop.record(project, response, "fresh")
    before = loop.load(project).record(key)
    state = loop.read_state(project)
    assert len(before.findings) == 1

    repeated = loop.record(project, response, "fresh")

    assert repeated["opened"] == 0
    assert loop.load(project).record(key) == before
    assert loop.read_state(project) == state
    response["items"][0]["findings"][0].update(
        why="The same defect described differently.", fix="A reworded repair.", score=1
    )
    assert loop.record(project, response, "fresh")["opened"] == 0
    assert loop.load(project).record(key) == before


@pytest.mark.parametrize("status", ["open", "fixed"])
def test_reworded_retry_keeps_existing_defect_across_rounds(project: Path, status: str) -> None:
    loop.start(project, budget=2, workspaces=("study",))
    check_all(project, fail={"study/graphs": "clarity.one_reading"})
    key = "study/graphs"
    original = loop.load(project).record(key).findings[0]
    edit_first_block(project)
    if status == "fixed":
        loop.change(project, key, original.id, "fixed")
    original = loop.load(project).record(key).findings[0]
    loop.close_round(project)
    packet = packets(project, loop.next_round(project))[0]
    response = answer(packet, fail={key: original.check})
    entry = next(e for e in response["items"] if e["item"] == key)
    entry["findings"] = [
        {
            "check": original.check,
            "quote": original.quote,
            "location": original.location,
            "why": "Reworded after a partial reply.",
            "fix": "Restated repair.",
            "score": 1,
        }
    ]
    for verification in entry["verify"]:
        verification["resolved"] = False

    result = loop.record(project, response, "fresh")

    assert result["opened"] == 0
    findings = loop.load(project).record(key).findings
    assert len(findings) == 1
    assert findings[0].id == original.id
    assert (findings[0].why, findings[0].fix, findings[0].score) == (
        original.why,
        original.fix,
        original.score,
    )


def test_the_gate_wants_fresh_checkers_for_correctness(project: Path) -> None:
    loop.start(project, budget=5)
    for packet in packets(project, loop.next_round(project)):
        loop.record(project, answer(packet), "same")
    context = loop.load(project)
    unit = next(key for key in context.items if key.startswith("study/"))
    assert any("needs a fresh checker" in p for p in loop.item_gate(context, unit))
    # Sources no requirement records yet hold the course, not the item filed with them.
    flag = {"item": unit, "flag": "unrecorded_sources", "detail": "3 sources unread."}
    context.flags_by_item.setdefault(unit, []).append(flag)
    held = loop.gate(context, (unit,))
    assert held["course"] == ["flag unrecorded_sources: 3 sources unread."]
    assert not any("unrecorded_sources" in problem for problem in held[unit])


def test_cli_uses_one_round_unless_a_budget_is_requested(project: Path) -> None:
    runner = CliRunner()
    assert json.loads(runner.invoke(app, ["review", "start", str(project)]).output)["budget"] == 1
    result = runner.invoke(app, ["review", "start", str(project), "--rounds", "3"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["budget"] == 3


def test_a_long_item_is_asked_fewer_verdicts_per_packet(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A 125 KB pattern lost verdicts at 30 per packet; longer items get fewer at a time.
    monkeypatch.setattr(loop, "PACKET_VERDICTS", 9)
    monkeypatch.setattr(loop, "PACKET_CHARS", 1)
    loop.start(project, workspaces=("study",))
    context = loop.load(project)
    expected = {key: loop.item_tasks(context, key) for key in loop.read_state(project).scope}
    opened = packets(project, loop.next_round(project))
    for packet in opened:
        for entry in packet["items"]:
            assert sum(len(entry[task]) for task in ("needs", "verify", "visuals", "rule")) <= 3
    for key, tasks in expected.items():
        entries = [e for p in opened for e in p["items"] if e["item"] == key]
        for task in ("needs", "verify", "visuals", "rule"):
            assert [v for e in entries for v in e[task]] == tasks[task]


def test_a_packet_asks_no_more_verdicts_than_one_checker_reply_can_hold(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Trial checkers gave up on packets asking for 100 to 312 quoted verdicts.
    monkeypatch.setattr(loop, "PACKET_VERDICTS", 8)
    loop.start(project, workspaces=("study",))
    context = loop.load(project)
    expected = {key: loop.item_tasks(context, key) for key in loop.read_state(project).scope}
    opened = packets(project, loop.next_round(project))
    assert len(opened) > 1
    for packet in opened:
        counts = [
            sum(len(entry[task]) for task in ("needs", "verify", "visuals", "rule"))
            for entry in packet["items"]
        ]
        assert sum(counts) <= loop.PACKET_VERDICTS
    for key, tasks in expected.items():
        entries = [e for p in opened for e in p["items"] if e["item"] == key]
        for task in ("needs", "verify", "visuals", "rule"):
            assert [v for e in entries for v in e[task]] == tasks[task]
        for entry in entries:
            assert entry["fingerprint"] == loop.packet_fingerprint(context.items[key])
            assert [(p["path"], p["text"]) for p in entry["passages"]] == loop._passages(
                context.items[key]
            )
            for field in ("outline", "earlier_terms", "source_pages", "digests", "visual_sheets"):
                assert entry.get(field) == entries[0].get(field)
            assert {flag["key"] for flag in entry["report"] if flag.get("needs_ruling")} == set(
                entry["rule"]
            )
    for packet in opened:
        # Every asked check has its brief; the rest of the profile's checks stay indexed.
        briefed = {brief["check"] for brief in packet["checks"]}
        indexed = {entry["check"] for entry in packet.get("other_checks", [])}
        assert {c for e in packet["items"] for c in e["needs"]} <= briefed
        assert briefed | indexed == {c.id for c in registry.judged(packet["profile"])}
        assert not briefed & indexed


def test_split_batches_of_one_item_share_one_passages_file(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # R1 (FAI round): 90 of 556 packets were over 256 KB, the largest 1,169 KB, because each
    # inlined the item's passages and every split batch repeated them; checkers could not
    # Read such files and sliced them with a shell they did not have.
    monkeypatch.setattr(loop, "PACKET_VERDICTS", 8)
    loop.start(project, workspaces=("study",))
    opened = loop.next_round(project)
    refs: dict[str, list] = {}
    for listed in opened["packets"]:
        for entry in json.loads((project / listed["path"]).read_bytes())["items"]:
            refs.setdefault(entry["item"], []).append(entry["passages"])
    key = next(key for key, found in refs.items() if len(found) > 1)
    ref = refs[key][0]
    assert isinstance(ref, dict), "passages are inlined in the packet"
    assert all(other == ref for other in refs[key])
    lines = (project / ref["path"]).read_text(encoding="utf-8").splitlines()
    assert len(lines) == ref["lines"]
    # Each line decodes to the passage a quote is checked against.
    passages = dict(loop.load(project).items[key].passages())
    for line in lines:
        path, _, text = line.partition("\t")
        assert passages[path] == json.loads(f'"{text}"')


@pytest.mark.parametrize("bound", [1, len(registry.judged("study-unit"))])
def test_item_needs_every_batch_before_scores_are_current(
    project: Path, monkeypatch: pytest.MonkeyPatch, bound: int
) -> None:
    monkeypatch.setattr(loop, "PACKET_VERDICTS", bound)
    loop.start(project, workspaces=("study",))
    before = loop.load(project)
    expected = {key: loop.item_tasks(before, key) for key in loop.read_state(project).scope}
    sent = packets(project, loop.next_round(project))
    first = sent[0]
    key = first["items"][0]["item"]
    loop.record(project, answer(first), "fresh")

    context = loop.load(project)
    assert set(loop.item_tasks(context, key)["needs"]) == (
        set(expected[key]["needs"]) - set(first["items"][0]["needs"])
    )
    assert loop.item_tasks(context, key)["visuals"] or loop.item_tasks(context, key)["rule"]
    assert any("unanswered" in p for p in loop.item_gate(context, key))
    card = loop.scorecard(context, loop.read_state(project))
    assert next(row for row in card["items"] if row["item"] == key)["scores"] == {}
    for packet in reversed(sent[1:]):
        loop.record(project, answer(packet), "fresh")
    context = loop.load(project)
    assert loop.item_tasks(context, key) == {"needs": [], "verify": [], "visuals": [], "rule": []}
    assert not any("unanswered" in p for p in loop.item_gate(context, key))
    card = loop.scorecard(context, loop.read_state(project))
    assert next(row for row in card["items"] if row["item"] == key)["scores"]
    for item, visuals in context.visuals.items():
        assert {v.visual for v in context.record(item).visuals} == set(visuals)


def test_closing_with_unanswered_packets_requires_an_explicit_choice(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    opened = loop.next_round(project)
    pending = [packet["packet"] for packet in opened["packets"]]
    runner = CliRunner()
    args = ["review", "close-round", str(project)]

    attempt = runner.invoke(app, args)

    assert attempt.exit_code != 0
    assert all(packet in str(attempt.exception) for packet in pending)
    status = loop.status(project)
    assert status["pending_packets"] == pending and status["open_round"]
    explicit = runner.invoke(app, [*args, "--incomplete"])
    assert explicit.exit_code == 0, explicit.output
    card = json.loads(explicit.output)
    assert card["status"] == "budget_spent" and not card["gate"]
    assert card["rounds"][0]["answered_packets"] == 0
    assert card["averages"] == {} and all(row["scores"] == {} for row in card["items"])
    assert card["score_coverage"] == {"scored_items": 0, "in_scope_items": 5, "complete": False}
    markdown = (project / ".tum-mcp/loop/scorecard.md").read_text(encoding="utf-8")
    assert "all 3" not in markdown and "unreviewed" in markdown


def test_a_codex_session_cannot_record_its_own_agents_as_fresh(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps(answer(packet)), encoding="utf-8")
    runner = CliRunner()
    monkeypatch.setenv("CODEX_THREAD_ID", "thread")

    for args in (["review", "record"], ["review", "plan-record"]):
        refused = runner.invoke(
            app, [*args, str(project), "--file", str(answers), "--provenance", "fresh"]
        )
        assert refused.exit_code != 0 and "run-checker" in str(refused.exception)
    assert loop.read_state(project).rounds[-1].pending_packets
    monkeypatch.delenv("CODEX_THREAD_ID")
    accepted = runner.invoke(
        app, ["review", "record", str(project), "--file", str(answers), "--provenance", "fresh"]
    )
    assert accepted.exit_code == 0, accepted.output


def test_status_names_a_pending_packet_whose_item_changed(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    assert "stale_packets" not in loop.status(project)
    entry = next(e for p in sent for e in p["items"] if e["item"].startswith("study/"))
    unit = project / "app/study/units" / f"{entry['item'].removeprefix('study/')}.json"
    value = json.loads(unit.read_text(encoding="utf-8"))
    block = next(b for b in value["blocks"] if b.get("paragraphs"))
    block["paragraphs"][0] += " One more sentence."
    unit.write_text(json.dumps(value), encoding="utf-8")

    status = loop.status(project)

    changed = [p["id"] for p in sent if any(e["item"] == entry["item"] for e in p["items"])]
    assert status["stale_packets"] == changed
    assert "changed after the packet was written" in status["next"]


def test_status_and_record_give_one_recovery_for_a_changed_legacy_packet(project: Path) -> None:
    # PR 86 gate: a packet written before block fingerprints were kept (block names as a list,
    # passages inline) cannot be recorded once its item changed. Status said to record it
    # anyway while record refused it and asked for a new round.
    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    path = project / ".tum-mcp/review/packets" / f"{sent[0]['id']}.json"
    legacy = json.loads(path.read_text(encoding="utf-8"))
    for stored, read in zip(legacy["items"], sent[0]["items"], strict=True):
        stored |= {"blocks": sorted(stored["blocks"]), "passages": read["passages"]}
    path.write_text(json.dumps(legacy), encoding="utf-8")
    key = edit_first_block(project)
    assert key in {e["item"] for e in legacy["items"]}

    status = loop.status(project)
    with pytest.raises(loop.AnswerError) as refused:
        loop.record(project, answer(sent[0]), "fresh")

    assert status["legacy_packets"] == [sent[0]["id"]]
    recovery = "close-round PROJECT --incomplete"
    assert recovery in status["next"] and "Record the pending" not in status["next"]
    assert recovery in refused.value.message
    # Another round needs the student's request, as every other budget message says.
    assert "student" in status["next"] and "student" in refused.value.message
    loop.close_round(project, incomplete=True)
    if loop.status(project)["status"] == "budget_spent":
        assert "Extend only if requested" in loop.status(project)["next"]
        loop.extend(project, 1)  # stands in for the student's request
    assert loop.next_round(project)["packets"]


def test_the_checker_prompt_reads_inline_passages_of_an_older_packet() -> None:
    # PR 86 gate: a packet written before passage files lists its passages inline; the brief
    # only described the passage file.
    from tum_mcp.course.review import runner

    assert "inline" in runner.PROMPT


def test_incomplete_checker_answers_report_the_entire_missing_verdict_set(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    response = answer(packet)
    for item in response["items"]:
        item["checks"] = {}
    with pytest.raises(CampusError) as refused:
        loop.record(project, response, "fresh")
    required = {check for item in packet["items"] for check in item["needs"]}
    assert len(required) > 20
    assert all(check in refused.value.message for check in required)


def test_a_spent_budget_stops_and_extending_continues(project: Path) -> None:
    assert loop.start(project).budget == 1
    check_all(project, fail={})
    edit_first_block(project)
    card = loop.close_round(project)
    assert card["status"] == "budget_spent" and not card["gate"]
    with pytest.raises(CampusError):
        loop.next_round(project)
    loop.extend(project, 1)
    assert loop.status(project)["status"] == "running"
    assert (
        (project / ".tum-mcp/loop/scorecard.md")
        .read_text(encoding="utf-8")
        .startswith("# Review scorecard")
    )


def test_a_headless_checker_is_recorded_as_fresh(project: Path, tmp_path: Path) -> None:
    loop.start(project, budget=5)
    opened = loop.next_round(project)
    packet_id = opened["packets"][0]["packet"]
    script = tmp_path / "fresh checker.py"
    script.write_text(
        "import json, re, sys\n"
        f"sys.path[:0] = [{str(Path(__file__).parent)!r}, {str(Path(__file__).parents[1])!r}]\n"
        "from pathlib import Path\n"
        "from test_review_loop import answer, read_packet\n"
        "path = re.search(r'at (\\S+\\.json)', sys.argv[1]).group(1)\n"
        "print(json.dumps(answer(read_packet(Path('.'), path))))\n"
    )
    result = CliRunner().invoke(
        app,
        [
            "review",
            "run-checker",
            str(project),
            "--packet",
            packet_id,
            "--command",
            shlex.join([sys.executable, str(script), "{prompt}"]),
        ],
    )
    assert result.exit_code == 0, result.output
    context = loop.load(project)
    recorded = json.loads(result.output)["recorded"]
    verdicts = context.record(recorded[0]).checks.values()
    assert verdicts and {verdict.provenance for verdict in verdicts} == {"fresh"}
    saved = json.loads((project / f".tum-mcp/review/packets/{packet_id}.answer.json").read_bytes())
    assert saved["packet"] == packet_id
    assert {item["item"] for item in saved["items"]} == set(recorded)


def test_duplicate_checker_waits_for_the_existing_packet_run(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from tum_mcp.course.review import runner

    loop.start(project)
    packet = packets(project, loop.next_round(project))[0]
    started, release = Event(), Event()
    calls = []

    def check(*args) -> dict:
        calls.append(args)
        started.set()
        assert release.wait(timeout=10)
        return answer(packet)

    monkeypatch.setattr(runner, "_ask", check)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(runner.run, project, packet["id"], "codex")
        try:
            assert started.wait(timeout=5)
            with pytest.raises(CampusError, match="already being checked"):
                runner.run(project, packet["id"], "codex")
        finally:
            release.set()
        assert first.result(timeout=5)["recorded"]
    assert len(calls) == 1


def test_advisory_flags_hold_the_gate_until_a_fresh_checker_rules(project: Path) -> None:
    # Given a situation question with text only, which the pilot's checkers passed in silence.
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    unit = document["units"][0]
    question = unit["questions"][0]
    question.update(level="apply", blocks=[])
    path.write_text(json.dumps(document))
    key = f"study/{unit['key']}"
    loop.start(project, budget=5)
    sent = packets(project, loop.next_round(project))
    entry = next(e for p in sent for e in p["items"] if e["item"] == key)
    flag = next(f for f in entry["report"] if f["flag"] == "text_only_question")
    assert flag["needs_ruling"] and flag["key"] in entry["rule"]
    # An answer that passes every check but says nothing about the flag is refused.
    packet = next(p for p in sent if any(e["item"] == key for e in p["items"]))
    silent = answer(packet)
    for item in silent["items"]:
        item["flags"] = []
    with pytest.raises(CampusError, match="needs a ruling"):
        loop.record(project, silent, "fresh")
    # An unrelated finding cannot stand in for addressing the reported defect.
    unrelated = answer(packet, fail={key: "clarity.terms_defined"})
    entry = next(item for item in unrelated["items"] if item["item"] == key)
    entry["flags"][0]["ruling"] = "finding"
    with pytest.raises(CampusError, match="no finding names representation.picture_carries_data"):
        loop.record(project, unrelated, "fresh")
    # The author's own ruling stays provisional; a fresh checker records an advisory ruling.
    loop.record(project, answer(packet), "same")
    assert any("needs a fresh checker" in p for p in loop.item_gate(loop.load(project), key))
    loop.record(project, answer(packet), "fresh")
    context = loop.load(project)
    assert context.record(key).rulings[flag["key"]].reason == RULED
    assert not any(flag["key"] in p for p in loop.item_gate(context, key))
    # Missing question context is a defect even when a fresh checker waives its flag.
    assert any("flag text_only_question:" in p for p in loop.item_gate(context, key))


def test_the_concept_check_is_answered_for_every_planned_concept(project: Path) -> None:
    path = content_file(project, "study")
    unit = json.loads(path.read_bytes())["units"][0]
    key = f"study/{unit['key']}"
    block = "the first trace"
    plan = {
        "item": key,
        "concepts": [
            {"name": name, "kind": "rule", "instance": "One case."}
            for name in ("Frontier order", "Goal test")
        ],
    }
    target = project / ".tum-mcp/plans" / f"{key}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(plan))
    loop.start(project, budget=5)
    packet = next(
        p
        for p in packets(project, loop.next_round(project))
        if any(e["item"] == key for e in p["items"])
    )
    entry = next(e for e in packet["items"] if e["item"] == key)
    assert [c["name"] for c in entry["concepts"]] == ["Frontier order", "Goal test"]
    answers = answer(packet)
    concept = next(i for i in answers["items"] if i["item"] == key)["checks"]
    concept["intuition.concepts_instanced"]["evidence"] = f"Frontier order: block {block}."
    with pytest.raises(CampusError, match="missing Goal test"):
        loop.record(project, answers, "fresh")
    concept["intuition.concepts_instanced"]["evidence"] += f" Goal test: block {block}."
    loop.record(project, answers, "fresh")


def test_selected_examples_reach_review_with_their_actual_teaching_blocks(project: Path) -> None:
    from tum_mcp.course.app.build import read_content

    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    unit = document["units"][0]
    key = f"study/{unit['key']}"
    examples = [
        {
            "name": "Goal test",
            "kind": "algorithm",
            "instance": "Start at A, goal B, stop when B is generated.",
            "example": {
                "origin": "source",
                "source": unit["sources"][0]["key"],
                "pages": "1-2",
                "shows": "Draw the A-B tree and test B on generation before adding successors.",
                "endpoint": "Return A-B without expanding B.",
                "block": "goal-run",
            },
        },
        {
            "name": "Heat accumulation",
            "kind": "rule",
            "instance": "Two cells contribute 2 and 3 joules, for 5 joules in total.",
            "example": {
                "origin": "source",
                "source": unit["sources"][0]["key"],
                "pages": "3-4",
                "shows": "Draw the cells and add each cell's contribution to the running sum.",
                "endpoint": "The final sum is 5 joules.",
                "block": "heat-grid",
            },
        },
    ]
    catalogue = json.loads((files("tum_mcp.bundled") / "exemplars/blocks.json").read_bytes())
    graph = catalogue["walkthrough-tree"] | {
        "key": "goal-run",
        "sources": [unit["sources"][0]["key"]],
    }
    graph["steps"][-1].update(
        action="Generate B and return A-B.",
        why="B passes the goal test on generation.",
        active=["b"],
        cutoff=[],
    )
    grid = {
        "kind": "walkthrough",
        "key": "heat-grid",
        "sources": graph["sources"],
        "stage": {
            "kind": "grid",
            "description": "Two cells with heat contributions.",
            "grids": [{"key": "heat", "cells": [["2", "3"]]}],
        },
        "steps": [
            {
                "action": "Add the first cell.",
                "why": "The running sum is 2 joules.",
                "grid_marks": [{"grid": "heat", "cell": "1:1"}],
            },
            {
                "action": "Add the second cell.",
                "why": r"The final sum is \(2 + 3 = 5\) joules.",
                "grid_marks": [{"grid": "heat", "cell": "1:2"}],
            },
        ],
    }
    unit["blocks"].extend([graph, grid])
    path.write_text(json.dumps(document))
    planned = {"item": key, "concepts": examples}
    target = project / ".tum-mcp/plans" / f"{key}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(planned))
    loop.start(project, workspaces=("study",))
    sent = packets(project, loop.next_round(project))
    packet = next(p for p in sent if p["items"][0]["item"] == key)
    entry = packet["items"][0]
    actual = next(u for u in read_content(project).units if u.key == unit["key"])
    paired = zip(entry["concepts"], examples, actual.blocks[-2:], strict=True)
    # R1 (FAI round): concept example blocks were inlined beside the passages (182 KB in one
    # packet); the packet points at the block's lines instead, and the passages file keeps
    # the prose of the walkthroughs but not their node keys, shapes and grid cells.
    lines = entry["passages"]
    paths = [passage["path"] for passage in lines]
    structural = r"\.(start|end|shape|frontier|visited|active|cutoff|grid|cell)(\[\d+\])*$"
    assert not [path for path in paths if re.search(structural, path)]
    assert any(re.search(r"\.steps\[\d+\]\.why$", path) for path in paths)
    assert any(re.search(r"\.nodes\[\d+\]\.label$", path) for path in paths)
    for concept, expected, block in paired:
        assert concept["example"] == expected["example"]
        assert "content" not in concept["example_block"]
        index = len(unit["blocks"]) - 2 + examples.index(expected)
        assert concept["example_block"]["location"] == f"blocks[{index}]"
        first, last = concept["example_block"]["lines"]
        shown = lines[first - 1 : last]
        assert shown and all(p["path"].startswith(f"blocks[{index}].") for p in shown)
        assert any(p["text"] == block.steps[0].action for p in shown)
    response = answer(packet)
    checks = response["items"][0]["checks"]
    checks["intuition.concepts_instanced"]["evidence"] = "Goal test; Heat accumulation."
    checks["coverage.examples_selected"]["evidence"] = "Both concepts are mentioned."
    with pytest.raises(CampusError, match="needs a comparison of each planned example"):
        loop.record(project, response, "fresh")
    checks["coverage.examples_selected"]["evidence"] = (
        "Goal test: goal-run draws A-B and returns when B is generated."
    )
    with pytest.raises(CampusError, match=r"missing Heat accumulation \(heat-grid\)"):
        loop.record(project, response, "fresh")
    checks["coverage.examples_selected"]["evidence"] = (
        "Goal test: goal-run draws A-B and returns when B is generated. "
        "Heat accumulation: heat-grid marks each cell, adds 2 and 3 and concludes 5 joules."
    )
    loop.record(project, response, "fresh")
    for other in sent:
        if other["id"] != packet["id"]:
            loop.record(project, answer(other), "fresh")
    # A later change to the selected endpoint must invalidate this review, even with no edit
    # to the lesson itself. Gate provenance alone must not do so.
    planned["concepts"][0]["example"]["endpoint"] = "Also show the reached set."
    target.write_text(json.dumps(planned))
    waiting = loop.verify_round(project)
    entries = [e for p in packets(project, waiting) for e in p["items"] if e["item"] == key]
    assert entries and "coverage.examples_selected" in entries[0]["needs"]


@pytest.mark.parametrize("repair_valid", [True, False])
def test_a_refused_checker_answer_repairs_or_reports_saved_partial_results(
    project: Path, tmp_path: Path, repair_valid: bool
) -> None:
    # A checker's whole review was lost twice to one malformed visual score.
    loop.start(project, budget=5)
    packet_id = loop.next_round(project)["packets"][0]["packet"]
    script = tmp_path / "fresh checker.py"
    script.write_text(
        "import json, re, sys\n"
        f"sys.path[:0] = [{str(Path(__file__).parent)!r}, {str(Path(__file__).parents[1])!r}]\n"
        "from pathlib import Path\n"
        "from test_review_loop import answer, read_packet\n"
        "prompt = sys.argv[1]\n"
        "packet = read_packet(Path('.'), re.search(r'packet at (\\S+\\.json)', prompt).group(1))\n"
        "result = answer(packet)\n"
        "if 'were refused' not in prompt:\n"
        "    result['items'][0]['checks'].pop(next(iter(result['items'][0]['checks'])))\n"
        f"elif {not repair_valid!r}:\n"
        "    result['items'][0]['checks'][next(iter(result['items'][0]['checks']))]['quote']"
        " = 'absent evidence'\n"
        "print(json.dumps(result))\n"
    )
    result = CliRunner().invoke(
        app,
        [
            "review",
            "run-checker",
            str(project),
            "--packet",
            packet_id,
            "--command",
            shlex.join([sys.executable, str(script), "{prompt}"]),
        ],
    )
    if repair_valid:
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["recorded"]
    else:
        assert result.exit_code != 0
    folder = project / ".tum-mcp/review/packets"
    sent = json.loads((folder / f"{packet_id}.json").read_bytes())
    saved = json.loads((folder / f"{packet_id}.answer.json").read_bytes())
    expected = sent["items"][0]["needs"]
    assert set(saved["items"][0]["checks"]) == set(expected)


def test_partial_current_verdicts_do_not_look_like_a_complete_perfect_score(project: Path) -> None:
    loop.start(project, workspaces=("study", "course"))
    check_all(project, fail={})
    edit_first_block(project)
    context = loop.load(project)
    card = loop.scorecard(context, loop.read_state(project))
    study = next(row for row in card["items"] if row["item"] == "study/graphs")
    assert study["scores"] == {}
    assert not card["score_coverage"]["complete"]
    assert card["score_coverage"]["scored_items"] < card["score_coverage"]["in_scope_items"]


def test_a_long_required_page_range_no_lesson_cites_asks_for_a_ruling(project: Path) -> None:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.checks.report import uncited_page_flags

    content = read_content(project)
    assert content is not None
    unit = content.units[0]
    source = unit.sources[0].key
    cited = unit.blocks[0].model_copy(update={"pages": "1-2", "sources": (source,)})
    content = content.model_copy(
        update={"units": (unit.model_copy(update={"blocks": (cited, *unit.blocks[1:])}),)}
    )
    folder = project / ".tum-mcp" / "preparation"
    folder.mkdir(parents=True, exist_ok=True)
    candidate = {
        "source": source,
        "disposition": "required",
        "basis": "source",
        "reason": "The requested lecture.",
        "locator": "pages 1-9",
    }
    scope = {
        "course_key": "c",
        "semester": "s",
        "workspaces": ["study"],
        "mode": "selected_sources",
        "inventory": [candidate],
        "demands": [],
    }
    (folder / "scope.json").write_text(json.dumps(scope), encoding="utf-8")
    found: list[tuple[str, str]] = []
    uncited_page_flags(project, content, lambda item, kind, detail: found.append((item, detail)))
    # Pages 3-9 run seven pages without a citation; pages 1-2 are cited.
    assert [item for item, _ in found] == [f"study/{unit.key}"] and "Pages 3-9" in found[0][1]


@pytest.mark.parametrize("covers", [1, [1], "blocks:0"])
def test_a_changed_pending_verdict_with_malformed_covers_is_refused_for_repair(
    project: Path, covers: object
) -> None:
    # Release gate: a malformed `covers` crashed recording of a changed item's packet before
    # the checker could repair its answer.
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet)
    check = next(iter(response["items"][0]["checks"]))
    response["items"][0]["checks"][check]["covers"] = covers
    assert edit_first_block(project) == key

    with pytest.raises(loop.AnswerError):
        loop.record(project, response, "fresh")


def test_a_changed_pending_verdict_that_is_not_an_object_is_refused_for_repair(
    project: Path,
) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    response = answer(packet)
    check = next(iter(response["items"][0]["checks"]))
    response["items"][0]["checks"][check] = "pass"
    edit_first_block(project)

    with pytest.raises(loop.AnswerError):
        loop.record(project, response, "fresh")


@pytest.mark.parametrize("shape", ["number", "check-list", "scalar-verdict"])
def test_a_changed_item_with_a_malformed_finding_is_refused_for_repair(
    project: Path, shape: str
) -> None:
    # Release gate: on a changed item, a finding of 17, a finding whose check is a list and a
    # finding linked to a verdict given as a string crashed recording instead of being
    # reported for the checker to repair.
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    item = response["items"][0]
    if shape == "number":
        item["findings"][0] = 17
    elif shape == "check-list":
        item["findings"][0]["check"] = []
    else:
        item["checks"]["clarity.one_reading"] = "fail"
    edit_first_block(project)

    with pytest.raises(loop.AnswerError):
        loop.record(project, response, "fresh")


@pytest.mark.parametrize(
    "shape", ["linked-scalar-verdict", "list-verdict", "null-verify", "unicode-index"]
)
def test_a_changed_item_with_a_malformed_answer_is_refused_whole(project: Path, shape: str) -> None:
    # Release gate: on a changed item these shapes crashed recording; origin/main refuses the
    # changed item with a structured error, and so does partial recording now.
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    item = response["items"][0]
    finding = item["findings"][0]
    other = next(check for check in item["checks"] if check != finding["check"])
    if shape == "linked-scalar-verdict":
        finding["also"] = [other]
        item["checks"][other] = "fail"
    elif shape == "list-verdict":
        item["checks"][other] = []
    elif shape == "null-verify":
        item["verify"] = None
    else:
        finding["location"] = "blocks[\u00b2].paragraphs[0]"
    edit_first_block(project)

    with pytest.raises(loop.AnswerError, match="content changed since the packet"):
        loop.record(project, response, "fresh")
