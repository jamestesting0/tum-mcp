"""Atomic chunk checkpoints keyed by verified audio, timing, source and model profile."""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from pydantic import Field, ValidationError, model_validator

from tum_mcp.course.project.store import confined
from tum_mcp.errors import CampusError, Code
from tum_mcp.lecture_processing.intervals import Interval, merge_intervals
from tum_mcp.lecture_processing.runtime import recognition_profile
from tum_mcp.lecture_processing.runtime_spec import selected as runtime_spec
from tum_mcp.lecture_processing.transcript_models import (
    AudioQuality,
    AudioStage,
    Passage,
    Recognition,
)
from tum_mcp.lecture_processing.transcription import analyze, passages, recognize, uncertainty
from tum_mcp.lecture_processing.validity import Validity, require_content
from tum_mcp.moodle.config import private_write
from tum_mcp.settings import Frozen


class StagedError(CampusError):
    """A campus error tagged with the audio stage that raised it."""

    def __init__(self, stage: AudioStage, error: CampusError) -> None:
        super().__init__(error.code, error.message)
        self.stage = stage


def staged[T](stage: AudioStage, call: Callable[..., T], *args: object, **kwargs: object) -> T:
    """Run one stage; an untagged failure inside it is tagged with this stage."""
    try:
        return call(*args, **kwargs)
    except StagedError:
        raise
    except CampusError as error:
        raise StagedError(stage, error) from error


# Issues that concern a whole chunk rather than one recognized segment.
CHUNK_WIDE = frozenset(
    {"language_changed", "audio_quality_or_speech_uncertain", "speech_not_recognized"}
)
# Seconds of unclear time kept on each side of a flagged segment.
PAD_S = 2.0


class Chunk(Frozen):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    interval: Interval
    quality: AudioQuality
    language: str
    model: str
    passages: tuple[Passage, ...] = Field(max_length=5000)
    issues: tuple[str, ...] = ()
    # The recording time a student cannot rely on. None in older checkpoints, which count
    # the whole chunk.
    uncertain: tuple[Interval, ...] | None = None

    @model_validator(mode="after")
    def bounded(self) -> "Chunk":
        if any(
            not self.interval.start_s
            <= passage.interval.start_s
            < passage.interval.end_s
            <= self.interval.end_s
            for passage in self.passages
        ):
            raise ValueError("Cached passages must remain inside their verified chunk.")
        if any(
            not self.interval.start_s <= span.start_s < span.end_s <= self.interval.end_s
            for span in self.uncertain or ()
        ):
            raise ValueError("Uncertain time must remain inside its verified chunk.")
        return self


def unclear(result: Recognition, span: Interval, issues: tuple[str, ...]) -> tuple[Interval, ...]:
    """Each flagged segment's time with a little padding, or the whole chunk when an issue
    concerns all of it. One repeated phrase no longer hides ten minutes of clean speech."""
    if not issues:
        return ()
    if CHUNK_WIDE.intersection(issues):
        return (span,)
    flagged = tuple(
        Interval(
            start_s=max(span.start_s, span.start_s + segment.start - PAD_S),
            end_s=min(span.end_s, span.start_s + segment.end + PAD_S),
        )
        for segment in result.segments
        if uncertainty(Recognition(language=result.language, segments=(segment,)))
    )
    return merge_intervals(flagged) or (span,)


def _checkpoint(path: Path) -> "Chunk":
    if path.stat().st_size > 8 * 1024**2:
        raise CampusError(Code.INVALID_RESPONSE, "Recognition checkpoint exceeds its bound.")
    try:
        return Chunk.model_validate_json(path.read_bytes())
    except ValidationError:
        raise CampusError(
            Code.INVALID_RESPONSE, "Recognition checkpoint is corrupt; preserve and inspect it."
        ) from None


def process_chunk(
    audio: Path,
    span: Interval,
    validity: Validity,
    directory: Path,
    source_revision: str,
    *,
    language: str = "",
) -> tuple[Chunk, bool]:
    require_content(validity)
    if not any(
        item.start_s <= span.start_s < span.end_s <= item.end_s for item in validity.eligible
    ):
        raise StagedError(
            "validate",
            CampusError(Code.SCOPE_DENIED, "Recognition chunk crosses excluded recording time."),
        )
    if audio.is_symlink() or audio.is_junction() or audio.stat().st_size > 320 * 1024**2:
        raise StagedError(
            "decode",
            CampusError(Code.INVALID_RESPONSE, "Recognition requires bounded private PCM."),
        )
    with audio.open("rb") as stream:
        audio_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    fingerprint = hashlib.sha256(
        json.dumps(
            [
                source_revision,
                audio_hash,
                span.model_dump(),
                recognition_profile(),
                runtime_spec().models,
                language,
                "pcm-v1-greedy-word-timing",
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = confined(directory, f"{fingerprint}.json")
    if path.is_file():
        previous = staged("cache", _checkpoint, path)
        if previous.fingerprint == fingerprint and previous.interval == span:
            return previous, True
    quality = staged("analyze", analyze, audio)
    result = staged("recognize", recognize, audio, quality.selected.channel, language=language)
    issues = uncertainty(result, language)
    selected = "base"
    if issues and result.language == "en" and language in {"", "en"} and not quality.uncertain:
        try:
            retry = staged(
                "recognize",
                recognize,
                audio,
                quality.selected.channel,
                model="small.en",
                language="en",
            )
            retry_issues = uncertainty(retry, "en")
            if len(retry_issues) < len(issues):
                result, issues, selected = retry, retry_issues, "small.en"
        except CampusError:
            issues += ("selective_recheck_unavailable",)
    if quality.uncertain:
        issues += ("audio_quality_or_speech_uncertain",)
    elif not result.segments:
        issues += ("speech_not_recognized",)
    chunk = Chunk(
        fingerprint=fingerprint,
        interval=span,
        quality=quality,
        language=result.language,
        model=selected,
        passages=staged("validate", passages, result, span, expected_language=language),
        issues=issues,
        uncertain=unclear(result, span, issues),
    )
    private_write(path, chunk.model_dump_json().encode())
    return chunk, False
