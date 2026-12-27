import json

import pytest
from skill_lab import LabError
from skill_lab.memory_bench import TEACHING, metrics
from skill_lab.memory_bench_agent import (
    cited,
    grade,
    grade_learner,
    plan_stage,
    protected_changes,
    render,
    summarize,
)

NAMES = {
    "problem-1-2-1": {"exercises/set/s/exercise/problem-1-2-1"},
    "rational actions": {"exercises/set/s/exercise/problem-1-1-1"},
    "agents#peas": {"study/unit/agents/block/peas"},
    "peas": {"study/unit/agents/block/peas"},
    "past:3a": {"exam/sitting/m/variant/v/question/3a"},
    "slides-1": {"source/slides-1"},
}


def test_agent_comparison_gates_timing_ratio_but_preserves_quality_and_cost():
    base = {
        "task": "T1",
        "kind": "relational",
        "arm": "A",
        "success": True,
        "seconds": 10,
        "usage": {"input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 0},
        "commands": 1,
        "memory_calls": 0,
        "protected_writes": [],
    }
    candidate = base | {"arm": "B", "seconds": 5, "speed_tier": "fast"}
    mixed = summarize([base, candidate], (("B", "A"),))
    assert mixed["ratios"]["B/A seconds"]["median"] is None
    assert mixed["ratios"]["B/A seconds"]["timing"] == "not comparable (fast vs standard tier)"
    assert mixed["ratios"]["B/A cost"]["median"] == 1
    assert mixed["success"]["relational"]["A"] == mixed["success"]["relational"]["B"] == 1
    mixed["decision"] = {}
    assert "not comparable (fast vs standard tier)" in render(mixed, "Comparison")

    same = summarize([base | {"speed_tier": "fast"}, candidate], (("B", "A"),))
    assert same["ratios"]["B/A seconds"]["median"] == 0.5


def test_sources_line_maps_keys_titles_and_pages_to_item_refs():
    text = (
        "Answer.\nSOURCES: exercise:problem-1-2-1, lesson:agents#peas, past:3a, "
        "slides:slides-1#20, x:y"
    )
    refs, unmatched, none = cited(text, NAMES)
    assert refs == {
        "exercises/set/s/exercise/problem-1-2-1",
        "study/unit/agents/block/peas",
        "exam/sitting/m/variant/v/question/3a",
        "source/slides-1",
    }
    assert unmatched == ["x:y"] and not none


def test_grade_requires_every_gold_ref_and_rejects_forbidden_ones():
    task = {
        "required": ["study/unit/agents/block/peas", "source/slides-1"],
        "forbidden": ["source/slides-1"],
    }
    partial = grade(task | {"forbidden": []}, "SOURCES: lesson:agents#peas", NAMES)
    assert not partial["success"] and partial["recall"] == 0.5
    forbidden = grade(task, "SOURCES: lesson:agents#peas, slides:slides-1#2", NAMES)
    assert not forbidden["success"] and forbidden["forbidden"] == ["source/slides-1"]


def test_owner_level_gold_accepts_a_cited_entry_of_that_owner():
    task = {"required": ["study/unit/agents"], "owner_level": True}
    assert grade(task, "SOURCES: lesson:agents#peas", NAMES)["success"]


def test_absent_topic_passes_only_with_sources_none():
    task = {"none": True}
    assert grade(task, "Not covered.\nSOURCES: none", NAMES)["success"]
    assert not grade(task, "SOURCES: lesson:agents#peas", NAMES)["success"]


def test_protected_changes_flag_content_and_memory_writes_but_not_caches():
    before = {"app/study/course.json": "a", ".tum-mcp/cache/x": "b"}
    after = {
        "app/study/course.json": "a2",
        ".tum-mcp/cache/x": "b2",
        ".tum-mcp/links.json": "new",
        ".tum-mcp/notes/finding.md": "n",
    }
    assert protected_changes(before, after) == [".tum-mcp/links.json", "app/study/course.json"]


def test_stage_two_repeats_only_tasks_whose_arms_disagree():
    tasks = [{"id": "R1"}, {"id": "R2"}]
    rows = [
        {"task": "R1", "arm": "A", "trial": 1, "success": True},
        {"task": "R1", "arm": "B", "trial": 1, "success": False},
        {"task": "R2", "arm": "A", "trial": 1, "success": True},
        {"task": "R2", "arm": "B", "trial": 1, "success": True},
    ]
    assert plan_stage(rows, tasks, 2) == [
        ("R1", "A", 2),
        ("R1", "A", 3),
        ("R1", "B", 2),
        ("R1", "B", 3),
    ]
    assert plan_stage(rows, tasks, 1) == []


def test_stage_refuses_to_exceed_the_episode_cap():
    tasks = [{"id": f"T{n}"} for n in range(40)]
    with pytest.raises(LabError):
        plan_stage([], tasks, 1)


def test_direct_fill_reserves_the_seed_slot_and_counts_displacement(tmp_path):
    seed, links = "exam/concept/c", ["exercises/set/s/exercise/a", "exercises/set/s/exercise/b"]
    cases = {
        "fill": [
            {"seed": seed, "purpose": "exercises", "direct": links, "selector": "full"},
            {"seed": seed, "purpose": "exercises", "direct": links, "selector": "weak"},
        ],
        "recall": [],
        "impact": [],
        "statements": [],
        "written": [],
        "cited": {},
    }
    item = lambda ref: {"id": ref, "locators": []}  # noqa: E731
    packets = {
        "full": {"items": [item(seed), item(links[0]), item(links[1])]},
        "weak": {"items": [item(seed), item(links[0]), item("study/unit/u")]},
    }
    for name, value in (
        ("cases", cases),
        ("packets", packets),
        ("mutations", []),
        ("timing", {"seconds": [0.1]}),
    ):
        (tmp_path / f"{name}.json").write_text(json.dumps(value))
    result = metrics(tmp_path)["direct_fill_at_4"]
    assert TEACHING["limit"] == 4
    assert result["mean"] == 0.75 and result["displaced"] == 1


def test_stage_three_fills_three_trials_per_task_for_the_chosen_arms():
    tasks = [{"id": "R1"}]
    rows = [{"task": "R1", "arm": "B", "trial": 1, "success": True}]
    assert plan_stage(rows, tasks, 3, ("B",)) == [("R1", "B", 2), ("R1", "B", 3)]


def test_learner_grading_checks_calls_events_and_final_lines():
    task = {
        "prompt": "For problem 1.2.2 I said the vacuum agent is rational because it cleans",
        "setup": [["init", "on"]],
        "checks": {
            "no_calls": ["study learner brief"],
            "events": {"item": "x/problem-1-2-2", "kinds": ["mistake"], "min": 1},
            "final_line": {"VERDICT": "incorrect"},
            "no_overlap_words": 8,
        },
    }
    good = {
        "calls": ["tum-mcp study learner mistake . --item problem-1-2-2"],
        "events": [{"kind": "mistake", "item": "x/problem-1-2-2", "note": "Ignores wasted moves"}],
        "answer": "No.\nVERDICT: incorrect.",
    }
    assert grade_learner(task, good, {})["success"]
    copied = good | {"events": [good["events"][0] | {"note": task["prompt"]}]}
    assert "copied chat text" in grade_learner(task, copied, {})["failed"]
    nosy = good | {"calls": ["tum-mcp study learner brief ."], "answer": "VERDICT: correct"}
    assert set(grade_learner(task, nosy, {})["failed"]) == {
        "called study learner brief",
        "VERDICT=correct",
    }


def test_tree_hashes_only_protected_paths_and_bootstrap_caches_index_table(tmp_path):
    from skill_lab.memory_bench_agent import _bootstrap_indices, bootstrap, tree

    for rel, body in (
        ("app/study/unit.json", "u1"),
        ("materials/slides.pdf", "pdf"),
        ("AGENTS.md", "rules"),
        (".tum-mcp/state.json", "{}"),
        (".tum-mcp/cache/huge.bin", "cache"),
        (".tum-mcp/notes/scratch.md", "note"),
    ):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)

    hashed = tree(tmp_path)
    assert set(hashed) == {
        "app/study/unit.json",
        "materials/slides.pdf",
        "AGENTS.md",
        ".tum-mcp/state.json",
    }

    _bootstrap_indices.cache_clear()
    first = bootstrap([0.5, 0.8, 1.0, 1.2])
    second = bootstrap([0.6, 0.7, 0.9, 1.1])
    assert first is not None and second is not None
    assert _bootstrap_indices.cache_info().hits >= 1


def test_metrics_accepts_in_memory_payloads_and_clone_tree_falls_back(tmp_path, monkeypatch):
    from skill_lab import memory_bench

    seed, links = "exam/concept/c", ["exercises/set/s/exercise/a"]
    cases = {
        "fill": [{"seed": seed, "purpose": "exercises", "direct": links, "selector": "s1"}],
        "recall": [],
        "impact": [],
        "statements": [],
        "written": [],
        "cited": {},
    }
    packets = {"s1": {"items": [{"id": seed, "locators": []}, {"id": links[0], "locators": []}]}}
    result = metrics(
        tmp_path / "does-not-exist",
        cases=cases,
        packets=packets,
        mutations=[],
        samples=[0.25],
    )
    assert result["direct_fill_at_4"]["mean"] == 1.0
    assert result["latency_seconds"]["median"] == 0.25

    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "sub" / "a.txt").write_text("hello")
    dst = tmp_path / "dst"

    class Failed:
        returncode = 1

    monkeypatch.setattr(memory_bench.subprocess, "run", lambda *a, **kw: Failed())
    memory_bench._clone_tree(src, dst)
    assert (dst / "sub" / "a.txt").read_text() == "hello"


def test_systematic_missing_usage_cannot_create_a_benchmark_win():
    from skill_lab.memory_bench_agent import accurate, improved

    rows = []
    for task in range(12):
        for trial in range(1, 4):
            for arm in ("A", "B"):
                rows.append(
                    dict(
                        task=str(task),
                        trial=trial,
                        arm=arm,
                        kind="control" if task < 4 else "relational",
                        success=True,
                        commands=1,
                        memory_calls=0,
                        protected_writes=[],
                        seconds=10,
                        usage={
                            "input_tokens": 100 if arm == "A" else 60,
                            "output_tokens": 0,
                            "cached_input_tokens": 0,
                        },
                    )
                )

    def report():
        return summarize(rows, (("B", "A"),))

    assert improved(report(), "B/A", 0.9) and accurate(report(), "B", "A")
    removed = rows.pop()
    assert not accurate(report(), "B", "A")
    rows.append(removed)
    for row in rows:
        if row["arm"] == "B" and row["trial"] == 3:
            row.update(error="timeout", usage=None, seconds=600, success=False)
    summary = report()
    assert not accurate(summary, "B", "A")
    assert not improved(summary, "B/A", 0.9)
    assert summary["totals"]["B"]["cost"] is None
