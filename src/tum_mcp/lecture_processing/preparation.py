"""Explicit selected-recording lifecycle. Invalidity precedes every content path."""

import json
import math
import re
from pathlib import Path

from filelock import FileLock, Timeout
from pydantic import ValidationError

from tum_mcp.course.lecture.evidence import Recording
from tum_mcp.course.project.store import confined, digest
from tum_mcp.errors import CampusError, Code
from tum_mcp.lecture_processing import runtime
from tum_mcp.lecture_processing.acquisition import Acquisition
from tum_mcp.lecture_processing.cached_selection import previous_selection
from tum_mcp.lecture_processing.intervals import merge_intervals
from tum_mcp.lecture_processing.media import MediaCache
from tum_mcp.lecture_processing.media_budget import TransferBudget
from tum_mcp.lecture_processing.media_http import MediaHTTP
from tum_mcp.lecture_processing.media_models import Manifest
from tum_mcp.lecture_processing.playlists import load_manifest, media_grant
from tum_mcp.lecture_processing.preparation_audio import AudioResult, prepare_audio
from tum_mcp.lecture_processing.prepare_source import (
    missing,
    provider,
    read_captions,
    revision,
    select,
    validity,
)
from tum_mcp.lecture_processing.prepare_visuals import FrameInventory, capture_frames, previews
from tum_mcp.lecture_processing.progress import disk_guard, write_progress
from tum_mcp.lecture_processing.receipts import (
    PreparedReceipt,
    Receipt,
    now,
    recording_dir,
    save_invalid,
)
from tum_mcp.lecture_processing.validity import Validity, require_content
from tum_mcp.moodle.config import private_write
from tum_mcp.tum_live.client import TumLive
from tum_mcp.tum_live.wire import Watch


def _finish_pending(directory: Path) -> None:
    """Complete an interrupted switch under prepare.lock. The receipt is installed last."""
    marker = confined(directory, "pending-receipt.json")
    if not marker.exists():
        return
    if marker.stat().st_size > 1024**2:
        raise CampusError(Code.INVALID_RESPONSE, "Oversized pending lecture receipt.")
    try:
        receipt = PreparedReceipt.model_validate_json(marker.read_bytes())
    except ValidationError:
        raise CampusError(Code.INVALID_RESPONSE, "Invalid pending lecture receipt.") from None
    if receipt.key != directory.name:
        raise CampusError(Code.STALE_RESULT, "Pending recording identity changed.")
    moves = []
    for name, expected in (
        ("transcript.json", receipt.transcript_sha256),
        ("frames.json", receipt.frames_sha256),
        ("imported.vtt", receipt.imported_transcript_sha256),
    ):
        if expected is None:
            continue
        staged = confined(directory, "pending-" + name)
        final = confined(directory, name)
        source = staged if staged.exists() else final
        if (
            not source.is_file()
            or source.stat().st_size > 16 * 1024**2
            or digest(source.read_bytes()) != expected
        ):
            raise CampusError(
                Code.STALE_RESULT, "Pending lecture evidence changed. Preserve and inspect it."
            )
        if source == staged:
            moves.append((staged, final))
    for source, final in moves:
        source.replace(final)
    marker.replace(confined(directory, "receipt.json"))


def prepare(
    root: Path,
    url: str,
    *,
    transcript: Path | None = None,
    frame_at: tuple[float, ...] = (),
    language: str = "",
    include_previews: bool = False,
) -> Receipt:
    root = root.expanduser().resolve()
    binding, slug, recording_id = select(root, url)
    key = f"live-{binding.course_id}-{recording_id}"
    directory = recording_dir(root, key)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with FileLock(str(confined(directory, "prepare.lock")), timeout=0):
            _finish_pending(directory)
            service = provider(binding)
            watch = service.watch(slug, recording_id)
            if str(watch.course.id) != binding.course_id:
                raise CampusError(
                    Code.SCOPE_DENIED,
                    "Selected recording differs from the bound numeric course ID.",
                )
            valid = validity(watch)
            if valid.status == "invalid":
                return save_invalid(
                    directory, watch.course.id, recording_id, valid, watch.stream.start.date()
                )
            budget = TransferBudget()
            with MediaHTTP(media_grant(watch), budget) as client:
                manifest = load_manifest(client)
                valid = validity(watch, manifest.duration_s)
                if valid.status == "invalid":
                    return save_invalid(
                        directory, watch.course.id, recording_id, valid, watch.stream.start.date()
                    )
                require_content(valid)
                return _evidence(
                    directory,
                    service,
                    watch,
                    manifest,
                    valid,
                    client,
                    transcript,
                    frame_at,
                    language,
                    include_previews,
                )
    except Timeout:
        raise CampusError(
            Code.WORKSPACE_CONFLICT,
            "Another process is preparing this recording; its checkpoint is preserved.",
        ) from None


def _evidence(
    directory: Path,
    service: TumLive,
    watch: Watch,
    manifest: Manifest,
    valid: Validity,
    client: MediaHTTP,
    imported: Path | None,
    frame_at: tuple[float, ...],
    language: str,
    include_previews: bool,
) -> PreparedReceipt:
    issues: list[str] = []
    if language and re.fullmatch(r"[a-z]{2,3}", language) is None:
        raise CampusError(
            Code.SCOPE_DENIED, "Use an ISO recognition language code such as en or de."
        )
    for seconds in frame_at:
        if not math.isfinite(seconds) or not any(
            span.start_s <= seconds < span.end_s for span in valid.eligible
        ):
            raise CampusError(
                Code.SCOPE_DENIED, "Selected frame is outside eligible original recording time."
            )
    source_revision = revision(watch, valid, manifest)
    imported, frame_at, cached_previews = previous_selection(
        directory, valid, source_revision, imported, frame_at
    )
    write_progress(directory, source_revision, "evidence")
    cache = MediaCache(confined(directory, "media"), client, limit=9 * 1024**3)
    acquisition = Acquisition(manifest, cache, valid)
    import_bytes = None
    if imported is not None:
        if not imported.is_file() or imported.stat().st_size > 10 * 1024**2:
            raise CampusError(
                Code.INVALID_RESPONSE, "Imported WebVTT is missing or exceeds 10 MiB."
            )
        import_bytes = imported.read_bytes()
    try:
        if import_bytes is not None:
            from tum_mcp.lecture_processing.captions import webvtt

            captions = webvtt(import_bytes, valid)
        else:
            captions = read_captions(service, watch, valid, None, language)
    except CampusError:
        if imported is not None:
            raise
        captions = ()
        issues.append("provider_captions_unusable")
    audio = AudioResult()
    if captions:
        processed = merge_intervals(tuple(passage.interval for passage in captions))
        uncertain = merge_intervals(
            tuple(passage.interval for passage in captions if passage.uncertainty)
        )
    else:
        capability = runtime.status()
        if capability.installed and capability.ffmpeg:
            audio = prepare_audio(
                valid,
                confined(directory, "audio"),
                source_revision,
                acquisition.span,
                language=language,
                progress=lambda value: write_progress(directory, source_revision, "audio", value),
            )
        else:
            issues.append(capability.reason if not capability.installed else "ffmpeg_unavailable")
        processed, uncertain = audio.processed, audio.uncertain
    missing_spans = missing(valid.eligible, processed)
    if max(map(len, (processed, uncertain, missing_spans))) > 3000:
        raise CampusError(
            Code.INVALID_RESPONSE,
            "Lecture coverage exceeds 3000 intervals. Check caption timing and preserve gaps.",
        )
    transcript_bytes = (
        b"["
        + b",".join(passage.model_dump_json().encode() for passage in (captions or audio.passages))
        + b"]"
    )
    if len(transcript_bytes) > 16 * 1024**2:
        raise CampusError(
            Code.INVALID_RESPONSE, "The transcript exceeds the 16 MiB evidence limit."
        )
    inventory = FrameInventory(candidates=cached_previews)
    view = next((view for view in watch.views if view.playlist_url == client.grant.playlist), None)
    if include_previews and view is not None and view.sprite is not None:
        try:
            disk_guard(directory, reserve=256 * 1024**2)
            payload = service.file(watch, view.sprite.file_id, duration_s=manifest.duration_s)
            client.budget.charge(len(payload))
            inventory = FrameInventory(
                candidates=previews(
                    payload, view.sprite.interval_s, valid, confined(directory, "previews")
                )
            )
        except CampusError:
            issues.append("seek_previews_unavailable")
    media_revision = acquisition.content_revision
    captured = []
    if frame_at:
        high = load_manifest(client, full_resolution=True)
        if abs(high.duration_s - manifest.duration_s) > 0.05:
            raise CampusError(
                Code.INVALID_RESPONSE, "Video variants disagree on their original-time clock."
            )
        acquisition = Acquisition(high, cache, valid)
        captured, frame_issues = capture_frames(
            acquisition, frame_at, confined(directory, "frames")
        )
        issues.extend(frame_issues)
    inventory = inventory.model_copy(update={"captured": tuple(captured)})
    frames_bytes = inventory.model_dump_json(indent=2).encode()
    receipt = PreparedReceipt(
        status="prepared"
        if not missing_spans and not uncertain and not issues and not audio.issues
        else "partial",
        key=directory.name,
        recording=Recording(
            course_slug=watch.course.slug,
            course_id=watch.course.id,
            recording_id=watch.stream.id,
            recorded_on=watch.stream.start.date(),
            duration_s=manifest.duration_s,
        ),
        title=watch.stream.display_name
        or watch.stream.name
        or f"Lecture {watch.stream.start.date()}",
        checked_at=now(),
        validity=valid,
        source_revision=digest(
            json.dumps(
                [
                    source_revision,
                    media_revision,
                    digest(transcript_bytes),
                    [(frame.sha256, frame.captured_at_s) for frame in captured],
                    runtime.recognition_profile() if not captions else "captions",
                ],
                sort_keys=True,
            ).encode()
        ),
        metadata_revision=source_revision,
        imported_transcript_sha256=digest(import_bytes) if import_bytes is not None else None,
        processed=processed,
        missing=missing_spans,
        uncertain=uncertain,
        transcript_sha256=digest(transcript_bytes),
        frames_sha256=digest(frames_bytes),
        bytes_downloaded=client.budget.used,
        media_reused=cache.reused,
        chunks_reused=audio.reused,
        inference_s=audio.inference_s,
        issues=tuple(sorted(set(issues + list(audio.issues)))),
        failures=audio.failures,
    )
    receipt_bytes = receipt.model_dump_json(indent=2).encode()
    if len(receipt_bytes) > 1024**2 or len(frames_bytes) > 16 * 1024**2:
        raise CampusError(
            Code.INVALID_RESPONSE, "Lecture receipt or frames exceed evidence limits."
        )
    private_write(confined(directory, "pending-transcript.json"), transcript_bytes)
    if import_bytes is not None:
        private_write(confined(directory, "pending-imported.vtt"), import_bytes)
    private_write(confined(directory, "pending-frames.json"), frames_bytes)
    private_write(confined(directory, "pending-receipt.json"), receipt_bytes)
    _finish_pending(directory)
    write_progress(directory, source_revision, "prepared", audio)
    return receipt
