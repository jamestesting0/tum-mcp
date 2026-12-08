# Scene code: helpers and pinned Manim

The runtime pins Manim Community 0.22.0 with the Cairo renderer and Typst. It is not
ManimGL (`manimlib`), and 0.22 removed several older flags. Rendering settings are
fixed by the pipeline; scene code never touches `config`.

## File shape

`videos/scenes/STEM/chapters.py` holds one class per chapter, named after the
chapter key in upper case (`c01` → `C01`), extending `NotesScene`. Module level may
hold imports, constants and small helper functions only.
Keep chapter-specific drawing helpers as methods on that chapter class.
Module-level helpers are shared cache inputs: changing one invalidates every
chapter that shares the scene file, even if its own construction did not change.

```python
from manim import *
from vnotes import NotesScene


class C01(NotesScene):
    def construct(self):
        with self.beat("b01") as b:
            node = Circle(radius=0.6, color=self.color("accent"))
            name = self.label("start").move_to(node)
            self.play(Create(node), FadeIn(name), run_time=b.share(0.5))
        with self.beat("b02") as b:
            rule = self.math("rule").to_edge(UP, buff=1)
            self.play(Write(rule), run_time=b.share(0.6))
```

Every beat of the chapter appears once, in storyboard order, as a `with self.beat`
block; time outside beats is not allowed.

## Timing

A beat's duration comes from measured narration. `b.duration` is that budget,
`b.share(f)` a fraction of it (0 < f ≤ 1) and `b.remaining` what is left. When the
block ends the scene waits out the rest exactly, frame for frame. Fades that clear
the screen after a beat's last cue run at the end of that wait, so the working stays
up while the viewer reads it; anything played after such a fade brings it forward.
Running more than one frame past the budget fails with "animations run Ns past the
narration": shorten `run_time` values or split the beat. Leave a little slack; Manim rounds each
animation up to whole frames.

Use `with self.cue(1) as cue:` inside a beat to start at its first measured
sentence; indices are one-based. `cue.duration`, `cue.share(f)` and `cue.remaining`
use that sentence's budget. The context pads to its end; do not also wait manually.
Cues must increase, cannot nest, and cannot start after their measured time.
Place each reveal/highlight in the cue that actually names it, not at the beat's
beginning because the whole beat mentions it eventually.

## Helpers

| Call | Returns |
| --- | --- |
| `self.label(key, size=32, color=None, width=None)` | Plain-text label in the house font; an explicit scene width wraps without shrinking. |
| `self.math(key, size=None, color=None)` | Typst math (LaTeX only if the course style opts in), 56 pt by default (40 under the first rules). Every declared symbol in it is a coloured part. |
| `self.part(formula, "name")` (Typst math only; under the LaTeX style name symbols with `self.legend`) | The occurrences of a declared symbol in a formula, to highlight or move. |
| `self.name(formula, "name", direction=DOWN)` | Flashes the symbol and writes its meaning beside it with a short line; returns the meaning to fade out later. |
| `self.legend("a", "b", near=None, region="main")` | A column of declared symbols with their meanings, placed in free space (beside `near`, else a free corner of `region`); while it is on screen it names them. |
| `self.place(mobject, near=None, region="main", prefer=None)` | Moves a label, note or legend to where no text, line or filled shape is: beside `near` (the `prefer` side first) or a free corner or edge of `region`. Use it instead of coordinates for anything placed beside a drawing; `self.name` uses it too. |
| `self.tag(item, at=point_or_mobject, prefer=None)` | Attaches a diagram label (θ at an angle, `\|0⟩` at a pole, x at an axis, a value on a bar) to a point or mobject. When it is first played it is set beside that point where no line, text or fill is, including lines drawn in the same `play`. Setting such a label or a legend at a chosen point (`.move_to(origin + UP * 0.5)`) is refused by the scene check; a label that lines cross is reported after rendering. |
| `self.board(region="main")` | Worked lines: `board.step("math-key", why="label-or-math-key")` adds a line under the last, aligns its "=" under the previous line's, dims earlier lines, carries matching terms and shows the reason; a math `why` shows the reason's own computation as a small formula. Old lines scroll away when the region fills. Render lint requires a board step for every worked line of a derivation the beat presents. |
| `self.number(key, size=32, color=None)` | Formatted storyboard number with its unit. |
| `self.value(key)` | The number as a float, for geometry or `tracker.set_value(self.value("k"))`. |
| `self.code(key, size=24)` | `VGroup` of code lines; `lines[i]` is line i + 1. |
| `self.grid(rows, header=True, size=None)` | A table of label/math/number items: `rows` is a literal list of rows of keys (`None` = empty cell). `.cell(r, c)`, `.row(r)`, `.column(c)` for reveals; `.highlight(r)` returns a washed band behind row `r` to fade in. |
| `self.color(token)`, `self.symbol(name)` | Colors (see visuals). |
| `self.anchor(row, column)`, `self.region(name)` | Layout positions. |
| `self.asset(name)` | An SVG from `videos/assets/`. |

Every render traces what each beat shows after every animation and times it against the
sentences. It reports `cue.static` (a sentence of a working beat during which nothing on
screen changes or is pointed at: show each step, highlight or name while its sentence is
spoken), `symbols.introduced` (a declared symbol on screen and not named
by the end of the sentence that first shows it), `cue.late` and `cue.unshown` (an item
with a `cue` not on screen by the end of that sentence), `working.board` (a worked line
of the source not shown as a board step in its beat), `visual.formula_static` (a formula
a working beat introduces that nothing points at: name a symbol in it, move a part,
make it a board step, transform the line before into it, or draw an arrow or box beside
it), `visual.replaced_working` (working removed and a new line added, even sentences
later, without carrying its terms), `layout.fill` (content under 30 % of the frame),
`layout.viewing_size` (a new formula under 56 pt) and `pace.formula` (formula narration
outside 125 to 165 words a minute). They block the final check. A beat's `layout_waiver`
with a real reason keeps a layout issue only; it never excuses a teaching finding or a
missing board step. Show each item inside `self.cue(n)` for the sentence that says it.
The render result's `teaching` block summarises them. A storyboard under the first
rules (no `rules`) gets none of these, as before.

Every render reports `visual.text_only` for a teaching beat (bridge, instance,
mechanism, generalize, pitfall, work, verify) that ends with only label text and
frames around it, and `visual.no_thread` for a chapter of three or more beats where
every beat removes everything the previous one showed. Both block the final check
like layout issues; a beat's `layout_waiver` with a real reason keeps one.

Keys and tokens are string literals, including in helper functions: build a palette
as `[self.color("c1"), self.color("c2")]`, never `self.color(f"c{i}")`. Module-level
helpers take `self` as their first parameter so the same checks apply. Size
arguments below the minimums raise. `self.code(key)` keeps indentation and blank
lines; `lines[i]` is line i + 1 even when that line is blank.

## Forbidden by lint

Imports other than `manim`, `numpy`, `math` and `vnotes`; `open`, `exec`, `eval`,
`getattr` and similar; `os`, `sys`, `subprocess`, `pathlib`, `Path`; dunder
attributes; numpy file I/O (`np.load`, `tofile`, ...); `config` changes; and any text
or number class used directly: `Text`, `MarkupText`, `Paragraph`, `Tex`, `MathTex`,
`Typst`, `MathTypst`, `Code`, `DecimalNumber`, `Integer`, `Title`, `Table`,
`BulletedList`, labelled shapes, `ImageMobject`, `SVGMobject`. Use the helpers.

`FadeIn(m, shift=v)` ends where `m` already is and starts at `m - v`; place `m` at its
final position first. Known wrong names: `ShowCreation` (use `Create`), `TexMobject`, `TextMobject`,
`ShowCreationThenDestruction`, `CONFIG = {...}`, `self.embed()`, `add_sound`,
`add_subcaption` (captions come from timing). Removed CLI flags such as
`--write_to_movie`, `-i`, `--flush_cache` and `--custom_folders` do not apply; the
pipeline runs Manim for you.

## Typst math

Typst math differs from LaTeX: `frac(a, b)` or `a/b` (both stacked; choose them as in
[notation](../../prepare-study/references/content.md#notation)), `sum_(i=1)^n`, `x_i`, `x^2`,
`overline(x)`, `hat(x)`, `sqrt(x)`, `vec(a, b)`, `mat(1, 2; 3, 4)`, `->`, `<=`,
`!=`, `dot`, `times`, Greek by name (`alpha`, `Delta`). Multi-letter names need
quotes or a space-free function form: `"cost"(v)`. A conditional bar is `|`
(`P(A | B)`); words such as `mid` or `given` render as plain text, not operators. Group parts for coloring with
`{{ a^2 + b^2 : lhs }}`. `#` is rejected. Always compare the rendered formula with
the source LaTeX in the render report.
