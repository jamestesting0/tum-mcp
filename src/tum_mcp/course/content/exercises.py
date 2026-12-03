"""Bounded, source-linked prepared guidance; no evaluators or network services."""

import json
import re
from typing import Literal

from pydantic import AwareDatetime, Field, field_validator, model_validator

from tum_mcp.course.content.responses import Check
from tum_mcp.course.content.responses import ChoiceCheck as ChoiceCheck
from tum_mcp.course.content.responses import NumericCheck as NumericCheck
from tum_mcp.course.content.responses import SelfCheck as SelfCheck
from tum_mcp.course.content.study import (
    VISUAL_RULE,
    Block,
    CodeRef,
    Label,
    SourceVersion,
    Text,
    authored_levels,
    check_code_refs,
    check_heading_levels,
    check_solved_refs,
    check_target_file,
    has_visual,
    project_files,
)
from tum_mcp.course.project.models import Key
from tum_mcp.course.project.store import digest
from tum_mcp.settings import Frozen


class GuidanceStep(Frozen):
    """One guided step: it reaches one subgoal of the solution, named in its prompt, such as
    an intermediate result or a decision. Routine arithmetic stays inside its working, never
    a step of its own. Compare shows the working: it starts from the givens or an earlier
    step's result, shows every operation with the rule that permits it, and ends at the
    answer the check compares. A self-check's model answer is that working (the proof lines
    or the code); the explanation then adds only what it leaves out. Later steps give fewer
    prompts and hints; the working stays complete."""

    key: Key
    # The original part this step guides, so each part of a multi-part problem gets its own guide.
    part: Text | None = None
    purpose: Text = Field(
        description="Why the step exists, for authors and reviewers; never shown."
    )
    prompt: Text
    sources: tuple[Key, ...] = Field(default=(), max_length=30)
    blocks: tuple[Block, ...] = Field(default=(), max_length=20)
    code: tuple[CodeRef, ...] = Field(default=(), max_length=3)
    check: Check | None = None
    hints: tuple[Text, ...] = Field(default=(), max_length=6)
    # The working that reaches this step's answer, shown on Compare: each operation with the
    # rule that permits it (a derivation, proof lines or a walkthrough), or one sentence of
    # reasoning when the answer needs no working.
    explanation: Text | tuple[Block, ...]


class Prerequisite(Frozen):
    unit: Key
    # The keyed Study block that teaches it; it opens beside the exercise.
    block: Key | None = None
    explanation: Text


def _part_label(label: str) -> str:
    """A part label without its brackets, dots, spaces or case: "(a)" and "a." match."""
    return re.sub(r"[()\s.]", "", label).casefold()


class SolutionAnswer(Frozen):
    """The direct answer to one original part, in the form the part asks for."""

    label: Label | None = None
    blocks: tuple[Block, ...] = Field(
        default=(),
        max_length=10,
        description="Only the answer, in the form the part asks for: a value, a table, a proof "
        "or code. The guide's Compare already shows how it is reached; do not repeat that "
        "working here.",
    )
    # A coding part's answer as lines of the solved project files, never copied code.
    code: tuple[CodeRef, ...] = Field(default=(), max_length=3, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def given(self) -> "SolutionAnswer":
        if not self.blocks and not self.code:
            raise ValueError("A solution answer shows blocks, solved code lines, or both.")
        return self


class WorkedSolution(Frozen):
    """One answer per original part, then notes. It is official only when an official source
    states these answers; a corrected slip is authored and named in a note."""

    origin: Literal["authored", "official"] = "authored"
    official_source: Key | None = None
    answers: tuple[SolutionAnswer, ...] = Field(min_length=1, max_length=50)
    # Assumptions, alternatives and anything else the answers alone do not say.
    notes: tuple[Block, ...] = Field(default=(), max_length=10)

    @model_validator(mode="after")
    def attribution(self) -> "WorkedSolution":
        if (self.origin == "official") != (self.official_source is not None):
            raise ValueError("Official solutions need their actual official source.")
        if len(self.answers) > 1 and not all(answer.label for answer in self.answers):
            raise ValueError("Label each answer with the part it answers, such as (a).")
        return self

    @property
    def blocks(self) -> tuple[Block, ...]:
        return (*(block for answer in self.answers for block in answer.blocks), *self.notes)


class TransferTask(Frozen):
    """An optional new case after the exercise, with its answer."""

    prompt: Text
    answer: tuple[Block, ...] = Field(min_length=1, max_length=8)


class Exercise(Frozen):
    """A released problem with its statement as given, a guide for each part and a Solution."""

    key: Key
    label: Text
    title: Text
    kind: Literal["original", "distilled"] = "original"
    distilled_from: tuple[Key, ...] = Field(default=(), max_length=10)
    sources: tuple[SourceVersion, ...] = Field(min_length=1, max_length=30)
    statement: tuple[Block, ...] = Field(min_length=1, max_length=40)
    parts: tuple[Text, ...] = Field(default=(), max_length=50)
    # Each part starts at this keyed heading and keeps the context nested beneath it.
    part_blocks: dict[Text, Key] = Field(
        default_factory=dict, max_length=50, exclude_if=lambda value: not value
    )
    objectives: tuple[Text, ...] = Field(min_length=1, max_length=12)
    prerequisites: tuple[Prerequisite, ...] = Field(default=(), max_length=10)
    steps: tuple[GuidanceStep, ...] = Field(min_length=1, max_length=50)
    solution: WorkedSolution
    transfer: TransferTask | None = None

    # Field validators keep the outline check's corrected definition levels, so the app renders
    # exercise headings as it renders a lesson's. Steps and notes are checked here rather than
    # on GuidanceStep and WorkedSolution, because Exam content shares those models and its
    # saved outlines were never checked.
    @field_validator("statement")
    @classmethod
    def outline(cls, blocks: tuple[Block, ...]) -> tuple[Block, ...]:
        return check_heading_levels(blocks)

    @field_validator("steps")
    @classmethod
    def step_outlines(cls, steps: tuple[GuidanceStep, ...]) -> tuple[GuidanceStep, ...]:
        return tuple(
            step.model_copy(update={"blocks": check_heading_levels(step.blocks)}) for step in steps
        )

    @field_validator("solution")
    @classmethod
    def notes_outline(cls, solution: WorkedSolution) -> WorkedSolution:
        return solution.model_copy(update={"notes": check_heading_levels(solution.notes)})

    @model_validator(mode="after")
    def references(self) -> "Exercise":
        distilled = self.kind == "distilled"
        if distilled != bool(self.distilled_from) or self.key in self.distilled_from:
            raise ValueError("Distilled practice names the original exercises it trains.")
        if distilled and not has_visual(self.statement):
            raise ValueError(f"Distilled practice needs {VISUAL_RULE}.")
        source_keys = {item.key for item in self.sources}
        if len(source_keys) != len(self.sources):
            raise ValueError("Exercise source keys must be distinct.")
        if len({step.key for step in self.steps}) != len(self.steps):
            raise ValueError("Exercise step keys must be distinct.")
        transfer = self.transfer.answer if self.transfer else ()
        for item in (*self.statement, *self.solution.blocks, *self.steps, *transfer):
            if not set(item.sources) <= source_keys:
                raise ValueError("Exercise content cites an undeclared source.")
        if self.parts and len(self.solution.answers) != len(self.parts):
            raise ValueError("Give one solution answer for each original part, in order.")
        labels = [_part_label(answer.label or "") for answer in self.solution.answers]
        if len(labels) > 1 and len(set(labels)) != len(labels):
            raise ValueError("Give each solution answer its own part label.")
        # A part may be its label and its words, such as "(a) Compute the cost." When the
        # labels name the parts, they follow the parts' order.
        named = [_part_label(part) for part in self.parts]
        if (
            len(named) > 1
            and all(any(part.startswith(label) for part in named) for label in labels)
            and not all(part.startswith(label) for part, label in zip(named, labels, strict=True))
        ):
            raise ValueError("Label each solution answer with its part, in the order of the parts.")
        guided = [step.part for step in self.steps]
        if any(guided):
            if not all(guided) or set(guided) != set(self.parts):
                raise ValueError(
                    "With parts, every step names its part and every part has a guide."
                )
            runs = [
                part for index, part in enumerate(guided) if index == 0 or guided[index - 1] != part
            ]
            if runs != [part for part in self.parts if part in runs] or len(runs) != len(set(runs)):
                raise ValueError("Group each part's steps together, in the order of the parts.")
        keys = [block.key for block in self.statement if block.key]
        if len(set(keys)) != len(keys):
            raise ValueError("Block keys must be unique within an exercise.")
        if any(guided) or self.part_blocks:
            if not all(guided) or set(self.part_blocks) != set(self.parts):
                raise ValueError("Each guided part needs its statement block in part_blocks.")
            blocks = {block.key: (index, block) for index, block in enumerate(self.statement)}
            if any(key not in blocks for key in self.part_blocks.values()):
                raise ValueError("Part guides must point to existing statement block keys.")
            starts = [blocks[self.part_blocks[part]] for part in self.parts]
            positions = [index for index, _ in starts]
            if positions != sorted(set(positions)):
                raise ValueError("Part statement blocks must be distinct and in part order.")
            if any(not block.title or block.kind == "definition" for _, block in starts):
                raise ValueError("Each part starts with a titled statement block.")
        for step in self.steps:
            answer = (
                step.check.model_answer if step.check and step.check.kind == "self_check" else ()
            )
            for block in (*step.blocks, *(answer if isinstance(answer, tuple) else ())):
                if not set(block.sources) <= source_keys:
                    raise ValueError("Step content cites an undeclared source.")
            if isinstance(step.explanation, tuple):
                for block in step.explanation:
                    if not set(block.sources) <= source_keys:
                        raise ValueError("Step working cites an undeclared source.")
            if step.check and step.check.kind == "self_check":
                model = step.check.model_answer
                if (isinstance(answer, tuple) and same_text(step.explanation, answer)) or (
                    model is not None and repeats(step.explanation, model)
                ):
                    raise ValueError(
                        "A step's working repeats its model answer, which already shows it; "
                        "keep the working in the model answer and explain only what it leaves out."
                    )
            if step.check and step.check.kind == "plot":
                if not set(step.check.plot.sources) <= source_keys:
                    raise ValueError("Plot check cites an undeclared source.")
            if step.check and step.check.kind == "graph":
                if not set(step.check.graph.sources) <= source_keys:
                    raise ValueError("Graph check cites an undeclared source.")
        if self.solution.official_source and self.solution.official_source not in source_keys:
            raise ValueError("The official solution source must be declared.")
        if sum(block.kind == "files" for block in self.statement) > 1:
            raise ValueError("An exercise has one project: put all its files in one files block.")
        check_steps_against_files(self.statement, self.steps)
        check_solved_refs(
            project_files(self.statement),
            tuple(ref for answer in self.solution.answers for ref in answer.code),
        )
        return self


def _block_words(blocks: tuple[Block, ...]) -> str:
    return " ".join(
        part
        for block in blocks
        if block.kind == "text"
        for part in (*block.paragraphs, *block.steps, *block.points)
    )


def _lines(value: str | tuple[Block, ...]) -> set[str]:
    """The derivation lines and code lines a working or model answer shows, spacing aside."""
    if isinstance(value, str):
        return {"".join(line.split()) for line in value.splitlines() if line.strip()}
    found: set[str] = set()
    for block in value:
        if block.kind == "derivation":
            found |= {"".join(line.latex.split()) for g in block.groups for line in g.lines}
        elif block.kind == "code":
            found |= _lines(block.code)
    return found


def repeats(explanation: str | tuple[Block, ...], model: str | tuple[Block, ...]) -> bool:
    """Whether a step's working shows again at least half of its model answer's lines."""
    if isinstance(explanation, str):
        return False
    shown = _lines(model)
    return len(shown) >= 2 and len(_lines(explanation) & shown) * 2 >= len(shown)


def same_text(explanation: str | tuple[Block, ...], blocks: tuple[Block, ...]) -> bool:
    """Whether an explanation only restates text blocks (whitespace and case aside)."""
    said = explanation if isinstance(explanation, str) else _block_words(explanation)
    words = _block_words(blocks)
    return bool(words) and " ".join(said.split()).casefold() == " ".join(words.split()).casefold()


def check_steps_against_files(
    statement: tuple[Block, ...], steps: tuple[GuidanceStep, ...]
) -> None:
    """Steps point into the statement's workspace and write only into its editable files."""
    files = project_files(statement)
    for step in steps:
        check_code_refs(files, step.code)
        if step.check and step.check.kind == "self_check" and step.check.file:
            check_target_file(files, step.check.file)
            check_solved_refs(files, step.check.solution_code)


class ExerciseSet(Frozen):
    key: Key
    title: Text
    # The source that holds this set's statements; unprepared problems of that sheet are
    # listed under this set.
    sheet: Key | None = None
    summary: Text | None = None
    category: Text | None = None
    week: Text | None = None
    due_at: AwareDatetime | None = None
    exercises: tuple[Exercise, ...] = Field(min_length=1, max_length=100)


class ExerciseContent(Frozen):
    schema_version: Literal[1] = 1
    course_key: Key
    sets: tuple[ExerciseSet, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def identities(self) -> "ExerciseContent":
        if len({item.key for item in self.sets}) != len(self.sets):
            raise ValueError("Exercise set keys must be distinct.")
        sheets = [item.sheet for item in self.sets if item.sheet]
        if len(set(sheets)) != len(sheets):
            raise ValueError("Each sheet belongs to one exercise set.")
        exercises = [exercise for item in self.sets for exercise in item.exercises]
        if len({item.key for item in exercises}) != len(exercises):
            raise ValueError("Exercise identities must be unique across sets.")
        originals = {item.key for item in exercises if item.kind == "original"}
        if any(not set(item.distilled_from) <= originals for item in exercises):
            raise ValueError("Distilled practice must point to original exercises in this file.")
        versions: dict[str, str] = {}
        for exercise in exercises:
            for source in exercise.sources:
                if source.key in versions and versions[source.key] != source.sha256:
                    raise ValueError("A source cannot have conflicting versions in one workspace.")
                versions[source.key] = source.sha256
        return self


def exercise_revision(exercise: Exercise) -> str:
    """Reviewed provenance or navigation changes do not erase learning attempts."""
    value = exercise.model_dump(mode="json", exclude={"label", "title", "sources"})
    authored_levels(exercise.statement, value["statement"])
    authored_levels(exercise.solution.notes, value["solution"]["notes"])
    # New optional response controls must not invalidate unchanged legacy attempts.
    for step, authored in zip(value["steps"], exercise.steps, strict=True):
        authored_levels(authored.blocks, step["blocks"])
        if not step.get("blocks"):
            step.pop("blocks", None)
        check = step.get("check")
        if check and check["kind"] == "self_check":
            if check.get("format") == "text":
                check.pop("format", None)
            for field in ("language", "starter_code"):
                if check.get(field) is None:
                    check.pop(field, None)
    value["source_keys"] = sorted(source.key for source in exercise.sources)
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
