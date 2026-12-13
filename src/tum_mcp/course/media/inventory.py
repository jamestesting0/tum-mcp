"""Read-only inventory of published media, desired work and exact review identities."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import JsonValue

from tum_mcp.course.content.exam import ExamContent
from tum_mcp.course.content.exercise_data import read_exercises
from tum_mcp.course.content.exercises import ExerciseContent
from tum_mcp.course.content.study import StudyContent
from tum_mcp.course.media.audio import (
    AudioChapters,
    AudioManifest,
    AudioPlan,
    AudioReceipt,
    AudioUnit,
    AudioValidation,
    category_hash,
)
from tum_mcp.course.media.sources import Item, find, part_fingerprint, teaching_hash
from tum_mcp.course.media.video_content import (
    ExerciseReceipt,
    Manifest,
    PatternReceipt,
    Receipt,
    VideoPlan,
    VoiceProfile,
    canonical,
    sha256,
    source_key,
)
from tum_mcp.course.media.video_project import (
    _asset_digest,
    _hash_file,
    _read,
    load_style,
    load_voice,
)
from tum_mcp.course.media.video_sources import VideoSources, read_sources
from tum_mcp.course.media.video_style import staged_bytes
from tum_mcp.course.project.models import StudyState
from tum_mcp.course.project.store import confined
from tum_mcp.course.review.media_projection import (
    MEDIA_RUBRIC_VERSION,
    file_hash,
    guidance_hash,
    source_problems,
)
from tum_mcp.errors import CampusError, Code


@dataclass(frozen=True, slots=True)
class MediaItem:
    item: str
    modality: Literal["audio", "video"]
    profile: Literal["audio", "concept", "exercise", "pattern"]
    title: str
    duration: float
    artifact_sha256: str
    projection: dict[str, JsonValue]
    structure: dict[str, JsonValue]
    stale: tuple[str, ...] = ()
    technical: tuple[str, ...] = ()
    visuals: tuple[str, ...] = ()
    locations: tuple[tuple[str, str], ...] = ()
    guidance_sha256: str = ""
    publication_sha256: str | None = None

    @property
    def revision(self) -> str:
        return sha256(canonical(self.projection))[:16]


@dataclass(slots=True)
class MediaInventory:
    items: list[MediaItem] = field(default_factory=list)
    pending: list[dict[str, JsonValue]] = field(default_factory=list)
    invalid: list[dict[str, JsonValue]] = field(default_factory=list)
    structure: list[dict[str, JsonValue]] = field(default_factory=list)
    known: set[str] = field(default_factory=set)
    unreadable: set[str] = field(default_factory=set)
    planned_stems: dict[str, str] = field(default_factory=dict)
    published_stems: dict[str, str] = field(default_factory=dict)

    def requested(self, ref: str) -> MediaItem | str:
        """Resolve a requested stem and retain the inventory's reason for blocking it."""
        folder = "audio" if ref.startswith("audio/") else "videos"
        for entry in self.invalid:
            if entry.get("path") in {f"{folder}/plan.json", f"{folder}/manifest.json"}:
                return str(entry["note"])
        key = self.planned_stems.get(ref)
        if key is None:
            if ref in self.published_stems:
                return "published stem is no longer selected in the current plan."
            return "requested stem is not published in the current plan."
        if key == self.published_stems.get(ref):
            for entry in self.invalid:
                if entry.get("item") == key:
                    return str(entry["note"])
            item = next((item for item in self.items if item.item == key), None)
            if item is not None and (item.stale or item.technical):
                return ", ".join((*item.stale, *item.technical))
        else:
            item = None
        for entry in self.pending:
            if entry["item"] == key:
                reason = entry["reason"]
                if reason == "new":
                    return "requested stem is not published yet."
                source = f" ({entry['source']})" if "source" in entry else ""
                return f"current plan {reason}{source}."
        if item is None:
            return "requested stem has no matching published receipt."
        return item


def _bound(record: AudioManifest | AudioPlan | Manifest | VideoPlan, state: StudyState) -> None:
    if record.course_key != state.course.key:
        raise CampusError(Code.SCOPE_DENIED, "Media records belong to another course.")


_UNSET = object()


def _audio_item(
    root: Path,
    state: StudyState,
    content: StudyContent | None,
    exam: ExamContent | None,
    receipt: AudioReceipt,
    *,
    exercises: ExerciseContent | None | object = _UNSET,
) -> MediaItem:
    hashes = {
        name: file_hash(root, f"audio/{file.path}", file.sha256, file.size)
        for name, file in (
            ("script", receipt.script),
            ("track", receipt.track),
            ("chapters", receipt.chapters),
        )
    }
    file_hash(root, f"audio/{receipt.teaching_review.path}", receipt.teaching_review.sha256)
    file_hash(root, f"audio/{receipt.validation.path}", receipt.validation.sha256)
    chapters = _read(confined(root, f"audio/{receipt.chapters.path}"), AudioChapters)
    validation = _read(confined(root, f"audio/{receipt.validation.path}"), AudioValidation)
    if chapters is None or validation is None:
        raise CampusError(Code.INVALID_RESPONSE, "Audio chapter or validation record is missing.")
    for evidence in (validation.probe, validation.decode, validation.loudness):
        file_hash(root, f"audio/{evidence.path}", evidence.sha256)
    technical = []
    if validation.artifact_sha256 != hashes["track"]:
        technical.append("signal.artifact_identity")
    if validation.codec != "aac" or "m4a" not in validation.container.split(","):
        technical.append("signal.aac_m4a")
    if not validation.decoded:
        technical.append("signal.decode")
    if abs(validation.duration - receipt.duration) > 0.05:
        technical.append("signal.duration")
    if abs(validation.loudness_lufs + 16) > 1:
        technical.append("signal.loudness")
    if validation.true_peak_dbtp > -1.5:
        technical.append("signal.peak")
    if chapters.root[-1].end > receipt.duration + 0.05:
        technical.append("chapters.bounds")
    chapter_keys = {chapter.key for chapter in chapters.root}
    # A part left to the page belongs to no chapter of the track.
    if any(
        entry.chapter not in chapter_keys
        and (entry.chapter, entry.mode) != ("page", "study_required")
        for entry in receipt.coverage
    ):
        technical.append("coverage.chapter")
    loaded_exercises = read_exercises(root) if exercises is _UNSET else exercises
    assert loaded_exercises is None or isinstance(loaded_exercises, ExerciseContent)  # noqa: S101
    resolved: dict[tuple[str, str, str | None], Item | None] = {}

    def source(kind: str, key: str, group: str | None = None) -> Item | None:
        cache_key = (kind, key, group)
        if cache_key not in resolved:
            resolved[cache_key] = find(content, loaded_exercises, exam, kind, key, group)
        return resolved[cache_key]

    current_units = tuple(
        AudioUnit(
            kind=entry.kind,
            set=entry.set,
            unit=entry.unit,
            semantic_sha256=teaching_hash(item),
        )
        for entry in receipt.units
        if (item := source(entry.kind, entry.unit, entry.set)) is not None
    )
    stale = list(source_problems(root, state, receipt.source_references))
    if category_hash(receipt.title, current_units) != receipt.category_sha256:
        stale.append("teaching_changed")
    for entry in receipt.coverage:
        item = source(entry.kind, entry.unit, entry.set)
        actual = (
            None if item is None else part_fingerprint(item, entry.locator.kind, entry.locator.ref)
        )
        if actual != entry.locator.fingerprint:
            stale.append(f"coverage_changed:{entry.unit}/{entry.locator.ref}")
        if entry.mode == "missing":
            stale.append(f"coverage_missing:{entry.unit}/{entry.locator.ref}")
    references = {
        (version.key, version.sha256)
        for entry in receipt.units
        if (item := source(entry.kind, entry.unit, entry.set)) is not None
        for version in item.sources
    }
    if references != {(source.key, source.sha256) for source in receipt.source_references}:
        stale.append("source_references_changed")
    guide = guidance_hash("audio")
    projection = {
        "rubric": MEDIA_RUBRIC_VERSION,
        "profile": "audio",
        "key": receipt.key,
        "title": receipt.title,
        "units": [unit.model_dump(mode="json") for unit in current_units],
        "sources": [source.model_dump(mode="json") for source in receipt.source_references],
        "files": hashes,
        "voice": receipt.voice.model_dump(mode="json"),
        "chunks": [chunk.model_dump(mode="json") for chunk in receipt.chunk_inputs],
        "coverage": [entry.model_dump(mode="json") for entry in receipt.coverage],
        "validation": receipt.validation.sha256,
        "teaching_review": receipt.teaching_review.sha256,
        "teaching_guidance": receipt.teaching_review.guidance_sha256,
        "guidance": guide,
    }
    structure = {
        "item": f"audio/{receipt.key}",
        "targets": [u.target for u in receipt.units],
        "chapters": [{"key": c.key, "title": c.title} for c in chapters.root],
        "coverage": [
            {
                "target": entry.target,
                "unit": entry.unit,
                "locator": entry.locator.ref,
                "chapter": entry.chapter,
                "mode": entry.mode,
            }
            for entry in receipt.coverage
        ],
        "available": True,
    }
    return MediaItem(
        f"audio/{receipt.key}",
        "audio",
        "audio",
        receipt.title,
        receipt.duration,
        hashes["track"],
        projection,
        structure,
        tuple(dict.fromkeys(stale)),
        tuple(technical),
        guidance_sha256=guide,
        locations=tuple((chapter.key, "") for chapter in chapters.root),
        publication_sha256=sha256(canonical(receipt.model_dump(mode="json"))),
    )


def _video_item(
    root: Path,
    state: StudyState,
    receipt: Receipt | ExerciseReceipt | PatternReceipt,
    inventory: VideoSources,
    *,
    current_style: str | None = None,
    voice_profiles: Mapping[str, VoiceProfile] | None = None,
) -> MediaItem:
    hashes = {
        name: file_hash(root, f"videos/{file.path}", file.sha256, file.size)
        for name, file in receipt.files.items()
    }
    source = inventory.items.get(source_key(receipt))
    stale = []
    if source is None:
        stale.append("source_removed_or_moved")
    else:
        stale.extend(source_problems(root, state, source.source_references))
    match receipt:
        case Receipt():
            published_hash = receipt.unit_hash
            profile = "concept"
            links = [f"study/{receipt.unit}"]
        case PatternReceipt():
            published_hash = receipt.pattern_hash
            profile = "pattern"
            links = [source_key(receipt)]
        case ExerciseReceipt():
            published_hash = receipt.exercise_hash
            profile = "exercise"
            links = [source_key(receipt)]
            if source and any(
                source.locator_hash(p) != p.fingerprint for p in receipt.prerequisites
            ):
                stale.append("prerequisite_changed")
            if source and receipt.solution_origin != source.data.solution.origin:
                stale.append("solution_origin_changed")
    if source and source.teaching_hash != published_hash:
        stale.append("teaching_changed")
    if source and receipt.source_references != source.source_references:
        stale.append("source_references_changed")
    style_hash = (
        current_style if current_style is not None else sha256(staged_bytes(load_style(root)))
    )
    profiles = voice_profiles if voice_profiles is not None else load_voice(root).profiles
    current_voice = (
        profiles.get(receipt.voice_profile_key) if receipt.voice_profile_key is not None else None
    )
    if receipt.inputs["style"] != style_hash:
        stale.append("style_changed")
    if receipt.voice_profile is not None:
        if current_voice != receipt.voice_profile:
            stale.append("voice_changed")
    current_inputs = dict(receipt.inputs)
    story = confined(root, f"videos/storyboards/{receipt.stem}.json")
    if story.is_file():
        current_inputs["storyboard"] = _hash_file(story)
        if current_inputs["storyboard"] != receipt.inputs["storyboard"]:
            stale.append("storyboard_edited")
    scene = confined(root, f"videos/scenes/{receipt.stem}/chapters.py")
    assets = receipt.assets_sha256
    if scene.is_file():
        current_inputs["scene"] = _hash_file(scene)
        if current_inputs["scene"] != receipt.inputs["scene"]:
            stale.append("scene_edited")
        assets = _asset_digest(root, scene.read_text(encoding="utf-8"))
        if receipt.assets_sha256 is not None and assets != receipt.assets_sha256:
            stale.append("assets_changed")
    if receipt.teaching_review_sha256 is not None:
        file_hash(root, f"videos/{receipt.teaching_review}", receipt.teaching_review_sha256)
    try:
        chapter_file = json.loads(
            confined(root, f"videos/{receipt.files['chapter_index'].path}").read_bytes()
        )
    except (ValueError, UnicodeError):
        raise CampusError(Code.INVALID_RESPONSE, "Invalid published video chapter index.") from None
    if chapter_file != [
        chapter.model_dump(mode="json", exclude={"answer"}) for chapter in receipt.chapters
    ]:
        raise CampusError(
            Code.INVALID_RESPONSE, "Published video chapters differ from their receipt."
        )
    guide = guidance_hash("video")
    projection = {
        "rubric": MEDIA_RUBRIC_VERSION,
        "profile": profile,
        "source": source_key(receipt),
        "source_hash": source.teaching_hash if source else None,
        "files": hashes,
        "inputs": current_inputs,
        "assets": assets,
        "current_style": style_hash,
        "voice": receipt.voice_profile.model_dump(mode="json") if receipt.voice_profile else None,
        "current_voice": current_voice.model_dump(mode="json") if current_voice else None,
        "source_references": [
            reference.model_dump(mode="json") for reference in source.source_references
        ]
        if source
        else [],
        "prerequisites": [
            {"ref": p.ref, "fingerprint": source.locator_hash(p) if source else None}
            for p in receipt.prerequisites
        ]
        if isinstance(receipt, ExerciseReceipt)
        else [],
        "guidance": guide,
        "published_guidance": receipt.guidance_sha256,
        "teaching_review": receipt.teaching_review_sha256,
        "duration": receipt.duration,
        "chapters": [chapter.model_dump(mode="json") for chapter in receipt.chapters],
        "beats": [beat.model_dump(mode="json") for beat in receipt.beats],
        "visuals": list(receipt.visuals),
    }
    structure = {
        "item": f"video/{receipt.stem}",
        "targets": links,
        "available": True,
        "chapters": [{"key": c.key, "title": c.title} for c in receipt.chapters],
        "prerequisites": [p.ref for p in receipt.prerequisites]
        if isinstance(receipt, ExerciseReceipt)
        else [],
    }
    required = {
        "container.mp4",
        "video.h264",
        "video.yuv420p",
        "video.size",
        "video.fps",
        "video.duration",
        "mp4.faststart",
        "audio.aac",
        "audio.format",
        "audio.sync",
        "audio.loudness",
        "audio.true_peak",
        "captions.valid",
        "captions.ordered",
        "captions.bounds",
        "chapters.valid",
        "chapters.ordered",
        "chapters.bounds",
        "poster.jpeg",
        "layout.clear",
    }
    technical = tuple(sorted(required - set(receipt.checks)))
    if not receipt.narrated:
        technical = (*technical, "narration.present")
    if receipt.voice_profile is None or receipt.voice_profile_key is None:
        technical = (*technical, "snapshot.voice")
    if receipt.assets_sha256 is None:
        technical = (*technical, "snapshot.assets")
    if not receipt.beats:
        technical = (*technical, "snapshot.beats")
    return MediaItem(
        f"video/{receipt.stem}",
        "video",
        profile,
        receipt.title,
        receipt.duration,
        hashes["track"],
        projection,
        structure,
        tuple(dict.fromkeys(stale)),
        technical,
        receipt.visuals,
        tuple((b.chapter, b.key) for b in receipt.beats),
        guide,
        publication_sha256=sha256(canonical(receipt.model_dump(mode="json"))),
    )


def discover(root: Path, state: StudyState, content: StudyContent | None) -> MediaInventory:
    from tum_mcp.course.content.exam_data import read_exam

    result = MediaInventory()
    try:
        exam = read_exam(root)
    except (CampusError, OSError):
        exam = None
    for modality, manifest_model, plan_model in (
        ("audio", AudioManifest, AudioPlan),
        ("video", Manifest, VideoPlan),
    ):
        folder = "audio" if modality == "audio" else "videos"
        manifest = None
        plan = None
        for name, model in (("manifest", manifest_model), ("plan", plan_model)):
            relative = f"{folder}/{name}.json"
            try:
                record = _read(confined(root, relative), model)
                if record is not None:
                    _bound(record, state)
                if name == "manifest":
                    manifest = record
                else:
                    plan = record
            except (CampusError, OSError) as error:
                result.invalid.append({"path": relative, "note": str(error)})
                result.unreadable.add(modality)
        source_inventory = None
        if (isinstance(manifest, Manifest) and manifest.videos) or (
            isinstance(plan, VideoPlan) and plan.videos
        ):
            try:
                source_inventory = read_sources(root)
            except (CampusError, OSError) as error:
                result.invalid.append(
                    {
                        "path": "videos/manifest.json"
                        if isinstance(manifest, Manifest) and manifest.videos
                        else "videos/plan.json",
                        "note": str(error),
                    }
                )
        exercises_loaded = False
        exercises: ExerciseContent | None = None
        match manifest:
            case AudioManifest():
                for key, receipt in manifest.categories.items():
                    result.published_stems[f"audio/{receipt.stem}"] = f"audio/{key}"
                    result.known.add(f"audio/{key}")
                    try:
                        if content is None and any(u.kind == "unit" for u in receipt.units):
                            raise CampusError(
                                Code.ACTION_REQUIRED, "Study audio requires prepared Study."
                            )
                        if not exercises_loaded:
                            exercises = read_exercises(root)
                            exercises_loaded = True
                        item = _audio_item(root, state, content, exam, receipt, exercises=exercises)
                        result.items.append(item)
                        result.structure.append(item.structure)
                    except (CampusError, OSError) as error:
                        note = error.message if isinstance(error, CampusError) else str(error)
                        result.invalid.append({"item": f"audio/{key}", "note": note})
                        result.structure.append(
                            {
                                "item": f"audio/{key}",
                                "targets": [u.target for u in receipt.units],
                                "available": False,
                            }
                        )
            case Manifest():
                result.published_stems.update(
                    (f"video/{stem}", f"video/{stem}") for stem in manifest.videos
                )
                result.known.update(f"video/{stem}" for stem in manifest.videos)
                if source_inventory is not None:
                    current_style: str | None = None
                    voice_profiles: Mapping[str, VoiceProfile] | None = None
                    for stem, receipt in manifest.videos.items():
                        try:
                            if current_style is None:
                                current_style = sha256(staged_bytes(load_style(root)))
                            if voice_profiles is None:
                                voice_profiles = load_voice(root).profiles
                            item = _video_item(
                                root,
                                state,
                                receipt,
                                source_inventory,
                                current_style=current_style,
                                voice_profiles=voice_profiles,
                            )
                            result.items.append(item)
                            result.structure.append(item.structure)
                        except (CampusError, OSError, SyntaxError, UnicodeError) as error:
                            note = error.message if isinstance(error, CampusError) else str(error)
                            result.invalid.append({"item": f"video/{stem}", "note": note})
                            result.structure.append(
                                {
                                    "item": f"video/{stem}",
                                    "targets": [source_key(receipt)],
                                    "available": False,
                                }
                            )
        items_by_key = {item.item: item for item in result.items}
        match plan:
            case AudioPlan():
                published = manifest.categories if isinstance(manifest, AudioManifest) else {}
                previous_homes = {
                    u.target: key for key, category in published.items() for u in category.units
                }
                desired_homes = {
                    u.target: key
                    for key, category in plan.categories.items()
                    if category.pending != "removed"
                    for u in category.units
                }
                moved = {
                    unit
                    for unit, home in desired_homes.items()
                    if unit in previous_homes and previous_homes[unit] != home
                }
                known_units = {f"study/{unit.key}" for unit in content.units} if content else set()
                if exam is not None:
                    known_units.update(f"exam/concepts/{c.key}" for c in exam.concepts)
                    known_units.update(f"exam/patterns/{p.key}" for p in exam.patterns)
                if not exercises_loaded:
                    exercises = read_exercises(root)
                    exercises_loaded = True
                if exercises is not None:
                    known_units.update(
                        f"exercises/{group.key}/{exercise.key}"
                        for group in exercises.sets
                        for exercise in group.exercises
                    )
                order_index = {key: index for index, key in enumerate(plan.category_order)}
                for key in (
                    *plan.category_order,
                    *(k for k in plan.categories if k not in plan.category_order),
                ):
                    desired = plan.categories[key]
                    result.planned_stems[f"audio/{desired.stem}"] = f"audio/{key}"
                    old = published.get(key)
                    actual = items_by_key.get(f"audio/{key}")
                    affected_units = {u.target for u in desired.units}
                    if old:
                        affected_units.update(u.target for u in old.units)
                    if (
                        desired.pending == "removed"
                        or not {u.target for u in desired.units} <= known_units
                    ):
                        reason = "removed"
                    elif moved & affected_units:
                        reason = "moved"
                    elif old is None:
                        reason = "new"
                    elif actual is None:
                        reason = "missing"
                    elif (
                        old.category_sha256 != desired.category_sha256
                        or old.coverage != desired.coverage
                        or old.stem != desired.stem
                        or (desired.voice is not None and old.voice != desired.voice)
                        or actual.stale
                        or actual.technical
                    ):
                        reason = "changed"
                    else:
                        reason = "none"
                    if reason != "none":
                        result.pending.append({"item": f"audio/{key}", "reason": reason})
                    result.structure.append(
                        {
                            "item": f"audio/{key}",
                            "targets": [u.target for u in desired.units],
                            "pending": reason,
                            "order": order_index.get(key),
                        }
                    )
            case VideoPlan():
                for desired in plan.videos:
                    identity = source_key(desired)
                    if desired.decision == "text-first":
                        result.structure.append({"source": identity, "decision": "text-first"})
                        continue
                    key = f"video/{desired.stem}"
                    result.planned_stems[key] = key
                    old = (
                        manifest.videos.get(desired.stem)
                        if isinstance(manifest, Manifest)
                        else None
                    )
                    actual = items_by_key.get(key)
                    reason = (
                        "missing"
                        if source_inventory is None
                        else "removed"
                        if identity not in source_inventory.items
                        else "changed"
                        if old is not None and source_key(old) != identity
                        else "removed"
                        if actual is not None and "source_removed_or_moved" in actual.stale
                        else "new"
                        if old is None
                        else "missing"
                        if actual is None
                        else ("changed" if actual.stale else "none")
                    )
                    if reason != "none":
                        result.pending.append({"item": key, "source": identity, "reason": reason})
                    result.structure.append({"item": key, "targets": [identity], "pending": reason})
    return result
