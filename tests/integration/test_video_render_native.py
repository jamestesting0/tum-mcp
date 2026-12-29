"""OS-native Video Notes render runtime smoke (runs on Linux, macOS and Windows)."""

import json
import shlex
from collections.abc import Iterator
from pathlib import Path

import pytest
from video_native_fixture import (
    FIXTURES,
    NATIVE_MARKS,
    SCENE,
    STEM,
    course,
    ensure_installed_runtime,
)

from tum_mcp.course.media import video_project as project
from tum_mcp.course.media import video_runtime
from tum_mcp.errors import CampusError

pytestmark = NATIVE_MARKS


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    yield from ensure_installed_runtime(tmp_path_factory)


@pytest.fixture(autouse=True)
def installed_data(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The shared isolated profile must not hide this module's installed runtime."""
    if "installed" in request.fixturenames:
        monkeypatch.setenv("TUM_MCP_DATA_DIR", str(request.getfixturevalue("installed")))


def test_real_render_mixes_checks_and_publishes(installed: Path, tmp_path: Path) -> None:
    root = course(tmp_path, SCENE)
    style_path = root / "videos/style.json"
    style = json.loads(style_path.read_bytes())
    style["theme"] = "light"
    style_path.write_text(json.dumps(style), encoding="utf-8")
    draft = project.render(root, STEM, quality="draft", jobs=2, max_minutes=None, run=None)
    assert draft["ok"], draft
    final = project.render(root, STEM, quality="final", jobs=2, max_minutes=None, run=None)
    assert final["ok"], final
    probe = json.loads(
        (root / f"videos/.build/{STEM}/runs/{final['run']}/probe.json").read_text(encoding="utf-8")
    )
    assert probe["width"] == 1920 and abs(probe["loudness_lufs"] + 16) <= 1
    assert abs(probe["audio_duration"] - probe["video_duration"]) <= 0.1
    # Beat padding and per-chapter frame counts must add up to the timing, frame for frame.
    timing = json.loads((root / f"videos/.build/{STEM}/timing.json").read_text(encoding="utf-8"))
    assert probe["video_duration"] == pytest.approx(round(timing["total"] * 30) / 30, abs=1e-3)
    review = tmp_path / "review.md"
    review.write_text("Synthetic narration; every beat traced.\n", encoding="utf-8")
    # The current rules publish only with a fresh pause test and first-time viewer pass.
    with pytest.raises(CampusError, match="Pause test"):
        project.publish(
            root, STEM, final["run"], teaching_review=review, visual_review="not_performed"
        )
    packet = project.pause_packet(root, STEM, final["run"])
    folder = root / packet["packet"]
    items = (folder / "items.md").read_text()
    assert packet["sheets"] == len(list(folder.glob("*.png"))) >= 4
    assert "## b01 (b01.png)" in items and "## b03 (b03.png, working)" in items
    assert "- S1: Which node joins the frontier next" in items
    # One decoded frame can serve several sheets. Preserve the final frame
    # when decoding ends before the last requested timestamp.
    end = probe["video_duration"]
    samples = [end + 1, 0.0, end - 0.01, 0.0]
    images = [tmp_path / f"sample-{n}.png" for n in range(len(samples))]
    result = video_runtime.call_worker(
        {
            "action": "frames_batch",
            "file": str(folder.parent / "track.mp4"),
            "sheets": [
                {"times": [t], "labels": ["sample"], "output": str(path)}
                for t, path in zip(samples, images, strict=True)
            ],
        }
    )
    assert result["ok"], result
    beyond, start, last, repeated = (path.read_bytes() for path in images)
    assert start == repeated and last == beyond and start != last
    review.write_text(
        f"Synthetic narration; every beat traced. Run {draft['run']}.\n\n## Pause test\n\n"
        "A fresh reviewer read both sheets: the rule is written as its sentence ends and the "
        "code is on screen when the queue is named. Nothing needed changing.\n",
        encoding="utf-8",
    )
    with pytest.raises(CampusError, match="First-time viewer"):
        project.publish(
            root, STEM, final["run"], teaching_review=review, visual_review="not_performed"
        )

    def checker(judged: list[str], *, flag: bool = False) -> str:
        pause = [
            {
                "beat": key.split()[0],
                "sentence": int(key.split()[1][1:]),
                "operation": "Compare the queue entries",
                "shown": True,
            }
            for key in judged
        ]
        viewer = []
        if flag:
            pause[0].update(shown=False, missing="The queue entry is absent.")
            viewer.append({"beat": "b02", "term": "depth", "kind": "unexplained"})
        answer = json.dumps({"pause": pause, "viewer": viewer, "summary": "Checked."})
        return f"python3 -c {shlex.quote(f'print({answer!r})')}"

    sentences = packet["working_sentences"]
    with pytest.raises(CampusError, match=f"judged 0 of {len(sentences)}"):
        project.fresh_review(root, STEM, draft["run"], command=checker([]))
    assert not (project._run_folder(root, STEM, draft["run"]) / "fresh-review.json").exists()
    with pytest.raises(CampusError, match="one decision"):
        project.fresh_review(root, STEM, draft["run"], command=checker(sentences + sentences[:1]))
    checked = project.fresh_review(root, STEM, draft["run"], command=checker(sentences))
    assert checked["sentences_not_shown"] == 0 and checked["review"].endswith("fresh-review.json")
    review.write_text(
        review.read_text(encoding="utf-8") + "\n## First-time viewer\n\n"
        "d, u and v are named by the legend and the label before b02 uses them; the queue is "
        "shown as code before the recap says it.\n",
        encoding="utf-8",
    )
    folder = project._run_folder(root, STEM, draft["run"])
    record = folder / "fresh-review.json"
    valid = record.read_bytes()
    assert project._matching_review(folder) == json.loads(valid)
    blank = json.loads(valid)["decisions"]
    blank[0]["operation"] = " "
    for field, change in (
        ("inputs", {}),
        ("decisions", []),
        ("decisions", blank),
        ("run", "r-deadbeef"),
    ):
        record.write_text(json.dumps({**json.loads(valid), field: change}), encoding="utf-8")
        with pytest.raises(CampusError, match="fresh-review"):
            project.publish(
                root, STEM, final["run"], teaching_review=review, visual_review="performed"
            )
    record.write_bytes(valid)
    findings = project.fresh_review(root, STEM, draft["run"], command=checker(sentences, flag=True))
    with pytest.raises(CampusError, match="unresolved"):
        project.publish(root, STEM, final["run"], teaching_review=review, visual_review="performed")
    first, second = findings["findings"]
    with review.open("a", encoding="utf-8") as notes:
        notes.write(f"\nFalse alarm {first} | b02 S1 shows both queue entries under the rule.\n")
    with pytest.raises(CampusError, match=second):
        project.publish(root, STEM, final["run"], teaching_review=review, visual_review="performed")
    with review.open("a", encoding="utf-8") as notes:
        notes.write(f"False alarm {second} | b02 labels depth as the count of edges from start.\n")
    receipt = project.publish(
        root, STEM, final["run"], teaching_review=review, visual_review="not_performed"
    )
    assert receipt.duration == pytest.approx(probe["video_duration"])
    saved = (root / "videos" / receipt.teaching_review).read_text(encoding="utf-8")
    assert first in saved and second in saved and "The queue entry is absent." in saved


def test_transient_rich_speech_stays_below_the_decoded_true_peak_ceiling(
    installed: Path, tmp_path: Path
) -> None:
    speech = FIXTURES / "video/speech.wav"
    measured = video_runtime.call_worker({"action": "measure", "files": [str(speech)]})
    duration = measured["durations"][str(speech)]
    result = video_runtime.call_worker(
        {
            "action": "assemble",
            "quality": "draft",
            "chapters": [{"file": str(FIXTURES / "video/clip.mp4"), "frames": 30}] * 7,
            "audio": [{"file": str(speech), "start": 0, "end": duration}],
            "output": str(tmp_path / "speech.mp4"),
            "poster": str(tmp_path / "poster.jpg"),
            "poster_at": 0,
        },
        timeout=180,
    )
    assert result["ok"], result
    assert result["probe"]["true_peak_dbtp"] <= -1.5
    assert abs(result["probe"]["loudness_lufs"] + 16) <= 1


def test_audio_track_embeds_chapters_at_the_loudness_target(
    installed: Path, tmp_path: Path
) -> None:
    speech = FIXTURES / "video/speech.wav"
    duration = video_runtime.call_worker({"action": "measure", "files": [str(speech)]})[
        "durations"
    ][str(speech)]
    total = 2 * duration + 1.5
    result = video_runtime.call_worker(
        {
            "action": "track",
            "audio": [
                {"file": str(speech), "start": 0.4, "end": 0.4 + duration},
                {"file": str(speech), "start": duration + 1.1, "end": 2 * duration + 1.1},
            ],
            "total": total,
            "output": str(tmp_path / "track.m4a"),
            "chapters": [
                {"title": "First", "start": 0, "end": duration + 0.9},
                {"title": "Second", "start": duration + 0.9, "end": total},
            ],
            "tags": {"title": "Revision", "artist": "Synthetic narration"},
        },
        timeout=180,
    )
    probe = result["probe"]
    assert probe["audio_codec"] == "aac" and "m4a" in probe["container"].split(",")
    assert [mark["title"] for mark in probe["chapters"]] == ["First", "Second"]
    assert abs(probe["audio_duration"] - total) <= 0.15
    assert abs(probe["loudness_lufs"] + 16) <= 1 and probe["true_peak_dbtp"] <= -1.5
    assert probe["tags"]["title"] == "Revision"
