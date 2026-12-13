"""Adopt complete structural additions during repair without extending review authority."""

from pathlib import Path
from typing import TYPE_CHECKING

from tum_mcp.course.checks.batch import Batch, assess_batch
from tum_mcp.course.content.exam_data import read_exam
from tum_mcp.course.ledger.preparation import read_preparation
from tum_mcp.course.project.store import Write, apply, load_state, private_path, read_bytes
from tum_mcp.course.review.items import digest
from tum_mcp.course.review.ledger import read_record
from tum_mcp.errors import CampusError, Code

if TYPE_CHECKING:
    from tum_mcp.course.review.loop import Context


def contract(
    root: Path,
    identifier: str,
    sources: tuple[str, ...] | None = None,
    *,
    context: "Context | None" = None,
) -> str:
    batch = Batch.model_validate_json(private_path(root, f"batches/{identifier}.json").read_bytes())
    exam = context.get_exam() if context is not None else read_exam(root)
    state = context.get_state() if context is not None else load_state(root)
    return digest(
        {
            "request": batch.model_dump(mode="json", exclude={"items"}),
            "preparations": {
                key: scope.fingerprint() if (scope := read_preparation(root, key)) else None
                for key in batch.preparations
            },
            "sources": sorted(
                (entry.resource.key, entry.sha256)
                for entry in state.resources
                if sources is None or entry.resource.key in sources
            ),
            "past_questions": sorted(
                (
                    question.key,
                    question.number,
                    question.locator,
                    tuple(source.key for source in variant.sources),
                )
                for _, variant, question in exam.past_questions().values()
            )
            if exam
            else [],
        }
    )


def _removable(key: str, after: set[str]) -> bool:
    """A Lecture entry may leave when its lecture stays: omitting a highlight that repeats a
    slide is a repair, and the lecture's selection review checks the new omission."""
    parts = key.split("/")
    return len(parts) == 3 and parts[0] == "lecture" and "/".join(parts[:2]) in after


def repair_scope(root: Path, reason: str) -> dict:
    from tum_mcp.course.review import loop

    context = loop.load(root)
    state = loop.read_state(context.root)
    if not reason.strip():
        raise CampusError(Code.ACTION_REQUIRED, "Explain the structural repair with --reason.")
    if state is None or state.batch is None or not state.rounds:
        raise CampusError(Code.ACTION_REQUIRED, "Repair scope after a batch review round starts.")
    if state.rounds[-1].pending_packets:
        raise CampusError(
            Code.ACTION_REQUIRED, "Record all review packets before structural repair."
        )
    if state.batch_contract != contract(
        context.root, state.batch.identifier, state.batch_sources, context=context
    ):
        raise CampusError(
            Code.ACTION_REQUIRED,
            "The original request or source requirements changed; use a new task.",
        )
    reading = assess_batch(context.root, state.batch.identifier, context)
    loop._require_ready(reading)
    before, after = set(state.scope), set(reading.items)
    removed = sorted(before - after)
    if not all(_removable(key, after) for key in removed):
        raise CampusError(
            Code.ACTION_REQUIRED,
            "Keep original item keys when splitting; only a Lecture entry may be removed, "
            "and its lecture stays in scope.",
        )
    added = sorted(after - before)
    if not (added or removed) or any(
        key.split("/")[0] not in {k.split("/")[0] for k in before} for key in added
    ):
        raise CampusError(
            Code.ACTION_REQUIRED, "Add complete repair items within the reviewed workspaces."
        )
    # A removed entry's open findings stay visible in the scorecard.
    unresolved = sorted(
        f"{key}#{finding.id}"
        for key in removed
        for finding in read_record(context.root, key).findings
        if finding.status in {"open", "reopened"}
    )
    updated = state.model_copy(
        update={
            "scope": tuple(reading.items),
            "batch": reading.scope,
            "status": ("budget_spent" if state.round >= state.budget else "running")
            if state.rounds[-1].closed
            else state.status,
            "structural_repairs": (
                *state.structural_repairs,
                {
                    "round": state.round,
                    "added": added,
                    **({"removed": removed} if removed else {}),
                    **({"removed_open_findings": unresolved} if unresolved else {}),
                    "reason": reason,
                },
            ),
        }
    )
    loop._bind_preparation(context, updated)
    card = loop.scorecard(context, updated)
    name = ".tum-mcp/loop/scorecard.md"
    apply(
        context.root,
        (
            loop._state_write(context.root, updated),
            Write(
                name,
                read_bytes(private_path(context.root, "loop/scorecard.md")),
                loop._markdown(card).encode(),
            ),
        ),
    )
    log = updated.rounds[-1]
    if log.closed:
        next_action = "Report the repaired round and any items still awaiting verification."
    elif max(log.verify_passes, int(log.verified)) < 2:
        next_action = "Run tum-mcp review verify PROJECT after completing the round's repairs."
    else:
        next_action = "Close the round and report any items still awaiting verification."
    return {
        "added": added,
        **({"removed": removed} if removed else {}),
        "round": updated.round,
        "budget": updated.budget,
        "next": next_action,
    }
