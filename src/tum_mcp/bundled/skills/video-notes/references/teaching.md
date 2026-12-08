# Teaching through narrated animation

A video is a visual adaptation of one prepared Study unit. It earns its place when
motion shows something the page cannot: a state changing, a quantity moving, a
derivation step transforming, a trace advancing. The prepared unit stays the
reference; flashcards and practice stay in the app.
For prepared Exercises use [walkthroughs](exercise-walkthroughs.md), not this lesson
shape. [Explanation design](explanation-design.md) gives concrete visual mechanisms.

## Choose units

Recommend a video for units with a diagram that has frames, a plot, a formula
derivation, a code trace or a comparison of mechanisms. Mark definitional,
administrative or prose-only units `text-first` with a short reason; the user may
override. A selection file is `{"units": [{"unit": KEY, "decision": "video" |
"text-first", "reason": TEXT}]}`, with `exercises` and `patterns` beside `units`;
`tum-mcp video-notes schema --example selection` prints one. Planning keeps existing
video numbers and never renumbers.

## Rules

- **R1 Orient first.** Open with the source-backed learning question, what the
  viewer will understand, and a short map of the sections. State the selected
  scope as what the viewer will learn; never narrate what the video leaves out or
  how it was made ("this overview leaves ... to Study" is meta, not teaching).
- **One mechanism, taught fully.** A video teaches one central mechanism (a loop, a
  memory trace, a rotation, an expected-value choice) so that a viewer can name every
  symbol, trace every line and do the next step alone. A unit is not a checklist: the
  outline gives a section with a derivation one mechanism beat and starts its other blocks
  on the page; a section without one keeps a beat per block, and each beat shows what it
  says (the listed criteria, the events of a sequence), not only their category names.
  Move a block into a beat only when the mechanism needs it. A long unit becomes a short
  series of videos, one mechanism each, rather than one fast survey: select it with
  `"parts": N` and `plan` gives each part its own stem (part 1 keeps the unit's). A lesson
  video teaches at most six new concepts (`series.load`) and stays under 12 planned minutes
  (`series.length`); shortening sentences meets the clock but not the load, and made a lab video
  harder to follow. Plan the parts before writing storyboards: count the new concepts the
  unit's sections need and split where they pass six. A block
  or objective a part leaves to the page names the part that teaches it (`"part": 2`), or
  says why the page serves it better with a reason that fits what it is: `repeat:` for a
  derivation, example or walkthrough a video already teaches, `proof:` for a derivation
  to read at one's own pace, `table:` or `reference:` for a table, `reference:` for code
  or a formula to look up, `list:` for a text list. Explanations, definitions, diagrams,
  figures and objectives go to a part of the series. `storyboard check` refuses any other
  reason (`series.left`) and a part that does not present what another part sends it
  (`series.uncovered`). It also refuses survey pacing: a new formula line faster than one
  per 10 s in a chapter, a derivation given under 7 s per worked line, an exercise part
  whose working takes less than half its time, and the same intent sentence in more than
  two beats.
- **R2 Concrete before abstract.** Show the course's own worked example, diagram
  frames, plot data or practice givens before the general rule. If the unit has no
  concrete instance, report the gap to prepare-study instead of inventing one.
- **R3 Pre-training: every concept is known before it is said.** A viewer who meets an
  unexplained word ("orthonormal", "adjoint", "eigenspace") loses the thread, even when
  an earlier lecture taught it. List each concept the narration relies on in `concepts`
  (the outline seeds the unit's own definitions as `new`, and earlier definitions and
  common mathematical vocabulary the source uses as `recall`):
  - `new`: taught in its `beat` before the narration leans on it, concrete first: a
    picture or a small case that shows it, then its meaning in plain words, then the
    formal statement ([explanation design](explanation-design.md) has patterns). One new
    concept per beat, at least two sentences.
  - `recall`: taught in an earlier lecture or course; its `beat` gives a short visual
    refresher (a picture and one or two sentences) before first use. One recall beat may
    refresh several concepts.
  - `assumed`: school-level background the viewer certainly has (a fraction, a matrix
    times a vector). Anything a university course teaches is recalled, not assumed:
    `storyboard check` refuses assuming a term the course defines or common university
    mathematics (`concepts.assumed`).
  A concept the video does not need is said in plain words instead. The published video
  lists its new and recalled concepts with their meanings above the player ("Key ideas
  before you watch", linked to the Study definition of a course term), so a viewer can
  learn the names first; write each `meaning` as that viewer's one-line answer, and give a
  recalled concept the `unit` whose lesson (and video) teaches it. A concept no lesson of the
  course teaches (eigenvalues in a course that assumes linear algebra) cannot be recalled:
  teach it here as `new`, and report the gap to prepare-study (`concepts.recall_from`).
- **Foundations first, one video at a time.** A later lecture leans on what earlier ones
  taught. When you make videos for a course, make the earlier units' videos first, so each
  recalled concept's "Key ideas" link leads to a video that teaches it, instead of reteaching it
  in every lecture. Finish each video (render, fresh pause test, fixes, publish) before you
  write the next storyboard: a lab author that made three in one pass lost far more steps. When the course itself never teaches a concept the lectures rely on (an
  eigenvalue in a course that assumes linear algebra), report that gap to prepare-study. `storyboard check`
  refuses a course-defined term or common mathematical term the narration says but
  `concepts` does not list (`concepts.undeclared`), a concept said before its beat
  (`concepts.early`), a new concept given one sentence (`concepts.thin`), two new
  concepts in one beat (`concepts.dense`), and a beat that makes more than three concepts
  known or gives them fewer sentences than two per new one and one per recalled one
  (`concepts.crowded`). A diagram convention of the video's own (a
  "branch", a "junction") is a concept too: show what it stands for before using it.
- **R4 Temporal contiguity.** A visual change happens in the beat whose narration
  names it. The beat timing enforces this; keep each beat to one idea.
- **R5 Redundancy and modality.** Narration explains; the screen shows objects, short
  labels, the key formula and at most one short sentence. Never put the narration on
  screen. Name essential referents for orientation; do not force narration to
  replace the visual construction. A video transcript is not an audio-only lesson.
- **R6 Signaling.** Highlight or indicate what is being named, never by color alone.
  Declare every symbol a newcomer must know in the storyboard's `symbols` with its
  meaning in plain words (the outline seeds them from the source). The renderer colours
  each occurrence; name it on screen where it is first used (`self.name`, or a
  `self.legend` kept beside the working). One letter means one thing in a chapter: limit
  a reused letter with `chapters` and say on screen when its meaning changes. Across the
  course's videos, which a viewer watches in order, a letter keeps the meaning an earlier
  video gave it (`symbols.series`); use a new letter for a new quantity. The same
  symbol keeps its color across the course (`videos/style.json` `symbol_colors`).
- **R7 Coherence.** No decorative motion, music, sound effects or filler. Every
  animation shows a relationship or a state change.
- **R8 Sections and knowledge points.** Chapters are meaningful sections. Each
  substantive beat names its `point`: a specific knowledge point supported by its
  prepared locators. Several beats may develop the same point. Keep its objects
  and useful intermediate results visible; explain why the next section follows.
  There is no chapter, knowledge-point count or video duration target. A chapter
  title labels the player's seek bar and chapter list: name what the section does
  in a few words ("Bayes' rule on the test result", not "Part 2"), so a student
  can find it again.
- **R9 Predict, then see.** Watching a correct step feels like understanding; working it
  out first is what a viewer remembers (generation and retrieval effects; questions inside
  a video also keep attention). Every video asks the viewer to work out at least one step
  before showing it: after the video has shown how a step works, the beat whose last
  sentence asks for the next one and invites a pause ("Pause the video and try it: what does
  H do to one?") sets `"predict": true` and `pause_s` 1 to 3, a short hold with the givens on
  screen and a "Pause and try it" badge the renderer adds; the next working beat, presenting
  the same part, shows the step. The viewer who wants to try pauses; a long silent hold only
  slows everyone else. Any other narrated beat holds at most 2 s after its last sentence
  (`pace.hold`): a line that needs more time to read needs more explanation, not silence.
  Ask for a step the video has
  just made doable (the analogous term, the other branch, the next line), never for a new
  idea. `storyboard check` refuses a video without one (`predict.missing`) and an ask that
  the next beat does not answer (`predict.reveal`). A `question` beat may also reuse an
  existing practice question; show its givens and answer from prepared feedback.
- **R10 Rediscoverable steps.** Say why the next step helps and what makes it valid.
  Equation steps transform with matching parts; kept terms stay where they are.
- **R11 Fidelity.** Edge and inequality directions, order, units, signs, monotonicity
  and extrema match the source. Plot only source data or exact source formulas, and
  call interpolation illustrative. Numbers come from storyboard `number` items.
- **R12 Resolve the opening question.** Connect the section results, return to the
  central visual and summarize the relationship and its conditions. The viewer
  should know what the explanation established. Never claim that watching proves
  mastery.

Start with an `overview` beat and finish with `recap`. Between them, choose
`hook`, `bridge`, `instance`, `mechanism`, `generalize`, `pitfall` and optional
`question` beats to teach the named knowledge points. Do not turn the outline
into a string of disconnected title cards. An overview, a useful transition and
a final synthesis are teaching; branding intros and stock goodbyes add nothing.

## Storyboards

`tum-mcp video-notes outline PROJECT STEM` writes a draft with every locator, its
fingerprint and the unit hash; never compute them. Each section starts with one
mechanism beat; every other block starts in `left_to_page` with a reason to write. Each
beat lists the locators it teaches from. A block or objective the video does not present
stays in `left_to_page` with the reason the page serves it better (a long table, a proof
to read at one's own pace, a list to look up);
length alone is no reason; a later part of the unit's series is named with `part`. Write
`intent` as what the picture shows and what changes in it during the beat, different for
every beat. Each math item in a working beat names its `cue`, the sentence that says it;
the render checks it is on screen by the end of that sentence. The outline writes
`"rules": 2`, the current checks and pace. Only a video published or timed before them keeps
the first rules without `rules`, so it rebuilds unchanged (`rules.legacy` warns); revise it by
setting `rules` to 2. A new storyboard without `rules` is refused (`rules.missing`). `storyboard check` fails on stale units, changed
locators, parts neither presented nor left to the page, unknown questions, missing
overview/recap and unnamed knowledge points.
A beat with no narration needs a pause of at
least 0.5 seconds. On-screen text, math, numbers and code live in the beat's
`on_screen` items; scene code shows them by key. Math items carry `typst` (no `#`)
and, when copied from a formula block, the original `source_latex` for comparison.
Mathematics is never label text: a label with kets, roots, Greek letters, subscripts or
relations is refused (`screen.notation`); make it a math item, which Typst can mix with
words. A section a beat presents keeps its derivation in the video: `series.derivation`
refuses sending it to the page while another block of its section is on screen.

## Provenance

These rules adapt, in our own words: Code2Video's planner, anchor and critic design
([arXiv:2510.01174](https://arxiv.org/abs/2510.01174),
[code](https://github.com/showlab/Code2Video/tree/1142d8e14cdc2806df85aedb0fbb5dca474caa0f));
TheoremExplainAgent's failure analysis
([arXiv:2502.19400](https://arxiv.org/abs/2502.19400),
[code](https://github.com/TIGER-AI-Lab/TheoremExplainAgent/tree/e9ece5db7756b6ded8a812eceeb936cfd02aae21));
the 3brown1blue production and pedagogy rules
([commit](https://github.com/AmitSubhash/3brown1blue/tree/fd9bf9c69ac33519acc00dc7faa21bd14b241e54));
manim-skill's narration-first timing
([commit](https://github.com/Yusuke710/manim-skill/tree/a0048d9e265499038f34a9aa58ff16d306b5034c));
Mayer's multimedia principles ([doi:10.1016/j.jarmac.2021.03.007](https://doi.org/10.1016/j.jarmac.2021.03.007));
and video length findings ([doi:10.1145/2556325.2566239](https://doi.org/10.1145/2556325.2566239)).
The links are provenance, not required reading.
