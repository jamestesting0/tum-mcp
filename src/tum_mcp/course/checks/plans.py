"""Structured plans, written before an item and checked by one fresh reader before writing.

A plan lives at `.tum-mcp/plans/<item>.json`. Code checks its links (outcomes in the ledger,
block keys in the written item, parts of the exercise) and the defaults each concept kind
brings; the plan gate records a fresh checker's verdict against the plan's fingerprint.
"""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import ConfigDict, Field, JsonValue, TypeAdapter, ValidationError, model_validator

from tum_mcp.course.content.study import (
    MAX_WALK_STEPS,
    Edge,
    Label,
    Text,
)
from tum_mcp.course.project.models import Digest, Key
from tum_mcp.course.project.store import Write, apply, confined, private_name, read_bytes
from tum_mcp.errors import CampusError, Code
from tum_mcp.settings import Frozen

if TYPE_CHECKING:
    from tum_mcp.course.checks.preparation import Readiness
    from tum_mcp.course.content.study import StudyContent

type CoverageReader = Callable[[str, tuple[str, ...] | None], tuple["Readiness", tuple[str, ...]]]

ConceptKind = Literal[
    "definition", "fact", "rule", "procedure", "algorithm", "model", "comparison", "cases"
]
STEPPED = "a walkthrough, a stepped diagram, a derivation walkthrough or a code walkthrough"
# A model is a system of parts and the flows between them; it is understood from a picture.
PICTURES = {"figure", "diagram", "uml", "tree"}


# Only these kinds require an example or skip; a selected example can teach any kind.
WORKED_KINDS = {"procedure", "algorithm", "model"}


class ExampleInput(Frozen):
    block: Key | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Teaching block key. Required when several pictures fit.",
    )


class GraphInput(ExampleInput):
    """A graph the source draws as the input a process runs on."""

    kind: Literal["graph"]
    edges: Annotated[int, Field(strict=True, ge=1)]
    directed: bool
    links: tuple[Edge, ...] = Field(default=(), exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def consistent(self) -> "GraphInput":
        if self.links and (
            len(self.links) != self.edges or any(e.directed != self.directed for e in self.links)
        ):
            raise ValueError("List every planned edge with the declared direction.")
        return self


class GridInput(ExampleInput):
    """Boards or grids the source draws as the input a process runs on."""

    kind: Literal["grid"]
    grids: Annotated[int, Field(strict=True, ge=1, le=3)]


class Example(Frozen):
    """The worked example a concept is taught on, chosen from the lecture's demonstrations."""

    origin: Literal["source", "constructed"]
    source: Key | None = Field(default=None, exclude_if=lambda value: value is None)
    pages: Annotated[str, Field(min_length=1, max_length=40)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    shows: Text = Field(
        description="The example's inputs and conventions, the object to show, and the decisive "
        "working or test that makes its teaching point. Include what other chosen examples "
        "cannot show."
    )
    endpoint: Text = Field(
        description="The full endpoint and the result or comparison it teaches. A justified "
        "inconclusive endpoint is valid; a useful continuation beyond the lecture is allowed."
    )
    block: Key
    states: Annotated[int, Field(strict=True, ge=1)] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Number of operation-level states in this run: the initial state and the "
        "state after each distinct operation the cited pages show or imply between frames. "
        "Count operations, not slide frames. One atomic operation touching several items "
        "counts once only when the source treats it that way; separate operations stay separate. "
        "Prefer `script`; give `states` alone only when a script is impractical.",
    )
    script: tuple[Annotated[str, Field(min_length=1, max_length=200)], ...] = Field(
        default=(),
        exclude_if=lambda value: not value,
        description="One short line per operation-level state, in order, each citing its page: "
        "the initial state, then the state after each distinct operation the cited pages show "
        "or imply. Its length is the state count.",
    )
    marks: tuple[Literal["cutoff", "discarded"], ...] = Field(
        default=(),
        exclude_if=lambda value: not value,
        description="Outcome states the source shows in this run: `cutoff` for an item stopped "
        "at a limit, `discarded` for one rejected or pruned. The walkthrough marks each one.",
    )
    input: Annotated[GraphInput | GridInput, Field(discriminator="kind")] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="The graph or grid the source draws as the process's input when the "
        "walkthrough draws something derived from it, such as the map behind a search tree. "
        "The unit must draw it too. A structure the walkthrough draws in place needs no input.",
    )
    phases: tuple[Label, ...] = Field(
        default=(),
        exclude_if=lambda value: not value,
        description="The source's phase names, used as walkthrough subgoal groups.",
    )
    why: Text | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="For a constructed example: why a lecture example does not fit this lesson.",
    )

    @model_validator(mode="after")
    def located(self) -> "Example":
        if self.origin == "source" and not (self.source and self.pages):
            raise ValueError("A lecture example names its source and pages.")
        if self.origin == "constructed" and not self.why:
            raise ValueError("A constructed example says why a lecture example does not fit.")
        if self.state_count and self.state_count > MAX_WALK_STEPS:
            raise ValueError(
                f"{self.block} needs {self.state_count} states. The limit is {MAX_WALK_STEPS}. "
                "Report the representation limit and preserve the entire run."
            )
        if self.script and self.states is not None and self.states != len(self.script):
            raise ValueError(
                f"`states` is {self.states} but `script` has {len(self.script)} lines; "
                "give the script alone."
            )
        return self

    @property
    def state_count(self) -> int | None:
        return len(self.script) if self.script else self.states


class Concept(Frozen):
    name: Label
    kind: ConceptKind
    # The worked case that shows the idea: an example, an instance, a counterexample.
    instance: Text = Field(
        description="A concrete case with its input, result or classification, and why it "
        "demonstrates the concept. A scenario or a question without its result is incomplete."
    )
    outcomes: tuple[Key, ...] = ()
    blocks: tuple[Key, ...] = ()
    # Why the kind's default representation does not fit this concept.
    skip: Text | None = None
    example: Example | None = Field(default=None, exclude_if=lambda value: value is None)


class Need(Frozen):
    """An idea a part's method uses, and the Study passage that teaches it."""

    idea: Text
    unit: Key | None = Field(default=None, exclude_if=lambda value: value is None)
    block: Key | None = Field(default=None, exclude_if=lambda value: value is None)
    reason: Text | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Why no Study passage teaches it: an earlier course, or the statement "
        "itself gives it.",
    )


class Part(Frozen):
    """One original part of an exercise: its checked answer and the method that reaches it."""

    part: Annotated[str, Field(min_length=1, max_length=20)]
    answer: Text
    method: Text
    official: Text | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Where the official solution (a solution sheet, tutorial slides or a "
        "worked answer) gives this part's answer, such as 'tutorial slides p. 26'. Write "
        "'none' when it does not answer this part; omit it when the course has no official "
        "solution.",
    )
    needs: tuple[Need, ...] = Field(
        default=(),
        max_length=12,
        exclude_if=lambda value: not value,
        description="The ideas the method uses. Each links the unit and block that teach it "
        "once Study exists, or gives the reason none does. The exercise's prerequisites list "
        "the same links.",
    )


class PracticeCase(Frozen):
    question: Key
    contrast: Text = Field(
        description="Name the worked case and the unworked input or decision the student "
        "must solve. Routine application can use new values; do not claim that cosmetic "
        "renaming alone establishes deeper transfer."
    )
    answer: Text = Field(description="The new case's result and shortest valid reasoning.")


class GateEntry(Frozen):
    check: int
    kind: Literal["reason", "advice"]
    text: Text
    state: Literal["open", "resolved", "escalated"] = "open"


class GateUpdates(Frozen):
    resolved: tuple[str | int, ...] = ()
    evidence: dict[str, str] = Field(default_factory=dict)


class PlanVerdict(GateUpdates):
    # Existing plan-record callers can copy packet rows and add their verdict.
    model_config = ConfigDict(extra="ignore")

    item: str
    fingerprint: str
    coverage_fingerprint: str | None = None
    verdict: Literal["pass", "fail"]
    reasons: tuple[Text, ...] = ()
    advice: tuple[Text, ...] = ()


class Approval(Frozen):
    fingerprint: str
    verdict: Literal["pass", "fail"]
    reasons: tuple[Text, ...] = ()
    # Improvements a checker suggests without failing the plan.
    advice: tuple[Text, ...] = Field(default=(), exclude_if=lambda value: not value)
    provenance: Literal["fresh", "same"]
    coverage_fingerprint: Digest | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # The batches whose requests the approval read; a batch declared later, such as one that
    # groups earlier batches for a combined review, does not reopen it.
    batches: tuple[Key, ...] | None = Field(default=None, exclude_if=lambda value: value is None)
    history: tuple[GateEntry, ...] = Field(default=(), exclude_if=lambda value: not value)
    concepts: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    checks: int = Field(default=0, exclude_if=lambda value: not value)


class WorkedDecision(Frozen):
    source: Key
    demand: Key
    decision: Key
    block: Key
    run: Literal["primary", "variant"] = "primary"
    step: Annotated[int, Field(ge=1)] | None = None
    value_path: Text | None = None


class TaskSurface(Frozen):
    """What the student must see on a particular attempt or in its direct solution."""

    task: Literal["item", "example", "drill", "question", "past"]
    key: str | None = None
    stage: Literal["attempt", "solution"] = "attempt"
    source: Text
    decision: Text
    required: Literal[
        "diagram",
        "figure",
        "grid",
        "table",
        "code",
        "files",
        "tree",
        "uml",
        "plot",
        "formula",
        "derivation",
        "walkthrough",
        "choice",
        "text",
    ]
    graph: GraphInput | None = None

    @model_validator(mode="after")
    def addressed(self) -> "TaskSurface":
        if (self.task == "item") != (self.key is None):
            raise ValueError("Give each subtask a key. The item itself has none.")
        if self.graph and self.required != "diagram":
            raise ValueError("Graph endpoints describe a diagram.")
        return self


class Plan(Frozen):
    item: Annotated[str, Field(min_length=1, max_length=200)]
    preparation: Key | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Source preparation scope determined before drafting this item.",
    )
    outcomes: tuple[Key, ...] = ()
    concepts: tuple[Concept, ...] = Field(default=(), max_length=30)
    parts: tuple[Part, ...] = Field(default=(), max_length=50)
    # The cases of an exam pattern, or the notes and highlights of a lecture.
    cases: tuple[Text, ...] = Field(default=(), max_length=20)
    surfaces: tuple[TaskSurface, ...] = Field(
        default=(), max_length=200, exclude_if=lambda v: not v
    )
    practice: tuple[PracticeCase, ...] = Field(
        default=(), max_length=100, exclude_if=lambda value: not value
    )
    worked_decisions: tuple[WorkedDecision, ...] = Field(
        default=(), max_length=200, exclude_if=lambda v: not v
    )
    gate: Approval | None = None

    def fingerprint(self) -> str:
        body = json.dumps(self.model_dump(mode="json", exclude={"gate"}), sort_keys=True)
        return hashlib.sha256(body.encode()).hexdigest()[:16]


def gated(item: str) -> bool:
    """Whether an item's plan needs a fresh checker before writing.

    An exercise's statement and solution are given, so its plan is a part map that code
    checks; review covers the rest.
    """
    return not item.startswith(("exercises/", "exam/mock/"))


@dataclass(frozen=True, slots=True)
class NeedTargets:
    written: dict[str, set[str]]
    planned: dict[str, set[str]]


def need_targets(
    root: Path,
    *,
    content: "StudyContent | None" = None,
    has_content: bool = False,
) -> NeedTargets:
    """Written and planned Study block keys, computed once across exercise need checks."""
    if has_content:
        written = {
            unit.key: {block.key for block in unit.blocks if block.key}
            for unit in (content.units if content else ())
        }
    else:
        from tum_mcp.course.content.store import read_document

        study = read_document(root, "study")
        written = {
            unit["key"]: {block["key"] for block in unit.get("blocks", []) if block.get("key")}
            for unit in (study or {}).get("units", [])
        }
    planned: dict[str, set[str]] = {}
    for other in plans(root):
        if other.item.startswith("study/"):
            planned[other.item.removeprefix("study/")] = {
                key
                for concept in other.concepts
                for key in (*concept.blocks, *((concept.example.block,) if concept.example else ()))
            }
    return NeedTargets(written=written, planned=planned)


def need_problems(
    root: Path,
    plan: Plan,
    value: dict | None,
    *,
    targets: NeedTargets | None = None,
) -> list[str]:
    """Needs that link to no written or planned Study passage, or that the exercise's
    prerequisites leave out. Without Study, needs stay inline reminders."""
    if not any(part.needs for part in plan.parts):
        return []
    index = targets if targets is not None else need_targets(root)
    if not (index.written or index.planned):
        return []
    written, planned = index.written, index.planned
    linked = {
        (entry.get("unit"), entry.get("block")) for entry in (value or {}).get("prerequisites", [])
    }
    problems: list[str] = []
    for part in plan.parts:
        for need in part.needs:
            name = f"{part.part}: need '{need.idea}'"
            if need.unit is None:
                if not need.reason:
                    problems.append(
                        f"{name} links no Study passage; link the unit and block that teach "
                        "it, or give the reason none does."
                    )
                continue
            blocks = written.get(need.unit, planned.get(need.unit))
            if blocks is None:
                problems.append(
                    f"{name} links unit {need.unit}, which is neither written nor planned."
                )
            elif need.block is None:
                problems.append(
                    f"{name} links unit {need.unit}; name the keyed block that teaches it."
                )
            elif need.block not in blocks:
                problems.append(
                    f"{name}: unit {need.unit} has no block {need.block}; teach it there with "
                    "that key, or link the block that does."
                )
            if value is not None and (need.unit, need.block) not in linked:
                problems.append(
                    f"{name}: add {need.unit}#{need.block} to the exercise's prerequisites."
                )
    return problems


def plan_path(root: Path, item: str) -> Path:
    return confined(root, f".tum-mcp/plans/{item}.json")


def read_plan(root: Path, item: str) -> Plan | None:
    body = read_bytes(plan_path(root, item))
    return _parse_plan(item, body) if body is not None else None


def _parse_plan(item: str, body: bytes) -> Plan:
    try:
        return Plan.model_validate_json(body)
    except ValidationError as error:
        raise CampusError(
            Code.INVALID_RESPONSE, f"Plan {item}: {error.errors()[0]['msg']}"
        ) from None


def plans(root: Path) -> list[Plan]:
    folder = confined(root, ".tum-mcp/plans")
    found = sorted(folder.glob("**/*.json")) if folder.is_dir() else []
    return [
        plan
        for path in found
        if (plan := read_plan(root, path.relative_to(folder).with_suffix("").as_posix()))
    ]


def _stepped(block: dict) -> bool:
    return (
        block.get("kind") == "walkthrough"
        or (block.get("kind") == "diagram" and len(block.get("frames", [])) > 1)
        or (block.get("kind") == "code" and bool(block.get("walkthrough")))
        or (block.get("kind") == "derivation" and bool(block.get("walkthrough")))
    )


def plan_problems(plan: Plan, value: dict | None, outcomes: set[str] | None) -> list[str]:
    """What a plan links to that does not exist, and the kind defaults it misses without a
    reason. `value` is the written item (None before writing); `outcomes` the ledger's keys."""
    problems: list[str] = []
    wanted = {*plan.outcomes, *(key for concept in plan.concepts for key in concept.outcomes)}
    if outcomes is not None and (unknown := sorted(wanted - outcomes)):
        problems.append(f"outcomes not in the ledger: {', '.join(unknown)}")
    if value is None:
        return problems
    problems.extend(str(flag["detail"]) for flag in example_state_flags(plan, value))
    for surface in plan.surfaces:
        if issue := _surface_problem(surface, value):
            problems.append(issue)
    questions = {question["key"]: question for question in value.get("questions", [])}
    for case in plan.practice:
        if case.question not in questions:
            problems.append(f"{case.question}: planned practice question is missing")
    blocks = {
        block["key"]: block
        for block in value.get("blocks", value.get("statement", []))
        if isinstance(block, dict) and block.get("key")
    }
    for concept in plan.concepts:
        if concept.example and concept.example.block not in blocks:
            problems.append(f"{concept.name}: the example block {concept.example.block} is missing")
        if missing := sorted(set(concept.blocks) - blocks.keys()):
            problems.append(f"{concept.name}: blocks not in the item: {', '.join(missing)}")
            continue
        if concept.skip:
            continue
        shown = [blocks[key] for key in concept.blocks]
        if concept.kind in {"procedure", "algorithm"} and not any(map(_stepped, shown)):
            problems.append(f"{concept.name}: a {concept.kind} is taught with {STEPPED}")
        if concept.kind == "comparison" and not any(b.get("kind") == "table" for b in shown):
            problems.append(f"{concept.name}: a comparison is shown as a table")
        if concept.kind == "cases" and not any(
            b.get("kind") in {"table", "example"} for b in shown
        ):
            problems.append(
                f"{concept.name}: parallel cases are a table, or one example block per case"
            )
        if concept.kind == "model" and not any(b.get("kind") in PICTURES for b in shown):
            problems.append(
                f"{concept.name}: a model is drawn as a figure, diagram, UML diagram or tree"
            )
        if concept.kind == "definition":
            if not any(b.get("kind") == "definition" for b in shown):
                problems.append(
                    f"{concept.name}: link the definition block that states its meaning."
                )
            elif all(b.get("kind") == "definition" for b in shown):
                problems.append(
                    f"{concept.name}: a definition is shown with an example or case; name the "
                    "block that shows it in the concept's `blocks`"
                )
    located = [part.part for part in plan.parts if part.official]
    if located and (missing := [part.part for part in plan.parts if not part.official]):
        problems.append(
            f"parts {', '.join(missing)} name no official locator while {located[0]} does: find "
            "each part's answer in the official solution, or write 'none' when it gives none"
        )
    if plan.parts and (declared := value.get("parts")) is not None:
        planned = [part.part for part in plan.parts]
        if planned != list(declared):
            problems.append(f"parts {planned} do not match the exercise's parts {declared}")
    return problems


def _surface_problem(surface: TaskSurface, value: dict) -> str | None:
    """A picture in Guide, another part or the answer cannot stand in for the given."""
    past = {q["key"]: q for q in value.get("past_questions", [])}
    target = value
    name = f"{surface.task} {surface.key or ''}".strip()
    if surface.task == "example":
        target = next(
            (ex for i, ex in enumerate(value.get("examples", []), 1) if str(i) == surface.key), None
        )
        if target and target.get("question"):
            target = past.get(target["question"])
    elif surface.task == "past":
        target = past.get(surface.key)
    elif surface.task != "item":
        field = "questions" if surface.task == "question" else "drill"
        target = next((q for q in value.get(field, []) if q["key"] == surface.key), None)
    if not target:
        return f"{name} from {surface.source} is missing."
    check = target.get("check") or {}
    if surface.stage == "attempt":
        blocks = [*target.get("shared", []), *target.get("statement", target.get("blocks", []))]
        if surface.required == "choice" and (
            target.get("printed_options") or target.get("options")
        ):
            return None
        for response in (check, *target.get("part_checks", [])):
            if not response:
                continue
            kind = response.get("kind")
            if kind == surface.required and kind in {"choice", "table"}:
                return None
            if kind in {"graph", "plot"} and response.get(kind):
                blocks.append(response[kind])
            if surface.required == "code" and response.get("starter_code"):
                return None
    else:
        solution = target.get("solution") or []
        if isinstance(solution, dict):
            blocks = [b for a in solution.get("answers", []) for b in a.get("blocks", [])]
            blocks.extend(solution.get("notes", []))
        else:
            blocks = list(solution)
        if isinstance(answer := check.get("model_answer"), list):
            blocks.extend(answer)
    if surface.graph:
        found = _input_drawn(surface.graph, {"blocks": blocks})
    else:
        found = any(block.get("kind") == surface.required for block in blocks)
    if not found:
        where = "before help" if surface.stage == "attempt" else "in Solution"
        return (
            f"{name}: restore the {surface.required} from {surface.source} {where} "
            f"for this decision: {surface.decision}. Check the labels and connections."
        )
    return None


def _drawn_objects(value: JsonValue) -> list[dict[str, JsonValue]]:
    """Every graph or grid object drawn anywhere in an item, nested blocks and stages included."""
    found: list[dict[str, JsonValue]] = []
    if isinstance(value, dict):
        if value.get("kind") in {"diagram", "grid"}:
            found.append(value)
        for child in value.values():
            found.extend(_drawn_objects(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_drawn_objects(child))
    return found


def _input_drawn(planned: GraphInput | GridInput, value: dict) -> bool:
    for drawn in _drawn_objects(value):
        match planned:
            case GraphInput():
                # Direction decides: a derived search tree has directed edges, so it never
                # stands in for an undirected map, while a source tree is matched as drawn.
                edges = drawn.get("edges")
                if not isinstance(edges, list):
                    continue
                matching = [
                    edge
                    for edge in edges
                    if isinstance(edge, dict)
                    and bool(edge.get("directed", False)) == planned.directed
                ]
                if planned.links:

                    def signature(start, end, label):
                        return (
                            (start, end, label)
                            if planned.directed
                            else (*sorted((start, end)), label)
                        )

                    expected = sorted(signature(e.start, e.end, e.label) for e in planned.links)
                    actual = sorted(
                        signature(str(e.get("start")), str(e.get("end")), e.get("label") or "")
                        for e in matching
                    )
                    if len(edges) == len(expected) and actual == expected:
                        return True
                elif len(matching) >= planned.edges:
                    return True
            case GridInput():
                grids = drawn.get("grids")
                if isinstance(grids, list) and len(grids) >= planned.grids:
                    return True
    return False


def _example_input_drawn(planned: GraphInput | GridInput, walk: dict, blocks: list[dict]) -> bool:
    if planned.block:
        return any(
            block.get("key") == planned.block and _input_drawn(planned, block) for block in blocks
        )
    if _input_drawn(planned, walk):
        return True
    # Older plans can still use one unambiguous shared teaching picture.
    return sum(_input_drawn(planned, block) for block in blocks if block is not walk) == 1


def example_state_flags(plan: Plan, value: dict) -> list[dict[str, JsonValue]]:
    """Compare a selected example with the source states, phases and input its planner recorded."""
    blocks = {block.get("key"): block for block in value.get("blocks", [])}
    flags: list[dict[str, JsonValue]] = []
    for concept in plan.concepts:
        example = concept.example
        if example is None or (block := blocks.get(example.block)) is None:
            continue
        item = f"{plan.item.removeprefix('study/')}/{example.block}"
        if example.input is not None and not _example_input_drawn(
            example.input, block, value.get("blocks", [])
        ):
            shape = (
                f"a graph with {example.input.edges} "
                f"{'directed' if example.input.directed else 'undirected'} edges"
                if isinstance(example.input, GraphInput)
                else f"{example.input.grids} grid(s)"
            )
            flags.append(
                {
                    "item": item,
                    "flag": "source_input_missing",
                    "detail": f"{concept.name}: the source draws the input of {example.block} "
                    f"as {shape}. Draw the input and set input.block to the key of the "
                    "teaching block that shows it if several pictures fit.",
                }
            )
        if block.get("kind") != "walkthrough":
            continue
        steps = block["steps"]
        count = example.state_count
        if example.origin == "source" and count is None:
            flags.append(
                {
                    "item": item,
                    "flag": "source_states_missing",
                    "detail": f"{concept.name}: source walkthrough {example.block} needs a "
                    "`script` of the states on its cited pages before its steps can be checked.",
                }
            )
        elif count is not None and len(steps) < count:
            flags.append(
                {
                    "item": item,
                    "flag": "source_states_missing",
                    "detail": f"{concept.name}: walkthrough {example.block} has {len(steps)} "
                    f"steps for {count} planned source states. Give each script line its own "
                    "step in this one walkthrough; never drop, merge or split steps "
                    "to shorten it.",
                }
            )
        used = {mark for step in steps for mark in ("cutoff", "discarded") if step.get(mark)}
        used |= {
            mark.get("mark")
            for step in steps
            for mark in step.get("grid_marks") or ()
            if isinstance(mark, dict)
        }
        if unmarked := [mark for mark in example.marks if mark not in used]:
            flags.append(
                {
                    "item": item,
                    "flag": "source_marks_missing",
                    "detail": f"{concept.name}: the source shows {', '.join(unmarked)} items "
                    f"in {example.block}, but no step marks one. Mark the outcome on the item "
                    "in the step whose action gives it; it may stay current as well.",
                }
            )
        groups = [_normalized(step["subgoal"]) for step in steps if step.get("subgoal")]
        missing = [phase for phase in example.phases if _normalized(phase) not in groups]
        ordered = iter(groups)
        if example.phases and (
            len(groups) != len(steps)
            or any(_normalized(phase) not in ordered for phase in example.phases)
        ):
            flags.append(
                {
                    "item": item,
                    "flag": "source_phases_missing",
                    "detail": f"{concept.name}: group walkthrough {example.block}'s steps with "
                    f"`subgoal` in the planned phase order: {', '.join(example.phases)}."
                    + (f" Missing: {', '.join(missing)}." if missing else "")
                    + " Keep all steps in this one walkthrough, including any continuation.",
                }
            )
    return flags


def coverage_reader(root: Path) -> CoverageReader:
    from tum_mcp.course.checks.coverage_plan import assess_plan, declaring_batches

    @cache
    def discovered(identifier: str) -> tuple[str, ...]:
        return declaring_batches(root, identifier)

    @cache
    def assess(identifier: str, batches: tuple[str, ...]) -> "Readiness":
        return assess_plan(root, identifier, batches)

    def read(
        identifier: str, batches: tuple[str, ...] | None
    ) -> tuple["Readiness", tuple[str, ...]]:
        bound = discovered(identifier) if batches is None else batches
        return assess(identifier, bound), bound

    return read


def example_problems(plan: Plan) -> list[str]:
    """A Study concept that is performed or read off a picture is taught on a chosen example."""
    if not plan.item.startswith("study/"):
        return []
    return [
        f"{plan.item}/{concept.name}: choose the lecture example that teaches this {concept.kind}, "
        "or say why the lecture has none."
        for concept in plan.concepts
        if concept.kind in WORKED_KINDS and concept.example is None and not concept.skip
    ]


def gate_status(
    plan: Plan,
    root: Path | None = None,
    *,
    coverage_reader_for_command: CoverageReader | None = None,
) -> str:
    """approved, rejected, provisional (only the author read it), changed or unchecked."""
    if plan.gate is None:
        return "unchecked"
    if plan.gate.fingerprint != plan.fingerprint():
        return "changed"
    read = coverage_reader_for_command or (coverage_reader(root) if root is not None else None)
    if read is not None and plan.preparation:
        coverage, _ = read(plan.preparation, plan.gate.batches)
        if (
            not coverage.ready
            or coverage.scope is None
            or plan.gate.coverage_fingerprint != coverage.scope.fingerprint
        ):
            return "changed"
    if plan.gate.verdict == "fail":
        return "rejected"
    return "approved" if plan.gate.provenance == "fresh" else "provisional"


def _concept_hashes(plan: Plan) -> dict[str, str]:
    return {
        concept.name: hashlib.sha256(
            json.dumps(concept.model_dump(mode="json"), sort_keys=True).encode()
        ).hexdigest()[:16]
        for concept in plan.concepts
    }


def _history(gate: Approval | None) -> list[GateEntry]:
    if gate is None:
        return []
    if gate.history:
        return list(gate.history)
    return [
        *(GateEntry(check=1, kind="reason", text=text) for text in gate.reasons),
        *(GateEntry(check=1, kind="advice", text=text) for text in gate.advice),
    ]


def _normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def _updated_history(
    plan: Plan, updates: GateUpdates, reasons: tuple[str, ...], advice: tuple[str, ...]
) -> tuple[GateEntry, ...]:
    history = _history(plan.gate)
    for reason in reasons:
        matching = [
            entry
            for entry in history
            if entry.kind == "advice"
            and entry.state != "escalated"
            and _normalized(entry.text) == _normalized(reason)
        ]
        if not matching or any(
            entry.kind == "reason" and _normalized(entry.text) == _normalized(reason)
            for entry in history
        ):
            continue
        history = [
            entry.model_copy(update={"state": "escalated"}) if entry in matching else entry
            for entry in history
        ]
    for resolved in updates.resolved:
        matches = [
            index
            for index, entry in enumerate(history)
            if (isinstance(resolved, int) and not isinstance(resolved, bool) and index == resolved)
            or (isinstance(resolved, str) and _normalized(entry.text) == _normalized(resolved))
        ]
        if not matches:
            raise CampusError(
                Code.ACTION_REQUIRED,
                f"Plan {plan.item}: unknown resolved history entry {resolved!r}.",
            )
        for index in matches:
            if history[index].state == "open":
                history[index] = history[index].model_copy(update={"state": "resolved"})
    number = (
        max(
            plan.gate.checks if plan.gate else 0, max((entry.check for entry in history), default=0)
        )
        + 1
    )
    history.extend(GateEntry(check=number, kind="reason", text=text) for text in reasons)
    history.extend(GateEntry(check=number, kind="advice", text=text) for text in advice)
    return tuple(history)


def record_gate(
    root: Path,
    answers: JsonValue,
    provenance: Literal["fresh", "same"],
    *,
    batch: str | None = None,
) -> dict:
    """Save a checker's plan verdicts; each applies to the plan as it was read."""
    from tum_mcp.course.checks.batch import checker_batch

    try:
        submitted = TypeAdapter(list[PlanVerdict]).validate_python(answers)
    except ValidationError as error:
        issue = error.errors()[0]
        location = ".".join(str(part) for part in issue["loc"])
        raise CampusError(
            Code.INVALID_RESPONSE, f"Invalid plan verdict at {location}: {issue['msg']}."
        ) from error
    selected = checker_batch(root, {answer.item for answer in submitted}, batch)
    if selected and any(answer.item not in selected[1].items for answer in submitted):
        raise CampusError(
            Code.ACTION_REQUIRED, f"Plan verdicts must belong to batch {selected[0]}."
        )
    binding = (selected[0],) if selected else None
    read_coverage = coverage_reader(root)
    writes: list[Write] = []
    recorded: list[str] = []
    verdicts: dict[str, dict] = {}
    for answer in submitted:
        item = answer.item
        name = private_name(root, f"plans/{item}.json")
        original = read_bytes(confined(root, name))
        if original is None:
            raise CampusError(Code.ACTION_REQUIRED, f"No plan for {item}.")
        plan = _parse_plan(item, original)
        plan_fp = plan.fingerprint()
        if answer.fingerprint != plan_fp:
            raise CampusError(Code.ACTION_REQUIRED, f"Plan {item} changed since it was read.")
        coverage, batches = (
            _coverage(plan.preparation, plan.item, read_coverage, binding)
            if plan.preparation
            else (None, None)
        )
        if coverage and answer.coverage_fingerprint != coverage["scope"]["fingerprint"]:
            raise CampusError(
                Code.ACTION_REQUIRED, f"Plan {item}: coverage changed or was not checked."
            )
        verdict, reasons, advice = answer.verdict, answer.reasons, answer.advice
        if verdict == "fail" and not reasons:
            raise CampusError(Code.ACTION_REQUIRED, f"Plan {item}: pass, or fail with the reasons.")
        if (
            provenance == "same"
            and plan.gate
            and (plan.gate.provenance == "fresh" or plan.gate.verdict == "fail")
            and gate_status(plan, coverage_reader_for_command=read_coverage)
            in {"approved", "rejected"}
        ):
            reason = (
                "a current independent verdict already exists."
                if plan.gate.provenance == "fresh"
                else "repair the rejected plan and check the changed inputs first."
            )
            raise CampusError(Code.ACTION_REQUIRED, f"Plan {item}: {reason}")
        checks = (
            max(
                plan.gate.checks if plan.gate else 0,
                max((entry.check for entry in _history(plan.gate)), default=0),
            )
            + 1
        )
        hashes = _concept_hashes(plan)
        if plan.gate:
            changed = {
                name
                for name in hashes.keys() | plan.gate.concepts.keys()
                if hashes.get(name) != plan.gate.concepts.get(name)
            }
            prior = {
                _normalized(entry.text)
                for entry in _history(plan.gate)
                if entry.kind == "reason" and entry.state == "open"
            }
            evidence = {_normalized(key): value.strip() for key, value in answer.evidence.items()}
            demoted = tuple(
                reason
                for reason in reasons
                if _normalized(reason) not in prior
                and not any(_normalized(name) in _normalized(reason) for name in changed)
                and not evidence.get(_normalized(reason))
            )
            reasons = tuple(reason for reason in reasons if reason not in demoted)
            advice = tuple(dict.fromkeys((*advice, *demoted)))
            if verdict == "fail" and not reasons:
                verdict = "pass"
        if verdict == "pass" and (problems := example_problems(plan)):
            raise CampusError(Code.ACTION_REQUIRED, " ".join(problems[:5]))
        history = _updated_history(plan, answer, reasons, advice)
        gate = Approval(
            fingerprint=plan_fp,
            verdict=verdict,
            reasons=reasons,
            advice=advice,
            provenance=provenance,
            coverage_fingerprint=coverage["scope"]["fingerprint"] if coverage else None,
            batches=batches,
            history=history,
            concepts=hashes,
            checks=checks,
        )
        body = json.dumps(plan.model_copy(update={"gate": gate}).model_dump(mode="json"), indent=2)
        writes.append(Write(name, original, body.encode()))
        recorded.append(item)
        verdicts[item] = {
            "verdict": verdict,
            "reasons": list(reasons),
            **({"advice": list(advice)} if advice else {}),
        }
    apply(root, tuple(writes))
    return {
        "recorded": recorded,
        "verdicts": verdicts,
        "provenance": provenance,
        "next": (
            "Repair the rejected plans using these reasons, then check the changed plans."
            if any(result["verdict"] == "fail" for result in verdicts.values())
            else (
                "Author a provisional draft from these same-author checks."
                if provenance == "same"
                else "Author the requested items from these plans; reuse unchanged approvals. "
                "Apply useful wording advice directly in the lesson. "
                "Recheck a plan only when a checked teaching decision changes."
            )
        ),
    }


def _coverage(
    preparation: str, item: str, read_coverage: CoverageReader, bound: tuple[str, ...] | None
) -> tuple[dict[str, JsonValue], tuple[str, ...]]:
    coverage, batches = read_coverage(preparation, bound)
    report = coverage.report()
    if not report["ready"]:
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"Plan {item}: determine coverage before drafting. " + " ".join(coverage.problems[:5]),
        )
    return report, batches


def _pages(value: str) -> set[int]:
    if not re.fullmatch(r"\d+(?:-\d+)?(?:\s*,\s*\d+(?:-\d+)?)*", value):
        return set()
    pages: set[int] = set()
    for part in value.split(","):
        start, _, end = part.strip().partition("-")
        pages.update(range(int(start), int(end or start) + 1))
    return pages


def _unused_examples(root: Path, waiting: list[Plan]) -> list[JsonValue]:
    from tum_mcp.course.sources.digests import read_digest

    planned: dict[str, list[tuple[str, set[int], str]]] = {}
    for plan in waiting:
        for concept in plan.concepts:
            example = concept.example
            if example and example.source and example.pages:
                planned.setdefault(example.source, []).append(
                    (
                        example.pages,
                        _pages(example.pages),
                        " ".join(example.shows.casefold().split()),
                    )
                )
    folder = confined(root, ".tum-mcp/digests")
    unused: list[JsonValue] = []
    for path in sorted(folder.glob("*.json")):
        digest = read_digest(root, path.stem)
        if not digest:
            continue
        ranges = planned.get(digest.source, [])
        for kind, entries in (("example", digest.examples), ("figure", digest.figures)):
            for entry in entries:
                pages = _pages(entry.pages)
                # An overlap provides context. Only matching content selects a demonstration.
                text = " ".join(entry.text.casefold().split())
                if kind == "example" and any(
                    pages == within and text == description for _, within, description in ranges
                ):
                    continue
                item: dict[str, JsonValue] = {
                    "source": digest.source,
                    "kind": kind,
                    "pages": entry.pages,
                    "text": entry.text,
                }
                # A wider planned range can contain a separate demonstration; let the
                # checker judge it instead of hiding it.
                wider = [
                    label for label, within, _ in ranges if kind == "example" and pages & within
                ]
                if wider:
                    item["overlaps_planned"] = wider[0]
                unused.append(item)
    return unused


def plan_packet(
    root: Path, items: tuple[str, ...] = (), *, batch: str | None = None
) -> dict[str, JsonValue]:
    """Read the requested authoring batch or all plans waiting for a fresh checker."""
    from tum_mcp.course.checks.batch import checker_batch
    from tum_mcp.course.project.models import PLAN_ROUTES
    from tum_mcp.course.workflow.tasks import checker_task_batch

    read_coverage = coverage_reader(root)
    selector = batch if batch is not None else checker_task_batch(root)
    selected = checker_batch(root, set(items), selector)
    available = plans(root) if selected is None else []
    if selected is None and not items:
        pending = {
            plan.item
            for plan in available
            if gated(plan.item)
            and gate_status(plan, coverage_reader_for_command=read_coverage) != "approved"
        }
        selected = checker_batch(root, pending, None)

    bound = (selected[0],) if selected else None

    def status(plan: Plan) -> str:
        def scoped_coverage(identifier: str, previous: tuple[str, ...] | None):
            return read_coverage(identifier, bound if bound is not None else previous)

        return gate_status(plan, coverage_reader_for_command=scoped_coverage)

    if selected:
        name, scope = selected
        if missing_scope := sorted(set(items) - set(scope.items)):
            raise CampusError(
                Code.ACTION_REQUIRED, f"Plans outside batch {name}: {', '.join(missing_scope)}."
            )
        available = []
        missing = []
        for item in dict.fromkeys(scope.items):
            if not re.fullmatch(PLAN_ROUTES, item):
                continue
            plan = read_plan(root, item)
            if plan is None or plan.item != item:
                missing.append(item)
            else:
                available.append(plan)
        if missing:
            raise CampusError(
                Code.ACTION_REQUIRED,
                f"Write the complete plans for batch {name} before starting the fresh checker. "
                f"Missing: {', '.join(missing)}.",
            )
    if items:
        by_item = {plan.item: plan for plan in available}
        if absent := sorted(set(items) - by_item.keys()):
            raise CampusError(Code.ACTION_REQUIRED, f"No plan for {', '.join(absent)}.")
        waiting = [by_item[item] for item in dict.fromkeys(items)]
    else:
        waiting = [plan for plan in available if gated(plan.item) and status(plan) != "approved"]
    if ungated := [plan.item for plan in waiting if not gated(plan.item)]:
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"{', '.join(ungated)}: an exercise's part map needs no plan check; lint checks it.",
        )
    part_maps = [
        {"item": plan.item, "parts": [part.model_dump(mode="json") for part in plan.parts]}
        for plan in available
        if not gated(plan.item) and any(part.needs for part in plan.parts)
    ]
    coverage = {}
    for plan in waiting:
        if plan.preparation and plan.preparation not in coverage:
            coverage[plan.preparation] = _coverage(
                plan.preparation, plan.item, read_coverage, bound
            )[0]
    plan_rows: list[dict[str, JsonValue]] = []
    answer_rows: list[dict[str, JsonValue]] = []
    for plan in waiting:
        fp = plan.fingerprint()
        hashes = _concept_hashes(plan) if plan.gate else {}
        dumped = plan.model_dump(mode="json", exclude={"gate"})
        plan_rows.append(
            {
                **dumped,
                "concepts": [
                    concept_dict
                    | (
                        {"changed": hashes[concept.name] != plan.gate.concepts.get(concept.name)}
                        if plan.gate
                        else {}
                    )
                    for concept, concept_dict in zip(plan.concepts, dumped["concepts"], strict=True)
                ],
                "fingerprint": fp,
                **(
                    {"coverage_fingerprint": coverage[plan.preparation]["scope"]["fingerprint"]}
                    if plan.preparation
                    else {}
                ),
                **({"status": status(plan)} if items else {}),
                **(
                    {"previous": list(plan.gate.reasons)}
                    if plan.gate and plan.gate.verdict == "fail"
                    else {}
                ),
                **(
                    {"history": [entry.model_dump(mode="json") for entry in _history(plan.gate)]}
                    if plan.gate
                    else {}
                ),
            }
        )
        answer_rows.append(
            {
                "item": plan.item,
                "fingerprint": fp,
                **(
                    {"coverage_fingerprint": coverage[plan.preparation]["scope"]["fingerprint"]}
                    if plan.preparation
                    else {}
                ),
                "verdict": "pass|fail",
                "reasons": [],
                "advice": [],
                "resolved": [],
                "evidence": {},
            }
        )
    return {
        **({"batch": selected[0]} if selected else {}),
        **({"coverage": coverage} if coverage else {}),
        **(
            {"part_maps": part_maps}
            if part_maps and any(plan.item.startswith("study/") for plan in waiting)
            else {}
        ),
        "unused_examples": _unused_examples(root, waiting),
        "plans": plan_rows,
        "answer": {
            **({"batch": selected[0]} if selected else {}),
            "items": answer_rows,
        },
        "ask": (
            "1. On the first check, list every blocking problem you can find in one pass. "
            "On later checks, verify each history reason first; put fixed entry texts or "
            "zero-based history indices in resolved. When a history reason is only partly "
            "fixed, name every part still missing in one reason, not only the next one. "
            "Raise a new blocker only for a changed "
            "concept named in full in the reason or something that change breaks. A new blocker on "
            "an unchanged concept, including earlier advice, needs an evidence entry keyed "
            "by its reason naming a new source page or fact; otherwise it becomes advice. "
            "Never repeat advice already in the history; give advice only for something new.\n"
            "2. Read coverage and the original request. Audit every demand, deferred outcome "
            "and subpart against the source. Broad requests include conditions, guarantees "
            "and costs; exercises retain requested parts. Check all learner actions, clauses "
            "and final results, not just a first step. Never narrow scope to fit the draft.\n"
            "3. Check each concept has a concrete case, a fitting representation or a real "
            "skip reason, and prerequisites before use. When each item's working depends on "
            "its position, plan one walkthrough on the drawing: mark the item, show its "
            "displacement or neighbours, write its value there and keep the running result. "
            "A list of results beside a static picture does not teach that working. "
            "Non-spatial records, such as a price list, stay a table. "
            "Definitions, rules and comparisons can "
            "use short cases when no source demonstration is needed; do not invent worked runs. "
            "Define core terms and properties "
            "used in comparisons, headings and conditions, with their defining conditions "
            "and a useful case; a method-specific guarantee is not a general definition.\n"
            "4. Compare critical Study demonstrations of any concept kind with digest "
            "examples, figures and source pages. A critical source example or figure that "
            "teaches a rule, comparison, property, theorem or definition is planned as that "
            "concept's `example`, naming its representation. Mentioning its idea in `instance` "
            "text does not select it. A concept without a source demonstration needs no "
            "example unless its kind requires one. On the first check judge "
            "unused_examples "
            "as selection context; an entry marked overlaps_planned lies inside a wider "
            "planned page range, so judge whether it is a separate demonstration. "
            "A required method run, a new decision, branch or failure, "
            "a case later material builds on, or a worked argument, calculation or visual "
            "that explains a method's validity, limits or costs can be critical. Judge the "
            "learning need; decorative illustrations without reasoning or usable inputs are "
            "not worked demonstrations. The kind marker distinguishes examples and figures; "
            "figures remain context even on selected pages because page overlap does not "
            "prove their idea is taught. This is selection context, not a quota. Write nothing "
            "for the rest. "
            "Keep critical lecture examples complete: inputs, representation, decisive tests "
            "and working, and endpoint or comparison. Page overlap or a concept mention does "
            "not establish that the selected demonstration is complete. Keep the source range "
            "that contains its decisive test and conclusion, not just its setup. "
            "For every source process, compare its `script` with the cited pages line by "
            "line: the initial state, then the state after each distinct operation the pages "
            "show or imply between consecutive frames. Count operations, not frames: a "
            "removal and two separate insertions, two algebraic rewrites, simulation events "
            "or proof inferences each need their intermediate states, even within one frame. "
            "One atomic operation touching several items counts once only when the source "
            "treats it that way; items the source handles one at a time count separately. Fail the "
            "plan when the script is missing, omits or merges a state the pages show, or "
            "invents one; name the pages and the missing state. A plan with only `states` "
            "is checked as a count. Require `phases` when the source groups the run. "
            "Verify phase names against the pages. When the walkthrough draws a structure "
            "derived from a graph or grid the source draws, such as a search tree over a map or "
            "a reduced circuit over a network, "
            "require `input` for that source object, with its edge count and direction or its "
            "grid count. Reject an `input` that repeats what the walkthrough already draws in "
            "place. Require `marks` for outcome states the pages show, such as items cut off "
            "at a limit or discarded as repeats. A source showing "
            "one finished state or a constructed example needs no script. A diagram the source "
            "shows whole is not a run, even when its parts name stages; fail a plan that scripts "
            "it and ask for a guided reading with regions instead. "
            "The script is a floor, not a cap. "
            "Finish incomplete source working with its original inputs when the result matters. "
            "Going beyond the source is fine; covering less is not. Do not invent missing "
            "givens or a desired result to force an ending. For each additional example "
            "of one mechanism say what it shows that the first cannot; otherwise it is a repeat. "
            "Leave out repeated mechanisms on another object, applications without workable "
            "inputs and empirical tables. Prefer the lecture case when it fits. When it gives "
            "away a released exercise's answer, keep that case in the Exercise guide and plan "
            "a different worked case that teaches the same decision in Study. Require a reason "
            "for the change and verify that the new case preserves the teaching point.\n"
            "5. Study practice checks understanding of the lecture; never require a proof, "
            "derivation or program for the student to write (Exercises work, made only on "
            "request). For Study application or reasoning, check each practice case has its solved "
            "result and an unworked input or decision. Routine new inputs are valid; require "
            "substantive transfer when the objective does. A general rule is not a solved "
            "assessment case; an unchanged worked input tests recall. Reusing a setting can "
            "be valid when a changed condition or input changes the required reasoning. "
            "Do not demand a new setting for routine application. Recall-only objectives "
            "and released exercise statements need no invented transfer case. Check contrasts "
            "against solved examples and reserve assessment cases for practice.\n"
            "6. Fail only for source contradictions, missing or altered critical examples, "
            "untaught outcomes, ideas used before teaching, or wrong solved practice. Put "
            "other improvements in advice. Each reason names everything a complete fix "
            "contains, so one revision can resolve it. Use the answer template, provide "
            "reasons on fail, "
            "and preserve both plan and coverage fingerprints when present."
        ),
    }
