"""The review loop: a fixed scope, rounds of fresh checking, a computed gate and a scorecard.

Round 1 asks every applicable check of every item; later rounds ask only what changed, the
fixes to verify and the dependents a change reaches, so each round costs less than the last.
"""

import datetime
import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass, field, replace
from functools import cache, wraps
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Concatenate, Final, Literal

from filelock import FileLock
from pydantic import Field, JsonValue, ValidationError

from tum_mcp.course.checks.plans import plan_problems, read_plan
from tum_mcp.course.checks.preparation import PreparedScope, Readiness, assess
from tum_mcp.course.project.store import (
    Write,
    apply,
    confined,
    load_state,
    private_name,
    private_path,
    read_bytes,
)
from tum_mcp.course.review import registry
from tum_mcp.course.review.items import ReviewItem, collect, course_item, digest, resolve_item
from tum_mcp.course.review.ledger import (
    LIVE,
    ClosestCall,
    Finding,
    ItemRecord,
    RoundEntry,
    Ruling,
    Verdict,
    read_record,
    record_write,
)
from tum_mcp.course.review.models import (
    COURSE_WIDE_FLAGS,
    INVARIANT_FLAGS,
    RULED_FLAGS,
    VisualReview,
    _flagged_items,
    _plain,
)
from tum_mcp.course.sources.digests import definition_flags
from tum_mcp.errors import CampusError, Code
from tum_mcp.settings import Frozen

if TYPE_CHECKING:
    from tum_mcp.course.app.browser_evidence import BrowserBuild, BrowserReceipt
    from tum_mcp.course.checks.links import Linkable
    from tum_mcp.course.checks.plans import CoverageReader, NeedTargets, Plan
    from tum_mcp.course.content.exam import ExamContent
    from tum_mcp.course.content.exercises import ExerciseContent
    from tum_mcp.course.content.study import StudyContent
    from tum_mcp.course.content.terms import TermList
    from tum_mcp.course.lecture.content import LectureContent
    from tum_mcp.course.ledger.coverage import CoverageLedger
    from tum_mcp.course.media.inventory import MediaInventory
    from tum_mcp.course.project.models import StudyState

DEFAULT_ROUNDS: Final = 1
MAX_ROUNDS: Final = 20
PACKET_CHARS = 60_000
# One checker reply must hold a quoted verdict per check: trial checkers completed packets of
# up to about 100 short verdicts and gave up on 100 to 312 long ones. A study lesson's checks
# carry quoted evidence and visual scores; in the ce7 pilot one lesson of about 72 tasks never
# got past 9 verdicts, so a packet (or one lesson's batch) asks for at most 30.
PACKET_VERDICTS = 30
GATED = ("correctness", "coverage")
REPAIR_GUIDANCE = (
    "This is a verify packet. For an item marked `full_item`, read all its passages and "
    "cited sources and judge each assigned check on the full item. "
    "For other items, `changed` lists the blocks edited since the earlier review. "
    "Judge each listed check on the changed blocks and how they fit the surrounding "
    "passages; read the rest as context, "
    "not for a second review. "
    "Read every changed block against its cited source pages and the reference selection. "
    "A finding demanding an added worked example must name the decision the existing runs "
    "cannot show; otherwise it is not a defect."
)


class RoundLog(Frozen):
    round: int = Field(ge=1)
    started: datetime.datetime
    closed: datetime.datetime | None = None
    packets: tuple[str, ...] = ()
    answered: tuple[str, ...] | None = Field(default=None, exclude_if=lambda value: value is None)
    opened: int = Field(default=0, ge=0)
    resolved: int = Field(default=0, ge=0)
    gate: bool | None = None
    verified: bool = False
    verify_passes: int = Field(default=0, ge=0, le=2)
    verify_fingerprints: dict[str, str] = Field(default_factory=dict)
    fresh_request: bool = Field(default=False, exclude_if=lambda value: not value)

    @property
    def pending_packets(self) -> tuple[str, ...]:
        if self.answered is None:
            return ()
        return tuple(packet for packet in self.packets if packet not in self.answered)


class LoopState(Frozen):
    schema_version: Literal[1] = 1
    budget: int = Field(ge=1, le=MAX_ROUNDS)
    scope: tuple[str, ...] = Field(max_length=5000)
    status: Literal["running", "passed", "budget_spent"] = "running"
    rounds: tuple[RoundLog, ...] = ()
    preparation: PreparedScope | None = Field(default=None, exclude_if=lambda value: value is None)
    batch: PreparedScope | None = Field(default=None, exclude_if=lambda value: value is None)
    batch_contract: str | None = Field(default=None, exclude_if=lambda value: value is None)
    batch_sources: tuple[str, ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    structural_repairs: tuple[dict[str, JsonValue], ...] = Field(
        default=(), exclude_if=lambda value: not value
    )

    @property
    def round(self) -> int:
        return self.rounds[-1].round if self.rounds else 0


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _state_name() -> str:
    return private_name(Path("."), "loop.json")


def read_state(root: Path) -> LoopState | None:
    body = read_bytes(confined(root, _state_name()))
    if body is None:
        return None
    try:
        return LoopState.model_validate_json(body)
    except ValidationError as error:
        if any(
            issue["loc"] == ("budget",) and issue["type"] == "less_than_equal"
            for issue in error.errors(include_input=False)
        ):
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"The saved review exceeds {MAX_ROUNDS} rounds. Preserve loop.json and its "
                "history, then restore the last valid review state from a trusted backup.",
            ) from None
        raise CampusError(Code.INVALID_RESPONSE, "The review loop state needs review.") from None


def _state_write(root: Path, state: LoopState) -> Write:
    name = _state_name()
    return Write(name, read_bytes(confined(root, name)), state.model_dump_json(indent=2).encode())


class _UnsetType:
    pass


_UNSET = _UnsetType()


@dataclass
class Context:
    root: Path
    items: dict[str, ReviewItem]
    flags: list[dict[str, JsonValue]]
    visuals: dict[str, list[str]]
    media_passed: bool = True
    media: dict[str, JsonValue] = field(default_factory=dict)
    records: dict[str, ItemRecord] = field(default_factory=dict)
    flags_by_item: dict[str, list[dict[str, JsonValue]]] = field(default_factory=dict)
    answer_keys: list[dict[str, JsonValue]] = field(default_factory=list)
    preparation: Readiness | None = None
    pending_packets: dict[str, list[str]] = field(default_factory=dict)
    # Request-local preloaded models and lazy caches (never shared across CLI calls).
    state: "StudyState | None" = None
    content: "StudyContent | None" = None
    exercises: "ExerciseContent | None" = None
    exam: "ExamContent | None" = None
    lectures: "LectureContent | None" = None
    ledger: "CoverageLedger | None" = None
    terms: "TermList | None" = None
    models_loaded: bool = False
    file_digests: dict[Path, str] = field(default_factory=dict)
    plans: dict[str, "Plan | None"] = field(default_factory=dict)
    unit_dumps: dict[str, dict] = field(default_factory=dict)
    exercise_dumps: dict[tuple[str, str], dict] = field(default_factory=dict)
    pattern_dumps: dict[str, dict] = field(default_factory=dict)
    _loaded_models: set[str] = field(default_factory=set, repr=False)
    _data_bytes: bytes | None = field(default=None, repr=False)
    _built_matches_data: bool | None = field(default=None, repr=False)
    _browser_id: "BrowserBuild | None" = field(default=None, repr=False)
    _browser_id_loaded: bool = field(default=False, repr=False)
    _browser_receipt: "BrowserReceipt | None" = field(default=None, repr=False)
    _browser_receipt_loaded: bool = field(default=False, repr=False)
    _stale_units: frozenset[str] | None = field(default=None, repr=False)
    _stale_exercises: frozenset[str] | None = field(default=None, repr=False)
    _stale_lectures: frozenset[str] | None = field(default=None, repr=False)
    _undecided: "list[Linkable] | None" = field(default=None, repr=False)
    _need_targets: "NeedTargets | None" = field(default=None, repr=False)
    _coverage_reader: "CoverageReader | None" = field(default=None, repr=False)

    def record(self, key: str) -> ItemRecord:
        if key not in self.records:
            self.records[key] = read_record(self.root, key)
        return self.records[key]

    def get_state(self) -> "StudyState":
        if self.state is None:
            self.state = load_state(self.root)
        return self.state

    def get_content(self) -> "StudyContent | None":
        if not self.models_loaded and "content" not in self._loaded_models:
            from tum_mcp.course.app.build import read_content
            from tum_mcp.course.content.store import present

            self.content = read_content(self.root) if present(self.root, "study") else None
            self._loaded_models.add("content")
        return self.content

    def get_exercises(self) -> "ExerciseContent | None":
        if not self.models_loaded and "exercises" not in self._loaded_models:
            from tum_mcp.course.content.exercise_data import read_exercises

            self.exercises = read_exercises(self.root)
            self._loaded_models.add("exercises")
        return self.exercises

    def get_exam(self) -> "ExamContent | None":
        if not self.models_loaded and "exam" not in self._loaded_models:
            from tum_mcp.course.content.exam_data import read_exam

            self.exam = read_exam(self.root)
            self._loaded_models.add("exam")
        return self.exam

    def get_lectures(self) -> "LectureContent | None":
        if not self.models_loaded and "lectures" not in self._loaded_models:
            from tum_mcp.course.lecture.data import read_lectures

            self.lectures = read_lectures(self.root)
            self._loaded_models.add("lectures")
        return self.lectures

    def get_ledger(self) -> "CoverageLedger | None":
        if not self.models_loaded and "ledger" not in self._loaded_models:
            from tum_mcp.course.ledger.coverage import read_ledger

            self.ledger = read_ledger(self.root)
            self._loaded_models.add("ledger")
        return self.ledger

    def plan(self, key: str) -> "Plan | None":
        if key not in self.plans:
            from tum_mcp.course.checks import plans as plan_store

            self.plans[key] = plan_store.read_plan(self.root, key)
        return self.plans[key]

    def current_data_bytes(self) -> bytes:
        if self._data_bytes is None:
            from tum_mcp.course.app.build import current_data

            self._data_bytes = current_data(
                self.root,
                state=self.get_state(),
                content=self.get_content(),
                exercises=self.get_exercises(),
                lectures=self.get_lectures(),
                exam=self.get_exam(),
            )
        return self._data_bytes

    def built_matches_data(self) -> bool:
        if self._built_matches_data is None:
            disk = read_bytes(confined(self.root, "app/data.mjs"))
            self._built_matches_data = disk is not None and disk == self.current_data_bytes()
        return self._built_matches_data

    def browser_receipt(self) -> "BrowserReceipt | None":
        if not self._browser_receipt_loaded:
            from tum_mcp.course.app.browser_evidence import read_receipt

            self._browser_receipt = read_receipt(self.root)
            self._browser_receipt_loaded = True
        return self._browser_receipt

    def stale_units(self) -> frozenset[str]:
        if self._stale_units is None:
            content = self.get_content()
            if content is None:
                self._stale_units = frozenset()
            else:
                from tum_mcp.course.app.build import stale_units

                self._stale_units = frozenset(
                    stale_units(self.root, self.get_state(), content, digests=self.file_digests)
                )
        return self._stale_units

    def stale_exercises(self) -> frozenset[str]:
        if self._stale_exercises is None:
            exercises = self.get_exercises()
            if exercises is None:
                self._stale_exercises = frozenset()
            else:
                from tum_mcp.course.content.exercise_data import stale_exercises

                self._stale_exercises = frozenset(
                    stale_exercises(
                        self.root, self.get_state(), exercises, digests=self.file_digests
                    )
                )
        return self._stale_exercises

    def stale_lectures(self) -> frozenset[str]:
        if self._stale_lectures is None:
            lectures = self.get_lectures()
            if lectures is None:
                self._stale_lectures = frozenset()
            else:
                from tum_mcp.course.lecture.data import stale_lectures

                self._stale_lectures = frozenset(
                    stale_lectures(self.root, self.get_state(), lectures)
                )
        return self._stale_lectures

    def undecided_links(self) -> "list[Linkable]":
        if self._undecided is None:
            from tum_mcp.course.checks.links import undecided

            self._undecided = undecided(
                self.root,
                self.get_content(),
                self.get_exercises(),
                self.get_exam(),
                self.get_lectures(),
            )
        return self._undecided

    def need_targets(self) -> "NeedTargets":
        if self._need_targets is None:
            from tum_mcp.course.checks.plans import need_targets

            self._need_targets = need_targets(
                self.root, content=self.get_content(), has_content=True
            )
        return self._need_targets

    def coverage_reader(self) -> "CoverageReader":
        if self._coverage_reader is None:
            from tum_mcp.course.checks.plans import coverage_reader

            self._coverage_reader = coverage_reader(self.root)
        return self._coverage_reader

    def current_sheets(self) -> dict[str, dict[str, list[str]]]:
        from tum_mcp.course.app.browser_evidence import build_files, pictured

        receipt = self.browser_receipt()
        if receipt is None or not receipt.captures:
            return {}
        try:
            if not self.built_matches_data():
                return {}
            built_pair = (
                (self._browser_id.build, self._browser_id.managed)
                if self._browser_id_loaded and self._browser_id is not None
                else build_files(self.root)
            )
            if built_pair != (receipt.identity.build, receipt.identity.managed):
                return {}
        except CampusError:
            return {}
        sheets: dict[str, dict[str, list[str]]] = {}
        for key, paths in receipt.captures.items():
            if pictured(key) and receipt.evidence(self.root, key):
                _, width, item = key.split("/", 2)
                sheets.setdefault(item, {})[width] = list(paths)
        return sheets


def load(
    root: Path,
    *,
    answer_item: str | None = None,
    focus_lint: bool = False,
    answer_scope: tuple[str, ...] | None = None,
    batch_dependencies: bool = False,
    answer_workspaces: tuple[str, ...] = (),
    include_flags: bool = True,
    include_course_map: bool = True,
    include_media: bool = True,
    run_answers: bool = True,
    state: "StudyState | None" = None,
    content: "StudyContent | None | _UnsetType" = _UNSET,
    exercises: "ExerciseContent | None | _UnsetType" = _UNSET,
    exam: "ExamContent | None | _UnsetType" = _UNSET,
    lectures: "LectureContent | None | _UnsetType" = _UNSET,
    ledger: "CoverageLedger | None | _UnsetType" = _UNSET,
    terms: "TermList | None" = None,
    media_inventory: "MediaInventory | None" = None,
    course_structure: dict[str, JsonValue] | None = None,
    items: dict[str, ReviewItem] | None = None,
    plans: dict[str, "Plan | None"] | None = None,
    unit_dumps: dict[str, dict] | None = None,
    exercise_dumps: dict[tuple[str, str], dict] | None = None,
    pattern_dumps: dict[str, dict] | None = None,
    precomputed_flags: Mapping[str, list[dict[str, JsonValue]]] | None = None,
) -> Context:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.app.visuals import visual_ids
    from tum_mcp.course.checks.answers import verify
    from tum_mcp.course.checks.report import (
        citation_flags,
        exam_block_flags,
        handbook_flags,
        language_flags,
        lecture_flags,
        missing_pair_flags,
        quality_flags,
        term_flags,
    )
    from tum_mcp.course.checks.structure import course_map, forward_terms
    from tum_mcp.course.content.exam_data import (
        exam_item_flags,
        meta_flags,
        practice_flags,
        read_exam,
        retrieval_flags,
        sheet_flags,
    )
    from tum_mcp.course.content.exercise_data import read_exercises
    from tum_mcp.course.content.store import present
    from tum_mcp.course.content.terms import read_terms
    from tum_mcp.course.lecture.data import read_lectures
    from tum_mcp.course.ledger.coverage import read_ledger
    from tum_mcp.course.ledger.coverage import sheet_flags as coverage_flags
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.context import handbook_context
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.review.media import media_report, read_media_reviews

    root = root.expanduser().resolve()
    loaded_state = load_state(root) if state is None else state
    loaded_content = (
        (read_content(root) if present(root, "study") else None)
        if isinstance(content, _UnsetType)
        else content
    )
    loaded_exercises = read_exercises(root) if isinstance(exercises, _UnsetType) else exercises
    loaded_exam = read_exam(root) if isinstance(exam, _UnsetType) else exam
    loaded_lectures = read_lectures(root) if isinstance(lectures, _UnsetType) else lectures
    loaded_ledger = read_ledger(root) if isinstance(ledger, _UnsetType) else ledger
    loaded_terms = read_terms(root) if terms is None else terms
    plan_cache: dict[str, Plan | None] = {} if plans is None else plans
    shared_units: dict[str, dict] = {} if unit_dumps is None else unit_dumps
    shared_exercises: dict[tuple[str, str], dict] = {} if exercise_dumps is None else exercise_dumps
    shared_patterns: dict[str, dict] = {} if pattern_dumps is None else pattern_dumps

    if items is None:
        loaded_items = collect(
            root,
            content=loaded_content,
            exercises=loaded_exercises,
            exam=loaded_exam,
            lectures=loaded_lectures,
            ledger=loaded_ledger,
            terms=loaded_terms,
            plans=plan_cache,
            unit_dumps=shared_units,
            exercise_dumps=shared_exercises,
            pattern_dumps=shared_patterns,
        )
    else:
        loaded_items = dict(items)

    need_media_discovery = include_media or (
        include_course_map and bool(loaded_items) and course_structure is None
    )
    media = (
        media_inventory
        if media_inventory is not None
        else (discover(root, loaded_state, loaded_content) if need_media_discovery else None)
    )
    structure: dict[str, JsonValue] | None = None
    if include_course_map and loaded_items:
        structure = (
            course_structure
            if course_structure is not None
            else course_map(
                loaded_content,
                loaded_exercises,
                loaded_exam,
                loaded_lectures,
                ledger=loaded_ledger,
                media=media.structure if media is not None else None,
            )
        )
        loaded_items["course"] = course_item(structure, str(structure["revision"]))

    undecided_pairs: list[Linkable] | None = None
    flags: list[dict[str, JsonValue]] = []
    if include_flags:
        focus = resolve_item(loaded_items, answer_item) if focus_lint and answer_item else None
        # Some older quality findings use only the last segment. Check every
        # matching owner, even across workspaces. Full review never sets focus.
        if focus and not focus.startswith(("study/", "exercises/")):
            focus = None
        links: list[dict[str, JsonValue]] = []
        if loaded_items:
            # Every exercise, cheatsheet entry, note and unit links each existing workspace or
            # records why none fits; an open decision holds that item's gate.
            from tum_mcp.course.checks.links import undecided

            undecided_pairs = undecided(
                root, loaded_content, loaded_exercises, loaded_exam, loaded_lectures
            )
            links = [
                {
                    "item": pair.item,
                    "flag": "undecided_link",
                    "detail": f"No {pair.target} link and no recorded reason; run tum-mcp study "
                    "links to see candidates, then link it or record why none fits.",
                }
                for pair in undecided_pairs
            ]
        pre = precomputed_flags or {}
        if {"language", "missing_pair", "handbook"} <= pre.keys():
            languages = None
            student_course_lang = None
            handbook_err = None
        else:
            languages, student_course_lang, handbook_err = handbook_context(root)
        if structure is not None and isinstance(
            structure_flags_list := structure.get("flags"), list
        ):
            forward = [
                flag
                for flag in structure_flags_list
                if isinstance(flag, dict) and flag.get("flag") == "forward_term"
            ]
        else:
            forward = forward_terms(loaded_content) if loaded_content else []
        flags = [
            *(
                pre["quality"]
                if "quality" in pre
                else quality_flags(
                    loaded_content,
                    loaded_exercises,
                    root=root,
                    focus_key=focus.rsplit("/", 1)[-1] if focus else None,
                    unit_dumps=shared_units,
                    exercise_dumps=shared_exercises,
                    plans=plan_cache,
                    state=loaded_state,
                )
            ),
            *(
                pre["exam_block"]
                if "exam_block" in pre
                else exam_block_flags(loaded_exam, pattern_dumps=shared_patterns)
            ),
            *(pre["lecture"] if "lecture" in pre else lecture_flags(loaded_lectures)),
            *(
                pre["language"]
                if "language" in pre
                else language_flags(
                    languages or {},
                    loaded_content,
                    loaded_exercises,
                    loaded_exam,
                    unit_dumps=shared_units,
                    exercise_dumps=shared_exercises,
                    pattern_dumps=shared_patterns,
                )
            ),
            *(
                pre["term"]
                if "term" in pre
                else term_flags(
                    loaded_terms, loaded_content, loaded_exercises, loaded_exam, loaded_lectures
                )
            ),
            *(
                pre["missing_pair"]
                if "missing_pair" in pre
                else missing_pair_flags(
                    loaded_terms,
                    languages or {},
                    student_course_lang or (None, None),
                    {
                        "study": loaded_content is not None,
                        "exercises": loaded_exercises is not None,
                        "exam": loaded_exam is not None,
                        "lectures": loaded_lectures is not None,
                    },
                )
            ),
            *(pre["handbook"] if "handbook" in pre else handbook_flags(handbook_err)),
            *links,
            *forward,
            *(pre["sheet"] if "sheet" in pre else sheet_flags(loaded_exam)),
            *(pre["exam_item"] if "exam_item" in pre else exam_item_flags(loaded_exam)),
            *(pre["meta"] if "meta" in pre else meta_flags(loaded_exam)),
            *practice_flags(loaded_exam),
            *retrieval_flags(loaded_exam, loaded_content),
            *citation_flags(
                root,
                loaded_state,
                {
                    **{
                        f"study/{unit.key}": (
                            shared_units[unit.key]
                            if unit.key in shared_units
                            else unit.model_dump(mode="json")
                        )
                        for unit in (loaded_content.units if loaded_content else ())
                        if not focus or focus == f"study/{unit.key}"
                    },
                    **{
                        f"exercises/{group.key}/{exercise.key}": (
                            shared_exercises[(group.key, exercise.key)]
                            if (group.key, exercise.key) in shared_exercises
                            else exercise.model_dump(mode="json")
                        )
                        for group in (loaded_exercises.sets if loaded_exercises else ())
                        for exercise in group.exercises
                        if not focus or focus == f"exercises/{group.key}/{exercise.key}"
                    },
                    **{
                        f"exam/pattern/{pattern.key}": (
                            shared_patterns[pattern.key]
                            if pattern.key in shared_patterns
                            else pattern.model_dump(mode="json")
                        )
                        for pattern in (loaded_exam.patterns if loaded_exam and not focus else ())
                    },
                    **{
                        f"concept:{concept.key}": concept.model_dump(mode="json")
                        for concept in (loaded_exam.concepts if loaded_exam and not focus else ())
                    },
                },
            ),
            *coverage_flags(loaded_state, loaded_ledger, loaded_exam),
            *definition_flags(root, loaded_state, loaded_content, loaded_exam),
            *(
                {
                    "item": "course",
                    "flag": "unreplayable_paper",
                    "detail": f"Past paper {variant.key} of {sitting.key} is incomplete. "
                    "Missing a statement or solution for "
                    + ", ".join(
                        q.number for q in variant.questions if not (q.statement and q.solution)
                    )
                    + ". Only prepared questions can open individually.",
                }
                for sitting in (loaded_exam.sittings if loaded_exam else ())
                for variant in sitting.variants
                if not variant.replayable
            ),
        ]

    # An answer key that disagrees with its item is a correctness defect the gate holds on.
    answer_keys: list[dict[str, JsonValue]] = []
    if run_answers:
        if answer_item is not None:
            answer_scope = (resolve_item(loaded_items, answer_item),)
        elif answer_workspaces:
            answer_scope = _workspace_scope(loaded_items, answer_workspaces)
        if answer_scope is None:
            checked = loaded_items
        else:
            scope = set(answer_scope).intersection(loaded_items)
            if batch_dependencies:
                from tum_mcp.course.review.models import SHEET

                if SHEET in loaded_items and any(key.startswith("exam/pattern/") for key in scope):
                    scope.add(SHEET)
                if (
                    "course" in loaded_items
                    and len({key.split("/")[0] for key in answer_scope}) > 1
                ):
                    scope.add("course")
                lecture_prefixes = tuple(f"{key}/" for key in scope if key.startswith("lecture/"))
                scope.update(key for key in loaded_items if key.startswith(lecture_prefixes))
            checked = {key: loaded_items[key] for key in scope}
        answer_keys = verify(root, checked)
        if include_flags:
            flags += [
                {
                    "item": result["item"],
                    "flag": "answer_key",
                    "detail": "; ".join(result["problems"]),
                }
                for result in answer_keys
                if not result["passed"]
            ]

    context = Context(
        root,
        loaded_items,
        flags,
        visual_ids(loaded_content, loaded_exercises) if include_flags else {},
        answer_keys=answer_keys,
        state=loaded_state,
        content=loaded_content,
        exercises=loaded_exercises,
        exam=loaded_exam,
        lectures=loaded_lectures,
        ledger=loaded_ledger,
        terms=loaded_terms,
        models_loaded=True,
        plans=plan_cache,
        unit_dumps=shared_units,
        exercise_dumps=shared_exercises,
        pattern_dumps=shared_patterns,
        _undecided=undecided_pairs,
    )
    if include_flags:
        if (loop_state := read_state(root)) and loop_state.rounds:
            for packet_id in loop_state.rounds[-1].pending_packets:
                packet = json.loads(
                    confined(
                        root, private_name(Path("."), f"review/packets/{packet_id}.json")
                    ).read_bytes()
                )
                for entry in packet["items"]:
                    context.pending_packets.setdefault(entry["item"], []).append(packet_id)
        # A flag on a nested location (a step, a drill item) belongs to the item its key prefixes.
        nested: list[str] | None = None
        # One paper question can feed several patterns, including worked examples.
        paper_owners: dict[str, list[str]] = {}
        for key, item in loaded_items.items():
            for question in item.value.get("past_questions", []):
                paper_owners.setdefault(question["key"], []).append(key)
        for flag in flags:
            source = str(flag["item"])
            if source == "course" or source in loaded_items:
                targets = [source]
            elif match := re.match(r"exam/paper/[^/]+/([^/#]+)", source):
                targets = paper_owners.get(match[1], ["course"])
            else:
                if nested is None:
                    nested = sorted(loaded_items, key=len, reverse=True)
                owner = next(
                    (key for key in nested if source.startswith((f"{key}/", f"{key}#"))), None
                )
                targets = (
                    [owner] if owner else _flagged_items(source, loaded_content, loaded_exercises)
                )
            for target in targets:
                context.flags_by_item.setdefault(target, []).append(flag)
    if include_media and media is not None:
        context.media = media_report(root, media, read_media_reviews(root))
        context.media_passed = bool(context.media["passed"])
    return context


def covered(item: ReviewItem, covers: tuple[str, ...], check: str = "") -> str:
    blocks = item.blocks if "*" in covers else {block: item.blocks.get(block) for block in covers}
    if item.annotations and check.startswith(("clarity.", "correctness.")):
        blocks = blocks | {"@annotations": item.blocks["@annotations"]}
    if item.preparation and (check.startswith("coverage.") or check == "correctness.source_match"):
        return digest([blocks, item.preparation])
    return digest(blocks)


def packet_fingerprint(item: ReviewItem) -> str:
    return digest([item.blocks, item.preparation]) if item.preparation else digest(item.blocks)


def is_current(verdict: Verdict | None, check: registry.Check, item: ReviewItem) -> bool:
    return (
        verdict is not None
        and verdict.version == check.version
        and all(block == "*" or block in item.blocks for block in verdict.covers)
        and verdict.fingerprint == covered(item, verdict.covers, check.id)
    )


def _decided(context: Context, key: str, check: registry.Check) -> tuple[bool, str]:
    hits = [flag for flag in context.flags_by_item.get(key, []) if flag["flag"] == check.decided_by]
    return (not hits, "; ".join(str(flag["detail"]) for flag in hits[:3]))


def _visuals_current(context: Context, key: str, record: ItemRecord) -> bool:
    expected = context.visuals.get(key, [])
    reviewed = {visual.visual for visual in record.visuals}
    return not expected or (
        set(expected) <= reviewed
        and record.visuals_fingerprint == digest(context.items[key].blocks)
    )


def ruled_flags(context: Context, key: str) -> dict[str, dict[str, JsonValue]]:
    """The item's advisory flags that need a checker's ruling, keyed `flag@where`."""
    return {
        f"{flag['flag']}@{flag['item']}": flag
        for flag in context.flags_by_item.get(key, [])
        if str(flag["flag"]) in RULED_FLAGS
    }


def _ruling_current(record: ItemRecord, flag_key: str, item: ReviewItem) -> bool:
    ruling = record.rulings.get(flag_key)
    return ruling is not None and ruling.fingerprint == digest(item.blocks)


def item_tasks(context: Context, key: str) -> dict[str, JsonValue]:
    """What one item still needs: checks without a current verdict, fixes to verify, visuals
    and the advisory flags without a current ruling."""
    item, record = context.items[key], context.record(key)
    needs = [
        check.id
        for check in registry.judged(item.profile)
        if not is_current(record.checks.get(check.id), check, item)
        or record.checks[check.id].verdict == "uncertain"
    ]
    verify = [finding.id for finding in record.findings if finding.status == "fixed"]
    reviewed = (
        {visual.visual for visual in record.visuals}
        if record.visuals_fingerprint == digest(item.blocks)
        else set()
    )
    visuals = [visual for visual in context.visuals.get(key, []) if visual not in reviewed]
    rule = [k for k in ruled_flags(context, key) if not _ruling_current(record, k, item)]
    return {"needs": needs, "verify": verify, "visuals": visuals, "rule": rule}


def _bind_preparation(context: Context, state: LoopState) -> Readiness | None:
    binding = state.batch or state.preparation
    if binding is None:
        return None
    if state.batch:
        from tum_mcp.course.checks.batch import assess_batch

        reading = assess_batch(context.root, binding.identifier, context)
    else:
        reading = assess(context.root, binding.identifier, context)
    if reading.scope != binding or set(reading.items) != set(state.scope):
        reading = reading.model_copy(
            update={
                "problems": (
                    *reading.problems,
                    "Prepared review scope changed. Record a new scope.",
                ),
            }
        )
    context.preparation = reading
    for key, fingerprint in reading.fingerprints.items():
        context.items[key] = replace(context.items[key], preparation=fingerprint)
    return reading


def publication_problems(context: Context, state: LoopState) -> dict[str, list[str]]:
    from tum_mcp.course.review.repair_scope import contract

    if state.batch and state.batch_contract is not None:
        name = state.batch.identifier
        if read_bytes(
            private_path(context.root, f"batches/{name}.json")
        ) is None or state.batch_contract != contract(
            context.root, name, state.batch_sources, context=context
        ):
            return {key: ["Reviewed request changed."] for key in state.scope}
    _ = _bind_preparation(context, state)
    return gate(context, state.scope)


def _require_ready(readiness: Readiness) -> None:
    if not readiness.ready:
        problems = " ".join(readiness.problems[:5])
        raise CampusError(Code.ACTION_REQUIRED, f"Preparation is not ready. {problems}")


def _workspace_scope(items: dict[str, ReviewItem], workspaces: tuple[str, ...]) -> tuple[str, ...]:
    prefixes = {
        "study": ("study/",),
        "exercises": ("exercises/",),
        "exam": ("exam/",),
        "lectures": ("lecture/",),
        "course": ("course",),
    }
    wanted = workspaces or tuple(prefixes)
    return tuple(
        key
        for key in items
        if any(key.startswith(prefixes[name]) for name in wanted if name in prefixes)
    )


def _review_write[T, **P](
    operation: Callable[Concatenate[Path, P], T],
) -> Callable[Concatenate[Path, P], T]:
    """Serialize local read/modify/write operations. The checker runs before record()."""

    @wraps(operation)
    def locked(root: Path, *args: P.args, **kwargs: P.kwargs) -> T:
        path = private_path(root.expanduser().resolve(), "review.lock")
        # A change can call fix_many, so nested operations share the same lock.
        with FileLock(str(path), is_singleton=True):
            return operation(root, *args, **kwargs)

    return locked


@_review_write
def start(
    root: Path,
    budget: int = DEFAULT_ROUNDS,
    workspaces: tuple[str, ...] = (),
    *,
    preparation: str | None = None,
    batch: str | None = None,
    ad_hoc: bool = False,
) -> LoopState:
    root = root.expanduser().resolve()
    existing = read_state(root)
    if batch is None and not ad_hoc and any(private_path(root, "batches").glob("*.json")):
        raise CampusError(
            Code.ACTION_REQUIRED,
            "This project has a declared batch. Complete it and use --batch ID, "
            "or choose --ad-hoc for an explicitly partial review.",
        )
    if sum((bool(preparation), bool(batch), bool(workspaces))) > 1:
        raise CampusError(Code.ACTION_REQUIRED, "Choose a batch, preparation or workspace filters.")
    binding = (existing.batch or existing.preparation) if existing else None
    if existing and binding and existing.status == "running":
        if (batch if existing.batch else preparation) == binding.identifier:
            context = load(
                root,
                answer_scope=existing.scope,
                include_course_map="course" in existing.scope,
                include_media=False,
            )
            if reading := _bind_preparation(context, existing):
                _require_ready(reading)
                return existing
        raise CampusError(
            Code.ACTION_REQUIRED, "Finish the open prepared review before starting another."
        )
    if batch:
        from tum_mcp.course.checks.batch import assess_batch
        from tum_mcp.course.review.repair_scope import contract

        readiness = assess_batch(root, batch)
        _require_ready(readiness)
        state = LoopState(
            budget=budget,
            scope=tuple(readiness.items),
            batch=readiness.scope,
            batch_contract=contract(root, batch),
            batch_sources=tuple(entry.resource.key for entry in load_state(root).resources),
        )
        apply(root, (_state_write(root, state),))
        return state
    if preparation:
        readiness = assess(root, preparation)
        _require_ready(readiness)
        state = LoopState(budget=budget, scope=tuple(readiness.items), preparation=readiness.scope)
        apply(root, (_state_write(root, state),))
        return state
    context = load(
        root,
        answer_workspaces=workspaces,
        include_course_map=(
            not workspaces or "course" in workspaces or (ad_hoc and len(workspaces) > 1)
        ),
        include_media=False,
    )
    scope = _workspace_scope(context.items, workspaces)
    if not scope:
        raise CampusError(Code.ACTION_REQUIRED, "Nothing to review: prepare content first.")
    state = LoopState(budget=budget, scope=scope)
    if ad_hoc:
        from tum_mcp.course.checks.batch import assess_batch
        from tum_mcp.course.review.repair_scope import contract

        matches = [
            reading
            for path in sorted(private_path(context.root, "batches").glob("*.json"))
            if (reading := assess_batch(context.root, path.stem, context)).ready
            and set(reading.items) == set(scope)
        ]
        if len(matches) == 1:
            reading = matches[0]
            state = state.model_copy(
                update={
                    "batch": reading.scope,
                    "batch_contract": contract(context.root, reading.identifier, context=context),
                    "batch_sources": tuple(
                        entry.resource.key for entry in context.get_state().resources
                    ),
                }
            )
    apply(context.root, (_state_write(context.root, state),))
    return state


CONCEPT_CHECK = "intuition.concepts_instanced"


def _concepts(
    root: Path, item: ReviewItem, *, plan: "Plan | None | _UnsetType" = _UNSET
) -> list[dict[str, JsonValue]]:
    """Keep selected examples beside the actual block that is meant to teach each one."""
    loaded_plan = read_plan(root, item.key) if isinstance(plan, _UnsetType) else plan
    return [
        {"name": c.name, "kind": c.kind, "instance": c.instance, "blocks": list(c.blocks)}
        | (
            {
                "example": c.example.model_dump(mode="json"),
                "example_block": next(
                    (
                        {"location": f"blocks[{index}]", "content": block}
                        for index, block in enumerate(item.value.get("blocks", []))
                        if block.get("key") == c.example.block
                    ),
                    None,
                ),
            }
            if c.example
            else {}
        )
        for c in (loaded_plan.concepts if loaded_plan else ())
    ]


def _passages_name(key: str, body: bytes) -> str:
    """Named by its item and content, so a later round never rewrites what an earlier packet
    names; flat, as one item's key may extend another's (a lecture and its notes)."""
    item = hashlib.sha256(key.encode()).hexdigest()[:12]
    return private_name(
        Path("."), f"review/passages/{item}-{hashlib.sha256(body).hexdigest()[:16]}.txt"
    )


def _passage_file(lines: list[tuple[str, str]]) -> bytes:
    """One passage per line, path and text split by a tab; each is escaped as in a JSON
    string, so a checker can page and search them and copy them into its answer unchanged.
    A path may hold a line break: a part's own text names its statement block."""
    # JSON leaves these line separators unescaped; line readers would split on them.
    separators = str.maketrans({"\u2028": "\\u2028", "\u2029": "\\u2029", "\x85": "\\u0085"})

    def escaped(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)[1:-1].translate(separators)

    return "".join(f"{escaped(path)}\t{escaped(text)}\n" for path, text in lines).encode()


def _snapshot_name(key: str) -> str:
    return private_name(Path("."), f"review/blocks/{key}.json")


def _changed(root: Path, item: ReviewItem) -> list[str]:
    body = read_bytes(confined(root, _snapshot_name(item.key)))
    if body is None:
        return []
    seen = json.loads(body)
    return sorted(
        block
        for block in seen.keys() | item.blocks.keys()
        if seen.get(block) != item.blocks.get(block)
    )


def _cited(value: object, found: set[str]) -> set[str]:
    if isinstance(value, dict):
        for source in value.get("sources", ()) if isinstance(value.get("sources"), list) else ():
            found.add(source if isinstance(source, str) else str(source.get("key")))
        for child in value.values():
            _cited(child, found)
    elif isinstance(value, list):
        for child in value:
            _cited(child, found)
    return found


def _digest_reader(
    root: Path, *, state: "StudyState | None" = None
) -> Callable[[str], dict[str, JsonValue]]:
    """Read and classify each source once per packet build."""
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.sources.digests import digest_evidence, read_digest

    loaded_state = load_state(root) if state is None else state
    items = {item.resource.key: item for item in loaded_state.resources}

    @cache
    def lookup(key: str) -> dict[str, JsonValue]:
        found = read_digest(root, key)
        evidence = digest_evidence(root, key, items.get(key), found)
        if found and evidence["status"] == "current":
            evidence = found.model_dump(mode="json", exclude={"sha256"}) | evidence
        return evidence

    return lookup


def _digests(
    root: Path, value: dict, lookup: Callable[[str], dict[str, JsonValue]] | None = None
) -> list[dict[str, JsonValue]]:
    """The digests of the sources an item cites: what the checker compares it against."""
    read = lookup if lookup is not None else _digest_reader(root)
    return [read(key) for key in sorted(_cited(value, set()))]


def _page_evidence(
    root: Path,
    value: dict,
    *,
    state: "StudyState | None" = None,
    source_cache: dict[str, tuple[Path, bytes, str]] | None = None,
) -> list[dict[str, JsonValue]]:
    from tum_mcp.course.sources.text import page_images

    cited: dict[str, set[int]] = {}

    def visit(entry: object) -> None:
        if isinstance(entry, dict):
            pages = entry.get("pages")
            sources = entry.get("sources")
            if isinstance(pages, str) and isinstance(sources, list):
                start, _, end = pages.partition("-")
                if start.isdigit() and (not end or end.isdigit()):
                    for source in sources:
                        key = source if isinstance(source, str) else source.get("key")
                        if isinstance(key, str):
                            cited.setdefault(key, set()).update(
                                range(int(start), int(end or start) + 1)
                            )
            for child in entry.values():
                visit(child)
        elif isinstance(entry, list):
            for child in entry:
                visit(child)

    visit(value)
    loaded_state = state if state is not None else (load_state(root) if cited else None)
    cache_map: dict[str, tuple[Path, bytes, str]] = {} if source_cache is None else source_cache
    results = []
    for key, pages in cited.items():
        cached: dict[str, str] = {}
        failed: dict[str, str] = {}
        ordered = sorted(pages)
        for offset in range(0, len(ordered), 12):
            batch = ordered[offset : offset + 12]
            try:
                cached.update(
                    {
                        str(n): path
                        for n, path in page_images(
                            root, key, batch, loaded_state, source_cache=cache_map
                        ).items()
                    }
                )
            except (CampusError, OSError, ValueError) as error:
                for number in batch:
                    try:
                        cached.update(
                            {
                                str(n): path
                                for n, path in page_images(
                                    root, key, [number], loaded_state, source_cache=cache_map
                                ).items()
                            }
                        )
                    except (CampusError, OSError, ValueError) as page_error:
                        failed[str(number)] = str(page_error or error)
        results.append({"source": key, "cached": cached, "failed": failed})
    return results


def _study_context(context: Context, item: ReviewItem) -> dict[str, JsonValue]:
    if item.profile != "study-unit":
        return {}
    outline = [
        {"title": block["title"], "level": block["level"]}
        for block in item.value.get("blocks", [])
        if block.get("title")
    ]
    earlier = []
    for key, previous in context.items.items():
        if key == item.key:
            break
        if previous.profile == "study-unit":
            earlier.extend(
                block["term"]
                for block in previous.value.get("blocks", [])
                if block.get("kind") == "definition"
            )
    return {"outline": outline, "earlier_terms": earlier}


@_review_write
def next_round(root: Path) -> dict[str, JsonValue]:
    """Open the next round and write its packets: one profile each, small enough to read."""
    root = root.expanduser().resolve()
    state = read_state(root)
    if state is None:
        raise CampusError(Code.ACTION_REQUIRED, "Start the loop first: tum-mcp review start.")
    if state.status != "running":
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"The loop has {state.status.replace('_', ' ')}; start a new loop to continue.",
        )
    if state.rounds and state.rounds[-1].closed is None:
        raise CampusError(Code.ACTION_REQUIRED, "Close the current round first.")
    if state.round >= state.budget:
        raise CampusError(Code.ACTION_REQUIRED, "The round budget is spent; extend it to go on.")
    context = load(
        root,
        answer_scope=state.scope,
        include_course_map="course" in state.scope,
        include_media=False,
    )
    _bind_preparation(context, state)
    if context.preparation:
        _require_ready(context.preparation)
    number = state.round + 1
    from tum_mcp.course.workflow.tasks import read_task

    started = _now()
    task = read_task(context.root) if state.batch else None
    fresh_request = bool(
        task
        and state.batch
        and task.batch == state.batch.identifier
        and task.phase == "pending"
        and task.review_rounds
        and task.review_requested_at
        and task.review_closed_before
    )
    nonce = digest(started.isoformat())[:12] if fresh_request else ""
    packets, writes = _packets(context, state, number, verify=False, fresh_nonce=nonce)
    log = RoundLog(
        round=number,
        started=started,
        packets=tuple(packets),
        answered=(),
        fresh_request=fresh_request,
    )
    writes.append(
        _state_write(context.root, state.model_copy(update={"rounds": (*state.rounds, log)}))
    )
    apply(context.root, tuple(writes))
    return _packet_result(number, state.budget, packets)


@_review_write
def verify_round(root: Path) -> dict[str, JsonValue]:
    """Refresh stale verdicts and verify fixes within the current round."""
    root = root.expanduser().resolve()
    state = read_state(root)
    if state is None or not state.rounds or state.rounds[-1].closed is not None:
        raise CampusError(Code.ACTION_REQUIRED, "Open a round with tum-mcp review next first.")
    context = load(
        root,
        answer_scope=state.scope,
        include_course_map="course" in state.scope,
        include_media=False,
    )
    log = state.rounds[-1]
    passes = max(log.verify_passes, int(log.verified))
    if passes >= 2:
        raise CampusError(
            Code.ACTION_REQUIRED,
            "This round already has two verify passes; the student must ask for another round.",
        )
    if log.answered is None or log.pending_packets:
        raise CampusError(
            Code.ACTION_REQUIRED, "Record all original packets and verify packets first."
        )
    _bind_preparation(context, state)
    if context.preparation:
        _require_ready(context.preparation)
    fingerprints = log.verify_fingerprints
    if passes and not fingerprints:
        fingerprints = {
            entry["item"]: entry["fingerprint"]
            for packet_id in log.packets
            if packet_id.startswith(f"r{state.round}v-")
            for entry in json.loads(
                confined(
                    context.root, private_name(Path("."), f"review/packets/{packet_id}.json")
                ).read_bytes()
            )["items"]
        }
    new_items = frozenset(
        key
        for key in state.scope
        if key not in fingerprints
        and any(
            repair.get("round") == state.round
            and isinstance(added := repair.get("added"), list)
            and key in added
            for repair in state.structural_repairs
        )
    )
    scope = tuple(
        key
        for key in state.scope
        if key in context.items
        and (
            not passes
            or key in new_items
            or (key in fingerprints and packet_fingerprint(context.items[key]) != fingerprints[key])
            or (key not in fingerprints and bool(_changed(context.root, context.items[key])))
        )
    )
    packets, writes = _packets(
        context,
        state.model_copy(update={"scope": scope}),
        state.round,
        verify=passes + 1,
        full_items=new_items,
    )
    log = log.model_copy(
        update={
            "packets": (*log.packets, *packets),
            "verified": True,
            "verify_passes": passes + 1,
            "verify_fingerprints": {
                key: packet_fingerprint(context.items[key])
                for key in state.scope
                if key in context.items
            },
        }
    )
    writes.append(
        _state_write(context.root, state.model_copy(update={"rounds": (*state.rounds[:-1], log)}))
    )
    apply(context.root, tuple(writes))
    return _packet_result(state.round, state.budget, packets)


# The section of profiles.md each profile reads, beside the shared header and Study section.
PROFILE_SECTIONS = {"study": "Study", "exercise": "Exercises", "exam": "Exam", "lecture": "Lecture"}


def profile_guidance(profile: str) -> str:
    """The review guidance a packet carries: course.md for the course pass; otherwise the
    header of profiles.md, its Study section and the profile's own section."""
    folder = files("tum_mcp.bundled").joinpath("skills/review-course/references")
    if profile == "course":
        return folder.joinpath("course.md").read_text(encoding="utf-8")
    text = folder.joinpath("profiles.md").read_text(encoding="utf-8")
    own = PROFILE_SECTIONS.get(profile.split("-")[0])
    if own is None:
        return text
    head, *sections = re.split(r"(?m)^(?=## )", text)
    kept = [s for s in sections if s.splitlines()[0].removeprefix("## ").strip() in {"Study", own}]
    return head + "".join(kept)


def _packets(
    context: Context,
    state: LoopState,
    number: int,
    *,
    verify: int,
    fresh_nonce: str = "",
    full_items: Container[str] = (),
) -> tuple[list[str], list[Write]]:
    sheets = context.current_sheets() if context.visuals else {}
    study_state = context.get_state()
    read_digest = _digest_reader(context.root, state=study_state)
    source_cache: dict[str, tuple[Path, bytes, str]] = {}
    groups: dict[str, list[dict[str, JsonValue]]] = {}
    writes: list[Write] = []
    for key in state.scope:
        if key not in context.items:
            continue
        tasks = item_tasks(context, key)
        item, record = context.items[key], context.record(key)
        if fresh_nonce or key in full_items:
            tasks["needs"] = [check.id for check in registry.judged(item.profile)]
        if not (tasks["needs"] or tasks["verify"] or tasks["visuals"] or tasks["rule"]):
            continue
        lines = item.passages()
        body = _passage_file(lines)
        name = _passages_name(key, body)
        writes.append(Write(name, read_bytes(confined(context.root, name)), body))
        groups.setdefault(item.profile, []).append(
            {
                "item": key,
                "title": item.title,
                "fingerprint": packet_fingerprint(item),
                **({"full_item": True} if key in full_items else {}),
                **(
                    {
                        "preparation": {
                            "mode": context.preparation.mode,
                            "cutoff": context.preparation.cutoff,
                            "demands": context.preparation.items[key],
                            "item_order": list(state.scope),
                        }
                    }
                    if context.preparation
                    else {}
                ),
                **tasks,
                **({"visual_sheets": sheets[key]} if key in sheets else {}),
                "verify": [
                    finding.model_dump(mode="json", exclude={"blocks_at_open"})
                    for finding in record.findings
                    if finding.id in tasks["verify"]
                ],
                "rejected": [
                    {"check": f.check, "quote": f.quote, "reason": f.reason}
                    for f in record.findings
                    if f.status == "rejected"
                ],
                "decided": {
                    check.id: detail
                    for check in registry.for_profile(item.profile)
                    if check.decided_by
                    for passed, detail in [_decided(context, key, check)]
                    if not passed
                },
                "report": [
                    {"flag": flag["flag"], "detail": flag["detail"]}
                    | (
                        {
                            "key": f"{flag['flag']}@{flag['item']}",
                            "needs_ruling": True,
                            "bears_on": (
                                "correctness.sheet_true"
                                if key == "exam/sheet" and flag["flag"] == "definition_refined"
                                else RULED_FLAGS[str(flag["flag"])]
                            ),
                        }
                        if str(flag["flag"]) in RULED_FLAGS
                        else {}
                    )
                    for flag in context.flags_by_item.get(key, [])
                ],
                "changed": _changed(context.root, item),
                "answer_key": next(
                    (entry for entry in context.answer_keys if entry["item"] == key), None
                ),
                "digests": _digests(context.root, item.value, read_digest),
                "source_pages": _page_evidence(
                    context.root, item.value, state=study_state, source_cache=source_cache
                ),
                **_study_context(context, item),
                "concepts": _concepts(context.root, item, plan=context.plan(item.key)),
                "blocks": sorted(item.blocks),
                # As in 0.29.1, which checkers and their scripts read; the same passages are
                # also in a text file, one per line, for a checker that pages and searches.
                "passages": [{"path": path, "text": text} for path, text in lines],
                "passage_file": {"path": name, "lines": len(lines)},
                **({"evidence": item.evidence} if item.evidence else {}),
                **({"annotations": item.annotations} if item.annotations else {}),
            }
        )
    packets: list[str] = []
    for profile, entries in groups.items():
        batch: list[dict[str, JsonValue]] = []
        size = verdicts = 0
        batches: list[list[dict[str, JsonValue]]] = []
        for entry in entries:
            length = len(json.dumps(entry["passages"]))
            asked = sum(len(entry[task]) for task in ("needs", "verify", "visuals", "rule"))
            if batch and (size + length > PACKET_CHARS or verdicts + asked > PACKET_VERDICTS):
                batches.append(batch)
                batch, size, verdicts = [], 0, 0
            batch.append(entry)
            size += length
            verdicts += asked
        if batch:
            batches.append(batch)
        packet_items = {}
        split: set[str] = set()
        for index, items in enumerate(batches, 1):
            phase = "v2" if verify == 2 else "v" if verify else ""
            packet_id = f"r{number}{phase}-{profile}-{index}"
            if fresh_nonce:
                packet_id = f"{packet_id}-{fresh_nonce}"
            tasks = [
                (task, value)
                for task in ("needs", "verify", "visuals", "rule")
                for value in items[0][task]
            ]
            # An item longer than one packet's text leaves less room per verdict, so it is
            # asked fewer checks at a time (a 125 KB pattern lost verdicts at 30).
            length = len(json.dumps(items[0]["passages"]))
            limit = max(
                PACKET_VERDICTS // 3, PACKET_VERDICTS * PACKET_CHARS // max(length, PACKET_CHARS)
            )
            if len(items) != 1 or len(tasks) <= limit:
                packet_items[packet_id] = items
                continue
            for offset in range(0, len(tasks), limit):
                selected = tasks[offset : offset + limit]
                entry = items[0] | {
                    task: [value for name, value in selected if name == task]
                    for task in ("needs", "verify", "visuals", "rule")
                }
                entry["report"] = [
                    flag | {"needs_ruling": flag.get("key") in entry["rule"]}
                    if flag.get("needs_ruling")
                    else flag
                    for flag in entry["report"]
                ]
                packet_items[f"{packet_id}b{offset // limit + 1}"] = [entry]
                split.add(f"{packet_id}b{offset // limit + 1}")
        for packet_id, items in packet_items.items():
            judged = registry.judged(profile)
            # A split packet briefs only the checks it asks about; the index of the item's
            # other checks keeps each finding with the one check that owns it.
            assigned = (
                {
                    *items[0]["needs"],
                    *(str(finding["check"]) for finding in items[0]["verify"]),
                    *(
                        str(flag["bears_on"])
                        for flag in items[0]["report"]
                        if flag.get("needs_ruling")
                    ),
                }
                if packet_id in split
                else {check.id for check in judged}
            )
            packet = {
                "id": packet_id,
                "round": number,
                "profile": profile,
                "guidance": profile_guidance(profile)
                + ("\n\n" + REPAIR_GUIDANCE if verify else ""),
                "checks": [check.brief() for check in judged if check.id in assigned],
                **(
                    {
                        "other_checks": [
                            {"check": check.id, "dimension": check.dimension}
                            for check in judged
                            if check.id not in assigned
                        ]
                    }
                    if packet_id in split
                    else {}
                ),
                "items": items,
                **(
                    {"scope_dispositions": list(context.preparation.dispositions)}
                    if context.preparation
                    else {}
                ),
                "answer": ANSWER_FORMAT,
            }
            name = private_name(Path("."), f"review/packets/{packet_id}.json")
            writes.append(
                Write(
                    name,
                    read_bytes(confined(context.root, name)),
                    json.dumps(packet, indent=2, ensure_ascii=False).encode(),
                )
            )
            packets.append(packet_id)
    return packets, writes


def _packet_result(number: int, budget: int, packets: list[str]) -> dict[str, JsonValue]:
    return {
        "round": number,
        "budget": budget,
        "packets": [
            {
                "packet": packet_id,
                "path": private_name(Path("."), f"review/packets/{packet_id}.json"),
            }
            for packet_id in packets
        ],
        "next": "Give each packet to a fresh checker, then tum-mcp review record."
        if packets
        else "Nothing left to check: tum-mcp review close-round.",
    }


ANSWER_FORMAT: dict[str, JsonValue] = {
    "packet": "the packet id",
    "items": [
        {
            "item": "the item key",
            "checks": {
                "<check id>": {
                    "verdict": "pass | fail | uncertain",
                    "method": "how you judged it, in a few words",
                    "quote": "pass and uncertain: the passage nearest to failing, word for word",
                    "location": "the passage path from the packet",
                    "reason": "why it passes, or what is uncertain",
                    "missing": "uncertain only: the specific unavailable artifact or source page "
                    "and why it cannot be opened; incomplete sampling is not missing evidence",
                    "evidence": "default_fail checks: the script output, map or steps that pass it",
                    "covers": [
                        "block scope only: the blocks you judged, named as in this item's "
                        "blocks list (blocks:KEY), else omit"
                    ],
                }
            },
            "findings": [
                {
                    "check": "a check id of this packet",
                    "also": ["other checks asked for this item that this defect also fails"],
                    "quote": "word for word from the passage at location",
                    "location": "the passage path",
                    "why": "what the student meets and why it fails",
                    "fix": "the change that would pass the check",
                    "score": "1 when it blocks learning, else 2",
                }
            ],
            "verify": [
                {
                    "finding": "F3",
                    "resolved": True,
                    "reason": "what you saw",
                    "quote": "resolved: the rewritten passage, word for word; it must read well "
                    "on its own, not only remove the finding",
                }
            ],
            "flags": [
                {
                    "key": "each report flag with needs_ruling, by its key",
                    "ruling": "finding (one of your findings in this answer is about it) "
                    "| not_applicable",
                    "reason": "why it does not apply here, or which finding covers it",
                }
            ],
            "visuals": [
                {
                    "visual": "block:3",
                    "scores": {
                        "fidelity": 3,
                        "form": 3,
                        "layout": 3,
                        "legibility": 3,
                        "focus": 3,
                        "convention": 3,
                    },
                    "note": "When any score is below 3, name the specific visual defect here.",
                }
            ],
        }
    ],
}


def _block(item: ReviewItem, location: str) -> str:
    head = location.split(".", 1)[0]
    if "[" in head:
        name, index = head.split("[", 1)
        index = index.rstrip("]")
        element = item.value.get(name, [])
        if index.isdigit() and int(index) < len(element):
            value = element[int(index)]
            label = value.get("key") if isinstance(value, dict) else None
            block = f"{name}:{label}" if isinstance(label, str) else f"{name}:{index}"
            if block in item.blocks:
                return block
            return f"{name}:{index}"
    return head


def invalid(error: ValidationError) -> str:
    """The refused fields and why, so a checker can repair exactly those."""
    return "; ".join(
        f"{'.'.join(str(part) for part in detail['loc']) or 'value'}: {detail['msg']}"
        for detail in error.errors()[:3]
    )


class _Refused(Exception):
    """A field of one item's answer that recording cannot accept; the item records nothing."""

    kind: str
    identifier: str
    message: str

    def __init__(self, kind: str, identifier: str, message: str) -> None:
        self.kind, self.identifier, self.message = kind, identifier, message
        super().__init__(message)


class AnswerError(CampusError):
    problems: list[dict[str, str]]

    def __init__(self, problems: list[dict[str, str]]) -> None:
        self.problems = problems
        super().__init__(
            Code.INVALID_RESPONSE,
            "Answers need fixing: " + " ".join(problem["message"] for problem in problems),
        )


@_review_write
def record(
    root: Path,
    answers: dict,
    provenance: Literal["fresh", "same", "provisional"],
    *,
    partial: bool = False,
) -> dict[str, JsonValue]:
    """Validate a checker's answers against its packet and the current content, then save."""
    root = root.expanduser().resolve()
    state = read_state(root)
    if state is None or not state.rounds or state.rounds[-1].closed is not None:
        raise CampusError(Code.ACTION_REQUIRED, "Open a round with tum-mcp review next first.")
    if state.rounds[-1].fresh_request and provenance != "fresh":
        raise CampusError(Code.ACTION_REQUIRED, "This requested round needs a fresh checker.")
    context = load(
        root,
        answer_scope=state.scope,
        include_course_map="course" in state.scope,
        include_media=False,
    )
    _bind_preparation(context, state)
    if context.preparation:
        _require_ready(context.preparation)
    packet_id = str(answers.get("packet", ""))
    body = read_bytes(
        confined(context.root, private_name(Path("."), f"review/packets/{packet_id}.json"))
    )
    if body is None or packet_id not in state.rounds[-1].packets:
        raise CampusError(Code.ACTION_REQUIRED, f"No packet {packet_id} in this round.")
    packet = json.loads(body)
    number = state.rounds[-1].round
    asked = {entry["item"]: entry for entry in packet["items"]}
    problems: list[dict[str, str]] = []
    opened = resolved = 0
    recorded_items = set()
    if partial:
        for key, entry in asked.items():
            previous = context.record(key)
            context.records[key] = previous.model_copy(
                update={
                    "checks": {
                        check: verdict
                        for check, verdict in previous.checks.items()
                        if check not in entry["needs"]
                    },
                    "rulings": {
                        flag: ruling
                        for flag, ruling in previous.rulings.items()
                        if flag not in entry.get("rule", [])
                    },
                }
            )
    for answer in answers.get("items", []):
        key = answer.get("item")
        if key not in asked:
            problems.append(
                {
                    "item": str(key),
                    "kind": "item",
                    "id": str(key),
                    "message": f"{key}: not in packet {packet_id}.",
                }
            )
            continue
        item = context.items.get(key)
        if item is None or packet_fingerprint(item) != asked[key]["fingerprint"]:
            problems.append(
                {
                    "item": key,
                    "kind": "item",
                    "id": key,
                    "message": f"{key}: the content changed since the packet; take a new round.",
                }
            )
            continue
        try:
            recorded = _record_item(context, item, asked[key], answer, number, provenance, problems)
        except CampusError:
            raise
        except (_Refused, ValidationError) as error:
            # Nothing of this item is recorded. The problem names the refused field, so
            # run-checker asks for a repair instead of ending the run.
            if isinstance(error, ValidationError):
                error = _Refused("item", key, f"{key}: cannot be recorded ({invalid(error)}).")
            problems.append(
                {"item": key, "kind": error.kind, "id": error.identifier, "message": error.message}
            )
            continue
        except Exception as error:
            # 0.29.1's recording, unchanged, cannot read this answer's shape; as there, the
            # run ends before anything is written, now with the reason instead of a traceback.
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"{key}: this answer's shape cannot be recorded ({type(error).__name__}: "
                f"{str(error).splitlines()[0] if str(error) else 'no detail'}); nothing was "
                "saved. Answer again with the packet's shapes.",
            ) from error
        recorded_items.add(key)
        opened += recorded[0]
        resolved += recorded[1]
    missing = sorted(set(asked) - {answer.get("item") for answer in answers.get("items", [])})
    problems.extend(
        {"item": key, "kind": "item", "id": key, "message": f"{key}: not answered."}
        for key in missing
    )
    if problems:
        name = private_name(Path("."), f"review/packets/{packet_id}.problems.json")
        previous = read_bytes(confined(context.root, name))
        history = json.loads(previous) if previous else []
        apply(
            context.root,
            (Write(name, previous, json.dumps([*history, problems], indent=2).encode()),),
        )
        if not partial:
            raise AnswerError(problems)
    log = state.rounds[-1].model_copy(
        update={
            "opened": state.rounds[-1].opened + opened,
            "resolved": state.rounds[-1].resolved + resolved,
            "answered": tuple(dict.fromkeys((*(state.rounds[-1].answered or ()), packet_id)))
            if not problems
            else tuple(key for key in (state.rounds[-1].answered or ()) if key != packet_id),
        }
    )
    apply(
        context.root,
        (
            *(record_write(context.root, rec) for rec in context.records.values()),
            *(
                Write(
                    name,
                    read_bytes(confined(context.root, name)),
                    json.dumps(context.items[key].blocks, sort_keys=True).encode(),
                )
                for key in recorded_items
                for name in (_snapshot_name(key),)
            ),
            _state_write(
                context.root, state.model_copy(update={"rounds": (*state.rounds[:-1], log)})
            ),
        ),
    )
    if problems:
        raise AnswerError(problems)
    return {"recorded": sorted(asked), "opened": opened, "resolved": resolved}


def _same_defect(left: Finding, right: Finding) -> bool:
    return (left.location, left.quote) == (right.location, right.quote) and (
        left.check == right.check or left.check in right.also or right.check in left.also
    )


def _record_item(
    context: Context,
    item: ReviewItem,
    asked: dict,
    answer: dict,
    number: int,
    provenance: str,
    problems: list[dict[str, str]],
) -> tuple[int, int]:
    key = item.key
    record = context.record(key)
    passages = item.passages()
    plain_passages = [(path, _plain(text)) for path, text in passages]
    by_path: dict[str, list[str]] = {}
    for path, plain_text in plain_passages:
        by_path.setdefault(path, []).append(plain_text)

    def _quote_wanted(quote: str) -> str:
        return _plain(quote).strip(" .\"'“”‘’…")

    checks = {check.id: check for check in registry.judged(item.profile)}
    verdicts = dict(record.checks)
    findings = list(record.findings)
    next_id = 1 + max((int(f.id[1:]) for f in findings), default=0)
    candidates: list[Finding] = []

    def problem(kind: str, identifier: str, message: str) -> None:
        problems.append({"item": key, "kind": kind, "id": identifier, "message": message})

    for index, raw in enumerate(answer.get("findings", [])):
        check = checks.get(raw.get("check", ""))
        location = str(raw.get("location", ""))
        quote = str(raw.get("quote", ""))
        if check is None:
            problem(
                "finding", str(index), f"{key}: finding check {raw.get('check')} is not asked here."
            )
            continue
        also = raw.get("also", [])
        if not isinstance(also, list) or any(not isinstance(link, str) for link in also):
            problem(
                "finding",
                str(index),
                f"{key}: finding for {check.id} has a malformed also list; give check ids.",
            )
            continue
        # A link only lets another failing, asked check rest on this finding. A link to a
        # check that passed or was not asked carries nothing, so it is dropped rather than
        # costing the whole finding (which would orphan the owner's fail verdict).
        also = [
            link
            for link in also
            if link != check.id
            and link in asked["needs"]
            and answer.get("checks", {}).get(link, {}).get("verdict") == "fail"
        ]
        wanted = _quote_wanted(quote)
        # A stray punctuation-only bullet can itself be the defect. Accept it
        # only as a whole passage at the supplied path, never as pass evidence.
        at_location = by_path.get(location, ())
        literal = quote.strip()
        if not (
            (literal and literal in at_location)
            or (wanted and any(wanted in text for text in at_location))
        ):
            matches = [path for path, text in plain_passages if wanted and wanted in text]
            if len(matches) != 1:
                problem(
                    "finding",
                    str(index),
                    f"{key}: finding quote for {check.id} is not at {location}.",
                )
                continue
            location = matches[0]
        if not raw.get("why") or not raw.get("fix"):
            problem("finding", str(index), f"{key}: finding for {check.id} needs why and fix.")
            continue
        score = 1 if str(raw.get("score")) == "1" else 2
        block = _block(item, location)
        previous = verdicts.get(check.id)
        try:
            candidate = Finding(
                id=f"F{next_id + index}",
                check=check.id,
                also=tuple(dict.fromkeys(also)),
                quote=quote,
                location=location,
                why=raw["why"],
                fix=raw["fix"],
                score=score,
                opened=number,
                block=block,
                blocks_at_open=dict(item.blocks),
                late=previous is not None
                and previous.verdict == "pass"
                and is_current(previous, check, item),
            )
        except ValidationError as error:
            raise _Refused(
                "finding",
                str(index),
                f"{key}: finding {index} for {check.id} cannot be recorded ({invalid(error)}).",
            ) from error
        duplicates = [f for f in candidates if _same_defect(f, candidate)]
        if not duplicates:
            candidates.append(candidate)
            continue
        duplicate = duplicates[0]
        owner = candidate if duplicate.check in candidate.also else duplicate
        linked = tuple(
            dict.fromkeys(
                link
                for finding in (*duplicates, candidate)
                for link in (finding.check, *finding.also)
                if link != owner.check
            )
        )
        candidates[candidates.index(duplicate)] = owner.model_copy(
            update={
                "id": duplicate.id,
                "also": linked,
                "score": min(f.score for f in (*duplicates, candidate)),
            }
        )
        candidates = [f for f in candidates if f not in duplicates[1:]]
    new: list[Finding] = []
    reported: list[Finding] = []
    for candidate in candidates:
        existing = next(
            (
                finding
                for finding in findings
                if finding.status in LIVE and _same_defect(finding, candidate)
            ),
            None,
        )
        if existing is not None:
            index = findings.index(existing)
            linked = tuple(
                dict.fromkeys(
                    check_id
                    for check_id in (*existing.also, candidate.check, *candidate.also)
                    if check_id != existing.check
                )
            )
            existing = existing.model_copy(update={"also": linked})
            findings[index] = existing
            reported.append(existing)
        else:
            new.append(candidate)
            reported.append(candidate)
    failed = {check_id for finding in reported for check_id in (finding.check, *finding.also)}
    missing = [
        check_id for check_id in asked["needs"] if answer.get("checks", {}).get(check_id) is None
    ]
    for check_id in missing:
        problem("check", check_id, f"{key}: missing verdict for {check_id}.")
    for check_id in asked["needs"]:
        check = checks[check_id]
        given = answer.get("checks", {}).get(check_id)
        if given is None:
            continue
        verdict = given.get("verdict")
        covers = tuple(given.get("covers") or ("*",)) if check.scope == "block" else ("*",)
        if unknown := [block for block in covers if block != "*" and block not in item.blocks]:
            problem(
                "check",
                check_id,
                f"{key}: {check_id} covers unknown blocks {', '.join(map(str, unknown[:5]))}; "
                "name blocks exactly as the packet's blocks list does, such as "
                f"{next((b for b in item.blocks if b.startswith('blocks:')), 'blocks:KEY')}.",
            )
            continue
        closest = None
        if verdict == "fail" and check_id not in failed:
            problem("check", check_id, f"{key}: {check_id} fails but no finding names it.")
            continue
        if verdict in {"pass", "uncertain"}:
            if verdict == "uncertain":
                missing = given.get("missing")
                if (
                    not isinstance(missing, str)
                    or not missing.strip()
                    or re.search(
                        r"not independently verified|did not inspect every|not every|"
                        r"not exhaustively|incomplete sampling",
                        missing,
                        re.I,
                    )
                ):
                    problem(
                        "check",
                        check_id,
                        f"{key}: {check_id} uncertain needs a missing field naming the specific "
                        "evidence that cannot be opened and why. A sampled check whose "
                        "likeliest failures pass is a pass.",
                    )
                    continue
            location = str(given.get("location", ""))
            wanted_check = _quote_wanted(str(given.get("quote", "")))
            if not (
                given.get("reason")
                and wanted_check
                and any(wanted_check in text for text in by_path.get(location, ()))
            ):
                problem(
                    "check",
                    check_id,
                    f"{key}: {check_id} needs a quote found at its location and a reason.",
                )
                continue
            try:
                closest = ClosestCall(
                    quote=given["quote"], location=location, reason=given["reason"]
                )
            except ValidationError as error:
                raise _Refused(
                    "check", check_id, f"{key}: {check_id} cannot be recorded ({invalid(error)})."
                ) from error
        if verdict == "pass" and check.default_fail and not given.get("evidence"):
            problem("check", check_id, f"{key}: {check_id} passes only with cited evidence.")
            continue
        if verdict == "pass" and check_id == CONCEPT_CHECK:
            evidence = str(given.get("evidence", "")).casefold()
            if skipped := [
                c["name"] for c in asked.get("concepts", []) if c["name"].casefold() not in evidence
            ]:
                problem(
                    "check",
                    check_id,
                    f"{key}: {check_id} names every planned concept with the block that shows "
                    f"it; missing {', '.join(skipped[:4])}.",
                )
                continue
        if verdict == "pass" and check_id == "coverage.examples_selected":
            evidence = str(given.get("evidence", "")).casefold()
            if skipped := [
                f"{c['name']} ({c['example']['block']})"
                for c in asked.get("concepts", [])
                if c.get("example")
                and (
                    c["name"].casefold() not in evidence
                    or c["example"]["block"].casefold() not in evidence
                )
            ]:
                problem(
                    "check",
                    check_id,
                    f"{key}: {check_id} needs a comparison of each planned example with its "
                    f"teaching block; missing {', '.join(skipped)}.",
                )
                continue
        if verdict not in {"pass", "fail", "uncertain"}:
            problem(
                "check", check_id, f"{key}: {check_id} verdict must be pass, fail or uncertain."
            )
            continue
        try:
            verdicts[check_id] = Verdict(
                verdict=verdict,
                method=str(given.get("method") or "read"),
                round=number,
                provenance=provenance,
                fingerprint=covered(item, covers, check.id),
                covers=covers,
                version=check.version,
                finding_ids=tuple(
                    finding.id
                    for finding in reported
                    if verdict == "fail" and check_id in (finding.check, *finding.also)
                ),
                closest=closest,
                evidence=given.get("evidence"),
                missing=given.get("missing") if verdict == "uncertain" else None,
            )
        except ValidationError as error:
            raise _Refused(
                "check", check_id, f"{key}: {check_id} cannot be recorded ({invalid(error)})."
            ) from error
    resolved = 0
    verifying = {finding["id"] for finding in asked["verify"]}
    finding_index = {f.id: idx for idx, f in enumerate(findings)}
    verified_entries = verify_answers(answer)
    for check in verified_entries:
        index = finding_index.get(check["finding"])
        target = findings[index] if index is not None else None
        if target is None or index is None or target.id not in verifying:
            problem(
                "verify",
                str(check["finding"]),
                f"{key}: {check['finding']} was not asked to be verified.",
            )
            continue
        if check.get("resolved") is True:
            # Verifying reads the new passage: a fix that removes the finding but reads badly
            # is not resolved.
            wanted_verify = _quote_wanted(str(check.get("quote", "")))
            if not (wanted_verify and any(wanted_verify in text for _, text in plain_passages)):
                problem(
                    "verify",
                    target.id,
                    f"{key}: {target.id} is resolved only with the rewritten passage quoted.",
                )
                continue
            contradicted = [
                check_id
                for check_id in (target.check, *target.also)
                if (verdict := verdicts.get(check_id)) is not None
                and is_current(verdict, checks[check_id], item)
                and verdict.verdict == "fail"
                and not any(finding_id != target.id for finding_id in verdict.finding_ids)
            ]
            if contradicted:
                problem(
                    "verify",
                    target.id,
                    f"{key}: {target.id} cannot be resolved while its checks fail: "
                    f"{', '.join(contradicted)}.",
                )
                continue
            findings[index] = target.model_copy(
                update={"status": "verified", "closed": number, "verified_provenance": provenance}
            )
            resolved += 1
        else:
            findings[index] = target.model_copy(
                update={"status": "reopened", "reopens": target.reopens + 1}
            )
    asked_verify = verifying - {item["finding"] for item in verified_entries}
    for finding in sorted(asked_verify):
        problem("verify", finding, f"{key}: {finding} was not verified.")
    rulings = dict(record.rulings)
    given_rulings = {
        str(entry.get("key")): entry for entry in answer.get("flags", []) if isinstance(entry, dict)
    }
    for flag_key in asked.get("rule", []):
        entry = given_rulings.get(flag_key)
        if entry is None:
            problem("flag", flag_key, f"{key}: flag {flag_key} needs a ruling.")
            continue
        ruling, reason = entry.get("ruling"), str(entry.get("reason") or "").strip()
        if ruling not in {"finding", "not_applicable"} or len(reason) < 15:
            problem(
                "flag",
                flag_key,
                f"{key}: flag {flag_key} is ruled finding or not_applicable, with why.",
            )
            continue
        bears_on = next(flag["bears_on"] for flag in asked["report"] if flag.get("key") == flag_key)
        if ruling == "finding" and not any(bears_on in (f.check, *f.also) for f in reported):
            problem(
                "flag",
                flag_key,
                f"{key}: flag {flag_key} is ruled a finding, but no finding names {bears_on}.",
            )
            continue
        rulings[flag_key] = Ruling(
            ruling=ruling,
            reason=reason,
            round=number,
            provenance=provenance,
            fingerprint=digest(item.blocks),
        )
    visuals = record.visuals
    fingerprint = record.visuals_fingerprint
    if asked["visuals"]:
        valid_visuals = []
        for visual in answer.get("visuals", []):
            try:
                reviewed = VisualReview.model_validate(visual)
            except ValidationError as error:
                problem(
                    "visual",
                    str(visual.get("visual", "")),
                    f"{key}: visual scores invalid ({invalid(error)}).",
                )
                continue
            if reviewed.visual not in asked["visuals"]:
                problem("visual", reviewed.visual, f"{key}: visual not asked: {reviewed.visual}.")
                continue
            valid_visuals.append(reviewed)
        if missing := set(asked["visuals"]) - {visual.visual for visual in valid_visuals}:
            for visual in sorted(missing):
                if not any(
                    p["kind"] == "visual" and p["item"] == key and p["id"] == visual
                    for p in problems
                ):
                    problem("visual", visual, f"{key}: visual not scored: {visual}.")
        current = digest(item.blocks)
        visuals = (
            tuple(v for v in visuals if v.visual not in asked["visuals"])
            if fingerprint == current
            else ()
        ) + tuple(valid_visuals)
        fingerprint = current
    context.records[key] = record.model_copy(
        update={
            "checks": verdicts,
            "findings": (*findings, *new),
            "visuals": visuals,
            "visuals_fingerprint": fingerprint,
            "rulings": rulings,
        }
    )
    return len(new), resolved


def verify_answers(answer: dict) -> list[dict]:
    return [entry for entry in answer.get("verify", []) if isinstance(entry, dict)]


def _finding(context: Context, key: str, finding_id: str) -> tuple[ItemRecord, int, Finding]:
    if key not in context.items:
        raise CampusError(Code.ACTION_REQUIRED, f"No reviewed item {key}.")
    record = context.record(key)
    for index, finding in enumerate(record.findings):
        if finding.id == finding_id:
            return record, index, finding
    raise CampusError(Code.ACTION_REQUIRED, f"{key} has no finding {finding_id}.")


@_review_write
def change(
    root: Path,
    key: str,
    finding_id: str,
    action: Literal["fixed", "rejected", "kept"],
    *,
    reason: str | None = None,
    block: str | None = None,
) -> Finding:
    """Mark a finding fixed (only after its passage changed), rejected or kept, with reasons."""
    if action == "fixed":
        return fix_many(root, key, (finding_id,), block)[0]
    context = load(
        root,
        include_flags=False,
        include_media=False,
        run_answers=False,
        include_course_map=(key == "course"),
    )
    record, index, finding = _finding(context, key, finding_id)
    if finding.status not in LIVE:
        raise CampusError(Code.ACTION_REQUIRED, f"{finding_id} is {finding.status}, not open.")
    if not reason:
        raise CampusError(Code.ACTION_REQUIRED, "Say why with --reason.")
    updated = finding.model_copy(
        update={"status": action, **({"reason": reason} if reason else {})}
    )
    Finding.model_validate(updated.model_dump())
    findings = list(record.findings)
    findings[index] = updated
    apply(
        context.root,
        (record_write(context.root, record.model_copy(update={"findings": tuple(findings)})),),
    )
    return updated


@_review_write
def fix_many(root: Path, key: str, ids: tuple[str, ...], block: str | None = None) -> list[Finding]:
    context = load(
        root,
        include_flags=False,
        include_media=False,
        run_answers=False,
        include_course_map=(key == "course"),
    )
    selected = [_finding(context, key, finding_id) for finding_id in ids]
    if len(set(ids)) != len(ids):
        raise CampusError(Code.ACTION_REQUIRED, "Name each finding only once.")
    for _, _, finding in selected:
        if finding.status not in LIVE:
            raise CampusError(Code.ACTION_REQUIRED, f"{finding.id} is {finding.status}, not open.")
        target = block or finding.block
        if target not in context.items[key].blocks:
            raise CampusError(Code.ACTION_REQUIRED, f"{key} has no block {target}.")
        if context.items[key].blocks[target] == finding.blocks_at_open.get(target):
            raise CampusError(Code.ACTION_REQUIRED, f"{target} is unchanged since {finding.id}.")
    record = context.record(key)
    findings = list(record.findings)
    updated = []
    for _, index, finding in selected:
        result = finding.model_copy(update={"status": "fixed"})
        findings[index] = result
        updated.append(result)
    apply(
        context.root,
        (record_write(context.root, record.model_copy(update={"findings": tuple(findings)})),),
    )
    return updated


@_review_write
def resolve(
    root: Path, key: str, check_id: str, verdict: Literal["pass", "fail"], reason: str
) -> None:
    context = load(
        root,
        include_flags=False,
        include_media=False,
        run_answers=False,
        include_course_map=(key == "course"),
    )
    item = context.items.get(key)
    check = registry.checks().get(check_id)
    record = context.record(key) if item else None
    if item is None or check is None or record is None:
        raise CampusError(Code.ACTION_REQUIRED, f"No check {check_id} on {key}.")
    current = record.checks.get(check_id)
    if current is None or current.verdict != "uncertain":
        raise CampusError(Code.ACTION_REQUIRED, f"{check_id} on {key} is not uncertain.")
    decided = current.model_copy(
        update={"verdict": verdict, "provenance": "user", "method": f"user decision: {reason}"}
    )
    checks = dict(record.checks)
    checks[check_id] = decided
    apply(context.root, (record_write(context.root, record.model_copy(update={"checks": checks})),))


def item_gate(context: Context, key: str) -> list[str]:
    """Why one item does not pass yet; empty when it does."""
    item, record = context.items[key], context.record(key)
    profile = item.profile
    problems: list[str] = []
    if pending := context.pending_packets.get(key):
        problems.append(f"unanswered packets: {', '.join(pending)}")
    dimensions = registry.dimensions(profile)
    scores = record.scores(dimensions)
    for check in registry.for_profile(profile):
        if check.decided_by:
            passed, detail = _decided(context, key, check)
            if not passed:
                problems.append(f"{check.id}: {detail}")
            continue
        verdict = record.checks.get(check.id)
        if not is_current(verdict, check, item):
            problems.append(f"{check.id}: no current verdict")
        elif verdict.verdict == "uncertain":
            problems.append(f"{check.id}: uncertain, needs your decision")
        else:
            if check.teaching and verdict.verdict != "pass":
                related = {finding.id: finding for finding in record.findings}
                if (
                    verdict.provenance == "user"
                    or not verdict.finding_ids
                    or any(
                        finding_id not in related
                        or check.id not in (related[finding_id].check, *related[finding_id].also)
                        or related[finding_id].status != "verified"
                        or related[finding_id].closed is None
                        or related[finding_id].closed < verdict.round
                        or related[finding_id].verified_provenance != "fresh"
                        for finding_id in verdict.finding_ids
                    )
                ):
                    problems.append(f"{check.id}: teaching check not passed")
            if check.default_fail and verdict.provenance not in {"fresh", "user", "code"}:
                problems.append(f"{check.id}: needs a fresh checker")
    for finding in record.findings:
        if finding.status in LIVE:
            problems.append(f"{finding.id} {finding.check}: {finding.status}")
    for name in GATED:
        if scores.get(name, 3) < 3:
            problems.append(f"{name} scores {scores[name]}")
    if any(score < 2 for score in scores.values()):
        problems.append("a dimension scores 1")
    for flag in context.flags_by_item.get(key, []):
        if str(flag["flag"]) in INVARIANT_FLAGS and str(flag["flag"]) not in COURSE_WIDE_FLAGS:
            problems.append(f"flag {flag['flag']}: {str(flag['detail'])[:120]}")
    if not _visuals_current(context, key, record):
        problems.append("visuals not scored for the current content")
    # The plan's links and kind defaults are code checks: a broken one holds the item.
    if (plan := context.plan(key)) is not None:
        problems.extend(f"plan: {p}" for p in plan_problems(plan, item.value, None))
    for flag_key in ruled_flags(context, key):
        ruling = record.rulings.get(flag_key)
        if not _ruling_current(record, flag_key, item):
            problems.append(f"flag {flag_key}: needs a checker's ruling")
        elif ruling.provenance not in {"fresh", "user", "code"}:
            problems.append(f"flag {flag_key}: ruled by the author; needs a fresh checker")
    return problems


def gate(context: Context, scope: tuple[str, ...]) -> dict[str, list[str]]:
    result = {key: item_gate(context, key) for key in scope if key in context.items}
    # Course-wide coverage (sources no requirement records yet) is not one item's defect: it
    # holds the gate and publishing apart from the items, so a scoped section can pass.
    course = sorted(
        {
            f"flag {flag['flag']}: {str(flag['detail'])[:120]}"
            for key in scope
            for flag in context.flags_by_item.get(key, [])
            if str(flag["flag"]) in COURSE_WIDE_FLAGS
        }
    )
    if course:
        result["course"] = course
    if context.preparation and context.preparation.problems:
        result["preparation"] = list(context.preparation.problems)
    if not context.media_passed:
        result["media"] = ["media review incomplete: see study report --section review"]
    return result


@_review_write
def close_round(root: Path, *, incomplete: bool = False) -> dict[str, JsonValue]:
    root = root.expanduser().resolve()
    state = read_state(root)
    if state is None or not state.rounds or state.rounds[-1].closed is not None:
        raise CampusError(Code.ACTION_REQUIRED, "No open round to close.")
    pending = state.rounds[-1].pending_packets
    if pending and not incomplete:
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"The round still has unanswered packets ({', '.join(pending)}). "
            "Record them, or use --incomplete to end the round with these gaps.",
        )
    context = load(
        root,
        answer_scope=state.scope,
        include_course_map="course" in state.scope,
        include_media=True,
    )
    _bind_preparation(context, state)
    number = state.round
    blocked = {key: problems for key, problems in gate(context, state.scope).items() if problems}
    passed = not blocked
    for key in state.scope:
        if key not in context.items:
            continue
        record = context.record(key)
        dims = registry.dimensions(context.items[key].profile)
        entry = RoundEntry(
            round=number,
            scores=record.scores(dims),
            opened=sum(f.opened == number for f in record.findings),
            closed=sum(f.closed == number for f in record.findings),
        )
        history = tuple(h for h in record.history if h.round != number) + (entry,)
        context.records[key] = record.model_copy(update={"history": history})
    log = state.rounds[-1].model_copy(update={"closed": _now(), "gate": passed})
    status = "passed" if passed else "budget_spent" if number >= state.budget else "running"
    updated = state.model_copy(update={"rounds": (*state.rounds[:-1], log), "status": status})
    card = scorecard(context, updated, blocked)
    markdown = private_name(Path("."), "loop/scorecard.md")
    apply(
        context.root,
        (
            *(record_write(context.root, rec) for rec in context.records.values()),
            _state_write(context.root, updated),
            Write(markdown, read_bytes(confined(context.root, markdown)), _markdown(card).encode()),
        ),
    )
    return card


def scorecard(
    context: Context, state: LoopState, blocked: dict[str, list[str]] | None = None
) -> dict[str, JsonValue]:
    if context.preparation is None:
        _bind_preparation(context, state)
    blocked = (
        blocked
        if blocked is not None
        else {k: v for k, v in gate(context, state.scope).items() if v}
    )
    in_scope = [key for key in state.scope if key in context.items]
    rows = []
    failing: Counter[str] = Counter()
    finding_status: Counter[str] = Counter()
    provenance: Counter[str] = Counter()
    eye = []
    unverified = []
    stale_items = []
    late = 0
    for key in in_scope:
        record = context.record(key)
        item = context.items[key]
        profile = item.profile
        current = {
            verdict.provenance
            for check in registry.judged(profile)
            if (verdict := record.checks.get(check.id)) and is_current(verdict, check, item)
        }
        independently_checked = "fresh" in current
        provisional = bool(current & {"same", "provisional"})
        provenance["fresh"] += independently_checked
        provenance["provisional"] += provisional
        provenance["unreviewed"] += not (independently_checked or provisional)
        finding_status.update(finding.status for finding in record.findings)
        fully_scored = not context.pending_packets.get(key) and all(
            (verdict := record.checks.get(check.id)) and is_current(verdict, check, item)
            for check in registry.judged(profile)
        )
        if not fully_scored:
            stale_items.append(key)
        unverified.extend(
            {
                "item": key,
                "finding": finding.id,
                "check": finding.check,
                "location": finding.location,
                "why": finding.why,
            }
            for finding in record.findings
            if finding.status == "fixed"
        )
        scores = record.scores(registry.dimensions(profile)) if fully_scored else {}
        live = [f for f in record.findings if f.status in LIVE]
        failing.update(f.check for f in live)
        late += sum(f.late for f in record.findings)
        eye.extend(
            {"item": key, "check": check, "reason": v.closest.reason if v.closest else ""}
            for check, v in record.checks.items()
            if v.verdict == "uncertain"
        )
        eye.extend(
            {"item": key, "check": f.check, "reason": f"reopened {f.reopens} times: {f.why}"}
            for f in live
            if f.reopens >= 3
        )
        rows.append(
            {
                "item": key,
                "scores": scores,
                "reviews": len(record.history),
                "last_round": max((v.round for v in record.checks.values()), default=0),
                "open": len(live),
                "fresh": independently_checked,
                "provisional": provisional,
                "passed": key not in blocked,
            }
        )
    workspaces: dict[str, dict[str, int]] = {}
    for row in rows:
        space = str(row["item"]).split("/", 1)[0]
        bucket = workspaces.setdefault(space, {"items": 0, "passed": 0})
        bucket["items"] += 1
        bucket["passed"] += int(bool(row["passed"]))
    averages: dict[str, float] = {}
    for name in sorted({d for row in rows for d in row["scores"]}):
        values = [row["scores"][name] for row in rows if name in row["scores"]]
        averages[name] = round(sum(values) / len(values), 2)
    return {
        "gate": not blocked,
        "scope_type": "batch" if state.batch else "prepared" if state.preparation else "ad_hoc",
        "preparation": (
            {
                "identifier": context.preparation.identifier,
                "mode": context.preparation.mode,
                "cutoff": context.preparation.cutoff,
                "ready": context.preparation.ready,
                "problems": list(context.preparation.problems),
                "provisional_plans": list(context.preparation.provisional_plans),
            }
            if context.preparation
            else None
        ),
        "status": state.status,
        "round": state.round,
        "budget": state.budget,
        "verified": f"{sum(bool(r['passed']) for r in rows)}/{len(rows)}",
        "workspaces": workspaces,
        "below_bar": [{"item": key, "problems": problems[:8]} for key, problems in blocked.items()],
        "open_findings_by_check": dict(failing.most_common()),
        "findings_by_status": dict(finding_status),
        "items_by_provenance": dict(provenance),
        "answer_keys": {
            "checked": sum(result["item"] in in_scope for result in context.answer_keys),
            "failed": sum(
                result["item"] in in_scope and not result["passed"]
                for result in context.answer_keys
            ),
        },
        "needs_your_eye": eye,
        "late_findings": late,
        # Fixes made after the item's last check still need independent verification.
        "fixes_to_verify": sum(
            f.status == "fixed" for key in in_scope for f in context.record(key).findings
        ),
        "fixed_unverified": unverified,
        "stale_items": stale_items,
        "verification_next": (
            "These fixes and stale items need another round; ask the student to authorize "
            "review extend PROJECT --rounds 1."
            if unverified or stale_items
            else "All requested verdicts are current."
        ),
        "structural_repairs": list(state.structural_repairs),
        "rounds": [
            {
                "round": log.round,
                "opened": log.opened,
                "resolved": log.resolved,
                "packets": len(log.packets),
                "answered_packets": len(log.answered) if log.answered is not None else None,
                "gate": log.gate,
                "minutes": round((log.closed - log.started).total_seconds() / 60, 1)
                if log.closed
                else None,
            }
            for log in state.rounds
        ],
        "averages": averages,
        "score_coverage": {
            "scored_items": sum(bool(row["scores"]) for row in rows),
            "in_scope_items": len(rows),
            "complete": bool(rows) and all(bool(row["scores"]) for row in rows),
        },
        "items": rows,
    }


def _markdown(card: dict[str, JsonValue]) -> str:
    lines = [
        f"# Review scorecard, round {card['round']} of {card['budget']}",
        "",
        f"Gate: {'passed' if card['gate'] else 'not passed'} · verified {card['verified']}"
        f" · late findings {card['late_findings']} · fixes to verify {card['fixes_to_verify']}",
        "Current score coverage: "
        f"{card['score_coverage']['scored_items']}/{card['score_coverage']['in_scope_items']} "
        "items. Averages cover these items only; "
        "changed or incomplete reviews have no current score.",
        "",
        *(
            f"Course: {problem}"
            for row in card["below_bar"]
            if row["item"] == "course"
            for problem in row["problems"]
        ),
        "Current verdicts by item · "
        + ", ".join(f"{name} {count}" for name, count in card["items_by_provenance"].items()),
        "",
        "Findings · "
        + (
            ", ".join(f"{name} {count}" for name, count in card["findings_by_status"].items())
            or "none recorded"
        ),
        "",
        "| Item | Scores | Last round | Open | Evidence | Passed |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in card["items"]:
        ratings = row["scores"]
        scores = " ".join(f"{k[:5]} {v}" for k, v in ratings.items() if v < 3)
        if not scores:
            scores = "all 3" if ratings else "—"
        evidence = ", ".join(label for label in ("fresh", "provisional") if row[label])
        lines.append(
            f"| {row['item']} | {scores} | {row['last_round']} | "
            f"{row['open']} | {evidence or 'unreviewed'} | {'yes' if row['passed'] else 'no'} |"
        )
    lines.extend(
        f"Fixed but unverified: {entry['item']} {entry['finding']} "
        f"({entry['check']}, {entry['location']}): {entry['why']}"
        for entry in card["fixed_unverified"]
    )
    lines.extend(f"Stale or incomplete verdicts: {key}" for key in card["stale_items"])
    lines.append(str(card["verification_next"]))
    return "\n".join(lines) + "\n"


def status(root: Path) -> dict[str, JsonValue]:
    root = root.expanduser().resolve()
    state = read_state(root)
    if state is None:
        return {"loop": None, "next": "tum-mcp review start PROJECT"}
    context = load(
        root,
        answer_scope=state.scope,
        include_course_map="course" in state.scope,
        include_media=True,
    )
    card = scorecard(context, state)
    open_round = bool(state.rounds) and state.rounds[-1].closed is None
    pending = list(state.rounds[-1].pending_packets) if open_round else []
    stale = _stale_packets(context, pending)
    if state.status == "passed":
        action = (
            "The gate passed. Report the scorecard."
            if card["gate"]
            else "The last loop passed, but current evidence changed. See the scorecard."
        )
    elif state.status == "budget_spent":
        action = "The budget is spent. Report the scorecard. Extend only if requested."
        if card["fixes_to_verify"]:
            action += (
                f" {card['fixes_to_verify']} fix(es) wait for a check: "
                "tum-mcp review extend PROJECT --rounds 1 verifies them."
            )
    elif open_round:
        if stale:
            action = (
                f"Items in {', '.join(stale)} changed after the packet was written, so its "
                "answer will be refused. Leave items unchanged while their packets are pending."
            )
        elif pending:
            action = "Record all pending packets before editing, then check review status."
        elif card["gate"]:
            action = "tum-mcp review close-round PROJECT"
        elif isinstance(counts := card["findings_by_status"], dict) and (
            counts.get("open") or counts.get("reopened")
        ):
            action = (
                "Address the open findings first. Register repairs with review fix and "
                "recheck readiness before spending a verify pass or closing the round."
            )
        elif card["fixes_to_verify"] or card["stale_items"]:
            log = state.rounds[-1]
            action = (
                "tum-mcp review verify PROJECT"
                if max(log.verify_passes, int(log.verified)) < 2
                else "Both verify passes are spent. Close the round and report the "
                "remaining unverified changes."
            )
        else:
            action = "Review the remaining blockers before closing the round."
    else:
        action = "tum-mcp review next PROJECT"
    return {
        "round": state.round,
        "budget": state.budget,
        "status": state.status,
        "gate": card["gate"],
        "scope_type": card["scope_type"],
        "preparation": card["preparation"],
        "verified": card["verified"],
        "fixes_to_verify": card["fixes_to_verify"],
        "open_round": open_round,
        "pending_packets": pending,
        **({"stale_packets": stale} if stale else {}),
        "next": action,
    }


def _stale_packets(context: Context, pending: list[str]) -> list[str]:
    """Pending packets that ask about an item changed since they were written."""
    stale = []
    for packet_id in pending:
        path = confined(context.root, private_name(Path("."), f"review/packets/{packet_id}.json"))
        if not path.is_file():
            continue
        entries = json.loads(path.read_bytes())["items"]
        if any(
            entry["item"] in context.items
            and packet_fingerprint(context.items[entry["item"]]) != entry["fingerprint"]
            for entry in entries
        ):
            stale.append(packet_id)
    return stale


@_review_write
def extend(root: Path, rounds: int) -> LoopState:
    root = root.expanduser().resolve()
    state = read_state(root)
    if state is None:
        raise CampusError(Code.ACTION_REQUIRED, "No loop to extend.")
    if rounds < 1 or state.budget + rounds > MAX_ROUNDS:
        raise CampusError(
            Code.ACTION_REQUIRED, f"Extend by at least one round, up to {MAX_ROUNDS} total."
        )
    updated = state.model_copy(
        update={
            "budget": state.budget + rounds,
            "status": "running" if state.status == "budget_spent" else state.status,
        }
    )
    apply(root, (_state_write(root, updated),))
    return updated


def review_overview(root: Path, *, context: Context | None = None) -> dict[str, JsonValue]:
    """The review state for the course report: the loop, or every item when none runs."""
    loaded = load(root) if context is None else context
    state = read_state(loaded.root) or LoopState(budget=1, scope=tuple(loaded.items))
    card = scorecard(loaded, state)
    return {key: card[key] for key in ("gate", "status", "round", "budget", "verified")} | {
        "below_bar": card["below_bar"],
        "open_findings_by_check": card["open_findings_by_check"],
        "needs_your_eye": card["needs_your_eye"],
        "items_by_provenance": card["items_by_provenance"],
        "course": {"blocks": loaded.items["course"].blocks} if "course" in loaded.items else None,
        "media": loaded.media,
    }
