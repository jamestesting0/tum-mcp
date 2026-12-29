"""Audio Notes commands for the course agent; data commands print JSON."""

import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from tum_mcp.errors import CampusError, Code
from tum_mcp.extension_selection import audio_notes_enabled

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)


class SchemaName(StrEnum):
    CATEGORY = "category"
    VOICE = "voice"
    PLAN = "plan"
    DRAFT = "draft"


class ModeChoice(StrEnum):
    PREVIEW = "preview"
    STUDY = "study"
    REVISION = "revision"
    WALKTHROUGH = "walkthrough"


def _ready(project: Path) -> Path:
    if not audio_notes_enabled():
        raise CampusError(
            Code.ACTION_REQUIRED,
            "Install the optional Audio Notes extension with tum-mcp install audio-notes.",
        )
    root = project.expanduser().resolve()
    if not root.is_dir():
        raise CampusError(Code.ACTION_REQUIRED, "Pass the course project folder.")
    return root


def _emit(value: object, next_action: str | None = None) -> None:
    if next_action is not None and isinstance(value, dict):
        value = {**value, "next_action": next_action}
    typer.echo(json.dumps(value, indent=2, default=str))


@app.command()
def schema(
    name: Annotated[str | None, typer.Argument()] = None,
    example: Annotated[bool, typer.Option("--example", help="Show an example to copy.")] = False,
) -> None:
    """Print the category script or voice contract, or with --example an example and its rule."""
    from tum_mcp.course.media.audio_brief import CompactDraftInput
    from tum_mcp.course.media.audio_project import AudioPlanInput, CategoryScript
    from tum_mcp.course.media.examples import catalogue
    from tum_mcp.course.media.examples import example as show
    from tum_mcp.course.media.video_content import VoiceFile

    if example:
        if name is None or name == "list":
            _emit(sorted(catalogue("audio")))
            return
        rule, value = show("audio", name)
        typer.echo(f"Rule: {rule}", err=True)
        _emit(value)
        return
    if name not in {item.value for item in SchemaName}:
        raise CampusError(Code.ACTION_REQUIRED, "Choose a schema name or use --example list.")
    models = {
        SchemaName.CATEGORY: CategoryScript,
        SchemaName.VOICE: VoiceFile,
        SchemaName.PLAN: AudioPlanInput,
        SchemaName.DRAFT: CompactDraftInput,
    }
    _emit(models[SchemaName(name)].model_json_schema())


@app.command()
def sources(
    project: Path,
    unit: Annotated[
        str | None, typer.Option("--unit", help="Filter to one Study unit key.")
    ] = None,
    topic: Annotated[
        str | None, typer.Option("--topic", help="Filter Exam items to one topic key.")
    ] = None,
) -> None:
    """List Study units, exercises, Exam entries and patterns with their required parts."""
    from tum_mcp.course.media.audio_project import sources as run

    _emit(run(_ready(project), unit=unit, topic=topic))


@app.command()
def plan(
    project: Path,
    spec: Annotated[Path, typer.Argument(help="JSON plan file (schema: audio-notes schema plan).")],
) -> None:
    """Plan audio tracks, multi-part Study series partitions, and playback order."""
    from tum_mcp.course.media.audio_project import plan_tracks
    from tum_mcp.course.workflow.tasks import media_registration

    result = plan_tracks(_ready(project), spec.expanduser().resolve())
    _emit(result, media_registration(result["media_refs"]))


@app.command()
def outline(
    project: Path,
    stem: str,
    source: Annotated[
        list[str] | None,
        typer.Option(
            help="unit:KEY, exercise:SET/KEY, pattern:KEY or concept:KEY; repeatable. "
            "Omit if stem is already in audio/plan.json."
        ),
    ] = None,
    title: Annotated[str | None, typer.Option(help="Track title.")] = None,
    mode: Annotated[
        ModeChoice | None,
        typer.Option(
            "--mode",
            help="Preview (lesson and exercise default), study, revision, or walkthrough.",
        ),
    ] = None,
    key: Annotated[str | None, typer.Option("--key", help="Explicit category key.")] = None,
) -> None:
    """Write a draft script whose chapters already cover every required part."""
    from tum_mcp.course.media.outline import audio as run

    _emit(
        run(
            _ready(project),
            stem,
            source,
            title,
            mode=mode.value if mode is not None else None,
            key=key,
        ),
        "Replace every Write: sentence, then run check. The request ends with a published "
        "track, not a script.",
    )


@app.command()
def check(project: Path, stem: str) -> None:
    """Validate audio/categories/STEM.json: sources, coverage and speakable sentences."""
    from tum_mcp.course.media.audio_project import check as run

    report = run(_ready(project), stem)
    _emit(
        report,
        None
        if report["errors"]
        else "Review the script as continuous speech, then run narration, synthesize every "
        "listed file and publish.",
    )
    if report["errors"]:
        raise typer.Exit(1)


@app.command()
def brief(
    project: Path,
    stem: Annotated[
        str | None, typer.Option("--stem", help="Planned stem in audio/plan.json.")
    ] = None,
    source: Annotated[
        list[str] | None,
        typer.Option(
            "--source",
            help="unit:KEY, exercise:SET/KEY, pattern:KEY or concept:KEY; repeatable.",
        ),
    ] = None,
    mode: Annotated[
        ModeChoice | None,
        typer.Option(
            "--mode",
            help="Preview (lesson and exercise default), study, revision, or walkthrough.",
        ),
    ] = None,
) -> None:
    """Emit a spoiler-free teaching brief with aliases, walkthrough skeletons and equation prep."""
    from tum_mcp.course.media.audio_brief import brief as run

    payload = {
        **run(
            _ready(project),
            stem=stem,
            sources=source,
            mode=mode.value if mode is not None else None,
        ),
        "next_action": "Author a compact draft using the aliases and source_hashes above, "
        "then run `compile`.",
    }
    typer.echo(json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str))


@app.command(name="compile")
def compile_cmd(
    project: Path,
    draft: Annotated[
        Path, typer.Argument(help="Compact draft JSON (schema: audio-notes schema draft).")
    ],
) -> None:
    """Compile a compact draft (aliases + inline pauses) to audio/categories/STEM.json and check."""
    from tum_mcp.course.media.audio_brief import compile_draft as run

    report = run(_ready(project), draft.expanduser().resolve())
    _emit(
        report,
        None
        if report["errors"]
        else "Review the script as continuous speech, write candidate-review.md, then run "
        "synthesize and publish.",
    )
    if report["errors"]:
        raise typer.Exit(1)


@app.command()
def synthesize(
    project: Path,
    stems: Annotated[list[str], typer.Argument(help="One or more category stems to synthesize.")],
) -> None:
    """Synthesize missing local Kokoro chunks across one or more stems with chunk-cache reuse."""
    from tum_mcp.course.media.audio_tts import synthesize as run

    result = run(_ready(project), stems)
    _emit(
        result,
        "Run publish for each synthesized stem with --teaching-review "
        "audio/.build/STEM/candidate-review.md.",
    )


@app.command()
def narration(project: Path, stem: str) -> None:
    """List the audio file to synthesize for each sentence of a category."""
    from tum_mcp.course.media.audio_project import narration as run

    _emit(run(_ready(project), stem))


@app.command()
def listen(
    project: Path,
    stems: Annotated[
        list[str], typer.Argument(help="One or more published stems (batched shares one session).")
    ],
    dispose: Annotated[
        list[str] | None,
        typer.Option("--dispose", help="Record SENTENCE=REASON for a flag in the current report."),
    ] = None,
) -> None:
    """Transcribe one or more published tracks and compare them with scripts, timing and pauses."""
    from tum_mcp.course.media.listening import listen_audio, listen_audio_batch

    root = _ready(project)
    if len(stems) == 1:
        _emit(listen_audio(root, stems[0], tuple(dispose or ())))
        return
    if dispose:
        raise CampusError(
            Code.ACTION_REQUIRED, "Pass a single stem when recording --dispose dispositions."
        )
    _emit(listen_audio_batch(root, stems))


@app.command()
def publish(
    project: Path,
    stem: str,
    teaching_review: Annotated[Path, typer.Option(help="Teaching review notes (Markdown).")],
) -> None:
    """Assemble, check and install one category track with its manifest receipt."""
    from tum_mcp.course.media.audio_project import publish as run

    _emit(
        run(_ready(project), stem, teaching_review.expanduser().resolve()),
        f"Run listen on {stem}; reword what it flags, then publish again.",
    )
