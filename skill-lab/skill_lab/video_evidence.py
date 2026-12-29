"""Checks shared by the private video judges. An invalid session has no score."""

import math
import re
from collections.abc import Collection, Sequence
from pathlib import Path


class Unmeasured(ValueError):
    """Keep the original attempt and retry this evaluation only."""


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def verdict(session: dict) -> dict:
    response = session.get("verdict")
    if session.get("error") or not isinstance(response, dict) or not response:
        raise Unmeasured("Judge failed or returned no verdict.")
    return response


def rows(session: dict, expected: Collection[str], field: str = "items") -> dict[str, dict]:
    items = verdict(session).get(field)
    if not expected or not isinstance(items, list):
        raise Unmeasured(f"Missing questions or {field}.")
    keyed = {}
    for item in items:
        if not isinstance(item, dict) or not _text(key := item.get("id")) or key in keyed:
            raise Unmeasured(f"Invalid or duplicate entry in {field}.")
        keyed[key] = item
    if set(keyed) != set(expected) or len(expected) != len(keyed):
        raise Unmeasured(f"Expected one verdict for each requested item in {field}.")
    return keyed


def pause(mapping: dict[str, str], first: dict, second: dict) -> dict:
    one = rows(first, mapping)
    two = rows(second, mapping)
    findings = []
    blocked = []
    source = []
    disputes = []
    for key, beat in sorted(mapping.items(), key=lambda pair: pair[1]):
        a, b = one[key], two[key]
        row = {"beat": beat, "item": key}
        for name in ("named", "meaning", "traced"):
            part = a.get(name)
            if (
                not isinstance(part, dict)
                or part.get("verdict") not in ("clear", "partial", "cannot tell")
                or not _text(part.get("answer"))
            ):
                raise Unmeasured(f"{key} lacks a supported {name} decision.")
            row[name] = part["verdict"]
        op, origin = b.get("operation"), b.get("lost_in")
        if (
            op not in ("shown", "partial", "missing", "wrong")
            or not _text(b.get("why"))
            or origin not in ("video", "source", None)
            or (op in ("partial", "missing") and origin is None)
            or "error" not in b
            or (b["error"] is not None and not _text(b["error"]))
        ):
            raise Unmeasured(f"{key} lacks a valid operation verdict.")
        if (
            "cannot tell" in row.values()
            or op == "wrong"
            or (op == "missing" and origin != "source")
        ):
            blocked.append(beat)
        # A reviewer may report an error in the prepared source while explicitly
        # confirming the video is correct. Keep that ambiguity out of pass/fail.
        if b["error"] and op != "wrong":
            disputes.append(beat)
        if origin == "source" and op in ("partial", "missing"):
            source.append(beat)
        findings.append(
            dict(
                row,
                operation=op,
                lost_in=origin,
                error=b["error"],
                likely_error=a.get("likely_error"),
                why=b["why"],
            )
        )
    return {
        "items": findings,
        "blocking": blocked,
        "source_findings": source,
        "adjudicate": disputes,
        "pass": False if blocked else None if disputes else True,
        "overall": verdict(second).get("overall"),
        "sessions": [{k: v for k, v in s.items() if k != "verdict"} for s in (first, second)],
    }


def viewer(session: dict, beats: Collection[str]) -> list[dict]:
    result = verdict(session)
    gaps = result.get("gaps")
    if (
        not beats
        or not isinstance(gaps, list)
        or result.get("follow") not in ("yes", "partly", "no")
        or not _text(result.get("overall"))
    ):
        raise Unmeasured("Incomplete newcomer verdict.")
    for gap in gaps:
        if (
            not isinstance(gap, dict)
            or not _text(gap.get("beat"))
            or gap["beat"] not in beats
            or gap.get("kind") not in ("unexplained", "stated", "late")
            or not all(_text(gap.get(k)) for k in ("term", "why"))
        ):
            raise Unmeasured("Invalid newcomer finding.")
    return gaps


def answers(session: dict, expected: Collection[str]) -> dict[str, dict]:
    keyed = rows(session, expected, "answers")
    for key, item in keyed.items():
        value = item.get("answer")
        if type(value) not in (int, float) and not _text(value):
            raise Unmeasured(f"{key} lacks an answer. Use 'cannot' for a failed attempt.")
    return keyed


def require_frames(frames: Sequence[Path]) -> None:
    if not frames or any(not f.is_file() or not f.stat().st_size for f in frames):
        raise Unmeasured("Missing frame evidence.")


def long_takes(timing: dict, *, seconds: float = 10) -> list[dict]:
    """Find listening windows in a measured timing.json, longest first.

    Use recording boundaries. A caption break may split one long delivery,
    and a prediction hold can make a short cue look long at beat level.
    """

    def finite(value: object) -> bool:
        return type(value) in (int, float) and math.isfinite(value)

    if not finite(seconds) or seconds <= 0:
        raise ValueError("Choose a positive duration in seconds.")
    total = timing.get("total")
    if not finite(total) or not _text(timing.get("voice")) or timing["voice"] == "silent":
        raise Unmeasured("Use the narrated run's timing.json.")
    windows = []
    previous = 0
    for beat in timing.get("beats", []):
        for index, cue in enumerate(beat.get("cues", []), 1):
            start, end = cue.get("start"), cue.get("end")
            if not (
                _text(beat.get("key"))
                and _text(cue.get("audio"))
                and finite(start)
                and finite(end)
                and previous <= start < end <= total
            ):
                raise Unmeasured("Incomplete or overlapping recording times.")
            if round(end - start, 3) > seconds:
                windows.append(dict(beat=beat["key"], sentence=index, start=start, end=end))
            previous = end
    if not previous:
        raise Unmeasured("No recorded sentences.")
    return sorted(windows, key=lambda w: w["end"] - w["start"], reverse=True)


def operation_mean(expected: Collection[str], scores: dict[str, int]) -> float:
    """An omitted decision scores zero. An unrecognised key needs adjudication."""
    if not expected or len(set(expected)) != len(expected) or set(scores).difference(expected):
        raise Unmeasured("Invalid decision key.")
    if any(type(s) is not int or not 0 <= s <= 2 for s in scores.values()):
        raise Unmeasured("Operation scores must be 0, 1 or 2.")
    return sum(scores.values()) / len(expected)


def missing_screen_values(before: Sequence[dict], after: Sequence[dict]) -> list[str]:
    """Flag numeric details lost in a rewrite of the same operation, for human review.

    Compare matched beats as a group. A changed representation may still teach the
    same number. Presence alone proves neither its meaning nor its visibility.
    """

    def values(beats: Sequence[dict]) -> set[str]:
        found = set()
        for beat in beats:
            for item in beat.get("on_screen", []):
                if item["kind"] == "number":
                    text = f"{item['value']:.{item.get('decimals', 0)}f}"
                else:
                    text = item.get("text") or item.get("typst") or item.get("code") or ""
                for match in re.finditer(r"(?<![\w.])\d+(?:\.\d+)?(?!\w)", text):
                    # Preserve a leading sign in a cell, result or factor. Spacing in
                    # subtraction (k-1 vs k - 1) must not change the inventory.
                    prefix = text[: match.start()].rstrip()
                    value = match.group()
                    if prefix.endswith(("-", "−")):
                        left = prefix[:-1].rstrip()
                        if not left or left[-1] in "([{=,:;|^+*/<>":
                            value = "-" + value
                    found.add(value)
        return found

    return sorted(values(before) - values(after))
