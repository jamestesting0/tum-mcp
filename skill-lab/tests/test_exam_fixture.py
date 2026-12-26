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


def test_exam_trial_only_seeds_the_frozen_local_inputs(lab_state, tmp_path):
    frozen = lab_state / "exam-transfer/fixtures/fai"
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
    config = scenarios.load(SCENARIO)
    assert config.offline and config.reply_to("What should I do?") is None
    assert scenarios.delivery_request(config.turns) == {"exam": []}
    hashes = exam_fixture.manifest(SCENARIO)
    workspace = tmp_path / "workspace"
    exam_fixture.seed(workspace, SCENARIO, hashes)
    assert load_state(workspace).course == course
    assert not (workspace / ".tum-mcp/task.json").exists()
    assert not (workspace / "app/exam").exists()
    assert current_data(workspace).startswith(b"export default")
    (frozen / "AGENTS.md").write_text("different")
    with pytest.raises(LabError, match="changed"):
        exam_fixture.seed(tmp_path / "drift", SCENARIO, hashes)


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


@pytest.mark.parametrize("extra_edit", [None, "lesson", "new_file"])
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
        assert str(spec) == "codex:gpt-6.3-astra:medium:fast"
        assert timeout == 1800 and session is None
        (workspace / ".tum-mcp/task.json").write_text(json.dumps({"phase": "complete"}))
        assert not any(frozen.is_relative_to(path) for path in permissions)
        assert (workspace / "AGENTS.md").exists()
        assert workspace / "app/study" in permissions
        if extra_edit:
            target = "course.json" if extra_edit == "lesson" else "new.json"
            (workspace / "app/study" / target).write_text('{"cards": []}')
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_text("")
        turns.append(message)
        return hosts.TurnResult(session_id="one", text="Done.", model_reported=spec.model)

    monkeypatch.setattr(hosts, "run_turn", turn)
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
    if extra_edit:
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
    reviewed = runs.execute("exam-test", "base", checkpoint="base-1@1", **args)
    assert reviewed["status"] == "completed" and reviewed["checker_limit"] == 24
    assert turns == [item.say for item in scenarios.load(SCENARIO).turns]

    def offline_storage(downloads, *, offline):
        assert offline
        return runs.storage_environment(downloads, offline=offline)

    monkeypatch.setattr(collect, "storage_environment", offline_storage)
    monkeypatch.setattr(collect, "measure_delivery", lambda *_: {})
    monkeypatch.setattr(collect, "study", lambda *_: (None, ""))
    assert collect.collect_run("exam-test", "base-1", visuals=False)["status"] == "completed"
