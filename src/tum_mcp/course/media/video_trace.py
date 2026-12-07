"""Teaching checks on what a render actually did, from the runtime's per-beat trace: whether
each symbol was named before it was used, whether a beat that works with formulas pointed at
anything, whether working was replaced instead of carried forward, how much of the frame the
content uses, how large the mathematics is and how fast formula beats are narrated."""

from statistics import median

from tum_mcp.course.media.video_content import (
    ExerciseStoryboard,
    PatternStoryboard,
    Storyboard,
    Timing,
    reads_math,
)

# Beats where the viewer must follow an operation rather than hear an orientation.
FOCUS = frozenset({"mechanism", "instance", "work", "verify", "step", "case", "example"})
# Content box share of the frame; the followable reference scenes used 40-65 %.
MIN_FILL = 0.3
# Effective Typst size of the largest formula: 56 keeps a digit about 11 px tall in a
# 390 px wide phone player.
MIN_MATH_SIZE = 56
# Formula narration needs time to read; the published videos ran at 160-170 words a minute.
MAX_FORMULA_WPM = 145


def _issue(beat: dict, rule: str, detail: str, waived: bool) -> dict:
    # A beat's layout waiver excuses layout only; a teaching finding is never waived.
    waived = waived and rule.startswith("layout.")
    return {
        "chapter": beat["chapter"],
        "beat": beat["beat"],
        "rule": rule + (".waived" if waived else ""),
        "detail": detail,
        "time": "",
    }


def teaching_issues(
    storyboard: Storyboard | ExerciseStoryboard | PatternStoryboard,
    timings: Timing,
    trace: list[dict],
) -> tuple[list[dict], dict]:
    beats = {beat.key: beat for beat in storyboard.beats()}
    meanings = {symbol.name: symbol.meaning for symbol in storyboard.symbols}
    issues: list[dict] = []
    named: set[str] = set()
    late: set[str] = set()
    for record in trace:
        spec = beats.get(record["beat"])
        if spec is None:
            continue
        waived = spec.layout_waiver is not None
        unnamed = sorted(set(record["shown"]) - named - set(record["named"]))
        late |= set(unnamed)
        for symbol in unnamed:
            issues.append(
                _issue(
                    record,
                    "symbols.introduced",
                    f"'{symbol}' ({meanings.get(symbol, '?')}) is used before it is named; "
                    "call self.name(formula, symbol) or show a self.legend the first time",
                    waived,
                )
            )
        named |= set(record["shown"]) | set(record["named"])
        if record["kind"] not in FOCUS:
            continue
        pointed = record["part_action"] or record["named"] or record["drawing"]
        if record["math"] and not pointed:
            issues.append(
                _issue(
                    record,
                    "visual.formula_static",
                    "the beat shows whole formulas and nothing in them is pointed at; mark the "
                    "terms the narration uses (self.name, self.part with a highlight, or a "
                    "board step that carries them)",
                    waived,
                )
            )
        # A diagram on screen does not carry a formula's terms into the next line.
        if record["replaced"] and not record["board"]:
            issues.append(
                _issue(
                    record,
                    "visual.replaced_working",
                    f"a formula was replaced {record['replaced']} time(s) without carrying "
                    "its terms; keep earlier lines with self.board() or transform one line "
                    "into the next",
                    waived,
                )
            )
        if record["fill"] < MIN_FILL:
            issues.append(
                _issue(
                    record,
                    "layout.fill",
                    f"content covers {record['fill']:.0%} of the frame; make the working "
                    "or diagram larger",
                    waived,
                )
            )
        if record["math"] and record["math_size"] < MIN_MATH_SIZE:
            issues.append(
                _issue(
                    record,
                    "layout.viewing_size",
                    f"the largest formula is {record['math_size']:.0f} pt; use at least "
                    f"{MIN_MATH_SIZE} so it stays readable on a phone, and split long lines",
                    waived,
                )
            )
    pace: list[float] = []
    for beat_timing in timings.beats:
        spec = beats.get(beat_timing.key)
        if spec is None or not reads_math(spec) or not beat_timing.cues:
            continue
        words = sum(len(cue.text.split()) for cue in beat_timing.cues)
        seconds = sum(cue.end - cue.start for cue in beat_timing.cues)
        if seconds <= 0:
            continue
        rate = words / seconds * 60
        pace.append(rate)
        if rate > MAX_FORMULA_WPM and not timings.silent:
            record = {"chapter": beat_timing.chapter, "beat": beat_timing.key}
            issues.append(
                _issue(
                    record,
                    "pace.formula",
                    f"narration over formulas runs at {rate:.0f} words a minute; slow the "
                    f"voice (profile speed) to at most {MAX_FORMULA_WPM}",
                    spec.layout_waiver is not None,
                )
            )
    focus = [r for r in trace if r["kind"] in FOCUS and r["math"]]
    shown = {s for r in trace for s in r["shown"]}
    summary = {
        "formula_beats": len(focus),
        "formula_beats_pointed": sum(
            1 for r in focus if r["part_action"] or r["named"] or r["drawing"]
        ),
        "symbols_shown": len(shown),
        "symbols_named_first": len(shown - late),
        "median_fill": round(median([r["fill"] for r in trace if r["kind"] in FOCUS]), 3)
        if any(r["kind"] in FOCUS for r in trace)
        else None,
        "formula_words_per_minute": round(median(pace)) if pace else None,
        "flags": {},
    }
    for issue in issues:
        summary["flags"].setdefault(issue["rule"].removesuffix(".waived"), []).append(issue["beat"])
    return issues, summary
