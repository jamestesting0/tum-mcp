"""Course-local Audio Notes: sources, category scripts, narration chunks and publication."""

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from filelock import FileLock, Timeout
from pydantic import Field, model_validator

from tum_mcp.course.content.exam import ExamContent
from tum_mcp.course.content.exercises import ExerciseContent
from tum_mcp.course.content.study import StudyContent
from tum_mcp.course.media.audio import (
    AudioChapter,
    AudioChapters,
    AudioCoverage,
    AudioFile,
    AudioManifest,
    AudioPlan,
    AudioReceipt,
    AudioTool,
    AudioUnit,
    AudioValidation,
    ChunkInput,
    MediaFile,
    PlannedAudio,
    SourceKind,
    TeachingReviewFile,
    category_hash,
    exam_hash,
)
from tum_mcp.course.media.sources import (
    Item,
    find,
    missing,
    part_fingerprint,
    parts,
    teaching_hash,
)
from tum_mcp.course.media.speech import spoken, unwritten
from tum_mcp.course.media.video_content import (
    Locator,
    Sentence,
    Short,
    Stem,
    VoiceFile,
    VoiceProfile,
    canonical,
    chunk_name,
    semantic_hash,
    sha256,
    voice_tag,
)
from tum_mcp.course.media.video_project import AUDIO_EXTENSIONS, _hash_file, _read, _write_json
from tum_mcp.course.project.models import Key
from tum_mcp.course.project.store import confined
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write
from tum_mcp.settings import Frozen

LEAD_IN = 0.4
SENTENCE_GAP = 0.35
CHAPTER_GAP = 1.1
TAIL = 0.8
WORDS_PER_SECOND = 2.5
TARGET_LUFS = -16.0
CEILING_DBTP = -1.5


def audio(root: Path, relative: str = "") -> Path:
    return confined(root, f"audio/{relative}" if relative else "audio")


class SourceRef(Frozen):
    """One item the track presents: a Study unit, an exercise (with its `set`), an Exam
    pattern or a cheatsheet concept."""

    kind: SourceKind = "unit"
    set: Key | None = None
    unit: Key

    @property
    def target(self) -> str:
        return AudioUnit(
            kind=self.kind, set=self.set, unit=self.unit, semantic_sha256="0" * 64
        ).target


class Cover(Frozen):
    """A part of a source item that this chapter says aloud, addressed and fingerprinted as
    `audio-notes sources` prints it."""

    kind: SourceKind = "unit"
    set: Key | None = None
    unit: Key
    locator: Locator
    # study_required is the older way to leave a part to the page; use left_to_page.
    mode: Literal["spoken", "study_required"] = "spoken"
    reason: Annotated[str, Field(min_length=1, max_length=600)] | None = None


class LeftToPage(Frozen):
    """A required part the track does not say aloud, with why the page serves it better: a
    long table, dense algebra or a diagram that needs the eye. Length alone is no reason."""

    kind: SourceKind = "unit"
    set: Key | None = None
    unit: Key
    locator: Locator
    reason: Annotated[str, Field(min_length=10, max_length=300)]

    @property
    def target(self) -> str:
        return SourceRef(kind=self.kind, set=self.set, unit=self.unit).target


class ScriptChapter(Frozen):
    """One chapter of a track: it opens by naming its subject, so a listener who skips to it
    knows what 'it' is, says each covered part in words a voice can read, and leaves dense
    working (long algebra, a table, a diagram) to the page."""

    key: Key
    title: Short
    covers: tuple[Cover, ...] = Field(min_length=1, max_length=200)
    sentences: tuple[Sentence, ...] = Field(min_length=1, max_length=300)


class CategoryScript(Frozen):
    """One published track: its sources, voice profile and chapters of spoken sentences.
    Every required part of each source is said in a chapter's `covers` or listed in
    `left_to_page`; `audio-notes outline` writes a draft that holds this by construction."""

    schema_version: Literal[1] = 1
    key: Key
    stem: Stem
    title: Short
    voice: Key
    units: tuple[SourceRef, ...] = Field(min_length=1, max_length=300)
    chapters: tuple[ScriptChapter, ...] = Field(min_length=1, max_length=120)
    left_to_page: tuple[LeftToPage, ...] = Field(default=(), max_length=500)

    @model_validator(mode="after")
    def consistent(self) -> "CategoryScript":
        keys = [chapter.key for chapter in self.chapters]
        if len(keys) != len(set(keys)):
            raise ValueError("Chapter keys must be unique.")
        targets = [unit.target for unit in self.units]
        if len(targets) != len(set(targets)):
            raise ValueError("Category units must be unique.")
        for chapter in self.chapters:
            for cover in chapter.covers:
                AudioCoverage(**cover.model_dump(), section=chapter.key, chapter=chapter.key)
                if SourceRef(kind=cover.kind, set=cover.set, unit=cover.unit).target not in targets:
                    raise ValueError(
                        f"Chapter {chapter.key} covers a unit the category does not list."
                    )
        for left in self.left_to_page:
            AudioCoverage(
                **left.model_dump(exclude={"reason"}),
                section="page",
                chapter="page",
                mode="study_required",
                reason=left.reason,
            )
            if left.target not in targets:
                raise ValueError("left_to_page names a unit the category does not list.")
        return self


def _documents(
    root: Path,
) -> tuple[StudyContent | None, ExamContent | None, ExerciseContent | None]:
    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.content.exam_data import read_exam
    from tum_mcp.course.content.exercise_data import read_exercises
    from tum_mcp.course.content.store import present

    study = read_content(root) if present(root, "study") else None
    return study, read_exam(root), read_exercises(root)


def sources(root: Path) -> dict:
    from tum_mcp.course.media.video_project import _unit_locators

    study, exam, exercises = _documents(root)
    result: dict = {"study": [], "exercises": [], "exam": {"concepts": [], "patterns": []}}
    for unit in study.units if study else ():
        info = _unit_locators(unit)
        result["study"].append(
            {
                "unit": unit.key,
                "title": unit.title,
                "required": [
                    item["ref"]
                    for item in info["locators"]
                    if item["kind"] in {"block", "objective"}
                ],
                "locators": info["locators"],
            }
        )
    for group in exercises.sets if exercises else ():
        for exercise in group.exercises:
            result["exercises"].append(
                {
                    "set": group.key,
                    "unit": exercise.key,
                    "title": exercise.title,
                    "required": parts(exercise),
                }
            )
    for concept in exam.concepts if exam else ():
        result["exam"]["concepts"].append(
            {
                "unit": concept.key,
                "title": concept.title,
                "topic": concept.topic,
                "locator": {
                    "kind": "concept",
                    "ref": concept.key,
                    "fingerprint": exam_hash(concept),
                },
            }
        )
    for pattern in exam.patterns if exam else ():
        result["exam"]["patterns"].append(
            {
                "unit": pattern.key,
                "title": pattern.title,
                "topic": pattern.topic,
                "steps": len(pattern.workflow),
                "required": parts(pattern),
            }
        )
    return result


def load_script(root: Path, stem: str) -> CategoryScript:
    script = _read(audio(root, f"categories/{stem}.json"), CategoryScript, limit=2 * 1024**2)
    if script is None:
        raise CampusError(Code.ACTION_REQUIRED, f"Write audio/categories/{stem}.json first.")
    if script.stem != stem:
        raise CampusError(Code.WORKSPACE_CONFLICT, f"Category stem must be '{stem}'.")
    return script


def _resolve_items(
    documents: tuple[StudyContent | None, ExamContent | None, ExerciseContent | None],
    script: CategoryScript,
) -> dict[str, Item | None]:
    study, exam, exercises = documents
    return {
        unit.target: find(study, exercises, exam, unit.kind, unit.unit, unit.set)
        for unit in script.units
    }


def _items(root: Path, script: CategoryScript) -> dict[str, Item | None]:
    return _resolve_items(_documents(root), script)


def _check_script(script: CategoryScript, items: dict[str, Item | None]) -> dict:
    errors: list[str] = [f"source.missing: {key}" for key, item in items.items() if item is None]
    errors += unwritten(script.model_dump(mode="json"))
    warnings: list[str] = []
    said: dict[str, set[tuple[str, str]]] = {key: set() for key in items}
    left: dict[str, set[tuple[str, str]]] = {key: set() for key in items}

    def mark(where: str, entry: Cover | LeftToPage, into: dict[str, set[tuple[str, str]]]):
        key = SourceRef(kind=entry.kind, set=entry.set, unit=entry.unit).target
        if (item := items.get(key)) is None:
            return
        locator = entry.locator
        if part_fingerprint(item, locator.kind, locator.ref) != locator.fingerprint:
            errors.append(
                f"cover.changed {where}: {entry.unit}/{locator.ref}; copy the current "
                "fingerprint from sources after re-reading it"
            )
        into[key].add((locator.kind, locator.ref))

    for chapter in script.chapters:
        for cover in chapter.covers:
            mark(chapter.key, cover, left if cover.mode == "study_required" else said)
        found, notes = spoken(chapter.key, chapter.sentences, opens=True)
        errors += found
        warnings += notes
    for entry in script.left_to_page:
        mark("left_to_page", entry, left)
    for key, item in items.items():
        if item is not None and (gaps := missing(item, said[key], left[key])):
            errors.append(f"coverage.missing {key}: " + ", ".join(gaps))
    words = sum(len(s.split()) for chapter in script.chapters for s in chapter.sentences)
    return {
        "category": script.key,
        "stem": script.stem,
        "errors": errors,
        "warnings": warnings,
        "words": words,
        "estimated_minutes": round(words / WORDS_PER_SECOND / 60, 1),
    }


def check(root: Path, stem: str) -> dict:
    script = load_script(root, stem)
    return _check_script(script, _items(root, script))


def _voice(root: Path, key: str):
    voice = _read(audio(root, "voice.json"), VoiceFile) or VoiceFile()
    if key not in voice.profiles:
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"Add voice profile '{key}' to audio/voice.json (tum-mcp audio-notes schema voice).",
        )
    return voice.profiles[key]


def _chunks(
    root: Path, script: CategoryScript, *, profile: VoiceProfile | None = None
) -> list[dict]:
    tag = voice_tag(script.voice, profile if profile is not None else _voice(root, script.voice))
    folder = audio(root, f".build/{script.stem}/chunks")
    items = []
    for chapter in script.chapters:
        for index, text in enumerate(chapter.sentences, 1):
            name = chunk_name(chapter.key, index, text, tag)
            found = next(
                (
                    folder / f"{name}.{ext}"
                    for ext in AUDIO_EXTENSIONS
                    if (folder / f"{name}.{ext}").is_file()
                ),
                None,
            )
            items.append(
                {
                    "chapter": chapter.key,
                    "sentence": index,
                    "text": text,
                    "name": name,
                    "file": f"audio/.build/{script.stem}/chunks/{name}.wav",
                    "present": found is not None,
                    "path": found,
                }
            )
    return items


def narration(root: Path, stem: str) -> list[dict]:
    return [
        {key: value for key, value in item.items() if key not in {"name", "path"}}
        for item in _chunks(root, load_script(root, stem))
    ]


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(audio(root)).as_posix()


def _file(root: Path, path: Path) -> AudioFile:
    return AudioFile(path=_relative(root, path), sha256=_hash_file(path), size=path.stat().st_size)


def _evidence(root: Path, path: Path, value: dict) -> MediaFile:
    import json

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_write(path, (json.dumps(value, indent=2) + "\n").encode())
    return MediaFile(path=_relative(root, path), sha256=_hash_file(path))


def publish(root: Path, stem: str, teaching_review: Path) -> dict:
    script = load_script(root, stem)
    documents = _documents(root)
    items = _resolve_items(documents, script)
    report = _check_script(script, items)
    if report["errors"]:
        raise CampusError(
            Code.ACTION_REQUIRED, "Fix the category first: " + "; ".join(report["errors"][:8])
        )
    if teaching_review.is_symlink() or not teaching_review.is_file():
        raise CampusError(Code.ACTION_REQUIRED, "Pass the teaching review file you recorded.")
    profile = _voice(root, script.voice)
    chunks = _chunks(root, script, profile=profile)
    absent = [item["file"] for item in chunks if not item["present"]]
    if absent:
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"{len(absent)} narration file(s) are missing; run narration, first: {absent[0]}",
        )
    folder = audio(root, ".build")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        lock = FileLock(str(folder / "audio.lock"), timeout=5)
        lock.acquire()
    except Timeout:
        raise CampusError(
            Code.WORKSPACE_CONFLICT, "Another Audio Notes command is running for this course."
        ) from None
    try:
        return _publish(
            root,
            script,
            profile,
            chunks,
            teaching_review,
            items=items,
            study=documents[0],
            warnings=report["warnings"],
        )
    finally:
        lock.release()


def _publish(
    root: Path,
    script: CategoryScript,
    profile: VoiceProfile,
    chunks: list[dict],
    teaching_review: Path,
    *,
    items: dict[str, Item | None] | None = None,
    study: StudyContent | None = None,
    warnings: list[str] | None = None,
) -> dict:
    from tum_mcp.course.media import video_runtime
    from tum_mcp.course.media.video_runtime import render_profile
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.review.media_projection import guidance_hash

    if items is None:
        documents = _documents(root)
        items = _resolve_items(documents, script)
        study = documents[0]
    build = audio(root, f".build/{script.stem}")
    executable = video_runtime.verified_executable()
    measured_result = video_runtime.call_worker(
        {"action": "measure", "files": [str(item["path"]) for item in chunks]},
        executable=executable,
    )
    if measured_result.get("ok") is False:
        raise CampusError(
            Code.INVALID_RESPONSE,
            f"Measuring audio failed: {measured_result.get('error', measured_result)}",
        )
    measured = measured_result["durations"]
    chunks_by_chapter: dict[str, list[dict]] = {}
    for chunk in chunks:
        chunks_by_chapter.setdefault(chunk["chapter"], []).append(chunk)
    plan: list[dict] = []
    timeline: list[dict] = []
    marks: list[dict] = []
    cursor = LEAD_IN
    for chapter in script.chapters:
        start = 0.0 if not marks else max(0.0, cursor - 0.25)
        if marks:
            marks[-1]["end"] = start
        marks.append({"key": chapter.key, "title": chapter.title, "start": start})
        for item in chunks_by_chapter.get(chapter.key, ()):
            length = float(measured[str(item["path"])])
            plan.append(
                {
                    "file": str(item["path"]),
                    "start": round(cursor, 4),
                    "end": round(cursor + length, 4),
                }
            )
            timeline.append(
                {
                    "chapter": chapter.key,
                    "sentence": item["sentence"],
                    "text": item["text"],
                    "start": round(cursor, 4),
                    "end": round(cursor + length, 4),
                }
            )
            cursor += length + SENTENCE_GAP
        cursor += CHAPTER_GAP - SENTENCE_GAP
    total = round(cursor - CHAPTER_GAP + TAIL, 4)
    marks[-1]["end"] = total
    course = load_state(root).course
    output = build / "track.m4a"
    result = video_runtime.call_worker(
        {
            "action": "track",
            "audio": plan,
            "total": total,
            "output": str(output),
            "chapters": [
                {"title": m["title"], "start": m["start"], "end": m["end"]} for m in marks
            ],
            "tags": {
                "title": script.title,
                "album": course.title,
                "artist": f"Synthetic narration ({profile.provider} {profile.voice})",
                "comment": "Generated by tum-mcp Audio Notes from the course app.",
            },
        },
        executable=executable,
        timeout=1800,
    )
    if result.get("ok") is False:
        raise CampusError(
            Code.CAPABILITY_UNSUPPORTED,
            f"Assembling the track failed: {result.get('error', result)}",
        )
    probe = result["probe"]
    problems = []
    if probe["audio_codec"] != "aac" or "m4a" not in probe["container"].split(","):
        problems.append("the track is not AAC in M4A")
    if not probe["decoded_samples"]:
        problems.append("the track does not decode")
    if abs(probe["audio_duration"] - total) > 0.15:
        problems.append(f"duration {probe['audio_duration']} s differs from the planned {total} s")
    if probe["loudness_lufs"] is None or abs(probe["loudness_lufs"] - TARGET_LUFS) > 1:
        problems.append(f"loudness {probe['loudness_lufs']} LUFS is not near {TARGET_LUFS}")
    if probe["true_peak_dbtp"] > CEILING_DBTP:
        problems.append(f"true peak {probe['true_peak_dbtp']} dBTP is above {CEILING_DBTP}")
    if len(probe["chapters"]) != len(marks):
        problems.append("embedded chapters do not match the script")
    if problems:
        raise CampusError(
            Code.CAPABILITY_UNSUPPORTED, "The assembled track failed: " + "; ".join(problems)
        )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    targets = {
        "track": audio(root, f"tracks/{script.stem}.m4a"),
        "script": audio(root, f"scripts/{script.stem}.txt"),
        "chapters": audio(root, f"chapters/{script.stem}.json"),
    }
    for path in targets.values():
        if path.exists():
            kept = audio(root, f"archive/{script.stem}-{stamp}/{path.name}")
            kept.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.move(path, kept)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copyfile(output, targets["track"])
    text = [script.title, ""]
    for chapter in script.chapters:
        text += [chapter.title, *chapter.sentences, ""]
    private_write(targets["script"], "\n".join(text).encode())
    chapters = AudioChapters(
        tuple(
            AudioChapter(key=m["key"], title=m["title"], start=m["start"], end=m["end"])
            for m in marks
        )
    )
    private_write(targets["chapters"], chapters.model_dump_json(indent=2).encode() + b"\n")
    evidence = {
        "probe": {
            key: probe[key]
            for key in ("container", "audio_codec", "sample_rate", "channels", "tags")
        },
        "decode": {
            "decoded_samples": probe["decoded_samples"],
            "duration": probe["audio_duration"],
        },
        "loudness": {
            "loudness_lufs": probe["loudness_lufs"],
            "true_peak_dbtp": probe["true_peak_dbtp"],
        },
    }
    files = {
        name: _evidence(root, build / f"{name}.json", value) for name, value in evidence.items()
    }
    _evidence(root, build / "timeline.json", {"total": total, "sentences": timeline})
    track = _file(root, targets["track"])
    validation = AudioValidation(
        artifact_sha256=track.sha256,
        tool=AudioTool(name="tum-mcp media runtime", version=render_profile()),
        duration=probe["audio_duration"],
        codec=probe["audio_codec"],
        container=probe["container"],
        sample_rate=probe["sample_rate"],
        channels=probe["channels"],
        decoded=True,
        loudness_lufs=probe["loudness_lufs"],
        true_peak_dbtp=probe["true_peak_dbtp"],
        probe=files["probe"],
        decode=files["decode"],
        loudness=files["loudness"],
    )
    validation_path = build / "validation.json"
    _write_json(validation_path, validation)
    review_path = build / "teaching-review.md"
    if teaching_review.resolve() != review_path.resolve():
        shutil.copyfile(teaching_review, review_path)
    units = tuple(
        AudioUnit(kind=unit.kind, set=unit.set, unit=unit.unit, semantic_sha256=teaching_hash(item))
        for unit in script.units
        if (item := items[unit.target]) is not None
    )
    references = {
        (version.key, version.sha256): version
        for item in items.values()
        if item is not None
        for version in item.sources
    }
    # A part left to the page belongs to no chapter of the track.
    coverage = tuple(
        AudioCoverage(**cover.model_dump(), section=chapter.key, chapter=chapter.key)
        for chapter in script.chapters
        for cover in chapter.covers
    ) + tuple(
        AudioCoverage(**left.model_dump(), section="page", chapter="page", mode="study_required")
        for left in script.left_to_page
    )
    base = {
        "key": script.key,
        "stem": script.stem,
        "title": script.title,
        "units": units,
        "category_sha256": category_hash(script.title, units),
        "coverage": coverage,
    }
    receipt = AudioReceipt(
        **base,
        source_references=tuple(references[key] for key in sorted(references)),
        script=_file(root, targets["script"]),
        track=track,
        chapters=_file(root, targets["chapters"]),
        voice=profile,
        chunk_inputs=tuple(
            ChunkInput(key=item["name"], sha256=_hash_file(item["path"])) for item in chunks
        ),
        duration=probe["audio_duration"],
        teaching_review=TeachingReviewFile(
            path=_relative(root, review_path),
            sha256=_hash_file(review_path),
            guidance_sha256=guidance_hash("audio"),
        ),
        validation=MediaFile(
            path=_relative(root, validation_path), sha256=_hash_file(validation_path)
        ),
    )
    manifest = _read(audio(root, "manifest.json"), AudioManifest) or AudioManifest(
        course_key=course.key
    )
    manifest = manifest.model_copy(
        update={"categories": {**manifest.categories, script.key: receipt}}
    )
    plan_record = _read(audio(root, "plan.json"), AudioPlan)
    content_sha = (
        plan_record.content_sha256
        if plan_record
        else sha256(canonical([semantic_hash(u) for u in study.units] if study else []))
    )
    planned = PlannedAudio(**base, pending="none", voice=profile)
    order = plan_record.category_order if plan_record else ()
    plan_record = AudioPlan(
        course_key=course.key,
        content_sha256=content_sha,
        category_order=order if script.key in order else (*order, script.key),
        categories={**(plan_record.categories if plan_record else {}), script.key: planned},
    )
    _write_json(audio(root, "plan.json"), plan_record)
    _write_json(audio(root, "manifest.json"), manifest)
    playlist = ["#EXTM3U"] + [
        f"tracks/{manifest.categories[key].stem}.m4a"
        for key in plan_record.category_order
        if key in manifest.categories
    ]
    private_write(audio(root, "playlist.m3u"), ("\n".join(playlist) + "\n").encode())
    return {
        "category": script.key,
        "track": f"audio/{track.path}",
        "duration": receipt.duration,
        "chapters": [{"title": m["title"], "start": m["start"]} for m in marks],
        "loudness_lufs": probe["loudness_lufs"],
        "true_peak_dbtp": probe["true_peak_dbtp"],
        "warnings": (
            warnings if warnings is not None else _check_script(script, items)["warnings"]
        ),
        "listening": f"run tum-mcp audio-notes listen PROJECT {script.stem}",
    }
