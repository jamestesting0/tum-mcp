"""Teaching checks on what a render actually did, from the runtime's per-beat trace, timed
against the sentences: whether each symbol was named by the end of the sentence that first
shows it, whether each item was on screen by the end of the sentence that says it, whether
each formula a beat introduces was pointed at, whether working was replaced instead of carried
forward, whether each worked line was a board step, how much of the frame the content uses,
how large each new formula is and how fast formula beats are narrated. A storyboard under the
first rules (`rules` 1) is not checked here, so earlier projects rebuild as they were."""

from statistics import median

from tum_mcp.course.media.video_content import (
    BeatTiming,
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
# Effective Typst size of each new formula: 56 keeps a digit about 11 px tall in a 390 px
# wide phone player.
MIN_MATH_SIZE = 56
# Formula narration at the chosen pace: 1.15 times the 127 words a minute of the first lab
# videos is about 146; above 165 a viewer cannot read the line, below 125 it drags.
MAX_FORMULA_WPM = 165
MIN_FORMULA_WPM = 125
# Rendered times are whole frames; an appearance this close to a sentence's end is in time.
SLACK = 0.1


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


def _deadline(timing: BeatTiming | None, moment: float) -> float:
    """The end of the sentence a viewer hears while something appears at `moment`: the
    sentence playing then, or the next one when it appears in a pause; the beat's end after
    the last sentence."""
    if timing is None:
        return float("inf")
    for cue in timing.cues:
        if moment <= cue.end + SLACK:
            return cue.end
    return timing.start + timing.duration


def teaching_issues(
    storyboard: Storyboard | ExerciseStoryboard | PatternStoryboard,
    timings: Timing,
    trace: list[dict],
    worked: frozenset[str] = frozenset(),
) -> tuple[list[dict], dict]:
    beats = {beat.key: beat for beat in storyboard.beats()}
    timed = {beat.key: beat for beat in timings.beats}
    meanings = {symbol.name: symbol.meaning for symbol in storyboard.symbols}
    owner = {item.key: beat.key for beat in storyboard.beats() for item in beat.on_screen}
    current = storyboard.rules >= 2
    issues: list[dict] = []
    named: dict[str, float] = {}
    late: set[str] = set()
    for record in trace if current else ():
        spec = beats.get(record["beat"])
        if spec is None:
            continue
        timing = timed.get(record["beat"])
        waived = spec.layout_waiver is not None
        named_at = record.get("named_at", {})
        for symbol in sorted(set(record["shown"]) - set(named)):
            shown_at = record.get("shown_at", {}).get(symbol)
            when = named_at.get(symbol)
            deadline = _deadline(timing, shown_at) if shown_at is not None else float("inf")
            if when is not None and when <= deadline + SLACK:
                continue
            late.add(symbol)
            issues.append(
                _issue(
                    record,
                    "symbols.introduced",
                    f"'{symbol}' ({meanings.get(symbol, '?')}) is on screen "
                    + (
                        "and named only after the sentence that shows it ends"
                        if when
                        else "and never named"
                    )
                    + "; call self.name(formula, symbol) or show a self.legend during that "
                    "sentence",
                    waived,
                )
            )
        for symbol in set(record["shown"]) | set(named_at):
            named.setdefault(symbol, named_at.get(symbol, 0.0))
        appear = record.get("appear", {})
        for item in spec.on_screen:
            if item.cue is None or timing is None or item.cue > len(timing.cues):
                continue
            end = timing.cues[item.cue - 1].end
            seen = appear.get(item.key)
            if seen is None or seen > end + SLACK:
                issues.append(
                    _issue(
                        record,
                        "cue.unshown" if seen is None else "cue.late",
                        f"'{item.key}' is said in sentence {item.cue} but "
                        + (
                            "never shown in this beat"
                            if seen is None
                            else f"appears {seen - end:.1f} s after that sentence ends"
                        )
                        + "; show it while the sentence is spoken (self.cue)",
                        waived,
                    )
                )
        for key in sorted(k for k in worked if owner.get(k) == record["beat"]):
            if key not in record.get("steps", ()):
                issues.append(
                    _issue(
                        record,
                        "working.board",
                        f"'{key}' is a worked line of the source but was not shown as a board "
                        "step in this beat; show it with board.step",
                        waived,
                    )
                )
        # A predict beat holds the screen still after asking, so the viewer can work it out.
        if spec.predict and timing is not None and timing.cues:
            asked = timing.cues[-1].end + SLACK
            if any(b > asked for a, b in record.get("plays", ())):
                issues.append(
                    _issue(
                        record,
                        "predict.hold",
                        "something moves during the pause after the question; keep the givens "
                        "still and show the step in the next beat",
                        waived,
                    )
                )
        # The board shows the worked lines in the order the source works them.
        expected = [
            item.key for item in spec.on_screen if item.key in worked and owner.get(item.key)
        ]
        stepped = [key for key in record.get("steps", ()) if key in expected]
        if stepped != [key for key in expected if key in stepped]:
            issues.append(
                _issue(
                    record,
                    "working.order",
                    f"board steps ran {', '.join(stepped)}; show the worked lines in the "
                    f"source's order ({', '.join(expected)})",
                    waived,
                )
            )
        if record["kind"] not in FOCUS:
            continue
        # Temporal contiguity, sentence by sentence: a lab video said "the denominator squares
        # to eight" over a finished formula. Each sentence of a working beat shows its step,
        # or points at it, while it is spoken.
        plays = record.get("plays")
        if plays is not None and timing is not None and record["math"]:
            still = [
                str(number)
                for number, cue in enumerate(timing.cues, 1)
                if not any(a < cue.end - SLACK and b > cue.start + SLACK for a, b in plays)
            ]
            if still:
                issues.append(
                    _issue(
                        record,
                        "cue.static",
                        f"nothing on screen changes or is pointed at during sentence(s) "
                        f"{', '.join(still)}; show what each sentence says while it is said "
                        "(self.cue with a step, a highlight or a name)",
                        waived,
                    )
                )
        introduced = record.get("introduced", {})
        static = sorted(set(introduced) - set(record.get("acted", ())))
        if static:
            issues.append(
                _issue(
                    record,
                    "visual.formula_static",
                    f"{', '.join(static[:4])}{' ...' if len(static) > 4 else ''}: shown whole "
                    "and nothing in it is pointed at; mark the terms the narration uses "
                    "(self.name, self.part with a highlight, a board step, a transform from the "
                    "line before, or an arrow or box beside it)",
                    waived,
                )
            )
        if record["replaced"]:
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
        small = sorted(key for key, size in introduced.items() if size < MIN_MATH_SIZE)
        if small or (record["math"] and not introduced and record["math_size"] < MIN_MATH_SIZE):
            sizes = ", ".join(f"{key} {introduced[key]:.0f} pt" for key in small[:4])
            issues.append(
                _issue(
                    record,
                    "layout.viewing_size",
                    (sizes or f"the largest formula is {record['math_size']:.0f} pt")
                    + f"; use at least {MIN_MATH_SIZE} so it stays readable on a phone, and "
                    "split long lines",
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
        if (
            current
            and not timings.silent
            and words >= 12
            and not (MIN_FORMULA_WPM <= rate <= MAX_FORMULA_WPM)
        ):
            record = {"chapter": beat_timing.chapter, "beat": beat_timing.key}
            issues.append(
                _issue(
                    record,
                    "pace.formula",
                    f"narration over formulas runs at {rate:.0f} words a minute; set the voice "
                    f"profile's speed so it runs at {MIN_FORMULA_WPM} to {MAX_FORMULA_WPM}",
                    False,
                )
            )
    focus = [r for r in trace if r["kind"] in FOCUS and r["math"]]
    shown = {s for r in trace for s in r["shown"]}
    summary = {
        "rules": storyboard.rules,
        "formula_beats": len(focus),
        "formula_beats_pointed": sum(
            1 for r in focus if not set(r.get("introduced", {})) - set(r.get("acted", ()))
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
