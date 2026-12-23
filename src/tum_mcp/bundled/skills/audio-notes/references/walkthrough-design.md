# Hands-Free Exercise Walkthrough Design (`mode: "walkthrough"`)

Use this guide for **Exercise Walkthrough** tracks (`mode: "walkthrough"`), which adapt prepared
exercises under `app/exercises/`. For teaching a Lesson from scratch use [study design](study-design.md);
for Exam or Study-unit refreshers use [revision design](revision-design.md).

A student listening to an Exercise Walkthrough while walking has **seen the lecture once before,
but has NOT seen the exercise sheet, has no IDE or formula sheet open, and cannot hold flat
edge lists, 2×2 matrix grids, unkeyed answer tuples, or chains of C identifiers in working memory**.
Your job is to **coach them through solving the problem step by step** so they could solve a
similar problem themselves — never to read an answer key aloud.

---

## The 7 Rules of Exercise Walkthrough Audio

### 1. Orient the Concrete Problem Object as a Mental Picture BEFORE Part 1 / (a)
Compress the raw problem statement into ONE memorable spatial or structural skeleton first, then
give a `1.3–1.5 s` breather so the listener can picture it before any calculation begins.

- **Graphs & constraint problems:** Describe the *shape* (hub + chain, left pair + right pair,
  tree levels) instead of rattling off 7 raw edge pairs.
  - *Bad:* `"There are seven edges: v2 equals v1 plus one, plus not-equal between v1 and v3, v2 and v3, v3 and v4, v3 and v5, v4 and v5, and v1 and v5."`
  - *Good:* `"Picture node three as a central hub with a not-equal link to all four other nodes. On the left sits a special pair: node one and node two, locked by the rule that node two must equal node one plus one. On the right, nodes four and five cannot match each other, and node one also cannot match node five."` `[1.4 s pause]`
- **Game / proof / physics setups:** Translate formal rules into plain English immediately.
  - *Bad:* `"They win whenever x times y equals a plus b modulo two."`
  - *Good:* `"They win when x times y equals a plus b modulo two. In plain English: Alice and Bob must give matching bits in three cases, and opposite bits only when both receive one."` `[1.3 s pause]`
- **Coding / multi-file projects:** Give a 1-sentence **project file map** once up front (build
  file, task switcher, and the file where your functions live), and explicitly tell the listener
  not to memorize 4-digit datasheet constants or exact underscore names — those stay on the sheet.

### 2. State-Checkpoint & Re-Anchor Givens Before Every Later Subpart
Exercises carry mutable state across subparts (shrinking domains, backtracks, running attempt
counts, angles defined 8 sentences earlier, or separate runs on the same graph).

- **Reset the board aloud between separate runs:** When Part 3 starts a fresh search on the same
  graph as Part 2, explicitly say *"Reset all five domains back to two, three, and four"* so state
  never bleeds across parts.
- **Restate forgotten givens right before plugging them in:** Never define four angles in sentence 4
  and plug them in at sentence 12 without a 1-line reminder.
- **Walk every link in a causal domino chain:** Never jump from *"assign node one to two"* straight
  to *"leaving node three at four"* while silently dropping the pruning step that removed two from
  node three! State every causal link in order, and keep a light running tally if a later part asks
  for attempt/backtrack counts.
- **Answer EVERY sub-question posed:** If a part asks three things (e.g., *"Is it arc consistent?
  Is it convenient for backtracking? What happens after AC-3?"*), answer all three explicitly.

### 3. Coach the *Why* + Use Short `predict` Beats at Pivotal Moments (Never Answer-Key Reading)
- Add **1–2 short `"predict"` pauses (`2.0–2.5 s`)** across a track right after posing a clean
  subpart question or right before a pivotal failure/insight (*"Once three is gone from node one
  and node two, only two and four remain — can any two numbers from two and four be consecutive?"*
  `[2.2 s predict]` *"No — three is missing, so that edge is already doomed!"*).
- Before executing any step, name the **structural reason** it happens:
  - Why a backtrack happens (*"no consecutive numbers left in two and four"*),
  - Why a stronger algorithm catches it earlier (*"forward checking only checks neighbors of the
    newly assigned node; AC-3 cascades onto the edge between unassigned nodes one and two"*),
  - Why a trig identity or unit conversion triggers (*"three pi over eight and pi over eight add up
    to ninety degrees, so sine of one equals cosine of the other"*),
  - Why a hardware call order matters (*"initialize the converter peripheral out of reset first,
    power up the internal diode second, then switch the multiplexer to internal channel four"*).
- **Never tease a question without pausing:** Whenever you ask a direct coaching question
  (*"how many links touch each node?"*, *"what does transposing a rotation do?"*), either follow
  it with a `1.8–2.2 s` `"predict"` pause so the listener can actually think, or rewrite it as a
  calm statement.
- **Explicitly flag rule changes between subparts:** If Part 5 switches from deterministic
  tie-breaking ("prefer 3") to random tie-breaking, announce that rule switch right at the start
  of Part 5 so the listener never thinks you contradicted Part 2.
- **Keep node-ID vs. value mapping unambiguous:** When variable numbers (`1..5`) overlap with
  domain values (`2..4`), NEVER group two pairs into four adjacent digits (*"the right pair four
  and five is three and four"*). Pair each node individually with its value (*"node four is three,
  and node five is four"*), and refer to a special node by its role (*"the hub"*) instead of
  repeating *"node three equal to three"*.

### 4. Teach Architecture, Order, and Bug Traps — NEVER Dictate Screen-Only Syntax
A walking listener has no editor open. `check` warns automatically on these traps:
- **Zero line numbers** (`on line ten`, `lines 12 to 19` → `speech.screen_line_ref`).
- **Zero raw filenames** (`CMakeLists.txt`, `c two pico dot c`, `dot h` → `speech.raw_filename`).
  Name the file's *role* (*"your build file"*, *"your temperature file"*, *"the main task switcher"*).
- **Zero row-by-row 2×2 matrix dictation** (`top row ... bottom row ...` → `speech.matrix_dictation`).
  Teach the geometric meaning and algebraic property actually used (*"transposing a planar rotation
  reverses its angle, and multiplying two rotations adds their angles"*).
- **Zero underscore-stripped SDK identifier chains:** Never recite `"call ADC set temp sensor
  enabled with true then ADC select input with ADC temperature channel num"`. Describe the action
  and channel number clearly, and leave literal macro spellings to the header/sheet.
- **Zero raw SVG/diagram dumps:** For "draw a sketch" parts, paint the physical 3-station scene
  (inputs, barrier/connection, shared resource, outputs) in 2–3 visual sentences.

### 5. Make Spoken Math Grouping, Subscripts, Units, and Answers Strictly Unambiguous
Speech erases parentheses, fractions, subscripts, and tuple positions:
- **Spoken parentheses, fractions & half-angle traps:** NEVER say *"twenty-seven minus voltage
  minus zero point seven zero six divided by zero point zero zero one seven two one"* (broken
  order of operations!), *"two plus square root of two over four"* (ambiguous!), or *"cosine
  squared of phi over two"* (sounds like $\cos^2(\phi/2)$ instead of $\frac{1}{2}\cos^2(\phi)$!).
  Always group explicitly:
  - *"one-half of cosine squared of phi"* (never *"cosine squared of phi over two"*)
  - *"the quantity two plus square root of two, all divided by four"*
  - *"one over root two times the sum of ket zero zero and ket one one"*
  - *"wrap voltage minus the baseline inside parentheses before dividing by the slope"*
- **Unit conversions & 4–6 decimal constants:** Flag unit conversions *before* plugging numbers
  in, and NEVER chant 4–6 spoken decimal digits aloud (*"zero point zero zero one seven two one"*
  triggers `speech.four_decimal_noise`!). Teach the decimal-shift rule conceptually (*"move the
  decimal three places left, so about one point seven millivolts becomes about zero point zero
  zero one seven volts — read the exact four digits off your sheet"*) and pair ear-friendly
  rounding with clean 2-digit checkpoints.
- **Role-based variable names, zero multiplication collisions:** Never say `"theta x"` or `"tau y"`
  (`speech.subscript_jargon` warns — sounds like `θ · x`!). Say *"Alice's angle for input x"* and
  *"Bob's angle for input y"*. Keep variable names consistent across a chapter (never call a sample
  count `N` three times then suddenly divide by `samples`).
- **Role-labeled answers, NEVER raw unlabeled tuples:** Never dump *"the answer is three, four, two,
  three, four"*. Group by role: *"hub node three gets two, the left successor pair nodes one and two
  get three and four, and the right pair nodes four and five get three and four."*

### 6. Compress Repetitive Case Enumerations into "Shared Pattern + Exception"
Walking through four symmetric cases one by one burns working memory and sounds robotic.
- **Group symmetric cases:** *"For inputs zero-zero, zero-one, and one-zero, Alice and Bob's angles
  are always just one-eighth of pi — twenty-two point five degrees — apart, and cosine ignores sign,
  so all three win with cosine squared of pi over eight."* `[1.3 s pause]`
- **Spotlight the exception:** *"Only input one-one separates them by three-eighths of pi, where
  they need opposite bits — giving sine squared of three pi over eight, which by complementary
  angles equals the exact same cosine squared of pi over eight!"*
- Anchor radian fractions with a friendly degree mental picture once (*"think in steps of
  twenty-two point five degrees, one-eighth of pi: Alice picks zero or forty-five, Bob sits right
  between at plus or minus twenty-two point five"*).

### 7. Close with a Transferable Method-and-Trap Recap (Not an Answer-Key Recital)
A walking listener cannot retain two 5-tuples or five file edits jammed into one closing sentence.
End each multi-part exercise with a calm 2–3 sentence **transferable takeaway**:
- **Algorithms / traces:** What distinguished the methods (e.g., how forward checking → AC-3 →
  AC-3 preprocessing cut backtracks from two to one to zero by exposing the bottleneck earlier).
- **Proofs / derivations:** The single structural trick that unlocked the proof (e.g., sliding
  Bob's rotation across the entangled pair so only the angle difference matters, lifting the win
  rate from 75% to 85.4%).
- **Coding / hardware:** The short bug-prevention checklist to remember when opening the editor
  (init-power-select order, float before divide, millivolts to volts, one decimal place for
  half-degree steps, averaging cuts noise but not offset).

---

## Chaptering, Pacing & Length

- **One chapter per part (+ optional Setup):** `tum-mcp audio-notes outline` automatically creates a
  shared Setup chapter (when shared statement blocks precede the first part) plus one chapter per
  part in `exercise.parts`, keeping each part's statement, steps, and verified answer together for
  clean chapter re-entry. Multi-part exercises normally belong in **one** cohesive track (~5–9 min)
  rather than splitting a single problem across series files.
- **Adaptive prosody (`rules: 2`):** Set local Kokoro voice profiles to base **`speed: 0.92`**.
  Adaptive pacing runs problem framing & recaps briskly (`~1.00x`, `0.24 s` gap), reasoning calmly
  (`~0.92x`, `0.34 s` gap), and active calculations/traps smoothly (`~0.85x`, `0.50 s` gap), with
  `1.6 s` chapter breaks.
- **Digestion pauses:** Place `1.2–1.4 s` pauses (`equation` or `reset`) AFTER completed
  sub-calculations, mental-picture setups, and state checkpoints (`pacing.dense_stretch` warns on
  `>= 40 s` / 4+ dense math/step stretches without a breather). Never pause after empty signposts,
  never back-to-back, and never right before a chapter's single closing sentence.
- **Sentence length:** Aim for **10–24 words** per spoken sentence (`check` warns above 28 words
  and errors/warns strongly above 40).
- **Walkthrough blocks inside steps:** When an exercise step's `explanation` contains a
  `WalkthroughBlock`, `brief` emits a full `walkthrough_skeleton` with `id` like
  `step:<key>/explanation[0]` and `cover_with: "step:<key>"`. Put ONLY `step:<key>` in
  `chapter.covers`, and declare a step-level `walkthrough_plan` referencing
  `step:<key>/explanation[0]` so every step of the trace is accounted for cleanly.
