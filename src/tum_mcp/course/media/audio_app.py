"""Published audio for the local course app: the track index and the playlist download."""

import io
import re
import shutil
import zipfile
from pathlib import Path

from tum_mcp.course.media.audio import AudioChapters, AudioManifest, AudioPlan, AudioReceipt
from tum_mcp.course.media.video_project import _read
from tum_mcp.course.project.store import confined
from tum_mcp.errors import CampusError, Code

BLOCK = re.compile(r"blocks\[(\d+)\]")


def _ordered_receipts(
    root: Path, manifest: AudioManifest, *, strict_plan: bool = False
) -> list[AudioReceipt]:
    """One unified track order across local app, hosted export, M3U, and downloadable ZIP.

    When `audio/plan.json` exists, return ONLY active entries in `plan.category_order`
    (retired tracks stay on disk for recovery and are never played or exported). Use legacy
    stem sorting only when no plan file exists at all.
    """
    plan_path = confined(root, "audio/plan.json")
    if plan_path.exists():
        try:
            plan = _read(plan_path, AudioPlan, limit=4 * 1024**2)
        except (CampusError, OSError):
            if strict_plan:
                raise
            return []
        if plan is None:
            return []
        return [
            manifest.categories[key] for key in plan.category_order if key in manifest.categories
        ]
    return sorted(manifest.categories.values(), key=lambda r: r.stem)


def _published(root: Path, *, strict_plan: bool = False) -> list[tuple[AudioReceipt, Path]]:
    try:
        manifest = _read(confined(root, "audio/manifest.json"), AudioManifest, limit=4 * 1024**2)
    except (CampusError, OSError):
        if strict_plan:
            raise
        return []
    if manifest is None:
        return []
    tracks = []
    for receipt in _ordered_receipts(root, manifest, strict_plan=strict_plan):
        try:
            path = confined(root, f"audio/{receipt.track.path}")
            present = path.is_file() and not path.is_symlink()
            present = present and path.stat().st_size == receipt.track.size
        except (CampusError, OSError):
            present = False
        if present:
            tracks.append((receipt, path))
    return tracks


def _chapters(root: Path, receipt: AudioReceipt) -> list[dict]:
    try:
        bounds = _read(confined(root, f"audio/{receipt.chapters.path}"), AudioChapters)
    except (CampusError, OSError):
        bounds = None
    chapters = []
    for bound in bounds.root if bounds else ():
        recall: list[dict] = []
        for item in receipt.coverage:
            if item.chapter != bound.key or item.mode == "missing":
                continue
            if item.kind in {"concept", "pattern"}:
                target = {"kind": item.kind, "key": item.unit}
            elif item.kind == "exercise":
                target = {"kind": "exercise", "set": item.set, "key": item.unit}
            elif receipt.mode == "preview" and item.locator.kind == "objective":
                target = {"kind": "unit", "unit": item.unit}
            elif item.locator.kind == "block" and (match := BLOCK.fullmatch(item.locator.ref)):
                target = {"kind": "block", "unit": item.unit, "index": int(match[1])}
            else:
                continue
            if target not in recall:
                recall.append(target)
        chapters.append(
            {
                "key": bound.key,
                "title": bound.title,
                "start": bound.start,
                "end": bound.end,
                "recall": recall,
            }
        )
    return chapters


def _sentences(root: Path, receipt: AudioReceipt) -> list[dict]:
    # Use the shared verified timeline reader so v2 tracks verify timeline_sha256 + bounds.
    from tum_mcp.course.media.audio_project import read_verified_timeline

    try:
        timeline = read_verified_timeline(root, receipt)
        return [
            {key: sentence[key] for key in ("chapter", "text", "start", "end")}
            for sentence in timeline["sentences"]
        ]
    except (CampusError, OSError, ValueError, KeyError, TypeError):
        return []


def _shelf(receipt: AudioReceipt) -> str:
    if receipt.mode == "study":
        return "study"
    if receipt.mode == "revision":
        return "exam"
    if receipt.mode == "walkthrough":
        return "exercises"
    kinds = {unit.kind for unit in receipt.units}
    if kinds & {"concept", "pattern"}:
        return "exam"
    return "exercises" if "exercise" in kinds else "study"


def preview_index(root: Path, *, strict_plan: bool = False) -> dict:
    """Published active tracks whose files are present, in plan order."""
    tracks = []
    for receipt, _ in _published(root, strict_plan=strict_plan):
        entry: dict = {
            "key": receipt.key,
            "stem": receipt.stem,
            "title": receipt.title,
            "kind": _shelf(receipt),
            "duration": receipt.duration,
            "track": f"audio/{receipt.track.path}",
            "script": f"audio/{receipt.script.path}",
            "revision": receipt.track.sha256[:16],
            "provider": receipt.voice.provider,
            "chapters": _chapters(root, receipt),
            "sentences": _sentences(root, receipt),
        }
        if receipt.mode is not None:
            entry["mode"] = receipt.mode
        if receipt.series is not None:
            entry["series"] = receipt.series.model_dump(mode="json")
        if receipt.concepts:
            entry["concepts"] = [c.model_dump(mode="json") for c in receipt.concepts]
        tracks.append(entry)
    return {"tracks": tracks}


def _clock(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def _member(name: str) -> zipfile.ZipInfo:
    # Fixed ZIP epoch, platform and permissions keep exports identical across checkouts.
    member = zipfile.ZipInfo(name)
    member.create_system = 3
    member.external_attr = 0o100644 << 16
    return member


def playlist_zip(root: Path, *, strict_plan: bool = True) -> tuple[str, bytes]:
    from tum_mcp.course.project.store import load_state

    tracks = _published(root, strict_plan=strict_plan)
    if not tracks:
        raise CampusError(Code.ACTION_REQUIRED, "No published audio tracks.")
    return _archive(load_state(root).course, tracks)


def hosted_playlists(root: Path, limit: int) -> list[tuple[str, bytes]]:
    from tum_mcp.course.project.store import load_state

    course = load_state(root).course
    tracks = _published(root, strict_plan=True)
    groups = []
    batch = []
    size = 0
    for item in tracks:
        length = item[1].stat().st_size
        # Stored ZIP members have no compression. Account for the directory, names
        # and per-volume text without reading any track into a candidate archive.
        if (
            batch
            and size + length + len(_archive(course, [*batch, item], headers_only=True)[1]) > limit
        ):
            groups.append(batch)
            batch = []
            size = 0
        if not batch and length + len(_archive(course, [item], headers_only=True)[1]) > limit:
            raise CampusError(
                Code.ACTION_REQUIRED,
                f"{item[1].name} cannot fit in one hosted audio volume. Split the track.",
            )
        batch.append(item)
        size += length
    if batch:
        groups.append(batch)
    return [_archive(course, group) for group in groups]


def _archive(
    course, tracks: list[tuple[AudioReceipt, Path]], *, headers_only: bool = False
) -> tuple[str, bytes]:
    title = getattr(course, "title", None) or course.key
    name = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-") or "course"
    playlist = ["#EXTM3U"]
    readme = [f"{title}: audio notes", ""]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for receipt, path in tracks:
            if headers_only:
                archive.writestr(_member(path.name), b"")
            else:
                with path.open("rb") as source, archive.open(_member(path.name), "w") as target:
                    shutil.copyfileobj(source, target)
            playlist += [f"#EXTINF:{round(receipt.duration)},{receipt.title}", path.name]
            readme.append(f"{path.name}  {receipt.title} ({_clock(receipt.duration)})")
        voice = tracks[0][0].voice
        made = "synthesized locally" if voice.route.startswith("local") else f"via {voice.route}"
        readme += [
            "",
            "Each track has chapters; open playlist.m3u to play them in order.",
            f"Narration: {voice.provider} voice {voice.voice}, {made}.",
        ]
        archive.writestr(_member("playlist.m3u"), "\n".join(playlist) + "\n")
        archive.writestr(_member("README.txt"), "\n".join(readme) + "\n")
    return f"{name}-audio-notes.zip", buffer.getvalue()
