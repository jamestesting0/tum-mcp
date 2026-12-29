from pathlib import Path

import pytest
from skill_lab import video_evidence as checks


def response(*items: dict) -> dict:
    return {"verdict": {"items": list(items)}}


def test_missing_or_duplicate_evidence_never_passes(tmp_path: Path) -> None:
    with pytest.raises(checks.Unmeasured):
        checks.pause({"i1": "b01"}, {}, {})
    for session in ({}, {"verdict": {"gaps": []}}, {"error": "timeout", "verdict": {"gaps": []}}):
        with pytest.raises(checks.Unmeasured):
            checks.viewer(session, ["b01"])
    for entries in ([], [{"id": "other"}], [{"id": "i1"}] * 2, [{"id": "i1", "answer": ""}]):
        with pytest.raises(checks.Unmeasured):
            checks.answers({"verdict": {"answers": entries}}, ["i1"])
    with pytest.raises(checks.Unmeasured):
        checks.answers({"verdict": {"answers": []}}, [])
    with pytest.raises(checks.Unmeasured):
        checks.require_frames([tmp_path / "absent.jpg"])


@pytest.mark.parametrize(
    ("op", "origin", "error", "passes"),
    [
        ("shown", None, None, True),
        ("shown", None, "bad sign", None),
        ("wrong", "source", None, False),
        ("missing", "video", None, False),
        ("missing", "source", None, True),
    ],
)
def test_pause_decisions(
    op: str, origin: str | None, error: str | None, passes: bool | None
) -> None:
    item = {
        "id": "i1",
        **dict.fromkeys(
            ("named", "meaning", "traced"), {"verdict": "clear", "answer": "first node"}
        ),
    }
    second = response(
        {"id": "i1", "operation": op, "lost_in": origin, "why": "see step two", "error": error}
    )
    assert checks.pause({"i1": "b03"}, response(item), second)["pass"] is passes
    item["traced"] = {"verdict": "cannot tell", "answer": "no inputs"}
    assert not checks.pause({"i1": "b03"}, response(item), second)["pass"]


def test_a_valid_empty_gap_list_and_a_failed_attempt_are_measured() -> None:
    assert (
        checks.viewer({"verdict": {"gaps": [], "follow": "yes", "overall": "Clear."}}, ["b1"]) == []
    )
    assert checks.answers({"verdict": {"answers": [{"id": "a", "answer": "cannot"}]}}, ["a"])
    assert checks.operation_mean(["choose", "solve"], {"solve": 2}) == 1
    with pytest.raises(checks.Unmeasured):
        checks.operation_mean([], {})


def test_rewriting_a_ranking_preserves_the_inputs_behind_each_score() -> None:
    old = [{"on_screen": [{"kind": "label", "text": "Cost 42 plus estimate 8.5 gives 50.5"}]}]
    ranked = [{"on_screen": [{"kind": "number", "value": 50.5, "decimals": 1}]}]
    assert checks.missing_screen_values(old, ranked) == ["42", "8.5"]
    ranked.append({"on_screen": [{"kind": "math", "typst": "42 + 8.5 = 50.5"}]})
    assert not checks.missing_screen_values(old, ranked)


def test_numeric_comparison_keeps_the_sign_even_when_both_magnitudes_remain() -> None:
    def formula(text: str) -> list[dict]:
        return [{"on_screen": [{"kind": "math", "typst": text}]}]

    original = formula("mat(1, 0; 0, -1)")
    assert checks.missing_screen_values(original, formula("mat(1, 0; 0, +1)")) == ["-1"]
    assert not checks.missing_screen_values(original, formula("mat(1,0;0,− 1)"))
    assert not checks.missing_screen_values(formula("(k-1)"), formula("(k - 1)"))
    negative = [{"on_screen": [{"kind": "number", "value": -0.5, "decimals": 1}]}]
    assert checks.missing_screen_values(negative, formula("0.5")) == ["-0.5"]
    assert checks.missing_screen_values(formula("0.5"), negative) == ["0.5"]
    assert not checks.missing_screen_values(negative, formula("a = −0.5"))


def test_listening_windows_exclude_pauses_and_keep_the_actual_sentence() -> None:
    timing = {
        "voice": "local@123",
        "total": 42,
        "beats": [
            {
                "key": "b01",
                "cues": [
                    {"start": 1, "end": 11, "audio": "setup.wav"},
                    {"start": 12, "end": 23.5, "audio": "comparison.wav"},
                ],
            },
            {"key": "b02", "cues": []},
            {"key": "b03", "cues": [{"start": 25, "end": 41, "audio": "recap.wav"}]},
        ],
    }
    assert checks.long_takes(timing) == [
        {"beat": "b03", "sentence": 1, "start": 25, "end": 41},
        {"beat": "b01", "sentence": 2, "start": 12, "end": 23.5},
    ]
    assert not checks.long_takes(timing, seconds=16)
    with pytest.raises(checks.Unmeasured):
        checks.long_takes(dict(timing, voice="silent"))
    with pytest.raises(checks.Unmeasured):
        checks.long_takes(dict(timing, beats=[]))
    for bad in ({"audio": None}, {"end": 44}, {"start": 20}, {"end": float("nan")}):
        last = timing["beats"][-1]
        original = last["cues"][0]
        last["cues"][0] = dict(original, **bad)
        with pytest.raises(checks.Unmeasured):
            checks.long_takes(timing)
        last["cues"][0] = original
