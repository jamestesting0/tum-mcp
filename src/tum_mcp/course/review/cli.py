"""`tum-mcp review`: the review loop for every workspace, driven by the review-course skill."""

import json
import os
from pathlib import Path
from typing import Annotated, Literal

import typer

from tum_mcp.errors import CampusError, Code

DEFAULT_ROUNDS = 1

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)


def _echo(value: object) -> None:
    typer.echo(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def _refuse_codex_fresh(provenance: str) -> None:
    """A Codex session cannot start an empty agent: its spawned agents replay the author's
    conversation, so only run-checker gives a fresh verdict there."""
    if provenance == "fresh" and (
        os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID")
    ):
        raise CampusError(
            Code.INVALID_RESPONSE,
            "In a Codex session an answer recorded by hand is not fresh: Codex spawned agents "
            "replay this conversation. Use `tum-mcp review run-checker PROJECT --host codex`, "
            "or record with --provenance same.",
        )


@app.command()
def start(
    project: Path,
    rounds: Annotated[int, typer.Option(min=1, max=20, help="Round budget.")] = DEFAULT_ROUNDS,
    workspace: Annotated[
        list[str] | None,
        typer.Option(help="Only study, exercises, exam, lectures or course; repeatable."),
    ] = None,
    preparation: Annotated[
        str | None, typer.Option(help="Review a ready preparation scope ID.")
    ] = None,
    batch: Annotated[
        str | None, typer.Option(help="Review one complete multi-workspace batch.")
    ] = None,
    ad_hoc: Annotated[
        bool, typer.Option(help="Explicitly review part of a declared batch.")
    ] = False,
) -> None:
    """Fix the scope and the round budget for a new review loop."""
    from tum_mcp.course.review import loop

    state = loop.start(
        project,
        rounds,
        tuple(workspace or ()),
        preparation=preparation,
        batch=batch,
        ad_hoc=ad_hoc,
    )
    _echo({"items": len(state.scope), "budget": state.budget, "next": "tum-mcp review next"})


@app.command(name="next")
def next_command(project: Path) -> None:
    """Open the next round and write its checker packets."""
    from tum_mcp.course.review import loop

    _echo(loop.next_round(project))


@app.command()
def verify(project: Path) -> None:
    """Write a fresh verification pass, up to two in the current round."""
    from tum_mcp.course.review import loop

    _echo(loop.verify_round(project))


@app.command()
def record(
    project: Path,
    file: Annotated[Path, typer.Option(help="A checker's answers for one packet, as JSON.")],
    provenance: Annotated[
        Literal["fresh", "same", "provisional"],
        typer.Option(help="fresh: a checker that did not write the content."),
    ] = "same",
) -> None:
    """Validate and save a checker's answers."""
    from tum_mcp.course.review import loop

    _refuse_codex_fresh(provenance)
    try:
        answers = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise CampusError(Code.INVALID_RESPONSE, "The answers file is not readable JSON.") from None
    _echo(loop.record(project, answers, provenance))


@app.command()
def fix(
    project: Path,
    item: Annotated[str, typer.Option(help="Item key.")],
    finding: Annotated[list[str], typer.Option(help="Finding id; repeat for several.")],
    block: Annotated[
        str | None, typer.Option(help="The block you changed, when not the quoted one.")
    ] = None,
) -> None:
    """Mark a finding fixed; refused while its passage is unchanged."""
    from tum_mcp.course.review import loop

    updated = loop.fix_many(project, item, tuple(finding), block)
    _echo([entry.model_dump(mode="json") for entry in updated])


@app.command()
def findings(
    project: Path,
    item: Annotated[str | None, typer.Option(help="Limit to one item.")] = None,
    status: Annotated[Literal["open", "all"], typer.Option()] = "open",
    json_output: Annotated[bool, typer.Option("--json", help="Show complete records.")] = False,
) -> None:
    """List findings by item and block."""
    from tum_mcp.course.review import loop

    context = loop.load(
        project,
        include_flags=False,
        include_media=False,
        run_answers=False,
        include_course_map=(item in {None, "course"}),
    )
    keys = [loop.resolve_item(context.items, item)] if item else sorted(context.items)
    rows = sorted(
        (
            {"item": key, **finding.model_dump(mode="json")}
            for key in keys
            for finding in context.record(key).findings
            if status == "all" or finding.status in loop.LIVE
        ),
        key=lambda row: (row["item"], row["block"], row["id"]),
    )
    if json_output:
        _echo(rows)
        return
    for row in rows:
        why = " ".join(row["why"].split())[:100]
        fix_text = " ".join(row["fix"].split())[:100]
        typer.echo(
            f"{row['item']} | {row['id']} | {row['check']} | {row['block']} | "
            f"{row['status']} | {why} | {fix_text}"
        )


@app.command()
def reject(
    project: Path,
    item: Annotated[str, typer.Option()],
    finding: Annotated[str, typer.Option()],
    reason: Annotated[str, typer.Option(help="Why the content is right as written.")],
) -> None:
    """Reject a finding with the reason the content is right; checkers see it next round."""
    from tum_mcp.course.review import loop

    _echo(loop.change(project, item, finding, "rejected", reason=reason).model_dump(mode="json"))


@app.command()
def keep(
    project: Path,
    item: Annotated[str, typer.Option()],
    finding: Annotated[str, typer.Option()],
    reason: Annotated[str, typer.Option(help="Why the content cannot fix it.")],
) -> None:
    """Keep a score-2 finding the content cannot fix, with the reason."""
    from tum_mcp.course.review import loop

    _echo(loop.change(project, item, finding, "kept", reason=reason).model_dump(mode="json"))


@app.command()
def resolve(
    project: Path,
    item: Annotated[str, typer.Option()],
    check: Annotated[str, typer.Option()],
    verdict: Annotated[Literal["pass", "fail"], typer.Option()],
    reason: Annotated[str, typer.Option()],
) -> None:
    """Record the user's decision on an uncertain check."""
    from tum_mcp.course.review import loop

    loop.resolve(project, item, check, verdict, reason)
    _echo({"item": item, "check": check, "verdict": verdict})


@app.command(name="close-round")
def close_round(
    project: Path,
    incomplete: Annotated[bool, typer.Option(help="Close even with unanswered packets.")] = False,
) -> None:
    """Compute the gate, save the scorecard and end the round."""
    from tum_mcp.course.review import loop

    _echo(loop.close_round(project, incomplete=incomplete))


@app.command(name="repair-scope")
def repair_scope(project: Path, reason: Annotated[str, typer.Option()]) -> None:
    """Include complete split-out repair items without another review round or carried scores."""
    from tum_mcp.course.review.repair_scope import repair_scope as adopt

    _echo(adopt(project, reason))


@app.command()
def extend(project: Path, rounds: Annotated[int, typer.Option(min=1, max=10)] = 1) -> None:
    """Add rounds after the user agrees to go on."""
    from tum_mcp.course.review import loop

    _echo(loop.extend(project, rounds).model_dump(mode="json"))


@app.command()
def status(project: Path) -> None:
    """Where the loop stands and the one next action."""
    from tum_mcp.course.review import loop

    _echo(loop.status(project))


@app.command()
def scorecard(project: Path) -> None:
    """The current scorecard."""
    from tum_mcp.course.review import loop

    root = project.expanduser().resolve()
    state = loop.read_state(root)
    if state is None:
        raise CampusError(Code.ACTION_REQUIRED, "No review loop yet: tum-mcp review start.")
    context = loop.load(
        root,
        answer_scope=state.scope,
        include_course_map="course" in state.scope,
        include_media=True,
    )
    _echo(loop.scorecard(context, state))


@app.command()
def checklist(
    profile: Annotated[
        Literal[
            "study-unit",
            "exercise",
            "exam-pattern",
            "exam-sheet",
            "exam-mock-question",
            "lecture-entry",
            "course",
        ],
        typer.Option(help="The kind of item you are writing or checking."),
    ],
) -> None:
    """The checks for one kind of item, each with a pass and a fail example."""
    from importlib.resources import files

    from tum_mcp.course.review import registry

    exemplars = files("tum_mcp") / "bundled/exemplars"
    # A gate-passing item of this kind to copy the shape from: read it before writing.
    shown = {
        "study-unit": {
            "content": str(exemplars / "study.json"),
            "plan": str(exemplars / "plans/study/bfs.json"),
            "answer_key": str(exemplars / "checks/study/bfs.py"),
        },
        "exercise": {"content": str(exemplars / "exercises.json")},
        "exam-pattern": {"content": str(exemplars / "exam-pattern.json")},
        "lecture-entry": {"content": str(exemplars / "lecture-note.json")},
    }
    _echo(
        {
            "profile": profile,
            **({"exemplar": shown[profile]} if profile in shown else {}),
            "checks": [check.brief() for check in registry.judged(profile)],
            "decided_by_code": [
                {"check": check.id, "flag": check.decided_by}
                for check in registry.for_profile(profile)
                if check.decided_by
            ],
        }
    )


@app.command()
def plans(
    project: Path,
    item: Annotated[
        list[str] | None, typer.Option(help="Exact plan item to read. Repeat for a batch.")
    ] = None,
    batch: Annotated[str | None, typer.Option(help="Check plans for this batch key.")] = None,
) -> None:
    """Read a batch of plans or all plans awaiting a fresh checker."""
    from tum_mcp.course.checks.plans import plan_packet

    _echo(plan_packet(project.expanduser().resolve(), tuple(item or ()), batch=batch))


@app.command(name="plan-record")
def plan_record(
    project: Path,
    file: Annotated[Path, typer.Option(help="The checker's answer: {items: [...]}.")],
    provenance: Annotated[
        Literal["fresh", "same"],
        typer.Option(help="fresh: a checker that did not write the plans; same stays provisional."),
    ] = "same",
) -> None:
    """Record the plan gate's verdicts against each plan as it was read."""
    from tum_mcp.course.checks.plans import record_gate

    _refuse_codex_fresh(provenance)
    answer = json.loads(file.read_bytes())
    _echo(
        record_gate(
            project.expanduser().resolve(),
            answer.get("items", []),
            provenance,
            batch=answer.get("batch"),
        )
    )


@app.command(name="run-checker")
def run_checker(
    project: Path,
    packet: Annotated[str | None, typer.Option(help="Packet id from review next.")] = None,
    plans: Annotated[
        bool, typer.Option("--plans", help="Check the plans waiting for the gate.")
    ] = False,
    host: Annotated[Literal["claude", "codex"], typer.Option()] = "claude",
    command: Annotated[
        str | None, typer.Option(help="A checker command template; {prompt} is replaced.")
    ] = None,
    batch: Annotated[str | None, typer.Option(help="Check plans for this batch key.")] = None,
) -> None:
    """Check a packet, or the waiting plans, in a separate headless session, recorded fresh."""
    from tum_mcp.course.review.runner import run

    if plans == (packet is not None):
        raise CampusError(Code.ACTION_REQUIRED, "Name one packet with --packet, or use --plans.")
    if batch is not None and not plans:
        raise CampusError(Code.ACTION_REQUIRED, "--batch requires --plans.")
    _echo(run(project, packet, host, command, plans=plans, batch=batch))
