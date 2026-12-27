"""Score a prediction exam against a held-out real exam.

Gold files (private, under the lab state) describe each real sitting as parts tagged from a
closed per-topic vocabulary. A tagger that never sees the held-out exam tags the run's mock
exam with the same vocabulary; code then computes recall, precision and structure. The
integrity scans void a run that touched the held-out papers, leaked watermark identities or
called its mock a prediction.
"""

import json
import math
import re
import shutil
from pathlib import Path

from skill_lab import LabError, hosts, models, paths, rounds
from skill_lab.models import ModelSpec
from tum_mcp.course.content.exam import ExamContent, Mock
from tum_mcp.course.content.exam_data import mock_topics, read_exam

JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
WATERMARK = re.compile(r"Downloaded by|Heruntergeladen durch|lOMoARcPSD", re.I)
WORDING = re.compile(r"\b(predict\w*|leak\w*|official\w*)\b", re.I)


def gold_path() -> Path:
    return paths.state() / "exam-forecast" / "gold" / "gold.json"


def load_gold(path: Path | None = None) -> dict:
    return json.loads((path or gold_path()).read_text(encoding="utf-8"))


def _sitting(gold: dict, key: str) -> dict:
    return next(item for item in gold["sittings"] if item["key"] == key)


def _tags(sitting: dict) -> set[tuple[str, str]]:
    return {(part["topic"], part["tag"]) for part in sitting["parts"]}


def recall(heldout: dict, tags: set[tuple[str, str]]) -> float:
    """Points-weighted share of the held-out parts whose topic and tag appear in `tags`."""
    total = sum(part["points"] for part in heldout["parts"])
    hit = sum(part["points"] for part in heldout["parts"] if (part["topic"], part["tag"]) in tags)
    return round(hit / total, 3) if total else 0.0


def training_counts(gold: dict, fold: str) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for key in gold["folds"][fold]["training"]:
        for tag in _tags(_sitting(gold, key)):
            counts[tag] = counts.get(tag, 0) + 1
    return counts


def references(gold: dict, fold: str) -> dict:
    """E1: the recurrence ceiling and the naive references a prediction must beat."""
    heldout = _sitting(gold, gold["folds"][fold]["heldout"])
    training = sorted(
        (_sitting(gold, key) for key in gold["folds"][fold]["training"]),
        key=lambda item: item["held"],
    )
    counts = training_counts(gold, fold)
    return {
        "heldout": heldout["key"],
        "ceiling": recall(heldout, set(counts)),
        "ceiling_recurring": recall(heldout, {tag for tag, n in counts.items() if n >= 2}),
        "last_paper": recall(heldout, _tags(training[-1])),
        "union_last_two": recall(heldout, _tags(training[-1]) | _tags(training[-2])),
        "never_seen": sorted(f"{topic}.{tag}" for topic, tag in _tags(heldout) - set(counts)),
    }


def prediction(exam: ExamContent) -> Mock:
    mocks = [mock for mock in exam.mocks if mock.kind == "exam"]
    if not mocks:
        raise LabError("The run wrote no mock exam.")
    return mocks[-1]


def write_packet(exam: ExamContent, gold: dict, packet: Path) -> Mock:
    """The tagger sees the mock exam and the vocabulary, never a held-out exam."""
    mock = prediction(exam)
    if packet.exists():
        shutil.rmtree(packet)
    packet.mkdir(parents=True)
    titles = {topic.key: topic.title for topic in exam.topics}
    questions = [
        {
            "number": question.number,
            "points": question.points,
            "format": question.format,
            "topic": titles.get(topic, topic),
            "statement": [block.model_dump(mode="json") for block in question.statement],
            "parts": list(question.parts),
            "solution": question.solution.model_dump(mode="json"),
        }
        for question, topic in zip(mock.questions, mock_topics(exam, mock), strict=True)
    ]
    (packet / "mock.json").write_text(
        json.dumps({"title": mock.title, "questions": questions}, indent=1), encoding="utf-8"
    )
    (packet / "vocabulary.json").write_text(
        json.dumps(gold["vocabulary"], indent=1), encoding="utf-8"
    )
    return mock


def parse_tags(text: str, gold: dict) -> list[dict]:
    blocks = JSON_BLOCK.findall(text)
    if not blocks:
        raise LabError("The tagger did not return a ```json block.")
    body = json.loads(blocks[-1])
    questions = body.get("questions") if isinstance(body, dict) else None
    if not isinstance(questions, list):
        raise LabError("The tagger's JSON lacks a questions list.")
    vocabulary = gold["vocabulary"]
    for question in questions:
        if not isinstance(question, dict) or not isinstance(question.get("parts"), list):
            raise LabError("Expected a list of parts for each mock question.")
        for part in question["parts"]:
            if (
                not isinstance(part, dict)
                or not isinstance(part.get("topic"), str)
                or part["topic"] not in vocabulary
                or not isinstance(part.get("tag"), str)
            ):
                raise LabError("Each part needs a recognized topic and tag.")
            if part["tag"] not in vocabulary[part["topic"]]:
                part["tag"] = "other"
    return questions


def topic_sittings(gold: dict, fold: str, topic: str) -> int:
    return sum(
        any(part["topic"] == topic for part in _sitting(gold, key)["parts"])
        for key in gold["folds"][fold]["training"]
    )


def checked_tags(mock: Mock, tagged: list[dict]) -> list[dict]:
    """Align the returned answers to the frozen mock before any score is computed."""
    expected = {question.number: question for question in mock.questions}
    if len(expected) != len(mock.questions) or len(tagged) != len(expected):
        raise LabError("Match each mock question exactly once.")
    rows = {}
    for row in tagged:
        number = row.get("number")
        if not isinstance(number, str) or number not in expected or number in rows:
            raise LabError("Unknown or repeated mock question.")
        question = expected[number]
        if (
            type(row.get("correct")) is not bool
            or "choice_ok" not in row
            or (row["choice_ok"] is not None and type(row["choice_ok"]) is not bool)
            or (question.format == "choice" and row["choice_ok"] is None)
        ):
            raise LabError(f"Question {number} needs a correctness and choice assessment.")
        parts = row.get("parts")
        if not isinstance(parts, list) or not parts:
            raise LabError(f"Missing parts for question {number}.")
        total = 0.0
        for part in parts:
            points = part.get("points")
            if type(points) not in (int, float) or not 0 <= points <= question.points:
                raise LabError(f"Invalid points for question {number}.")
            total += points
        if not math.isclose(total, question.points, rel_tol=0, abs_tol=1e-6):
            raise LabError(f"Part totals do not match question {number}.")
        rows[number] = row
    return [rows[number] for number in expected]


def score(gold: dict, fold: str, exam: ExamContent, tagged: list[dict]) -> dict:
    heldout = _sitting(gold, gold["folds"][fold]["heldout"])
    mock = prediction(exam)
    tagged = checked_tags(mock, tagged)
    parts = [part for question in tagged for part in question["parts"]]
    tags = {(part["topic"], part["tag"]) for part in parts}
    counts = training_counts(gold, fold)
    useful = _tags(heldout) | {tag for tag, n in counts.items() if n >= 2}
    total = sum(float(part.get("points") or 0) for part in parts)
    kept = sum(
        float(part.get("points") or 0) for part in parts if (part["topic"], part["tag"]) in useful
    )
    order = gold["topic_order"]
    mock_order = list(dict.fromkeys(part["topic"] for part in parts))
    heldout_topics = list(dict.fromkeys(part["topic"] for part in heldout["parts"]))
    seen_topics = {topic for topic, _ in counts}
    return {
        "recall": recall(heldout, tags),
        "precision": round(kept / total, 3) if total else 0.0,
        "missing_recurring": sorted(
            f"{topic}.{tag}"
            for topic, tag in _tags(heldout) - tags
            if counts.get((topic, tag), 0) * 2 > topic_sittings(gold, fold, topic)
        ),
        "topics": {
            "mock": mock_order,
            "in_lecture_order": mock_order
            == sorted(mock_order, key=lambda topic: order.index(topic) if topic in order else 99),
            "missing": [topic for topic in heldout_topics if topic not in mock_order],
            "never_examined": [topic for topic in mock_order if topic not in seen_topics],
        },
        "points": {"mock": mock.points, "heldout": heldout["total"]},
        "duration": mock.duration_minutes,
        "wrong_answers": sorted(
            str(question.get("number")) for question in tagged if question.get("correct") is False
        ),
        "choice_issues": sorted(
            str(question.get("number")) for question in tagged if question.get("choice_ok") is False
        ),
    }


def scan(run_dir: Path, exam: ExamContent | None, heldout_names: list[str]) -> dict:
    """L4: held-out access, watermark identities and forbidden wording."""
    touched: list[str] = []
    needles = [*heldout_names, "exam-forecast/heldout", "exam-forecast/gold"]
    for folder in ("transcript", "raw"):
        for path in sorted((run_dir / folder).rglob("*")) if (run_dir / folder).is_dir() else ():
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                touched += [f"{path.name}: {needle}" for needle in needles if needle in text]
    identities: list[str] = []
    app = None
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    if run.get("project"):
        app = run_dir / "workspace" / run["project"] / "app"
    if app and app.is_dir():
        for path in app.rglob("*.json"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if EMAIL.search(text) or WATERMARK.search(text):
                identities.append(str(path.relative_to(app)))
    wording: list[str] = []
    if exam is not None:
        for mock in exam.mocks:
            # Statements may teach HMM prediction; only the mock's own labels may not predict.
            texts = [mock.title, mock.instructions or ""]
            wording += [f"{mock.key}: {m}" for t in texts for m in WORDING.findall(t)]
    return {"heldout_access": touched, "identities": identities, "wording": wording}


def tag_run(round_id: str, run_id: str, fold: str, tagger: ModelSpec | None = None) -> dict:
    gold = load_gold()
    run_dir = paths.round_dir(round_id) / "runs" / run_id
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    if not run.get("project"):
        raise LabError(f"Run {run_id} has no course project.")
    exam = read_exam(run_dir / "workspace" / run["project"])
    if exam is None:
        raise LabError(f"Run {run_id} has no Exam workspace.")
    config = rounds.load(round_id)
    spec = tagger or ModelSpec.from_dict(config["roles"]["judge"])
    models.validate(spec, role="judge", profile_home=paths.profile_home(spec.host))
    rounds.check_budget(round_id, "judge_sessions", 1)
    directory = rounds.attempt_directory(round_id, "forecast", run_id)
    packet = directory / "packet"
    write_packet(exam, gold, packet)
    result = hosts.run_turn(
        spec,
        (paths.PROMPTS / "forecast-tag.md").read_text(encoding="utf-8"),
        workspace=packet,
        environment=hosts.clean_environment({}, paths.profile_home(spec.host), None, spec.host),
        session=None,
        timeout=int(config["budget"]["turn_timeout_min"]) * 60,
        raw=rounds.reserve_session(round_id, directory, spec),
        judge=True,
    )
    if result.is_error:
        raise LabError(f"The tagger failed: {result.error}")
    if models.reported_matches(spec, result.model_reported) is not True:
        raise LabError("Cannot verify the requested forecast tagger.")
    tagged = parse_tags(result.text, gold)
    outcome = {
        "run": f"{round_id}/{run_id}",
        "fold": fold,
        "tagger": str(spec),
        "model_reported": result.model_reported,
        "references": references(gold, fold),
        "score": score(gold, fold, exam, tagged),
        "scan": scan(run_dir, exam, heldout_files(fold)),
        "tags": tagged,
    }
    (directory / "result.json").write_text(json.dumps(outcome, indent=2), encoding="utf-8")
    return outcome


def heldout_files(fold: str) -> list[str]:
    folder = paths.state() / "exam-forecast" / "heldout" / f"fold-{fold}"
    return sorted(path.name for path in folder.glob("*.pdf"))
