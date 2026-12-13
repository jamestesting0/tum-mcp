"""Confirm highlight thumbnails against prepared captures and reproducible pixel transforms."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import ValidationError

from tum_mcp.course.lecture.content import Lecture
from tum_mcp.course.lecture.evidence import Crop
from tum_mcp.course.project.models import StudyState
from tum_mcp.course.project.store import ReadObserver, digest, private_path
from tum_mcp.errors import CampusError, Code
from tum_mcp.lecture_processing.prepare_visuals import FrameInventory
from tum_mcp.lecture_processing.receipts import PreparedReceipt, evidence_bytes
from tum_mcp.lecture_processing.visuals import SourceFrame, app_frame_bytes, raster


def _mismatch_error() -> CampusError:
    return CampusError(
        Code.STALE_RESULT,
        "A highlight thumbnail does not match a prepared recording capture or its "
        "verified crop. Stage it again with tum-mcp lecture thumbnail.",
    )


def _verify_frame_group(body: bytes, checks: list[tuple[SourceFrame, Crop | None, str]]) -> None:
    with raster(body) as original:
        for frame, crop, expected_sha in checks:
            encoded, _, _ = app_frame_bytes(original, frame, crop)
            if digest(encoded) != expected_sha:
                raise _mismatch_error()


def verify_thumbnails(
    root: Path,
    lecture: Lecture,
    *,
    state: StudyState | None = None,
    receipt: PreparedReceipt | None = None,
    read_observer: ReadObserver | None = None,
) -> None:
    if lecture.recording.synthetic:
        return
    if not lecture.images:
        return
    try:
        inventory = FrameInventory.model_validate_json(
            evidence_bytes(
                root,
                lecture.recording.key,
                "frames.json",
                state=state,
                receipt=receipt,
                read_observer=read_observer,
            )
        )
    except ValidationError:
        raise CampusError(Code.INVALID_RESPONSE, "Prepared frame inventory is malformed.") from None

    by_time: dict[float, list[SourceFrame]] = {}
    for frame in inventory.captured:
        by_time.setdefault(frame.captured_at_s, []).append(frame)

    verified_bodies: dict[str, bytes] = {}

    def read_original(frame: SourceFrame) -> bytes:
        cached = verified_bodies.get(frame.sha256)
        if cached is not None:
            return cached
        path = private_path(root, f"lectures/{lecture.recording.key}/frames/{frame.sha256}.png")
        if (
            not path.is_file()
            or path.is_symlink()
            or path.is_junction()
            or path.stat().st_size > 64 * 1024**2
        ):
            raise CampusError(Code.STALE_RESULT, "Prepared original frame is missing or changed.")
        body = path.read_bytes()
        if read_observer is not None:
            read_observer(path, body)
        if digest(body) != frame.sha256:
            raise CampusError(Code.STALE_RESULT, "Prepared original frame is missing or changed.")
        verified_bodies[frame.sha256] = body
        return body

    grouped: dict[str, list[tuple[SourceFrame, Crop | None, str]]] = {}
    for thumbnail in lecture.images:
        candidates = by_time.get(thumbnail.captured_at_s)
        if not candidates:
            raise _mismatch_error()
        if len(candidates) == 1:
            frame = candidates[0]
            read_original(frame)
            if thumbnail.crop is None and thumbnail.sha256 == frame.sha256:
                continue
            grouped.setdefault(frame.sha256, []).append((frame, thumbnail.crop, thumbnail.sha256))
            continue
        verified = False
        for frame in candidates:
            body = read_original(frame)
            if thumbnail.crop is None and thumbnail.sha256 == frame.sha256:
                verified = True
                break
            with raster(body) as original:
                encoded, _, _ = app_frame_bytes(original, frame, thumbnail.crop)
            if digest(encoded) == thumbnail.sha256:
                verified = True
                break
        if not verified:
            raise _mismatch_error()

    if not grouped:
        return
    if len(grouped) == 1:
        frame_sha, checks = next(iter(grouped.items()))
        _verify_frame_group(verified_bodies[frame_sha], checks)
        return
    workers = min(len(grouped), os.cpu_count() or 1, 8)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_verify_frame_group, verified_bodies[frame_sha], checks)
            for frame_sha, checks in grouped.items()
        ]
        for future in futures:
            future.result()
