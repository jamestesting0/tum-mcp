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
| `self.place(mobject, near=None, region="main", prefer=None)` | Finds space beside `near` or at a free corner or edge of `region`. Use it for notes that can move to another side. `prefer` only sets the search order. |
| `self.tag(item, at=point_or_mobject, prefer=None)` | Finds space beside the anchor again at first play. For a pole, tick or axis, anchor to the exact endpoint, e.g. `at=ring.get_right()`. Using the whole ring with `prefer=RIGHT` can move a positive label to the negative end. If the side itself carries meaning, reserve space and use `item.next_to(ring.get_right(), RIGHT)`. Check positions as all labels appear together. |
| `state = self.replace_state(state, new)` | Put a new readout at the old one's centre and remove all previous parts together. Start with a visible object. Keep the surrounding diagram and scale, and animate the actual decision in its cue. |
| `self.math("key", annotation=True)` | For a formula labeling a graph, use `self.tag` beside its target. An annotation gets crossing checks even for inequalities. Leave intentional cancellation in ordinary working. The scene check refuses `.move_to` and `.shift` on labels and legends placed at arbitrary coordinates. |
| `self.board(region="main")` | Worked lines: `board.step("math-key", why="label-or-math-key")` adds a line under the last, aligns its "=" under the previous line's, keeps the last two lines readable, dims older lines and shows the reason; a math `why` shows the reason's own computation as a small formula. To choose exactly which previous inputs stay at full contrast, pass e.g. `keep=(left, right)` with the returned lines. Repeat while needed. Use `keep=()` to dim all prior work. Restate it if it would scroll away. Render lint requires a board step for every worked line of a derivation the beat presents. |
| `self.number(key, size=32, color=None)` | Formatted storyboard number with its unit. |
| `self.value(key)` | The number as a float, for geometry or `tracker.set_value(self.value("k"))`. |
| `self.code(key, size=24)` | `VGroup` of code lines; `lines[i]` is line i + 1. |
| `self.grid(rows, header=True, size=None)` | A table of label/math/number items: `rows` is a literal list of rows of keys (`None` = empty cell). `.cell(r, c)`, `.row(r)`, `.column(c)` for reveals; `.highlight(r)` returns a washed band behind row `r` to fade in. |
| `self.color(token)`, `self.symbol(name)` | Colors (see visuals). |
| `self.anchor(row, column)`, `self.region(name)` | Layout positions. |
| `self.asset(name)` | An SVG from `videos/assets/`. |

Every render traces what each beat shows after every animation and times it against the
sentences. For `cue.static`, show or point to each spoken step in mathematical
working. The final prediction question can hold still. When all math is
inside a grid, one well-timed action can support a sustained comparison.
The other checks include `symbols.introduced` (a declared symbol on screen and not named
by the end of the sentence that first shows it), `cue.late` and `cue.unshown` (an item
with a `cue` not on screen by the end of that sentence), `working.board` (a worked line
of the source not shown as a board step in its beat), `visual.formula_static` (no
recorded action on a new formula), `visual.replaced_working` (working removed and a new line added, even sentences
later, without carrying its terms), `layout.fill` (content under 30 % of the frame),
`layout.viewing_size` (a new formula under 56 pt) and `pace.formula` (formula narration
outside 125 to 165 words a minute). They block the final check. A beat's `layout_waiver`
with a real reason keeps a layout issue only; it never excuses a teaching finding or a
missing board step. Show each item inside `self.cue(n)` for the sentence that says it.
The render result's `teaching` block summarises them. A storyboard under the first
rules (no `rules`) gets none of these, as before.

For `visual.formula_static`, use a board step, carry a term into the next line,
name a symbol or highlight the exact term as the voice uses it. For a single
target use `Indicate(target, color=self.color("accent"))`. A temporary
`Circumscribe` animates its outline and can leave the target unrecorded.
Reveal a formula before highlighting its parts. If the same `self.play`
directly passes both `FadeIn(formula)` and `Indicate(term)` on its glyphs,
the runtime sequences the two inside that time. In custom animation groups
separate them yourself. Simultaneous effects can leave a term invisible.

Pause halfway through a change. Can you still read the inputs? Move a
term only along a clear path to its new position. If the path crosses
another operand, keep the original visible and reveal a copy at the
destination. For a different expression, hold the common terms in place
and replace just the changed part. Morphing unrelated glyphs can make
both lines unreadable even when the endpoints are correct.

### Pointing to inputs

When the voice switches from one part to another, a pulse on the whole
line leaves the viewer searching. Mark the parts in the storyboard. For
example, `mat({{ 1 : add }}, {{ 1 : sub }}; {{ 1 : add }}, {{ -1 : sub }})`
names two columns, leaving the separators outside each mark. Give the
matching cells of the input row the same local name, such as `row`.

```python
# left and right are lines returned by board.step. Both are still visible.
with self.cue(5):
    for column in ("add", "sub"):
        self.play(
            Indicate(left.select("row"), color=self.color("accent")),
            Indicate(right.select(column), color=self.color("accent")),
        )
with self.cue(6):
    result = board.step("product", keep=(left, right))
```

Time each pairing to its phrase. Check the signs and which entry receives
each result. For a table or passage, point to the cells or words that
settle the question. A comparison can stay still while it remains clear.

For `visual.replaced_working`, start at the first reported transition. The
keys before the arrow left the screen, possibly several cues earlier. The
keys after it arrived together. When moving from a diagram to a derivation,
keep the decisive input beside the board while adding the lines that use it.
Reserve space for both before the first move. A worked source line still
needs `board.step`. You can clear a finished side comparison when the next
step carries the visible previous board line forward. Keep any reference
the student still needs to reconstruct that step.

When a term must return, save `original = term.copy()` **before** playing
`ReplacementTransform(term, expanded)`. The transform changes the source
geometry even on a cut. A later copy can put the expanded expression back
in the narrow slot and cover both neighbours. For a changing readout, use
`self.replace_state` and reserve room for its widest value.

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

When each cell enters separately, remove those same cells with
`self.remove(*cells)`. Removing a group that never entered as a group can
leave earlier cells behind. Inspect the first frame of the next calculation.
To highlight a hollow target, change its stroke or point to it. Setting
opacity on the entire group also fills the target and can hide its symbol.

## Typst math

Typst math differs from LaTeX: `frac(a, b)` or `a/b` (both stacked; choose them as in
[notation](../../prepare-study/references/content.md#notation)), `sum_(i=1)^n`, `x_i`, `x^2`,
`overline(x)`, `hat(x)`, `sqrt(x)`, `vec(a, b)`, `mat(1, 2; 3, 4)`, `->`, `<=`,
`!=`, `dot`, `times`, Greek by name (`alpha`, `Delta`). Multi-letter names need
quotes or a space-free function form: `"cost"(v)`. A conditional bar is `|`
(`P(A | B)`); words such as `mid` or `given` render as plain text, not operators. Group parts for coloring with
`{{ a^2 + b^2 : lhs }}`. `#` is rejected. Always compare the rendered formula with
the source LaTeX in the render report.
