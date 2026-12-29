"""Scene helpers for Video Notes: beat timing, storyboard text and layout checks."""

import json
import math
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from manim import (
    DL,
    DOWN,
    DR,
    LEFT,
    PURE_YELLOW,
    RIGHT,
    UL,
    UP,
    UR,
    Animation,
    AnimationGroup,
    Create,
    Dot,
    FadeIn,
    FadeOut,
    Indicate,
    Line,
    MathTex,
    MathTypst,
    Mobject,
    Rectangle,
    Scene,
    Succession,
    SVGMobject,
    Typst,
    VectorizedPoint,
    VGroup,
    config,
)
from manim.utils.rate_functions import smooth, squish_rate_func

from vnotes import parts, style


class _Formula(MathTypst):
    def __init__(self, expression: str, **kwargs: Any) -> None:
        code, self._powers = parts.grouped_powers(expression)
        super().__init__(code, **kwargs)

    def select(self, key: str | int) -> VGroup:
        group = super().select(key)
        if isinstance(key, str) and key in self._powers:
            group.remove(*super().select(self._powers[key]))
        return group


class VideoNotesError(Exception):
    pass


@dataclass
class Context:
    storyboard: dict[str, Any]
    timing: dict[str, Any]
    style: dict[str, Any]
    fonts: Path
    assets: Path
    issues: list[dict[str, str]] = field(default_factory=list)
    # One record per played beat: what it showed, named, pointed at and replaced.
    trace: list[dict[str, Any]] = field(default_factory=list)


CONTEXT: Context | None = None


def configure(run: Path, fonts: Path) -> Context:
    global CONTEXT
    CONTEXT = Context(
        storyboard=json.loads((run / "storyboard.json").read_text(encoding="utf-8")),
        timing=json.loads((run / "timing.json").read_text(encoding="utf-8")),
        style=json.loads((run / "style.json").read_text(encoding="utf-8")),
        fonts=fonts,
        assets=run / "assets",
    )
    return CONTEXT


def _context() -> Context:
    if CONTEXT is None:
        raise VideoNotesError("Render scenes through tum-mcp video-notes render.")
    return CONTEXT


def _rows(glyphs: list[Mobject]) -> list[VGroup]:
    """Group glyph paths into text rows, top to bottom, by gaps in their vertical centres."""
    if not glyphs:
        return []
    ordered = sorted(glyphs, key=lambda glyph: -glyph.get_center()[1])
    heights = sorted(glyph.height for glyph in ordered)
    gap = 0.6 * heights[len(heights) // 2]
    rows = [[ordered[0]]]
    for glyph in ordered[1:]:
        if rows[-1][-1].get_center()[1] - glyph.get_center()[1] > gap:
            rows.append([])
        rows[-1].append(glyph)
    return [VGroup(*row) for row in rows]


@lru_cache(maxsize=256)
def _bezier_basis(steps: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    t = np.linspace(0, 1, steps + 1)[:, None]
    u = 1 - t
    return u**3, 3 * u * u * t, 3 * u * t * t, t**3


def _along(points: np.ndarray) -> np.ndarray:
    """Points along a path of cubic Bezier segments, about every 0.04 units, so a line through
    even a small label is found: five points a segment missed a ½ set on a 1.5-unit arrow."""
    count = len(points) // 4 * 4
    if not count:
        return points
    segments = points[:count].reshape(-1, 4, 3)
    length = np.linalg.norm(np.diff(segments, axis=1), axis=2).sum(axis=1)
    found = []
    for (p0, p1, p2, p3), size in zip(segments, length, strict=True):
        steps = int(min(200, max(4, math.ceil(size / 0.04))))
        b0, b1, b2, b3 = _bezier_basis(steps)
        found.append(b0 * p0 + b1 * p1 + b2 * p2 + b3 * p3)
    return np.concatenate(found)


def _crosses_text(points: np.ndarray, box: tuple[float, float, float, float]) -> bool:
    left, right, bottom, top = box
    dx, dy = (right - left) * 0.15, (top - bottom) * 0.2
    return bool(
        (
            (points[:, 0] > left + dx)
            & (points[:, 0] < right - dx)
            & (points[:, 1] > bottom + dy)
            & (points[:, 1] < top - dy)
        ).any()
    )


def _stroked(mobject: Mobject) -> bool:
    """Whether a leaf draws a visible line (images and plain points have no stroke)."""
    try:
        return mobject.get_stroke_opacity() > 0.05 and mobject.get_stroke_width() > 0
    except (AttributeError, ValueError, IndexError):
        return False


def _run_time(animations: tuple[Any, ...], kwargs: dict[str, Any]) -> float:
    if "run_time" in kwargs:
        return float(kwargs["run_time"])
    return max(float(getattr(a, "run_time", 1.0)) for a in animations)


def _reveal_before_highlight(animations: tuple[Any, ...]) -> tuple[Any, ...]:
    """Indicate restores the opacity it sees at begin(). During FadeIn that is
    zero. Start the pulse after its own reveal, keeping the same play budget."""
    if len(animations) < 2:
        return animations
    pulses = [a for a in animations if isinstance(a, Indicate)]
    if not pulses:
        return animations
    result = list(animations)
    for fade in animations:
        if not isinstance(fade, FadeIn):
            continue
        family = set(fade.mobject.get_family())
        # A selection can be a new group around the original glyphs.
        together = []
        for pulse in pulses:
            glyphs = pulse.mobject.family_members_with_points()
            if glyphs and family.issuperset(glyphs):
                together.append(pulse)
        if together:
            highlight = together[0] if len(together) == 1 else AnimationGroup(*together)
            result[result.index(fade)] = Succession(
                fade, highlight, run_time=max(fade.run_time, highlight.run_time)
            )
            for pulse in together:
                result.remove(pulse)
                pulses.remove(pulse)
    return tuple(result)


def _typst_string(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'#"{escaped}"'


# Beat kinds that should show what they explain, not only words.
TEACHING = {"bridge", "instance", "mechanism", "generalize", "pitfall", "work", "verify"}
# Animations that point at a whole formula rather than write or move it.
POINTING = {
    "Indicate",
    "Circumscribe",
    "Flash",
    "Wiggle",
    "FocusOn",
    "ApplyWave",
    "ShowPassingFlash",
}


class Grid(VGroup):
    """Storyboard items aligned in rows and columns; cells stay addressable for reveals."""

    def __init__(self, cells: list[list[Mobject | None]], rules: VGroup, wash: str) -> None:
        super().__init__(*(cell for row in cells for cell in row if cell is not None), rules)
        self.cells = cells
        self.rules = rules
        self.wash = wash

    def cell(self, row: int, column: int) -> Mobject:
        found = self.cells[row][column]
        if found is None:
            raise VideoNotesError(f"Grid cell ({row}, {column}) is empty.")
        return found

    def row(self, index: int) -> VGroup:
        return VGroup(*(cell for cell in self.cells[index] if cell is not None))

    def column(self, index: int) -> VGroup:
        return VGroup(*(row[index] for row in self.cells if row[index] is not None))

    def highlight(self, index: int) -> Rectangle:
        """A washed band behind one row, as wide as the grid; add or fade it in yourself."""
        cells = self.row(index)
        band = Rectangle(
            width=self.width + 0.3,
            height=cells.height + 0.2,
            stroke_width=0,
            fill_color=self.wash,
            fill_opacity=1,
        )
        band.move_to([self.get_center()[0], cells.get_center()[1], 0])
        band.set_z_index(-1)
        return band


class Board:
    """Worked lines that stay on screen: each step adds the next line below the last one,
    keeps the previous line readable, dims older lines and shows the step's reason beside
    it. When the region fills, the oldest lines scroll away."""

    def __init__(self, scene: "NotesScene", region: str) -> None:
        self.scene = scene
        self.left, self.right, self.bottom, self.top = scene.region(region)
        self.lines: list[Mobject] = []
        self.notes: list[Mobject] = []
        self.kept: tuple[Mobject, ...] = ()

    def step(
        self,
        key: str,
        why: str | None = None,
        *,
        keep: tuple[Mobject, ...] | None = None,
        run_time: float = 0.8,
    ) -> Mobject:
        scene = self.scene
        line = scene.math(key, relation=True)
        line.vnotes_board_line = True
        width = self.right - self.left - 0.2
        if line.width > width:
            line.scale_to_fit_width(width)
        x = self.left + 0.1 + line.width / 2
        if self.lines:
            line.next_to(self.lines[-1], DOWN, buff=0.4)
            for note in self.notes:
                if keep and note in keep:
                    line.set_y(min(line.get_y(), note.get_bottom()[1] - 0.4 - line.height / 2))
            line.set_x(self.lines[0].get_left()[0] + line.width / 2)
            # Continue an equality chain: this line's "=" sits under the previous line's.
            above = next((m for m in reversed(self.lines) if m.vnotes_relation), None)
            if above is not None and line.vnotes_relation:
                line.shift(
                    RIGHT * (above.vnotes_relation.get_center()[0]
                             - line.vnotes_relation.get_center()[0])
                )  # fmt: skip
                overflow = line.get_right()[0] - self.right
                line.shift(
                    LEFT * max(0.0, overflow) + RIGHT * max(0.0, self.left - line.get_left()[0])
                )
        else:
            line.move_to([x, self.top - 0.1 - line.height / 2, 0])
        note = None
        if why is not None:
            # A reason that computes something (i(-i) = 1) is a math item, a small formula. One
            # that states a result (cos(π/6) = √3/2) is part of the working: an independent
            # review found such steps set small and grey, so it is set in ink and larger.
            item = scene._lookup(why) or {}
            if item.get("kind") == "math":
                computes = "=" in (item.get("typst") or "")
                note = scene.math(why, size=46 if computes else 40,
                                  color="ink" if computes else "muted")  # fmt: skip
            else:
                note = scene.label(why, size=26, color="muted")
            # A reason beside its line is read with the line, not as a line of its own.
            note.vnotes_note = True
            if line.get_right()[0] + 0.5 + note.width <= self.right:
                note.next_to(line, RIGHT, buff=0.5)
            else:
                note.next_to(line, DOWN, buff=0.15).align_to(line, LEFT)
        lowest = note if note is not None and note.get_bottom()[1] < line.get_bottom()[1] else line
        shift = max(0.0, self.bottom + 0.1 - lowest.get_bottom()[1])
        animations: list[Animation] = []
        if shift:
            line.shift(UP * shift)
            if note is not None:
                note.shift(UP * shift)
        gone = [m for m in (*self.lines, *self.notes) if m.get_top()[1] + shift > self.top + 0.05]
        # Keep the transition readable without a second play. Only an explicit
        # request to retain an operand can block a scroll.
        previous = self.lines[-1] if self.lines else None
        implicit = keep is None
        if keep is None:
            keep = (previous,) if previous is not None and previous not in gone else ()
        for operand in keep:
            if operand in gone or operand not in (*self.lines, *self.notes):
                raise VideoNotesError(
                    f"{key}: kept operand is off this board. Restate it beside the new working."
                )
        # A separate opacity animation overwrites a group scroll on the same glyphs.
        # Give each line one target for both position and contrast.
        # During a scroll the new line's destination is still occupied. Clear it
        # before revealing either the line or its reason in the same play.
        scroll = squish_rate_func(smooth, 0, 0.6) if shift else smooth
        reveal = squish_rate_func(smooth, 0.6, 1) if shift else smooth
        for item in (*self.lines, *self.notes):
            if item in gone:
                animations.append(FadeOut(item, shift=UP * shift, rate_func=scroll))
                continue
            opacity = None
            if item in keep:
                if not implicit and item not in self.kept:
                    opacity = 1.0
            elif item in self.notes:
                opacity = 0.0
            elif item is self.lines[-1] or item in self.kept:
                opacity = 0.4
            if shift or opacity is not None:
                target = item.animate(rate_func=scroll)
                if shift:
                    target = target.shift(UP * shift)
                if opacity is not None:
                    target = target.set_opacity(opacity)
                animations.append(target)
        self.kept = keep
        # The new line fades in under the previous one, which stays. Morphing one line into
        # the next scrambled the glyphs mid-way (seen by the user in a lab video).
        animations.append(FadeIn(line, shift=0.1 * DOWN, rate_func=reveal))
        if previous is not None and scene.record and id(previous) in scene.record["keys"]:
            # The board carries the working on, even when the previous line scrolls away.
            scene._link(previous, line)
            if previous not in gone:
                line.vnotes_input = id(previous)
                # The last line stays as the input. Older rows scrolling off
                # this board are distinct from an unrelated formula being erased.
                scene.scrolls.update((id(old), id(line)) for old in gone)
        if note is not None:
            animations.append(FadeIn(note, rate_func=reveal))
        scene.play(*animations, run_time=run_time)
        for m in gone:
            scene.remove(m)
        self.lines = [m for m in self.lines if m not in gone] + [line]
        self.notes = [n for n in self.notes if n not in gone] + ([note] if note else [])
        scene._record("board", True)
        scene._record("part_action", True)
        scene._record("acted", key)
        if why is not None:
            scene._record("acted", why)
        if scene.record is not None:
            scene.record["steps"].append(key)
        return line


@dataclass
class BeatHandle:
    key: str
    duration: float
    started: float
    scene: "NotesScene"

    def share(self, fraction: float) -> float:
        if not 0 < fraction <= 1:
            raise VideoNotesError(f"{self.key}: share() takes a fraction in (0, 1].")
        fps = config.frame_rate
        requested = max(1 / fps, self.duration * fraction)
        # A cue may start one frame late. Manim rounds each play up, so
        # even two equal halves can then miss the deadline by two frames.
        # Absorb only that rounding margin in the closing share. Leave
        # larger overruns and explicit run_time values to the cue check.
        if self.scene.active_cue:
            left = round(self.remaining * fps)
            if left >= 1 and left < requested * fps <= left + 2:
                return max(1 / fps, math.nextafter(left / fps, 0))
        return requested

    @property
    def remaining(self) -> float:
        return max(0.0, self.duration - (self.scene.time - self.started))


class NotesScene(Scene):
    """Base class for one chapter. Class name C01 renders storyboard chapter c01."""

    def setup(self) -> None:
        context = _context()
        self.chapter_key = type(self).__name__.lower()
        chapters = {item["key"]: item for item in context.storyboard["chapters"]}
        if self.chapter_key not in chapters:
            raise VideoNotesError(f"{type(self).__name__} matches no storyboard chapter.")
        self.chapter = chapters[self.chapter_key]
        timings = {item["key"]: item for item in context.timing["beats"]}
        self.beat_order = [beat["key"] for beat in self.chapter["beats"]]
        self.beat_specs = {beat["key"]: beat for beat in self.chapter["beats"]}
        self.beat_timing = {key: timings[key] for key in self.beat_order}
        self.chapter_start = self.beat_timing[self.beat_order[0]]["start"]
        self.done: list[str] = []
        self.active_beat: str | None = None
        self.active_cue = False
        self.last_cue = 0
        # Fades that end a beat, played at the end of its hold instead of before it.
        self.closing: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.tokens = context.style["tokens"]
        self.screen_reads: set[str] | None = set()
        self._screen = {
            item["key"]: item
            for chapter in context.storyboard["chapters"]
            for beat in chapter["beats"]
            for item in beat.get("on_screen", ())
        }
        self.camera.background_color = self.tokens["background"]
        self.kept: set[int] | None = None
        self.wipes = 0
        self.symbols: dict[str, dict[str, Any]] = {}
        readable = [
            self.tokens[name]
            for name in ("accent", "positive", "negative", "emphasis", "frontier")
            if isinstance(self.tokens.get(name), str)
        ]
        readable += [
            color
            for color in self.tokens.get("palette", ())
            if style.contrast(color, self.tokens["background"]) >= 4.5 and color not in readable
        ]
        chosen = context.style.get("symbol_colors", {})
        for index, symbol in enumerate(context.storyboard.get("symbols", ())):
            scope = symbol.get("chapters") or ()
            if scope and self.chapter_key not in scope:
                continue
            color = chosen.get(symbol["name"]) or readable[index % len(readable)]
            # Spelled as the formulas are set after Dirac notation is made safe (see math).
            self.symbols[symbol["name"]] = {
                **symbol,
                "typst": parts.dirac(symbol["typst"]),
                "color": color,
            }
        self.record: dict[str, Any] | None = None
        self.links: set[tuple[int, int]] = set()
        self.scrolls: set[tuple[int, int]] = set()
        # Every storyboard item made in this chapter. Write() leaves an item's glyphs in the
        # scene instead of the item, so the trace finds items through their glyphs.
        self.marked: list[Mobject] = []
        self._marked_family: dict[int, tuple[frozenset[int], tuple[int, ...]]] = {}
        self._marked_glyph_set: set[int] | None = None
        self._marked_glyph_len: int = 0
        self._along_cache: dict[tuple[tuple[int, ...], bytes], np.ndarray] = {}

    def tear_down(self) -> None:
        missing = [key for key in self.beat_order if key not in self.done]
        if missing:
            raise VideoNotesError(f"{self.chapter_key}: beats never played: {', '.join(missing)}")
        last = self.beat_order[-1]
        if len(self.beat_order) >= 3 and self.wipes == len(self.beat_order) - 1:
            self._issue(
                _context(),
                last,
                "visual.no_thread",
                "every beat replaces the whole screen; keep the problem, object or working "
                "in place and change it",
                self.beat_specs[last].get("layout_waiver"),
            )

    def _frames(self, seconds: float) -> int:
        return round(seconds * config.frame_rate)

    @contextmanager
    def beat(self, key: str) -> Iterator[BeatHandle]:
        if self.active_beat is not None:
            raise VideoNotesError("Beats cannot be nested.")
        position = len(self.done)
        if position >= len(self.beat_order) or self.beat_order[position] != key:
            expected = self.beat_order[position] if position < len(self.beat_order) else "none"
            raise VideoNotesError(f"{self.chapter_key}: played beat {key}; expected {expected}.")
        timing = self.beat_timing[key]
        handle = BeatHandle(key=key, duration=timing["duration"], started=self.time, scene=self)
        self.active_beat = key
        self.last_cue = 0
        self.record = {
            "chapter": self.chapter_key,
            "beat": key,
            "kind": self.beat_specs[key].get("kind"),
            "shown": set(),
            "named": set(),
            "math": False,
            "grid_only": True,
            "drawing": False,
            "part_action": False,
            "board": False,
            "replaced": 0,
            "fill": 0.0,
            "math_size": 0.0,
            "formulas": set(),
            # Absolute times: when each declared symbol was first visible and first named,
            # and when each storyboard item was first visible during this beat.
            "shown_at": {},
            "named_at": {},
            "appear": {},
            # Formulas this beat introduces (largest effective size when first seen), the
            # formulas something pointed at, and the board steps in order.
            "introduced": {},
            "acted": set(),
            "steps": [],
            # When each animation ran, to tell which sentences show something.
            "plays": [],
            "keys": None,
            "gone": [],
            "start": None,
        }
        self._observe()
        try:
            yield handle
        finally:
            self.active_beat = None
        target = self._frames(timing["start"] + timing["duration"]) - self._frames(
            self.chapter_start
        )
        current = self._frames(self.time)
        # A beat that ends by fading out its working kept a blank screen through the hold
        # meant for reading it (17 of 43 holds in one lab series): the fades run at its end.
        closing, self.closing = self.closing, []
        need = sum(self._frames(_run_time(animations, kwargs)) for animations, kwargs in closing)
        badge = None
        if self.beat_specs[key].get("predict") and current + need < target:
            # The short hold after a question carries a badge, as education videos do: a viewer
            # who wants to try pauses the video; everyone else goes straight on to the answer.
            # Calm, not loud: small muted text in a free corner, no box, colour or motion.
            badge = self._typst(_typst_string("Pause and try"), 26, self.color("muted"))
            self._mark(badge, f"predict:{key}", "label", 26)
            self.place(badge, region="main")
            self.add(badge)
        if closing:
            if current + need + 1 < target:
                hold = target - need - 1 - current
                self.wait((hold + 0.5) / config.frame_rate, frozen_frame=True)
            for animations, kwargs in closing:
                self._play_now(*animations, **kwargs)
            current = self._frames(self.time)
        # One frame over is absorbed by the next beat's absolute target, never by the last.
        allowed = target if position == len(self.beat_order) - 1 else target + 1
        if current > allowed:
            over = (current - target) / config.frame_rate
            raise VideoNotesError(
                f"{key}: animations run {over:.2f}s past the narration; shorten run_time values."
            )
        if current < target:
            # A frozen wait renders int(duration * fps) frames; +0.5 makes that exactly n.
            self.wait((target - current + 0.5) / config.frame_rate, frozen_frame=True)
        if badge is not None:
            self.remove(badge)
        self.done.append(key)
        self._probe(key)
        self._drawings(key)
        self._observe()
        self._visual(key)
        record = self.record or {}
        for internal in ("keys", "gone", "start"):
            record.pop(internal, None)
        _context().trace.append(
            {
                name: sorted(value) if isinstance(value, set) else value
                for name, value in record.items()
            }
        )
        self.record = None

    @contextmanager
    def cue(self, index: int) -> Iterator[BeatHandle]:
        """Align a sentence-specific change to its measured interval in the active beat."""
        key = self.active_beat
        if key is None:
            raise VideoNotesError("cue() must be inside an active beat.")
        if self.active_cue:
            raise VideoNotesError(f"{key}: sentence cues cannot be nested.")
        cues = self.beat_timing[key]["cues"]
        if type(index) is not int or not 1 <= index <= len(cues):
            raise VideoNotesError(f"{key}: cue index {index} is missing; use 1-{len(cues)}.")
        if index <= self.last_cue:
            raise VideoNotesError(f"{key}: cue {index} is out of order after {self.last_cue}.")
        cue = cues[index - 1]
        start = self._frames(cue["start"]) - self._frames(self.chapter_start)
        end = self._frames(cue["end"]) - self._frames(self.chapter_start)
        current = self._frames(self.time)
        if current > start + 1:
            raise VideoNotesError(f"{key}: cue {index} has already started.")
        if current < start:
            self.wait((start - current + 0.5) / config.frame_rate, frozen_frame=True)
        self.active_cue = True
        self.last_cue = index
        self._probe(key)
        self._observe()
        try:
            yield BeatHandle(
                key=f"{key}/cue-{index}",
                duration=(end - start) / config.frame_rate,
                started=start / config.frame_rate,
                scene=self,
            )
        finally:
            self.active_cue = False
        current = self._frames(self.time)
        if current > end:
            raise VideoNotesError(
                f"{key}: animations run {(current - end) / config.frame_rate:.2f}s "
                f"past cue {index}; shorten run_time values."
            )
        if current < end:
            self.wait((end - current + 0.5) / config.frame_rate, frozen_frame=True)
        self._probe(key)
        self._observe()

    @property
    def screen(self) -> dict[str, dict[str, Any]]:
        # Custom scenes can inspect the whole mapping, including order and absent keys.
        self.screen_reads = None
        return self._screen

    def _lookup(self, key: str) -> dict[str, Any] | None:
        if self.screen_reads is not None:
            self.screen_reads.add(key)
        return self._screen.get(key)

    def _item(self, key: str, kind: str) -> dict[str, Any]:
        item = self._lookup(key)
        if item is None or item["kind"] != kind:
            raise VideoNotesError(f"No storyboard on-screen {kind} named '{key}'.")
        return item

    def _mark(self, mobject: Mobject, key: str, kind: str, size: float) -> Mobject:
        if hasattr(self, "marked"):
            self.marked.append(mobject)
        if hasattr(self, "_marked_glyph_set"):
            self._marked_glyph_set = None
        mobject.vnotes_key = key
        mobject.vnotes_kind = kind
        mobject.vnotes_font = size
        mobject.vnotes_height = max(mobject.height, 1e-6)
        return mobject

    def _item_family(self, item: Mobject) -> tuple[frozenset[int], tuple[int, ...]]:
        item_id = id(item)
        cached = self._marked_family.get(item_id)
        if cached is not None:
            return cached
        family = item.get_family()
        entry = (
            frozenset(id(member) for member in family),
            tuple(id(member) for member in family if member.has_points()),
        )
        self._marked_family[item_id] = entry
        return entry

    def _marked_glyphs(self) -> set[int]:
        if self._marked_glyph_set is None or self._marked_glyph_len != len(self.marked):
            glyphs: set[int] = set()
            for item in self.marked:
                glyphs.update(self._item_family(item)[0])
            self._marked_glyph_set = glyphs
            self._marked_glyph_len = len(self.marked)
        return self._marked_glyph_set

    def _sample_along(self, points: Any) -> np.ndarray:
        array = np.asarray(points)
        key = (array.shape, array.tobytes())
        cached = self._along_cache.get(key)
        if cached is not None:
            return cached
        sampled = _along(array)
        if len(self._along_cache) >= 512:
            self._along_cache.clear()
        self._along_cache[key] = sampled
        return sampled

    def _size(self, kind: str, size: float) -> float:
        if size < style.MIN_FONT[kind]:
            raise VideoNotesError(f"{kind} text below the {style.MIN_FONT[kind]} minimum size.")
        return size

    def _text_color(self, color: str | None) -> str:
        if color is None:
            return self.tokens["ink"]
        return self.color(color)

    def _typst(self, code: str, size: float, color: str) -> Typst:
        return Typst(
            code,
            font_size=size,
            color=color,
            typst_preamble='#set text(font: "Atkinson Hyperlegible Next")',
            font_paths=[str(_context().fonts)],
        )

    def label(
        self, key: str, *, size: float = 32, color: str | None = None, width: float | None = None
    ) -> Mobject:
        item = self._item(key, "label")
        size = self._size("label", size)
        ink = self._text_color(color)
        mobject = self._typst(_typst_string(item["text"]), size, ink)
        if width is not None:
            if not math.isfinite(width) or width <= 0:
                raise VideoNotesError("Label width must be positive and finite.")
            if mobject.width > width:
                ratio = width / mobject.width
                mobject = self._typst(
                    "#context { let body = ["
                    + _typst_string(item["text"])
                    + f"]; block(width: measure(body).width * {ratio:.8f}, body) }}",
                    size,
                    ink,
                )
        return self._mark(mobject, key, "label", size)

    def math(
        self,
        key: str,
        *,
        size: float | None = None,
        color: str | None = None,
        relation: bool = False,
        annotation: bool = False,
    ) -> Mobject:
        """A storyboard math item. Every declared symbol it contains is a coloured part:
        `self.part(formula, name)` selects it and `self.name(formula, name)` explains it.
        The default size is 56 (40 for a storyboard under the first rules)."""
        item = self._item(key, "math")
        if size is None:
            size = 56 if _context().storyboard.get("rules", 1) >= 2 else 40
        size = self._size("math", size)
        found: list[str] = []
        shown: list[str] = []
        if _context().style.get("math") == "latex" and item.get("source_latex"):
            mobject = MathTex(item["source_latex"], font_size=size, color=self._text_color(color))
            # LaTeX glyphs carry no Typst labels: no parts or alignment, but the trace still
            # learns which declared symbols the formula shows.
            spellings = [(name, info["typst"]) for name, info in self.symbols.items()]
            shown = parts.wrap(item["typst"], spellings)[1]
            relation = False
        else:
            spellings = [(name, info["typst"]) for name, info in self.symbols.items()]
            marked, found = parts.wrap(parts.dirac(item["typst"]), spellings)
            if relation:
                marked = parts.mark_relation(marked)
            try:
                mobject = self._math_typst(marked, size, color)
                for name in found:
                    part = mobject.select(name)
                    if color is None:
                        part.set_color(self.symbols[name]["color"])
            except Exception:  # noqa: BLE001 - an unmarkable formula still renders, reported
                mobject = self._math_typst(parts.dirac(item["typst"]), size, color)
                relation = False
                self._issue(
                    _context(),
                    self.active_beat or "?",
                    "symbols.unmarked",
                    f"{key}: its symbols could not be marked; spell them as separate terms",
                    None,
                )
                found = []
        mobject.vnotes_annotation = annotation
        mobject.vnotes_symbols = tuple(found)
        mobject.vnotes_shown = tuple(found or shown)
        mobject.vnotes_relation = None
        if relation:
            try:
                mobject.vnotes_relation = mobject.select("relation")
            except (KeyError, IndexError):
                mobject.vnotes_relation = None
        return self._mark(mobject, key, "math", size)

    def _math_typst(self, code: str, size: float, color: str | None) -> Mobject:
        return _Formula(
            parts.grouped_rows(code),
            font_size=size,
            color=self._text_color(color),
            font_paths=[str(_context().fonts)],
        )

    def part(self, formula: Mobject, symbol: str) -> VGroup:
        """Every occurrence of a declared symbol in a formula from self.math."""
        if symbol not in getattr(formula, "vnotes_symbols", ()):
            raise VideoNotesError(
                f"'{getattr(formula, 'vnotes_key', '?')}' has no symbol '{symbol}'; declare it "
                "in the storyboard's symbols and spell it as the formula does."
            )
        group = formula.select(symbol)
        group.vnotes_part = symbol
        return group

    def name(
        self,
        formula: Mobject,
        symbol: str,
        *,
        direction: Any = DOWN,
        run_time: float = 0.7,
    ) -> VGroup:
        """Flash a symbol in a formula and write its meaning beside it, joined by a short line.
        If the line would cross text, show the symbol beside the meaning instead.
        Returns the group to fade out when the space is needed."""
        info = self.symbols[symbol]
        target = self.part(formula, symbol)
        label = self._typst(_typst_string(info["meaning"]), 28, info["color"])
        self._mark(label, f"name:{symbol}:{len(_context().trace)}", "label", 28)
        # The requested side first; another side when that one is drawn on or off screen.
        self.place(label, near=target[0], prefer=direction, buff=0.55)
        # Join the facing edges of the label and its symbol, wherever place() put the label.
        offset = target[0].get_center() - label.get_center()
        towards = (
            RIGHT * np.sign(offset[0])
            if abs(offset[0]) > abs(offset[1])
            else UP * np.sign(offset[1])
        )
        line = Line(
            label.get_critical_point(towards),
            target[0].get_critical_point(-towards),
            buff=0.08,
            stroke_width=2.5,
            color=info["color"],
        )
        # A pointer to an interior symbol can also strike through the rest of
        # its own formula. Check the same path as for intervening labels.
        points = self._sample_along(line.points)
        if any(
            _crosses_text(
                points, (t.get_left()[0], t.get_right()[0], t.get_bottom()[1], t.get_top()[1])
            )
            for t in self._texts()
        ):
            group = self.legend(symbol, near=target[0])
            reveal = [FadeIn(group)]
        else:
            group = VGroup(label, line)
            reveal = [FadeIn(label), Create(line)]
        group.vnotes_names = (symbol,)
        self.play(
            Indicate(target, color=info["color"], scale_factor=1.15),
            *reveal,
            run_time=run_time,
        )
        self._record("named", symbol)
        self._record("acted", formula.vnotes_key)
        if self.record is not None:
            self.record["named_at"].setdefault(symbol, self._now())
        return group

    def legend(
        self, *symbols: str, size: float = 28, near: Mobject | None = None, region: str = "main"
    ) -> VGroup:
        """Declared symbols with their meanings, one per row, to keep beside the working.
        While it is on screen it names those symbols. It is placed where nothing is drawn,
        beside `near` or in a free corner of `region` (see place)."""
        rows = []
        for symbol in symbols:
            info = self.symbols.get(symbol)
            if info is None:
                raise VideoNotesError(f"No declared symbol '{symbol}' in this chapter.")
            mark = self._math_typst(info["typst"], size + 8, None).set_color(info["color"])
            self._mark(mark, f"legend:{symbol}", "math", size + 8)
            text = self._typst(_typst_string(info["meaning"]), size, self.tokens["ink"])
            self._mark(text, f"legend-text:{symbol}", "label", size)
            rows.append(VGroup(mark, text).arrange(RIGHT, buff=0.3))
        group = VGroup(*rows).arrange(DOWN, aligned_edge=LEFT, buff=0.25)
        group.vnotes_legend = tuple(symbols)
        # Without `near`, it goes beside the formulas that use its symbols when it is played:
        # legends in a free corner sat 500 px from their symbols (an independent review).
        group.vnotes_legend_region = region if near is None else None
        # Placed in free space by default: an unplaced legend sat at the centre of the frame,
        # on top of the diagram there (seen by the user). Move it only to a free place.
        self.place(group, near=near, region=region)
        group.vnotes_legend_at = group.get_center().copy()  # moved by the author: kept there
        return group

    def place(
        self,
        mobject: Mobject,
        *,
        near: Mobject | None = None,
        region: str = "main",
        prefer: Any = None,
        buff: float = 0.3,
        beside: bool = False,
    ) -> Mobject:
        """Move a label, legend or note to where nothing is drawn: beside `near` (the `prefer`
        side first, then the other sides and corners) or else into a free corner or edge of
        `region`. Text, drawn lines and filled shapes already on screen are avoided; when no
        place is fully free, the least covered one is used. With `beside`, only places next
        to `near` are tried, a little further out each time. Returns the mobject."""
        if region not in style.REGIONS:
            raise VideoNotesError(f"Unknown region '{region}'.")
        texts, points, fills = self._obstacles(mobject)
        obstacles = [*texts, *fills]
        safe = style.safe_box()
        width, height = mobject.width, mobject.height
        origin = mobject.get_center()
        candidates: list[np.ndarray] = []
        if near is not None:
            sides = [RIGHT, LEFT, UP, DOWN, UR, UL, DR, DL]
            if prefer is not None:
                sides.insert(0, np.array(prefer, dtype=float))
            bases = [
                (
                    side,
                    origin + near.get_critical_point(side) - mobject.get_critical_point(-side),
                )
                for side in sides
            ]
            for gap in (buff, buff + 0.2, buff + 0.45) if beside else (buff,):
                for side, base in bases:
                    candidates.append(base + gap * side)
        if not (beside and candidates):
            left, right, bottom, top = style.REGIONS[region]
            left, right = max(left, safe[0]), min(right, safe[1])
            bottom, top = max(bottom, safe[2]), min(top, safe[3])
            xs = (right - width / 2 - 0.1, left + width / 2 + 0.1, (left + right) / 2)
            ys = (top - height / 2 - 0.1, bottom + height / 2 + 0.1, (top + bottom) / 2)
            candidates += [np.array([x, y, 0.0]) for y in ys for x in xs]
        if not candidates:
            mobject.move_to(origin)
            return mobject
        best = candidates[0]
        best_cost = float("inf")
        for centre in candidates:
            score = self._cover(centre, width, height, safe, obstacles, points)
            if score == 0:
                best = centre
                break
            if score < best_cost:
                best_cost = score
                best = centre
        mobject.move_to(best)
        return mobject

    def _cover(
        self,
        centre: np.ndarray,
        width: float,
        height: float,
        safe: tuple[float, float, float, float],
        obstacles: list[tuple[float, float, float, float]],
        points: np.ndarray,
    ) -> float:
        """How much a mobject centred here would cover: text and fills weigh 100, each point
        of a drawn line 1; outside the safe frame is impossible."""
        box = (centre[0] - width / 2 - 0.1, centre[0] + width / 2 + 0.1,
               centre[1] - height / 2 - 0.1, centre[1] + height / 2 + 0.1)  # fmt: skip
        if box[0] < safe[0] or box[1] > safe[1] or box[2] < safe[2] or box[3] > safe[3]:
            return float("inf")
        hits = sum(
            1 for a, b, c, d in obstacles
            if min(box[1], b) > max(box[0], a) and min(box[3], d) > max(box[2], c)
        )  # fmt: skip
        inside = (
            ((points[:, 0] > box[0]) & (points[:, 0] < box[1])
             & (points[:, 1] > box[2]) & (points[:, 1] < box[3])).sum()
            if len(points) else 0
        )  # fmt: skip
        return hits * 100 + float(inside)

    def tag(self, mobject: Mobject, at: Any, *, prefer: Any = None, buff: float = 0.15) -> Mobject:
        """Attach a diagram label (θ at an angle, |0⟩ at a pole, x at an axis) to a point or a
        mobject. It is placed beside it where no line, text or fill is, when it is first played,
        so lines drawn in that same play are avoided too. Returns the mobject."""
        anchor = at if isinstance(at, Mobject) else Dot(np.array(at, dtype=float), radius=0.01)
        mobject.vnotes_anchor = (anchor, prefer, buff)
        return self.place(mobject, near=anchor, prefer=prefer, buff=buff, beside=True)

    def _place_tags(self, animations: tuple[Any, ...]) -> None:
        """Place the tags an animation is about to show, with the rest of it already drawn."""
        shown: list[Mobject] = []
        for animation in animations:
            for name in ("mobject", "target_mobject"):
                if isinstance(getattr(animation, name, None), Mobject):
                    shown.append(getattr(animation, name))
            if isinstance(animation, AnimationGroup):
                shown += [a.mobject for a in animation.animations if isinstance(a.mobject, Mobject)]
        tags = [
            leaf
            for mobject in shown
            for leaf in mobject.get_family()
            if getattr(leaf, "vnotes_anchor", None) is not None
        ]
        legends = [
            leaf
            for mobject in shown
            for leaf in mobject.get_family()
            if getattr(leaf, "vnotes_legend_region", None) is not None
        ]
        if not tags and not legends:
            return
        family = {id(leaf) for item in (*tags, *legends) for leaf in item.get_family()}
        extra = [m for m in shown if id(m) not in family and m not in self.mobjects]
        self.mobjects.extend(extra)  # seen as obstacles only; nothing is rendered meanwhile
        try:
            for tag in tags:
                anchor, prefer, buff = tag.vnotes_anchor
                self.place(tag, near=anchor, prefer=prefer, buff=buff, beside=True)
                tag.vnotes_anchor = None
            for legend in legends:
                region, legend.vnotes_legend_region = legend.vnotes_legend_region, None
                users = self._using(legend.vnotes_legend, legend)
                if not np.allclose(legend.get_center(), legend.vnotes_legend_at):
                    continue  # the author placed it
                if users:
                    self.place(legend, near=VGroup(*users), region=region)
                elif self.active_beat is not None:
                    # A legend before its symbols: θ "tilt from the north pole" was listed
                    # 80 s before any sphere or tilt existed (an independent review).
                    self._issue(
                        _context(), self.active_beat, "layout.legend_early",
                        ", ".join(legend.vnotes_legend),
                        self.beat_specs[self.active_beat].get("layout_waiver"),
                    )  # fmt: skip
        finally:
            for mobject in extra:
                self.mobjects.remove(mobject)

    def _using(self, symbols: tuple[str, ...], legend: Mobject) -> list[Mobject]:
        """Shown storyboard items whose text uses one of these declared symbols."""
        own = {id(x) for x in legend.get_family()}
        spellings = [
            re.compile(r"(?<![A-Za-z])" + re.escape(self.symbols[s]["typst"]) + r"(?![A-Za-z])")
            for s in symbols
            if s in self.symbols
        ]
        found = []
        for mobject in self._texts():
            item = self._lookup(getattr(mobject, "vnotes_key", "")) or {}
            text = item.get("typst") or item.get("text") or ""
            if id(mobject) not in own and any(p.search(text) for p in spellings):
                found.append(mobject)
        return found

    def _obstacles(
        self, exclude: Mobject
    ) -> tuple[list[tuple[float, float, float, float]], np.ndarray, list]:
        """What a new label must not cover: visible text boxes, points along drawn lines and
        the bounds of filled shapes, leaving out `exclude` itself."""
        mine = {id(x) for x in exclude.get_family()}
        texts = [
            (t.get_left()[0], t.get_right()[0], t.get_bottom()[1], t.get_top()[1])
            for t in self._texts()
            if id(t) not in mine
        ]
        glyphs = self._marked_glyphs()
        lines, fills = [], []
        for mobject in self.mobjects:
            for leaf in mobject.get_family():
                # Not only leaves: an Arrow is its line with the tip as a child, and the line
                # was skipped, so labels were placed and passed across arrows.
                if (
                    not leaf.has_points()
                    or id(leaf) in mine
                    or id(leaf) in glyphs
                    or not self._visible(leaf)
                ):
                    continue
                if _stroked(leaf):
                    lines.append(self._sample_along(leaf.points))
                try:
                    filled = not leaf.submobjects and leaf.get_fill_opacity() > 0.3
                except (AttributeError, ValueError, IndexError):
                    filled = False
                if filled:
                    fills.append(
                        (leaf.get_left()[0], leaf.get_right()[0],
                         leaf.get_bottom()[1], leaf.get_top()[1])
                    )  # fmt: skip
        points = np.concatenate(lines) if lines else np.zeros((0, 3))
        return texts, points, fills

    def board(self, region: str = "main") -> Board:
        """Worked lines that stay on screen; see Board.step."""
        return Board(self, region)

    def replace_state(self, previous: Mobject, current: Mobject) -> Mobject:
        """Swap a readout in place, even when its parts were added separately."""
        current.move_to(previous)
        self.remove(*previous.get_family())
        self.add(current)
        self._observe()
        return current

    # Trace: what each beat showed, named and pointed at, for the render's teaching checks.

    def _record(self, name: str, value: Any) -> None:
        if self.record is None:
            return
        if isinstance(self.record.get(name), set):
            self.record[name].add(value)
        else:
            self.record[name] = value

    def _link(self, source: Mobject, target: Mobject) -> None:
        self.links.add((id(source), id(target)))
        for mobject in (source, target):
            if getattr(mobject, "vnotes_kind", None) == "math":
                self._record("acted", mobject.vnotes_key)

    def _now(self) -> float:
        return round(self.time + self.chapter_start, 3)

    def play(self, *animations: Any, **kwargs: Any) -> None:
        key = self.active_beat
        if (
            key is not None
            and not self.active_cue
            and self.beat_timing[key]["cues"]
            and self.last_cue == len(self.beat_timing[key]["cues"])
            and animations
            and all(getattr(a, "remover", False) for a in animations)
        ):
            # After the last sentence, a fade that removes things waits for the end of the
            # beat; anything played after it brings it forward again, so nothing overlaps.
            self.closing.append((animations, kwargs))
            return
        closing, self.closing = self.closing, []
        for earlier, options in closing:
            self._play_now(*earlier, **options)
        self._play_now(*animations, **kwargs)

    def _invalidate_after_play(self, animations: tuple[Any, ...]) -> None:
        self._along_cache.clear()
        if not self._marked_family:
            return
        touched: set[int] = set()
        stack = list(animations)
        while stack:
            animation = stack.pop()
            if type(animation).__name__ == "Wait":
                continue
            if isinstance(animation, AnimationGroup):
                stack.extend(animation.animations)
            for attr in ("mobject", "target_mobject"):
                mobject = getattr(animation, attr, None)
                if isinstance(mobject, Mobject):
                    touched.add(id(mobject))
        if not touched:
            return
        stale = [
            item_id
            for item_id, (family_ids, _) in self._marked_family.items()
            if item_id in touched or not touched.isdisjoint(family_ids)
        ]
        if stale:
            for item_id in stale:
                self._marked_family.pop(item_id, None)
            self._marked_glyph_set = None

    def _play_now(self, *animations: Any, **kwargs: Any) -> None:
        self._place_tags(animations)
        started = self._now()
        if self.record is not None:
            self._watch(animations)
        try:
            super().play(*_reveal_before_highlight(animations), **kwargs)
        finally:
            self._invalidate_after_play(animations)
        # Scene.wait plays a Wait; a frozen pause shows nothing new and is not a sentence's step.
        shown = [a for a in animations if type(a).__name__ != "Wait"]
        if self.record is not None and shown:
            self.record["plays"].append([started, self._now()])
        # Observe after every animation, so the trace knows during which sentence each
        # formula, symbol and name appeared.
        self._observe()

    def _style_pulse(self, pulse: Indicate) -> None:
        """Preserve colour cues and keep default emphasis legible on the canvas."""
        target = pulse.mobject
        if isinstance(target, VGroup) and pulse.scale_factor != 1:
            # Scale alone keeps a symbol tied to its legend and a label
            # distinct from its node. None preserves vector fills and strokes.
            if getattr(target, "vnotes_part", None) or any(
                getattr(m, "vnotes_key", None) for m in target.get_family()
            ):
                pulse.color = None
                return
        if style.contrast(PURE_YELLOW.to_hex(), self.tokens["background"]) < 4.5:
            pulse.color = self.color("emphasis")

    def _watch(self, animations: Any) -> None:
        maths = [m for m in self._shown_items() if m.vnotes_kind == "math"]
        leaves = {id(m): self._item_family(m)[0] for m in maths}
        for animation in animations:
            mobject = getattr(animation, "mobject", None)
            target = getattr(animation, "target_mobject", None) or getattr(
                animation, "to_add", None
            )
            source = getattr(animation, "to_remove", None)
            source = source[0] if isinstance(source, list) and source else mobject
            if getattr(source, "vnotes_key", None) and getattr(target, "vnotes_key", None):
                self._link(source, target)
            if isinstance(animation, AnimationGroup):
                self._watch(animation.animations)
                continue
            if isinstance(animation, Indicate) and animation.color is PURE_YELLOW:
                self._style_pulse(animation)
            if type(animation).__name__ in POINTING and getattr(mobject, "vnotes_kind", "") == (
                "math"
            ):
                self._record("acted", mobject.vnotes_key)
            for candidate in (mobject, target):
                if candidate is None or getattr(candidate, "vnotes_key", None):
                    continue
                family = {id(x) for x in candidate.get_family() if x.has_points()}
                for formula in maths:
                    if family and family < leaves[id(formula)]:
                        self._record("part_action", True)
                        self._record("acted", formula.vnotes_key)

    def _shown_items(self) -> list[Mobject]:
        """Storyboard items with a visible glyph in the scene, however they were added. A
        copy (formula.copy()) carries its original's marks, so it is found as itself."""
        present: dict[int, Mobject] = {}
        known = {id(item) for item in self.marked}
        for mobject in self.mobjects:
            for member in mobject.get_family():
                if member.has_points():
                    present[id(member)] = member
                if getattr(member, "vnotes_key", None) is not None and id(member) not in known:
                    self.marked.append(member)
                    known.add(id(member))
                    self._marked_glyph_set = None
        shown = []
        for item in self.marked:
            _, leaf_ids = self._item_family(item)
            if any(leaf_id in present and self._visible(present[leaf_id]) for leaf_id in leaf_ids):
                shown.append(item)
        return shown

    def _observe(self) -> None:
        record = self.record
        if record is None:
            return
        now = self._now()
        texts = self._shown_items()
        for item in texts:
            record["appear"].setdefault(item.vnotes_key, now)
        maths = [
            m
            for m in texts
            if m.vnotes_kind == "math"
            and not m.vnotes_key.startswith("legend:")
            and not getattr(m, "vnotes_note", False)
        ]
        if record["start"] is None:
            record["start"] = {m.vnotes_key for m in maths}
        legend: set[str] = set()
        for mobject in self.mobjects:
            for member in mobject.get_family():
                if getattr(member, "vnotes_legend", None) and self._visible(member):
                    legend.update(member.vnotes_legend)
        record["named"].update(legend)
        for symbol in legend:
            record["named_at"].setdefault(symbol, now)
        boxes = [
            (t.get_left()[0], t.get_right()[0], t.get_bottom()[1], t.get_top()[1]) for t in texts
        ]
        glyphs = self._marked_glyphs()
        drawn: list[tuple[float, float, float, float]] = []
        for mobject in self.mobjects:
            self._drawn(mobject, boxes, glyphs, drawn)
        if drawn:
            record["drawing"] = True
        for mobject in maths:
            key = mobject.vnotes_key
            record["math"] = True
            if not getattr(mobject, "vnotes_cell", False):
                record["grid_only"] = False
            shown = getattr(mobject, "vnotes_shown", ())
            record["shown"].update(shown)
            for symbol in shown:
                record["shown_at"].setdefault(symbol, now)
            record["formulas"].add(key)
            effective = round(mobject.vnotes_font * mobject.height / mobject.vnotes_height, 1)
            record["math_size"] = max(record["math_size"], effective)
            if key not in record["start"] and not getattr(mobject, "vnotes_cell", False):
                record["introduced"][key] = max(record["introduced"].get(key, 0.0), effective)
            # A drawing beside a formula (an arrow to it, a box round a term) points at it;
            # so does a legend that names every symbol it shows.
            left, right = mobject.get_left()[0] - 0.3, mobject.get_right()[0] + 0.3
            bottom, top = mobject.get_bottom()[1] - 0.3, mobject.get_top()[1] + 0.3
            if any(a < right and b > left and c < top and d > bottom for a, b, c, d in drawn) or (
                shown and set(shown) <= legend
            ):
                record["acted"].add(key)
        content = [
            m
            for m in self.mobjects
            if self._visible(m) and m.get_center()[1] < style.REGIONS["title"][2]
        ]
        if content:
            # Bounds directly: scenes mix VMobjects with plain Groups, which VGroup refuses.
            left = min(m.get_left()[0] for m in content)
            right = max(m.get_right()[0] for m in content)
            bottom = min(m.get_bottom()[1] for m in content)
            top = max(m.get_top()[1] for m in content)
            area = ((right - left) / style.FRAME_WIDTH) * ((top - bottom) / style.FRAME_HEIGHT)
            record["fill"] = max(record["fill"], round(min(1.0, area), 3))
        keys = {id(m): m for m in maths}
        previous = record["keys"]
        if previous is not None:
            record["gone"] += [m for i, m in previous.items() if i not in keys]
            added = [m for i, m in keys.items() if i not in previous]
            if added and record["gone"]:
                # Working removed earlier in the beat, even sentences before, and a new line
                # that does not carry it on: the viewer lost the line it came from.
                removed = [
                    r
                    for r in record["gone"]
                    if not any((id(r), id(a)) in self.scrolls for a in added)
                ]
                linked = any((id(r), id(a)) in self.links for r in removed for a in added)
                # Ending a side comparison is safe when the sole new line continues
                # directly from a board input still visible across the transition.
                source = getattr(added[0], "vnotes_input", None)
                continued = (
                    len(added) == 1
                    and source in previous
                    and source in keys
                    and (source, id(added[0])) in self.links
                    and not any(getattr(r, "vnotes_board_line", False) for r in removed)
                )
                if removed and not linked and not continued:
                    record["replaced"] += 1
                    if record["replaced"] == 1:
                        before = ", ".join(dict.fromkeys(m.vnotes_key for m in removed))
                        after = ", ".join(dict.fromkeys(m.vnotes_key for m in added))
                        where = f"cue {self.last_cue}" if self.active_cue else f"{now:.1f} s"
                        record["first_replacement"] = f"{where}, {before} → {after}"
                record["gone"] = []
        record["keys"] = keys

    def _drawn(
        self,
        mobject: Mobject,
        boxes: list[tuple[float, float, float, float]],
        glyphs: set[int],
        out: list[tuple[float, float, float, float]],
    ) -> None:
        """Collect the bounds of each visible drawing leaf (see _drawing)."""
        if getattr(mobject, "vnotes_key", None) is not None or id(mobject) in glyphs:
            return
        if mobject.submobjects:
            for child in mobject.submobjects:
                self._drawn(child, boxes, glyphs, out)
            return
        if self._drawing(mobject, boxes, glyphs):
            out.append(
                (
                    mobject.get_left()[0],
                    mobject.get_right()[0],
                    mobject.get_bottom()[1],
                    mobject.get_top()[1],
                )
            )

    def number(self, key: str, *, size: float = 32, color: str | None = None) -> Mobject:
        item = self._item(key, "number")
        text = f"{item['value']:.{item.get('decimals', 0)}f}"
        if item.get("unit"):
            text = f"{text} {item['unit']}"
        mobject = self._typst(
            _typst_string(text), self._size("number", size), self._text_color(color)
        )
        return self._mark(mobject, key, "number", size)

    def value(self, key: str) -> float:
        return float(self._item(key, "number")["value"])

    def code(self, key: str, *, size: float = 24) -> VGroup:
        item = self._item(key, "code")
        size = self._size("code", size)
        language = item["language"].replace('"', "")
        rows = item["code"].split("\n")
        escaped = item["code"].replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        # One raw block keeps indentation and blank lines; per-line renders drop both.
        block = self._typst(
            f'#raw("{escaped}", block: true, lang: "{language}")', size, self.tokens["ink"]
        )
        glyphs = [part for part in block.get_family() if part.has_points() and not part.submobjects]
        filled = [index for index, row in enumerate(rows) if row.strip()]
        groups = _rows(glyphs)
        if len(groups) != len(filled):
            raise VideoNotesError(f"Code item '{key}' could not be split into its lines.")
        centres = {row: group.get_center()[1] for row, group in zip(filled, groups, strict=True)}
        pitch = (
            (centres[filled[0]] - centres[filled[-1]]) / (filled[-1] - filled[0])
            if len(filled) > 1
            else block.height
        )
        lines = VGroup()
        groups_by_row = dict(zip(filled, groups, strict=True))
        for index in range(len(rows)):
            if index in groups_by_row:
                line = groups_by_row[index]
            else:
                anchor = max((row for row in filled if row < index), default=filled[0])
                y = centres[anchor] - (index - anchor) * pitch
                line = VGroup(VectorizedPoint(np.array([block.get_left()[0], y, 0])))
            line.vnotes_line = index + 1
            lines.add(line)
        return self._mark(lines, key, "code", size)

    def grid(
        self,
        rows: list[list[str | None]],
        *,
        header: bool = True,
        size: float | None = None,
        column_gap: float = 0.7,
        row_gap: float = 0.35,
    ) -> Grid:
        """Lay out label, math and number items as a table: rows of storyboard keys (None leaves
        a cell empty). Columns are left-aligned; a rule separates the header row."""
        builders = {"label": self.label, "math": self.math, "number": self.number}
        width = max((len(row) for row in rows), default=0)
        if not rows or width == 0 or any(len(row) != width for row in rows):
            raise VideoNotesError("A grid needs rows of equal, non-zero length.")
        cells: list[list[Mobject | None]] = []
        for row in rows:
            built: list[Mobject | None] = []
            for key in row:
                if key is None:
                    built.append(None)
                    continue
                kind = (self._lookup(key) or {}).get("kind")
                if kind not in builders:
                    raise VideoNotesError(
                        f"Grid cell '{key}' must be a label, math or number item."
                    )
                cell = builders[kind](key) if size is None else builders[kind](key, size=size)
                # A table is read as a whole: its cells are not lines of working.
                cell.vnotes_cell = True
                built.append(cell)
            cells.append(built)
        widths = [
            max((row[c].width for row in cells if row[c] is not None), default=0.0)
            for c in range(width)
        ]
        heights = [max((c.height for c in row if c is not None), default=0.3) for row in cells]
        lefts = [sum(widths[:c]) + c * column_gap for c in range(width)]
        top = 0.0
        for row, height in zip(cells, heights, strict=True):
            middle = top - height / 2
            for column, cell in enumerate(row):
                if cell is not None:
                    cell.move_to([lefts[column], middle, 0], aligned_edge=LEFT)
            top -= height + row_gap
        total = lefts[-1] + widths[-1]
        rules = VGroup()
        if header and len(cells) > 1:
            y = -heights[0] - row_gap / 2
            rules.add(
                Line([-0.15, y, 0], [total + 0.15, y, 0], color=self.color("line"), stroke_width=2)
            )
        grid = Grid(cells, rules, self.color("wash"))
        grid.move_to([0, 0, 0])
        return grid

    def color(self, token: str) -> str:
        if token in self.tokens and isinstance(self.tokens[token], str):
            return self.tokens[token]
        if token.startswith("c") and token[1:].isdecimal():
            palette = self.tokens["palette"]
            index = int(token[1:]) - 1
            if 0 <= index < len(palette):
                return palette[index]
        raise VideoNotesError(f"Unknown color token '{token}'.")

    def symbol(self, name: str) -> str:
        return _context().style.get("symbol_colors", {}).get(name, self.tokens["ink"])

    def anchor(self, row: int, column: int) -> Any:
        x, y = style.anchor(row, column)
        return x * RIGHT + y * UP

    def region(self, name: str) -> tuple[float, float, float, float]:
        if name not in style.REGIONS:
            raise VideoNotesError(f"Unknown region '{name}'.")
        return style.REGIONS[name]

    def asset(self, name: str) -> SVGMobject:
        if "/" in name or "\\" in name or not name.endswith(".svg"):
            raise VideoNotesError("Assets are SVG files directly inside videos/assets/.")
        path = _context().assets / name
        if not path.is_file():
            raise VideoNotesError(f"Missing asset {name}.")
        return SVGMobject(str(path))

    def _visible(self, mobject: Mobject) -> bool:
        for part in mobject.get_family():
            try:
                if max(part.get_fill_opacity(), part.get_stroke_opacity()) > 0.05:
                    return True
            except (AttributeError, ValueError):
                continue
        return False

    def _texts(self) -> list[Mobject]:
        found: list[Mobject] = []
        loose: set[int] = set()

        def walk(mobject: Mobject) -> None:
            if getattr(mobject, "vnotes_key", None) is not None:
                if self._visible(mobject) and len(mobject.get_family()) > 0:
                    found.append(mobject)
                return
            if mobject.has_points():
                loose.add(id(mobject))
            for child in mobject.submobjects:
                walk(child)

        for mobject in self.mobjects:
            walk(mobject)
        # Indicate(part) can leave a formula's glyphs in the scene without
        # their marked parent. Reserve the full box only while all remain.
        if loose and not loose.isdisjoint(self._marked_glyphs()):
            for item in self.marked:
                _, glyphs = self._item_family(item)
                if glyphs and all(g in loose for g in glyphs) and self._visible(item):
                    found.append(item)
                    loose.difference_update(glyphs)
        return found

    def _visual(self, beat: str) -> None:
        """Beat-end checks for slides: a teaching beat showing only label text, and a chapter
        whose every beat removes everything the previous beat showed."""
        shown = {id(mobject) for mobject in self.mobjects if self._visible(mobject)}
        if self.kept and not shown & self.kept:
            self.wipes += 1
        self.kept = shown
        spec = self.beat_specs[beat]
        if spec.get("kind") not in TEACHING:
            return
        texts = self._texts()
        if not texts or any(text.vnotes_kind in {"math", "code"} for text in texts):
            return
        boxes = [
            (t.get_left()[0], t.get_right()[0], t.get_bottom()[1], t.get_top()[1]) for t in texts
        ]
        if not any(self._drawing(mobject, boxes) for mobject in self.mobjects):
            self._issue(
                _context(),
                beat,
                "visual.text_only",
                "only label text is on screen; show the object, state, table or working "
                "the narration explains",
                spec.get("layout_waiver"),
            )

    def _drawing(
        self,
        mobject: Mobject,
        boxes: list[tuple[float, float, float, float]],
        glyphs: set[int] | None = None,
    ) -> bool:
        """Visible geometry other than text and frames hugging a single text."""
        if getattr(mobject, "vnotes_key", None) is not None or not self._visible(mobject):
            return False
        if glyphs is not None and id(mobject) in glyphs:
            return False
        if mobject.submobjects:
            return any(self._drawing(child, boxes, glyphs) for child in mobject.submobjects)
        if not mobject.has_points():
            return False
        left, right = mobject.get_left()[0], mobject.get_right()[0]
        bottom, top = mobject.get_bottom()[1], mobject.get_top()[1]
        return not any(
            left <= a + 1e-3
            and right >= b - 1e-3
            and bottom <= c + 1e-3
            and top >= d - 1e-3
            and max(a - left, right - b, c - bottom, top - d) <= 0.6
            for a, b, c, d in boxes
        )

    def _probe(self, beat: str) -> None:
        context = _context()
        waived = self.beat_specs[beat].get("layout_waiver")
        left, right, bottom, top = style.safe_box()
        boxes = []
        for mobject in self._texts():
            box = (
                mobject.get_left()[0],
                mobject.get_right()[0],
                mobject.get_bottom()[1],
                mobject.get_top()[1],
            )
            boxes.append((mobject, box))
            name = getattr(mobject, "vnotes_key", "?")
            if box[0] < left - 1e-3 or box[1] > right + 1e-3 or box[3] > top + 1e-3:
                self._issue(context, beat, "layout.out_of_frame", name, waived)
            elif box[2] < bottom - 1e-3:
                self._issue(context, beat, "layout.caption_band", name, waived)
            scale = mobject.height / mobject.vnotes_height
            effective = mobject.vnotes_font * scale
            minimum = style.MIN_FONT[mobject.vnotes_kind] * 0.9
            if effective < minimum and not math.isclose(effective, minimum):
                self._issue(
                    context, beat, "layout.small_text", f"{name} at {effective:.0f}pt", waived
                )
        # A label crossed by a drawing's lines (a caption written across a sphere, ½θ across
        # its arrow) is unreadable. Formulas are left out: crossing out working is deliberate.
        glyphs = self._marked_glyphs()
        # Cairo draws in stable z order. A token can be present in the scene
        # yet completely hidden by the opaque destination box added after it.
        drawing = [leaf for obj in self.mobjects for leaf in obj.get_family() if leaf.has_points()]
        strokes = [
            self._sample_along(leaf.points)
            for leaf in drawing
            if id(leaf) not in glyphs
            and getattr(leaf, "vnotes_key", None) is None
            and _stroked(leaf)
        ]
        covers = [
            shape for shape in drawing if type(shape) is Rectangle and shape.get_fill_opacity() == 1
        ]
        if covers and boxes:
            order = {id(obj): (obj.z_index, i) for i, obj in enumerate(drawing)}
            for cover in covers:
                vertices = cover.get_vertices()
                xs, ys = set(vertices[:, 0]), set(vertices[:, 1])
                # Bounding boxes alone would falsely reject rotated rectangles.
                if len(xs) != 2 or len(ys) != 2:
                    continue
                for text, (x0, x1, y0, y1) in boxes:
                    if min(xs) <= x0 and x1 <= max(xs) and min(ys) <= y0 and y1 <= max(ys):
                        ink = [order[id(g)] for g in text.get_family() if g.has_points()]
                        if ink and max(ink) < order[id(cover)]:
                            self._issue(context, beat, "layout.covered", text.vnotes_key, None)
        for mobject, (left, right, bottom, top) in boxes:
            if (
                mobject.vnotes_kind != "label"
                and not self._symbol_label(mobject)
                and not getattr(mobject, "vnotes_annotation", False)
                and not getattr(mobject, "vnotes_anchor", None)
            ):
                continue
            if any(_crosses_text(points, (left, right, bottom, top)) for points in strokes):
                # Never waived: unlike a label set on its own node, text that lines run through
                # is never deliberate (a legend drawn across a sphere, seen by the user).
                self._issue(context, beat, "layout.crossing", mobject.vnotes_key, None)
        for index, (first, a) in enumerate(boxes):
            for second, b in boxes[index + 1 :]:
                width = min(a[1], b[1]) - max(a[0], b[0])
                height = min(a[3], b[3]) - max(a[2], b[2])
                if width <= 0 or height <= 0:
                    continue
                smaller = min((a[1] - a[0]) * (a[3] - a[2]), (b[1] - b[0]) * (b[3] - b[2]))
                if width * height > max(0.0025, 0.01 * smaller):
                    pair = f"{first.vnotes_key} x {second.vnotes_key}"
                    self._issue(context, beat, "layout.overlap", pair, waived)

    def _drawings(self, beat: str) -> None:
        """Parts of a drawing the viewer cannot name. An independent review of a lab series
        found gate boxes with nothing in them (15 beats) and Bloch spheres with no axis or pole
        named (20 beats), while the narration said "about the x axis" and "A then B"."""
        context = _context()
        waived = self.beat_specs[beat].get("layout_waiver")
        texts = [
            (t.get_left()[0], t.get_right()[0], t.get_bottom()[1], t.get_top()[1])
            for t in self._texts()
        ]
        glyphs = self._marked_glyphs()
        drawn = [
            leaf
            for mobject in self.mobjects
            for leaf in mobject.get_family()
            if leaf.has_points() and id(leaf) not in glyphs and self._visible(leaf)
        ]

        def inside(box: tuple[float, float, float, float], x: float, y: float) -> bool:
            return box[0] < x < box[1] and box[2] < y < box[3]

        for leaf in drawn:
            if type(leaf).__name__ not in {"Rectangle", "Square", "RoundedRectangle"}:
                continue
            if leaf.width < 0.35 or leaf.height < 0.3 or not _stroked(leaf):
                continue
            box = (leaf.get_left()[0], leaf.get_right()[0], leaf.get_bottom()[1], leaf.get_top()[1])
            held = any(inside(box, (a + b) / 2, (c + d) / 2) for a, b, c, d in texts) or any(
                other is not leaf
                and other.width < leaf.width
                and inside(box, *other.get_center()[:2])
                for other in drawn
            )
            if not held:
                where = f"box at ({leaf.get_center()[0]:.1f}, {leaf.get_center()[1]:.1f})"
                self._issue(context, beat, "layout.empty_box", where, waived)
        # An angle mark with no name at it (the review found θ and φ arcs on a sphere with no
        # letters, and π/3 written outside the sphere, away from its arc).
        centres = [((a + b) / 2, (c + d) / 2) for a, b, c, d in texts]
        for leaf in drawn:
            if type(leaf).__name__ not in {"Arc", "Angle", "ArcBetweenPoints"}:
                continue
            if getattr(leaf, "radius", 0) > 1.5 or not _stroked(leaf) or leaf.width < 0.05:
                continue
            middle = leaf.point_from_proportion(0.5)
            if not any(math.dist(middle[:2], centre) <= 1.0 for centre in centres):
                where = f"arc at ({middle[0]:.1f}, {middle[1]:.1f})"
                self._issue(context, beat, "layout.unlabelled_angle", where, waived)
        for mobject in self.mobjects:
            if getattr(mobject, "vnotes_key", None) is not None or id(mobject) in glyphs:
                continue
            if mobject.width < 1.2 or mobject.height < 1.2 or not self._visible(mobject):
                continue
            if not any(_stroked(leaf) for leaf in mobject.get_family() if leaf.has_points()):
                continue
            left, right = mobject.get_left()[0] - 0.6, mobject.get_right()[0] + 0.6
            bottom, top = mobject.get_bottom()[1] - 0.6, mobject.get_top()[1] + 0.6
            if not any(
                min(right, b) > max(left, a) and min(top, d) > max(bottom, c)
                for a, b, c, d in texts
            ):
                where = f"drawing at ({mobject.get_center()[0]:.1f}, {mobject.get_center()[1]:.1f})"
                self._issue(context, beat, "layout.unlabelled_drawing", where, waived)

    def _symbol_label(self, mobject: Mobject) -> bool:
        """Math with no relation in it, such as θ, |0⟩ or ½θ, names a part of a drawing; a
        line through it is never deliberate (a lab video set ½θ across its own arrow)."""
        item = self._lookup(getattr(mobject, "vnotes_key", "")) or {}
        typst = item.get("typst") or ""
        short = len(re.sub(r"\s+", "", typst)) <= 12  # as video_lint._symbol_label
        return item.get("kind") == "math" and short and not re.search(r"=|<|>|\u2264|\u2265", typst)

    def _issue(self, context: Context, beat: str, rule: str, detail: str, waived: Any) -> None:
        context.issues.append(
            {
                "chapter": self.chapter_key,
                "beat": beat,
                "rule": rule + (".waived" if waived else ""),
                "detail": detail,
                "time": f"{self.time + self.chapter_start:.3f}",
            }
        )


__all__ = ["Grid", "NotesScene", "VideoNotesError"]
