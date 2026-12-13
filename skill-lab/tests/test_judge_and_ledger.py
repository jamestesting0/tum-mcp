import json

import pytest
from skill_lab import LabError, judge, ledger, paths, rounds


def test_blind_ids_are_stable_and_hide_variant_names():
    first = judge.assign_ids("r1|base-1|inv-1|0")
    assert first == judge.assign_ids("r1|base-1|inv-1|0")
    assert set(first) == {"A", "B"} and set(first.values()) == {"left", "right"}


def test_verdict_parsing_and_unblinding():
    text = (
        "Reasoning...\n```json\n"
        '{"scores": {"A": {"clarity": 3}, "B": {"clarity": 2}},'
        ' "preference": {"clarity": "A"}, "overall": "A", "why": "clearer steps"}\n```'
    )
    verdict = judge.parse_verdict(text)
    named = judge.unblind(verdict, {"A": "right", "B": "left"}, {"left": "base", "right": "inv"})
    assert named["overall"] == "inv"
    assert named["preference"] == {"clarity": "inv"}
    assert named["scores"]["base"] == {"clarity": 2}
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
