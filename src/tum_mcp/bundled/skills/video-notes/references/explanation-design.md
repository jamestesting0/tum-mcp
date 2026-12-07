# Building a visual explanation

Choose the obstacle to understanding before choosing an animation. Write the
source claim, the visible objects, their correspondence to symbols, and the
change that makes the reason visible. Keep one visual thread across chapters:
stable objects, locations, labels and conventions. Return to the whole object
after a close-up. Animation must carry an argument, not accompany a monologue.

## Mechanisms

| Family | Construct from prepared material | Common failure |
| --- | --- | --- |
| Transformation and invariants | Keep an initial vector, shape or equation visible; transform its parts and label what changes and what stays invariant. Match symbolic terms to those parts. | A correct final equation appears after unrelated motion; the preserved quantity is never visible. |
| Approximation and limits | Show the same object at successive source-supported resolutions. Retain a reference and the error/residual; distinguish finite approximation from its limit. | A smooth morph implies equality before a limiting argument or hides the error. |
| Signals and superposition | Build components on common axes, then show their pointwise sum with signed contributions. Link each component to its coefficient and phase. | Attractive waves do not add to the displayed result, or changing scales fake convergence. |
| Probability and conditioning | Show the sample space, restrict to the conditioning event, then renormalize the surviving mass. Preserve event/count labels and distinguish density from probability. | The denominator changes silently or an area is called a point probability. |
| Local-to-global state | Show local rule, frontier/current state and persistent global state together. Apply one update, name its reason, then repeat until the global pattern follows. | Nodes recolor without a queue/state update; a local observation is asserted as a global proof. |
| Spatial and physical reasoning | Draw the actual object, axes and conventions; isolate components or a section and map lengths/angles/forces to the equation as it is built. | A decorative object sits beside algebra with no visible term-to-object correspondence. |
| Proof and counterexample | Retain givens and the claim. Show each implication's witness or invariant; contrast an excluded case when the prepared source supplies one. | Motion merely suggests a theorem, an implication is reversed, or a special picture is treated as a general proof. |
| Representation changes | Keep both views of the same object visible long enough to map entries, basis directions, operations or states. Then use the view that simplifies the problem. | A matrix is described instead of shown, or two correct views have no explicit mapping. |

These are choices, not a quota per video. Do not manufacture a source example to
fit a row. A long construction can combine families when each advances the same
argument. If the prepared unit lacks necessary meaning, return that defect to
prepare-study before rendering.

## Formulas a viewer can follow

A formula on screen while the voice talks about its terms is the most common failure.
The viewer cannot tell which symbol is meant or where the line came from.

| Published (fails) | Followable |
| --- | --- |
| "Insert minus half the angle into the Euler formula" over a bare $R_{\vec v}(\theta)$ line. | The axis, angle and axis matrix are coloured; each is named where it first appears; braces say which term leaves the state alone and which turns it. |
| "Expand along the first row" while the finished polynomial appears. | Row 1 is boxed, the 3/5 entry and its minor share a colour, the sign is named, the term is carried into the polynomial, and the analogous 4/5 term is left for the viewer. |

Rules: a beat that presents a source derivation or an exercise step's working shows every
worked line of it, each as a math item whose `source_latex` is that line, usually as one
`board.step` per line; if the video cannot give it that time, leave the whole derivation to
the page (`storyboard check` reports `working.lines`). The same holds for the small
computations the source writes in a line's reason or a walkthrough step's action, such as
\((\sqrt3+1)^2 = 4+2\sqrt3\) or \(140 + 253 = 393\): the narrator says them, so the screen
shows them, as a math item with that LaTeX, usually the `why` of the step it justifies
(`working.inline`). A formula enters when the narration
needs it; each new symbol is named where it
stands (`self.name`) or listed in a `self.legend` beside the working; a derivation stays
on a `self.board()` so the previous line is visible when the next one uses it; each
sentence names one new thing, so each sentence cue has one thing to show; after a new
line the screen holds still long enough to read it. The render reports
`symbols.introduced`, `visual.formula_static` and `visual.replaced_working` when these
are missing.

## Concepts a viewer can build

A concept stated in one line ("each term pairs an eigenvalue with the projector onto its
eigenspace") is a word the viewer must already own. Teach a `new` concept concrete
first, then fade to the abstract (concreteness fading): show a case that makes the idea
visible, say what it means in plain words, then give the formal statement and connect
each symbol to the picture. Recall an earlier concept the same way, shorter. Patterns:

| Concept | Picture that builds it |
| --- | --- |
| Eigenvector, eigenvalue | Apply a 2x2 matrix to a fan of arrows: most turn, one stays on its line and only stretches; the stretch factor is the eigenvalue, shown as a length ratio. |
| Eigenspace, spectral decomposition | Colour each eigenvector's line; split an input arrow into its parts along those lines; the matrix scales each part by its eigenvalue; the sum of scaled parts is the output. Then the formula, term by term. |
| Orthonormal basis | Two arrows at a right angle, each of length one on a grid; reading a state's coordinates as its shadows on them. |
| Change of basis, adjoint | The same arrow with two coordinate grids; the basis matrix's columns are the new arrows; its adjoint undoes it and maps them back to zero and one. |
| Inner product, projection | The shadow of one arrow on another: its length is the inner product with a unit arrow; a projector keeps the shadow and drops the rest, and applying it twice changes nothing. |
| Hermitian observable, measurement | The observable's eigen-lines are the possible outcomes; measuring snaps the state onto one line with probability its squared shadow length. |
| Heuristic, admissible | Estimated cost to the goal drawn beside each node next to the true remaining cost; admissible means the estimate never exceeds the truth. |

A picture the video invents (a wire that splits into branches, a junction) needs the same
care: show what each part stands for before the narration uses its name.

## Scene and sentence plan

1. Establish the question and the concrete object, with needed notation introduced
   at use. Do not pre-load every label.
2. Demonstrate the bottleneck. Keep relevant before/after states visible and say
   why the change is allowed. Use `self.cue(index)` for the measured sentence.
3. Connect the demonstrated case to the general claim and its conditions. Say
   which part is illustration and which part establishes the argument.
4. Return to the whole object and check the result or limiting case.

Use complementary views when they resolve a different difficulty. Do not remove
useful reorientation to reduce repetition. Prefer sustained, legible construction
over many disconnected screens; do not optimize for runtime or animation count.
Apply the app's visual grammar and the [visual rules](visuals.md).

## Review

Watch the full sequence against the script, then inspect targeted frame intervals.
Can a newcomer point to every named object? Does each displayed state follow the
previous one? Does the visual explain why, or only reveal the answer? Recompute
states and counterexamples independently. Record defects with chapter/beat/time
under the [concept profile](../../review-course/references/media.md).

The design adapts official 3Blue1Brown exposition patterns (linear transformations,
calculus limits, Fourier construction, probability and geometric proof), alongside
Code2Video's source anchors and TheoremExplainAgent's critic/repair lessons cited
in [teaching](teaching.md). These are production heuristics, not evidence that a
particular generated lesson improves learning.
