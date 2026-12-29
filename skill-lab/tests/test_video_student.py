import inspect
import json
from pathlib import Path

import pytest
from skill_lab import video_student as student
from skill_lab.video_evidence import Unmeasured


def session(identity: str) -> dict:
    return {
        "session": identity,
        "model_requested": "antigravity:gemini-4-neon:high",
        "model_reported": "gemini-4-neon-high",
        "opens": 1,
        "tools": [],
    }


def viewing() -> dict:
    return {
        **session("first"),
        "opened_sheets": ["001.jpg"],
        "opened_captions": ["lesson.vtt"],
        "verdict": {
            "ratings": dict.fromkeys(student.RATINGS, 7),
            "first_break": None,
            "evidence": [{"second": t, "observation": "visible arrow"} for t in (1, 6, 11)],
            "notes": "Follow each edge once.",
        },
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"ratings": dict.fromkeys(student.RATINGS, True)},
        {"ratings": {"exam": 9}},
        {"first_break": {"second": 15, "issue": "gap"}},
        {"evidence": [{"second": 1, "observation": "arrow"}] * 3},
        {"notes": "guess " * 221},
    ],
)
def test_incomplete_view_is_unmeasured(bad: dict) -> None:
    session = viewing()
    session["verdict"].update(bad)
    with pytest.raises(Unmeasured):
        student.first_view(session, 15)


def test_questions_only_after_frozen_view(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "attempt"
    captions = tmp_path / "input.vtt"
    captions.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:15.000\nhidden transcript")
    monkeypatch.setattr(student.subprocess, "check_output", lambda cmd: b"15")

    def extract(cmd, *, check):
        (out / "view/001.jpg").write_bytes(b"sample")

    monkeypatch.setattr(student.subprocess, "run", extract)

    def judge(folder, prompt):
        if folder.name == "view":
            assert "unseen example" not in prompt
            assert sorted(p.name for p in folder.iterdir()) == ["001.jpg", "lesson.vtt"]
            return viewing()
        assert not list(folder.iterdir())
        assert json.loads((out / "view.json").read_text()) == viewing()
        assert "unseen example" in prompt and "Follow each edge" in prompt
        assert "visible arrow" not in prompt and "hidden transcript" not in prompt
        return {
            **session("test"),
            "verdict": {"answers": [{"id": "q", "answer": "cannot", "reason": "missing edge"}]},
        }

    args = (tmp_path / "track.mp4", captions, {"q": "unseen example"}, out, judge)
    assert student.study(*args)["attempts"]["q"]["answer"] == "cannot"
    with pytest.raises(FileExistsError):
        student.study(*args)


def test_reviewer_must_start_fresh_across_attempts_and_phases(tmp_path: Path) -> None:
    for folder in ("one/view", "one/exam", "two/view"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "one/view/001.jpg").write_bytes(b"sample")
    student._record(tmp_path / "one/view", viewing())
    for name in ("one/exam", "two/view"):
        with pytest.raises(Unmeasured, match="reused"):
            student._record(tmp_path / name, viewing())


def test_long_caption_reads_preserve_complete_cues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "attempt"
    captions = tmp_path / "input.vtt"
    cues = [
        f"{n}\n00:00:{n:02d}.000 --> 00:00:{n + 1:02d}.000\n" + "測試 " * 55 + "\nsecond line"
        for n in range(40)
    ]
    captions.write_text("WEBVTT\n\n" + "\n\n".join(cues))
    monkeypatch.setattr(student.subprocess, "check_output", lambda cmd: b"40")

    def extract(cmd, *, check):
        for n in (1, 2):
            (out / f"view/{n:03d}.jpg").write_bytes(b"sample")

    monkeypatch.setattr(student.subprocess, "run", extract)

    def judge(folder, prompt):
        parts = sorted(folder.glob("*.vtt"))
        assert len(parts) > 1
        recovered = []
        for part in parts:
            assert part.stat().st_size <= 6000
            header, *blocks = part.read_text().rstrip("\n").split("\n\n")
            assert header == "WEBVTT"
            recovered.extend(blocks)
        assert recovered == cues
        return viewing() | {
            "opens": 2,
            "opened_sheets": ["001.jpg", "002.jpg"],
            "opened_captions": [parts[-1].name],
        }

    with pytest.raises(Unmeasured, match="caption reads"):
        student.study(tmp_path / "track.mp4", captions, {"q": "why?"}, out, judge)


def test_repeat_read_does_not_replace_a_missing_sheet(tmp_path: Path) -> None:
    for name in ("bad", "good"):
        folder = tmp_path / name / "view"
        folder.mkdir(parents=True)
        for sheet in ("001.jpg", "002.jpg"):
            (folder / sheet).write_bytes(b"sample")
    repeated = viewing() | {"opens": 2, "opened_sheets": ["001.jpg", "001.jpg"]}
    with pytest.raises(Unmeasured, match="frame reads"):
        student._record(tmp_path / "bad/view", repeated)
    student._record(
        tmp_path / "good/view",
        viewing()
        | {"session": "other", "opens": 3, "opened_sheets": ["001.jpg", "001.jpg", "002.jpg"]},
    )


def test_missing_partial_sheet_stops_before_judging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "attempt"
    captions = tmp_path / "input.vtt"
    captions.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:28.000\nexample")
    monkeypatch.setattr(student.subprocess, "check_output", lambda cmd: b"28")

    def extract(cmd, *, check):
        (out / "view/001.jpg").write_bytes(b"sample")

    monkeypatch.setattr(student.subprocess, "run", extract)
    with pytest.raises(Unmeasured, match="frame evidence"):
        student.study(
            tmp_path / "video.mp4",
            captions,
            {"q": "why?"},
            out,
            lambda *_: pytest.fail("incomplete packet sent"),
        )


def test_harder_exam_keeps_first_notes_and_cannot_reuse_session(tmp_path: Path) -> None:
    def judge(folder, prompt):
        assert not list(folder.iterdir())
        assert json.loads(prompt.removeprefix(student.TEST)) == {
            "notes": "Compare signs.",
            "questions": {"swap": "What changes?"},
        }
        return {
            **session("solver"),
            "verdict": {"answers": [{"id": "swap", "answer": "cannot", "reason": "no inputs"}]},
        }

    args = ("Compare signs.", {"swap": "What changes?"})
    result = student.exam_from_notes(*args, tmp_path / "hard", judge)
    assert result["swap"]["answer"] == "cannot"
    with pytest.raises(FileExistsError):
        student.exam_from_notes(*args, tmp_path / "hard", judge)
    with pytest.raises(Unmeasured, match="reused"):
        student.exam_from_notes(*args, tmp_path / "other", judge)
    with pytest.raises(Unmeasured, match="notes"):
        student.exam_from_notes(" ", args[1], tmp_path / "bad", judge)


@pytest.mark.parametrize(
    ("phase", "bad"),
    [
        ("view", {"opens": 0}),
        ("view", {"opened_sheets": None}),
        ("view", {"opened_sheets": ["002.jpg"]}),
        ("view", {"opened_sheets": ["001.jpg", "001.jpg"]}),
        ("view", {"session": ""}),
        ("view", {"model_requested": "codex:gpt-6.3-astra:high"}),
        ("view", {"model_requested": "antigravity:gemini-4-neon:medium"}),
        ("view", {"model_reported": "gemini-4-neon"}),
        ("exam", {"model_reported": "gemini-4-neon-medium"}),
        ("view", {"model_reported": None}),
        ("exam", {"tools": ["shell"]}),
    ],
)
def test_bad_provenance_has_no_score(tmp_path: Path, phase: str, bad: dict) -> None:
    folder = tmp_path / "try" / phase
    folder.mkdir(parents=True)
    (folder / "001.jpg").touch()
    with pytest.raises(Unmeasured):
        student._record(folder, viewing() | bad)
    assert folder.with_suffix(".json").exists()


def test_no_implicit_provider() -> None:
    for fn in (student.study, student.exam_from_notes):
        assert inspect.signature(fn).parameters["judge"].default is inspect.Parameter.empty


def test_astra_high_is_explicit_and_cannot_mix_reviewers(tmp_path: Path) -> None:
    record = {
        **viewing(),
        "model_requested": "codex:gpt-6.3-astra:high",
        "model_reported": "gpt-6.3-astra",
    }
    for i, change in enumerate(
        [
            {},
            {"model_requested": "codex:gpt-6.3-astra:medium"},
            {"model_reported": "gemini-4-neon-high"},
            session("other"),
        ]
    ):
        folder = tmp_path / str(i) / "view"
        folder.mkdir(parents=True)
        (folder / "001.jpg").touch()
        if i:
            with pytest.raises(Unmeasured, match="model"):
                student._record(folder, record | {"session": str(i)} | change, model=student.ASTRA)
        else:
            student._record(folder, record, model=student.ASTRA)
    with pytest.raises(Unmeasured, match="model"):
        student.exam_from_notes(
            "Try this",
            {"q": "why?"},
            tmp_path / "0",
            lambda *_: session("wrong"),
            model=student.ASTRA,
        )


@pytest.mark.parametrize("missing", ["last clip", "listening", "missing stream", None])
def test_audio_review_requires_the_recording_and_time_specific_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str | None
) -> None:
    out = tmp_path / "attempt"
    captions = tmp_path / "input.vtt"
    captions.write_text(
        "WEBVTT\n\n1\n00:00:00.000 --> 00:01:09.000\nfirst\n\n"
        "2\n00:01:10.000 --> 00:01:29.800\nlast"
    )
    monkeypatch.setattr(student.subprocess, "check_output", lambda cmd: b"90")

    def extract(cmd, *, check):
        if str(cmd[-1]).endswith(".mp3"):
            if missing != "missing stream":
                Path(cmd[-1]).write_bytes(b"sound")
        else:
            for n in range(1, 5):
                (out / f"view/{n:03d}.jpg").write_bytes(b"sample")

    monkeypatch.setattr(student.subprocess, "run", extract)

    def judge(folder, prompt):
        if folder.name == "exam":
            assert not missing and "listening" not in prompt
            return {
                **session("solver"),
                "verdict": {"answers": [{"id": "q", "answer": "cannot", "reason": "gap"}]},
            }
        assert missing != "missing stream"
        assert "pronunciation" in prompt and "not sound" not in prompt
        audio = sorted(path.name for path in folder.glob("*.mp3"))
        assert audio == ["audio-0000.000.mp3", "audio-0069.500.mp3"]
        response = viewing() | {
            "opens": 4,
            "opened_sheets": [f"{i:03d}.jpg" for i in range(1, 5)],
            "opened_audio": audio[:1] if missing == "last clip" else audio,
        }
        response["verdict"]["evidence"] = [
            {"second": t, "observation": "visible arrow"} for t in (1, 35, 75)
        ]
        if missing != "listening":
            response["verdict"]["listening"] = {"second": 30, "observation": "rushed phrase"}
        return response

    args = (tmp_path / "video.mp4", captions, {"q": "why?"}, out, judge)
    if missing:
        with pytest.raises(Unmeasured, match="audio|listening"):
            student.study(*args, include_audio=True)
    else:
        assert student.study(*args, include_audio=True)["attempts"]["q"]["answer"] == "cannot"
