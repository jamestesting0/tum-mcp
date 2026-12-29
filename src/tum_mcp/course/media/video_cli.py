"""Video Notes commands for the course agent; data commands print JSON."""

import json
import math
import os
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

import typer
from pydantic import BaseModel

from tum_mcp.errors import CampusError, Code
from tum_mcp.extension_selection import require_video_notes

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)
runtime_app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)
storyboard_app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)
app.add_typer(runtime_app, name="runtime", help="Check or install the optional render runtime.")
app.add_typer(storyboard_app, name="storyboard", help="Validate storyboards against content.")


class SchemaName(StrEnum):
    STORYBOARD = "storyboard"
    SELECTION = "selection"
    STYLE = "style"
    VOICE = "voice"
    MANIFEST = "manifest"
    TIMING = "timing"


class Review(StrEnum):
    PERFORMED = "performed"
    NOT_PERFORMED = "not-performed"


def _project(project: Path) -> Path:
    root = project.expanduser().resolve()
    if not root.is_dir():
        raise CampusError(Code.ACTION_REQUIRED, "Pass the course project folder.")
    return root


def _emit(value: object, next_action: str | None = None) -> None:
    if next_action is not None:
        data = json.loads(value.model_dump_json()) if isinstance(value, BaseModel) else value
        typer.echo(json.dumps({**data, "next_action": next_action}, indent=2, default=str))
    elif isinstance(value, BaseModel):
        typer.echo(value.model_dump_json(indent=2))
    else:
        typer.echo(json.dumps(value, indent=2, default=str))


@runtime_app.command("status")
def runtime_status(
    json_output: Annotated[bool, typer.Option("--json", help="Print machine-readable status.")] = (
        False
    ),
) -> None:
    """Check host support and render prerequisites without installing anything."""
    from tum_mcp.course.media.video_runtime import status

    report = status()
    if json_output:
        _emit(report)
        return
    from tum_mcp.commands.ui import State, heading, status_rows, terminal_console

    console = terminal_console()
    heading(console, "Video runtime", "Manim, Typst and encoder for Video Notes.")
    state = (
        State.READY
        if report.installed
        else State.UNAVAILABLE
        if not report.supported
        else State.ACTION
        if report.missing
        else State.MISSING
    )
    detail = (
        "Installed."
        if report.installed
        else report.reason
        if not report.supported
        else "Run: " + "; ".join(report.commands)
        if report.missing
        else "Run tum-mcp video-notes runtime install."
    )
    status_rows(console, [("Render runtime", state, detail)])


@runtime_app.command("install")
def runtime_install() -> None:
    """Install the hash-locked render runtime in shared user storage."""
    require_video_notes()
    from tum_mcp.course.media.video_runtime import install

    _emit(install())


@app.command()
def schema(
    name: Annotated[str | None, typer.Argument()] = None,
    example: Annotated[bool, typer.Option("--example", help="Show an example to copy.")] = False,
) -> None:
    """Print a JSON schema, or with --example a copyable example and its rule."""
    from tum_mcp.course.media.examples import catalogue
    from tum_mcp.course.media.examples import example as show
    from tum_mcp.course.media.video_project import schemas

    if example:
        if name is None or name == "list":
            _emit(sorted(catalogue("video")))
            return
        rule, value = show("video", name)
        typer.echo(f"Rule: {rule}", err=True)
        _emit(value)
        return
    if name not in {item.value for item in SchemaName}:
        raise CampusError(Code.ACTION_REQUIRED, "Choose a schema name or use --example list.")
    typer.echo(json.dumps(schemas()[name].model_json_schema(), indent=2))


@app.command()
def inspect(
    project: Path,
    video: Annotated[str | None, typer.Option(help="Limit to one video stem.")] = None,
    verify: Annotated[bool, typer.Option(help="Hash published files fully.")] = False,
) -> None:
    """Report planned, stale, pending and published videos. Read-only."""
    from tum_mcp.course.media.video_project import inspect as run

    _emit(run(_project(project), stem=video, verify=verify))


@app.command()
def unit(project: Path, key: str) -> None:
    """List complete objectives, derivation groups, locators and fingerprints before planning."""
    from tum_mcp.course.media.video_project import unit_locators

    _emit(
        unit_locators(_project(project), key),
        "Before selecting parts, match each task in the objectives to the reasoning "
        "and examples it needs. If they cannot fit at teaching pace, split where "
        "the question changes. Keep each argument with its application.",
    )


@app.command()
def exercise(project: Path, key: str) -> None:
    """List SET/EXERCISE answer and step locators, prerequisites and formulas."""
    from tum_mcp.course.media.video_project import exercise_locators

    _emit(exercise_locators(_project(project), key))


@app.command()
def pattern(project: Path, key: str) -> None:
    """Print an Exam pattern's required parts, fingerprints and teaching hash. Read-only."""
    from tum_mcp.course.media.video_project import pattern_locators

    _emit(pattern_locators(_project(project), key))


@app.command()
def outline(
    project: Path,
    video: str,
    language: Annotated[str, typer.Option(help="Narration language code.")] = "en",
) -> None:
    """Write a draft storyboard whose beats already address every required part."""
    from tum_mcp.course.media.outline import video as run

    _emit(
        run(_project(project), video, language),
        "Replace every Write: text, then run storyboard check. The request ends with a "
        "published video, not a storyboard.",
    )


@app.command()
def plan(project: Path, selection: Annotated[Path, typer.Option(help="Selection JSON.")]) -> None:
    """Select Study units, Exercises or Exam patterns for videos; keep video numbers."""
    require_video_notes()
    from tum_mcp.course.media.video_project import plan_request
    from tum_mcp.course.workflow.tasks import media_registration

    result, refs = plan_request(_project(project), selection.expanduser().resolve())
    _emit(result.model_dump(mode="json") | {"media_refs": refs}, media_registration(refs))


@storyboard_app.command("check")
def storyboard_check(project: Path, video: str) -> None:
    """Validate videos/storyboards/VIDEO.json and write its working transcript."""
    require_video_notes()
    from tum_mcp.course.media.video_project import check

    report = check(_project(project), video)
    _emit(
        report,
        None
        if report.errors
        else "Review the first hard step with the result hidden. Can a viewer find the inputs "
        "and explain what to do next? Then run narration --profile KEY and synthesize "
        "every missing file. Keep going: timing, scenes, render, publish and listen.",
    )
    if report.errors:
        raise typer.Exit(1)


@app.command()
def narration(
    project: Path,
    video: str,
    profile: Annotated[str, typer.Option(help="Voice profile key from videos/voice.json.")],
    reuse_from: Annotated[
        str | None,
        typer.Option(
            help="Copy matching local Kokoro WAVs from this timed stem of the same source."
        ),
    ] = None,
) -> None:
    """List narration chunks to synthesize, one audio file per sentence."""
    require_video_notes()
    from tum_mcp.course.media.video_project import narration as run

    _emit(run(_project(project), video, profile, reuse_from=reuse_from))


@app.command()
def timing(
    project: Path,
    video: str,
    profile: Annotated[str | None, typer.Option(help="Voice profile key.")] = None,
    silent: Annotated[bool, typer.Option(help="Estimate timing for a silent draft.")] = False,
) -> None:
    """Measure narration audio and lay out beat timing."""
    require_video_notes()
    from tum_mcp.course.media.video_project import stored_storyboard
    from tum_mcp.course.media.video_project import timing as run
    from tum_mcp.course.media.video_trace import teaching_issues

    if silent == (profile is not None):
        raise CampusError(Code.ACTION_REQUIRED, "Pass exactly one of --profile or --silent.")
    root = _project(project)
    measured = run(root, video, profile=profile, silent=silent)
    action = (
        f"Write videos/scenes/{video}/chapters.py. When the voice picks out a detail, "
        "point to that part and keep its inputs readable. Then run render --draft."
    )
    if not silent:
        # Reuse the render rule while a repair still costs only the changed sentences.
        story, _ = stored_storyboard(root, video)
        issues, _ = teaching_issues(story, measured, [])
        pace = [f"{i['beat']} {i['detail']}" for i in issues if i["rule"] == "pace.formula"]
        if pace:
            action = (
                "pace.formula — revise phrasing or delivery, regenerate affected audio "
                "and rerun timing before rendering. With adaptive English Kokoro, adjust "
                "speech_speed on the affected beat only (0.76–1.00). " + " / ".join(pace)
            )
    _emit(measured, action)


@app.command()
def render(
    project: Path,
    video: str,
    final: Annotated[bool, typer.Option("--final/--draft", help="Render quality.")] = False,
    jobs: Annotated[
        int, typer.Option(min=1, max=8, help="Parallel chapter renders (default: cores, max 6).")
    ] = min(6, max(2, (os.cpu_count() or 2) - 2)),
    max_minutes: Annotated[
        float | None, typer.Option(min=1, help="Stop at a chapter boundary after this time.")
    ] = None,
    run: Annotated[str | None, typer.Option(help="Resume this run id.")] = None,
) -> None:
    """Lint scenes, render chapters, mix narration and check the result."""
    require_video_notes()
    from tum_mcp.course.media.video_project import render as start

    summary = start(
        _project(project),
        video,
        quality="final" if final else "draft",
        jobs=jobs,
        max_minutes=max_minutes,
        run=run,
    )
    _emit(
        summary,
        None
        if not summary.get("ok")
        else "Run publish with this run's id, then listen."
        if final
        else "Look at every contact sheet and fix what it shows, then run render --final.",
    )
    if not summary.get("ok"):
        raise typer.Exit(1)


@app.command()
def frames(
    project: Path,
    video: str,
    run: Annotated[str, typer.Option(help="Run id.")],
    at: Annotated[str, typer.Option(help="Comma-separated seconds, e.g. 12.5,40")],
) -> None:
    """Write a contact sheet of frames at the given times for visual review."""
    from tum_mcp.course.media.video_project import frames as extract

    try:
        times = [float(value) for value in at.split(",") if value.strip()]
    except ValueError:
        raise CampusError(Code.INVALID_RESPONSE, "--at takes comma-separated seconds.") from None
    if not times or len(times) > 24 or any(not math.isfinite(t) or t < 0 for t in times):
        raise CampusError(Code.INVALID_RESPONSE, "Give 1 to 24 non-negative times.")
    _emit({"sheet": extract(_project(project), video, run, times)})


@app.command("fresh-review")
def fresh_review(
    project: Path,
    video: str,
    run: Annotated[str, typer.Option(help="Run id, usually a draft run.")],
    host: Annotated[Literal["claude", "codex"], typer.Option()] = "claude",
    command: Annotated[
        str | None, typer.Option(help="A checker command template; {prompt} is replaced.")
    ] = None,
) -> None:
    """Check a run in a separate read-only session: every sentence against its frame, and the
    whole video as a newcomer. Publishing a current-rules video requires it."""
    from tum_mcp.course.media.video_project import fresh_review as check

    _emit(check(_project(project), video, run, host, command))


@app.command("pause-packet")
def pause_packet(
    project: Path,
    video: str,
    run: Annotated[str, typer.Option(help="Run id.")],
) -> None:
    """Write a sheet per beat with a frame as each sentence ends, and the sentences, for a
    fresh reviewer to check each working beat's operations and every term a newcomer meets."""
    from tum_mcp.course.media.video_project import pause_packet as build

    _emit(build(_project(project), video, run))


@app.command()
def check(project: Path, video: str, run: Annotated[str, typer.Option(help="Run id.")]) -> None:
    """Re-run media checks for a rendered run."""
    from tum_mcp.course.media.video_project import recheck

    report = recheck(_project(project), video, run)
    _emit(report)
    if not report.ok:
        raise typer.Exit(1)


@app.command()
def publish(
    project: Path,
    video: str,
    run: Annotated[str, typer.Option(help="Checked final run id.")],
    teaching_review: Annotated[Path, typer.Option(help="Teaching review notes (Markdown).")],
    visual_review: Annotated[Review, typer.Option(help="Whether frames were inspected.")],
) -> None:
    """Install a checked final run under videos/ and record its receipt."""
    require_video_notes()
    from tum_mcp.course.media.video_project import publish as install

    receipt = install(
        _project(project),
        video,
        run,
        teaching_review=teaching_review.expanduser().resolve(),
        visual_review="performed" if visual_review == Review.PERFORMED else "not_performed",
    )
    _emit(receipt, f"Run listen on {video}; reword what it flags, then render and publish again.")


@app.command()
def listen(
    project: Path,
    video: str,
    dispose: Annotated[
        list[str] | None,
        typer.Option("--dispose", help="Record SENTENCE=REASON for a flag in the current report."),
    ] = None,
) -> None:
    """Transcribe a published video's narration, compare it with its cues and sample frames."""
    require_video_notes()
    from tum_mcp.course.media.listening import listen_video

    _emit(listen_video(_project(project), video, tuple(dispose or ())))


@app.command()
def acknowledge(
    project: Path,
    video: str,
    review: Annotated[Path, typer.Option(help="Coverage review notes (Markdown).")],
) -> None:
    """Keep a published video after a unit edit that does not touch its teaching."""
    require_video_notes()
    from tum_mcp.course.media.video_project import acknowledge as run

    _emit(run(_project(project), video, review.expanduser().resolve()))


@app.command()
def prune(
    project: Path,
    preview: Annotated[bool, typer.Option(help="List candidates without deleting them.")] = False,
    include_current: Annotated[
        bool, typer.Option(help="Also remove idle, rebuildable chapter caches.")
    ] = False,
    keep: Annotated[int, typer.Option(min=0, max=20, help="Newest idle runs kept per video.")] = 1,
) -> None:
    """Remove older idle runs and caches of older runtimes from videos/.build."""
    from tum_mcp.course.media.video_project import prune as run

    _emit(run(_project(project), keep=keep, preview=preview, include_current=include_current))
