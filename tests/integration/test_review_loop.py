import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from documents import content_file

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
    """A packet whose passage files hold exactly its inline passages, one per line."""
    packet = json.loads((project / name).read_text(encoding="utf-8"))
    for entry in packet["items"]:
        lines = (project / entry["passage_file"]["path"]).read_text(encoding="utf-8")
        assert entry["passages"] == [
            {"path": json.loads(f'"{path}"'), "text": json.loads(f'"{text}"')}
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


def test_punctuation_defect_needs_the_entire_passage_at_the_reported_location(
    project: Path,
) -> None:
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    document["units"][0]["blocks"][0]["points"] = ["."]
    path.write_text(json.dumps(document))
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    finding = response["items"][0]["findings"][0]
    finding["quote"] = "."
    with pytest.raises(loop.AnswerError, match="finding quote"):
        loop.record(project, response, "fresh")
    finding["location"] = "blocks[0].points[0]"
    loop.record(project, response, "fresh")
    assert loop.load(project).record(key).findings[0].location == finding["location"]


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


def test_review_status_reserves_verification_for_finished_repairs(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    for packet in packets(project, loop.next_round(project)):
        loop.record(project, answer(packet), "fresh")
    key = edit_first_block(project)
    for packet in packets(project, loop.verify_round(project)):
        loop.record(project, answer(packet, fail={key: "clarity.one_reading"}), "fresh")
    finding = loop.load(project).record(key).findings[0]
    edit_first_block(project)
    # A changed passage is stale but its finding is still open. Register the fix
    # before spending the last pass, or the checker won't be asked to verify it.
    assert "review fix" in loop.status(project)["next"]
    loop.change(project, key, finding.id, "fixed")
    assert loop.status(project)["next"] == "tum-mcp review verify PROJECT"
    for packet in packets(project, loop.verify_round(project)):
        loop.record(project, answer(packet), "fresh")
    status = loop.status(project)
    assert status["fixes_to_verify"] == 0
    assert loop.load(project).record(key).findings[0].status == "verified"
    # This fixture still has unrelated lint problems.
    assert not status["gate"] and "blockers" in status["next"]


def test_last_pass_repair_is_reported_without_requesting_a_third_pass(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    for packet in packets(project, loop.next_round(project)):
        loop.record(project, answer(packet), "fresh")
    key = edit_first_block(project)
    for packet in packets(project, loop.verify_round(project)):
        loop.record(project, answer(packet), "fresh")
    edit_first_block(project)
    for packet in packets(project, loop.verify_round(project)):
        loop.record(project, answer(packet, fail={key: "clarity.one_reading"}), "fresh")
    assert "review fix" in loop.status(project)["next"]
    edit_first_block(project)
    loop.change(project, key, loop.load(project).record(key).findings[0].id, "fixed")
    status = loop.status(project)
    assert status["fixes_to_verify"] == 1
    assert "unverified" in status["next"] and "review verify" not in status["next"]
    assert not loop.close_round(project)["gate"]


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

    available = runner.CLAUDE_TOOLS.split(",")
    assert all(re.search(rf"\b{tool}\b", prompts[0]) for tool in available)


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


def test_reordering_named_blocks_invalidates_an_open_packet(project: Path) -> None:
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
    with pytest.raises(CampusError, match="content changed since the packet"):
        loop.record(project, response, "fresh")


@pytest.mark.parametrize(
    ("malform", "message"),
    [
        (lambda reply, first, _: reply.update(findings=["wrong"]), "cannot be recorded"),
        (lambda reply, first, _: reply["checks"].update({first: "pass"}), "cannot be recorded"),
        (lambda reply, first, _: reply["checks"][first].update(verdict=[]), "cannot be recorded"),
        # A finding whose why is not text.
        (
            lambda reply, first, _: (
                reply["checks"][first].update(verdict="fail"),
                reply.update(
                    findings=[
                        {
                            "check": first,
                            "quote": reply["checks"][first]["quote"],
                            "location": reply["checks"][first]["location"],
                            "why": ["Missing input"],
                            "fix": "Name the input.",
                        }
                    ]
                ),
            ),
            "cannot be recorded",
        ),
        (lambda reply, first, _: reply["checks"][first].update(reason=13), "cannot be recorded"),
        (
            lambda reply, first, _: reply["checks"][first].update(evidence={"result": "pass"}),
            "cannot be recorded",
        ),
        # A finding linking a check whose verdict is not an object.
        (
            lambda reply, first, second: (
                reply.update(findings=[{"check": first, "also": [second]}]),
                reply["checks"].update({second: "fail"}),
            ),
            "cannot be recorded",
        ),
    ],
    ids=[
        "finding-not-object",
        "verdict-not-object",
        "verdict-not-text",
        "why-not-text",
        "reason-not-text",
        "evidence-not-text",
        "linked-verdict-not-object",
    ],
)
@pytest.mark.parametrize("partial", [False, True], ids=["attempt", "final-attempt"])
def test_a_malformed_answer_is_refused_and_records_nothing(
    project: Path, malform: Callable[[dict, str, str], object], message: str, partial: bool
) -> None:
    # Checker JSON is untrusted. 0.29.1's recording fails on these shapes before writing
    # anything; it still does, on a final attempt too, now with the reason.
    loop.start(project, workspaces=("study",))
    packet = next(
        p for p in packets(project, loop.next_round(project)) if p["profile"] == "study-unit"
    )
    response = answer(packet)
    reply = response["items"][0]
    malform(reply, *list(reply["checks"])[:2])
    with pytest.raises(CampusError, match=message):
        loop.record(project, response, "fresh", partial=partial)
    assert loop.status(project)["pending_packets"]
    assert not loop.load(project).record(reply["item"]).checks


@pytest.mark.parametrize("before", ["passed", "uncertain", "reordered"])
def test_a_verify_pass_opens_a_new_finding_on_an_unchanged_block(
    project: Path, before: str
) -> None:
    # PR 86 gate: an edit can make an unchanged block wrong, such as an objective whose
    # definitions were removed. A verify pass stored such a finding as advice when the earlier
    # pass had judged its check there, and the item passed the gate. It opens and holds it.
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
    if before in {"passed", "uncertain"}:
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


@pytest.mark.parametrize("open_first", [False, True])
def test_merged_findings_on_an_unchanged_block_stay_open(project: Path, open_first: bool) -> None:
    # PR 86 gate: two findings on the same unchanged quote merged into one finding that held
    # nothing at the gate, in either answer order. Merged findings stay open.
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
    plain, linked = defect, defect | {"also": [unjudged]}
    item["findings"].extend([linked, plain] if open_first else [plain, linked])
    for other in verification:
        if other is not packet:
            loop.record(project, answer(other), "fresh")

    assert loop.record(project, response, "fresh")["opened"] == 1

    (finding,) = loop.load(project).record(key).findings
    assert (finding.status, finding.check, finding.also) == ("open", settled, (unjudged,))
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


def test_concurrent_packet_commits_retain_both_answers(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, BrokenBarrierError

    monkeypatch.setattr(loop, "PACKET_VERDICTS", 8)
    loop.start(project, workspaces=("study",))
    first, second, *_ = packets(project, loop.next_round(project))
    grade = loop._record_item
    barrier = Barrier(2)

    def overlapping(*args, **kwargs):
        # If both recorders read the same round, force the conflicting interleaving.
        # A serialized commit enters alone and releases the barrier on timeout.
        try:
            barrier.wait(timeout=1)
        except BrokenBarrierError:
            pass
        return grade(*args, **kwargs)

    monkeypatch.setattr(loop, "_record_item", overlapping)
    with ThreadPoolExecutor(2) as pool:
        calls = [
            pool.submit(loop.record, project, answer(packet), "fresh") for packet in (first, second)
        ]
        for call in calls:
            call.result(timeout=15)
    state = loop.read_state(project)
    assert state and set(state.rounds[-1].answered or ()) == {first["id"], second["id"]}
    context = loop.load(project)
    for packet in (first, second):
        for item in packet["items"]:
            assert set(item["needs"]) <= context.record(item["item"]).checks.keys()


@pytest.mark.parametrize("bad_lesson", [True, False])
@pytest.mark.parametrize("collision", [True, False])
def test_citation_uses_full_review_route(exercise_project, monkeypatch, bad_lesson, collision):
    from types import SimpleNamespace

    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.content.exercise_data import read_exercises

    root = exercise_project
    study = read_content(root)
    exercises = read_exercises(root)
    unit = study.units[0]
    group = exercises.sets[0]
    ex = group.exercises[0]
    if collision:
        ex = ex.model_copy(update={"key": unit.key})
    if bad_lesson:
        unit = unit.model_copy(
            update={
                "blocks": (unit.blocks[0].model_copy(update={"pages": "999"}), *unit.blocks[1:])
            }
        )
    else:
        ex = ex.model_copy(
            update={
                "statement": (
                    ex.statement[0].model_copy(update={"pages": "999"}),
                    *ex.statement[1:],
                )
            }
        )
    group = group.model_copy(update={"exercises": (ex, *group.exercises[1:])})
    monkeypatch.setattr(
        "tum_mcp.course.sources.text.cached_record", lambda *_: SimpleNamespace(pages=[None] * 100)
    )
    ctx = loop.load(
        root,
        content=study.model_copy(update={"units": (unit, *study.units[1:])}),
        exercises=exercises.model_copy(update={"sets": (group,)}),
        include_course_map=False,
        include_media=False,
        answer_scope=(),
    )
    owners = [
        key
        for key, flags in ctx.flags_by_item.items()
        for flag in flags
        if flag["flag"] == "citation_page" and "999" in flag["detail"]
    ]
    assert owners == [f"study/{unit.key}" if bad_lesson else f"exercises/{group.key}/{ex.key}"]
