"""Read Exam content, derive every statistic in code, and project it for the app."""

import re
from collections import Counter, defaultdict
from pathlib import Path

from pydantic import JsonValue, ValidationError

from tum_mcp.course.checks.report import (
    PARAGRAPH_SENTENCES,
    PARAGRAPH_WORDS,
    _sentences,
    echoed_meanings,
    generic_meanings,
    math_word_flag,
    math_words,
    plain_math,
    redeclared_meanings,
    renamed_meanings,
    slash_quotients,
    typed_math_labels,
    unexplained_variables,
    visual_state_flags,
)
from tum_mcp.course.content.exam import (
    CONSIDERED,
    NEAR_VERBATIM,
    ExamContent,
    Mock,
    PastQuestion,
    Pattern,
    SourceRole,
    block_text,
    concept_revision,
    mock_revision,
    pattern_revision,
    shingles,
    similarity,
    variant_revision,
)
from tum_mcp.course.content.exercises import ExerciseContent
from tum_mcp.course.content.latex import inline_math
from tum_mcp.course.content.store import file_digest, locate, read_document
from tum_mcp.course.content.study import (
    Block,
    DiagramBlock,
    SourceVersion,
    StudyContent,
    TextBlock,
    compile_formulas,
    has_visual,
)
from tum_mcp.course.project.models import StudyState
from tum_mcp.course.project.store import confined
from tum_mcp.errors import CampusError, Code

# Ordering weights (sitting occurrence, points share, recent occurrence); missing parts
# are dropped and the rest renormalized. The order guides study; it is not a probability.
WEIGHTS = {"sittings": 0.6, "points": 0.25, "recent": 0.15}
RECENT = 3
# Flexible targets (decision D11): reported for the agent to judge, never enforced.
TARGETS = {
    "concept_line": 240,
    "workflow_steps": 8,
    "cues": 6,
    "map_nodes": 80,
    "mock_minutes_tolerance": 0.15,
    "scale_share": 0.2,
    "similar_statement": 0.5,
    "topic_share_gap": 0.15,
}


def read_exam(root: Path) -> ExamContent | None:
    document = read_document(root, "exam")
    if document is None:
        return None
    try:
        return ExamContent.model_validate(document)
    except ValidationError as error:
        problems = [
            locate("exam", document, item["loc"]) + ": " + item["msg"].removeprefix("Value error, ")
            for item in error.errors(include_input=False)
        ]
        raise CampusError(
            Code.INVALID_RESPONSE, "Invalid Exam content: " + "; ".join(problems[:5])
        ) from None


def stale_exam(
    root: Path,
    state: StudyState,
    content: ExamContent,
    *,
    digests: dict[Path, str] | None = None,
) -> tuple[str, ...]:
    """Items whose cited sources changed; only these need review before the next build."""
    return tuple(stale_exam_sources(root, state, content, digests=digests))


def stale_exam_sources(
    root: Path,
    state: StudyState,
    content: ExamContent,
    owners: set[str] | None = None,
    *,
    digests: dict[Path, str] | None = None,
) -> dict[str, tuple[str, ...]]:
    """Find changed source keys by Exam record, optionally limited to displayed records."""
    if state.course.key != content.course_key:
        raise CampusError(Code.SCOPE_DENIED, "Exam belongs to a different course.")
    resources = {item.resource.key: item for item in state.resources}
    seen = {} if digests is None else digests
    current: dict[tuple[str, str], bool] = {}

    def fresh(key: str, sha256: str) -> bool:
        if (key, sha256) not in current:
            stored = resources.get(key)
            relative = stored.path if stored else None
            path = confined(root, relative) if relative else None
            current[(key, sha256)] = bool(
                stored
                and stored.status == "current"
                and stored.sha256 == sha256
                and path is not None
                and path.is_file()
                and file_digest(path, seen) == sha256
            )
        return current[(key, sha256)]

    records: dict[str, tuple[SourceVersion | SourceRole, ...]] = {
        **({"profile": content.profile.sources} if content.profile else {}),
        **{f"concept:{item.key}": item.sources for item in content.concepts},
        **{f"pattern:{item.key}": item.sources for item in content.patterns},
        **{f"mock:{item.key}": item.sources for item in content.mocks},
    }
    records.update(
        (f"variant:{variant.key}", variant.sources)
        for sitting in content.sittings
        for variant in sitting.variants
    )
    return {
        owner: changed
        for owner, sources in records.items()
        if (owners is None or owner in owners)
        and (
            changed := tuple(
                source.key for source in sources if not fresh(source.key, source.sha256)
            )
        )
    }


def exam_surface_sources(content: ExamContent, items: set[str]) -> dict[str, set[str]]:
    """Source-bearing records rendered by each selected Exam item."""
    surfaces: dict[str, set[str]] = {}
    concepts = {concept.key: concept for concept in content.concepts}
    past = content.past_questions()

    def entries(keys: set[str]) -> set[str]:
        records = {f"concept:{key}" for key in keys}
        records.update(
            f"pattern:{concepts[key].workflow_from}" for key in keys if concepts[key].workflow_from
        )
        # A tested entry displays its occurrence across considered past sittings.
        tested = {key for key in keys if concepts[key].basis == "tested"}
        records.update(
            f"variant:{variant.key}"
            for sitting, variant, question in past.values()
            if sitting.relevance in CONSIDERED
            and question.status == "classified"
            and tested.intersection(question.concepts)
        )
        return records

    if "exam/sheet" in items:
        surfaces["exam/sheet"] = entries(set(concepts))
    for pattern in content.patterns:
        item = f"exam/pattern/{pattern.key}"
        if item in items:
            examples = {example.question for example in pattern.examples if example.question}
            surfaces[item] = {
                f"pattern:{pattern.key}",
                *entries(set(pattern.concepts)),
                *(
                    f"variant:{variant.key}"
                    for _, variant, question in past.values()
                    if question.key in examples or pattern.key in question.patterns
                ),
            }
    for mock in content.mocks:
        selected = {f"exam/mock/{mock.key}/{question.key}" for question in mock.questions} & items
        if selected:
            # All questions are rendered on the mock's shared route. Only timed mocks
            # show the profile's allowed-aids field.
            records = {
                f"mock:{mock.key}",
                *entries({key for q in mock.questions for key in q.concepts}),
            }
            if mock.kind == "exam" and content.profile and content.profile.allowed_aids:
                records.add("profile")
            surfaces.update((item, records) for item in selected)
    return surfaces


def check_exercise_links(content: ExamContent, exercises: ExerciseContent | None) -> None:
    available = {
        (group.key, exercise.key)
        for group in (exercises.sets if exercises else ())
        for exercise in group.exercises
    }
    for concept in content.concepts:
        for link in concept.exercises:
            if (link.set, link.exercise) not in available:
                raise CampusError(
                    Code.INVALID_RESPONSE,
                    f"Cheatsheet entry {concept.key} links to an unprepared exercise: "
                    f"{link.set}/{link.exercise}.",
                )


def check_unit_links(content: ExamContent, study: StudyContent | None) -> None:
    if study is None:
        return
    units = {unit.key for unit in study.units}
    prerequisites = [
        need
        for question in [
            *(q for _, _, q in content.past_questions().values()),
            *(q for mock in content.mocks for q in mock.questions),
        ]
        if question.guidance
        for need in question.guidance.prerequisites
    ]
    linked = {
        *(key for topic in content.topics for key in topic.units),
        *(key for concept in content.concepts for key in concept.units),
        *(need.unit for need in prerequisites),
        *(passage.unit for concept in content.concepts for passage in concept.passages),
    }
    missing = sorted(linked - units)
    if missing:
        raise CampusError(
            Code.INVALID_RESPONSE, "Exam links to unknown Study topics: " + ", ".join(missing)
        )
    blocks = {unit.key: {block.key for block in unit.blocks if block.key} for unit in study.units}
    links = [
        *prerequisites,
        *(passage for concept in content.concepts for passage in concept.passages),
    ]
    for link in links:
        if link.block and link.block not in blocks[link.unit]:
            raise CampusError(
                Code.INVALID_RESPONSE,
                f"Exam links to block {link.block}, which unit {link.unit} does not have.",
            )


def _considered(content: ExamContent):
    return [sitting for sitting in content.sittings if sitting.relevance in CONSIDERED]


def exam_statistics(content: ExamContent) -> dict[str, JsonValue]:
    """Counts by sitting (one exam) and by variant (Group A/B); outdated sittings excluded."""
    sittings = sorted(_considered(content), key=lambda item: (item.held, item.key))
    recent = {item.key for item in sittings[-RECENT:]}
    variants = [(sitting, variant) for sitting in sittings for variant in sitting.variants]
    classified = [
        question
        for _, variant in variants
        for question in variant.questions
        if question.status == "classified"
    ]
    marked = bool(classified) and all(question.points is not None for question in classified)
    total_points = sum(question.points or 0 for question in classified) if marked else 0
    seen_sittings_by_pattern: dict[str, set[str]] = defaultdict(set)
    seen_variants_by_pattern: dict[str, int] = defaultdict(int)
    points_by_pattern: dict[str, float] = defaultdict(float)
    for sitting, variant in variants:
        variant_patterns: set[str] = set()
        for question in variant.questions:
            if question.status != "classified":
                continue
            variant_patterns.update(question.patterns)
            if question.patterns:
                points_by_pattern[question.patterns[0]] += question.points or 0
        for pat in variant_patterns:
            seen_sittings_by_pattern[pat].add(sitting.key)
            seen_variants_by_pattern[pat] += 1
    instances_by_pattern: dict[str, list[dict[str, JsonValue]]] = defaultdict(list)
    for sitting in content.sittings:
        considered = sitting.relevance in CONSIDERED
        for variant in sitting.variants:
            for question in variant.questions:
                if not question.patterns:
                    continue
                entry: dict[str, JsonValue] = {
                    "question": question.key,
                    "sitting": sitting.key,
                    "paper": variant.key,
                    "label": sitting.label,
                    "variant": variant.label,
                    "number": question.number,
                    "points": question.points,
                    "considered": considered,
                    "stored": bool(question.statement and question.solution),
                }
                for pat in question.patterns:
                    instances_by_pattern[pat].append(dict(entry))
    patterns: dict[str, dict[str, JsonValue]] = {}
    for pattern in content.patterns:
        seen_sittings = seen_sittings_by_pattern.get(pattern.key, set())
        seen_variants = seen_variants_by_pattern.get(pattern.key, 0)
        points = points_by_pattern.get(pattern.key, 0.0)
        instances = instances_by_pattern.get(pattern.key, [])
        held = [item.held for item in sittings if item.key in seen_sittings]
        components = {
            "sittings": len(seen_sittings) / len(sittings) if sittings else None,
            "points": points / total_points if marked and total_points else None,
            "recent": len(seen_sittings & recent) / len(recent) if recent else None,
        }
        available = {name: value for name, value in components.items() if value is not None}
        weight = sum(WEIGHTS[name] for name in available)
        score = (
            sum(WEIGHTS[name] * value for name, value in available.items()) / weight
            if weight
            else 0
        )
        patterns[pattern.key] = {
            "sittings_seen": len(seen_sittings),
            "sittings_considered": len(sittings),
            "variants_seen": seen_variants,
            "variants_considered": len(variants),
            "last_seen": max(held) if held else None,
            "last_label": next(
                (item.label for item in reversed(sittings) if item.key in seen_sittings), None
            ),
            "points_share": round(components["points"], 4)
            if components["points"] is not None
            else None,
            "score": round(score, 6),
            "instances": instances,
        }
    order = sorted(patterns, key=lambda key: (-float(patterns[key]["score"]), key))
    for rank, key in enumerate(order, 1):
        patterns[key]["rank"] = rank
    coverage = content.concept_coverage()
    return {
        "sittings_considered": len(sittings),
        "mock_exams": sum(mock.kind == "exam" for mock in content.mocks),
        "practice_sets": sum(mock.kind == "practice" for mock in content.mocks),
        "sittings_outdated": sum(item.relevance == "outdated" for item in content.sittings),
        "years": [sittings[0].held[:4], sittings[-1].held[:4]] if sittings else [],
        "points_known": marked,
        "patterns": patterns,
        "pattern_order": order,
        "concepts": {
            concept.key: {"sittings_seen": len(coverage.get(concept.key, ()))}
            for concept in content.concepts
        },
        "topic_shares": topic_shares(content, sittings),
    }


def topic_shares(content: ExamContent, sittings=None) -> dict[str, JsonValue]:
    """Weight sittings equally and average their classified variants within each sitting."""
    sittings = _considered(content) if sittings is None else sittings
    topic_of = {pattern.key: pattern.topic for pattern in content.patterns}
    groups = [
        [v for v in sitting.variants if any(q.status == "classified" for q in v.questions)]
        for sitting in sittings
    ]
    groups = [group for group in groups if group]
    variants = [v for group in groups for v in group]
    by_points = bool(variants) and all(
        question.points is not None
        for variant in variants
        for question in variant.questions
        if question.status == "classified"
    )
    shares: dict[str, float] = defaultdict(float)
    for group in groups:
        for variant in group:
            counted = [q for q in variant.questions if q.status == "classified"]
            weights = [q.points if by_points else 1 for q in counted]
            total = sum(weights)
            for question, weight in zip(counted, weights, strict=True):
                if total:
                    shares[topic_of[question.patterns[0]]] += (
                        weight / total / len(group) / len(groups)
                    )
    return {
        "basis": "points" if by_points else "questions",
        "shares": {key: round(value, 4) for key, value in sorted(shares.items())},
    }


def topic_timeline(content: ExamContent) -> list[dict[str, JsonValue]]:
    """Each topic in lecture order with its weight in every considered sitting, by date, and
    the patterns its questions used: evidence for the agent to weigh, never a target."""
    pattern_topic = {pattern.key: pattern.topic for pattern in content.patterns}
    order = {topic.key: topic.order for topic in content.topics}
    rows: dict[str, list[dict[str, JsonValue]]] = defaultdict(list)
    instances: dict[str, dict[str, list[tuple[str, PastQuestion]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for sitting in sorted(_considered(content), key=lambda item: (item.held, item.key)):
        shares: dict[str, list[float]] = defaultdict(list)
        points: dict[str, list[float]] = defaultdict(list)
        variants = [[q for q in v.questions if q.status == "classified"] for v in sitting.variants]
        variants = [questions for questions in variants if questions]
        marked = all(q.points is not None for questions in variants for q in questions)
        for counted in variants:
            weight = {q.key: (q.points or 0.0) if marked else 1.0 for q in counted}
            total = sum(weight.values())
            mine: dict[str, list[PastQuestion]] = defaultdict(list)
            for question in counted:
                topic = pattern_topic[question.patterns[0]]
                mine[topic].append(question)
                instances[topic][question.patterns[0]].append((sitting.key, question))
            for topic, questions in mine.items():
                shares[topic].append(sum(weight[q.key] for q in questions) / total)
                points[topic].append(sum(q.points or 0.0 for q in questions))
        for topic, values in shares.items():
            rows[topic].append(
                {
                    "sitting": sitting.key,
                    "label": sitting.label,
                    "held": sitting.held,
                    "kind": sitting.kind,
                    "points": round(sum(points[topic]) / len(variants), 2) if marked else None,
                    "share": round(sum(values) / len(variants), 4),
                    "variants_seen": len(values),
                    "variants_counted": len(variants),
                }
            )
    timeline: list[dict[str, JsonValue]] = []
    for topic in sorted(rows, key=lambda key: (order.get(key, 1001), key)):
        parts: list[JsonValue] = []
        for key, found in sorted(
            instances[topic].items(), key=lambda item: (-len({s for s, _ in item[1]}), item[0])
        ):
            marks = sorted(q.points for _, q in found if q.points is not None)
            parts.append(
                {
                    "pattern": key,
                    "sittings_seen": len({sitting for sitting, _ in found}),
                    "of": len(rows[topic]),
                    "format": Counter(q.format for _, q in found).most_common(1)[0][0],
                    "points": marks[len(marks) // 2] if marks else None,
                }
            )
        timeline.append(
            {
                "topic": topic,
                "sittings": list[JsonValue](rows[topic]),
                "last_seen": rows[topic][-1]["held"],
                "patterns": parts,
            }
        )
    return timeline


def mock_topics(content: ExamContent, mock: Mock) -> list[str]:
    """The topic of each mock question, in question order."""
    topic_of = {pattern.key: pattern.topic for pattern in content.patterns}
    concept_topic = {concept.key: concept.topic for concept in content.concepts}
    return [
        topic_of[question.patterns[0]] if question.patterns else concept_topic[question.concepts[0]]
        for question in mock.questions
    ]


def _mock_topic_shares(content: ExamContent, mock: Mock) -> dict[str, float]:
    shares: dict[str, float] = defaultdict(float)
    for question, topic in zip(mock.questions, mock_topics(content, mock), strict=True):
        shares[topic] += question.points / mock.points
    return {key: round(value, 4) for key, value in sorted(shares.items())}


# Cheatsheet targets that a review must fix or keep with a reason, by report measure.
SHEET_FLAGS = {
    "procedure entry without steps": "method_without_steps",
    "meanings that only rename": "renamed_meaning",
    "meanings that say only 'given'": "generic_meaning",
    "line characters": "long_line",
    "plain mathematics": "sheet_plain_math",
    "displayed quotient with a slash": "slash_quotient",
    "line repeats the formula": "line_repeats_formula",
    "dense paragraph": "sheet_dense_paragraph",
    "variable meanings written as prose": "prose_legend",
}
# "\(b\): maximum branching, \(d\): ..." spells out a meaning list in a sentence.
PROSE_LEGEND = re.compile(r"(?:\\\([^()]{1,30}?\\\)|\b[A-Za-z]\b)\s*:\s+[a-z]")
# A workflow line that computes a value ("Compute the expected utility", "normalize by the
# sum"); a check, choice or report of a result is not a computation.
COMPUTING = re.compile(
    r"\b(?:comput|calculat|multipl|sums?\b|add up|averag|normali[sz]|weight|estimat|"
    r"marginali[sz]|divid|solv|evaluat)",
    re.IGNORECASE,
)
NOT_COMPUTING = re.compile(
    r"^\s*(?:check|verify|confirm|state|identify|choose|select|stop|report|interpret|decide|name)\b",
    re.IGNORECASE,
)
# An inline formula in an apply text: an equation, sum, fraction or product in LaTeX.
INLINE_FORMULA = re.compile(r"\\\((?:(?!\\\)).)*?(?:=|\\sum|\\frac|\\prod|\\cdot|\\times)", re.S)


def _unformulated(workflow: list[dict]) -> list[str]:
    """Workflow lines that compute a value but show no formula or code to compute it with."""
    lines = [
        (line, apply or {})
        for step in workflow
        for line, apply in (
            (step["do"], step.get("apply")),
            *((case["then"], case.get("apply")) for case in step.get("cases") or ()),
        )
    ]
    return [
        line
        for line, apply in lines
        if COMPUTING.search(line)
        and not NOT_COMPUTING.search(line)
        and not (apply.get("math") or apply.get("code"))
        and not INLINE_FORMULA.search(apply.get("text") or "")
    ]


def _map_flags(content: ExamContent) -> list[dict[str, JsonValue]]:
    """Every cheatsheet has a semester map: each idea on it shows what it builds on, leads to
    or is confused with. An idea with no link worth drawing leaves the map (`on_map: false`)."""
    on_map = [concept.key for concept in content.concepts if concept.on_map]
    if len(content.concepts) < 2:
        return []
    if not on_map:
        detail = "No idea is on the semester map; put the core ideas on it and link them."
    else:
        linked = {key for link in content.links for key in (link.start, link.end)}
        isolated = [key for key in on_map if key not in linked]
        if not isolated:
            return []
        detail = (
            f"{len(isolated)} of {len(on_map)} ideas on the semester map have no link, such as "
            f"{', '.join(isolated[:4])}. Link each to what it builds on (`requires`, `derives`) "
            "or is confused with (`contrasts`), or set `on_map: false` for supporting detail."
        )
    return [{"item": "exam/sheet", "flag": "unlinked_map", "detail": detail}]


def exam_item_flags(content: ExamContent | None) -> list[dict[str, JsonValue]]:
    """Plain-typed mathematics in patterns, past-question help and mocks, and workflows
    that never show the formula, rule or code a step applies."""
    if content is None:
        return []
    texts: dict[str, list[str]] = {}
    worded: dict[str, list[str]] = {}
    pattern_dumps: dict[str, dict] = {}
    for pattern in content.patterns:
        dumped = pattern.model_dump(mode="json")
        pattern_dumps[pattern.key] = dumped
        key = f"exam/pattern/{pattern.key}"
        texts[key] = plain_math(dumped)
        worded[key] = math_words(dumped)
    for _, _, question in content.past_questions().values():
        if question.patterns:
            dumped = question.model_dump(mode="json")
            key = f"exam/pattern/{question.patterns[0]}"
            texts.setdefault(key, []).extend(plain_math(dumped))
            worded.setdefault(key, []).extend(math_words(dumped))
    for mock in content.mocks:
        for question in mock.questions:
            dumped = question.model_dump(mode="json")
            key = f"exam/mock/{mock.key}/{question.key}"
            texts[key] = plain_math(dumped)
            worded[key] = math_words(dumped)
    # A wholly verbal workflow is fine: only a step that computes needs its formula.
    bare: list[dict[str, JsonValue]] = []
    bare += [
        {
            "item": f"exam/pattern/{pattern.key}",
            "flag": "bare_workflow",
            "detail": f"{len(lines)} step(s) compute a value without showing the formula, such "
            f"as '{lines[0][:80]}'. Put the formula under `apply`: `math` with its `symbols`, or "
            r"inline in `text` (\(EU(a) = \sum_s P(s \mid a)\,U(s)\)); words such as "
            "'multiply and sum' are not a formula.",
        }
        for pattern in content.patterns
        if pattern.workflow and (lines := _unformulated(pattern_dumps[pattern.key]["workflow"]))
    ]
    bare += [
        {
            "item": f"exam/pattern/{pattern.key}",
            "flag": "bare_rules",
            "detail": f"{len(lines)} of {len(pattern.workflow)} steps show nothing to apply, such "
            f"as '{lines[0][:80]}'. Show the rule each step applies under `apply`: the order "
            "key, the tie or stop rule, the test, the formula or the code. Only a judgement step "
            "that applies no rule has none.",
        }
        for pattern in content.patterns
        if 2 * len(lines := [s.do for s in pattern.workflow if not s.apply and not s.cases])
        > len(pattern.workflow)
    ]
    bare += [
        {
            "item": f"exam/pattern/{pattern.key}",
            "flag": "hidden_cases",
            "detail": f"A step's `apply` lists rules for different situations, such as "
            f"'{text[:80]}'. Make each situation a case on that step, with an example per case.",
        }
        for pattern in content.patterns
        if (
            text := next(
                (
                    step.apply.text
                    for step in pattern.workflow
                    if not step.cases
                    and step.apply
                    and step.apply.text
                    and len(_SITUATION.findall(step.apply.text)) > 1
                ),
                "",
            )
        )
    ]
    bare += [math_word_flag(item, words) for item, words in worded.items() if words]
    bare += _map_flags(content)
    return bare + [
        {
            "item": item,
            "flag": "plain_math",
            "detail": f"{len(found)} text(s) type mathematics as plain characters, such as "
            f"'{found[0]}'. Write every symbol, variable and formula as inline LaTeX.",
        }
        for item, found in texts.items()
        if found
    ]


# A sentence that opens with its own situation ("For DFS tree completeness, ..."): two in one
# `apply` are cases the step hides.
# A sentence that opens a situation: "For bidirectional search ...", or a short label that
# maps a situation to its rule ("Tree treated uniformly: Composite.").
_SITUATION = re.compile(
    r"(?:^|(?<=[.;]\s))(?:(?:For|If|When|With)\s+(?!each\b|every\b|all\b|example\b|instance\b)\w"
    r"|[A-Z][\w-]*(?:\s+[\w-]+){0,5}:\s)"
)


def _concept_targets(
    content: ExamContent, *, dumps: dict[str, dict] | None = None
) -> list[dict[str, JsonValue]]:
    """Report targets for cheatsheet concepts only, dumping each concept once."""
    targets: list[dict[str, JsonValue]] = []

    def flag(item: str, measure: str, value: JsonValue, target: JsonValue) -> None:
        targets.append({"item": item, "measure": measure, "value": value, "target": target})

    for concept in content.concepts:
        dumped = concept.model_dump(mode="json")
        if dumps is not None:
            dumps[concept.key] = dumped
        # A one-line fact is complete as it is; a method needs its steps, as details or as the
        # workflow of the pattern it names.
        if concept.kind in {"procedure", "algorithm"} and not (
            concept.details or concept.workflow_from
        ):
            flag(f"concept:{concept.key}", "procedure entry without steps", concept.kind, [])
        if renamed := renamed_meanings(dumped):
            flag(f"concept:{concept.key}", "meanings that only rename", renamed[:5], [])
        # The formula's spoken reading is plain words by design.
        formula = dumped.get("formula")
        without_plain = (
            {**dumped, "formula": {k: v for k, v in formula.items() if k != "plain"}}
            if isinstance(formula, dict)
            else dumped
        )
        if typed := plain_math(without_plain):
            flag(f"concept:{concept.key}", "plain mathematics", typed[:5], [])
        if concept.formula and "".join(concept.formula.latex.split()) in {
            "".join(span.split()).rstrip(".,;") for span in inline_math(concept.line)
        }:
            flag(f"concept:{concept.key}", "line repeats the formula", concept.line[:120], [])
        # Paragraphs and points, and the captions and descriptions under tables and drawings.
        texts: list[str] = []
        for block in concept.details:
            texts += [*getattr(block, "paragraphs", ()), *getattr(block, "points", ())]
            for name in ("caption", "description", "explanation"):
                if isinstance(text := getattr(block, name, None), str):
                    texts.append(text)
        if dense := [
            text[:80]
            for text in texts
            if len(text.split()) > PARAGRAPH_WORDS or _sentences(text) > PARAGRAPH_SENTENCES
        ]:
            flag(f"concept:{concept.key}", "dense paragraph", dense[:3], [])
        if legends := [
            text[:80] for text in (concept.line, *texts) if len(PROSE_LEGEND.findall(text)) >= 2
        ]:
            flag(f"concept:{concept.key}", "variable meanings written as prose", legends[:3], [])
        if concept.formula and (slashes := slash_quotients(concept.formula.latex)):
            flag(f"concept:{concept.key}", "displayed quotient with a slash", slashes[:5], [])
        if generic := generic_meanings(dumped):
            flag(f"concept:{concept.key}", "meanings that say only 'given'", generic[:5], [])
        if len(concept.line) > TARGETS["concept_line"]:
            flag(
                f"concept:{concept.key}",
                "line characters",
                len(concept.line),
                TARGETS["concept_line"],
            )
    return targets


def sheet_flags(content: ExamContent | None) -> list[dict[str, JsonValue]]:
    """The cheatsheet's report targets as review prompts on the cheatsheet item."""
    if content is None:
        return []
    dumps: dict[str, dict] = {}
    targets = _concept_targets(content, dumps=dumps)
    return [
        {"item": target["item"], "flag": SHEET_FLAGS[measure], "detail": target["value"]}
        for target in targets
        if (measure := str(target["measure"])) in SHEET_FLAGS
    ] + [
        flag
        for concept in content.concepts
        for flag in visual_state_flags(f"concept:{concept.key}", dumps[concept.key])
    ]


RETRIEVED_KINDS = frozenset({"definition", "fact", "theorem", "formula"})


def retrieval_flags(
    exam: ExamContent | None, study: StudyContent | None
) -> list[dict[str, JsonValue]]:
    """Check retrieval in prepared Study passages linked to an entry, within that scope."""
    if exam is None or study is None:
        return []
    asked: dict[str, str] = {
        unit.key: " ".join(
            [card.front + " " + card.back for card in unit.flashcards]
            + [
                " ".join(
                    [question.prompt, question.explanation, *(o.text for o in question.options)]
                )
                for question in unit.questions
            ]
        ).casefold()
        for unit in study.units
    }
    flags: list[dict[str, JsonValue]] = []
    for concept in exam.concepts:
        if concept.kind not in RETRIEVED_KINDS:
            continue
        units = {*concept.units, *(passage.unit for passage in concept.passages)}
        if not units:
            continue
        if not any(concept.title.casefold() in asked.get(unit, "") for unit in units):
            flags.append(
                {
                    "item": f"concept:{concept.key}",
                    "flag": "unretrieved_entry",
                    "detail": f"No Study flashcard or question asks for '{concept.title}'.",
                }
            )
    return flags


def practice_flags(content: ExamContent | None) -> list[dict[str, JsonValue]]:
    """Prepared practice keeps its optional guidance and visual state usable."""
    if content is None:
        return []

    def line_identity(text: str) -> str:
        return " ".join(text.lower().split()).rstrip(".;:!?")

    considered_by_pattern: dict[str, list[PastQuestion]] = defaultdict(list)
    for sitting in content.sittings:
        if sitting.relevance not in CONSIDERED:
            continue
        for variant in sitting.variants:
            for question in variant.questions:
                if question.status != "classified":
                    continue
                for pat in question.patterns:
                    considered_by_pattern[pat].append(question)
    question_dumps: dict[str, dict] = {}
    flags: list[dict[str, JsonValue]] = []
    for mock in content.mocks:
        for question in mock.questions:
            key = f"exam/mock/{mock.key}/{question.key}"
            # Older sets may print options inside a statement. Keep them readable
            # while requiring a usable selection on the next preparation or review.
            if question.format == "choice" and not (
                question.printed_options
                or (question.check and question.check.kind == "choice")
                or (
                    question.part_checks
                    and all(c and c.kind == "choice" for c in question.part_checks)
                )
            ):
                flags.append(
                    {
                        "item": key,
                        "flag": "missing_choices",
                        "detail": "Give printed_options in order or a choice check per group.",
                    }
                )
            flags.extend(visual_state_flags(key, question.model_dump(mode="json")))
    for pattern in content.patterns:
        for number, step in enumerate(pattern.workflow, 1):
            applications = [
                (f"step {number}", step.do, step.apply),
                *(
                    (f"step {number}, case {index}", case.then, case.apply)
                    for index, case in enumerate(step.cases, 1)
                ),
            ]
            for location, summary, applied in applications:
                if (
                    applied
                    and applied.text
                    and not (applied.math or applied.code)
                    and line_identity(applied.text) == line_identity(summary)
                ):
                    flags.append(
                        {
                            "item": f"exam/pattern/{pattern.key}",
                            "flag": "redundant_workflow_detail",
                            "detail": f"Workflow {location} expands to its own summary. "
                            "Omit apply when the one-line rule is complete, or add the "
                            "missing formula, code, condition or useful working detail.",
                        }
                    )
        flags.extend(
            visual_state_flags(f"exam/pattern/{pattern.key}", pattern.model_dump(mode="json"))
        )
        for item in pattern.drill:
            if not item.guide:
                flags.append(
                    {
                        "item": f"exam/pattern/{pattern.key}",
                        "flag": "unguided_practice",
                        "detail": f"Practice '{item.key}' has a solution but no optional guide. "
                        "Prepare staged prompts, hints and explained answers in guide; "
                        "keep help hidden for the initial attempt.",
                    }
                )
        for question in considered_by_pattern.get(pattern.key, ()):
            dumped = question_dumps.get(question.key)
            if dumped is None:
                dumped = question_dumps[question.key] = question.model_dump(mode="json")
            flags.extend(visual_state_flags(f"exam/pattern/{pattern.key}", dumped))
            if question.guidance is None:
                flags.append(
                    {
                        "item": f"exam/pattern/{pattern.key}",
                        "flag": "unguided_practice",
                        "detail": f"Past question '{question.key}' has no prepared guidance. "
                        "Write task-specific guidance.steps with prompts, hints and explained "
                        "checks; a generic solve-the-question step is not a guide.",
                    }
                )
    return flags


def meta_flags(content: ExamContent | None) -> list[dict[str, JsonValue]]:
    """Bookkeeping in the exam and variant labels a pattern page shows."""
    from tum_mcp.course.checks.report import META_REFERENCE, PROVENANCE

    if content is None:
        return []
    bad_labels_by_pattern: dict[str, set[str]] = defaultdict(set)
    for sitting in content.sittings:
        sitting_bad = (
            sitting.label
            if PROVENANCE.search(sitting.label) or META_REFERENCE.search(sitting.label)
            else None
        )
        for variant in sitting.variants:
            variant_bad = (
                variant.label
                if PROVENANCE.search(variant.label) or META_REFERENCE.search(variant.label)
                else None
            )
            if sitting_bad is None and variant_bad is None:
                continue
            for question in variant.questions:
                for pat in question.patterns:
                    if sitting_bad is not None:
                        bad_labels_by_pattern[pat].add(sitting_bad)
                    if variant_bad is not None:
                        bad_labels_by_pattern[pat].add(variant_bad)
    flags: list[dict[str, JsonValue]] = []
    for pattern in content.patterns:
        labels = sorted(bad_labels_by_pattern.get(pattern.key, ()))
        if labels:
            flags.append(
                {
                    "item": f"exam/pattern/{pattern.key}",
                    "flag": "meta_reference",
                    "detail": f"The exam label '{labels[0]}' carries bookkeeping; name the exam "
                    "only and keep where it came from in the ledger.",
                }
            )
    return flags


def _prompted_options(pattern: Pattern) -> list[JsonValue]:
    """Find a choice whose prompt quotes only the keyed option, as displayed."""
    groups = [
        (f"examples[{i}].steps", example.steps) for i, example in enumerate(pattern.examples)
    ] + [(f"drill[{i}].guide", drill.guide) for i, drill in enumerate(pattern.drill)]
    found: list[JsonValue] = []
    for path, steps in groups:
        for index, step in enumerate(steps):
            if not step.case:
                continue
            cases = pattern.workflow[step.step - 1].cases
            labels = [case.then if step.case_options == "then" else case.when for case in cases]
            prompt = " ".join(step.prompt.casefold().split())
            matches = [
                i
                for i, label in enumerate(labels, 1)
                if re.search(
                    r"(?<!\w)" + re.escape(" ".join(label.casefold().split())) + r"(?!\w)", prompt
                )
            ]
            if matches == [step.case]:
                found.append(f"{path}[{index}]")
    return found


def _dense_sheet_text(text: str) -> bool:
    # Expanded instructions can contain several separately rendered paragraphs.
    return any(
        len(part.split()) > PARAGRAPH_WORDS or _sentences(part) > PARAGRAPH_SENTENCES
        for part in re.split(r"\n\s*\n", text)
    )


def _visible_solution_steps(question: PastQuestion) -> list[JsonValue]:
    """Compare frames, ignoring presentation changes such as a new diagram title."""
    if not question.guidance or not question.solution:
        return []

    def traces(blocks: tuple[Block, ...]):
        return [
            block.frames
            for block in blocks
            if isinstance(block, DiagramBlock) and len(block.frames) > 1
        ]

    givens = traces(question.statement)
    answers = [trace for trace in traces(question.solution.blocks) if trace not in givens]
    return [
        step.key
        for step in question.guidance.steps
        if any(trace in answers for trace in traces(step.blocks))
    ]


def exam_report(content: ExamContent) -> dict[str, JsonValue]:
    """What an agent needs before writing forecasts or reviewing: blueprint, risks, targets."""
    statistics = exam_statistics(content)
    history = statistics["topic_shares"]["shares"]
    past = {
        key: shingles(block_text(question.statement))
        for key, (_, _, question) in content.past_questions().items()
        if question.statement
    }
    drilled = {
        concept for pattern in content.patterns if pattern.drill for concept in pattern.concepts
    }
    in_mocks = {concept for mock in content.mocks for q in mock.questions for concept in q.concepts}
    targets = _concept_targets(content)

    def flag(item: str, measure: str, value: JsonValue, target: JsonValue) -> None:
        targets.append({"item": item, "measure": measure, "value": value, "target": target})

    for sitting in content.sittings:
        for variant in sitting.variants:
            if variant.total_points and all(q.points is not None for q in variant.questions):
                listed = sum(q.points or 0 for q in variant.questions)
                if abs(listed - variant.total_points) > 1e-6:
                    flag(
                        f"paper:{variant.key}",
                        "check choices and bonus marks against printed total",
                        listed,
                        variant.total_points,
                    )

    # Compare complete inputs including the picture, parts and options. Common parent
    # material alone cannot make two different tasks duplicates.
    seen_tasks = {}

    def check_repeat(item, blocks, prompt="", parts=(), options=(), check=None):
        choices = (
            tuple(option.text for option in check.options)
            if check and check.kind == "choice"
            else ()
        )
        signature = (
            prompt.strip().casefold(),
            tuple(
                block.model_dump_json(exclude={"sources", "key", "pages", "title"})
                for block in blocks
            ),
            tuple(parts),
            tuple(options) or choices,
        )
        other = seen_tasks.setdefault(signature, item)
        if other != item:
            flag(item, "same task and inputs", other, "change the decision or input")

    for pattern in content.patterns:
        for index, example in enumerate(pattern.examples, 1):
            if example.blocks:
                check_repeat(f"pattern:{pattern.key}/worked/{index}", example.blocks)
        for drill in pattern.drill:
            check_repeat(
                f"pattern:{pattern.key}/drill/{drill.key}",
                drill.blocks,
                drill.prompt,
                check=drill.check,
            )
    for mock in content.mocks:
        for question in mock.questions:
            check_repeat(
                f"mock:{mock.key}/{question.key}",
                (*mock.shared(question.context), *question.statement),
                parts=question.parts,
                options=question.printed_options,
                check=question.check,
            )

    linked = {concept.key for concept in content.concepts if concept.units or concept.passages}
    questions = [
        (f"question:{key}", q.concepts, bool(q.guidance and q.guidance.prerequisites))
        for key, (_, _, q) in content.past_questions().items()
        if q.status == "classified"
    ] + [
        (f"mock:{mock.key}/{q.key}", q.concepts, bool(q.guidance and q.guidance.prerequisites))
        for mock in content.mocks
        for q in mock.questions
    ]
    for item, keys, guided in questions:
        if not keys:
            flag(item, "Recall cheatsheet entries", 0, "link a relevant concept if available")
        if not guided and linked and not linked.intersection(keys):
            flag(item, "Recall lesson links", 0, "link a taught passage if available")

    # Keep these advisory. Sentence boundaries in short rules can be ambiguous.
    for concept in content.concepts:
        dense: list[JsonValue] = ["line"] if _dense_sheet_text(concept.line) else []
        dense.extend(
            f"details[{index}].steps[{step}]"
            for index, block in enumerate(concept.details)
            if isinstance(block, TextBlock)
            for step, text in enumerate(block.steps)
            if _dense_sheet_text(text)
        )
        if dense:
            flag(
                f"concept:{concept.key}",
                "dense sheet instructions",
                dense,
                "Keep the deciding condition and action together. Split extra steps under Expand.",
            )

    for key, (_, _, question) in content.past_questions().items():
        fragments: list[JsonValue] = [
            f"statement[{index}].points[{point}]"
            for index, block in enumerate(question.statement)
            if isinstance(block, TextBlock)
            for point, text in enumerate(block.points)
            if text.strip() == "."
        ]
        if fragments:
            flag(
                f"question:{key}",
                "isolated period in question list",
                fragments,
                "Compare with the paper. Restore missing text or remove an empty bullet.",
            )
        if exposed := _visible_solution_steps(question):
            flag(
                f"question:{key}",
                "solution walkthrough visible before Compare",
                exposed,
                "Keep only givens in step.blocks. Move worked frames to step.explanation.",
            )

    on_map = sum(concept.on_map for concept in content.concepts)
    if on_map > TARGETS["map_nodes"]:
        flag("map", "concepts on the map", on_map, TARGETS["map_nodes"])
    linked = {concept.workflow_from for concept in content.concepts if concept.workflow_from}
    for pattern in content.patterns:
        if prompted := _prompted_options(pattern):
            flag(
                f"pattern:{pattern.key}",
                "prompt repeats only the correct case option",
                prompted,
                "Ask for the missing decision. If the condition is given, use "
                "case_options='then' with distinct actions and feedback for each move.",
            )
        if pattern.key in linked:
            expanded: list[JsonValue] = []
            for index, step in enumerate(pattern.workflow):
                if step.apply and step.apply.text and _dense_sheet_text(step.apply.text):
                    expanded.append(f"workflow[{index}].apply.text")
                for i, case in enumerate(step.cases):
                    if case.apply and case.apply.text and _dense_sheet_text(case.apply.text):
                        expanded.append(f"workflow[{index}].cases[{i}].apply.text")
            if expanded:
                flag(
                    f"pattern:{pattern.key}",
                    "dense sheet instructions",
                    expanded,
                    "Split the linked explanation at the next decision or stopping condition.",
                )
        if len(pattern.workflow) > TARGETS["workflow_steps"]:
            flag(
                f"pattern:{pattern.key}",
                "workflow steps",
                len(pattern.workflow),
                TARGETS["workflow_steps"],
            )
        if len(pattern.cues) > TARGETS["cues"]:
            flag(f"pattern:{pattern.key}", "cues", len(pattern.cues), TARGETS["cues"])
        # A rule can carry over, but a worked value may belong to the old inputs.
        # Keep this advisory: even a repeated number can be a valid constant.
        numeric_reasons = {
            " ".join(pitfall.why.split())
            for pitfall in pattern.pitfalls
            if re.search(r"\d", pitfall.why)
        }
        copied: list[JsonValue] = [
            drill.key
            for drill in pattern.drill
            if " ".join(drill.explanation.split()) in numeric_reasons
        ]
        if copied:
            flag(
                f"pattern:{pattern.key}",
                "numeric pitfall reused as drill feedback",
                copied,
                "Recompute from each drill's inputs and check its Guide and Solution agree.",
            )
        value = pattern.model_dump(mode="json")
        if missing := unexplained_variables(value, task=True):
            flag(f"pattern:{pattern.key}", "variables without a meaning", missing[:5], [])
        if generic := generic_meanings(value):
            flag(f"pattern:{pattern.key}", "meanings that say only 'given'", generic[:5], [])
        if typed := typed_math_labels(value):
            flag(f"pattern:{pattern.key}", "figure labels typing math", typed[:5], [])
        if renamed := renamed_meanings(value):
            flag(f"pattern:{pattern.key}", "meanings that only rename", renamed[:5], [])
        if repeated := redeclared_meanings(value):
            flag(f"pattern:{pattern.key}", "meanings declared more than once", repeated[:5], [])
        if echoed := echoed_meanings(value):
            flag(f"pattern:{pattern.key}", "meanings repeated beside the formula", echoed[:5], [])
    mocks: list[dict[str, JsonValue]] = []
    profile = content.profile
    recurring = topic_timeline(content)
    for mock in content.mocks:
        if mock.kind != "exam":
            continue
        minutes = sum(question.minutes for question in mock.questions)
        scale = sum(q.points for q in mock.questions if q.change == "scale") / mock.points
        shares = _mock_topic_shares(content, mock)
        similar = []
        for question in mock.questions:
            own = shingles(block_text(question.statement))
            best = max(
                ((similarity(own, text), key) for key, text in past.items()), default=(0.0, None)
            )
            if best[1] and TARGETS["similar_statement"] <= best[0] < NEAR_VERBATIM:
                similar.append(
                    {"question": question.key, "past": best[1], "similarity": round(best[0], 3)}
                )
                flag(
                    f"mock:{mock.key}/{question.key}",
                    "similarity to a past statement",
                    round(best[0], 3),
                    TARGETS["similar_statement"],
                )
        if (
            mock.duration_minutes is not None
            and abs(minutes - mock.duration_minutes)
            > TARGETS["mock_minutes_tolerance"] * mock.duration_minutes
        ):
            flag(
                f"mock:{mock.key}", "estimated minutes vs duration", minutes, mock.duration_minutes
            )
        if (
            profile
            and profile.duration_minutes
            and mock.duration_minutes != profile.duration_minutes
        ):
            flag(
                f"mock:{mock.key}",
                "duration vs the real exam",
                mock.duration_minutes,
                profile.duration_minutes,
            )
        if profile and profile.total_points and abs(mock.points - profile.total_points) > 1e-6:
            flag(f"mock:{mock.key}", "points vs the real exam", mock.points, profile.total_points)
        # Real exams follow the lecture order; a mock out of that order is not a likely exam.
        topic_order = {topic.key: topic.order for topic in content.topics}
        sequence = list(dict.fromkeys(mock_topics(content, mock)))
        if sequence != sorted(sequence, key=lambda key: topic_order.get(key, 1001)):
            flag(
                f"mock:{mock.key}",
                "topic order",
                sequence,
                sorted(sequence, key=lambda key: topic_order.get(key, 1001)),
            )
        # Each kind of part past papers asked twice is a part the student can score. Only a
        # question's main (first) pattern counts, as in the history, so a label alone
        # cannot mark a part as practised.
        practised = {question.patterns[0] for question in mock.questions if question.patterns}
        missing = [
            part["pattern"]
            for row in recurring
            if row["topic"] in sequence
            for part in row["patterns"]
            if part["sittings_seen"] >= 2 and part["pattern"] not in practised
        ]
        if missing:
            flag(f"mock:{mock.key}", "recurring patterns not practised", missing, [])
        if scale > TARGETS["scale_share"]:
            flag(
                f"mock:{mock.key}",
                "share of numbers-only variants",
                round(scale, 3),
                TARGETS["scale_share"],
            )
        for topic in sorted(set(history) | set(shares)):
            gap = abs(shares.get(topic, 0) - history.get(topic, 0))
            if history and gap > TARGETS["topic_share_gap"]:
                flag(
                    f"mock:{mock.key}",
                    f"topic share gap ({topic})",
                    round(gap, 3),
                    TARGETS["topic_share_gap"],
                )
        mocks.append(
            {
                "key": mock.key,
                "points": mock.points,
                "minutes": minutes,
                "duration_minutes": mock.duration_minutes,
                "topic_shares": shares,
                "formats": dict(Counter(question.format for question in mock.questions)),
                "difficulty": dict(
                    Counter(str(question.difficulty) for question in mock.questions)
                ),
                "novelty": dict(Counter(question.novelty for question in mock.questions)),
                "scale_share": round(scale, 3),
                "similar_statements": similar,
            }
        )
    # Only the parent and statement are visible before opening help.
    for key, (_, variant, question) in content.past_questions().items():
        shown = (*variant.shared(question.context), *question.statement)
        if (
            question.guidance
            and not has_visual(shown)
            and not question.check
            and not question.printed_options
        ):
            flag(f"question:{key}", "check for missing inputs before Guide", 0, 1)
    review = [
        {
            "question": key,
            "sitting": sitting.key,
            "status": question.status,
            "confidence": question.confidence,
            "reason": question.reason,
        }
        for key, (sitting, _, question) in content.past_questions().items()
        if question.status != "classified" or question.confidence == "low"
    ]
    formats = Counter(
        question.format
        for sitting in _considered(content)
        for variant in sitting.variants
        for question in variant.questions
        if question.status == "classified"
    )
    return {
        "statistics": statistics,
        "blueprint": {
            "profile": profile.model_dump(mode="json", exclude={"sources"}) if profile else None,
            "topic_shares": statistics["topic_shares"],
            "topics": recurring,
            "formats": dict(formats),
            "mocks": mocks,
        },
        "review": review,
        "practice": [
            {"key": mock.key, "questions": len(mock.questions), "points": mock.points}
            for mock in content.mocks
            if mock.kind == "practice"
        ],
        "uncovered_core": sorted(
            concept.key
            for concept in content.concepts
            if concept.tier == "core" and concept.key not in drilled | in_mocks
        ),
        "targets": targets,
    }


def exam_revisions(content: ExamContent) -> dict[str, str]:
    """Revision of every commentable Exam item, keyed as the app's comment anchors."""
    revisions = {f"concept:{item.key}": concept_revision(item) for item in content.concepts}
    revisions |= {f"pattern:{item.key}": pattern_revision(item) for item in content.patterns}
    revisions |= {f"mock:{item.key}": mock_revision(item) for item in content.mocks}
    for sitting in content.sittings:
        for variant in sitting.variants:
            revision = variant_revision(variant)
            revisions |= {f"question:{question.key}": revision for question in variant.questions}
    return revisions


def render_exam(content: ExamContent) -> dict[str, JsonValue]:
    from tum_mcp.course.content.exam_layout import layout

    value = compile_formulas(content.model_dump(mode="json", exclude_none=True))
    for pattern in value.get("patterns", []):
        for task in [*pattern["drill"], *pattern["examples"]]:
            task.pop("prose_reason", None)
    for concept, rendered in zip(content.concepts, value.get("concepts", []), strict=True):
        rendered["revision"] = concept_revision(concept)
    for pattern, rendered in zip(content.patterns, value.get("patterns", []), strict=True):
        rendered["revision"] = pattern_revision(pattern)
    # Resolve before any consumer (paper, deep link or worked example) can drop the parent.
    for paper in [
        *value.get("mocks", []),
        *(v for s in value.get("sittings", []) for v in s["variants"]),
    ]:
        shared = {context["key"]: context["blocks"] for context in paper.pop("contexts", [])}
        for question in paper["questions"]:
            if question.get("context") and question.get("statement"):
                blocks = shared[question["context"]]
                question["context_count"] = len(blocks)
                question["statement"] = [*blocks, *question["statement"]]
            question.pop("prose_reason", None)
    for mock, rendered in zip(content.mocks, value.get("mocks", []), strict=True):
        rendered["revision"] = mock_revision(mock)
        rendered["points"] = mock.points
        if mock.kind == "practice":
            rendered.pop("duration_minutes", None)
    for sitting, rendered_sitting in zip(content.sittings, value.get("sittings", []), strict=True):
        for variant, rendered in zip(sitting.variants, rendered_sitting["variants"], strict=True):
            rendered["revision"] = variant_revision(variant)
            rendered["replayable"] = variant.replayable
    value["statistics"] = exam_statistics(content)
    value["map"] = layout(content)
    return value
