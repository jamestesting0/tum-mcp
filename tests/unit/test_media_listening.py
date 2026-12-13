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
