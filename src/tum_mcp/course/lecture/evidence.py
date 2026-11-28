"""Finite recording-time evidence and honest coverage for lecture preparation."""

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, model_validator

from tum_mcp.course.project.models import Digest, Key
from tum_mcp.lecture_processing.intervals import (
    Interval,
    Seconds,
    distinct_intervals,
    merge_intervals,
)
from tum_mcp.settings import Frozen

# Longest edge of a highlight thumbnail: legible slide titles at card size, small enough
# that a thumbnail on every highlight still fits a hosted export.
THUMBNAIL_EDGE = 960


class Recording(Frozen):
    course_slug: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
    course_id: int = Field(gt=0)
    recording_id: int = Field(gt=0)
    recorded_on: date
    duration_s: Seconds = Field(gt=0)
    synthetic: bool = False

    @property
    def key(self) -> str:
        return f"live-{self.course_id}-{self.recording_id}"


class LectureCoverage(Frozen):
    status: Literal["complete", "partial"]
    eligible: tuple[Interval, ...] = Field(min_length=1, max_length=3000)
    processed: tuple[Interval, ...] = Field(default=(), max_length=3000)
    excluded: tuple[Interval, ...] = Field(default=(), max_length=3000)
    missing: tuple[Interval, ...] = Field(default=(), max_length=3000)
    uncertain: tuple[Interval, ...] = Field(default=(), max_length=3000)
    reviewed: bool = False

    @model_validator(mode="after")
    def partition(self) -> "LectureCoverage":
        for collection in (
            self.eligible,
            self.processed,
            self.excluded,
            self.missing,
            self.uncertain,
        ):
            distinct_intervals(collection)
        distinct_intervals(tuple(sorted(self.processed + self.missing, key=lambda x: x.start_s)))
        if merge_intervals(self.processed + self.missing) != merge_intervals(self.eligible):
            raise ValueError("Processed and missing intervals must partition eligible time.")
        distinct_intervals(tuple(sorted(self.eligible + self.excluded, key=lambda x: x.start_s)))
        for span in self.uncertain:
            if not any(
                item.start_s <= span.start_s < span.end_s <= item.end_s
                for item in merge_intervals(self.processed)
            ):
                raise ValueError("Uncertainty must annotate processed evidence.")
        if self.status == "complete" and (self.missing or self.uncertain or not self.reviewed):
            raise ValueError("Complete notes require full coverage and completed semantic review.")
        return self


class Evidence(Frozen):
    key: Key
    source_key: Key
    source_sha256: Digest
    kind: Literal["subtitle", "asr", "frame"]
    recording_id: int = Field(gt=0)
    interval: Interval
    reviewed: bool = False
    uncertainty: str = Field(default="", max_length=1000)


class Crop(Frozen):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    original_width: int = Field(gt=0, le=16000)
    original_height: int = Field(gt=0, le=16000)
    original_sha256: Digest

    @model_validator(mode="after")
    def fits(self) -> "Crop":
        if (
            self.x + self.width > self.original_width
            or self.y + self.height > self.original_height
            or self.original_width * self.original_height > 16_000_000
        ):
            raise ValueError("Crop must fit its verified original image.")
        return self


class Thumbnail(Frozen):
    """A measured recording frame beside its highlight; decorative, so no alt or caption."""

    evidence: Key
    sha256: Digest
    asset: Annotated[str, Field(pattern=r"^lecture-assets/[a-f0-9]{64}\.(jpg|png|webp)$")]
    width: int = Field(gt=0, le=THUMBNAIL_EDGE)
    height: int = Field(gt=0, le=THUMBNAIL_EDGE)
    captured_at_s: Seconds
    crop: Crop | None = None

    @model_validator(mode="after")
    def safe_asset(self) -> "Thumbnail":
        if self.asset.split("/")[-1].split(".")[0] != self.sha256:
            raise ValueError("Thumbnail path and hash do not match.")
        return self
