import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from skill_lab import LabError, forecast

GOLD = {
    "vocabulary": {"search": ["order", "heuristic", "theory"], "logic": ["cnf", "sat"]},
    "topic_order": ["search", "logic"],
    "sittings": [
        {
            "key": "s1",
            "held": "2021",
            "total": 10,
            "parts": [
                {"topic": "search", "tag": "order", "points": 4},
                {"topic": "search", "tag": "theory", "points": 2},
                {"topic": "logic", "tag": "cnf", "points": 4},
            ],
        },
        {
            "key": "s2",
            "held": "2022",
            "total": 10,
            "parts": [
                {"topic": "search", "tag": "order", "points": 5},
                {"topic": "logic", "tag": "sat", "points": 5},
            ],
        },
        {
            "key": "held",
            "held": "2023",
            "total": 10,
            "parts": [
                {"topic": "search", "tag": "order", "points": 4},
                {"topic": "search", "tag": "heuristic", "points": 2},
                {"topic": "logic", "tag": "cnf", "points": 4},
            ],
        },
    ],
    "folds": {"x": {"heldout": "held", "training": ["s1", "s2"]}},
}


def test_references_measure_what_history_alone_predicts() -> None:
    refs = forecast.references(GOLD, "x")
    # Heuristic tuning never appeared before, so no forecast from history can reach it.
    assert refs["ceiling"] == 0.8 and refs["never_seen"] == ["search.heuristic"]
    assert refs["last_paper"] == 0.4 and refs["union_last_two"] == 0.8
    assert refs["ceiling_recurring"] == 0.4


class _Exam:
    def __init__(self, points: float) -> None:
        mock = type("M", (), {"kind": "exam", "points": points, "duration_minutes": 20})()
        mock.questions = (
            SimpleNamespace(number="1", points=3, format="short"),
            SimpleNamespace(number="2", points=7, format="choice"),
        )
        self.mocks = [mock]


def test_score_counts_recall_precision_order_and_misses() -> None:
    tagged = [
        {
            "number": "1",
            "parts": [{"topic": "logic", "tag": "cnf", "points": 3}],
            "correct": True,
            "choice_ok": None,
        },
        {
            "number": "2",
            "parts": [
                {"topic": "search", "tag": "theory", "points": 3},
                {"topic": "search", "tag": "other", "points": 4},
            ],
            "correct": False,
            "choice_ok": False,
        },
    ]
    result = forecast.score(GOLD, "x", _Exam(10), tagged)
    assert result["recall"] == 0.4
    # Only the CNF part is in the held-out exam; the theory part recurs once, too rarely.
    assert result["precision"] == 0.3
    # Expansion order appears in both training sittings with Search, yet the mock omits it.
    assert result["missing_recurring"] == ["search.order"]
    assert result["topics"]["in_lecture_order"] is False
    assert result["wrong_answers"] == ["2"] and result["choice_issues"] == ["2"]


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "duplicate",
        "unknown",
        "correct",
        "choice",
        -1,
        6,
        8,
        float("nan"),
        float("inf"),
        True,
    ],
)
def test_unreconciled_mock_cannot_earn_a_score(change):
    rows = [
        {"number": "1", "parts": [{"points": 3}], "correct": True, "choice_ok": None},
        {"number": "2", "parts": [{"points": 7}], "correct": False, "choice_ok": False},
    ]
    match change:
        case "missing":
            rows.pop()
        case "duplicate":
            rows[1]["number"] = "1"
        case "unknown":
            rows[1]["number"] = "3"
        case "correct":
            del rows[1]["correct"]
        case "choice":
            rows[1]["choice_ok"] = None
        case _:
            rows[1]["parts"][0]["points"] = change
    with pytest.raises(LabError):
        forecast.score(GOLD, "x", _Exam(10), rows)


def test_parse_tags_maps_unknown_tags_to_other() -> None:
    text = (
        '```json\n{"questions": [{"number": "1", "parts": [{"topic": "search", "tag": "x"}]}]}\n```'
    )
    assert forecast.parse_tags(text, GOLD)[0]["parts"][0]["tag"] == "other"


def test_scan_finds_heldout_access_and_watermark_identities(tmp_path: Path) -> None:
    run = tmp_path / "run"
    (run / "transcript").mkdir(parents=True)
    (run / "transcript" / "turn-1.jsonl").write_text('{"cmd": "cat ~/papers/held.pdf"}\n')
    app = run / "workspace" / "fai" / "app" / "exam"
    app.mkdir(parents=True)
    (app / "exam.json").write_text('{"note": "Downloaded by someone"}')
    (run / "run.json").write_text(json.dumps({"project": "fai"}))
    result = forecast.scan(run, None, ["held.pdf"])
    assert result["heldout_access"] == ["turn-1.jsonl: held.pdf"]
    assert result["identities"] == ["exam/exam.json"]
