import pytest
from skill_lab import LabError, authoring_fixture, exam_fixture, scenarios

from tum_mcp.course.app.build import current_data
from tum_mcp.course.project.models import Binding, Course, Coverage, Resource, Snapshot
from tum_mcp.course.project.store import load_state
from tum_mcp.course.project.sync import sync

SCENARIO = "exam-transfer-fai"


def test_review_stops_before_spending_on_an_impossible_verification_pass(tmp_path):
    import json

    record = tmp_path / ".tum-mcp/loop.json"
    record.parent.mkdir()
    with pytest.raises(LabError, match="Start the local exam review"):
        exam_fixture.check_packet_count(tmp_path, 24)
    for size in (16, 24, 41):
        record.write_text(json.dumps({"rounds": [{"packets": list(range(size))}]}))
        if size <= 24:
            exam_fixture.check_packet_count(tmp_path, 24)
        else:
            with pytest.raises(LabError, match="at least 41 checker launches, limit 24"):
                exam_fixture.check_packet_count(tmp_path, 24)
    review = {"packets": list(range(24)), "answered": list(range(10))}
    record.write_text(json.dumps({"rounds": [review]}))
    exam_fixture.check_packet_count(tmp_path, 24, spent=10)
    with pytest.raises(LabError, match="at least 28 checker launches, limit 24"):
        exam_fixture.check_packet_count(tmp_path, 24, spent=14)


def test_review_broker_counts_retries_before_launching_verification(tmp_path, monkeypatch):
    import json
    import sys
    import time
    from pathlib import Path

    from skill_lab import runs, shim

    monkeypatch.chdir(tmp_path)
    record = tmp_path / ".tum-mcp/loop.json"
    record.parent.mkdir()
    review = {"packets": ["first", "verify"], "answered": ["first"]}
    record.write_text(json.dumps({"rounds": [review]}))
    ledger = tmp_path / "ledger"
    ledger.write_text('{"event":"reserved"}\n' * 2)
    turn = runs.OfflineBrokerTurn(2, ledger, exam_review=True)
    turn.deadline = time.monotonic() + 30
    folder = tmp_path / "broker"
    monkeypatch.setattr(runs, "_broker_command", lambda *_: [sys.executable, "-c", "pass"])
    stop = runs.render_broker(folder, Path(sys.executable), ["checker"], turn=turn)
    try:
        assert shim.brokered(["review", "run-checker", ".", "--packet", "verify"], str(folder)) == 2
        assert "at least 3 checker launches" in turn.failure
        assert len(turn.ledger_events()) == 2
    finally:
        stop.set()
        turn.finish()


@pytest.mark.parametrize("scenario", ["exam-transfer-fai", "exam-transfer-rts"])
def test_exam_trial_only_seeds_the_frozen_local_inputs(lab_state, tmp_path, scenario):
    frozen = lab_state / "exam-transfer/fixtures" / scenario.removeprefix("exam-transfer-")
    authoring_fixture._pdf(tmp_path / "paper.pdf", ("An exam problem",))
    course = Course(
        key="trial",
        title="Trial",
        semester="WS26/27",
        bindings=(Binding(key="local", provider="local", course_id="trial"),),
    )
    source = Snapshot(
        schema_version=2,
        course=course,
        resources=(
            Resource(
                key="paper", binding="local", kind="exam", title="Paper", source_file="paper.pdf"
            ),
        ),
        coverage=(Coverage(binding="local", status="partial", checked_at="2026-12-26T19:00:00Z"),),
    )
    incoming = tmp_path / "snapshot.json"
    incoming.write_text(source.model_dump_json())
    sync(frozen, incoming, course_input=course.title)
    (frozen / ".tum-mcp/update.lock").unlink()
    config = scenarios.load(scenario)
    assert config.offline and config.reply_to("What should I do?") is None
    assert scenarios.delivery_request(config.turns) == {"exam": []}
    hashes = exam_fixture.manifest(scenario)
    workspace = tmp_path / "workspace"
    exam_fixture.seed(workspace, scenario, hashes)
    assert load_state(workspace).course == course
    assert not (workspace / ".tum-mcp/task.json").exists()
    assert not (workspace / "app/exam").exists()
    assert current_data(workspace).startswith(b"export default")
    exam_fixture.verify_inputs(workspace, hashes)
    for name in ("AGENTS.md", ".tum-mcp/course.md", ".tum-mcp/state.json", "app/figures/new.png"):
        target = workspace / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(b"changed")
        with pytest.raises(LabError, match="Frozen exam inputs changed"):
            exam_fixture.verify_inputs(workspace, hashes)
        target.unlink()
        if name in hashes:
            target.write_bytes((frozen / name).read_bytes())
    exam_fixture.verify_inputs(workspace, hashes)
    (frozen / "AGENTS.md").write_text("different")
    with pytest.raises(LabError, match="changed"):
        exam_fixture.seed(tmp_path / "drift", scenario, hashes)


@pytest.mark.parametrize("name", ["app/exam/exam.json", ".tum-mcp/learner/a", "answer-key.txt"])
def test_exam_trial_refuses_unlisted_inputs(lab_state, name):
    extra = lab_state / "exam-transfer/fixtures/fai" / name
    extra.parent.mkdir(parents=True)
    extra.write_text("hidden")
    with pytest.raises(LabError, match="Unexpected"):
        exam_fixture.manifest(SCENARIO)


def test_exam_trial_refuses_symlinks(lab_state):
    frozen = lab_state / "exam-transfer/fixtures/fai"
    frozen.mkdir(parents=True)
    (frozen / "AGENTS.md").symlink_to(lab_state / "key")
    with pytest.raises(LabError, match="Unexpected"):
        exam_fixture.manifest(SCENARIO)


def passed_loop():
    from datetime import UTC, datetime

    from tum_mcp.course.checks.preparation import PreparedScope
    from tum_mcp.course.review.loop import LoopState, RoundLog

    now = datetime.now(UTC)
    return LoopState(
        budget=1,
        batch=PreparedScope(identifier="search", fingerprint="a" * 64),
        scope=("exam/sheet", "exam/pattern/frontier"),
        status="passed",
        rounds=(
            RoundLog(
                round=1, started=now, closed=now, gate=True, packets=("one",), answered=("one",)
            ),
        ),
    ).model_dump(mode="json")


def test_exam_stage_requires_a_pass_for_the_complete_declared_batch(tmp_path):
    import json

    private = tmp_path / ".tum-mcp"
    (private / "batches").mkdir(parents=True)
    (private / "task.json").write_text(
        json.dumps({"phase": "complete", "batch": "search", "review_rounds": 1})
    )
    items = ["exam/sheet", "exam/pattern/frontier"]
    (private / "batches/search.json").write_text(json.dumps({"items": items}))
    path = private / "loop.json"
    good = passed_loop()
    path.write_text(json.dumps(good))
    assert exam_fixture.stage_scope(tmp_path, review=True, reservations=1)["items"] == sorted(items)
    with pytest.raises(LabError):
        exam_fixture.stage_scope(tmp_path, review=True, reservations=0)
    for invalid in (
        {"batch": "search"},
        {"batch": {**good["batch"], "identifier": "another"}},
        {"batch": {"identifier": "search"}},
        {"scope": ["exam/sheet"]},
        {"rounds": good["rounds"] * 2},
        {"rounds": [{**good["rounds"][0], "answered": []}]},
        {"rounds": [{**good["rounds"][0], "answered": ["one", "one"]}]},
        {"rounds": [{**good["rounds"][0], "closed": None}]},
        {"rounds": [{**good["rounds"][0], "gate": False}]},
    ):
        path.write_text(json.dumps({**good, **invalid}))
        with pytest.raises(LabError):
            exam_fixture.stage_scope(tmp_path, review=True, reservations=1)
    path.write_text(json.dumps({**good, "status": "budget_spent"}))
    with pytest.raises(LabError, match="budget_spent"):
        exam_fixture.stage_scope(tmp_path, review=True, reservations=1)


@pytest.mark.parametrize(
    "extra_edit", [None, "lesson", "new_file", "expired", "pending", "noop", "unmeasured"]
)
def test_frozen_exam_runs_two_turns_with_fixed_settings_and_no_campus(
    lab_state, tmp_path, monkeypatch, extra_edit
):
    import json
    import os
    import sys
    from pathlib import Path

    from skill_lab import collect, hosts, ledger, models, paths, profiles, rounds, runs, variants

    frozen = lab_state / "exam-transfer/fixtures/fai"
    (frozen / ".tum-mcp").mkdir(parents=True)
    for name in ("AGENTS.md", ".tum-mcp/course.md", ".tum-mcp/state.json"):
        (frozen / name).write_text("{}")
    (frozen / "app/study").mkdir(parents=True)
    (frozen / "app/study/course.json").write_text("{}")
    # Separate campaigns can share the lab's isolated profiles via a directory link.
    profiles_dir = tmp_path / "isolated-profiles"
    profiles_dir.mkdir()
    (lab_state / "profiles").symlink_to(profiles_dir, target_is_directory=True)
    monkeypatch.setattr(models, "validate", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(profiles, "require_offline_login", lambda: None)
    monkeypatch.setattr(rounds, "resolve_ref", lambda ref: "fixed")
    fake = tmp_path / "codex"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    options = dict(
        scenario=SCENARIO,
        confirm_scenario=None,
        author=scenarios.EXAM_AUTHOR,
        judge=None,
        confirm_judges=None,
        matrix=[],
        reason="regression",
        base_ref=None,
        previous=None,
        budget_runs=2,
        budget_judges=0,
        turn_timeout_min=30,
    )
    rounds.new("exam-test", **options)
    assert "probe judge: none" in ledger.entry("exam-test", "Test")
    variant = paths.round_dir("exam-test") / "variants/base"
    (variant / "repo/src").mkdir(parents=True)
    (variant / "repo/pyproject.toml").write_text("")
    package = variant / "venv/lib/python3.13/site-packages/tum_mcp"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("v=1")
    (variant / "variant.json").write_text(
        json.dumps(
            {
                "spec": {"ref": "fixed", "patches": []},
                "installed_hash": variants.installed_hash(variant),
            }
        )
    )
    turns = []

    def turn(spec, message, *, raw, workspace, timeout, session, permissions, **kwargs):
        assert Path(kwargs["environment"]["HOME"]) == paths.profile_home("codex").resolve()
        assert str(spec) == "codex:gpt-6.3-astra:medium:fast"
        assert timeout == 1800 and session is None
        private = workspace / ".tum-mcp"
        review = bool(turns)
        if not review:
            (private / "batches").mkdir()
            (private / "batches/search.json").write_text(
                json.dumps({"items": ["exam/sheet", "exam/pattern/frontier"]})
            )
        if not review or extra_edit != "noop":
            (private / "task.json").write_text(
                json.dumps(
                    {
                        "phase": "pending" if extra_edit == "pending" else "complete",
                        "batch": "search",
                        "review_rounds": int(review),
                    }
                )
            )
        if review and extra_edit != "noop":
            (private / "loop.json").write_text(json.dumps(passed_loop()))
            (raw.parents[1] / "checker.jsonl").write_text(
                '{"event":"reserved","kind":"review_packet"}\n'
            )
        assert not any(frozen.is_relative_to(path) for path in permissions)
        assert (workspace / "AGENTS.md").exists()
        assert workspace / "app/study" in permissions
        if extra_edit in ("lesson", "new_file"):
            target = "course.json" if extra_edit == "lesson" else "new.json"
            (workspace / "app/study" / target).write_text('{"cards": []}')
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_text("SESSION_EXPIRED" if extra_edit == "expired" else "")
        turns.append(message)
        return hosts.TurnResult(session_id="one", text="Done.", model_reported=spec.model)

    monkeypatch.setattr(hosts, "run_turn", turn)
    monkeypatch.setattr(
        collect,
        "measure_delivery",
        lambda *_: {"exam": {"status": "unmeasured" if extra_edit == "unmeasured" else "complete"}},
    )
    args = dict(
        installer=lambda *_: None,
        python=Path(sys.executable),
        campus_check=lambda: pytest.fail("campus access"),
    )
    with pytest.raises(LabError, match="frozen exam scenario"):
        runs.execute("exam-test", "base", scenario_id=scenarios.FAI_JOURNEY, **args)
    (frozen / "AGENTS.md").write_text("changed")
    with pytest.raises(LabError, match="frozen inputs"):
        runs.execute("exam-test", "base", until=1, **args)
    (frozen / "AGENTS.md").write_text("{}")
    with pytest.raises(LabError, match="until 1"):
        runs.execute("exam-test", "base", **args)
    record = runs.execute("exam-test", "base", until=1, **args)
    if extra_edit in ("expired", "pending", "unmeasured"):
        assert record["status"] == (
            "campus-session-expired" if extra_edit == "expired" else "failed"
        )
        with pytest.raises(LabError, match="unchanged first-turn draft"):
            runs.execute("exam-test", "base", checkpoint="base-1@1", **args)
        assert len(turns) == 1
        assert not list(paths.round_dir("exam-test").glob("claimed-*-review"))
        return
    if extra_edit in ("lesson", "new_file"):
        assert record["status"] == "failed"
        assert "Frozen exam inputs changed" in record["error"]
        assert (frozen / "app/study/course.json").read_text() == "{}"
        return
    assert record["status"] == "completed" and record["speed_tier"] == "fast"
    with pytest.raises(LabError, match="already claimed"):
        runs.execute("exam-test", "base", until=1, **args)
    assert record["checker_limit"] == 3
    with pytest.raises(LabError, match="unchanged first-turn draft"):
        runs.execute("exam-test", "base", checkpoint="base-1@0", **args)
    original_restore = runs.restore

    def stale_restore(history, number, workspace, **kwargs):
        original_restore(history, number, workspace, **kwargs)
        (workspace / ".tum-mcp/task.json").write_text('{"phase":"pending"}')

    with monkeypatch.context() as patch:
        patch.setattr(runs, "restore", stale_restore)
        with pytest.raises(LabError, match="Finish the declared exam task"):
            runs.execute("exam-test", "base", checkpoint="base-1@1", **args)
    assert not list(paths.round_dir("exam-test").glob("claimed-*-review"))
    assert not (paths.round_dir("exam-test") / "runs/base-2").exists()
    reviewed = runs.execute("exam-test", "base", checkpoint="base-1@1", **args)
    if extra_edit == "noop":
        assert reviewed["status"] == "failed" and "exam_evidence" not in reviewed
        return
    assert reviewed["status"] == "completed" and reviewed["checker_limit"] == 24
    assert reviewed["exam_evidence"]["stage"] == "review"
    assert turns == [item.say for item in scenarios.load(SCENARIO).turns]

    def offline_storage(downloads, *, offline):
        assert offline
        return runs.storage_environment(downloads, offline=offline)

    monkeypatch.setattr(collect, "storage_environment", offline_storage)
    monkeypatch.setattr(collect, "measure_delivery", lambda *_: {})
    monkeypatch.setattr(collect, "study", lambda *_: (None, ""))
    assert collect.collect_run("exam-test", "base-1", visuals=False)["status"] == "completed"
