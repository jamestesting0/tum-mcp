"""Multi-round review loop, batching and checker runner tests split for xdist balance."""

import json
import re
import shlex
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest
from documents import content_file
from test_review_loop import RULED, answer, check_all, edit_first_block, packets, read_packet
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.review import loop, registry
from tum_mcp.course.review.models import CRITERIA
from tum_mcp.errors import CampusError


@pytest.fixture(autouse=True)
def one_packet_per_item(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the fixture lesson in one packet; batching tests set their own smaller bound."""
    monkeypatch.setattr(loop, "PACKET_VERDICTS", 100)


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
            # The passage file holds every passage 0.29.1 put in the packet itself.
            assert [(p["path"], p["text"]) for p in entry["passages"]] == (
                context.items[key].passages()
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
    # R1 (FAI round): checkers could not Read packets over 256 KB and sliced them with a shell
    # they did not have. Every batch of an item names one text file of its passages, which a
    # checker pages and searches; the packet keeps them inline, as 0.29.1's scripts read them.
    monkeypatch.setattr(loop, "PACKET_VERDICTS", 8)
    loop.start(project, workspaces=("study",))
    opened = loop.next_round(project)
    refs: dict[str, list] = {}
    for listed in opened["packets"]:
        for entry in json.loads((project / listed["path"]).read_bytes())["items"]:
            refs.setdefault(entry["item"], []).append(entry["passage_file"])
            assert isinstance(entry["passages"], list)
    key = next(key for key, found in refs.items() if len(found) > 1)
    ref = refs[key][0]
    assert all(other == ref for other in refs[key])
    lines = (project / ref["path"]).read_text(encoding="utf-8").splitlines()
    assert len(lines) == ref["lines"]
    # Each line decodes to the passage a quote is checked against.
    passages = dict(loop.load(project).items[key].passages())
    for line in lines:
        path, _, text = line.partition("\t")
        assert passages[path] == json.loads(f'"{text}"')


@pytest.mark.parametrize("bound", [8, len(registry.judged("study-unit"))])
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


def test_the_checker_prompt_reads_inline_passages_of_an_older_packet() -> None:
    # PR 86 gate: a packet written before passage files has only inline passages; the brief
    # names both, so a checker of either packet finds them.
    from tum_mcp.course.review import runner

    assert "`passage_file`" in runner.PROMPT and "packet's `passages`" in runner.PROMPT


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
    for concept, expected, block in paired:
        assert concept["example"] == expected["example"]
        assert concept["example_block"]["content"] == block.model_dump(mode="json")
        index = len(unit["blocks"]) - 2 + examples.index(expected)
        assert concept["example_block"]["location"] == f"blocks[{index}]"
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


def test_a_later_round_keeps_the_passages_an_earlier_packet_names(project: Path) -> None:
    # Gate review: the passage file was rewritten by the next round, so an earlier packet
    # pointed at text from a revision it never saw; 0.29.1 packets held their own text.
    loop.start(project, 2, workspaces=("study",))
    first = loop.next_round(project)["packets"][0]["path"]
    before = read_packet(project, first)
    loop.close_round(project, incomplete=True)
    path = content_file(project, "study")
    document = json.loads(path.read_bytes())
    document["units"][0]["blocks"][0]["paragraphs"][0] = "A replaced opening paragraph."
    path.write_text(json.dumps(document))
    loop.next_round(project)
    assert read_packet(project, first) == before


def test_a_repair_that_leaves_a_malformed_field_out_records_nothing(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Gate review: a repair that fixed only the malformed verdict left out the malformed
    # findings; the merge filled them in empty, so the answer was recorded and the reported
    # defect dropped. 0.29.1 saved nothing of such an answer and kept the packet pending.
    from tum_mcp.course.review import runner

    loop.start(project, workspaces=("study",))
    packet = next(
        p for p in packets(project, loop.next_round(project)) if p["profile"] == "study-unit"
    )
    complete = answer(packet)
    first = complete["items"][0]
    check = next(iter(first["checks"]))
    verdict = first["checks"][check]
    first["checks"][check] = []
    first["findings"] = {"check": check, "why": "The trace has no inputs.", "fix": "Show them."}
    repair = {"items": [{"item": first["item"], "checks": {check: verdict}}]}
    replies = iter((complete, repair, repair))
    monkeypatch.setattr(runner, "_ask", lambda *args: next(replies))

    with pytest.raises(CampusError, match="cannot be recorded"):
        runner.run(project, packet["id"], "codex")
    assert not loop.load(project).record(first["item"]).checks
    assert packet["id"] in loop.status(project)["pending_packets"]


@pytest.mark.parametrize("malformed", ["findings", "verdict"])
def test_a_malformed_repair_ends_the_run_without_saving(
    project: Path, monkeypatch: pytest.MonkeyPatch, malformed: str
) -> None:
    # Gate review: a repair with malformed findings replaced the original's valid finding, or
    # one giving a verdict as a string was asked to repair again; either way a later repair
    # led to a partial save. 0.29.1 failed on the malformed repair and saved nothing.
    from tum_mcp.course.review import runner

    loop.start(project, workspaces=("study",))
    packet = next(
        p for p in packets(project, loop.next_round(project)) if p["profile"] == "study-unit"
    )
    complete = answer(packet)
    first = complete["items"][0]
    missing = next(iter(first["checks"]))
    verdict = first["checks"].pop(missing)
    bad = {"item": first["item"], "checks": {missing: verdict}, "findings": {"bad": True}}
    if malformed == "verdict":
        bad = {"item": first["item"], "checks": {missing: "pass"}}
    later = {"items": [{"item": first["item"], "checks": {missing: verdict}, "findings": []}]}
    replies = iter((complete, {"items": [bad]}, later))
    monkeypatch.setattr(runner, "_ask", lambda *args: next(replies))

    # 0.29.1's merge fails on malformed findings; its recording fails on the string verdict.
    with pytest.raises((CampusError, ValueError)):
        runner.run(project, packet["id"], "codex")
    assert not loop.load(project).record(first["item"]).checks


def test_a_finding_is_kept_when_another_verdict_lacks_its_value(project: Path) -> None:
    # Gate review: a verdict without its `verdict` field is a problem 0.29.1 reports; on a
    # final attempt it still saves the valid failing finding as open. Extra checks outside
    # the packet are not read.
    loop.start(project, workspaces=("study",))
    packet = next(
        p for p in packets(project, loop.next_round(project)) if p["profile"] == "study-unit"
    )
    response = answer(packet)
    reply = response["items"][0]
    failing, other = list(reply["checks"])[:2]
    reply["checks"][failing].update(verdict="fail")
    reply["findings"] = [
        {
            "check": failing,
            "quote": reply["checks"][failing]["quote"],
            "location": reply["checks"][failing]["location"],
            "why": "The quoted step contradicts its source.",
            "fix": "Restate the step as the source gives it.",
        }
    ]
    del reply["checks"][other]["verdict"]
    reply["checks"]["not.asked"] = "pass"
    with pytest.raises(CampusError, match="verdict must be pass, fail or uncertain"):
        loop.record(project, response, "fresh", partial=True)
    (finding,) = loop.load(project).record(reply["item"]).findings
    assert (finding.check, finding.status) == (failing, "open")


def test_a_custom_checker_command_keeps_the_runner_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Gate review: a --command checker reading the runner's piped stdin got EOF; only the
    # built-in hosts get none, as codex exec waits for a piped stdin to close.
    from tum_mcp.course.review import runner

    seen = []

    def fake_run(argv, **options):
        seen.append(options.get("stdin"))
        return subprocess.CompletedProcess(argv, 0, stdout='{"items": []}', stderr="")

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    runner._ask(tmp_path, "Check.", "claude", "my-checker {prompt}")
    assert seen == [None]


def test_finding_text_the_app_refuses_becomes_a_repairable_problem(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    response = answer(packet, fail={key: "clarity.one_reading"})
    response["items"][0]["findings"][0]["why"] = r"It needs \(\badcommand{U}\)."

    with pytest.raises(loop.AnswerError) as refused:
        loop.record(project, response, "fresh")

    assert [(p["kind"], p["id"]) for p in refused.value.problems] == [("finding", "0")]
    assert "why: Value error, Formula" in refused.value.problems[0]["message"]
    assert not loop.load(project).record(key).findings


def test_unknown_covered_blocks_are_named_with_the_expected_form(project: Path) -> None:
    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    entry = packet["items"][0]
    block = next(name for name in entry["blocks"] if name.startswith("blocks:"))
    bare = block.removeprefix("blocks:")
    check = "correctness.source_match"

    with pytest.raises(loop.AnswerError) as refused:
        loop.record(project, answer(packet, covers={entry["item"]: {check: [bare]}}), "fresh")

    (message,) = [p["message"] for p in refused.value.problems if p["id"] == check]
    assert f"unknown blocks {bare};" in message and "blocks:" in message


def test_a_blank_note_on_a_visual_scored_three_throughout_is_no_note(project: Path) -> None:
    from tum_mcp.course.review.models import VisualReview

    review = VisualReview.model_validate(
        {"visual": "block:3", "scores": dict.fromkeys(CRITERIA, 3), "note": " "}
    )

    assert review.note is None


@pytest.mark.parametrize("repaired", [True, False], ids=["repair", "malformed-repair"])
def test_run_checker_asks_for_a_repair_of_a_refused_finding(
    project: Path, monkeypatch: pytest.MonkeyPatch, repaired: bool
) -> None:
    # Real runs: a finding whose text the app refuses ended run-checker without a repair, and
    # a repair reply in another shape crashed it with a TypeError.
    from tum_mcp.course.review import runner

    loop.start(project, workspaces=("study",))
    packet = packets(project, loop.next_round(project))[0]
    key = packet["items"][0]["item"]
    first = answer(packet, fail={key: "clarity.one_reading"})
    finding = dict(first["items"][0]["findings"][0])
    first["items"][0]["findings"][0]["fix"] = r"Show \(\badcommand{U}\)."
    repair = (
        {"items": [{"item": key, "findings": [finding | {"_index": 0}]}]}
        if repaired
        else {"items": [f"{key}: fixed"]}
    )
    replies = iter([first, repair])
    monkeypatch.setattr(runner, "_ask", lambda *args: next(replies))

    if not repaired:
        with pytest.raises(CampusError, match="repair is not in the answers shape"):
            runner.run(project, packet["id"], "codex")
        assert not loop.load(project).record(key).checks
        return
    assert key in runner.run(project, packet["id"], "codex")["recorded"]
    assert [f.fix for f in loop.load(project).record(key).findings] == [finding["fix"]]
