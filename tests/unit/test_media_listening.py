from pathlib import Path

import pytest

from tum_mcp.course.media.listening import ExpectedSentence, TimedWord, align, judge, tokens


def words(text: str, start: float, step: float = 0.4) -> list[TimedWord]:
    return [
        {"word": word, "start": start + i * step, "end": start + i * step + 0.3}
        for i, word in enumerate(text.split())
    ]


def test_tokens_say_numbers_and_names_the_way_a_narrator_does() -> None:
    assert tokens("score is 1 .5, then 0.75 and −1") == [
        *["score", "is", "one", "point", "five", "then"],
        *["zero", "point", "seven", "five", "and", "minus", "one"],
    ]
    assert tokens("NoOp checks") == tokens("no op check's")
    assert tokens("In 1956 and 2024") == tokens("In nineteen fifty-six and twenty twenty-four")
    assert tokens("1000 and 3000") == ["one", "thousand", "and", "three", "thousand"]
    assert tokens("Part 2 .5 .1") == tokens("Part two point five point one")


def test_tokens_preserve_fractions_leading_zero_codes_and_compound_number_pairs() -> None:
    assert tokens("amplitude ½ and probability ¼ or ¾") == [
        "amplitude",
        "one",
        "half",
        "and",
        "probability",
        "one",
        "quarter",
        "or",
        "three",
        "quarters",
    ]
    assert tokens("state 00 stays 000 plus 011") == [
        "state",
        "zero",
        "zero",
        "stays",
        "zero",
        "zero",
        "zero",
        "plus",
        "zero",
        "one",
        "one",
    ]
    # Whisper splits hyphenated number pairs into '50 -50' / '1 -1', which are not negative signs.
    assert tokens("equal 50 -50 split on 0 -0 and 1 -1") == [
        "equal",
        "fifty",
        "fifty",
        "split",
        "on",
        "zero",
        "zero",
        "and",
        "one",
        "one",
    ]
    # Genuine negative numbers remain 'minus' after words, commas, start-of-text, or Unicode minus.
    assert tokens("-2, value is -24, pair 1, -1, and 1 −1") == [
        "minus",
        "two",
        "value",
        "is",
        "minus",
        "twenty",
        "four",
        "pair",
        "one",
        "minus",
        "one",
        "and",
        "one",
        "minus",
        "one",
    ]


def test_a_swallowed_word_is_unclear_while_a_matching_sentence_is_not() -> None:
    expected: list[ExpectedSentence] = [
        {
            "key": "b01/1",
            "text": "Two rooms, A and B, may each begin dirty.",
            "start": 0.0,
            "end": 3.2,
        },
        {"key": "b01/2", "text": "The score is one point five.", "start": 4.0, "end": 6.4},
    ]
    heard = words("Two rooms and B. Mage begin dirty.", 0.0) + words("The score is 1.5.", 4.0)
    aligned = align(expected, heard)
    verdict = judge(aligned, heard)
    assert aligned[1]["match"] == 1.0
    assert any(flag.startswith("unclear b01/1") for flag in verdict["flags"])
    assert not any("b01/2" in flag for flag in verdict["flags"])


def test_a_dropped_negation_and_an_unplanned_silence_are_flagged() -> None:
    expected: list[ExpectedSentence] = [
        {
            "key": "c1/1",
            "text": "Arc consistency does not assign values.",
            "start": 0.0,
            "end": 3.0,
        },
        {"key": "c1/2", "text": "It removes unsupported values.", "start": 3.4, "end": 9.0},
    ]
    heard = words("Arc consistency does assign values.", 0.0) + words("It removes", 3.4)
    heard += words("unsupported values.", 7.0)
    flags = judge(align(expected, heard), heard)["flags"]
    assert any(flag == "missing c1/1: not" for flag in flags)
    assert any(flag.startswith("silence") for flag in flags)


def test_a_dropped_clause_in_a_long_sentence_is_flagged() -> None:
    said = "Without a dynamics model the agent {}estimates action values from many simulated runs "
    said += "and keeps the best one for each state."
    expected: list[ExpectedSentence] = [
        {"key": "e/7", "text": said.format("can still "), "start": 0.0, "end": 9.0}
    ]
    heard = words(said.format("").replace("the agent ", ""), 0.0)
    aligned = align(expected, heard)
    assert aligned[0]["match"] >= 0.8
    assert judge(aligned, heard)["flags"] == ["dropped e/7: 4 words in a row not heard"]


@pytest.mark.parametrize(
    ("spoken", "operation", "removed", "inserted"),
    [
        ("The total is not minus twenty four units", "insert", [], ["not"]),
        ("The total is twenty four units", "delete", ["minus"], []),
        ("The total is minus twenty five units", "replace", ["four"], ["five"]),
        ("The total is um minus twenty-four units", None, [], []),
    ],
)
def test_aligned_critical_edits_preserve_spoken_timing(
    spoken: str, operation: str | None, removed: list[str], inserted: list[str]
) -> None:
    expected: list[ExpectedSentence] = [
        {"key": "e/1", "text": "The total is −24 units.", "start": 0.0, "end": 4.0}
    ]
    heard = words(spoken, 0.0)
    aligned = align(expected, heard)
    assert bool(judge(aligned, heard)["flags"]) == (operation is not None)
    if operation is not None:
        [edit] = aligned[0]["critical_edits"]
        assert (edit["operation"], edit["expected"], edit["heard"]) == (
            operation,
            removed,
            inserted,
        )
        assert edit["start"] >= heard[2]["end"] and edit["end"] <= heard[-1]["end"]


def test_recheck_slices_retained_windows_without_pcm16k_and_falls_back_on_miss(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import struct
    import wave
    from types import SimpleNamespace

    from tum_mcp.course.media import listening, video_runtime
    from tum_mcp.lecture_processing import transcription

    build = tmp_path / "build"
    folder = build / "listen"
    folder.mkdir(parents=True)

    # Window 0 covers [0.0, 2.0) s with distinct sample values equal to sample index % 10000.
    # Window 1 covers [1.0, 3.0) s (overlapping [1.0, 2.0)).
    def write_window(name: str, start_sample: int, count: int):
        path = folder / name
        samples = [((start_sample + i) % 10000) for i in range(count)]
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(16000)
            stream.writeframes(struct.pack(f"<{count}h", *samples))
        return path

    win0 = write_window("window-000.wav", 0, 32000)
    win1 = write_window("window-001.wav", 16000, 32000)
    sliced_samples: list[tuple[int, int, int]] = []
    worker_calls: list[dict] = []

    def fake_recognize(clip: Path, channel: int, **_: object):
        with wave.open(str(clip), "rb") as stream:
            raw = stream.readframes(stream.getnframes())
            vals = struct.unpack(f"<{len(raw) // 2}h", raw)
            sliced_samples.append((len(vals), vals[0], vals[-1]))
        return SimpleNamespace(
            segments=[SimpleNamespace(words=[SimpleNamespace(word="hello", start=0.3, end=0.5)])]
        )

    def spy_worker(request: dict, **_: object) -> dict:
        worker_calls.append(request)
        return {"windows": [{"file": str(win0)}]}

    monkeypatch.setattr(transcription, "recognize", fake_recognize)
    monkeypatch.setattr(video_runtime, "call_worker", spy_worker)

    # Sentence 1 fits inside window 0 ([0.5-0.3=0.2, 1.0+0.5=1.5]).
    # Sentence 2 straddles past window 0's end ([1.3, 3.3]) -> fits window 1 (clamps to 3.0).
    # Sentence 3 exceeds every window ([0.5-0.3=0.2, 2.2+0.5=2.7]) -> falls back to pcm16k.
    aligned: list[listening.AlignedSentence] = [
        {
            "key": "s/1",
            "text": "hello",
            "start": 0.5,
            "end": 1.0,
            "heard": "",
            "match": 0.0,
            "missing": ["hello"],
            "gap": 1,
            "offset": None,
            "spoken_words": 0,
            "spoken_seconds": 0.0,
            "critical_edits": [],
        },
        {
            "key": "s/2",
            "text": "hello",
            "start": 1.6,
            "end": 2.8,
            "heard": "",
            "match": 0.0,
            "missing": ["hello"],
            "gap": 1,
            "offset": None,
            "spoken_words": 0,
            "spoken_seconds": 0.0,
            "critical_edits": [],
        },
        {
            "key": "s/3",
            "text": "hello",
            "start": 0.5,
            "end": 2.2,
            "heard": "",
            "match": 0.0,
            "missing": ["hello"],
            "gap": 1,
            "offset": None,
            "spoken_words": 0,
            "spoken_seconds": 0.0,
            "critical_edits": [],
        },
    ]

    with listening._listen_session(folder) as session:
        session.windows = [(win0, 0.0), (win1, 1.0)]
        listening._recheck(build, tmp_path / "track.m4a", "en", aligned)
        assert win0.is_file() and win1.is_file()
    # Exiting _listen_session removes retained window WAVs cleanly.
    assert not win0.exists() and not win1.exists()
    # First two sentences sliced in pure Python; only the third fell back to pcm16k.
    assert len(worker_calls) == 1 and worker_calls[0]["action"] == "pcm16k"
    # Check exact sample alignment for sentence 1: [int(0.2*16000)=3200 : int(1.5*16000)=24000]
    assert sliced_samples[0] == (24000 - 3200, 3200 % 10000, 23999 % 10000)
    # Check exact sample alignment for sentence 2: [int(1.3*16000)=20800 : 48000 (track end)]
    assert sliced_samples[1] == (48000 - 20800, 20800 % 10000, 47999 % 10000)


@pytest.mark.parametrize(
    ("text", "spoken", "want_flagged"),
    [
        (
            "Graph search is optimal only if the heuristic is consistent.",
            "Graph search is optimal if the heuristic is consistent.",
            True,
        ),
        (
            "A heuristic is admissible if and only if it never overestimates.",
            "A heuristic is admissible if it never overestimates.",
            True,
        ),
        (
            "The delay is at least ten milliseconds.",
            "The delay is at most ten milliseconds.",
            True,
        ),
        (
            "Apply the goal test after popping the node.",
            "Apply the goal test before popping the node.",
            True,
        ),
        (
            "Compute the probability of cavity given toothache.",
            "Compute the probability of toothache given cavity.",
            True,
        ),
        (
            "This holds for all nodes in the graph.",
            "This holds there exists nodes in the graph.",
            True,
        ),
        (
            "Record the raw clock timestamp immediately.",
            "Record the adjusted clock timestamp immediately.",
            True,
        ),
        (
            "The lower bound is at least five and the upper bound is at most ten.",
            "The lower bound is at most five and the upper bound is at least ten.",
            True,
        ),
        (
            "Multiply the probability of alarm given defect by "
            "the probability of defect given shift.",
            "Multiply the probability of defect given alarm by "
            "the probability of defect given shift.",
            True,
        ),
        (
            "Compare the probability of alarm given rain and fault given heat.",
            "Compare the probability of alarm given heat and fault given rain.",
            True,
        ),
        (
            "For all states there exists an action that succeeds.",
            "There exists an action for all states that succeeds.",
            True,
        ),
        (
            "For every x there exists a y with smaller cost.",
            "For every y there exists a x with smaller cost.",
            True,
        ),
        (
            "The lower bound is at least five and the upper bound is at most ten.",
            "The lower bound is at least five and the upper bound is at most ten.",
            False,
        ),
        (
            "Graph search is optimal only if the heuristic is at least zero.",
            "Graph search is optimal only if the heuristic is at least zero.",
            False,
        ),
    ],
)
def test_meaning_bearing_spans_and_direction_swaps_are_flagged(
    text: str, spoken: str, want_flagged: bool
) -> None:
    expected: list[ExpectedSentence] = [{"key": "c1/1", "text": text, "start": 0.0, "end": 8.0}]
    heard = words(spoken, 0.0)
    aligned = align(expected, heard)
    verdict = judge(aligned, heard)
    assert bool(verdict["flags"]) is want_flagged, verdict["flags"]


def test_planned_pause_verification_and_elapsed_wpm() -> None:
    expected: list[ExpectedSentence] = [
        {
            "key": "c1/1",
            "text": "Pause and predict what happens next.",
            "start": 0.0,
            "end": 2.4,
            "pause_after": {"seconds": 3.0, "kind": "predict"},
        },
        {
            "key": "c1/2",
            "text": "Both surviving doors become equally likely.",
            "start": 5.4,
            "end": 7.8,
        },
    ]
    # Full 3.0s planned pause present: must NOT trigger unplanned silence or pause_short.
    heard_ok = words(expected[0]["text"], 0.0) + words(expected[1]["text"], 5.4)
    verdict_ok = judge(align(expected, heard_ok), heard_ok, duration=8.6)
    assert verdict_ok["flags"] == []
    assert verdict_ok["pauses_checked"] == [
        {
            "key": "c1/1",
            "kind": "predict",
            "planned_seconds": 3.0,
            "measured_seconds": pytest.approx(3.1, abs=0.2),
            "source": "words",
            "status": "verified",
            "ok": True,
        }
    ]
    assert verdict_ok["elapsed_words_per_minute"] < verdict_ok["words_per_minute"]

    # Collapsed pause (0.3s instead of 3.0s): must flag pause_short.
    heard_short = words(expected[0]["text"], 0.0) + words(expected[1]["text"], 2.6)
    verdict_short = judge(align(expected, heard_short), heard_short, duration=5.5)
    assert any(flag.startswith("pause_short c1/1:") for flag in verdict_short["track_flags"])
    assert verdict_short["pauses_checked"][0]["status"] == "failed"


def test_pause_verification_rejects_wrong_silence_checks_short_terminal_and_pcm(
    tmp_path: Path,
) -> None:
    import math
    import struct
    import wave

    from tum_mcp.course.media import listening

    # M10 counterexample: a 1.4s pause filled with words + an unrelated 1.4s silence inside the
    # preceding sentence must FAIL (never credit the earlier unrelated silence).
    expected_filled: list[ExpectedSentence] = [
        {
            "key": "c1/1",
            "text": "First sentence has an internal gap.",
            "start": 0.0,
            "end": 5.0,
            "pause_after": {"seconds": 1.4, "kind": "equation"},
        },
        {
            "key": "c1/2",
            "text": "Next sentence starts here.",
            "start": 6.4,
            "end": 8.0,
        },
    ]
    heard_filled = (
        words("First sentence", 0.0)
        + words("has an internal gap.", 3.4)  # 1.4s unrelated silence at [2.0, 3.4]
        + words("filler words inside pause", 5.05, step=0.33)  # fills [5.0, 6.4]
        + words("Next sentence starts here.", 6.4)
    )
    verdict_filled = judge(align(expected_filled, heard_filled), heard_filled, duration=8.8)
    assert any(flag.startswith("pause_short c1/1:") for flag in verdict_filled["track_flags"])
    assert verdict_filled["pauses_checked"][0]["status"] == "failed"
    assert verdict_filled["pauses_checked"][0]["ok"] is False

    # Short pause (0.7s < 1.0s) and terminal pause on the final sentence are both verified.
    expected_short_term: list[ExpectedSentence] = [
        {
            "key": "c1/1",
            "text": "Check the short break.",
            "start": 0.0,
            "end": 1.6,
            "pause_after": {"seconds": 0.7, "kind": "reset"},
        },
        {
            "key": "c1/2",
            "text": "Check the final break.",
            "start": 2.3,
            "end": 3.9,
            "pause_after": {"seconds": 1.2, "kind": "section"},
        },
    ]
    heard_st = words(expected_short_term[0]["text"], 0.0) + words(
        expected_short_term[1]["text"], 2.3
    )
    verdict_st = judge(align(expected_short_term, heard_st), heard_st, duration=5.2)
    assert verdict_st["flags"] == []
    assert [p["status"] for p in verdict_st["pauses_checked"]] == ["verified", "verified"]

    # Truncated terminal pause fails.
    verdict_trunc = judge(align(expected_short_term, heard_st), heard_st, duration=4.0)
    assert any(flag.startswith("pause_short c1/2:") for flag in verdict_trunc["track_flags"])

    # Missing words with no PCM -> explicit indeterminate status + track flag.
    verdict_indet = judge(align(expected_short_term, []), [], duration=5.2)
    assert all(p["status"] == "indeterminate" for p in verdict_indet["pauses_checked"])
    assert any(
        flag.startswith("pause_indeterminate c1/1:") for flag in verdict_indet["track_flags"]
    )

    # True PCM measurement via retained WAV window: silent pause verifies, loud tone fails even
    # when an earlier unrelated silent interval exists inside sentence 1.
    def make_wav(path: Path, tone_ranges: list[tuple[float, float]], total_s: float) -> Path:
        sr = 16000
        n = int(total_s * sr)
        samples = [0] * n
        for lo_s, hi_s in tone_ranges:
            for i in range(max(0, int(lo_s * sr)), min(n, int(hi_s * sr))):
                samples[i] = int(8000 * math.sin(2 * math.pi * 440 * i / sr))
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(sr)
            stream.writeframes(struct.pack(f"<{n}h", *samples))
        return path

    folder = tmp_path / "pcm-listen"
    folder.mkdir()
    expected_pcm: list[ExpectedSentence] = [
        {
            "key": "c1/1",
            "text": "Pause and predict what happens next.",
            "start": 0.0,
            "end": 2.4,
            "pause_after": {"seconds": 3.0, "kind": "predict"},
        },
        {
            "key": "c1/2",
            "text": "Both surviving doors become equally likely.",
            "start": 5.4,
            "end": 7.8,
        },
    ]
    heard_pcm = words(expected_pcm[0]["text"], 0.0) + words(expected_pcm[1]["text"], 5.4)
    wav_ok = make_wav(folder / "ok.wav", [(0.0, 2.3), (5.4, 7.8)], 8.6)
    wav_bad = make_wav(
        folder / "bad.wav", [(0.0, 1.0), (2.5, 7.8)], 8.6
    )  # 1.5s early silence, loud pause!
    with listening._listen_session(folder) as session:
        session.windows = [(wav_ok, 0.0)]
        v_pcm_ok = judge(align(expected_pcm, heard_pcm), heard_pcm, duration=8.6)
        assert v_pcm_ok["pauses_checked"][0]["source"] == "pcm"
        assert v_pcm_ok["pauses_checked"][0]["status"] == "verified"
        assert v_pcm_ok["flags"] == []

        session.windows = [(wav_bad, 0.0)]
        v_pcm_bad = judge(align(expected_pcm, heard_pcm), heard_pcm, duration=8.6)
        assert v_pcm_bad["pauses_checked"][0]["source"] == "pcm"
        assert v_pcm_bad["pauses_checked"][0]["status"] == "failed"
        assert any(f.startswith("pause_short c1/1:") for f in v_pcm_bad["track_flags"])


def test_recheck_preserves_neighbor_boundaries_and_clears_spurious_negation_tie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from tum_mcp.course.media import listening, video_runtime
    from tum_mcp.lecture_processing import transcription

    # M9a: isolated recheck must never steal/duplicate neighboring word "Gamma".
    expected: list[ExpectedSentence] = [
        {"key": "c1/1", "text": "Alpha beta.", "start": 0.0, "end": 1.0},
        {"key": "c1/2", "text": "Gamma delta.", "start": 1.2, "end": 2.2},
    ]
    # Sentence 1 dropped "beta"; sentence 2 heard cleanly at 1.2s.
    track_words: list[TimedWord] = [
        {"word": "Alpha", "start": 0.0, "end": 0.35},
        {"word": "Gamma", "start": 1.2, "end": 1.55},
        {"word": "delta.", "start": 1.65, "end": 2.05},
    ]
    aligned = align(expected, track_words)
    # Isolated clip covers [0.0, 1.5], so Whisper also transcribes neighbor "Gamma" at 1.2s.
    isolated = [
        SimpleNamespace(word="Alpha", start=0.05, end=0.35),
        SimpleNamespace(word="beta.", start=0.45, end=0.85),
        SimpleNamespace(word="Gamma", start=1.20, end=1.50),
    ]
    monkeypatch.setattr(
        video_runtime,
        "call_worker",
        lambda *_, **__: {"windows": [{"file": str(tmp_path / "clip.wav")}]},
    )
    monkeypatch.setattr(
        transcription,
        "recognize",
        lambda *_, **__: SimpleNamespace(segments=[SimpleNamespace(words=isolated)]),
    )
    listening._recheck(tmp_path, tmp_path / "t.m4a", "en", aligned, track_words)
    assert [w["word"] for w in track_words].count("Gamma") == 1
    assert "Gamma" not in aligned[0]["heard"]
    assert aligned[0]["match"] == 1.0 and aligned[1]["match"] == 1.0

    # M9b: tied match == 1.0 with spurious inserted "not" is cleared by clean isolated recheck.
    expected_tie: list[ExpectedSentence] = [
        {"key": "c1/1", "text": "The total is minus twenty four units.", "start": 0.0, "end": 3.0}
    ]
    spurious_words = words("The total is not minus twenty four units.", 0.0, step=0.32)
    aligned_tie = align(expected_tie, spurious_words)
    assert aligned_tie[0]["match"] == 1.0 and len(aligned_tie[0]["critical_edits"]) == 1
    clean_isolated = [
        SimpleNamespace(word=w, start=0.05 + i * 0.35, end=0.3 + i * 0.35)
        for i, w in enumerate("The total is minus twenty four units.".split())
    ]
    monkeypatch.setattr(
        transcription,
        "recognize",
        lambda *_, **__: SimpleNamespace(segments=[SimpleNamespace(words=clean_isolated)]),
    )
    listening._recheck(tmp_path, tmp_path / "t.m4a", "en", aligned_tie, spurious_words)
    assert aligned_tie[0]["critical_edits"] == []
    assert judge(aligned_tie, spurious_words, duration=3.5)["flags"] == []


def test_recheck_splices_recovered_words_to_clear_phantom_silence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from tum_mcp.course.media import listening, video_runtime
    from tum_mcp.lecture_processing import transcription

    expected: list[ExpectedSentence] = [
        {
            "key": "c1/1",
            "text": "Heuristic dominance compares two tables.",
            "start": 0.0,
            "end": 2.4,
        },
        {
            "key": "c1/2",
            "text": "Heuristic two dominates one at every node.",
            "start": 2.8,
            "end": 5.6,
        },
    ]
    # Simulate whole-track ASR dropping the first half of sentence 2 (creating a 2.5s phantom hole).
    track_words = words(expected[0]["text"], 0.0) + words("at every node.", 4.5)
    aligned = align(expected, track_words)
    assert any(flag.startswith("silence") for flag in judge(aligned, track_words)["track_flags"])

    # Isolated recheck recovers every word of sentence 2 at its real timing.
    clip_start = expected[1]["start"] - 0.3
    recovered = [
        SimpleNamespace(word=w, start=0.3 + i * 0.35, end=0.55 + i * 0.35)
        for i, w in enumerate(expected[1]["text"].split())
    ]
    monkeypatch.setattr(
        video_runtime,
        "call_worker",
        lambda *_, **__: {"windows": [{"file": str(tmp_path / "c.wav")}]},
    )
    monkeypatch.setattr(
        transcription,
        "recognize",
        lambda *_, **__: SimpleNamespace(segments=[SimpleNamespace(words=recovered)]),
    )
    listening._recheck(tmp_path, tmp_path / "t.m4a", "en", aligned, track_words)
    verdict = judge(aligned, track_words, duration=6.2)
    assert verdict["flags"] == [] and clip_start > 0


def test_tokens_handles_whisper_split_zero_decimals_without_merging_sentences() -> None:
    assert tokens("From 0. 883 to zero. 818 and 0 .117.") == [
        "from",
        "zero",
        "point",
        "eight",
        "eight",
        "three",
        "to",
        "zero",
        "point",
        "eight",
        "one",
        "eight",
        "and",
        "zero",
        "point",
        "one",
        "one",
        "seven",
    ]
    # Non-zero sentence break followed by a digit must NOT merge into a decimal.
    assert tokens("Step 1. 2 tasks remain.") == ["step", "one", "two", "tasks", "remain"]


def test_language_and_unassigned_speech():
    text = "Diese Bewegung ist unter diesen Bedingungen nicht erlaubt"
    expected = [dict(key="a", start=0.0, end=3.2, text=text)]
    clean = words(text, 0.0)
    assert not judge(align(expected, clean, "de"), clean, language="de")["flags"]
    for original, changed in [(text, text.replace("nicht ", "")), ("Größe zwei", "Größe drei")]:
        expected[0]["text"] = original
        assert align(expected, words(changed, 0.0), "de")[0]["critical_edits"]
    assert tokens("21 105 2026", "de") == tokens(
        "einundzwanzig einhundertfünf zweitausendsechsundzwanzig", "de"
    )
    assert tokens("−2,5", "de") == tokens("minus zwei Komma fünf", "de")
    expected[0]["text"] = "中文"
    assert align(expected, [])[0]["match"] == 0
    expected = [
        dict(key="a", start=0.0, end=1.0, text="one two"),
        dict(key="b", start=3.0, end=4.0, text="three four"),
    ]
    speech = words("one two", 0.0) + words("extra", 1.8) + words("three four", 3.0)
    aligned = align(expected, speech)
    assert [a["heard"] for a in aligned] == ["one two", "three four"]
    assert list(judge(aligned, speech)["sentence_flags"]) == ["review:gap:1"]
