"""Preflight for prepared review. The author's mapping is evidence for a fresh reader."""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field, JsonValue

from tum_mcp.course.app.browser_evidence import browser_choice, browser_identity, read_receipt
from tum_mcp.course.app.build import read_content
from tum_mcp.course.app.visuals import DEFAULT_WIDTHS, interaction_routes, shell_workspace
from tum_mcp.course.checks.plans import (
    gate_status,
    gated,
    need_problems,
    plan_problems,
)
from tum_mcp.course.content.exercise_data import read_exercises
from tum_mcp.course.content.exercises import Exercise, ExerciseContent, ExerciseSet
from tum_mcp.course.content.store import present
from tum_mcp.course.content.study import Block, Question, StudyContent, Unit
from tum_mcp.course.ledger.coverage import (
    CoverageLedger,
    Item,
    Outcome,
    SourceCoverage,
    read_ledger,
)
from tum_mcp.course.ledger.preparation import (
    ExerciseDemand,
    Preparation,
    StudyDemand,
    read_preparation,
    scope_problems,
    scope_summary,
)
from tum_mcp.course.project.models import Digest, Key
from tum_mcp.course.project.schedule import read_schedule
from tum_mcp.course.project.store import load_state
from tum_mcp.course.review.items import digest
from tum_mcp.course.review.models import INVARIANT_FLAGS
from tum_mcp.settings import Frozen

if TYPE_CHECKING:
    from tum_mcp.course.review.loop import Context


class PreparedScope(Frozen):
    identifier: Key
    fingerprint: Digest


class Readiness(Frozen):
    identifier: str
    scope: PreparedScope | None = None
    mode: Literal["through_date", "selected_sources"] | None = None
    cutoff: str | None = None
    request: dict[str, JsonValue] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    problems: tuple[str, ...] = ()
    dispositions: tuple[dict[str, JsonValue], ...] = ()
    items: dict[str, list[dict[str, JsonValue]]] = Field(default_factory=dict)
    fingerprints: dict[str, str] = Field(default_factory=dict)
    provisional_plans: tuple[str, ...] = ()
    provisional_sources: tuple[Key, ...] = ()
    unresolved_sources: tuple[Key, ...] = ()
    partial_providers: tuple[Key, ...] = ()
    cutoff_verified: bool | None = None
    walkthrough_evidence: Literal["source_mapped"] | None = None
    preparations: tuple[dict[str, JsonValue], ...] = ()
    workspace_problems: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    pending_check: tuple[str, str] | None = Field(default=None, exclude=True)
    browser_commands: dict[str, str] = Field(default_factory=dict, exclude=True)

    @property
    def ready(self) -> bool:
        return bool(self.items) and not self.problems

    def report(self) -> dict[str, JsonValue]:
        actions: dict[str, JsonValue] = {}
        for workspace, issues in self.workspace_problems.items():
            first = issues[0] if issues else None
            owner = first.partition(":")[0] if first else ""
            command = None
            count = len(issues)
            if first:
                if first in self.browser_commands:
                    command = self.browser_commands[first]
                elif owner in self.items:
                    command = f"tum-mcp study lint . --item {owner} --json"
                elif workspace == "lecture":
                    command = "tum-mcp lecture inspect ."
                else:
                    kind = {"study": "preparation", "exercises": "exercises", "exam": "exam"}
                    command = f"tum-mcp study schema {kind.get(workspace, 'batch')}"
            elif self.pending_check is not None:
                first, command = self.pending_check
                count = 1
            actions[workspace] = {
                "status": "pending" if first else "prepared",
                "prerequisite": first,
                "command": command,
                "problems": count,
            }
        return self.model_dump(mode="json", exclude={"fingerprints"}) | {
            "ready": self.ready,
            "workspace_actions": actions,
            "next_action": (
                "The checks passed; continue to the requested next stage."
                if self.ready
                else "Continue authoring and repairing the first unresolved requirement: "
                + (self.problems[0] if self.problems else "No requested items are mapped yet.")
            ),
        }


def _study_problem(
    demand: StudyDemand,
    content: StudyContent | None,
    ledger: CoverageLedger,
    *,
    units: dict[str, Unit] | None = None,
    sources: dict[str, SourceCoverage] | None = None,
    outcomes: dict[str, dict[str, Outcome]] | None = None,
    unit_blocks: dict[str, dict[str | None, Block]] | None = None,
    unit_questions: dict[str, dict[str, Question]] | None = None,
) -> str | None:
    target = demand.target
    if not target or not content:
        return "missing Study teaching and practice mapping."
    unit = (
        units.get(target.unit)
        if units is not None
        else next((u for u in content.units if u.key == target.unit), None)
    )
    source = (
        sources.get(demand.source)
        if sources is not None
        else next((entry for entry in ledger.sources if entry.source == demand.source), None)
    )
    if outcomes is not None:
        outcome = outcomes.get(demand.source, {}).get(demand.outcome)
    else:
        outcome = (
            next((o for o in source.outcomes if o.key == demand.outcome), None) if source else None
        )
    if unit is None or outcome is None or unit.key not in outcome.units:
        return "teaching unit is missing or does not link this source outcome."
    if unit_blocks is not None:
        blocks = unit_blocks.get(unit.key)
        if blocks is None:
            blocks = {block.key: block for block in unit.blocks}
            unit_blocks[unit.key] = blocks
    else:
        blocks = {block.key: block for block in unit.blocks}
    if set(target.blocks) - blocks.keys() or not any(
        demand.source in blocks[key].sources for key in target.blocks
    ):
        return "the mapped core teaching blocks or their source are missing."
    if unit_questions is not None:
        questions = unit_questions.get(unit.key)
        if questions is None:
            questions = {q.key: q for q in unit.questions}
            unit_questions[unit.key] = questions
        question = questions.get(target.question)
    else:
        question = next((q for q in unit.questions if q.key == target.question), None)
    levels = {"recall": 0, "apply": 1, "reason": 2}
    if (
        question is None
        or question.objective != target.objective
        or demand.source not in question.sources
        or levels[question.level] < levels[demand.level]
    ):
        return "the mapped practice must address this objective, source and action level."
    return None


def _exercise_problem(
    demand: ExerciseDemand,
    content: ExerciseContent | None,
    ledger: CoverageLedger,
    *,
    sets: dict[str, ExerciseSet] | None = None,
    exercises: dict[tuple[str, str], Exercise] | None = None,
    sources: dict[str, SourceCoverage] | None = None,
    items_by_source: dict[str, dict[str, Item]] | None = None,
) -> str | None:
    target = demand.target
    if not target or not content:
        return "missing original exercise statement, guide and answer mapping."
    group = (
        sets.get(target.set)
        if sets is not None
        else next((g for g in content.sets if g.key == target.set), None)
    )
    if exercises is not None:
        exercise = exercises.get((target.set, target.exercise))
    else:
        exercise = (
            next((item for item in group.exercises if item.key == target.exercise), None)
            if group
            else None
        )
    source = (
        sources.get(demand.source)
        if sources is not None
        else next((entry for entry in ledger.sources if entry.source == demand.source), None)
    )
    if items_by_source is not None:
        item = items_by_source.get(demand.source, {}).get(demand.label)
    else:
        item = (
            next((entry for entry in source.items if entry.label == demand.label), None)
            if source
            else None
        )
    if (
        group is None
        or group.sheet != demand.source
        or exercise is None
        or exercise.kind != "original"
        or item is None
        or item.exercise != exercise.key
        or (item.part and item.part != target.part)
        or not any(ref.key == demand.source for ref in exercise.sources)
    ):
        return "the mapping must point to the original problem on this source sheet."
    if demand.part != target.part:
        return "the authored part must keep the original part label."
    step = next((step for step in exercise.steps if step.key == target.step), None)
    if step is None or step.part != target.part:
        return "the guide step does not belong to this part."
    if target.part is None:
        if exercise.parts or demand.part is not None or len(exercise.solution.answers) != 1:
            return "map each original part separately."
        if target.statement not in {block.key for block in exercise.statement}:
            return "the statement block is missing."
        answer = exercise.solution.answers[0]
    else:
        if demand.part is None or exercise.part_blocks.get(target.part) != target.statement:
            return "the original part or its statement block is missing."
        answer = exercise.solution.answers[exercise.parts.index(target.part)]
    if isinstance(target.answer_block, int):
        if target.answer_block >= len(answer.blocks):
            return "the mapped answer block is missing."
    elif target.answer_block not in {block.key for block in answer.blocks}:
        return "the mapped answer block is missing."
    return None


def _draft_items(
    scope: Preparation,
    ledger: CoverageLedger,
    study: StudyContent | None,
    exercises: ExerciseContent | None,
) -> tuple[dict[str, list[dict[str, JsonValue]]], dict[str, list[str]]]:
    units: dict[str, Unit] = {}
    for unit in study.units if study else ():
        units.setdefault(unit.key, unit)
    sets: dict[str, ExerciseSet] = {}
    exercises_by_key: dict[tuple[str, str], Exercise] = {}
    for group in exercises.sets if exercises else ():
        sets.setdefault(group.key, group)
        for ex in group.exercises:
            exercises_by_key.setdefault((group.key, ex.key), ex)
    sources: dict[str, SourceCoverage] = {}
    outcomes: dict[str, dict[str, Outcome]] = {}
    items_by_source: dict[str, dict[str, Item]] = {}
    for entry in ledger.sources:
        if entry.source not in sources:
            sources[entry.source] = entry
            out_map: dict[str, Outcome] = {}
            for o in entry.outcomes:
                out_map.setdefault(o.key, o)
            outcomes[entry.source] = out_map
            item_map: dict[str, Item] = {}
            for i in entry.items:
                item_map.setdefault(i.label, i)
            items_by_source[entry.source] = item_map
    unit_blocks: dict[str, dict[str | None, Block]] = {}
    unit_questions: dict[str, dict[str, Question]] = {}
    demands_by_exercise: dict[tuple[str, str], set[str | None]] = defaultdict(set)

    items: dict[str, list[dict[str, JsonValue]]] = defaultdict(list)
    problems: dict[str, list[str]] = {workspace: [] for workspace in scope.workspaces}
    for demand in scope.demands:
        match demand:
            case StudyDemand(target=target):
                problem = _study_problem(
                    demand,
                    study,
                    ledger,
                    units=units,
                    sources=sources,
                    outcomes=outcomes,
                    unit_blocks=unit_blocks,
                    unit_questions=unit_questions,
                )
                key = f"study/{target.unit}" if target else ""
            case ExerciseDemand(target=target):
                if target:
                    demands_by_exercise[(target.set, target.exercise)].add(target.part)
                problem = _exercise_problem(
                    demand,
                    exercises,
                    ledger,
                    sets=sets,
                    exercises=exercises_by_key,
                    sources=sources,
                    items_by_source=items_by_source,
                )
                key = f"exercises/{target.set}/{target.exercise}" if target else ""
                if problem and demand.blocked_reason:
                    owner = f"{key}/{demand.id}" if key else f"{demand.source}/{demand.id}"
                    problems["exercises"].append(f"{owner}: blocked: {demand.blocked_reason}")
        if problem:
            problems.setdefault(demand.kind, []).append(f"{demand.source}/{demand.id}: {problem}")
        elif key:
            items[key].append(demand.model_dump(mode="json"))
    for group in exercises.sets if exercises else ():
        for exercise in group.exercises:
            key = f"exercises/{group.key}/{exercise.key}"
            if key not in items:
                continue
            mapped = demands_by_exercise.get((group.key, exercise.key), set())
            if missing := set(exercise.parts) - mapped:
                problems["exercises"].append(
                    f"{key}: missing original part mappings {', '.join(sorted(missing))}."
                )
    return dict(items), problems


@dataclass(frozen=True, slots=True)
class BrowserProblem:
    message: str
    workspaces: frozenset[str]
    command: str


def browser_owner(workspace: str) -> str:
    return "lecture" if workspace == "lectures" else workspace


def _browser_problems(
    root: Path,
    routes: list[str],
    visuals: set[str],
    context: "Context | None" = None,
) -> list[BrowserProblem]:
    route_owners = {route: shell_workspace(route) for route in routes}
    visual_owners = {item: item.partition("/")[0] for item in visuals}
    shell_owners = set(route_owners.values())
    owners = frozenset(browser_owner(owner) for owner in shell_owners | set(visual_owners.values()))
    visuals_command = "tum-mcp study visuals ."
    interact_command = f"{visuals_command} --interact"
    lecture_args = "".join(
        f" --lecture {route.split('/')[1]}"
        for route in routes
        if route.startswith("#lectures/") and route.count("/") == 1
    )

    def command_for(command: str, owner: str) -> str:
        return command + lecture_args if browser_owner(owner) == "lecture" else command

    receipt = context.browser_receipt() if context is not None else read_receipt(root)
    stale_or_missing = receipt is None
    if not stale_or_missing:
        if context is not None:
            if not context._browser_id_loaded:
                context._browser_id = browser_identity(root, browser_choice())
                context._browser_id_loaded = True
            identity = context._browser_id
        else:
            identity = browser_identity(root, browser_choice())
        stale_or_missing = receipt is None or receipt.identity != identity
    if stale_or_missing:
        status = "missing" if receipt is None else "stale"
        return [
            BrowserProblem(
                f"{owner}: browser evidence is {status}.",
                frozenset({owner}),
                command_for(interact_command, owner),
            )
            for owner in sorted(owners)
        ]
    required = {
        **{
            f"visual/{width}/{item}": (owner, command_for(visuals_command, owner))
            for width in DEFAULT_WIDTHS
            for item, owner in visual_owners.items()
        },
        **{
            f"interact/{width}/{route}": (owner, command_for(interact_command, owner))
            for width in DEFAULT_WIDTHS
            for route, owner in route_owners.items()
        },
        **{
            f"shell/{width}/{theme}/{owner}": (owner, command_for(interact_command, owner))
            for width in DEFAULT_WIDTHS
            for theme in ("light", "dark")
            for owner in shell_owners
        },
    }
    problems = []
    for key, (owner, command) in sorted(required.items()):
        if not receipt.evidence(root, key):
            status = "failed" if receipt.states.get(key) is False else "missing"
            problems.append(
                BrowserProblem(
                    f"{key}: browser evidence is {status}.",
                    frozenset({browser_owner(owner)}),
                    command,
                )
            )
    return problems


def record_browser_problems(
    browser: list[BrowserProblem],
    problems: list[str],
    workspace_problems: dict[str, list[str]],
) -> dict[str, str]:
    commands: dict[str, str] = {}
    for issue in browser:
        if issue.message not in problems:
            problems.append(issue.message)
        commands[issue.message] = issue.command
        for workspace in issue.workspaces:
            workspace_problems[workspace].append(issue.message)
    return commands


def assess(root: Path, identifier: str, context: "Context | None" = None) -> Readiness:
    """Read the prepared request, map its evidence and check the current build."""
    from tum_mcp.course.review.loop import load

    root = root.expanduser().resolve()
    scope = read_preparation(root, identifier)
    if scope is None:
        return Readiness(identifier=identifier, problems=("Record the preparation scope first.",))
    scope_fp = scope.fingerprint()
    state = context.get_state() if context is not None else load_state(root)
    ledger = context.get_ledger() if context is not None else read_ledger(root)
    schedule = read_schedule(root, state) if scope.cutoff else None
    problems = scope_problems(scope, state, ledger, schedule)
    kwargs = {
        "identifier": identifier,
        "scope": PreparedScope(identifier=identifier, fingerprint=scope_fp),
        "mode": scope.mode,
        "cutoff": scope.cutoff.isoformat() if scope.cutoff else None,
        "dispositions": tuple(entry.model_dump(mode="json") for entry in scope.inventory),
        "walkthrough_evidence": scope.walkthrough_evidence,
        **scope_summary(scope, state, problems),
    }
    if ledger is None:
        return Readiness(
            **kwargs,
            problems=tuple(problems),
            workspace_problems={workspace: tuple(problems) for workspace in scope.workspaces},
        )
    study = (
        context.get_content()
        if context is not None
        else (read_content(root) if present(root, "study") else None)
    )
    exercises = context.get_exercises() if context is not None else read_exercises(root)
    items, workspace_problems = _draft_items(scope, ledger, study, exercises)
    scope_blocked = tuple(problems)
    problems.extend(problem for issues in workspace_problems.values() for problem in issues)
    mapped_start = len(problems)
    if scope_blocked or all(workspace_problems.values()):
        return Readiness(
            **kwargs,
            items=items,
            problems=tuple(problems),
            workspace_problems={
                workspace: (*scope_blocked, *issues)
                for workspace, issues in workspace_problems.items()
            },
        )

    feasible = {key for key in items if not workspace_problems[key.partition("/")[0]]}
    context = context or load(
        root,
        answer_scope=tuple(feasible),
        include_course_map=False,
        include_media=False,
        state=state,
        content=study,
        exercises=exercises,
        ledger=ledger,
    )
    outcomes = {outcome.key for entry in ledger.sources for outcome in entry.outcomes}
    verified = {result["item"]: result for result in context.answer_keys}
    provisional = []
    read_coverage = context.coverage_reader()
    for key, demands in items.items():
        if key not in feasible:
            continue
        for demand in demands:
            if reason := demand.get("blocked_reason"):
                problems.append(f"{key}/{demand['id']}: blocked: {reason}")
        plan = context.plan(key)
        status = (
            gate_status(plan, coverage_reader_for_command=read_coverage) if plan else "unchecked"
        )
        if not gated(key):
            # An exercise's part map is checked by code alone.
            if plan is None or plan.item != key:
                problems.append(f"{key}: write the exercise's part map as its plan.")
            else:
                needs_check = (
                    need_problems(
                        root, plan, context.items[key].value, targets=context.need_targets()
                    )
                    if any(part.needs for part in plan.parts)
                    else []
                )
                problems.extend(
                    f"{key}: {problem}"
                    for problem in (
                        *plan_problems(plan, context.items[key].value, outcomes),
                        *needs_check,
                    )
                )
        elif plan is None or plan.item != key or status == "unchecked":
            problems.append(f"{key}: check the teaching plan with review plans --item {key}.")
        elif status == "changed":
            problems.append(f"{key}: source coverage changed or plan edited. Check it again.")
        elif status == "rejected":
            reasons = "; ".join(plan.gate.reasons) if plan.gate else ""
            problems.append(f"{key}: repair the rejected teaching plan. {reasons}")
        else:
            if plan.preparation and (plan.preparation != identifier or plan.gate is None):
                problems.append(f"{key}: source coverage changed; check the plan against it again.")
            problems.extend(
                f"{key}: {problem}"
                for problem in plan_problems(plan, context.items[key].value, outcomes)
            )
            if status == "provisional":
                provisional.append(key)
        problems.extend(
            f"{key}: {flag['detail']}"
            for flag in context.flags_by_item.get(key, [])
            if flag["flag"] in INVARIANT_FLAGS
        )
        result = verified.get(key, {})
        for demand in demands:
            for kind in ("values", "walkthroughs"):
                if demand[kind] and (
                    result.get("status") != "passed"
                    or not set(demand[kind]) <= set(result.get(f"matched_{kind}", ()))
                ):
                    problems.append(f"{key}/{demand['id']}: missing or failed answer-key {kind}.")
    stale = {
        "study": context.stale_units(),
        "exercises": context.stale_exercises(),
    }
    problems.extend(
        f"{key}: cited source bytes or revisions changed."
        for key in items
        if key in feasible and key.rsplit("/", 1)[-1] in stale[key.split("/", 1)[0]]
    )
    for problem in problems[mapped_start:]:
        head = problem.partition(":")[0]
        owner_key = (
            head
            if head in items
            else (
                head.rsplit("/", 1)[0]
                if "/" in head and head.rsplit("/", 1)[0] in items
                else next(
                    (key for key in items if problem.startswith((f"{key}:", f"{key}/"))), None
                )
            )
        )
        if owner_key is not None:
            workspace_problems[owner_key.partition("/")[0]].append(problem)
    pending_check = None
    browser_commands: dict[str, str] = {}
    if not context.built_matches_data():
        problem = "The built app does not match current content. Run study build."
        problems.append(problem)
        pending_check = (problem, "tum-mcp study build . --local-only")
    else:
        feasible = {key for key in feasible if not workspace_problems[key.partition("/")[0]]}
        if feasible:
            routes = interaction_routes(study, exercises)
            browser = _browser_problems(
                root,
                [route for key, route in routes.items() if key in feasible],
                feasible & context.visuals.keys(),
                context,
            )
            browser_commands = record_browser_problems(browser, problems, workspace_problems)

    sources = {entry.source: entry.sha256 for entry in scope.inventory}
    fingerprints = {
        key: digest(
            {
                "scope": scope_fp,
                "demands": demands,
                "sources": {demand["source"]: sources[demand["source"]] for demand in demands},
            }
        )
        for key, demands in items.items()
    }
    return Readiness(
        **kwargs,
        items=items,
        fingerprints=fingerprints,
        problems=tuple(problems),
        provisional_plans=tuple(provisional),
        pending_check=pending_check,
        browser_commands=browser_commands,
        workspace_problems={
            workspace: tuple(dict.fromkeys(issues))
            for workspace, issues in workspace_problems.items()
        },
    )
