"""Join complete local fragments in one timestamp period to preserve AAC boundaries."""

import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from tum_mcp.errors import CampusError, Code
from tum_mcp.lecture_processing.decoding import LocalInput, copy_verified
from tum_mcp.lecture_processing.media import AcquiredSegment


def periods(segments: tuple[AcquiredSegment, ...]) -> tuple[tuple[AcquiredSegment, ...], ...]:
    result: list[list[AcquiredSegment]] = []
    for item in segments:
        if (
            not result
            or result[-1][-1].segment.discontinuity != item.segment.discontinuity
            or result[-1][-1].initialization_sha256 != item.initialization_sha256
        ):
            result.append([])
        result[-1].append(item)
    return tuple(tuple(group) for group in result)


@contextmanager
def joined_input(segments: tuple[AcquiredSegment, ...], directory: Path) -> Iterator[LocalInput]:
    if not segments:
        raise CampusError(Code.INVALID_RESPONSE, "Audio period contains no segments.")
    first = segments[0]
    if first.initialization is not None and (
        first.initialization.is_symlink() or first.initialization.is_junction()
    ):
        raise CampusError(Code.WORKSPACE_CONFLICT, "Symbolic media paths are disabled.")
    for item in segments:
        if item.path.is_symlink() or item.path.is_junction():
            raise CampusError(Code.WORKSPACE_CONFLICT, "Symbolic media paths are disabled.")
    total = sum(item.path.stat().st_size for item in segments)
    if first.initialization is not None:
        total += first.initialization.stat().st_size
    if total > 512 * 1024**2:
        raise CampusError(
            Code.CAPABILITY_UNSUPPORTED, "One audio period exceeds the 512 MiB working bound."
        )
    with tempfile.TemporaryDirectory(prefix="input-", dir=directory) as folder:
        path = Path(folder) / ("audio.mp4" if first.initialization else "audio.ts")
        try:
            with path.open("wb") as output:
                if first.initialization is not None:
                    copy_verified(first.initialization, first.initialization_sha256, output)
                for item in segments:
                    copy_verified(item.path, item.sha256, output)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        yield LocalInput(path=path, format="mov" if first.initialization else "mpegts")
