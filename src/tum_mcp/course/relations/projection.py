"""Project explicit workspace relationships without inventing concept equivalence."""

from tum_mcp.course.checks.links import outlines
from tum_mcp.course.content.study import SourceVersion, term_markers
from tum_mcp.course.lecture.content import Highlight
from tum_mcp.course.ledger.coverage import outcome_state
from tum_mcp.course.relations.graph import Edge, Graph, Node, block_records, cited, safe_text
from tum_mcp.course.relations.models import normalized
from tum_mcp.course.relations.store import CourseInputs


def project(inputs: CourseInputs) -> Graph:
    graph = Graph(inputs)
    for key in inputs.resources:
        graph.source(key)
    _study(graph)
    _exercises(graph)
    _exam(graph)
    _lectures(graph)
    _links(graph)
    _gaps(graph)
    return graph


def _topics(graph: Graph) -> dict[str, str]:
    exam = graph.inputs.exam
    return {unit: topic.key for topic in exam.topics for unit in topic.units} if exam else {}


def _study(graph: Graph) -> None:
    content = graph.inputs.study
    if content is None:
        return
    topics = _topics(graph)
    for unit in content.units:
        body = unit.model_dump(mode="json")
        sources = (*unit.sources, *(s for item in unit.explore for s in item.sources))
        owner = graph.add(
            Node(
                f"study/unit/{unit.key}",
                "study",
                "unit",
                unit.title,
                unit.summary,
                safe_text({"blocks": body["blocks"], "objectives": body["objectives"]}),
                body,
                sources,
                {
                    "role": "core",
                    "context": {"title": unit.title, "objectives": body["objectives"]},
                }
                | ({"topic": topics[unit.key]} if unit.key in topics else {}),
                "owner",
            )
        )
        graph.passages(owner, body["blocks"])
        for kind, items, dumped_items in (
            ("question", unit.questions, body["questions"]),
            ("flashcard", unit.flashcards, body["flashcards"]),
        ):
            for item, value in zip(items, dumped_items, strict=True):
                prompt = value.get("prompt") or value.get("front") or item.key
                child = graph.add(
                    Node(
                        f"{owner.id}/{kind}/{item.key}",
                        "study",
                        kind,
                        str(prompt),
                        "",
                        str(prompt),
                        value,
                        cited(unit.sources, item.sources),
                        owner.scope,
                    )
                )
                graph.connect(Edge(owner.id, child.id, "contains"))
        for item, value in zip(unit.explore, body.get("explore", ()), strict=True):
            child = graph.add(
                Node(
                    f"{owner.id}/explore/{item.key}",
                    "study",
                    "explore",
                    item.title,
                    "",
                    safe_text(value),
                    value,
                    item.sources,
                    {"role": "enrichment"},
                    "owner",
                )
            )
            graph.passages(child, value["blocks"])
            graph.connect(Edge(owner.id, child.id, "contains"))


def _exercises(graph: Graph) -> None:
    content = graph.inputs.exercises
    if content is None:
        return
    for group in content.sets:
        for exercise in group.exercises:
            value = exercise.model_dump(mode="json")
            owner = graph.add(
                Node(
                    f"exercises/set/{group.key}/exercise/{exercise.key}",
                    "exercises",
                    "exercise",
                    exercise.title,
                    " ".join(exercise.objectives),
                    safe_text(value["statement"]),
                    value,
                    exercise.sources,
                    {
                        "role": "core",
                        "origin": exercise.kind,
                        "solution_origin": exercise.solution.origin,
                        "context": {
                            "statement": value["statement"],
                            "objectives": value["objectives"],
                            "part_blocks": dict(exercise.part_blocks),
                        },
                    },
                    "owner",
                )
            )
            for step, step_value in zip(exercise.steps, value["steps"], strict=True):
                child = graph.add(
                    Node(
                        f"{owner.id}/step/{step.key}",
                        "exercises",
                        "step",
                        step.purpose,
                        step.prompt,
                        step.prompt,
                        step_value,
                        cited(exercise.sources, step.sources),
                        owner.scope,
                    )
                )
                graph.connect(Edge(owner.id, child.id, "contains"))


def _exam(graph: Graph) -> None:
    exam = graph.inputs.exam
    if exam is None:
        return
    for kind, items in (("concept", exam.concepts), ("pattern", exam.patterns)):
        for item in items:
            value = item.model_dump(mode="json")
            summary = str(value.get("line") or value.get("summary") or "")
            graph.add(
                Node(
                    f"exam/{kind}/{item.key}",
                    "exam",
                    kind,
                    item.title,
                    summary,
                    safe_text(value),
                    value,
                    item.sources,
                    {"role": "core", "origin": "authored", "topic": item.topic},
                )
            )
    for sitting in exam.sittings:
        for variant in sitting.variants:
            refs = tuple(SourceVersion(key=s.key, sha256=s.sha256) for s in variant.sources)
            variant_body = variant.model_dump(mode="json")
            scope = {
                "role": "core",
                "origin": "past",
                "relevance": sitting.relevance,
                "source_roles": variant_body["sources"],
            }
            owner = graph.add(
                Node(
                    f"exam/sitting/{sitting.key}/variant/{variant.key}",
                    "exam",
                    "variant",
                    sitting.label + ": " + variant.label,
                    "",
                    "",
                    variant_body,
                    refs,
                    scope,
                    "owner",
                )
            )
            for question, value in zip(variant.questions, variant_body["questions"], strict=True):
                child = graph.add(
                    Node(
                        f"{owner.id}/question/{question.key}",
                        "exam",
                        "past_question",
                        f"{sitting.label}, question {question.number}",
                        "",
                        safe_text(value["statement"]),
                        value,
                        refs,
                        scope
                        | {"classification": question.status, "question_number": question.number},
                    )
                )
                graph.connect(Edge(owner.id, child.id, "contains"))
    for mock in exam.mocks:
        mock_body = mock.model_dump(mode="json")
        owner = graph.add(
            Node(
                f"exam/mock/{mock.key}",
                "exam",
                "mock",
                mock.title,
                "",
                "",
                mock_body,
                mock.sources,
                {"role": "core", "origin": "synthetic"},
                "owner",
            )
        )
        for question, value in zip(mock.questions, mock_body["questions"], strict=True):
            child = graph.add(
                Node(
                    f"{owner.id}/question/{question.key}",
                    "exam",
                    "mock_question",
                    f"{mock.title}, question {question.number}",
                    "",
                    safe_text(value["statement"]),
                    value,
                    mock.sources,
                    owner.scope | {"question_number": question.number},
                )
            )
            graph.connect(Edge(owner.id, child.id, "contains"))


def _lectures(graph: Graph) -> None:
    content = graph.inputs.lectures
    if content is None:
        return
    for lecture in content.lectures:
        lecture_body = lecture.model_dump(mode="json")
        scope = {
            "role": "core",
            "lecture": lecture.key,
            "recording": lecture_body["recording"],
            "coverage": lecture_body["coverage"],
        }
        owner = graph.add(
            Node(
                f"lectures/lecture/{lecture.key}",
                "lectures",
                "lecture",
                lecture.title,
                lecture.summary,
                "",
                lecture_body,
                lecture.sources,
                scope,
                "owner",
            )
        )
        dumped_entries = [*lecture_body["notes"], *lecture_body["highlights"]]
        for entry, value in zip(lecture.entries, dumped_entries, strict=True):
            if isinstance(entry, Highlight):
                title = entry.title
                body = safe_text([entry.teaches, *entry.points])
            else:
                title = entry.text
                body = entry.text
            child = graph.add(
                Node(
                    f"{owner.id}/section/{entry.key}",
                    "lectures",
                    "section",
                    title,
                    "",
                    body,
                    value,
                    cited(lecture.sources, entry.sources),
                    scope,
                )
            )
            graph.connect(Edge(owner.id, child.id, "contains"))


def _links(graph: Graph) -> None:
    if study := graph.inputs.study:
        definitions: dict[str, str] = {}
        for unit in study.units:
            owner = f"study/unit/{unit.key}"
            unit_payload = graph.nodes[owner].payload
            blocks = unit_payload["blocks"] if isinstance(unit_payload, dict) else []
            for block in block_records(blocks):
                if block.get("kind") == "definition" and isinstance(block.get("term"), str):
                    ref = f"{owner}/block/{block.get('key')}"
                    definitions[normalized(block["term"])] = ref if ref in graph.nodes else owner
            for question in unit.questions:
                for passage in question.recall:
                    graph.connect(
                        Edge(
                            _passage(passage.unit or unit.key, passage.block),
                            f"{owner}/question/{question.key}",
                            "prerequisite_of",
                            note=passage.cue,
                        )
                    )
            linked = [
                item.key
                for item in (graph.inputs.lectures.lectures if graph.inputs.lectures else ())
                if any(p.unit == unit.key for p in item.passages)
            ]
            for lecture in dict.fromkeys((*unit.lectures, *linked)):
                graph.connect(Edge(owner, f"lectures/lecture/{lecture}", "linked_lecture"))
        for unit in study.units:
            owner = f"study/unit/{unit.key}"
            for term in term_markers(graph.nodes[owner].payload):
                if target := definitions.get(normalized(term)):
                    if target != owner:
                        graph.connect(Edge(owner, target, "mentions", "lexical"))
    exercises = {
        exercise.key: f"exercises/set/{group.key}/exercise/{exercise.key}"
        for group in (graph.inputs.exercises.sets if graph.inputs.exercises else ())
        for exercise in group.exercises
    }
    if content := graph.inputs.exercises:
        for group in content.sets:
            for exercise in group.exercises:
                ref = exercises[exercise.key]
                for need in exercise.prerequisites:
                    graph.connect(
                        Edge(
                            _passage(need.unit, need.block),
                            ref,
                            "prerequisite_of",
                            note=need.explanation,
                        )
                    )
                for original in exercise.distilled_from:
                    graph.connect(Edge(ref, exercises[original], "distills"))
    if exam := graph.inputs.exam:
        past = {
            question.key: f"{variant_ref}/question/{question.key}"
            for sitting in exam.sittings
            for variant in sitting.variants
            for variant_ref in (f"exam/sitting/{sitting.key}/variant/{variant.key}",)
            for question in variant.questions
        }
        for concept in exam.concepts:
            ref = f"exam/concept/{concept.key}"
            for unit in concept.units:
                graph.connect(Edge(ref, f"study/unit/{unit}", "linked_teaching"))
            for passage in concept.passages:
                graph.connect(Edge(ref, _passage(passage.unit, passage.block), "linked_teaching"))
            for link in concept.exercises:
                graph.connect(Edge(exercises.get(link.exercise, link.exercise), ref, "practices"))
            if concept.workflow_from:
                graph.connect(Edge(ref, f"exam/pattern/{concept.workflow_from}", "shows_workflow"))
        for link in exam.links:
            graph.connect(
                Edge(
                    f"exam/concept/{link.start}",
                    f"exam/concept/{link.end}",
                    "prerequisite_of" if link.kind == "requires" else link.kind,
                    note=link.note or "",
                )
            )
        for pattern in exam.patterns:
            for concept in pattern.concepts:
                graph.connect(
                    Edge(f"exam/pattern/{pattern.key}", f"exam/concept/{concept}", "uses_concept")
                )
            for example in pattern.examples:
                if example.question in past:
                    graph.connect(
                        Edge(
                            f"exam/pattern/{pattern.key}", past[example.question], "worked_example"
                        )
                    )
        for sitting in exam.sittings:
            for variant in sitting.variants:
                for question in variant.questions:
                    for need in question.guidance.prerequisites if question.guidance else ():
                        graph.connect(
                            Edge(
                                _passage(need.unit, need.block),
                                past[question.key],
                                "prerequisite_of",
                                note=need.explanation,
                            )
                        )
        for mock in exam.mocks:
            for question in mock.questions:
                for need in question.guidance.prerequisites if question.guidance else ():
                    graph.connect(
                        Edge(
                            _passage(need.unit, need.block),
                            f"exam/mock/{mock.key}/question/{question.key}",
                            "prerequisite_of",
                            note=need.explanation,
                        )
                    )
                for key in question.varies_from:
                    graph.connect(
                        Edge(
                            f"exam/mock/{mock.key}/question/{question.key}",
                            past[key],
                            "varies_from",
                            note=question.change_note or "",
                        )
                    )
        for node in tuple(graph.nodes.values()):
            if node.kind in {"past_question", "mock_question"} and isinstance(node.payload, dict):
                for kind in ("concept", "pattern"):
                    for key in node.payload.get(kind + "s", []):
                        graph.connect(
                            Edge(
                                node.id,
                                f"exam/{kind}/{key}",
                                "assesses" if kind == "concept" else "uses_pattern",
                            )
                        )
    for lecture in graph.inputs.lectures.lectures if graph.inputs.lectures else ():
        for chapter in lecture.chapters:
            for moment in chapter.moments:
                graph.connect(
                    Edge(
                        f"lectures/lecture/{lecture.key}",
                        _passage(moment.passage.unit, moment.passage.block),
                        "clarifies",
                        note=f"{chapter.title} · {moment.at:g} s",
                    )
                )
        for entry in lecture.entries:
            if entry.passage:
                graph.connect(
                    Edge(
                        f"lectures/lecture/{lecture.key}/section/{entry.key}",
                        _passage(entry.passage.unit, entry.passage.block),
                        "clarifies",
                    )
                )
    if ledger := graph.inputs.ledger:
        for entry in ledger.sources:
            for outcome in entry.outcomes:
                node = graph.add(
                    Node(
                        f"coverage/{entry.source}/{outcome.key}",
                        "coverage",
                        "outcome",
                        outcome.text,
                        "",
                        "",
                        outcome.model_dump(mode="json"),
                        scope={
                            "role": outcome.role,
                            "status": outcome_state(outcome),
                            "availability": entry.status.availability,
                        },
                    )
                )
                graph.connect(Edge(node.id, graph.source(entry.source), "coverage_of"))
                for unit in outcome.units:
                    graph.connect(Edge(node.id, f"study/unit/{unit}", "covered_by"))
                for ref in outcome.explore:
                    graph.connect(
                        Edge(node.id, f"study/unit/{ref.unit}/explore/{ref.item}", "covered_by")
                    )


def _passage(unit: str, block: str | None) -> str:
    return f"study/unit/{unit}" + (f"/block/{block}" if block else "")


def _gaps(graph: Graph) -> None:
    """Recorded "no link fits" decisions, kept only while the target outline is unchanged."""
    inputs = graph.inputs
    if inputs.decisions is None:
        return
    present = outlines(inputs.study, inputs.exercises, inputs.exam, inputs.lectures)
    for decision in inputs.decisions.decisions:
        if present.get(decision.target) != decision.outline:
            continue
        match decision.item.split("/"):
            case ["exercises", group, exercise]:
                ref = f"exercises/set/{group}/exercise/{exercise}"
            case ["lecture", lecture, note]:
                ref = f"lectures/lecture/{lecture}/section/{note}"
            case ["study", unit]:
                ref = f"study/unit/{unit}"
            case [item] if item.startswith("concept:"):
                ref = f"exam/concept/{item.removeprefix('concept:')}"
            case _:
                continue
        graph.gaps.setdefault(ref, []).append(
            {"item": decision.item, "target": decision.target, "reason": decision.reason}
        )
