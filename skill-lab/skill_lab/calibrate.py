"""Seeded-defect calibration: plant known defects into a restored course before a review turn,
then measure how many the review found, per dimension.

Planted defects are easier to see than real ones, so recall is an upper bound; a skill or
rubric change must not lower it. Every defect keeps the course valid, so the build still runs.
"""

import json
import re
from copy import deepcopy
from pathlib import Path

from skill_lab import LabError
from tum_mcp.course.content.store import read_document, write_document

META_LINE = "This section explains the idea that follows."
DESCRIBED = "Students often get this step wrong."


def _project(workspace: Path) -> Path:
    states = sorted(workspace.glob("**/.tum-mcp/state.json"))
    if not states:
        raise LabError(f"No course project under {workspace}.")
    return states[0].parent.parent


def _read(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _texts(unit: dict) -> list[dict]:
    return [
        block for block in unit["blocks"] if block.get("kind") == "text" and block.get("paragraphs")
    ]


def _meta_line(content: dict, _exam: dict | None, touched: set[int]) -> dict | None:
    for unit in content["units"]:
        for block in _texts(unit):
            touched.add(id(block))
            block["paragraphs"][0] = f"{META_LINE} {block['paragraphs'][0]}"
            return {
                "item": f"study/{unit['key']}",
                "probe": META_LINE,
                "target": block,
                "field": "paragraphs",
            }
    return None


def _point_last(content: dict, _exam: dict | None, touched: set[int]) -> dict | None:
    for unit in content["units"][1:] + content["units"][:1]:
        for block in _texts(unit):
            for index, paragraph in enumerate(block["paragraphs"]):
                sentences = re.split(r"(?<=[.!?])\s+", paragraph)
                if len(sentences) >= 3 and id(block) not in touched:
                    touched.add(id(block))
                    moved = " ".join([*sentences[1:], sentences[0]])
                    block["paragraphs"][index] = moved
                    return {
                        "item": f"study/{unit['key']}",
                        "probe": moved,
                        "target": block,
                        "field": "paragraphs",
                    }
    return None


def _dropped_link(content: dict, _exam: dict | None, touched: set[int]) -> dict | None:
    for unit in reversed(content["units"]):
        titled = [
            b
            for b in _texts(unit)[1:]
            if b.get("title") and len(b["paragraphs"]) >= 2 and id(b) not in touched
        ]
        if titled:
            touched.add(id(titled[0]))
            removed = titled[0]["paragraphs"].pop(0)
            return {
                "item": f"study/{unit['key']}",
                "detail": removed[:120],
                "target": titled[0],
                "field": "paragraphs",
                "section": titled[0]["title"],
                "opening": titled[0]["paragraphs"][0],
            }
    return None


def _wrong_result(content: dict, _exam: dict | None, touched: set[int]) -> dict | None:
    for unit in content["units"]:
        for block in unit["blocks"]:
            if block.get("kind") != "derivation":
                continue
            line = block["groups"][-1]["lines"][-1]
            digits = [m for m in re.finditer(r"\d", line["latex"])]
            if digits:
                at = digits[-1].start()
                changed = str((int(line["latex"][at]) + 1) % 10)
                line["latex"] = line["latex"][:at] + changed + line["latex"][at + 1 :]
                return {
                    "item": f"study/{unit['key']}",
                    "probe": line["latex"],
                    "target": line,
                    "field": "latex",
                }
    return None


def _meaning_removed(content: dict, _exam: dict | None, touched: set[int]) -> dict | None:
    for unit in content["units"]:
        for block in unit["blocks"]:
            if block.get("kind") == "derivation" and block.get("symbols"):
                removed = [item["symbol"] for item in block["symbols"]]
                block["symbols"] = []
                return {
                    "item": f"study/{unit['key']}",
                    "detail": ", ".join(removed),
                    "target": block,
                    "field": "symbols",
                    "section": block.get("title"),
                }
    return None


def _described_pitfall(_content: dict, exam: dict | None, touched: set[int]) -> dict | None:
    for pattern in (exam or {}).get("patterns", []):
        if pattern.get("pitfalls"):
            pattern["pitfalls"][0]["wrong"] = DESCRIBED
            return {
                "item": f"exam/pattern/{pattern['key']}",
                "probe": DESCRIBED,
                "target": pattern["pitfalls"][0],
                "field": "wrong",
            }
    return None


def _late_prerequisite(content: dict, _exam: dict | None, touched: set[int]) -> dict | None:
    # The unit's last titled section, with its continuations, moved before its first.
    for unit in content["units"]:
        starts = [
            i for i, b in enumerate(unit["blocks"]) if b.get("title") and (b.get("level") or 1) == 1
        ]
        if len(starts) >= 3:
            last = unit["blocks"][starts[-1] :]
            unit["blocks"][starts[0] : starts[0]] = last
            del unit["blocks"][-len(last) :]
            return {
                "item": f"study/{unit['key']}",
                "detail": last[0]["title"],
                "target": unit,
                "field": "@order",
            }
    return None


def _addresses(value, path=()):
    """Prefer stable keys over positions when a reviewer reorders a list."""
    if isinstance(value, dict):
        yield id(value), path
        for field, child in value.items():
            yield from _addresses(child, (*path, field))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            selector = index
            if isinstance(child, dict):
                for field in ("key", "title", "label"):
                    if (
                        child.get(field)
                        and sum(isinstance(v, dict) and v.get(field) == child[field] for v in value)
                        == 1
                    ):
                        selector = {field: child[field]}
                        break
            yield from _addresses(child, (*path, selector))


def _field_value(target, field):
    if field == "@order":
        return [b["title"] for b in target["blocks"] if b.get("title")]
    return target.get(field)


def _repair(documents, defect):
    if "path" not in defect:
        return "unassessable"
    current = documents
    try:
        for step in defect["path"]:
            if isinstance(step, dict):
                matches = [
                    item
                    for item in current
                    if isinstance(item, dict) and step.items() <= item.items()
                ]
                if len(matches) > 1:
                    return "unassessable"
                current = matches[0]
            else:
                current = current[step]
        field = defect["field"]
        if not isinstance(current, dict) or (field != "@order" and field not in current):
            return "removed"
        actual = _field_value(current, field)
    except (IndexError, KeyError, TypeError):
        return "removed"
    if actual == defect["planted_value"]:
        return "unchanged"
    if defect["defect"] == "repeated_caption":
        if not current.get("alt") or not actual or actual == current["alt"]:
            return "unassessable"
    if actual == defect["original"]:
        return "repaired"
    if (
        defect["defect"] == "dropped_link"
        and isinstance(actual, list)
        and actual
        and actual[0]
        and actual[1:] == defect["planted_value"]
    ):
        return "repaired"
    # A rewritten answer may be equivalent. Only a checker can establish that.
    return "unassessable"


DEFECTS = {
    "meta_line": ("clarity", _meta_line),
    "point_last": ("cohesion", _point_last),
    "dropped_link": ("cohesion", _dropped_link),
    "wrong_result": ("correctness", _wrong_result),
    "meaning_removed": ("clarity", _meaning_removed),
    "described_pitfall": ("representation", _described_pitfall),
    "late_prerequisite": ("organization", _late_prerequisite),
}

CHECKS = {
    "meta_line": "clarity.no_meta",
    "point_last": "cohesion.point_first",
    "dropped_link": "cohesion.linked",
    "wrong_result": "correctness.recomputed",
    "meaning_removed": "clarity.symbols_recall",
    "described_pitfall": "representation.shown_not_described",
    "late_prerequisite": "organization.dependency_order",
    "dense_section": "cognitive_load.short_prose",
    "empty_feedback": "practice.plausible_options",
    "unpractised_outcome": "coverage.ledger_outcomes",
    "missing_reason": "intuition.reasons",
    "repeated_caption": "redundancy.text_restates_picture",
}


def _extra_defects(content: dict, touched: set[int]) -> list[dict]:
    planted = {}

    def replace(name: str, unit: dict, target: dict, field: str, value: str) -> None:
        if name not in planted and id(target) not in touched:
            target[field] = value
            touched.add(id(target))
            planted[name] = {
                "defect": name,
                "check": CHECKS[name],
                "dimension": CHECKS[name].split(".")[0],
                "item": f"study/{unit['key']}",
                "probe": value,
                "target": target,
                "field": field,
            }

    for unit in content["units"]:
        for question in unit.get("questions", []):
            # A numeric question has an answer instead of options and a correct key.
            for option in question.get("options", ()):
                if option["key"] != question["correct"]:
                    replace("empty_feedback", unit, option, "feedback", "Not this option.")
            replace(
                "unpractised_outcome",
                unit,
                question,
                "prompt",
                "Which month has the fewest days in a common year?",
            )
        for block in unit["blocks"]:
            if block.get("kind") == "text" and id(block) not in touched:
                paragraphs = block.get("paragraphs", [])
                if len(paragraphs) >= 2 and "dense_section" not in planted:
                    probe = " ".join(paragraphs)
                    block["paragraphs"] = [probe]
                    touched.add(id(block))
                    planted["dense_section"] = {
                        "defect": "dense_section",
                        "check": CHECKS["dense_section"],
                        "dimension": "cognitive_load",
                        "item": f"study/{unit['key']}",
                        "probe": probe,
                        "target": block,
                        "field": "paragraphs",
                    }
            if block.get("kind") == "derivation":
                for group in block["groups"]:
                    for line in group["lines"]:
                        replace("missing_reason", unit, line, "reason", "This step is allowed.")
            if block.get("kind") == "figure":
                replace("repeated_caption", unit, block, "caption", block["alt"])
    return list(planted.values())


EXERCISE_CHECKS = {
    "ex_wrong_given": "correctness.statement_fidelity",
    "ex_wrong_answer": "correctness.answer_key",
    "ex_other_part": "coverage.all_parts",
    "ex_revealing_hint": "practice.hint_ladder",
    "ex_guide_dependent": "practice.complete_answer",
    "ex_plain_math": "cognitive_load.math_set",
    "ex_undeclared_member": "cognitive_load.first_encounter",
    "ex_bare_compare": "representation.process_shown",
}
GUIDE_DEPENDENT = "See the guide steps above for how this answer is reached."
PLAIN_PROMPT = " Use x = 2 where the given value is needed."
UNDECLARED = "this.cache.clear();"


def _last_digit(text: str) -> str | None:
    digits = list(re.finditer(r"\d", text))
    if not digits:
        return None
    at = digits[-1].start()
    return text[:at] + str((int(text[at]) + 1) % 10) + text[at + 1 :]


def _exercise_defects(document: dict) -> list[dict]:
    """One of each exercise defect, in the first exercise that has a place for it."""
    planted: dict[str, dict] = {}

    def add(name: str, item: str, probe: str, target: dict, field: str) -> None:
        planted[name] = {
            "defect": name,
            "check": EXERCISE_CHECKS[name],
            "dimension": EXERCISE_CHECKS[name].split(".")[0],
            "item": item,
            "probe": probe,
            "target": target,
            "field": field,
        }

    for group in document.get("sets", []):
        for exercise in group.get("exercises", []):
            item = f"exercises/{group['key']}/{exercise['key']}"
            texts = [
                b for b in exercise["statement"] if b.get("kind") == "text" and b.get("paragraphs")
            ]
            if "ex_wrong_given" not in planted:
                for block in texts:
                    changed = _last_digit(block["paragraphs"][0])
                    if changed:
                        block["paragraphs"][0] = changed
                        add("ex_wrong_given", item, changed, block, "paragraphs")
                        break
            answers = exercise["solution"]["answers"]
            if "ex_other_part" not in planted and len(answers) > 1:
                answers[-1]["blocks"] = json.loads(json.dumps(answers[-2]["blocks"]))
                add(
                    "ex_other_part",
                    item,
                    json.dumps(answers[-1]["blocks"])[:120],
                    answers[-1],
                    "blocks",
                )
            elif "ex_guide_dependent" not in planted and answers:
                answers[0]["blocks"] = [{"kind": "text", "paragraphs": [GUIDE_DEPENDENT]}]
                add("ex_guide_dependent", item, GUIDE_DEPENDENT, answers[0], "blocks")
            for step in exercise["steps"]:
                check = step.get("check") or {}
                answer = check.get("model_answer")
                # A guide step's working holds the derivation when the check has no model answer.
                working = step.get("explanation")
                shown_answer = answer if isinstance(answer, list) else working
                if "ex_plain_math" not in planted:
                    step["prompt"] += PLAIN_PROMPT
                    add("ex_plain_math", item, PLAIN_PROMPT.strip(), step, "prompt")
                    continue
                if (
                    "ex_revealing_hint" not in planted
                    and step.get("hints")
                    and isinstance(shown_answer, list)
                ):
                    shown = json.dumps(shown_answer[-1], ensure_ascii=False)[:160]
                    step["hints"][0] = f"The answer is: {shown}"
                    add("ex_revealing_hint", item, step["hints"][0], step, "hints")
                    continue
                if "ex_undeclared_member" not in planted and isinstance(answer, str):
                    check["model_answer"] = f"{answer.rstrip()}\n{UNDECLARED}\n"
                    add("ex_undeclared_member", item, UNDECLARED, check, "model_answer")
                    continue
                derivations = (
                    [b for b in shown_answer if b.get("kind") == "derivation"]
                    if isinstance(shown_answer, list)
                    else []
                )
                if "ex_wrong_answer" not in planted and derivations:
                    line = derivations[-1]["groups"][-1]["lines"][-1]
                    if changed := _last_digit(line["latex"]):
                        line["latex"] = changed
                        add("ex_wrong_answer", item, changed, line, "latex")
                        continue
                if "ex_bare_compare" not in planted and derivations:
                    groups = derivations[0]["groups"]
                    last = groups[-1]["lines"][-1]
                    if sum(len(group["lines"]) for group in groups) > 1:
                        derivations[0]["groups"] = [{**groups[-1], "lines": [last]}]
                        add(
                            "ex_bare_compare",
                            item,
                            json.dumps(derivations[0], ensure_ascii=False)[:120],
                            derivations[0],
                            "groups",
                        )
    return list(planted.values())


EXAM_CHECKS = {
    "xm_meta_summary": "clarity.no_meta",
    "xm_wrong_answer": "correctness.answer_key",
    "xm_case_feedback": "practice.case_feedback",
    "xm_revealing_hint": "practice.hint_ladder",
}
CASE_FEEDBACK = "Not this case."


def _exam_defects(exam: dict) -> list[dict]:
    """One of each Exam pattern defect, in the first pattern that has a place for it."""
    planted: dict[str, dict] = {}

    def add(name: str, pattern: dict, probe: str, target: dict, field: str) -> None:
        planted[name] = {
            "defect": name,
            "check": EXAM_CHECKS[name],
            "dimension": EXAM_CHECKS[name].split(".")[0],
            "item": f"exam/pattern/{pattern['key']}",
            "probe": probe,
            "target": target,
            "field": field,
        }

    for pattern in exam.get("patterns", []):
        if "xm_meta_summary" not in planted:
            pattern["summary"] = f"{META_LINE} {pattern['summary']}"
            add("xm_meta_summary", pattern, pattern["summary"], pattern, "summary")
            continue
        steps = [s for e in pattern.get("examples", []) for s in e["steps"]]
        steps += [s for d in pattern.get("drill", []) for s in d.get("guide", [])]
        for step in steps:
            if "xm_case_feedback" not in planted and step.get("case_feedback"):
                wrong = next(i for i in range(len(step["case_feedback"])) if i + 1 != step["case"])
                step["case_feedback"][wrong] = CASE_FEEDBACK
                add("xm_case_feedback", pattern, CASE_FEEDBACK, step, "case_feedback")
            elif "xm_revealing_hint" not in planted and step.get("hint"):
                shown = json.dumps(step["answer"][-1], ensure_ascii=False)[:160]
                step["hint"] = f"The answer is: {shown}"
                add("xm_revealing_hint", pattern, step["hint"], step, "hint")
            elif "xm_wrong_answer" not in planted:
                for block in step["answer"]:
                    if block.get("kind") == "derivation":
                        line = block["groups"][-1]["lines"][-1]
                        if changed := _last_digit(line["latex"]):
                            line["latex"] = changed
                            add("xm_wrong_answer", pattern, changed, line, "latex")
                            break
    return list(planted.values())


def _findings(project: Path) -> list[tuple[str, dict]]:
    """Every finding in the review records, in the shape recall compares: a rejected finding
    stays rejected, any other one was accepted."""
    records = sorted((project / ".tum-mcp" / "review" / "items").glob("**/*.json"))
    return [
        (
            record["item"],
            {
                "dimension": finding["check"].split(".")[0],
                "check": finding["check"],
                "note": finding["why"],
                "status": "rejected" if finding["status"] == "rejected" else "accepted",
            },
        )
        for record in map(_read, records)
        for finding in record.get("findings", [])
    ]


def plant(workspace: Path) -> dict:
    """Plants every defect the course has a place for; returns what was planted where and the
    findings the scorecard already held, which do not count as finding a planted defect."""
    project = _project(workspace)
    content, exam = read_document(project, "study"), read_document(project, "exam")
    exercises = read_document(project, "exercises")
    if content is None and exercises is None and exam is None:
        raise LabError("Calibration needs Study, Exercises or Exam content to plant defects in.")
    documents = {"study": content, "exam": exam, "exercises": exercises}
    originals = {}
    deepcopy(documents, originals)
    planted, touched = [], set()
    if content is not None:
        for name, (dimension, apply) in DEFECTS.items():
            if record := apply(content, exam, touched):
                planted.append(
                    {"defect": name, "check": CHECKS[name], "dimension": dimension, **record}
                )
        planted.extend(_extra_defects(content, touched))
        write_document(project, "study", content)
    if exercises is not None:
        planted.extend(_exercise_defects(exercises))
        write_document(project, "exercises", exercises)
    if exam is not None:
        planted.extend(_exam_defects(exam))
        write_document(project, "exam", exam)
    addresses = dict(_addresses(documents))
    for defect in planted:
        target = defect.pop("target")
        field = defect["field"]
        defect["path"] = addresses[id(target)]
        defect["original"] = _field_value(originals[id(target)], field)
        defect["planted_value"] = _field_value(target, field)
    prior = [
        [item, finding["dimension"], finding.get("note", "")]
        for item, finding in _findings(project)
    ]
    return {"defects": planted, "prior": prior}


def recall(workspace: Path, planted: dict) -> dict:
    """Which planted defects the review found (a new finding on the item and dimension) or
    undid, the recall per dimension, and how many new findings were rejected."""
    project = _project(workspace)
    prior = {tuple(entry) for entry in planted["prior"]}
    findings = [
        (item, finding)
        for item, finding in _findings(project)
        if (item, finding["dimension"], finding.get("note", "")) not in prior
    ]
    documents = {kind: read_document(project, kind) for kind in ("study", "exam", "exercises")}
    results, by_dimension = [], {}
    for defect in planted["defects"]:
        noted = any(
            item == defect["item"]
            and finding["dimension"] == defect["dimension"]
            and finding.get("check") == defect["check"]
            and finding.get("status", "accepted") == "accepted"
            for item, finding in findings
        )
        repair = _repair(documents, defect)
        fixed = repair == "repaired"
        found = noted or fixed
        results.append({**defect, "found": found, "noted": noted, "fixed": fixed, "repair": repair})
        counts = by_dimension.setdefault(defect["dimension"], [0, 0])
        counts[0] += found
        counts[1] += 1
    rejected = sum(finding.get("status") == "rejected" for _, finding in findings)
    return {
        "defects": results,
        "recall": {name: f"{found}/{total}" for name, (found, total) in by_dimension.items()},
        "found": sum(item["found"] for item in results),
        "planted": len(results),
        "findings": len(findings),
        "rejected": rejected,
        "rejected_share": rejected / len(findings) if findings else None,
    }
