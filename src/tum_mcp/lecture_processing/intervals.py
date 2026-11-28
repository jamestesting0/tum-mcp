"""Finite recording times and intervals for TUM-Live, lecture processing and evidence."""

from typing import Annotated

from pydantic import Field, FiniteFloat, model_validator

from tum_mcp.settings import Frozen

Seconds = Annotated[FiniteFloat, Field(ge=0, le=28800)]


class SilenceMarker(Frozen):
    start: Seconds
    end: Seconds


class Interval(Frozen):
    start_s: Seconds
    end_s: Seconds

    @model_validator(mode="after")
    def increasing(self) -> "Interval":
        if self.end_s <= self.start_s:
            raise ValueError("Recording intervals must have positive duration.")
        return self


def merge_intervals(intervals: tuple[Interval, ...]) -> tuple[Interval, ...]:
    result: list[Interval] = []
    for span in sorted(intervals, key=lambda item: item.start_s):
        if result and span.start_s <= result[-1].end_s:
            result[-1] = Interval(
                start_s=result[-1].start_s, end_s=max(result[-1].end_s, span.end_s)
            )
        else:
            result.append(span)
    return tuple(result)


def distinct_intervals(intervals: tuple[Interval, ...]) -> None:
    if any(a.end_s > b.start_s for a, b in zip(intervals, intervals[1:], strict=False)):
        raise ValueError("Coverage intervals must be ordered and disjoint.")
