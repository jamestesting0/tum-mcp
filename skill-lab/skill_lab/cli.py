"""Command line for the skill lab: `uv run skill-lab/lab.py <command>`."""

import argparse
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from skill_lab import LabError, models, paths, rounds
from skill_lab.models import ModelSpec


def show(value: object) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def cmd_profile(args: argparse.Namespace) -> None:
    from skill_lab import profiles, runs

    selected = [args.host] if args.host else list(models.HOSTS)
    if args.action == "create":
        for host in selected:
            print(f"{host}: log in once with\n  {profiles.create(host)}")
        return
    with ThreadPoolExecutor(max_workers=len(selected) + 1) as pool:
        campus_future = pool.submit(runs.campus_states)
        host_futures = [pool.submit(profiles.check, host, campus={}) for host in selected]
        campus = campus_future.result()
        rows = [{**future.result(), "campus": dict(campus)} for future in host_futures]
    show(rows)


def cmd_models(args: argparse.Namespace) -> None:
    show(models.available(args.host, paths.profile_home(args.host)))


def cmd_round(args: argparse.Namespace) -> None:
    if args.action == "status":
        show({"round": rounds.load(args.round), "runs": rounds.status_rows(args.round)})
        return
    if not args.scenario or not args.author or not args.reason:
        raise LabError("round new needs --scenario, --author and --reason.")
    if args.fresh == bool(args.previous):
        raise LabError("Choose exactly one of --fresh or --from.")
    show(
        rounds.new(
            args.round,
            scenario=args.scenario,
            confirm_scenario=args.confirm_scenario,
            author=args.author,
            judge=args.judge,
            confirm_judges=args.confirm_judge,
            matrix=args.matrix or [],
            reason=args.reason,
            base_ref=args.base,
            previous=args.previous,
            baselines=args.baseline,
            budget_runs=args.budget_runs,
            budget_judges=args.budget_judges,
            turn_timeout_min=args.turn_timeout_min,
        )
    )


def cmd_baseline(args: argparse.Namespace) -> None:
    show(rounds.set_baselines(args.round, args.runs)["baselines"])


def cmd_variant(args: argparse.Namespace) -> None:
    from skill_lab import variants

    base = rounds.base_of(rounds.load(args.round))
    directory = variants.create(args.round, args.name, base, args.patch)
    show(
        {"variant": args.name, "path": str(directory), "touched": variants.touched_paths(directory)}
    )


def cmd_calibrate(args: argparse.Namespace) -> None:
    from skill_lab import calibrate

    round_id, _, run_id = args.run.partition("/")
    run_dir = paths.round_dir(round_id) / "runs" / run_id
    planted_path = run_dir / "planted.json"
    if not planted_path.is_file():
        raise LabError(f"{args.run} planted no defects; start it with --plant.")
    planted = json.loads(planted_path.read_text(encoding="utf-8"))
    print(json.dumps(calibrate.recall(run_dir / "workspace", planted), indent=2))


def cmd_run(args: argparse.Namespace) -> None:
    from skill_lab import runs, scenarios

    config = rounds.load(args.round)
    selected = args.scenario or config["confirm_scenario" if args.confirm else "scenario"]
    if selected in scenarios.FAI_SCENARIOS and (
        args.repeat != 1 or args.author or args.all_authors
    ):
        raise LabError("Scored authoring does not allow repeats or alternate authors.")

    if args.all_authors and args.author:
        raise LabError("Choose --author or --all-authors.")
    if args.all_authors:
        authors = [
            ModelSpec.from_dict(item) for item in (config["roles"]["author"], *config["matrix"])
        ]
    else:
        authors = [ModelSpec.parse(args.author) if args.author else None]
    for author in filter(None, authors):
        models.validate(author, role="author", profile_home=paths.profile_home(author.host))

    def run_author(author: ModelSpec | None) -> list[dict]:
        records = []
        for _ in range(args.repeat):
            record = runs.execute(
                args.round,
                args.variant,
                author=author,
                scenario_id=args.scenario,
                checkpoint=args.from_checkpoint,
                confirm=args.confirm,
                plant=args.plant,
                accept_drift=args.accept_code_drift,
                until=args.until,
            )
            records.append({key: record.get(key) for key in ("id", "status", "minutes", "error")})
        return records

    # Each author runs on its own host, so the authors' runs go side by side.
    with ThreadPoolExecutor(max_workers=len(authors)) as pool:
        show([record for records in pool.map(run_author, authors) for record in records])


def cmd_collect(args: argparse.Namespace) -> None:
    from skill_lab import collect

    targets = args.run or [run["id"] for run in rounds.runs_of(args.round)]
    if len(targets) > 1 and len(set(targets)) == len(targets):
        with ThreadPoolExecutor(max_workers=min(len(targets), 4)) as pool:
            results = list(
                pool.map(
                    lambda run: collect.collect_run(args.round, run, visuals=not args.no_visuals),
                    targets,
                )
            )
    else:
        results = [
            collect.collect_run(args.round, run, visuals=not args.no_visuals) for run in targets
        ]
    show(results)


def cmd_judge(args: argparse.Namespace) -> None:
    from skill_lab import judge

    rounds.check_budget(args.round, "judge")
    pairs = [pair.split(":", 1) for pair in args.pairs or []]
    if args.confirm and not pairs:
        pairs = [["base", "composed"]]
    if not pairs:
        pairs = judge.default_pairs(args.round)
    specs = [ModelSpec.parse(text) for text in args.judge] if args.judge else None
    show(
        [
            judge.judge_pair(args.round, left, right, confirm=args.confirm, judges=specs)
            for left, right in pairs
        ]
    )


def cmd_review(args: argparse.Namespace) -> None:
    from skill_lab import judge

    rounds.check_budget(args.round, "judge")
    specs = [ModelSpec.parse(text) for text in args.judge] if args.judge else None
    show([judge.review_run(args.round, run, judges=specs) for run in args.run])


def cmd_forecast(args: argparse.Namespace) -> None:
    from skill_lab import forecast

    if args.run is None:
        show(forecast.references(forecast.load_gold(), args.fold))
        return
    spec = ModelSpec.parse(args.tagger) if args.tagger else None
    show(forecast.tag_run(args.round, args.run, args.fold, spec))


def cmd_human(args: argparse.Namespace) -> None:
    from skill_lab import human

    text = args.note or (args.file.read_text(encoding="utf-8") if args.file else "")
    if text:
        human.add_note(args.round, args.run, text)
    show(human.summary(args.round, args.run))


def cmd_ledger(args: argparse.Namespace) -> None:
    from skill_lab import ledger

    print(ledger.add(args.round, args.decision))


def cmd_clean(args: argparse.Namespace) -> None:
    root = paths.rounds()
    found = (
        sorted(
            (path for path in root.iterdir() if (path / "round.yaml").is_file()),
            key=lambda path: (path / "round.yaml").stat().st_mtime,
        )
        if root.is_dir()
        else []
    )
    removed = [path.name for path in found[: max(0, len(found) - args.keep)]]
    for name in removed:
        shutil.rmtree(root / name)
        shutil.rmtree(paths.workspaces() / name, ignore_errors=True)
    show({"removed": removed, "kept": [path.name for path in found if path.name not in removed]})


def cmd_memory_bench(args: argparse.Namespace) -> None:
    from skill_lab import memory_bench

    match args.action:
        case "freeze":
            show(memory_bench.freeze(Path(args.target), args.corpus))
        case "run":
            show(memory_bench.run(args.corpus, args.label))
        case "compare":
            show(memory_bench.compare(args.corpus, args.base, args.label))
        case "agent":
            from skill_lab import memory_bench_agent

            show(
                memory_bench_agent.run_stage(
                    args.corpus,
                    args.label,
                    args.stage,
                    arms=tuple(args.arms),
                    tasks_file=args.tasks,
                    author=args.model,
                    trials=args.trials,
                )
            )
        case "agent-compare":
            from skill_lab import memory_bench_agent

            show(memory_bench_agent.compare(args.corpus, args.base, args.label))
        case "agent-report":
            from skill_lab import memory_bench_agent

            show(memory_bench_agent.report(args.corpus, args.label))
        case unreachable:
            raise LabError(f"Unknown memory-bench action {unreachable}.")


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="lab", description="Skill lab (dev-only).")
    sub = top.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "forecast", help="Score a run's prediction exam against a held-out real exam."
    )
    p.add_argument("round")
    p.add_argument("--run", help="omit to print only the gold references (no agent)")
    p.add_argument("--fold", required=True, help="gold fold, for example a")
    p.add_argument("--tagger", help="host:model:effort (default: the round's judge)")
    p.set_defaults(func=cmd_forecast)

    p = sub.add_parser("profile", help="Create or check the isolated host profiles.")
    p.add_argument("action", choices=("create", "check"))
    p.add_argument("--host", choices=models.HOSTS)
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("models", help="List the models and efforts a host profile can use.")
    p.add_argument("--host", choices=models.HOSTS, required=True)
    p.set_defaults(func=cmd_models)

    p = sub.add_parser("round", help="Create a round or show its status.")
    p.add_argument("action", choices=("new", "status"))
    p.add_argument("round")
    p.add_argument("--fresh", action="store_true")
    p.add_argument("--from", dest="previous")
    p.add_argument("--base", help="Git ref or WORKTREE for --fresh (default HEAD).")
    p.add_argument("--scenario")
    p.add_argument("--confirm-scenario")
    p.add_argument("--author", help="host:model:effort[:fast]")
    p.add_argument("--judge", help="host:model:effort[:fast] for probe judging")
    p.add_argument("--confirm-judge", action="append", help="repeatable host:model:effort[:fast]")
    p.add_argument("--matrix", action="append", help="extra author host:model:effort[:fast]")
    p.add_argument(
        "--baseline",
        action="append",
        help="ROUND/RUN to judge candidates against (default with --from: its newest per author)",
    )
    p.add_argument("--reason")
    p.add_argument("--budget-runs", type=int, default=10)
    p.add_argument("--budget-judges", type=int, default=6)
    p.add_argument("--turn-timeout-min", type=int, default=45)
    p.set_defaults(func=cmd_round)

    p = sub.add_parser(
        "baseline", help="Set the earlier runs a round's candidates are judged against."
    )
    p.add_argument("round")
    p.add_argument("runs", nargs="+", help="ROUND/RUN, one per author")
    p.set_defaults(func=cmd_baseline)

    p = sub.add_parser("variant", help="Create a variant from the round base plus a patch.")
    p.add_argument("round")
    p.add_argument("name")
    p.add_argument("--patch", type=Path)
    p.set_defaults(func=cmd_variant)

    p = sub.add_parser("run", help="Run the scenario as a simulated student.")
    p.add_argument("round")
    p.add_argument("--variant", required=True)
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--author", help="override host:model:effort[:fast] (new comparison group)")
    p.add_argument(
        "--all-authors",
        action="store_true",
        help="run the round's author and every --matrix author at once, one per host",
    )
    p.add_argument("--scenario")
    p.add_argument("--from", dest="from_checkpoint", help="RUN@TURN or ROUND/RUN@TURN")
    p.add_argument(
        "--accept-code-drift",
        metavar="REASON",
        help="resume a checkpoint whose code changed, when later turns never rebuild its content",
    )
    p.add_argument(
        "--until", type=int, metavar="TURN", help="stop after this turn (one stage of a scenario)"
    )
    p.add_argument("--confirm", action="store_true")
    p.add_argument(
        "--plant",
        action="store_true",
        help="plant known defects into the restored course before the first turn (calibration)",
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("calibrate", help="How many planted defects a run's review found.")
    p.add_argument("run", help="ROUND/RUN of a run started with --plant")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("collect", help="Compute workflow metrics for runs.")
    p.add_argument("round")
    p.add_argument("--run", action="append")
    p.add_argument("--no-visuals", action="store_true")
    p.set_defaults(func=cmd_collect)

    p = sub.add_parser("judge", help="Blind-judge pairs of runs.")
    p.add_argument("round")
    p.add_argument("--pairs", nargs="*")
    p.add_argument("--confirm", action="store_true")
    p.add_argument("--judge", action="append", help="override judge host:model:effort[:fast]")
    p.set_defaults(func=cmd_judge)

    p = sub.add_parser("review", help="Blind agent review of single runs (other host's judge).")
    p.add_argument("round")
    p.add_argument("--run", action="append", required=True)
    p.add_argument("--judge", action="append", help="override reviewer host:model:effort[:fast]")
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("human", help="Record your review of a run; collects in-app comments.")
    p.add_argument("round")
    p.add_argument("--run", required=True)
    p.add_argument("--note", help="A note about the run, in your words.")
    p.add_argument("--file", type=Path, help="A file with your notes.")
    p.set_defaults(func=cmd_human)

    p = sub.add_parser("ledger", help="Append a sanitized round entry to skill-lab/ledger.md.")
    p.add_argument("action", choices=("add",))
    p.add_argument("round")
    p.add_argument("--decision", type=Path, required=True)
    p.set_defaults(func=cmd_ledger)

    p = sub.add_parser(
        "memory-bench", help="Deterministic Course Memory benchmark on frozen courses."
    )
    p.add_argument(
        "action",
        choices=("freeze", "run", "compare", "agent", "agent-report", "agent-compare"),
    )
    p.add_argument("corpus", help="corpus name under .omo/skill-lab/benchmarks/course-memory")
    p.add_argument("--target", help="freeze: the course folder to copy")
    p.add_argument("--label", default="baseline", help="run: result label; compare: candidate")
    p.add_argument("--base", default="baseline", help="compare: the stored baseline label")
    p.add_argument("--stage", type=int, choices=(1, 2, 3), default=1, help="agent: trial stage")
    p.add_argument("--arms", choices=("B", "L", "O"), default="B", help="agent: arms")
    p.add_argument("--tasks", default="agent-tasks.json", help="agent: task file in the corpus")
    p.add_argument("--model", default=models.DEFAULT_AUTHORS["codex"], help="agent: model spec")
    p.add_argument("--trials", type=int, default=3, help="agent: stage 3 trials per task")
    p.set_defaults(func=cmd_memory_bench)

    p = sub.add_parser("clean", help="Delete old rounds' local state.")
    p.add_argument("--keep", type=int, default=3)
    p.set_defaults(func=cmd_clean)
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        args.func(args)
    except LabError as error:
        print(f"lab: {error}", file=sys.stderr)
        return 1
    return 0
