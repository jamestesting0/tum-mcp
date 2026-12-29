# Teaching through sound

Choose the guide for the track's `mode`.

- **`preview`** prepares the listener to read or attempt a problem. Follow
  [preview design](preview-design.md). Its scope replaces the complete example,
  step, answer and formula requirements below. Use preview pacing. Keep the two
  review passes and judge the opening by whether it orients the listener.
- **`mode: "study"`** (teach a prepared Study unit from scratch to a first-time walking listener): follow [study design](study-design.md).
- **`mode: "revision"`** (crisp refresher for Exam decision families or explicitly requested Study-unit revision) follows [revision design](revision-design.md).
- **`walkthrough`** follows [walkthrough design](walkthrough-design.md).

Adapt for a listener without a screen; do not turn every website block into its own spoken
paragraph. An unclear or contradictory source needs a reported content issue, not a guessed
correction. Do not add new subject-matter claims, invented examples, or extra exercises (in
`study` mode, you may include one tiny mathematically entailed sanity check of a stated
source equation clearly labelled as an illustration when the written unit lacks an
ear-friendly numerical check).

## Plan meaning, then write speech

Outline the affected category before drafting (or run `audio-notes plan` first for multi-part
Study series and Exam decision families). Collect definitions, mechanisms, worked examples,
comparisons, and conditions. **Never spoil a Study unit's practice `questions`:** do NOT
narrate a practice question's scenario, numbers, or worked solution as a lecture example in
the audio! (You may state a general misconception abstractly as a pitfall, never the quiz
problem itself.) Keep prerequisites and the prepared topic order.

A useful default is a plain definition, an existing concrete example, the important
qualification and a brief recall or comparison. Adapt that order to the concept;
do not force four paragraphs or equal-length sections for every topic. Give a hard
derivation more room than a simple definition. Define exact course terminology
before relying on it, and use a familiar phrase alongside it when helpful.

Reuse an existing example across related ideas when it already supports them.
Introduce components as they act in a diagram or execution trace, instead of
listing every label upfront and then listing them again during the walkthrough.
Keep each necessary step, relationship and outcome explicit.

## Make each sentence earn its place

Prefer short active sentences with one main idea and unambiguous referents. Each
paragraph should define, explain a mechanism, apply an example, distinguish ideas
or preserve a necessary condition. Merge or cut paragraphs that only restate work
already done. Announce meaningful transitions without narrating the production
process. Say "For example" rather than "The prepared website's authored example" or
"in the prepared cleaner example"; `check` warns about such wording;
keep provenance, lecture references and editorial qualifications in SOURCES.md.
Preserve a source qualification when it affects the subject matter itself.

Repeat an idea when the repetition does new work: applying it, contrasting it or
asking the listener to recall it. Avoid repeated definitions, a second example
with the same teaching purpose, and full re-explanations inside the recap. A recap
should recover the central relationship or decision rule in a few sentences.
State an important caveat clearly where it matters, using the source's example
when needed; do not surround it with several equivalent warnings.

For instance, a long ownership discussion can say: "The Composite pattern does
not determine ownership. UML composition can fit when a whole exclusively owns a
part and controls its lifetime. Shared or independently existing parts may need
aggregation. If two pictures share a Line that must survive deleting either
picture, neither picture can exclusively own it." This illustrates compression
with conditions intact; use only a course's own concepts and examples in its audio.

Do not impose a percentage reduction, equal chapter lengths or a duration cap.
After cutting repetition, check that the listener can still follow the reasoning.
Estimate listening time from script words, planned pauses, and the actual course voice.
For previews, use the [first-listen pacing guidance](preview-design.md#listen-once).
For the other modes with local Kokoro, set base voice speeds to **`0.91` for `study`**, **`0.94` for `revision`**, and **`0.92` for `walkthrough`** (`af_heart`, `bm_george`, or `am_michael`). On `rules: 2` tracks, adaptive prosodic pacing automatically runs context/story/framing briskly (`~0.99–1.02x`, `0.22–0.24 s` gaps), holds normal explanations steady (`~0.91–0.94x`, `0.32–0.36 s` gaps), and eases down smoothly onto dense formulas, calculations, and traps (`~0.84–0.86x`, `0.48–0.54 s` gaps), with `1.8 s` (`study`) / `1.6 s` (`revision`, `walkthrough`) chapter breaks and smooth ramping so speed never ping-pongs abruptly (add sparse inline `"pace"` overrides only where needed, or set `adaptive_pacing: false` on a voice profile for fixed speed). Built-in Kokoro synthesis also patches common espeak-ng CS/math mispronunciations (such as *stochastic*, *Bayesian*, *Viterbi*, *Poisson*, *eigenvalue*, *Fourier*, *Laplace*, *Lagrange*) without altering scripts or transcripts. Shape dense concepts with short sentences (10–24 words; `check` warns above 28 words) and explicit chapter `pauses` (`1.2–1.8 s` `equation`/`reset`, `2.5–3.0 s` `predict`) placed **only after a completed idea, formula, or takeaway**—never after an intro or setup signpost (`pause.after_signpost`), never right before a chapter's closing line (`pause.penultimate`), and never sandwiching a single line between two explicit pauses (`pause.choppy_double`). Explicit pauses replace the default boundary gap rather than stacking onto it, and pause-only edits reuse existing TTS chunks. Spell out ambiguous symbols, acronyms, and multi-dot numbers for synthesis:
- Write multi-dot section numbers in words (`"Part two point five point one"`, not `"Part 2.5.1"`).
- Always explain Big-O scaling in plain words first (`"constant memory, or big O of one"`, `"linear time in the number of steps, big O of t"`); never say bare `"order 1 space"` or `"order t time"`, which sounds like *"first order"* by ear.
- Rewrite raw code operators, indexing, Big-O, and identifiers into natural speech (`!=` → *"is not equal to"*, `<=` → *"at most"*, `arr[i]` → *"entry i of the array"*, `O(t)` → *"big O of t"*, split `camelCase`/`snake_case`—raw `!=` can drop its negation in neural TTS).
- Never stack raw LaTeX notation or spell visual subscripts aloud (`speech.symbol_soup`, `speech.subscript_jargon`): speak the exact mathematical role in plain words (*"tomorrow's belief"*, *"the forecast k days ahead"*, *"next round's utilities"*) instead of `"f from one to t plus one"`, `"p hat at t plus k"`, or `"U i plus one"`, keeping every matrix letter, operator, sign, and condition 100% accurate.
- Listen for labels that disappear in connected speech. A voice can turn
  “junction A” into “junction uh” even when transcription looks correct.
  If needed, introduce a distinct spoken name alongside each printed label
  and use it consistently. Preserve the original ordering and meaning.
- Avoid starting a sentence with “Pause before…” immediately after a planned
  pause. Refer to earlier material by topic, since chapter numbers are silent.
- Prefer `"one thousand"` over `"a thousand"` when giving per-thousand counts alongside decimals so TTS and ASR align cleanly.
Maintain any recurring course pronunciations in `voice.json`.

## Adapt each content type

For a `preview`, use [preview design](preview-design.md) for formulas, code
and examples. The detailed treatments below apply to the full tracks.

| Prepared content | Spoken adaptation |
| --- | --- |
| Bullets | Explain the relationship between items; label steps and distinguish independent cases. |
| Comparison table | Name the shared comparison criterion, then explain how each concept differs under it. |
| Inline LaTeX | Interpret the expression in `\( ... \)` as mathematical meaning; speak the variable or relationship naturally, never delimiters or backslash commands. |
| Formula | Explain the purpose, symbols and conditions, park nested sub-expressions under a name, state the outer shape with ClearSpeak-style boundaries only where ambiguous, then follow any existing worked example. |
| Code | Teach in 4 execution-flow beats: contract (inputs/outputs), phase skeleton, plain-English execution narrative with explicit loop/branch exits (never line-by-line punctuation), and complexity/edge cases. Rewrite operators and identifiers into speakable English. |
| Diagram | Establish the starting state and edge meanings; introduce components as needed while walking through frames in order. Replace "here/above/this arrow" with explicit names. |
| Cheatsheet entry | Trigger, the rule or formula with audible grouping and symbol meanings, one short sheet example, the trap. See [revision design](revision-design.md). |
| Exam pattern | Cues that identify the question, the ordered steps with the formula each applies, each case of a decision step, the pitfalls. |
| Exercise walkthrough | What each part asks and its givens, the method and why it fits, each step with its reason, every part's answer. See [walkthrough design](walkthrough-design.md). |
| Flashcard/practice | Never narrate a Study practice question's scenario, numbers, or solution aloud; you may mention a general misconception abstractly as a pitfall. In `study` mode, use 1–2 short hands-free `predict` pauses (3.0 s) on the next logical step or boundary case, followed immediately by the spoken answer in the same chapter; in `revision` mode, use zero quiz holds. |

Retain the source's exact relationships, qualifications, numeric results and
logical direction. Verify that verbalizing a formula has not reversed an
inequality or lost a negation. Explain the reasoning behind a code transformation;
refer listeners to the corresponding prepared section for exact syntax when
necessary. Audio can explain a construction without proving the listener can
independently perform it. Disclose a genuine visual/practical dependency instead
of claiming audio-only mastery or silently reducing coverage.

Use one consistent tutor narrator by default. Skip background music, theatrical
dialogue, sound effects and voice switching unless requested. In `study` mode, place
inline `pauses` on the chapter (`{"after": N, "seconds": 1.4, "kind": "equation"}` after
major formulas, `{"after": N, "seconds": 1.2, "kind": "reset"}` at major transitions, and
1–2 `{"after": N, "seconds": 3.0, "kind": "predict"}` checks per track). A `predict` pause
cannot sit on the final sentence of a chapter (`check` rejects it): the automatic answer and
*why* must follow immediately in the same chapter, requiring no speaking, tapping, or screen.
In `revision` mode, use zero `predict` pauses. Leave a brief `reset` or `equation` breath
after a difficult decision or calculation. Do not imply that listening alone proves practical exam skill.

Keep raw URLs, citations, Markdown, production notes and metadata out of spoken
text. Store titles and chapter markers separately; headings that should be heard
must be written as natural spoken transitions. If a service supports speech tags,
separate its synthesis input from the plain narration and record both fingerprints.

## Teaching check before synthesis

Review the complete affected script as continuous speech **before** synthesizing TTS, using
two distinct passes (a fresh subagent or isolated read-through when available):

1. **Struggling-student ear test (spoken sentences + exact gap/pause timings ONLY, no source or titles):**
   Adopt the persona of a **tired, struggling student who finds technical subjects hard**,
   walking outside with headphones and **zero permission to fill in unstated meaning from
   outside knowledge**. Walk through the script in ~60-second listening windows and fail the
   draft if ANY of these occur:
   - **Missing big-picture frame OR upfront table overwhelm** (full Study lessons only): Either drops cold into a story/detail without telling the listener what topic they are learning and the 2–3 plain-English pillars (no Zoom-Lens macro frame), OR dumps an upfront comparison table, index formulas, or Big-O complexities before explaining one concrete idea in plain English.
   - **Preview:** The listener cannot explain the central idea or identify a
     cue for the reading (lesson) or a first action (exercise). When the
     representation changes, ask what the same object became. A learner
     should be able to follow that change without remembering a hidden table.
     Leave assessed choices open, even when a reviewer asks for the answer.
   - **Cold jargon:** Outside revision, uses a technical term (`exact inference`, `stochastic`, `contraction`,
     `order 1 space`, `priority ceiling`) before explaining its everyday meaning.
   - **Symbol soup / LaTeX read aloud:** Stacks variables, primes, subscripts, or nested
     sums/maxima into one breath instead of plain-English recipe first + short symbolic pieces.
   - **Bad or missing pauses:** Drops a long pause after an empty setup/signpost sentence
     (*"Let us map..."*, *"Now watch..."*) OR rushes dense ideas with no digestion beat.
   - **Revision:** A rusty listener recognizes the words but cannot recall the
     first move, the condition for using it or the mistake to avoid. Familiar
     terms can return with a short cue. Keep the decision clear without
     reteaching the entire lesson.
2. **Source-key fidelity & coverage audit (script compared against prepared sources):**
   - Coverage: every assigned block/objective/concept/pattern/exercise part maps to real
     explanation (zero Study objectives deferred; in Study-unit Revision, check that every
     objective's constituent decisions—including comparison tables—are spoken).
   - Fidelity: trace every formula, sign, negation, inequality (`only if`, `at least`/`at most`,
     `before`/`after`, conditional direction), assumption, and numerical step back to source.
   - Spoilers & pauses: confirm zero Study practice questions were spoiled; confirm every
     `predict` pause has an immediate same-chapter spoken answer and `revision` has zero
     `predict` pauses.

Repair every found failure, rerun `audio-notes check`, and record a concise candidate review at
`audio/.build/STEM/candidate-review.md` (NEVER overwrite `teaching-review.md` directly—`publish`
installs `candidate-review.md` to `teaching-review.md` on commit) noting the script/source scope,
blind-listener findings repaired, walkthrough treatment decisions, any parts left to the page,
and word/pause counts. Check audio delivery separately after synthesis with `audio-notes listen`.
Report source content gaps back to the owning workspace skill (`prepare-study`, `prepare-exercises`,
or `prepare-exams`); never expand the syllabus during audio conversion.
