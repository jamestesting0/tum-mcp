"""Trusted local commands supporting the study skills. Campus access stays in read tools."""

import json
from dataclasses import asdict
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal

import typer
from pydantic import JsonValue

from tum_mcp.commands.help import lazy_groups
from tum_mcp.course.content.store import document_writes, index_name, present, read_document
from tum_mcp.course.output import emit, summarize
from tum_mcp.course.relations.cli import register as register_links
from tum_mcp.errors import CampusError, Code

app = typer.Typer(invoke_without_command=True, pretty_exceptions_show_locals=False)
register_links(app)
# Host hooks run `study task hook` on every prompt, so the groups load only when used.
lazy_groups(
    app,
    {
        "task": ("tum_mcp.course.workflow.cli", "Track a complete local course request."),
        "comments": (
            "tum_mcp.course.app.comment_cli",
            "Read and address local passage comments.",
            "Author",
        ),
        "learner": (
            "tum_mcp.course.learner.cli",
            "This student's private learning record for the course.",
            "Study",
        ),
        "publish": (
            "tum_mcp.course.app.publish_cli",
            "Publish a public study website. Repository history stays private by default.",
            "Publish",
        ),
    },
)


@app.callback()
def launch(
    context: typer.Context,
    port: Annotated[
        int | None,
        typer.Option(min=0, max=65535, help="Exact local port. Use 0 for any free port."),
    ] = None,
) -> None:
    """Open this course's study app, or run a study management command."""
    if context.invoked_subcommand is None:
        from tum_mcp.course.app.preview_launch import serve as preview

        preview(Path.cwd(), port, open_browser=True)


@app.command(rich_help_panel="Setup")
def refresh() -> None:
    """Apply the installed package's UI to this local course."""
    from tum_mcp.course.app.build import build as build_site

    _ = build_site(Path.cwd(), refresh_ui=True)
    typer.echo("Study UI is up to date locally.")


@app.command(rich_help_panel="Setup")
def template() -> None:
    """Describe the packaged study starter; build installs it without overwriting edits."""
    from tum_mcp.course.app.build import TEMPLATE_FILES
    from tum_mcp.course.project.store import digest

    source = files("tum_mcp") / "bundled/course_app/site"
    hashes = {name: digest((source / name).read_bytes()) for name in TEMPLATE_FILES}
    typer.echo(
        json.dumps(
            {
                "template": "course_app/site",
                "revision": digest(json.dumps(hashes, sort_keys=True).encode()),
                "files": list(TEMPLATE_FILES),
                "author": "app/study/course.json and app/study/units/<unit>.json",
                "exercise_author": "app/exercises/sets.json and app/exercises/<set>/<problem>.json",
                "lecture_author": "app/lectures/ (optional Lecture extension)",
                "install": "tum-mcp study build PROJECT",
                "synthetic_preview": "tum-mcp study demo PROJECT",
            },
            indent=2,
        )
    )


@app.command(rich_help_panel="Setup")
def init(
    project: Path,
    course: Annotated[str, typer.Option(help="Required, explicitly chosen course title.")],
    snapshot: Annotated[Path, typer.Option(help="Validated source snapshot JSON.")],
    learner: Annotated[
        Literal["on", "off"] | None,
        typer.Option(
            help="Only when the student asked: keep a private learning record? Default off."
        ),
    ] = None,
) -> None:
    """Bind one chosen course and initialize its local study inventory."""
    from tum_mcp.course.learner.record import default_consent, set_consent
    from tum_mcp.course.project.sync import sync

    if not course.strip():
        raise CampusError(Code.ACTION_REQUIRED, "An explicit course input is required.")
    root = project.expanduser().resolve()
    report = sync(project, snapshot, course_input=course)
    if not report.conflicts:
        if learner is not None:
            set_consent(root, learner, "setup")
        else:
            default_consent(root)
    typer.echo(json.dumps(asdict(report), indent=2))
    if report.conflicts:
        raise typer.Exit(2)


@app.command(name="sync", rich_help_panel="Setup")
def synchronize(project: Path, snapshot: Annotated[Path, typer.Option()]) -> None:
    """Reconcile one course snapshot; preserve edits and incomplete source checks."""
    from tum_mcp.course.project.sync import sync

    report = sync(project, snapshot)
    typer.echo(json.dumps(asdict(report), indent=2))
    if report.conflicts:
        raise typer.Exit(2)


@app.command(rich_help_panel="Setup")
def status(project: Path) -> None:
    """Choose initialization, synchronization or local recovery without writing files."""
    from tum_mcp.course.project.status import project_status

    typer.echo(project_status(project).model_dump_json(indent=2))


@app.command(rich_help_panel="Setup")
def inspect(project: Path) -> None:
    """Show course identity, source coverage and units that need regeneration."""
    from tum_mcp.course.app.build import read_content, stale_units
    from tum_mcp.course.content.exercise_data import read_exercises, stale_exercises
    from tum_mcp.course.learner.record import consent
    from tum_mcp.course.lecture.data import lecture_health, read_lectures, stale_lectures
    from tum_mcp.course.project.context import context_review
    from tum_mcp.course.project.store import PRIVATE, load_state
    from tum_mcp.course.sources.duplicates import exact_groups

    root = project.expanduser().resolve()
    state = load_state(root)
    digests: dict[Path, str] = {}
    stale = (
        stale_units(root, state, read_content(root), digests=digests)
        if present(root, "study")
        else ()
    )
    exercises = read_exercises(root)
    lectures = read_lectures(root)
    from tum_mcp.course.content.exam_data import read_exam, stale_exam

    exam = read_exam(root)
    typer.echo(
        json.dumps(
            {
                "course": state.course.model_dump(mode="json"),
                "generation": state.generation,
                "private_folder": PRIVATE,
                "learner": consent(root),
                "course_context": context_review(root, state, digests=digests).model_dump(
                    mode="json"
                ),
                "coverage": [item.model_dump(mode="json") for item in state.coverage],
                "resources": len(state.resources),
                "duplicate_sources": [
                    group.model_dump(mode="json") for group in exact_groups(state)
                ],
                "content_path": index_name("study"),
                "exercises_path": index_name("exercises"),
                "lectures_path": index_name("lectures"),
                "lectures": len(lectures.lectures) if lectures else 0,
                "stale_lectures": stale_lectures(root, state, lectures) if lectures else (),
                "lecture_evidence": lecture_health(root, lectures) if lectures else (),
                "stale_units": stale,
                "stale_exercises": (
                    stale_exercises(root, state, exercises, digests=digests) if exercises else ()
                ),
                "exam_path": index_name("exam"),
                "stale_exam": stale_exam(root, state, exam, digests=digests) if exam else (),
            },
            indent=2,
        )
    )


@app.command(name="exam-report", rich_help_panel="Check")
def exam_report_command(
    project: Path,
    section: Annotated[
        Literal["stats", "blueprint", "practice", "review", "targets", "stale", "duplicates"]
        | None,
        typer.Option(help="Only this part; duplicates also compares exam and exercise text."),
    ] = None,
    full: Annotated[bool, typer.Option("--json", help="Print the whole result.")] = False,
) -> None:
    """Report Exam statistics, blueprint, review items, targets and stale items as JSON."""
    from tum_mcp.course.content.exam_data import exam_report, read_exam, stale_exam
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.sources.duplicates import exact_groups, near_candidates

    root = project.expanduser().resolve()
    state = load_state(root)
    exam = read_exam(root)
    materials: dict[str, list[str]] = {}
    for item in state.resources:
        if item.status == "current":
            materials.setdefault(item.resource.kind, []).append(item.resource.key)
    result: dict = {"exam_path": index_name("exam"), "prepared": exam is not None}
    if section is None:
        result["materials"] = {key: sorted(value) for key, value in sorted(materials.items())}
        result["duplicates"] = {"exact": [g.model_dump() for g in exact_groups(state)]}
    if section == "duplicates":
        result["duplicates"] = near_candidates(root, state).model_dump()
    if exam is not None:
        report = exam_report(exam)
        parts = {
            "stats": report["statistics"],
            "blueprint": report["blueprint"],
            "practice": report["practice"],
            "review": report["review"],
            "targets": {"flags": report["targets"], "uncovered_core": report["uncovered_core"]},
            "stale": list(stale_exam(root, state, exam)),
        }
        result.update(
            parts if section is None else {k: v for k, v in parts.items() if k == section}
        )
    emit(root, "exam-report", result, full=full or section is not None)


@app.command(rich_help_panel="Check")
def report(
    project: Path,
    section: Annotated[
        Literal[
            "quality",
            "structure",
            "coverage",
            "review",
            "render",
            "readiness",
            "coverage-plan",
        ]
        | None,
        typer.Option(help="Only this part."),
    ] = None,
    full: Annotated[bool, typer.Option("--json", help="Print the whole result.")] = False,
    preparation: Annotated[
        str | None, typer.Option(help="Preparation scope ID for readiness.")
    ] = None,
    batch: Annotated[
        str | None, typer.Option(help="Batch ID for combined draft readiness.")
    ] = None,
) -> None:
    """Report review flags, the course map, uncovered sources, scorecard and render check."""
    from functools import cache

    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.app.visuals import render_report
    from tum_mcp.course.checks.plans import Plan
    from tum_mcp.course.checks.report import (
        exam_block_flags,
        handbook_flags,
        language_flags,
        lecture_flags,
        missing_pair_flags,
        quality_flags,
        term_flags,
    )
    from tum_mcp.course.checks.structure import course_map
    from tum_mcp.course.content.exam_data import (
        exam_item_flags,
        meta_flags,
        read_exam,
        sheet_flags,
    )
    from tum_mcp.course.content.exercise_data import read_exercises
    from tum_mcp.course.content.terms import read_terms
    from tum_mcp.course.lecture.data import read_lectures
    from tum_mcp.course.ledger.coverage import coverage_report, read_ledger
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.context import handbook_context
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.review.loop import load as load_review
    from tum_mcp.course.review.loop import review_overview

    root = project.expanduser().resolve()
    if section == "coverage-plan":
        from tum_mcp.course.checks.coverage_plan import assess_plan

        if not preparation or batch:
            raise CampusError(
                Code.ACTION_REQUIRED, "Use --preparation ID for a source coverage plan."
            )
        emit(
            root,
            "coverage-plan",
            {"coverage_plan": assess_plan(root, preparation).report()},
            full=True,
        )
        return
    if section == "readiness":
        from tum_mcp.course.checks.preparation import assess

        if batch and preparation:
            raise CampusError(Code.ACTION_REQUIRED, "Choose --batch or --preparation.")
        if batch:
            from tum_mcp.course.checks.batch import assess_batch

            reading = assess_batch(root, batch)
        elif preparation:
            reading = assess(root, preparation)
        else:
            raise CampusError(Code.ACTION_REQUIRED, "Name --batch ID or --preparation ID.")
        items: dict[str, JsonValue] = {}
        for item in reading.items:
            count = sum(
                problem.startswith(f"{item}:") or problem.startswith(f"{item}/")
                for problem in reading.problems
            )
            items[item] = {"status": "blocked" if count else "ready", "problems": count}
        result = reading.report()
        summary: dict[str, JsonValue] = {
            "ready": reading.ready,
            "problems": list(reading.problems),
            "next_action": result["next_action"],
            "workspace_actions": result["workspace_actions"],
            "items": items,
        }
        emit(root, "readiness", {"readiness": result}, full=full, summary=summary)
        return
    if preparation is not None or batch is not None:
        raise CampusError(Code.ACTION_REQUIRED, "Use scope selectors with --section readiness.")
    state = load_state(root)
    content = read_content(root) if present(root, "study") else None
    exercises = read_exercises(root)
    exam = cache(lambda: read_exam(root))
    lectures = cache(lambda: read_lectures(root))
    ledger = cache(lambda: read_ledger(root))
    terms = cache(lambda: read_terms(root))
    media = cache(lambda: discover(root, state, content))
    plan_cache: dict[str, Plan | None] = {}
    unit_dumps: dict[str, dict] = {}
    exercise_dumps: dict[tuple[str, str], dict] = {}
    pattern_dumps: dict[str, dict] = {}

    @cache
    def quality_parts() -> dict[str, list[dict[str, JsonValue]]]:
        loaded_exam = exam()
        loaded_lectures = lectures()
        loaded_terms = terms()
        languages, student_course_lang, handbook_err = handbook_context(root)
        if content:
            for unit in content.units:
                unit_dumps.setdefault(unit.key, unit.model_dump(mode="json"))
        if exercises:
            for group in exercises.sets:
                for exercise in group.exercises:
                    exercise_dumps.setdefault(
                        (group.key, exercise.key), exercise.model_dump(mode="json")
                    )
        if loaded_exam:
            for pattern in loaded_exam.patterns:
                pattern_dumps.setdefault(pattern.key, pattern.model_dump(mode="json"))
        return {
            "quality": quality_flags(
                content,
                exercises,
                root=root,
                unit_dumps=unit_dumps,
                exercise_dumps=exercise_dumps,
                plans=plan_cache,
                state=state,
            ),
            "exam_block": exam_block_flags(loaded_exam, pattern_dumps=pattern_dumps),
            "exam_item": exam_item_flags(loaded_exam),
            "sheet": sheet_flags(loaded_exam),
            "meta": meta_flags(loaded_exam),
            "lecture": lecture_flags(loaded_lectures),
            "language": language_flags(
                languages,
                content,
                exercises,
                loaded_exam,
                unit_dumps=unit_dumps,
                exercise_dumps=exercise_dumps,
                pattern_dumps=pattern_dumps,
            ),
            "term": term_flags(loaded_terms, content, exercises, loaded_exam, loaded_lectures),
            "handbook": handbook_flags(handbook_err),
            "missing_pair": missing_pair_flags(
                loaded_terms,
                languages,
                student_course_lang,
                {
                    "study": content is not None,
                    "exercises": exercises is not None,
                    "exam": loaded_exam is not None,
                    "lectures": loaded_lectures is not None,
                },
            ),
        }

    def quality() -> list[dict[str, JsonValue]]:
        found = quality_parts()
        return [
            *found["quality"],
            *found["exam_block"],
            *found["exam_item"],
            *found["sheet"],
            *found["meta"],
            *found["lecture"],
            *found["language"],
            *found["term"],
            *found["handbook"],
            *found["missing_pair"],
        ]

    structure = cache(
        lambda: course_map(
            content,
            exercises,
            exam(),
            lectures(),
            ledger=ledger(),
            media=media().structure,
        )
    )

    def review() -> dict[str, JsonValue]:
        context = load_review(
            root,
            state=state,
            content=content,
            exercises=exercises,
            exam=exam(),
            lectures=lectures(),
            ledger=ledger(),
            terms=terms(),
            media_inventory=media(),
            course_structure=structure() if section is None else None,
            plans=plan_cache,
            unit_dumps=unit_dumps,
            exercise_dumps=exercise_dumps,
            pattern_dumps=pattern_dumps,
            precomputed_flags=quality_parts() if section is None else None,
        )
        return review_overview(root, context=context)

    parts = {
        "quality": quality,
        "structure": structure,
        "coverage": lambda: coverage_report(state, content, exercises, ledger(), exam()),
        "review": review,
        "render": lambda: render_report(root, content, exercises, exam()),
    }
    result = {name: build() for name, build in parts.items() if section in {None, name}}
    emit(root, "report", result, full=full or section is not None)


@app.command(rich_help_panel="Sources")
def duplicates(
    project: Path,
    near: Annotated[
        bool, typer.Option(help="Also compare exam and exercise text for near-duplicate copies.")
    ] = False,
) -> None:
    """Report identical and likely duplicate materials across providers; nothing is merged."""
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.sources.duplicates import DuplicateReport, exact_groups, near_candidates

    root = project.expanduser().resolve()
    state = load_state(root)
    report = near_candidates(root, state) if near else DuplicateReport(exact=exact_groups(state))
    typer.echo(report.model_dump_json(indent=2))


@app.command(name="import", rich_help_panel="Sources")
def import_material(
    project: Path,
    file: Annotated[Path, typer.Option(help="A file you already hold (PDF, text or image).")],
    kind: Annotated[
        Literal["exam", "content", "exercise", "other"], typer.Option(help="Material folder.")
    ],
    title: Annotated[str, typer.Option(help="Short descriptive title.")],
) -> None:
    """Add a file you hold as a private local source; it is never published."""
    from tum_mcp.course.sources.imports import import_file

    typer.echo(import_file(project, file, kind, title).model_dump_json(indent=2))


@app.command(rich_help_panel="Sources")
def repository(
    project: Path,
    source: Annotated[
        Path,
        typer.Option(
            "--from", help="The folder artemis_get_repository saved, or a clone you hold."
        ),
    ],
    exercise: Annotated[
        int | None, typer.Option(help="The Artemis exercise ID, for a clone.")
    ] = None,
    include: Annotated[
        list[str] | None, typer.Option(help="A glob of files to keep; repeat for each.")
    ] = None,
) -> None:
    """Snapshot an exercise's template files into the project; prints no file text."""
    from tum_mcp.course.sources.repository import import_clone, import_snapshot, listing

    root, folder = project.expanduser().resolve(), source.expanduser().resolve()
    if (folder / "manifest.json").is_file():
        manifest, files = import_snapshot(root, folder)
    elif exercise is None:
        raise CampusError(
            Code.ACTION_REQUIRED, "Name the Artemis exercise of a clone: --exercise ID."
        )
    else:
        manifest, files = import_clone(root, folder, exercise, tuple(include or ()))
    typer.echo(json.dumps(listing(manifest, files), indent=2))


@app.command(name="files", rich_help_panel="Author")
def project_files(
    project: Path,
    exercise: Annotated[str, typer.Argument(help="The exercise key.")],
    source: Annotated[
        str,
        typer.Option("--from", help="artemis-ID for a snapshot, or a folder of starter files."),
    ],
    origin: Annotated[
        Literal["repository", "rebuilt", "authored"],
        typer.Option(help="Where the files come from."),
    ] = "repository",
    editable: Annotated[
        list[str] | None, typer.Option(help="A path the student edits; repeat for each file.")
    ] = None,
    solutions: Annotated[
        Path | None, typer.Option(help="A folder holding each editable file solved.")
    ] = None,
    open_path: Annotated[str | None, typer.Option("--open", help="The file shown first.")] = None,
    description: Annotated[str | None, typer.Option(help="What the project is.")] = None,
    rebuilt_because: Annotated[
        str | None, typer.Option(help="Why a rebuilt project stands in for Artemis files.")
    ] = None,
) -> None:
    """Write an exercise's project from real files: a snapshot byte for byte, or starters."""
    from tum_mcp.course.content.projects import pack

    root = project.expanduser().resolve()
    result = pack(
        root,
        exercise,
        source,
        origin=origin,
        editable=tuple(editable or ()),
        solutions=(root / solutions.expanduser()) if solutions else None,
        open_path=open_path,
        description=description,
        rebuilt_because=rebuilt_because,
    )
    typer.echo(json.dumps(result, indent=2))


@app.command(rich_help_panel="Sources")
def text(
    project: Path,
    key: Annotated[str, typer.Option(help="Inventory resource key.")],
    pages: Annotated[
        str | None, typer.Option(help="Page N, FIRST-LAST or a list such as 3,7-9.")
    ] = None,
    images: Annotated[
        bool, typer.Option(help="Also render each page to a PNG to look at (12 pages at most).")
    ] = False,
) -> None:
    """Print a stored material's page text, extracted once per content hash."""
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.sources.text import document_text, page_images, text_view

    root = project.expanduser().resolve()
    state = load_state(root)
    source_cache: dict[str, tuple[Path, bytes, str]] = {}
    view = text_view(document_text(root, key, state, source_cache=source_cache), key, pages)
    view["path"] = next(item.path for item in state.resources if item.resource.key == key)
    if images:
        rendered = page_images(
            root,
            key,
            [page["number"] for page in view["pages"]],
            state,
            source_cache=source_cache,
        )
        for page in view["pages"]:
            page["image"] = rendered[page["number"]]
    typer.echo(json.dumps(view, indent=2))


@app.command(rich_help_panel="Sources")
def figure(
    project: Path,
    key: Annotated[str, typer.Option(help="Inventory resource key of a PDF.")],
    page: Annotated[int, typer.Option(min=1, help="Page number.")],
    region: Annotated[
        str | None, typer.Option(help="Listed region to crop, or several merged: 2 or 2+3.")
    ] = None,
    box: Annotated[
        str | None, typer.Option(help="Page fractions x0,y0,x1,y1 from the top left.")
    ] = None,
    name: Annotated[str | None, typer.Option(help="Saves figures/NAME.png in the app.")] = None,
) -> None:
    """List a page's figure regions with a numbered preview, or crop one into the app."""
    from tum_mcp.course.sources.page_figures import crop_figure, page_regions

    root = project.expanduser().resolve()
    if region is None and box is None:
        result = page_regions(root, key, page)
    elif name is None:
        raise CampusError(Code.INVALID_RESPONSE, "Name the figure with --name.")
    else:
        try:
            numbers = [int(part) for part in region.split("+")] if region else None
            corners = [float(part) for part in box.split(",")] if box else None
        except ValueError:
            raise CampusError(
                Code.INVALID_RESPONSE, "Use --region 2 or 2+3, or --box x0,y0,x1,y1."
            ) from None
        result = crop_figure(root, key, page, name, regions=numbers, box=corners)
    typer.echo(json.dumps(result, indent=2))


@app.command(rich_help_panel="Sources")
def find(
    project: Path,
    query: Annotated[
        str | None, typer.Argument(help="Words that must all appear on one page.")
    ] = None,
    kind: Annotated[
        Literal["exam", "content", "exercise", "other"] | None,
        typer.Option(help="Only this material folder."),
    ] = None,
    limit: Annotated[int, typer.Option(min=1, max=100, help="Most pages to list.")] = 10,
) -> None:
    """List stored sources, or find the pages that contain every query word."""
    from tum_mcp.course.sources.text import find_sources

    result = find_sources(project, query, kind, limit)
    typer.echo(json.dumps(result, indent=2, ensure_ascii=False))


@app.command(rich_help_panel="Author")
def links(
    project: Path,
    none: Annotated[
        str | None, typer.Option(help="Record that ITEM has no fitting link in --target.")
    ] = None,
    target: Annotated[
        str | None, typer.Option(help="study, cheatsheet, exercises or lectures.")
    ] = None,
    reason: Annotated[str | None, typer.Option(help="Why no link fits, for --none.")] = None,
) -> None:
    """List items without a link to each existing workspace, or record why none fits."""
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.checks.links import record_none, report
    from tum_mcp.course.content.exam_data import read_exam
    from tum_mcp.course.content.exercise_data import read_exercises
    from tum_mcp.course.content.store import present
    from tum_mcp.course.lecture.data import read_lectures

    root = project.expanduser().resolve()
    study = read_content(root) if present(root, "study") else None
    documents = (study, read_exercises(root), read_exam(root), read_lectures(root))
    if none is None:
        typer.echo(json.dumps(report(root, *documents), indent=2))
        return
    if not target or not reason:
        raise CampusError(Code.ACTION_REQUIRED, "Give --target and --reason with --none.")
    typer.echo(json.dumps(record_none(root, *documents, none, target, reason), indent=2))


@app.command(rich_help_panel="Author")
def build(
    project: Path,
    local_only: Annotated[
        bool, typer.Option(help="Skip configured GitHub publishing for this build.")
    ] = False,
) -> None:
    """Validate current source-linked content and build the local study app."""
    from tum_mcp.course.app.build import build as build_site
    from tum_mcp.course.checks.changes import changed_problems

    result = build_site(project, publish=not local_only)
    # What the author just changed and must fix before the draft can be ready.
    problems = changed_problems(project.expanduser().resolve())
    typer.echo(json.dumps(asdict(result) | ({"problems": problems} if problems else {}), indent=2))
    if result.publication is not None and result.publication.status in {"pending", "failed"}:
        raise typer.Exit(2)


@app.command(rich_help_panel="Author")
def schema(
    kind: Annotated[str | None, typer.Argument()] = None,
    definition: Annotated[
        str | None, typer.Option(help="Only this definition, such as Unit or DiagramBlock.")
    ] = None,
    example: Annotated[bool, typer.Option("--example", help="Show a block example.")] = False,
    full: Annotated[
        bool, typer.Option("--all", help="Print every definition of a workspace schema.")
    ] = False,
) -> None:
    """Print the machine-readable input schema for the calling agent."""
    from tum_mcp.course.content.study import StudyContent
    from tum_mcp.course.project.models import Snapshot

    if example:
        if definition is not None:
            raise CampusError(Code.ACTION_REQUIRED, "Choose an example or a schema, not both.")
        exemplars = files("tum_mcp") / "bundled/exemplars"
        catalogue = json.loads((exemplars / "blocks.json").read_bytes())
        for name in ("exam-pattern", "exam-mock"):
            catalogue[name] = json.loads((exemplars / f"{name}.json").read_bytes())
        if kind is None or kind == "list":
            typer.echo(json.dumps(sorted(catalogue), indent=2))
        elif kind in catalogue:
            from tum_mcp.course.content.study import block_guide

            if guide := block_guide(kind):
                typer.echo(f"Rule: {guide}", err=True)
            typer.echo(json.dumps(catalogue[kind], indent=2, ensure_ascii=False))
        else:
            raise CampusError(Code.ACTION_REQUIRED, f"Unknown example {kind}; use --example list.")
        return
    if kind is None:
        raise CampusError(Code.ACTION_REQUIRED, "Choose a schema kind or use --example.")
    match kind:
        case "batch":
            from tum_mcp.course.checks.batch import Batch

            result = Batch.model_json_schema()
        case "lecture-selection":
            from tum_mcp.course.lecture.selection import Selection

            result = Selection.model_json_schema()
        case "lecture-selection-work":
            from tum_mcp.course.lecture.selection import WorkingSelection

            result = WorkingSelection.model_json_schema()
        case "snapshot":
            result = Snapshot.model_json_schema()
        case "content":
            result = StudyContent.model_json_schema()
        case "exercises":
            from tum_mcp.course.content.exercises import ExerciseContent

            result = ExerciseContent.model_json_schema()
        case "terms":
            from tum_mcp.course.content.terms import TermList

            result = TermList.model_json_schema()
        case "exam":
            from tum_mcp.course.content.exam import ExamContent

            result = ExamContent.model_json_schema()
        case "preparation":
            from tum_mcp.course.ledger.preparation import Preparation

            result = Preparation.model_json_schema()
        case "coverage":
            from tum_mcp.course.ledger.coverage import CoverageLedger

            result = CoverageLedger.model_json_schema()
        case "review":
            from tum_mcp.course.review.ledger import ItemRecord

            result = ItemRecord.model_json_schema()
        case "audio-manifest":
            from tum_mcp.course.media.audio import AudioManifest

            result = AudioManifest.model_json_schema()
        case "audio-plan":
            from tum_mcp.course.media.audio import AudioPlan

            result = AudioPlan.model_json_schema()
        case "media-review":
            from pydantic import TypeAdapter

            from tum_mcp.course.review.models import MediaReview

            result = TypeAdapter(list[MediaReview]).json_schema()
        case "plan":
            from tum_mcp.course.checks.plans import Plan

            result = Plan.model_json_schema()
        case "digest":
            from tum_mcp.course.sources.digests import SourceDigest

            result = SourceDigest.model_json_schema()
        case "schedule":
            from tum_mcp.course.project.schedule import Schedule

            result = Schedule.model_json_schema()
        case "lectures":
            from tum_mcp.course.lecture.content import LectureContent
            from tum_mcp.extensions import require_lecture

            require_lecture()
            result = LectureContent.model_json_schema()
        case _:
            from difflib import get_close_matches

            kinds = (
                "audio-manifest",
                "audio-plan",
                "batch",
                "content",
                "coverage",
                "digest",
                "exam",
                "exercises",
                "lecture-selection",
                "lecture-selection-work",
                "lectures",
                "media-review",
                "plan",
                "preparation",
                "review",
                "schedule",
                "snapshot",
                "terms",
            )
            matches = get_close_matches(kind, kinds, n=1)
            hint = (
                f"Use `tum-mcp study schema {matches[0]}`."
                if matches
                else f"Available kinds: {', '.join(kinds)}."
            )
            raise CampusError(Code.ACTION_REQUIRED, f"Unknown schema kind {kind}. {hint}")
    if definition is not None:
        definitions = result.get("$defs", {})
        if definition not in definitions:
            raise CampusError(
                Code.ACTION_REQUIRED,
                f"Unknown definition {definition}; choose from {', '.join(sorted(definitions))}.",
            )
        result = definitions[definition]
    elif kind in {"content", "exercises", "exam", "lectures"}:
        from tum_mcp.course.content.store import LAYOUTS, index_name

        workspace = "study" if kind == "content" else kind
        layout = LAYOUTS[workspace]
        paths = (
            "sets[].exercises lists keys stored in app/exercises/SET/KEY.json."
            if workspace == "exercises"
            else " ".join(
                f"{field} lists keys stored in app/{layout.folder}/{field}/KEY.json."
                for field in layout.collections
            )
        )
        result["$comment"] = (
            f"Assembled workspace schema. On disk the index is {index_name(workspace)}. "
            + paths
            + " Keep shared metadata in the index, and each item object in its own file."
        )
        if not full:
            # The whole document is 80-210k characters; agents read one definition at a time.
            definitions = result.pop("$defs", {})
            result["$comment"] += (
                f" Read a definition with tum-mcp study schema {kind} --definition NAME, "
                "or everything with --all."
            )
            result["definitions"] = {
                name: (body.get("description") or body.get("title") or name).split("\n")[0][:160]
                for name, body in sorted(definitions.items())
            }
    typer.echo(json.dumps(result, indent=2))


@app.command(rich_help_panel="Check")
def visuals(
    project: Path,
    lecture: Annotated[
        list[str] | None, typer.Option(help="Check this lecture; repeatable.")
    ] = None,
    unit: Annotated[list[str] | None, typer.Option(help="Only this unit; repeatable.")] = None,
    exercise: Annotated[
        list[str] | None, typer.Option(help="Only this exercise, as SET/KEY; repeatable.")
    ] = None,
    exam: Annotated[bool, typer.Option("--exam", help="Only the Exam visuals.")] = False,
    gallery: Annotated[
        bool, typer.Option("--gallery", help="Draw review-course's calibration gallery instead.")
    ] = False,
    phone: Annotated[
        bool,
        typer.Option(
            "--phone", help="Also check phone and narrow widths (desktop only by default)."
        ),
    ] = False,
    interact: Annotated[
        bool,
        typer.Option("--interact", help="Check learner controls and formula layout instead."),
    ] = False,
    full: Annotated[bool, typer.Option("--json", help="Print the whole result.")] = False,
) -> None:
    """Measure every drawn visual at desktop width (phone on request) and draw contact sheets."""
    from tum_mcp.course.app.visuals import check_interactions, check_visuals

    if lecture and gallery:
        raise typer.BadParameter("--lecture cannot be combined with --gallery.")
    if interact:
        emit(
            project.expanduser().resolve(),
            "interact",
            check_interactions(
                project,
                tuple(unit or ()),
                tuple(exercise or ()),
                exam=exam,
                phone=phone,
                lectures=tuple(lecture or ()),
            ),
            full=full,
        )
        return
    result = check_visuals(
        project,
        tuple(unit or ()),
        tuple(exercise or ()),
        exam=exam,
        gallery=gallery,
        phone=phone,
        lectures=tuple(lecture or ()),
    )
    summary = summarize(result)
    # Every drawing that still scrolls at desktop width is shown: a note cut off after three
    # entries is a wide tree the author never sees.
    if isinstance(summary, dict) and result.get("notes"):
        summary["notes"] = result["notes"]
    emit(project.expanduser().resolve(), "visuals", result, full=full, summary={"summary": summary})


@app.command(rich_help_panel="Check")
def verify(
    project: Path,
    item: Annotated[str | None, typer.Option(help="Only this item, such as study/dfs.")] = None,
    full: Annotated[bool, typer.Option("--json", help="Print the whole result.")] = False,
) -> None:
    """Run the answer keys in .tum-mcp/checks/ and compare them with the content."""
    from tum_mcp.course.review import loop

    root = project.expanduser().resolve()
    results = loop.load(
        root,
        answer_item=item,
        include_flags=False,
        include_media=False,
        include_course_map=(item == "course"),
    ).answer_keys
    checked = [r["compared"] for r in results if isinstance(r.get("compared"), int)]
    passed = all(r["passed"] for r in results)
    status = (
        ("passed" if passed else "failed")
        if any(checked)
        else ("failed" if any(r["status"] == "failed" for r in results) else "no_checks")
    )
    emit(
        root,
        "verify",
        {
            "passed": passed,
            "items": results,
            "status": status,
            "checked_items": sum(bool(count) for count in checked),
            "comparisons": sum(checked),
        },
        full=full,
    )


@app.command(rich_help_panel="Check")
def lint(
    project: Path,
    item: Annotated[
        str | None,
        typer.Option(help="The item just written, such as study/dfs; every item when omitted."),
    ] = None,
    full: Annotated[bool, typer.Option("--json", help="Print the whole result.")] = False,
) -> None:
    """Check items in seconds: schema, report flags, plan links and answer keys."""
    from tum_mcp.course.review import loop
    from tum_mcp.course.review.items import resolve_item

    root = project.expanduser().resolve()
    context = loop.load(
        root,
        answer_item=item,
        focus_lint=True,
        include_media=False,
        include_course_map=(item == "course"),
    )
    ledger = context.get_ledger()
    outcomes = (
        {outcome.key for source in ledger.sources for outcome in source.outcomes}
        if ledger
        else None
    )
    read_coverage = context.coverage_reader()
    if item is None:
        results = {
            key: lint_item(root, context, key, outcomes, read_coverage=read_coverage)
            for key in sorted(context.items)
            if key != "course"
        }
        result = {"passed": all(r["passed"] for r in results.values()), "items": results}
    else:
        result = lint_item(
            root,
            context,
            resolve_item(context.items, item),
            outcomes,
            read_coverage=read_coverage,
        )
    emit(root, "lint", result, full=full)


def lint_item(
    root: Path,
    context,
    item: str,
    outcomes: set[str] | None,
    *,
    read_coverage=None,
) -> dict:
    from tum_mcp.course.checks.plans import (
        CoverageReader,
        NeedTargets,
        Plan,
        gate_status,
        gated,
        need_problems,
        plan_problems,
        read_plan,
    )
    from tum_mcp.course.review.models import COURSE_WIDE_FLAGS, INVARIANT_FLAGS

    flags = context.flags_by_item.get(item, [])
    get_plan = getattr(context, "plan", None)
    plan: Plan | None = get_plan(item) if callable(get_plan) else read_plan(root, item)
    reader: CoverageReader | None = read_coverage
    if reader is None:
        get_reader = getattr(context, "coverage_reader", None)
        if callable(get_reader):
            reader = get_reader()
    if plan is not None:
        if gated(item):
            status = gate_status(plan, root, coverage_reader_for_command=reader)
            needs: list[str] | tuple[str, ...] = ()
        else:
            status = "part map"
            if any(part.needs for part in plan.parts):
                get_targets = getattr(context, "need_targets", None)
                targets: NeedTargets | None = get_targets() if callable(get_targets) else None
                needs = need_problems(root, plan, context.items[item].value, targets=targets)
            else:
                needs = ()
        plan_state = {
            # An exercise's part map is checked by code alone.
            "status": status,
            "problems": [
                *plan_problems(plan, context.items[item].value, outcomes),
                *needs,
            ],
        }
    else:
        plan_state = {"status": "missing", "problems": []}
    answers = [entry for entry in context.answer_keys if entry["item"] == item]
    blocking = [
        flag
        for flag in flags
        if flag["flag"] in INVARIANT_FLAGS and flag["flag"] not in COURSE_WIDE_FLAGS
    ]
    return {
        "item": item,
        "passed": not blocking
        and not plan_state["problems"]
        and all(entry["passed"] for entry in answers),
        "flags": [flag for flag in flags if flag["flag"] != "answer_key"],
        "plan": plan_state,
        "answer_key": answers[0] if answers else None,
    }


@app.command(rich_help_panel="Sources")
def digests(
    project: Path,
    full: Annotated[bool, typer.Option("--json", help="Print the whole result.")] = False,
) -> None:
    """Each current source's digest: missing, stale or current."""
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.sources.digests import digest_status

    root = project.expanduser().resolve()
    rows = digest_status(root, load_state(root))
    emit(root, "digests", {"sources": rows}, full=full)


@app.command(rich_help_panel="Setup")
def schedule(
    project: Path,
    today: Annotated[str | None, typer.Option(help="The date to resolve, YYYY-MM-DD.")] = None,
) -> None:
    """This week's sessions, the sources taught so far and the next session."""
    import datetime

    from tum_mcp.course.project.schedule import read_schedule, week_of
    from tum_mcp.course.project.store import load_state

    root = project.expanduser().resolve()
    found = read_schedule(root, load_state(root))
    if found is None:
        raise CampusError(
            Code.ACTION_REQUIRED, "No schedule yet: sync-course records the session dates."
        )
    day = datetime.date.fromisoformat(today) if today else datetime.date.today()
    typer.echo(json.dumps(week_of(found, day), indent=2, ensure_ascii=False))


@app.command(rich_help_panel="Author")
def serve(project: Path, port: Annotated[int, typer.Option(min=0, max=65535)] = 8765) -> None:
    """Preview the prepared app and local comments without external hosting or logs."""
    from tum_mcp.course.app.preview_launch import serve as preview

    preview(project, port)


@app.command(rich_help_panel="Setup")
def demo(
    project: Path,
    lectures: Annotated[
        bool,
        typer.Option("--lectures", help="Include the optional synthetic Lecture preview."),
    ] = False,
    videos: Annotated[
        bool,
        typer.Option("--videos", help="Include a synthetic Video Notes preview clip."),
    ] = False,
) -> None:
    """Create a minimal component-template preview, not a teaching example."""
    from tum_mcp.course.app.build import build as build_site
    from tum_mcp.course.project.store import Write, apply, private_name, private_path, read_bytes
    from tum_mcp.course.project.sync import read_snapshot, sync

    if lectures:
        from tum_mcp.extensions import require_lecture

        require_lecture()
    if videos:
        from tum_mcp.extension_selection import require_video_notes

        require_video_notes()
    root = project.expanduser().resolve()
    example = Path(str(files("tum_mcp") / "bundled/course_app/example"))
    writes = []
    for workspace, name in (
        ("study", "content.json"),
        ("exercises", "exercises.json"),
        ("exam", "exam.json"),
        *((("lectures", "lectures.json"),) if lectures else ()),
    ):
        document = json.loads((example / name).read_bytes())
        if present(root, workspace) and read_document(root, workspace) != document:
            raise CampusError(Code.WORKSPACE_CONFLICT, "Existing edited content was preserved.")
        writes.extend(document_writes(root, workspace, document))
    desired = (example / "coverage.json").read_bytes()
    before = read_bytes(private_path(root, "coverage.json"))
    if before is not None and before != desired:
        raise CampusError(Code.WORKSPACE_CONFLICT, "Existing edited coverage was preserved.")
    writes.append(Write(private_name(root, "coverage.json"), before, desired))
    if lectures:
        from tum_mcp.course.lecture.content import LectureContent

        notes = LectureContent.model_validate_json((example / "lectures.json").read_bytes())
        assets = {image.asset for lecture in notes.lectures for image in lecture.images}
        for asset in sorted(assets):
            desired = (example / asset).read_bytes()
            before = read_bytes(private_path(root, asset))
            if before is not None and before != desired:
                raise CampusError(Code.WORKSPACE_CONFLICT, "Edited demo thumbnail was preserved.")
            writes.append(Write(private_name(root, asset), before, desired))
    snapshot = example / "snapshot.json"
    sync(root, snapshot, course_input=read_snapshot(snapshot).course.title)
    apply(root, tuple(writes))
    typer.echo(json.dumps(asdict(build_site(root)), indent=2))
    if videos:
        from tum_mcp.course.media.video_project import install_demo

        install_demo(root, example / "videos")
    typer.echo(
        "Component template only; not necessarily a good teaching example. "
        "Run tum-mcp study to open it."
    )
