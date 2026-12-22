import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.media import audio_project, outline
from tum_mcp.course.media import video_project as project
from tum_mcp.course.media.video_sources import read_sources


@pytest.fixture
def demo(demo_project: Path) -> Path:
    return demo_project


def test_outline_commands_name_the_next_stage(
    demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Agents stopped after an outline; each stage command names the one that follows.
    from tum_mcp.course.media import audio_cli

    monkeypatch.setattr(audio_cli, "audio_notes_enabled", lambda: True)
    unit = next(key for key in read_sources(demo).items if key.startswith("study/"))
    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps({"units": [{"unit": unit.split("/")[1], "decision": "video", "reason": "P."}]}),
        encoding="utf-8",
    )
    stem = project.plan(demo, selection).videos[0].stem
    runner = CliRunner()
    video = runner.invoke(app, ["video-notes", "outline", str(demo), str(stem)])
    assert video.exit_code == 0, video.output
    assert json.loads(video.stdout)["next_action"]
    track = [
        "audio-notes",
        "outline",
        str(demo),
        "01_unit",
        "--source",
        f"unit:{unit.split('/')[1]}",
    ]
    audio = runner.invoke(app, track)
    assert audio.exit_code == 0, audio.output
    assert json.loads(audio.stdout)["next_action"]


def test_every_outline_covers_its_source_and_only_waits_for_writing(
    demo: Path, tmp_path: Path
) -> None:
    # Authors reverse-engineered locator hashes and dropped parts; an outline starts complete.
    sources = read_sources(demo)
    unit = next(key for key in sources.items if key.startswith("study/"))
    exercise = next(key for key in sources.items if key.startswith("exercises/"))
    pattern = next(key for key in sources.items if key.startswith("exam/patterns/"))
    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps(
            {
                "units": [{"unit": unit.split("/")[1], "decision": "video", "reason": "Process."}],
                "exercises": [
                    {
                        "exercise": dict(
                            zip(("set", "exercise"), exercise.split("/")[1:], strict=True)
                        ),
                        "decision": "video",
                        "reason": "Worked.",
                    }
                ],
                "patterns": [
                    {"pattern": pattern.split("/")[2], "decision": "video", "reason": "Method."}
                ],
            }
        ),
        encoding="utf-8",
    )
    planned = project.plan(demo, selection)
    assert len(planned.videos) == 3
    for entry in planned.videos:
        assert entry.stem
        written = outline.video(demo, entry.stem)
        report = project.check(demo, entry.stem)
        assert report.errors and written["to_write"] == len(report.errors)
        assert all(error.startswith("outline.unwritten") for error in report.errors), report.errors
        with pytest.raises(Exception, match="only a new draft"):
            outline.video(demo, entry.stem)

    group, key = exercise.split("/")[1:]
    for stem, srcs in (
        ("01_exercise", [f"exercise:{group}/{key}"]),
        ("02_pattern", [f"pattern:{pattern.split('/')[2]}"]),
    ):
        written = outline.audio(demo, stem, srcs)
        errors = audio_project.check(demo, stem)["errors"]
        assert errors and len(errors) == written["to_write"]
        assert all(error.startswith("outline.unwritten") for error in errors), errors

    with pytest.raises(Exception, match="mixed sources|Walkthrough audio"):
        outline.audio(
            demo, "03_mixed", [f"exercise:{group}/{key}", f"pattern:{pattern.split('/')[2]}"]
        )
