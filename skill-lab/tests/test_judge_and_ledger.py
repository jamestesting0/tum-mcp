import json

import pytest
from skill_lab import LabError, judge, ledger, paths, rounds


def test_blind_ids_are_stable_and_hide_variant_names():
    first = judge.assign_ids("r1|base-1|inv-1|0")
    assert first == judge.assign_ids("r1|base-1|inv-1|0")
    assert set(first) == {"A", "B"} and set(first.values()) == {"left", "right"}


def test_verdict_parsing_and_unblinding():
    text = verdict_text("A")
    verdict = judge.parse_verdict(text)
    named = judge.unblind(verdict, {"A": "right", "B": "left"}, {"left": "base", "right": "inv"})
    assert named["overall"] == "inv"
    assert named["preference"] == dict.fromkeys(judge.DIMENSIONS, "inv")
    assert named["scores"]["base"] == dict.fromkeys(judge.DIMENSIONS, 2)
    with pytest.raises(LabError):
        judge.parse_verdict("no block here")
    with pytest.raises(LabError):
        judge.parse_verdict('```json\n{"scores": {}, "preference": {}, "overall": "C"}\n```')


def test_review_parsing_and_other_host_reviewer():
    review = judge.parse_review(
        'Notes\n```json\n{"scores": {"lessons": {"clarity": 2}, "exercises": null},'
        ' "findings": [{"dimension": "clarity", "where": "L1", "problem": "p", "fix": "f"}]}\n```'
    )
    assert review["findings"][0]["where"] == "L1"
    with pytest.raises(LabError):
        judge.parse_review('```json\n{"scores": {}}\n```')
    config = {
        "confirm_judges": [
            {"host": "claude", "model": "claude-opus-5-5", "effort": "xhigh"},
            {"host": "codex", "model": "gpt-6.1-sol", "effort": "xhigh"},
        ]
    }
    assert str(judge.other_host_reviewer(config, "claude")) == "codex:gpt-6.1-sol:xhigh"
    assert str(judge.other_host_reviewer(config, "codex")) == "claude:claude-opus-5-5:xhigh"


DECISION = """## Weakness
Dense lesson blocks.

## Edits
- prepare-study writing reference: split rule -> fewer long blocks -> helped

## Lesson
No lesson.

## Decision
Dropped; the confirmation judges disagreed.
"""


def test_ledger_rejects_unsafe_text_and_appends_clean_entries(lab_state, tmp_path):
    rounds.save(
        "r1",
        {
            "scenario": "smoke",
            "confirm_scenario": None,
            "roles": {
                "author": {"host": "claude", "model": "opus", "effort": "high"},
                "judge": {"host": "codex", "model": "gpt-6.1-sol", "effort": "xhigh"},
            },
            "base": {"ref": "0123456789abcdef", "patches": []},
        },
    )
    target = tmp_path / "ledger.md"
    target.write_text("# Ledger\n")
    decision = tmp_path / "decision.md"
    for unsafe in (
        DECISION + "\nSee https://www.moodle.tum.de/course/view.php?id=1\n",
        DECISION + "\n> quoted slide text\n",
        DECISION + "\nFile at /Users/someone/x\n",
        "## Weakness\nOnly one section.\n",
    ):
        decision.write_text(unsafe)
        with pytest.raises(LabError):
            ledger.add("r1", decision, target)
    decision.write_text(DECISION)
    ledger.add("r1", decision, target)
    text = target.read_text()
    assert "## r1 (" in text and "### Weakness" in text and "author: claude:opus:high" in text


def fake_run(round_id, run_id, author, started, workspaces, materials):
    run_dir = paths.round_dir(round_id) / "runs" / run_id
    app = run_dir / "workspace" / "app"
    app.mkdir(parents=True)
    for name in workspaces:
        (app / name).mkdir()
        (app / name / "index.json").write_text("{}")
    (app / "data.mjs").write_text("{}")
    state = run_dir / "workspace" / ".tum-mcp" / "state.json"
    state.parent.mkdir()
    state.write_text("{}")
    for name in materials:
        (run_dir / "workspace" / "materials" / name).parent.mkdir(parents=True, exist_ok=True)
        (run_dir / "workspace" / "materials" / name).write_text(name)
    record = {
        "id": run_id,
        "round": round_id,
        "variant": run_id.rsplit("-", 1)[0],
        "author": author,
        "scenario": "s",
        "status": "completed",
        "started": started,
        "project": ".",
        "inventory_hash": ",".join(materials),
    }
    (run_dir / "run.json").write_text(json.dumps(record))
    return record


def test_a_round_judges_its_candidates_against_the_previous_rounds_runs(lab_state):
    # Given an earlier round's runs by two authors and one candidate per author now.
    claude, codex = "claude:sonnet:high", "codex:gpt-6.1-terra:xhigh"
    fake_run("t1", "base-1", claude, "1", ["study"], ["a.pdf"])
    fake_run("t1", "base-2", claude, "2", ["study", "exercises"], ["a.pdf"])
    fake_run("t1", "base-3", codex, "3", ["study"], ["a.pdf"])
    assert sorted(rounds.inherited_baselines("t1")) == ["t1/base-2", "t1/base-3"]
    rounds.save("r1", {"baselines": ["t1/base-2", "t1/base-3"]})
    fake_run("r1", "candidate-1", codex, "4", ["study", "exam"], ["a.pdf", "b.pdf"])
    fake_run("r1", "candidate-2", claude, "5", ["study", "exercises"], ["a.pdf"])
    # When the round pairs runs, each baseline meets the newest candidate by its author.
    assert judge.default_pairs("r1") == [["t1/base-2", "candidate-2"], ["t1/base-3", "candidate-1"]]
    # Then the packet carries only comparable workspaces and each candidate's sources.
    left = judge.find_run("r1", "t1/base-3")
    right = judge.find_run("r1", "candidate-1")
    packet = lab_state / "packet"
    built = judge.build_packet("k", left, right, packet)
    assert built["unjudged"] == {"Exam": "candidate-1"}
    assert built["same_materials"] is False
    for letter, side in built["ids"].items():
        expected = ["a.pdf"] if side == "left" else ["a.pdf", "b.pdf"]
        assert (
            sorted(p.name for p in (packet / "sources" / letter / "materials").iterdir())
            == expected
        )
        app = packet / "candidates" / letter / "app"
        assert sorted(p.name for p in app.iterdir()) == ["study"]
    with pytest.raises(LabError):
        rounds.checked_baselines(["base-2"])


@pytest.mark.parametrize(
    ("right_path", "right_bytes", "same"),
    [
        ("slides.pdf", b"first", True),
        ("renamed.pdf", b"first", False),
        ("slides.pdf", b"other", False),
        (None, b"", None),
    ],
)
def test_blind_sources_compare_all_project_names_and_bytes(
    lab_state, right_path, right_bytes, same
):
    author = "codex:gpt-6.1-terra:high"
    left = fake_run("r1", "base-1", author, "1", [], ["common.pdf"])
    right = fake_run("r1", "candidate-1", author, "2", [], ["common.pdf"])
    for record, name, body in ((left, "slides.pdf", b"first"), (right, right_path, right_bytes)):
        root = paths.round_dir("r1") / "runs" / record["id"] / "workspace" / "another-course"
        (root / ".tum-mcp").mkdir(parents=True)
        (root / ".tum-mcp/state.json").write_text("{}")
        if name:
            (root / "materials").mkdir()
            (root / "materials" / name).write_bytes(body)

    packet = lab_state / "packet"
    built = judge.build_packet("k", left, right, packet)

    assert built["same_materials"] is same
    for letter, side in built["ids"].items():
        available = packet / "sources" / letter
        assert (available / "materials/common.pdf").read_text() == "common.pdf"
        name, body = ("slides.pdf", b"first") if side == "left" else (right_path, right_bytes)
        if name:
            assert (available / "another-course/materials" / name).read_bytes() == body


def test_baseline_timing_is_compared_only_with_the_same_speed_tier(lab_state):
    standard = "codex:gpt-6.1-terra:high"
    fast = f"{standard}:fast"
    base = fake_run("t1", "base-1", standard, "1", [], [])
    base["minutes"] = 12.0
    runs_path = paths.round_dir("t1") / "runs" / "base-1" / "run.json"
    runs_path.write_text(json.dumps(base))
    rounds.save("r1", {"baselines": ["t1/base-1"]})
    candidate = fake_run("r1", "candidate-1", fast, "2", [], [])
    candidate["minutes"] = 8.0
    candidate_path = paths.round_dir("r1") / "runs" / "candidate-1" / "run.json"
    candidate_path.write_text(json.dumps(candidate))

    row = rounds.status_rows("r1")[0]
    assert row["baseline_timing"] == {
        "baseline": "t1/base-1",
        "timing": "not comparable (fast vs standard tier)",
    }
    assert "phase_table" not in row and "output_bytes" not in row
    workflow = {
        "phase_table": [{"turn": 1, "kind": "study.build", "minutes": 1.5}],
        "output_chars": 1,
        "output_bytes": 2,
        "uncertain_causes": {"Slide image unavailable.": 2},
    }
    (candidate_path.parent / "metrics.json").write_text(json.dumps(workflow))
    measured = rounds.status_rows("r1")[0]
    assert {key: measured[key] for key in workflow} == workflow
    assert judge.default_pairs("r1") == [["t1/base-1", "candidate-1"]]

    base["author"] = fast
    runs_path.write_text(json.dumps(base))
    assert rounds.status_rows("r1")[0]["baseline_timing"] == {
        "baseline": "t1/base-1",
        "delta_minutes": -4.0,
    }


def test_run_judges_parallelizes_distinct_hosts_and_serializes_same_host():
    import threading

    from skill_lab.models import ModelSpec

    distinct = [
        ModelSpec.parse("claude:opus:high"),
        ModelSpec.parse("codex:gpt-6.1-sol:high"),
    ]
    barrier = threading.Barrier(2, timeout=5)

    def parallel_runner(spec: ModelSpec) -> dict:
        barrier.wait()
        return {"judge": str(spec)}

    assert judge._run_judges(distinct, parallel_runner) == [
        {"judge": "claude:opus:high"},
        {"judge": "codex:gpt-6.1-sol:high"},
    ]

    same_host = [
        ModelSpec.parse("claude:opus:high"),
        ModelSpec.parse("claude:sonnet:high"),
    ]
    active = 0
    max_active = 0
    lock = threading.Lock()

    def serial_runner(spec: ModelSpec) -> dict:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        try:
            return {"judge": str(spec)}
        finally:
            with lock:
                active -= 1

    assert judge._run_judges(same_host, serial_runner) == [
        {"judge": "claude:opus:high"},
        {"judge": "claude:sonnet:high"},
    ]
    assert max_active == 1


def test_cmd_collect_runs_distinct_targets_concurrently_in_order(monkeypatch, capsys):
    import threading

    from skill_lab import cli, collect

    barrier = threading.Barrier(2, timeout=5)

    def fake_collect(round_id: str, run_id: str, *, visuals: bool = True) -> dict:
        barrier.wait()
        return {"round": round_id, "run": run_id, "visuals": visuals}

    monkeypatch.setattr(collect, "collect_run", fake_collect)
    args = cli.parser().parse_args(["collect", "r1", "--run", "first", "--run", "second"])
    args.func(args)
    assert json.loads(capsys.readouterr().out) == [
        {"round": "r1", "run": "first", "visuals": True},
        {"round": "r1", "run": "second", "visuals": True},
    ]


def test_cmd_profile_check_runs_campus_once_concurrently_with_hosts(monkeypatch, capsys):
    import threading

    from skill_lab import cli, models, profiles, runs

    barrier = threading.Barrier(3, timeout=5)
    campus_calls = 0

    def fake_campus() -> dict[str, str]:
        nonlocal campus_calls
        campus_calls += 1
        barrier.wait()
        return {"Moodle": "Ready"}

    def fake_login(host: str, *, offline: bool = False) -> tuple[bool, str]:
        barrier.wait()
        return True, f"{host} ok"

    monkeypatch.setattr(runs, "campus_states", fake_campus)
    monkeypatch.setattr(profiles, "host_login", fake_login)
    monkeypatch.setattr(models, "available", lambda host, _home: {f"{host}-m": ("high",)})

    args = cli.parser().parse_args(["profile", "check"])
    args.func(args)
    rows = json.loads(capsys.readouterr().out)
    assert campus_calls == 1
    assert rows == [
        {
            "host": "claude",
            "login": True,
            "detail": "claude ok",
            "models": ["claude-m"],
            "campus": {"Moodle": "Ready"},
        },
        {
            "host": "codex",
            "login": True,
            "detail": "codex ok",
            "models": ["codex-m"],
            "campus": {"Moodle": "Ready"},
        },
    ]


def verdict_text(choice, **changes):
    body = {
        "scores": {
            key: dict.fromkeys(judge.DIMENSIONS, score) for key, score in (("A", 3), ("B", 2))
        },
        "preference": dict.fromkeys(judge.DIMENSIONS, choice),
        "overall": choice,
        "why": "clearer steps",
    }
    return "```json\n" + json.dumps(body | changes) + "\n```"


@pytest.mark.parametrize(
    "changes",
    [
        {"scores": []},
        {"scores": {}},
        {"preference": {"clarity": "X"}},
        {"why": " "},
        {"scores": {k: dict.fromkeys(judge.DIMENSIONS, True) for k in "AB"}},
    ],
)
def test_bad_votes_do_not_count(changes):
    with pytest.raises(LabError):
        judge.parse_verdict(verdict_text("A", **changes))


def test_equal_local_ids_stay_distinct_and_retries_keep_evidence(lab_state, monkeypatch):
    spec = judge.ModelSpec.parse("codex:gpt-6.1-terra:high")
    for name in ("before", "after"):
        author = str(spec) + (":fast" if name == "after" else "")
        run = fake_run(name, "base-1", author, "1", ["study"], ["a.pdf"])
        guides = judge.rubric_references(run)
        guides.mkdir(parents=True)
        (guides / "rubric.md").write_text("test rubric")
    rounds.save(
        "after",
        {
            "budget": {"judge_sessions": 3, "turn_timeout_min": 1},
            "roles": {"author": {"host": spec.host, "model": spec.model, "effort": spec.effort}},
        },
    )
    monkeypatch.setattr(judge.models, "validate", lambda *a, **kw: None)
    monkeypatch.setattr(judge.hosts, "clean_environment", lambda *a, **kw: {})
    monkeypatch.setattr(judge, "assign_ids", lambda key: {"A": "left", "B": "right"})
    replies = iter([("A", spec.model), ("B", spec.model), ("B", "unrequested")])

    def respond(*args, raw, **kwargs):
        choice, model = next(replies)
        raw.write_text(choice)
        return judge.hosts.TurnResult(
            session_id="test", text=verdict_text(choice), model_reported=model
        )

    monkeypatch.setattr(judge.hosts, "run_turn", respond)
    with pytest.raises(LabError, match="itself"):
        judge.judge_pair("after", "base-1", "base-1", judges=[spec])
    for right in (False, True, False):
        outcome = judge.judge_pair("after", "before/base-1", "base-1", judges=[spec])
        assert outcome["authors"] == {"left": str(spec), "right": str(spec) + ":fast"}
        assert outcome["all_prefer_right"] is right
        assert set(outcome["sessions"][0]["verdict"]["scores"]) == {"before/base-1", "base-1"}
    assert len(rounds.judgements_of("after")) == 3
    with pytest.raises(LabError, match="budget"):
        rounds.check_budget("after", "judge_sessions")


def test_budget_serializes_last_slot_across_operations(lab_state):
    from concurrent.futures import ThreadPoolExecutor

    spec = judge.ModelSpec.parse("codex:gpt-6.1-terra:high")
    rounds.save("test", {"budget": {"judge_sessions": 1}})

    def claim(kind):
        attempt = rounds.attempt_directory("test", kind, "same")
        try:
            rounds.reserve_session("test", attempt, spec)
            return True
        except LabError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(claim, ["forecast", "judge"])) == 1
    assert rounds.session_count("test") == 1
    assert not claim("judge")


def test_empty_partial_and_mismatched_comparisons():
    base = {"status": "completed", "scenario": "s", "turns": [{"turn": 1}]}
    assert rounds.comparable(base, base)
    for change in (
        {"turns": []},
        {"start_turn": 1},
        {"scenario": "exam-transfer-fai"},
        {"status": "failed"},
    ):
        assert not rounds.comparable(base, base | change)


def test_packet_includes_only_current_sheets_for_shared_workspaces(lab_state, monkeypatch):
    from tum_mcp.course.app import browser_evidence

    author = "codex:gpt-6.1-terra:high"
    left = fake_run("one", "base-1", author, "1", ["study", "exam"], ["a.pdf"])
    right = fake_run("one", "candidate-1", author, "2", ["exam"], ["a.pdf"])
    for run in (left, right):
        project = paths.round_dir("one") / "runs" / run["id"] / "workspace"
        visuals = project / ".tum-mcp/visuals"
        visuals.mkdir()
        for filename in ("exam", "study", "stale"):
            (visuals / f"{filename}.png").write_bytes(b"fixture")
        (project / "app/exam/exam.json").write_text('{"concepts":["sample"]}')
        (project / "app/exam/sample.json").write_text(
            '{"kind":"figure","image":"figures/sample.png"}'
        )
        figures = project / "app/figures"
        figures.mkdir()
        (figures / "sample.png").write_bytes(b"\x89PNG\r\n\x1a\nfixture")
        (figures / "unrelated.png").write_bytes(b"unrelated")
    monkeypatch.setattr(
        browser_evidence,
        "current_sheets",
        lambda _: {
            "study/unit": {"phone": [".tum-mcp/visuals/study.png"]},
            "exam": {"desktop": [".tum-mcp/visuals/exam.png"]},
        },
    )
    guides = judge.rubric_references(left)
    guides.mkdir(parents=True)
    (guides / "rubric.md").write_text("guide")
    packet = lab_state / "pair"
    judge.build_packet("fixed", left, right, packet)
    prompt, manifest = judge.instructions(packet, "judge.md")
    assert manifest["dimensions"] == list(judge.SHEET_DIMENSIONS)
    assert "content.json" not in prompt
    for letter in ("A", "B"):
        directory = packet / "candidates" / letter
        assert sorted(p.name for p in directory.rglob("*.png")) == ["exam.png", "sample.png"]
        for name in manifest["candidates"][letter]["workspaces"]["exam"]:
            assert (directory / name).is_file()
