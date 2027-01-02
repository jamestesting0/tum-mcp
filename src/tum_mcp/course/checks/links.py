"""Cross-workspace links: every exercise, cheatsheet entry, lecture note and Study unit either
links each existing target workspace or records why none fits, so Recall never depends on the
author remembering which workspace was prepared second."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import Field, JsonValue

from tum_mcp.course.content.exam import ExamContent
from tum_mcp.course.content.exercises import ExerciseContent
from tum_mcp.course.content.study import StudyContent
from tum_mcp.course.lecture.content import LectureContent
from tum_mcp.course.project.models import Key
from tum_mcp.course.project.store import Write, apply, private_name, read_bytes
from tum_mcp.course.review.items import digest
from tum_mcp.errors import CampusError, Code
from tum_mcp.settings import Frozen

Target = str
TARGETS = ("study", "cheatsheet", "exercises", "lectures")
WORDS = re.compile(r"[a-z][a-z-]{3,}")


class Decision(Frozen):
    item: str = Field(min_length=1, max_length=300)
    target: Key
    reason: str = Field(min_length=10, max_length=300)
    # The target workspace's outline when decided; a new unit or entry reopens the decision.
    outline: str


class Decisions(Frozen):
    decisions: tuple[Decision, ...] = ()


@dataclass(frozen=True, slots=True)
class Linkable:
    item: str
    title: str
    target: Target
    linked: bool


def outlines(
    study: StudyContent | None,
    exercises: ExerciseContent | None,
    exam: ExamContent | None,
    lectures: LectureContent | None,
) -> dict[Target, str]:
    """A digest of each existing target workspace's entries; absent workspaces are left out."""
    found: dict[Target, JsonValue] = {}
    if study and study.units:
        found["study"] = [[u.key, [b.key for b in u.blocks if b.key]] for u in study.units]
    if exam and exam.concepts:
        found["cheatsheet"] = [concept.key for concept in exam.concepts]
    if exercises and any(group.exercises for group in exercises.sets):
        found["exercises"] = [[g.key, [e.key for e in g.exercises]] for g in exercises.sets]
    if lectures and any(lecture.entries or lecture.moments for lecture in lectures.lectures):
        found["lectures"] = [
            lecture.key for lecture in lectures.lectures if lecture.entries or lecture.moments
        ]
    return {target: digest(value) for target, value in found.items()}


def linkables(
    study: StudyContent | None,
    exercises: ExerciseContent | None,
    exam: ExamContent | None,
    lectures: LectureContent | None,
    *,
    present: dict[Target, str] | None = None,
) -> list[Linkable]:
    """Each (item, target workspace) pair that needs a decision, and whether it is linked."""
    if present is None:
        present = outlines(study, exercises, exam, lectures)
    listed = {
        (link.set, link.exercise)
        for concept in (exam.concepts if exam else ())
        for link in concept.exercises
    }
    pairs: list[Linkable] = []
    for group in exercises.sets if exercises else ():
        for exercise in group.exercises:
            item = f"exercises/{group.key}/{exercise.key}"
            if "study" in present:
                pairs.append(Linkable(item, exercise.title, "study", bool(exercise.prerequisites)))
            if "cheatsheet" in present:
                linked = (group.key, exercise.key) in listed
                pairs.append(Linkable(item, exercise.title, "cheatsheet", linked))
    for concept in exam.concepts if exam else ():
        item = f"concept:{concept.key}"
        if "study" in present:
            pairs.append(
                Linkable(item, concept.title, "study", bool(concept.units or concept.passages))
            )
        if "exercises" in present:
            pairs.append(Linkable(item, concept.title, "exercises", bool(concept.exercises)))
    for lecture in lectures.lectures if lectures else ():
        for note in lecture.entries:
            if "study" in present:
                item = f"lecture/{lecture.key}/{note.key}"
                pairs.append(Linkable(item, note.title, "study", note.passage is not None))
    linked_units = {
        passage.unit
        for lecture in (lectures.lectures if lectures else ())
        for passage in lecture.passages
    }
    for unit in study.units if study else ():
        if "lectures" in present:
            pairs.append(
                Linkable(
                    f"study/{unit.key}",
                    unit.title,
                    "lectures",
                    bool(unit.lectures) or unit.key in linked_units,
                )
            )
    return pairs


def read_decisions(root: Path) -> Decisions:
    body = read_bytes(root / private_name(root, "links.json"))
    return Decisions.model_validate_json(body) if body else Decisions()


def undecided(root: Path, study, exercises, exam, lectures) -> list[Linkable]:
    """Unlinked pairs without a current "none" decision."""
    present = outlines(study, exercises, exam, lectures)
    current = {
        (decision.item, decision.target)
        for decision in read_decisions(root).decisions
        if present.get(decision.target) == decision.outline
    }
    return [
        pair
        for pair in linkables(study, exercises, exam, lectures, present=present)
        if not pair.linked and (pair.item, pair.target) not in current
    ]


def _titles(study, exercises, exam, lectures, target: Target) -> list[tuple[str, str]]:
    if target == "study" and study:
        return [
            (f"{unit.key}#{block.key}" if block.key else unit.key, block.title or unit.title)
            for unit in study.units
            for block in (*unit.blocks[:1], *(b for b in unit.blocks[1:] if b.key))
        ]
    if target == "cheatsheet" and exam:
        return [(concept.key, concept.title) for concept in exam.concepts]
    if target == "exercises" and exercises:
        return [(f"{g.key}/{e.key}", e.title) for g in exercises.sets for e in g.exercises]
    if target == "lectures" and lectures:
        return [
            (lecture.key, lecture.title)
            for lecture in lectures.lectures
            if lecture.entries or lecture.moments
        ]
    return []


def _candidate_words(candidates: list[tuple[str, str]]) -> list[tuple[str, frozenset[str]]]:
    return [(key, frozenset(WORDS.findall(name.lower()))) for key, name in candidates]


def _hints_from(title: str, candidates: list[tuple[str, frozenset[str]]]) -> list[str]:
    words = set(WORDS.findall(title.lower()))
    scored = sorted(
        ((len(words & candidate_words), key) for key, candidate_words in candidates),
        reverse=True,
    )
    return list(dict.fromkeys(key for score, key in scored if score))[:3]


def hints(title: str, candidates: list[tuple[str, str]]) -> list[str]:
    """Up to three targets sharing words with the item's title, best first."""
    return _hints_from(title, _candidate_words(candidates))


def open_needs(root: Path, study) -> list[dict[str, JsonValue]]:
    """Each exercise part-map need without a Study link or a reason, with candidate passages."""
    from tum_mcp.course.checks.plans import gated, plans

    if not study:
        return []
    titles = _candidate_words(_titles(study, None, None, None, "study"))
    return [
        {
            "item": plan.item,
            "part": part.part,
            "need": need.idea,
            "hints": _hints_from(need.idea, titles),
        }
        for plan in plans(root)
        if not gated(plan.item)
        for part in plan.parts
        for need in part.needs
        if need.unit is None and not need.reason
    ]


def _page_candidates(study, lectures) -> dict[str, list[dict]]:
    """Suggest overlaps only within the same source revision. Never infer a link."""
    if not study or not lectures:
        return {}

    def bounds(pages: str) -> tuple[int, int]:
        first, _, last = pages.partition("-")
        return int(first), int(last or first)

    by_source = {}
    for unit in study.units:
        versions = {source.key: source.sha256 for source in unit.sources}
        heading = unit.title
        for block in unit.blocks:
            heading = block.title or heading
            if block.key and block.pages:
                key = block.sources[0]
                by_source.setdefault((key, versions[key]), []).append((unit.key, heading, block))
    result = {}
    for lecture in lectures.lectures:
        versions = {source.key: source.sha256 for source in lecture.sources}
        for entry in lecture.entries:
            if not entry.pages:
                continue
            key = entry.sources[0]
            first, last = bounds(entry.pages)
            ranked = []
            for unit_key, heading, block in by_source.get((key, versions.get(key)), []):
                start, end = bounds(block.pages)
                overlap = min(last, end) - max(first, start) + 1
                if overlap > 0:
                    score = overlap / (max(last, end) - min(first, start) + 1)
                    ranked.append(
                        (
                            score,
                            {
                                "target": f"{unit_key}#{block.key}",
                                "source": key,
                                "pages": block.pages,
                                "section": getattr(block, "term", None) or heading,
                            },
                        )
                    )
            if ranked:
                ranked.sort(key=lambda hit: -hit[0])
                result[f"lecture/{lecture.key}/{entry.key}"] = [hit for _, hit in ranked[:3]]
    return result


def report(root: Path, study, exercises, exam, lectures) -> dict[str, JsonValue]:
    open_pairs = undecided(root, study, exercises, exam, lectures)
    needs = open_needs(root, study)
    matches = _page_candidates(study, lectures)
    candidates_by_target: dict[Target, list[tuple[str, frozenset[str]]]] = {}

    def target_candidates(target: Target) -> list[tuple[str, frozenset[str]]]:
        if target not in candidates_by_target:
            candidates_by_target[target] = _candidate_words(
                _titles(study, exercises, exam, lectures, target)
            )
        return candidates_by_target[target]

    return {
        **({"needs": needs} if needs else {}),
        "undecided": [
            {
                "item": pair.item,
                "target": pair.target,
                "hints": list(
                    dict.fromkeys(
                        [
                            *(hit["target"] for hit in matches.get(pair.item, [])),
                            *_hints_from(pair.title, target_candidates(pair.target)),
                        ]
                    )
                )[:3],
                **({"page_matches": matches[pair.item]} if pair.item in matches else {}),
            }
            for pair in open_pairs
        ],
        "next": (
            "Link each one in its content (exercise prerequisites, concept units or passages, "
            "concept exercises, note or highlight passage, unit lectures), or record no match: "
            "tum-mcp study links PROJECT --none ITEM --target TARGET --reason TEXT."
            if open_pairs
            else "Every item is linked or has a current reason."
        ),
    }


def record_none(root: Path, study, exercises, exam, lectures, item: str, target: str, reason: str):
    present = outlines(study, exercises, exam, lectures)
    pairs = {
        (pair.item, pair.target)
        for pair in linkables(study, exercises, exam, lectures, present=present)
    }
    if (item, target) not in pairs:
        raise CampusError(Code.ACTION_REQUIRED, f"{item} needs no {target} link decision.")
    kept = [d for d in read_decisions(root).decisions if (d.item, d.target) != (item, target)]
    decision = Decision(item=item, target=target, reason=reason, outline=present[target])
    body = Decisions(decisions=(*kept, decision)).model_dump_json(indent=2).encode()
    name = private_name(root, "links.json")
    apply(root, (Write(name, read_bytes(root / name), body),))
    return json.loads(decision.model_dump_json())
