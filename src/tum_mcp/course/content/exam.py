"""Exam content: a past-exam registry, cheatsheet concepts, patterns and practice exams.

Agents author identities, classifications and teaching. Counts, rates, order and coverage
are always derived by code (exam_data), so the schema has no count fields.
"""

import json
import re
from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from tum_mcp.course.content.exercises import (
    GuidanceStep,
    Prerequisite,
    TransferTask,
    WorkedSolution,
    check_steps_against_files,
)
from tum_mcp.course.content.latex import compile_latex, inline_math, symbol_occurs
from tum_mcp.course.content.responses import Check
from tum_mcp.course.content.study import (
    VISUAL_RULE,
    Block,
    CodeRef,
    DerivationBlock,
    FormulaStage,
    Label,
    SourceVersion,
    Symbol,
    Text,
    WalkthroughBlock,
    check_code_refs,
    check_meanings,
    check_target_file,
    check_variants,
    has_visual,
    project_files,
    tree_nodes,
)
from tum_mcp.course.project.models import Digest, Key, PageRange
from tum_mcp.course.project.store import digest
from tum_mcp.settings import Frozen

QuestionFormat = Literal[
    "choice", "numeric", "short", "derivation", "proof", "code", "diagram", "essay", "other"
]
Points = Annotated[FiniteFloat, Field(gt=0, le=1000)]
Minutes = Annotated[int, Field(ge=1, le=600)]
Held = Annotated[
    str, Field(pattern=r"^(19|20)[0-9]{2}(-(0[1-9]|1[0-2])(-(0[1-9]|[12][0-9]|3[01]))?)?$")
]
# Sittings that statistics consider; outdated ones stay visible as instances only.
CONSIDERED = frozenset({"current", "partial"})
# Only a forecast this close to a stored past statement is rejected; lower similarity is
# reported for the agent to judge (decision D11).
NEAR_VERBATIM = 0.9


class ExamProfile(Frozen):
    """How the real exam runs, from the latest paper's cover and instructions: duration,
    points, allowed aids and formats."""

    format: Literal["written", "online", "programming", "oral", "mixed"]
    duration_minutes: Minutes | None = None
    total_points: Points | None = None
    allowed_aids: Text | None = None
    languages: tuple[Annotated[str, Field(min_length=2, max_length=40)], ...] = Field(
        default=(), max_length=6
    )
    question_formats: tuple[QuestionFormat, ...] = Field(default=(), max_length=9)
    notes: Text | None = None
    sources: tuple[SourceVersion, ...] = Field(min_length=1, max_length=20)


class Topic(Frozen):
    key: Key
    title: Text
    order: int = Field(ge=0, le=1000)
    units: tuple[Key, ...] = Field(default=(), max_length=40)


class SourceRole(Frozen):
    key: Key
    sha256: Digest
    role: Literal[
        "paper", "official_solution", "student_solution", "marking_scheme", "recollection"
    ]
    pages: PageRange | None = None

    def page_span(self) -> tuple[int, int] | None:
        if self.pages is None:
            return None
        first, _, last = self.pages.partition("-")
        start, end = int(first), int(last or first)
        if end < start:
            raise ValueError("Page ranges must run forwards.")
        return start, end


class Criterion(Frozen):
    text: Text
    points: Points


class PastGuidance(Frozen):
    """An optional guide for a past question: one step per subgoal, each with the full
    working that reaches its answer."""

    objectives: tuple[Text, ...] = Field(min_length=1, max_length=12)
    prerequisites: tuple[Prerequisite, ...] = Field(default=(), max_length=10)
    steps: tuple[GuidanceStep, ...] = Field(min_length=1, max_length=40)
    transfer: TransferTask | None = None


def _check_marking(marking: tuple[Criterion, ...], points: float | None) -> None:
    if not marking:
        return
    if points is None or abs(sum(item.points for item in marking) - points) > 1e-6:
        raise ValueError("Marking criteria must add up to the question's points.")


class PaperQuestion(Frozen):
    """Inputs that must accompany this task even when it opens on its own."""

    context: Key | None = Field(default=None, exclude_if=lambda value: value is None)
    printed_options: tuple[Text, ...] = Field(
        default=(), max_length=100, exclude_if=lambda value: not value
    )
    multiple: bool = Field(default=False, exclude_if=lambda value: not value)

    def check_options(self, check: Check | None) -> None:
        if self.printed_options and (len(self.printed_options) < 2 or check):
            raise ValueError("Supply at least two printed options and omit the separate check.")
        if self.multiple and not self.printed_options:
            raise ValueError("Multiple selection needs the printed options.")


class PaperContext(Frozen):
    """One parent problem shared by independently addressed subquestions."""

    key: Key
    blocks: tuple[Block, ...] = Field(min_length=1, max_length=40)


class Paper(Frozen):
    contexts: tuple[PaperContext, ...] = Field(
        default=(), max_length=100, exclude_if=lambda value: not value
    )

    def shared(self, key: str | None) -> tuple[Block, ...]:
        if not key:
            return ()
        for context in self.contexts:
            if key == context.key:
                return context.blocks
        raise ValueError(
            f"Unknown parent context {key}. Include its shared givens and blank template."
        )

    def check_contexts(self, keys: set[str], used: set[str | None]) -> None:
        names = {context.key for context in self.contexts}
        if len(names) != len(self.contexts) or names != used - {None}:
            raise ValueError(
                "Each parent context needs a distinct key and its dependent questions."
            )
        if any(
            not set(block.sources) <= keys for context in self.contexts for block in context.blocks
        ):
            raise ValueError("Shared material must cite the paper's sources.")


class PastQuestion(PaperQuestion):
    """One subquestion of a past paper, with its printed points and the patterns that solve
    it; nothing is dropped."""

    key: Key
    number: Annotated[str, Field(min_length=1, max_length=20)]
    points: Points | None = None
    format: QuestionFormat
    patterns: tuple[Key, ...] = Field(default=(), max_length=3)
    concepts: tuple[Key, ...] = Field(default=(), max_length=12)
    status: Literal["classified", "out_of_scope", "unreadable"] = "classified"
    reason: Text | None = None
    confidence: Literal["high", "medium", "low"] = "high"
    difficulty: int | None = Field(default=None, ge=1, le=3)
    minutes: Minutes | None = None
    locator: Annotated[str, Field(min_length=1, max_length=200)]
    statement: tuple[Block, ...] = Field(default=(), max_length=40)
    solution: WorkedSolution | None = None
    guidance: PastGuidance | None = None
    check: Check | None = None
    marking: tuple[Criterion, ...] = Field(default=(), max_length=20)
    marking_basis: Literal["official", "authored"] | None = None

    @model_validator(mode="after")
    def consistent(self) -> "PastQuestion":
        self.check_options(self.check)
        if (self.status == "classified") == (self.reason is not None):
            raise ValueError("Only out-of-scope or unreadable questions carry a reason.")
        if re.search(r"\w\s*\u2013\s*\w|\w\s+-\s+\w", self.number):
            raise ValueError(
                f"Question {self.number} merges several subquestions; give each its own entry."
            )
        if self.status == "classified" and not self.patterns:
            raise ValueError("A classified question belongs to at least one pattern.")
        if len(set(self.patterns)) != len(self.patterns) or len(set(self.concepts)) != len(
            self.concepts
        ):
            raise ValueError("Question patterns and concepts must be distinct.")
        if (self.guidance or self.check) and not (self.statement and self.solution):
            raise ValueError("Guided practice needs the stored statement and a solution.")
        if bool(self.marking) != (self.marking_basis is not None):
            raise ValueError("Marking criteria declare whether they are official or authored.")
        _check_marking(self.marking, self.points)
        return self


class Variant(Paper):
    """One copy of a sitting's paper; every copy of the same exam is a role of one variant."""

    key: Key
    label: Text
    sources: tuple[SourceRole, ...] = Field(min_length=1, max_length=10)
    total_points: Points | None = None
    instructions: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    duration_minutes: Minutes | None = Field(default=None, exclude_if=lambda value: value is None)
    allowed_aids: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    questions: tuple[PastQuestion, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def provenance(self) -> "Variant":
        keys = {item.key for item in self.sources}
        if len(keys) != len(self.sources):
            raise ValueError("A variant lists each source once.")
        if not any(item.role == "paper" for item in self.sources):
            raise ValueError("A variant needs its question paper among its sources.")
        roles = {item.key: item.role for item in self.sources}
        self.check_contexts(keys, {q.context for q in self.questions})
        numbers = [question.number for question in self.questions]
        if len(set(numbers)) != len(numbers):
            raise ValueError("Question numbers repeat within a variant.")
        for question in self.questions:
            blocks = (*question.statement, *(question.solution.blocks if question.solution else ()))
            if question.guidance:
                blocks += tuple(block for step in question.guidance.steps for block in step.blocks)
            if any(not set(block.sources) <= keys for block in blocks):
                raise ValueError("Past statements and solutions cite only their variant's sources.")
            if question.guidance and any(
                not set(step.sources) <= keys for step in question.guidance.steps
            ):
                raise ValueError("Guidance steps cite only their variant's sources.")
            official = question.solution and question.solution.official_source
            if official and roles.get(official) != "official_solution":
                raise ValueError("An official solution must come from an official solution source.")
            if question.marking_basis == "official" and not {
                "official_solution",
                "marking_scheme",
            } & set(roles.values()):
                raise ValueError("Official marking needs a marking scheme or official solution.")
        return self

    @property
    def replayable(self) -> bool:
        return all(question.statement and question.solution for question in self.questions)


class Sitting(Frozen):
    """One real exam, held once, with the variants that record it."""

    key: Key
    label: Text
    held: Held
    kind: Literal["final", "retake", "midterm", "official_mock", "unofficial_mock", "recollection"]
    relevance: Literal["current", "partial", "outdated"] = Field(
        default="current",
        description="How well this exam fits the course as taught now (its topics and format), "
        "never the request's scope: mark questions outside the request `out_of_scope` instead.",
    )
    relevance_note: Text | None = None
    variants: tuple[Variant, ...] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def explained(self) -> "Sitting":
        if (self.relevance != "current") != (self.relevance_note is not None):
            raise ValueError("Explain partial or outdated relevance, and only then.")
        return self


class CompactFormula(Frozen):
    """A cheatsheet formula with every variable's general meaning and the conditions that
    make it hold."""

    latex: Annotated[str, Field(min_length=1, max_length=5000)]
    plain: Text
    # Every variable with its general meaning, listed when the entry is opened.
    symbols: tuple[Symbol, ...] = Field(min_length=1, max_length=20)
    conditions: Text | None = None

    @model_validator(mode="after")
    def compiles(self) -> "CompactFormula":
        compile_latex(self.latex)
        check_meanings(self.symbols, [self.latex], "A cheatsheet formula")
        check_variants([self.latex], [item.symbol for item in self.symbols], "A cheatsheet formula")
        return self


class StudyPassage(Frozen):
    """The keyed Study block that teaches a concept; Recall opens it beside the page."""

    unit: Key
    block: Key


class ExerciseLink(Frozen):
    set: Key
    exercise: Key


class Concept(Frozen):
    """A cheatsheet entry: one line first, the rest behind Expand, in the form its retrieval
    task needs. It compresses Study and links the lesson."""

    key: Key
    topic: Key
    title: Text
    kind: Literal[
        "definition",
        "theorem",
        "formula",
        "algorithm",
        "procedure",
        "fact",
        "distinction",
        "pitfall",
    ]
    tier: Literal["core", "supporting"] = "core"
    # Subsections within the topic, outermost first, so related references sit together.
    path: tuple[Label, ...] = Field(default=(), max_length=2)
    line: Text
    formula: CompactFormula | None = None
    trigger: Text | None = None
    pitfall: Text | None = None
    basis: Literal["tested", "prerequisite", "emphasized", "untested_core"]
    on_map: bool = True
    units: tuple[Key, ...] = Field(default=(), max_length=20)
    passages: tuple[StudyPassage, ...] = Field(default=(), max_length=10)
    exercises: tuple[ExerciseLink, ...] = Field(
        default=(), max_length=10, exclude_if=lambda value: not value
    )
    sources: tuple[SourceVersion, ...] = Field(min_length=1, max_length=20)
    details: tuple[Block, ...] = Field(default=(), max_length=20)
    # The pattern whose workflow is this entry's method; the entry shows that workflow.
    workflow_from: Key | None = None
    symbols: tuple[Symbol, ...] = Field(
        default=(),
        max_length=20,
        description="Every variable in a non-formula entry's maths (line, tables, text), listed "
        "when the entry opens; a formula entry lists them with its formula.",
    )

    @model_validator(mode="after")
    def cited(self) -> "Concept":
        keys = {item.key for item in self.sources}
        if any(not set(block.sources) <= keys for block in self.details):
            raise ValueError("Concept details cite only the concept's sources.")
        if any(passage.unit not in self.units for passage in self.passages):
            raise ValueError("A concept's passages come from the units it names.")
        if self.kind == "formula" and self.formula is None:
            raise ValueError("A formula entry carries its formula, with what each variable means.")
        if self.symbols:
            if self.formula is not None:
                raise ValueError("A formula entry lists its meanings with its formula.")
            check_meanings(self.symbols, entry_math(self), "A cheatsheet entry")
        return self


_ENTRY_MATH_SKIP = frozenset({"sources", "key", "symbols"})


def entry_math(concept: "Concept") -> list[str]:
    """Every LaTeX expression an entry shows: its line and its details' text, cells and formulas."""
    found: list[str] = []

    def visit(value: object) -> None:
        if isinstance(value, str):
            found.extend(inline_math(value))
        elif isinstance(value, BaseModel):
            for key in type(value).model_fields:
                if key == "latex":
                    item = getattr(value, key)
                    if isinstance(item, str):
                        found.append(item)
                elif key not in _ENTRY_MATH_SKIP:
                    visit(getattr(value, key))
        elif isinstance(value, dict):
            for key, item in value.items():
                if key == "latex" and isinstance(item, str):
                    found.append(item)
                elif key not in _ENTRY_MATH_SKIP:
                    visit(item)
        elif isinstance(value, list | tuple):
            for item in value:
                visit(item)

    found.extend(inline_math(concept.line))
    for block in concept.details:
        visit(block)
    return found


class Link(Frozen):
    """An arrow from a foundation (start) to what builds on it (end)."""

    start: Key
    end: Key
    kind: Literal["requires", "derives", "contrasts"]
    note: Text | None = None


class Apply(Frozen):
    """What a workflow step or case applies: the rule in words, the formula, or the code."""

    text: Text | None = Field(
        default=None,
        description="Useful detail beyond the visible workflow line. Do not repeat or "
        "paraphrase the step's do or case's then; omit apply if the line is complete.",
    )
    math: tuple[Annotated[str, Field(min_length=1, max_length=2000)], ...] = Field(
        default=(), max_length=4
    )
    code: Annotated[str, Field(min_length=1, max_length=4000)] | None = None
    language: Annotated[str, Field(min_length=1, max_length=30)] | None = None
    symbols: tuple[Symbol, ...] = Field(
        default=(),
        max_length=12,
        description="What every variable of the applied formula means in this pattern, for a "
        "formula in `math` or inline in `text`; the student opens it in the formula.",
    )

    @model_validator(mode="after")
    def shown(self) -> "Apply":
        if not (self.text or self.math or self.code):
            raise ValueError("An apply shows a rule, a formula or code.")
        if (self.code is None) != (self.language is None):
            raise ValueError("Applied code names its language, and only code does.")
        for line in self.math:
            compile_latex(line)
        inline = re.findall(r"\\\((.+?)\\\)", self.text or "", re.S)
        if self.symbols and not (self.math or inline):
            raise ValueError("Only an applied formula lists variables.")
        check_meanings(self.symbols, [*self.math, *inline], "An applied formula")
        return self


class Case(Frozen):
    """One branch of a decision step: what the student sees, then the move it calls for."""

    when: Text
    then: Text
    apply: Apply | None = None


class PatternStep(Frozen):
    """One action of the workflow; a step that computes shows its formula under `apply`, a
    decision step lists its cases."""

    do: Text
    why: Text | None = None
    apply: Apply | None = None
    # A decision step: the method forks here, and each case names the next move.
    cases: tuple[Case, ...] = Field(default=(), max_length=6)

    @model_validator(mode="after")
    def decision(self) -> "PatternStep":
        if len(self.cases) == 1:
            raise ValueError("A decision step lists at least two cases.")
        return self


class CaseRef(Frozen):
    """A case of a decision step: workflow step `step` and its case `case` (both 1-based)."""

    step: int = Field(ge=1, le=40)
    case: int = Field(ge=1, le=6)


class Pitfall(Frozen):
    """A mistake that costs marks: the task moment it happens in, the wrong working, its
    correction and the rule it breaks."""

    # Where in a task the student meets it ("Turning the amplitude after k iterations into a
    # probability"), so the wrong line reads as something they would write there.
    situation: Text
    wrong: Text
    right: Text
    why: Text
    step: int | None = Field(default=None, ge=1, le=40)


class DrillItem(Frozen):
    """A practice item attempted without help, in a new setting; its optional guide opens
    one move at a time."""

    key: Key
    prompt: Text
    blocks: tuple[Block, ...] = Field(default=(), max_length=20)
    prose_reason: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    check: Check | None = None
    explanation: Text
    # A full problem shows its worked solution; the cases it practises are never shown.
    solution: tuple[Block, ...] = Field(default=(), max_length=10)
    # Optional help stays hidden while the student attempts the complete problem.
    guide: tuple["GuidedStep", ...] = Field(
        default=(), max_length=40, exclude_if=lambda value: not value
    )
    cases: tuple[CaseRef, ...] = Field(default=(), max_length=6)

    @model_validator(mode="after")
    def shown(self) -> "DrillItem":
        if not self.prose_reason and not has_visual(self.blocks):
            raise ValueError(f"Drill {self.key} needs {VISUAL_RULE}.")
        return self


class GuidedStep(Frozen):
    """One move of the worked practice: applies workflow step `step` (1-based)."""

    step: int = Field(ge=1, le=40)
    prompt: Text
    hint: Text | None = None
    code: tuple[CodeRef, ...] = Field(default=(), max_length=3)
    check: Check | None = None
    answer: tuple[Block, ...] = Field(min_length=1, max_length=10)
    # The sub-question this step belongs to, when one example covers cases as parts.
    part: Key | None = None
    # On a decision step: the case that applies, and for every case why it does or does not.
    case: int | None = Field(default=None, ge=1, le=6)
    case_options: Literal["when", "then"] = Field(
        default="when",
        exclude_if=lambda value: value == "when",
        description="Show the workflow conditions (when) or, if the question already "
        "names the condition, ask for the next move and show the actions (then). "
        "Keep case and case_feedback in workflow order.",
    )
    case_feedback: tuple[Text, ...] = Field(default=(), max_length=6)

    @model_validator(mode="after")
    def which_case(self) -> "GuidedStep":
        if self.case_options == "then" and self.case is None:
            raise ValueError("A choice of workflow actions needs a case and feedback.")
        if (self.case is None) != (not self.case_feedback):
            raise ValueError("A which-case step gives its case and feedback for every case.")
        if self.case is not None and self.check is not None:
            raise ValueError("A which-case step asks only which case applies; it has no check.")
        return self

    def check_options(self, cases: tuple[Case, ...]) -> None:
        if self.case_options == "then" and len({" ".join(c.then.split()) for c in cases}) != len(
            cases
        ):
            raise ValueError("Choosing the next move needs distinct actions in the workflow cases.")


def answer_blocks(check: Check | None) -> tuple[Block, ...]:
    """The blocks a self-check's model answer shows, which cite sources like any content."""
    answer = check.model_answer if check and check.kind == "self_check" else ()
    return answer if isinstance(answer, tuple) else ()


class PatternExample(Frozen):
    """Worked practice: a question solved through every workflow step in order, each step
    with its worked answer."""

    prose_reason: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    question: Key | None = None
    blocks: tuple[Block, ...] = Field(default=(), max_length=20)
    solution: WorkedSolution | None = None
    steps: tuple[GuidedStep, ...] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def one_form(self) -> "PatternExample":
        authored = bool(self.blocks) and self.solution is not None
        if (self.question is None) != authored or (
            self.question and (self.blocks or self.solution)
        ):
            raise ValueError(
                "An example is a past question key or authored blocks with a solution."
            )
        if self.blocks and not self.prose_reason and not has_visual(self.blocks):
            raise ValueError(f"A worked practice question needs {VISUAL_RULE}.")
        return self

    def blocks_cited(self) -> tuple[Block, ...]:
        return (
            *self.blocks,
            *(self.solution.blocks if self.solution else ()),
            *(block for step in self.steps for block in (*step.answer, *answer_blocks(step.check))),
        )


class Pattern(Frozen):
    """A transferable way to solve a family of exam questions: cues from the question text,
    a workflow, pitfalls, worked practice and a drill. It never re-teaches a concept."""

    key: Key
    topic: Key
    title: Text
    summary: Text
    cues: tuple[Text, ...] = Field(min_length=1, max_length=12)
    workflow: tuple[PatternStep, ...] = Field(min_length=1, max_length=40)
    marking: tuple[Text, ...] = Field(default=(), max_length=20)
    marking_basis: Literal["official", "inferred"] | None = None
    pitfalls: tuple[Pitfall, ...] = Field(default=(), max_length=20)
    variations: tuple[Text, ...] = Field(default=(), max_length=20)
    concepts: tuple[Key, ...] = Field(min_length=1, max_length=30)
    sources: tuple[SourceVersion, ...] = Field(min_length=1, max_length=30)
    examples: tuple[PatternExample, ...] = Field(min_length=1, max_length=6)
    drill: tuple[DrillItem, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def cited(self) -> "Pattern":
        keys = {item.key for item in self.sources}
        blocks = (
            *(block for example in self.examples for block in example.blocks_cited()),
            *(
                block
                for item in self.drill
                for block in (
                    *item.blocks,
                    *item.solution,
                    *answer_blocks(item.check),
                    *(b for s in item.guide for b in (*s.answer, *answer_blocks(s.check))),
                )
            ),
        )
        if any(not set(block.sources) <= keys for block in blocks):
            raise ValueError("Pattern content cites only the pattern's sources.")
        official = {e.solution.official_source for e in self.examples if e.solution}
        if not official - {None} <= keys:
            raise ValueError(
                "A worked example's official solution is one of the pattern's sources."
            )
        if bool(self.marking) != (self.marking_basis is not None):
            raise ValueError("Marking points declare whether they are official or inferred.")
        if len({item.key for item in self.drill}) != len(self.drill):
            raise ValueError("Drill keys repeat within a pattern.")
        if any(p.step is not None and p.step > len(self.workflow) for p in self.pitfalls):
            raise ValueError("A pitfall names a step of the workflow.")
        for item in self.drill:
            files = project_files(item.blocks)
            for step in item.guide:
                if step.step > len(self.workflow):
                    raise ValueError(f"Drill {item.key}: a guide names a missing workflow step.")
                cases = self.workflow[step.step - 1].cases
                step.check_options(cases)
                if step.case and (step.case > len(cases) or len(step.case_feedback) != len(cases)):
                    raise ValueError(
                        f"Drill {item.key}: a guide gives feedback for its workflow cases."
                    )
                check_code_refs(files, step.code)
                if step.check and step.check.kind == "self_check" and step.check.file:
                    check_target_file(files, step.check.file)
        self._cases_covered()
        self._applied_formulas_explained()
        return self

    def _applied_formulas_explained(self) -> None:
        # A meaning given once in the pattern serves every formula that uses the variable.
        meanings: list[str] = []
        for step in self.workflow:
            for apply in (step.apply, *(case.apply for case in step.cases)):
                if apply and apply.symbols:
                    meanings.extend(item.symbol for item in apply.symbols)
        blocks = (
            *(block for example in self.examples for block in example.blocks_cited()),
            *(
                block
                for item in self.drill
                for block in (
                    *item.blocks,
                    *item.solution,
                    *answer_blocks(item.check),
                    *(b for s in item.guide for b in (*s.answer, *answer_blocks(s.check))),
                )
            ),
        )
        for block in blocks:
            if isinstance(block, DerivationBlock):
                meanings.extend(item.symbol for item in block.symbols)
            elif isinstance(block, WalkthroughBlock) and isinstance(block.stage, FormulaStage):
                meanings.extend(item.symbol for item in block.stage.symbols)
        for number, step in enumerate(self.workflow, 1):
            for apply in (step.apply, *(case.apply for case in step.cases)):
                if (
                    apply
                    and apply.math
                    and not any(
                        symbol_occurs(line, symbol) for line in apply.math for symbol in meanings
                    )
                ):
                    raise ValueError(
                        f"Step {number}: an applied formula gives the meaning of its variables "
                        "(`symbols`), on it or elsewhere in the pattern."
                    )
                if apply:
                    check_variants(apply.math, meanings, f"Step {number}: an applied formula")

    def decision_cases(self) -> set[tuple[int, int]]:
        """Every (workflow step, case) a student must be able to tell apart, 1-based."""
        return {
            (number, case)
            for number, step in enumerate(self.workflow, 1)
            for case in range(1, len(step.cases) + 1)
        }

    def _cases_covered(self) -> None:
        # Every case is worked once with steps (the examples) and once without (the drill).
        workflow = list(range(1, len(self.workflow) + 1))
        required = self.decision_cases()
        guided: set[tuple[int, int]] = set()
        for number, example in enumerate(self.examples, 1):
            runs: dict[str | None, list[GuidedStep]] = {}
            for step in example.steps:
                if runs and step.part != list(runs)[-1] and step.part in runs:
                    raise ValueError(f"Example {number}: each part's steps stay together.")
                runs.setdefault(step.part, []).append(step)
            if None in runs and len(runs) > 1:
                raise ValueError(f"Example {number}: with parts, every step names its part.")
            new = set()
            for part, steps in runs.items():
                where = f"Example {number}" + (f", part {part}" if part else "")
                applied = [step.step for step in steps]
                if applied != sorted(applied) or sorted(set(applied)) != workflow:
                    raise ValueError(
                        f"{where} applies every workflow step, in order "
                        f"(steps 1-{len(self.workflow)})."
                    )
                for index, step in enumerate(steps):
                    cases = self.workflow[step.step - 1].cases
                    step.check_options(cases)
                    first = bool(cases) and step.step not in applied[:index]
                    if not first and step.case is not None:
                        raise ValueError(f"{where}: only a decision step asks which case applies.")
                    if first and (step.case is None or step.case > len(cases)):
                        raise ValueError(
                            f"{where}: step {step.step} asks which of its {len(cases)} cases "
                            "applies."
                        )
                    if first and len(step.case_feedback) != len(cases):
                        raise ValueError(f"{where}: give feedback for every case.")
                    if first:
                        new.add((step.step, step.case))
            if not required and number > 1:
                raise ValueError("A pattern without a decision step has one example.")
            if required and not new - guided:
                raise ValueError(f"Example {number} covers no case an earlier example left open.")
            guided |= new
        practised = {(ref.step, ref.case) for item in self.drill for ref in item.cases}
        if practised - required:
            raise ValueError("A drill item names a case its workflow does not have.")
        for label, covered in (("examples", guided), ("drill", practised)):
            if missing := sorted(required - covered):
                step, case = missing[0]
                raise ValueError(f"Step {step} case {case} is missing from the {label}.")


class MockQuestion(PaperQuestion):
    """A forecast question: a named variant of past questions or an untested core idea, with
    its marking criteria."""

    key: Key
    number: Annotated[str, Field(min_length=1, max_length=20)]
    points: Points
    format: QuestionFormat
    patterns: tuple[Key, ...] = Field(default=(), max_length=3)
    concepts: tuple[Key, ...] = Field(min_length=1, max_length=12)
    novelty: Literal["variant", "untested"]
    varies_from: tuple[Key, ...] = Field(default=(), max_length=10)
    change: (
        Literal[
            "scenario", "cue", "constraint", "representation", "combination", "reversal", "scale"
        ]
        | None
    ) = None
    change_note: Text | None = None
    statement: tuple[Block, ...] = Field(min_length=1, max_length=40)
    parts: tuple[Text, ...] = Field(default=(), max_length=30)
    marking: tuple[Criterion, ...] = Field(min_length=1, max_length=20)
    check: Check | None = Field(default=None, exclude_if=lambda value: value is None)
    guidance: PastGuidance | None = Field(default=None, exclude_if=lambda value: value is None)
    prose_reason: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    part_checks: tuple[Check | None, ...] = Field(
        default=(), max_length=30, exclude_if=lambda value: not value
    )
    minutes: Minutes
    difficulty: int = Field(ge=1, le=3)
    solution: WorkedSolution

    @model_validator(mode="after")
    def novel(self) -> "MockQuestion":
        self.check_options(self.check)
        variant = self.novelty == "variant"
        if variant != bool(self.varies_from) or variant != (
            self.change is not None and self.change_note is not None
        ):
            raise ValueError(
                "A variant names its past questions and what changed; untested does not."
            )
        if variant and not self.patterns:
            raise ValueError("A variant shares a pattern with the past questions it varies.")
        if self.part_checks and (
            len(self.part_checks) != len(self.parts) or self.check or self.printed_options
        ):
            raise ValueError(
                "Give each part a check or null, without a second question-level response."
            )
        if self.parts:
            labels = [
                re.sub(r"[().\s]", "", a.label or "").casefold() for a in self.solution.answers
            ]
            if len(set(labels)) != len(labels):
                raise ValueError("Give every part a distinct answer label.")
            for part, label in zip(self.parts, labels, strict=False):
                prefix = re.match(r"^\(?([a-zA-Z]|\d+)[.)]\s+", part)
                if prefix and prefix[1].casefold() != label:
                    raise ValueError(
                        f"Answer labels must follow the printed parts in order ({prefix[1]})."
                    )
        if not self.context and not self.prose_reason and not has_visual(self.statement):
            raise ValueError(f"Practice question {self.key} needs {VISUAL_RULE}.")
        if self.parts and len(self.solution.answers) != len(self.parts):
            raise ValueError(f"Practice question {self.key}: give one answer per part, in order.")
        _check_marking(self.marking, self.points)
        return self


class Mock(Paper):
    """An authored set: kind selects a timed mock exam or untimed additional practice."""

    key: Key
    title: Text
    kind: Literal["exam", "practice"] = "exam"
    duration_minutes: Minutes | None = None
    instructions: Text | None = Field(
        default=None,
        description="A mock exam's cover rule: what to answer and how. The app already shows "
        "its time, points and aids. A practice set has none; its questions speak for "
        "themselves.",
    )
    sources: tuple[SourceVersion, ...] = Field(min_length=1, max_length=30)
    questions: tuple[MockQuestion, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def cited(self) -> "Mock":
        if self.kind == "exam" and self.duration_minutes is None:
            raise ValueError("A mock exam requires duration_minutes.")
        if self.kind == "exam" and not self.instructions:
            raise ValueError("A mock exam requires its cover instructions.")
        if self.kind == "practice" and self.instructions:
            raise ValueError(
                "A practice set has no instructions: a line that describes the set or tells "
                "the student how to work teaches nothing. Remove `instructions`."
            )
        keys = {item.key for item in self.sources}
        self.check_contexts(keys, {q.context for q in self.questions})
        for question in self.questions:
            shown = (*self.shared(question.context), *question.statement)
            if not has_visual(shown) and not question.prose_reason:
                raise ValueError(f"Practice question {question.key} needs {VISUAL_RULE}.")
            blocks = (*shown, *question.solution.blocks)
            if question.guidance:
                check_steps_against_files(shown, question.guidance.steps)
                blocks += tuple(block for step in question.guidance.steps for block in step.blocks)
                if any(not set(step.sources) <= keys for step in question.guidance.steps):
                    raise ValueError("Practice guidance must cite the exam's sources.")
            if any(not set(block.sources) <= keys for block in blocks):
                raise ValueError("Practice exam content cites only the exam's sources.")
            if question.solution.official_source:
                raise ValueError("Forecast solutions are authored, never official.")
        if len({item.number for item in self.questions}) != len(self.questions):
            raise ValueError("Question numbers repeat within a practice exam.")
        return self

    @property
    def points(self) -> float:
        return sum(question.points for question in self.questions)


def block_text(blocks: tuple[Block, ...]) -> str:
    """Plain words of safe blocks, for similarity checks; titles are excluded."""
    parts: list[str] = []
    for block in blocks:
        match block.kind:
            case "text":
                parts.extend((*block.paragraphs, *block.steps, *block.points))
            case "formula":
                parts.append(block.plain)
            case "table":
                parts.extend(cell for row in block.rows for cell in row)
            case "code":
                parts.append(block.code)
            case "diagram" | "plot":
                parts.append(block.description)
            case "uml":
                parts.append(block.description)
                parts.extend(
                    item.name for item in (*block.classes, *block.participants, *block.states)
                )
                parts.extend(item.text for item in block.messages)
            case "files":
                parts.extend(item.code for item in block.files)
            case "figure":
                parts.extend((block.alt, block.caption or ""))
            case "tree":
                parts.append(block.description or "")
                parts.extend(f"{item.label} {item.note}" for item, _ in tree_nodes(block.root))
    return " ".join(parts)


_WORD = re.compile(r"[^\W_]+")


def shingles(text: str, size: int = 5) -> frozenset[str]:
    words = _WORD.findall(text.casefold())
    if len(words) < size:
        return frozenset({" ".join(words)} if words else ())
    return frozenset(
        " ".join(words[index : index + size]) for index in range(len(words) - size + 1)
    )


def similarity(own: frozenset[str], past: frozenset[str]) -> float:
    """Share of a past statement's word sequences that reappear in a new one.

    Measured against the past statement alone, so text, code or tables added around a
    copied question cannot dilute it.
    """
    if not own or not past:
        return 0.0
    return len(own & past) / len(past)


class ExamContent(Frozen):
    """The Exam workspace: profile, sittings, cheatsheet concepts and map links, patterns
    and forecast exams."""

    schema_version: Literal[1] = 1
    course_key: Key
    profile: ExamProfile | None = None
    topics: tuple[Topic, ...] = Field(default=(), max_length=40)
    sittings: tuple[Sitting, ...] = Field(default=(), max_length=60)
    concepts: tuple[Concept, ...] = Field(default=(), max_length=400)
    links: tuple[Link, ...] = Field(default=(), max_length=1200)
    patterns: tuple[Pattern, ...] = Field(default=(), max_length=120)
    mocks: tuple[Mock, ...] = Field(default=(), max_length=20)

    @model_validator(mode="after")
    def consistent(self) -> "ExamContent":
        if not (self.sittings or self.concepts or self.patterns or self.mocks):
            raise ValueError("Exam needs past exams, cheatsheet concepts, patterns or mocks.")
        # Independent checks all run, so one lint shows every problem instead of the first.
        problems = []
        for check in (
            self._unique,
            self._references,
            self._source_versions,
            self._documents,
            self._links,
            self._basis_and_novelty,
        ):
            try:
                check()
            except ValueError as error:
                problems.append(str(error))
        if problems:
            raise ValueError(" ".join(problems))
        return self

    def past_questions(self) -> dict[str, tuple[Sitting, Variant, PastQuestion]]:
        return {
            question.key: (sitting, variant, question)
            for sitting in self.sittings
            for variant in sitting.variants
            for question in variant.questions
        }

    def concept_coverage(self) -> dict[str, set[str]]:
        """Considered sittings in which each concept was tested by a classified question."""
        covered: dict[str, set[str]] = defaultdict(set)
        for sitting, _, question in self.past_questions().values():
            if sitting.relevance in CONSIDERED and question.status == "classified":
                for concept in question.concepts:
                    covered[concept].add(sitting.key)
        return covered

    def _unique(self) -> None:
        groups = {
            "topic": [item.key for item in self.topics],
            "sitting": [item.key for item in self.sittings],
            "variant": [v.key for s in self.sittings for v in s.variants],
            "past question": [
                q.key for s in self.sittings for v in s.variants for q in v.questions
            ],
            "concept": [item.key for item in self.concepts],
            "pattern": [item.key for item in self.patterns],
            "practice exam": [item.key for item in self.mocks],
            "practice question": [q.key for m in self.mocks for q in m.questions],
        }
        for name, keys in groups.items():
            if len(set(keys)) != len(keys):
                raise ValueError(f"Each {name} key must be unique.")

    def _references(self) -> None:
        topics = {item.key for item in self.topics}
        concepts = {item.key for item in self.concepts}
        patterns = {item.key for item in self.patterns}
        past = self.past_questions()
        if any(item.topic not in topics for item in (*self.concepts, *self.patterns)):
            raise ValueError("Concepts and patterns must belong to a declared topic.")
        for _, _, question in past.values():
            if not set(question.patterns) <= patterns or not set(question.concepts) <= concepts:
                raise ValueError(
                    f"Past question {question.key} references an unknown pattern or concept."
                )
        for _, variant, question in past.values():
            if question.guidance:
                check_steps_against_files(
                    (*variant.shared(question.context), *question.statement),
                    question.guidance.steps,
                )
        listed = {pattern.key: pattern.concepts for pattern in self.patterns}
        for concept in self.concepts:
            if concept.workflow_from and concept.key not in listed.get(concept.workflow_from, ()):
                raise ValueError(
                    f"Concept {concept.key} shows the workflow of a pattern that does not list it."
                )
        for pattern in self.patterns:
            if not set(pattern.concepts) <= concepts:
                raise ValueError(f"Pattern {pattern.key} references an unknown concept.")
            for example in pattern.examples:
                self._check_example(pattern.key, example, past)
        for mock in self.mocks:
            for question in mock.questions:
                if not set(question.patterns) <= patterns or not set(question.concepts) <= concepts:
                    raise ValueError(
                        f"Practice question {question.key} references an unknown pattern or "
                        "concept."
                    )
                for key in question.varies_from:
                    found = past.get(key)
                    if found is None or not set(found[2].patterns) & set(question.patterns):
                        raise ValueError(
                            f"Practice question {question.key} must vary a past question of the "
                            "same pattern."
                        )

    @staticmethod
    def _check_example(pattern: str, example: PatternExample, past: dict) -> None:
        shown = example.blocks
        if example.question in past:
            _, variant, question = past[example.question]
            shown = (*variant.shared(question.context), *question.statement)
        files = project_files(shown)
        for step in example.steps:
            check_code_refs(files, step.code)
            if step.check and step.check.kind == "self_check" and step.check.file:
                check_target_file(files, step.check.file)
        if example.question:
            found = past.get(example.question)
            if found is None or not (found[2].statement and found[2].solution):
                raise ValueError(
                    f"Pattern {pattern} shows a past question without a stored statement "
                    "and solution."
                )
            if pattern not in found[2].patterns:
                raise ValueError(f"Pattern {pattern} shows a question of another pattern.")
            # A printed question stays as printed; the worked steps add the picture.
            answers = tuple(block for step in example.steps for block in step.answer)
            if not example.prose_reason and not has_visual(shown) and not has_visual(answers):
                raise ValueError(
                    f"Pattern {pattern}: a worked step needs {VISUAL_RULE}, because "
                    "the past question is text only."
                )

    def _source_versions(self) -> None:
        versions: dict[str, str] = {}
        cited = [
            *(self.profile.sources if self.profile else ()),
            *(
                source
                for item in (*self.concepts, *self.patterns, *self.mocks)
                for source in item.sources
            ),
            *(source for s in self.sittings for v in s.variants for source in v.sources),
        ]
        for source in cited:
            if versions.setdefault(source.key, source.sha256) != source.sha256:
                raise ValueError(f"Source {source.key} has conflicting versions.")

    def _documents(self) -> None:
        # One document belongs to one sitting unless disjoint page ranges split a bundle.
        uses: dict[str, list[tuple[str, tuple[int, int] | None]]] = defaultdict(list)
        for sitting in self.sittings:
            for variant in sitting.variants:
                for source in variant.sources:
                    span = source.page_span()
                    uses[f"key:{source.key}"].append((sitting.key, span))
                    uses[f"sha:{source.sha256}"].append((sitting.key, span))
        for identity, entries in uses.items():
            sittings = {sitting for sitting, _ in entries}
            if len(sittings) < 2:
                continue
            if any(span is None for _, span in entries):
                label = identity.split(":", 1)[1][:16]
                raise ValueError(
                    f"Document {label} appears in several sittings; give each its page range."
                )
            for left_index, (left_sitting, left) in enumerate(entries):
                for right_sitting, right in entries[left_index + 1 :]:
                    if (
                        left_sitting != right_sitting
                        and left[0] <= right[1]
                        and right[0] <= left[1]
                    ):
                        raise ValueError("Page ranges of one document overlap across sittings.")

    def _links(self) -> None:
        concepts = {item.key for item in self.concepts}
        seen: set[tuple[str, str, str]] = set()
        graph: dict[str, set[str]] = defaultdict(set)
        for link in self.links:
            if link.start not in concepts or link.end not in concepts:
                raise ValueError("Links connect declared concepts.")
            if link.start == link.end:
                raise ValueError("A concept cannot link to itself.")
            pair = (
                (link.kind, *sorted((link.start, link.end)))
                if link.kind == "contrasts"
                else (link.kind, link.start, link.end)
            )
            if pair in seen:
                raise ValueError("Each link appears once.")
            seen.add(pair)
            if link.kind != "contrasts":
                graph[link.start].add(link.end)
        state: dict[str, int] = {}
        path: list[str] = []

        def visit(node: str) -> None:
            state[node] = 1
            path.append(node)
            for following in sorted(graph[node]):
                if state.get(following) == 1:
                    cycle = path[path.index(following) :] + [following]
                    raise ValueError("Prerequisite links form a cycle: " + " -> ".join(cycle))
                if following not in state:
                    visit(following)
            path.pop()
            state[node] = 2

        for node in sorted(graph):
            if node not in state:
                visit(node)
        if sum(item.on_map for item in self.concepts) > 200:
            raise ValueError("The map can show at most 200 concepts.")

    def _basis_and_novelty(self) -> None:
        coverage = self.concept_coverage()
        tested = {item.key for item in self.concepts if item.basis == "tested"}
        wrong = [
            f"Concept {concept.key} is marked tested but no current past question tests it."
            for concept in self.concepts
            if concept.basis == "tested" and not coverage.get(concept.key)
        ] + [
            f"Concept {concept.key} is marked untested but past questions test it."
            for concept in self.concepts
            if concept.basis == "untested_core" and coverage.get(concept.key)
        ]
        if wrong:
            raise ValueError(" ".join(wrong))
        # Concepts that can reach a tested one: one reverse breadth-first search.
        preceding: dict[str, set[str]] = defaultdict(set)
        for link in self.links:
            if link.kind != "contrasts":
                preceding[link.end].add(link.start)
        supports, queue = set(), list(tested)
        while queue:
            for earlier in preceding[queue.pop()]:
                if earlier not in supports:
                    supports.add(earlier)
                    queue.append(earlier)
        for concept in self.concepts:
            if concept.basis == "prerequisite" and concept.key not in supports:
                raise ValueError(
                    f"Prerequisite {concept.key} must link to a tested concept it supports."
                )
        past_texts = {
            key: shingles(block_text(question.statement))
            for key, (_, _, question) in self.past_questions().items()
            if question.statement
        }
        for mock in self.mocks:
            for question in mock.questions:
                if question.novelty == "untested" and all(
                    coverage.get(concept) for concept in question.concepts
                ):
                    raise ValueError(
                        f"Practice question {question.key} is marked untested but past exams test "
                        "all its concepts."
                    )
                own = shingles(block_text(question.statement))
                own_len = len(own)
                for key, text in past_texts.items():
                    if not own_len or not text or own_len / len(text) < NEAR_VERBATIM:
                        continue
                    if similarity(own, text) >= NEAR_VERBATIM:
                        raise ValueError(
                            f"Practice question {question.key} nearly copies past question {key}; "
                            "write a genuine variant."
                        )


def _revision(value: object) -> str:
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def concept_revision(concept: Concept) -> str:
    """Know/review marks survive edits to details, sources and links."""
    return _revision(concept.model_dump(mode="json", include={"key", "line", "formula", "trigger"}))


def pattern_revision(pattern: Pattern) -> str:
    return _revision(pattern.model_dump(mode="json", exclude={"sources", "title", "topic"}))


def mock_revision(mock: Mock) -> str:
    return _revision(mock.model_dump(mode="json", exclude={"sources", "title"}))


def variant_revision(variant: Variant) -> str:
    return _revision(variant.model_dump(mode="json", exclude={"sources", "label"}))
