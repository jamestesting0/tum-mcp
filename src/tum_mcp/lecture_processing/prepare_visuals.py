"""Cheap row-major seek previews and explicitly selected, measured source frames."""

import hashlib
import io
from pathlib import Path

from pydantic import Field, ValidationError

from tum_mcp.course.project.store import confined, digest
from tum_mcp.errors import CampusError, Code
from tum_mcp.lecture_processing.acquisition import Acquisition
from tum_mcp.lecture_processing.decoding import local_input
from tum_mcp.lecture_processing.intervals import Interval
from tum_mcp.lecture_processing.media import AcquiredSegment
from tum_mcp.lecture_processing.media_models import Segment
from tum_mcp.lecture_processing.validity import Validity, require_content
from tum_mcp.lecture_processing.visuals import (
    NoFrameAtTime,
    SourceFrame,
    _crop_sprite_cell,
    capture_frame,
    capture_from_source,
    probe_video_start,
    raster,
)
from tum_mcp.moodle.config import private_write
from tum_mcp.settings import Frozen

MAX_BOUNDARY_SEEK_S = 0.5


class Preview(Frozen):
    approximate_s: float = Field(ge=0)
    index: int = Field(ge=0)
    path: Path
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class FrameInventory(Frozen):
    candidates: tuple[Preview, ...] = Field(default=(), max_length=3000)
    captured: tuple[SourceFrame, ...] = Field(default=(), max_length=3000)


def previews(
    payload: bytes, interval_s: int, validity: Validity, directory: Path
) -> tuple[Preview, ...]:
    require_content(validity)
    if directory.is_symlink() or directory.is_junction():
        raise CampusError(Code.WORKSPACE_CONFLICT, "Preview folder cannot be symbolic.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    result: list[Preview] = []
    with raster(payload) as sheet:
        if sheet.width % 160 or sheet.height % 90:
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED,
                "Preview grid geometry is unknown; request a measured full frame.",
            )
        count = sheet.width // 160 * (sheet.height // 90)
        if count > 3000:
            raise CampusError(Code.CAPABILITY_UNSUPPORTED, "Preview grid exceeds its cell bound.")
        for index in range(count):
            seconds = index * interval_s
            if not any(span.start_s <= seconds < span.end_s for span in validity.eligible):
                continue
            with _crop_sprite_cell(sheet, index) as image:
                output = io.BytesIO()
                image.save(output, format="PNG")
            body = output.getvalue()
            sha = digest(body)
            path = confined(directory, f"{sha}.png")
            if not path.is_file() or digest(path.read_bytes()) != sha:
                private_write(path, body)
            result.append(Preview(approximate_s=seconds, index=index, path=path, sha256=sha))
    return tuple(result)


def _frame_receipt_path(segment: AcquiredSegment, seconds: float, directory: Path) -> Path:
    fingerprint = hashlib.sha256(
        f"{segment.sha256}:{segment.initialization_sha256}:{segment.segment.span}:{seconds:.9f}".encode()
    ).hexdigest()
    return confined(directory, f"frame-{fingerprint}.json")


def _cached_frame(segment: AcquiredSegment, receipt: Path, directory: Path) -> SourceFrame | None:
    if receipt.is_file() and receipt.stat().st_size <= 16384:
        try:
            previous = SourceFrame.model_validate_json(receipt.read_bytes())
            path = confined(directory, previous.path.name)
            if (
                path == previous.path
                and path.is_file()
                and digest(path.read_bytes()) == previous.sha256
                and any(
                    span.start_s <= previous.captured_at_s < span.end_s for span in segment.retained
                )
            ):
                return previous
        except ValidationError:
            raise CampusError(
                Code.INVALID_RESPONSE, "Source frame checkpoint is malformed."
            ) from None
    return None


def selected_frame(segment: AcquiredSegment, seconds: float, directory: Path) -> SourceFrame:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    receipt = _frame_receipt_path(segment, seconds, directory)
    if (previous := _cached_frame(segment, receipt, directory)) is not None:
        return previous
    frame = capture_frame(segment, seconds, directory)
    private_write(receipt, frame.model_dump_json().encode())
    return frame


def _boundary_fallback(
    acquisition: Acquisition,
    segment: AcquiredSegment,
    candidates: tuple[AcquiredSegment, ...],
    seconds: float,
    directory: Path,
) -> SourceFrame:
    boundary = segment.segment.span.end_s
    if boundary - seconds > MAX_BOUNDARY_SEEK_S or not any(
        span.start_s <= seconds < boundary < span.end_s for span in acquisition.valid.eligible
    ):
        raise NoFrameAtTime()
    # The requested instant can fall after this segment's last video frame.
    following = next((item for item in candidates if item.segment.span.start_s == boundary), None)
    if following is None:
        raise NoFrameAtTime()
    frame = selected_frame(following, boundary, directory)
    if frame.captured_at_s - seconds > MAX_BOUNDARY_SEEK_S:
        raise NoFrameAtTime()
    return frame.model_copy(update={"requested_at_s": seconds})


def capture_at(acquisition: Acquisition, seconds: float, directory: Path) -> SourceFrame:
    candidates = acquisition.span(
        Interval(start_s=seconds, end_s=min(seconds + 0.001, acquisition.manifest.duration_s))
    )
    segment = next(
        (
            item
            for item in candidates
            if item.segment.span.start_s <= seconds < item.segment.span.end_s
        ),
        None,
    )
    if segment is None:
        raise NoFrameAtTime()
    try:
        return selected_frame(segment, seconds, directory)
    except NoFrameAtTime:
        return _boundary_fallback(acquisition, segment, candidates, seconds, directory)


def capture_frames(
    acquisition: Acquisition, times: tuple[float, ...], directory: Path
) -> tuple[list[SourceFrame], list[str]]:
    """Capture requested timestamps, sharing local_input/probe within each segment while
    preserving per-segment acquisition and per-frame error isolation."""
    ordered = sorted(set(times))
    groups: list[tuple[Segment | None, list[float]]] = []
    for seconds in ordered:
        seg = next(
            (
                item
                for item in acquisition.manifest.segments
                if item.span.start_s <= seconds < item.span.end_s
            ),
            None,
        )
        if (
            groups
            and groups[-1][0] is not None
            and seg is not None
            and (groups[-1][0].sequence == seg.sequence)
        ):
            groups[-1][1].append(seconds)
        else:
            groups.append((seg, [seconds]))

    captured: list[SourceFrame] = []
    issues: list[str] = []
    for seg, group_times in groups:
        if seg is None:
            issues.extend(f"selected_frame_unresolved_at_{s:g}s" for s in group_times)
            continue
        try:
            candidates = acquisition.span(
                Interval(
                    start_s=group_times[0],
                    end_s=min(group_times[0] + 0.001, seg.span.end_s),
                )
            )
        except CampusError:
            issues.extend(f"selected_frame_unresolved_at_{s:g}s" for s in group_times)
            continue
        segment = next((item for item in candidates if item.segment.sequence == seg.sequence), None)
        if segment is None:
            issues.extend(f"selected_frame_unresolved_at_{s:g}s" for s in group_times)
            continue
        resolved: dict[float, SourceFrame] = {}
        uncached: list[tuple[float, Path]] = []
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        for seconds in group_times:
            try:
                receipt = _frame_receipt_path(segment, seconds, directory)
                cached = _cached_frame(segment, receipt, directory)
            except CampusError:
                continue
            if cached is not None:
                resolved[seconds] = cached
            else:
                uncached.append((seconds, receipt))
        boundary_fallbacks: list[float] = []
        if uncached:
            try:
                with local_input(segment) as source:
                    video_start = probe_video_start(segment, source)
                    verified = False
                    for seconds, receipt in uncached:
                        try:
                            frame = capture_from_source(
                                segment,
                                source,
                                video_start,
                                seconds,
                                directory,
                                verify_full=not verified,
                            )
                            verified = True
                            private_write(receipt, frame.model_dump_json().encode())
                            resolved[seconds] = frame
                        except NoFrameAtTime:
                            verified = True
                            boundary_fallbacks.append(seconds)
                        except CampusError:
                            pass
            except CampusError:
                pass
        for seconds in boundary_fallbacks:
            try:
                resolved[seconds] = _boundary_fallback(
                    acquisition, segment, candidates, seconds, directory
                )
            except CampusError:
                pass
        for seconds in group_times:
            if seconds in resolved:
                captured.append(resolved[seconds])
            else:
                issues.append(f"selected_frame_unresolved_at_{seconds:g}s")
    return captured, issues
