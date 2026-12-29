# One prepared problem, completely explained

Solve the selected problem. Spend words where a student must make a
new decision. Work the first difficult case in full. When the rule
repeats, keep the same picture and explain only what changes and why.
Keep every requested result, condition and independent check.

## Bind the actual source

Finish and check prepare-exercises first. Read the exact statement, ordered parts,
givens, conventions, solution origin and prerequisites. Run:

```text
tum-mcp video-notes exercise PROJECT SET/KEY
tum-mcp video-notes schema selection
tum-mcp video-notes plan PROJECT --selection FILE
tum-mcp video-notes outline PROJECT STEM
```

Selection entries use `exercises: [{exercise: {set: SET, exercise: KEY},
decision: "video", reason: "..."}]`. `outline` writes the storyboard with the hash
and every locator fingerprint filled in. An Exercise storyboard uses `exercise`, `exercise_hash` and
`answers` in place of a Study unit and objectives. Locators address `statement[N]`, exact
step keys, `answers[N]`, `notes[N]`, or a declared `unit[/block]` prerequisite.
Read the matching step in `app/exercises/SET/KEY.json`. A self-check can
put the proof, table or trace in `check.model_answer`, or point to solved
lines in `check.solution_code`. Use the explanation to supply the missing
reasons. Keep the givens in view and reveal the working after the attempt.
The exercise command includes linked definitions and formula explanations
in `prerequisites`. Match their `ref` to the locator and formula. Check
`conditions` for a worked case. For other links read the named Study block.
Use only what this problem needs. If a line uses two unfamiliar rules,
show what one does on the prepared input before using the pair. Keep the
same input in view when you write the compact version.

Chapters carry an `answer` locator (or none for an initial shared setup).
Cover every required answer in original order, including all secondary demands.
Several consecutive chapters may explain one part. Do not infer coverage from
chapter titles or truncate a problem with more than twelve parts. Every statement
part, guide step and answer is presented by a beat or listed in `left_to_page` with
the reason the page serves it better.

## Build the solution

The five beat kinds below apply in order to each answer. A part can span
chapters. Several beats can share one grid, diagram, passage or trace.
Set the pace by the decisions the student has to make.

1. **Setup.** Give the learner a clean attempt. Establish the shared
   problem once, with its givens, constraints, conventions and picture.
   State each part's task. Point to the first move the learner can try.
   If a definition is only needed to check the result, teach it at that
   check. For instance, trace what enters a device before explaining how
   to verify its output. Keep answers out of the poster, chapter titles,
   previews, captions and earlier cues.
2. **Strategy.** Point to the condition that selects the method. If the
   viewer needs a column, phrase or branch, show that part of the matrix,
   passage or trace at first use. Check that the planned picture can be
   built from the available items. Declare missing text or math in `on_screen`.
3. **Work.** Give the reasoning most of the part's time. Show the operation
   as you explain it. Keep inputs visible until used. Mark where a tempting
   alternative fails. Group routine arithmetic while preserving the steps
   the problem tests. After a full row calculation, keep the headers and
   fill the next row where it differs. Reuse the filled cells in the recap.
   Expand a new sign, condition or inference.

   For formula-heavy chapters, budget about 11 seconds of explanation
   per formula line on average (`density.formula_rate`). Reuse a result
   already on screen. If two answers arrive at different times, give
   each its own item and reveal cue. Packing them into one line can
   show the second answer before the student has tried it.

   For worked mathematics, use `self.board()`. Show each prepared line
   with its LaTeX in `source_latex`. Include computations stated in the
   reason, such as \(i \cdot (-i) = 1\), usually as the board step's
   `why` math (`working.inline`). Flag gaps in the prepared solution for
   prepare-exercises. Never invent missing course material.

   Ask for one doable next step before showing it (`predict.missing`).
   If you just highlighted the deciding clue, ask what follows from it.
   Leave that conclusion for the student.
   End the beat with a question, set `"predict": true` and hold the givens
   for 1–3 s. Invite the viewer to pause longer. The next working beat
   shares a locator and shows the step. On a single-step problem ask at
   the end of strategy. Repeat only for a different decision.
4. **Verify.** Check the result independently. Choose a relevant test
   such as substitution, a boundary case, a unit check or a counterexample.
   Explain any sign or assumption that could change the conclusion.
   When the whole task is to pick a word or phrase from a passage,
   testing the alternative can carry part of the reasoning. Cite the
   same step in work and verification when both explain it. The check
   counts up to the time spent working that step. For calculations,
   give the working itself at least half the time, even in spoken prose.
5. **Answer.** Emphasize the checked result and its conditions. For several
   parts, bring back the completed picture with every answer and part label.
   Split it across views if needed for legibility. State the conclusion
   without replaying the derivation.

Restore the context needed after a chapter seek. For a diagram, connect
the relevant mark to the calculation. For a process, distinguish the saved
input from the current value. For a reading, highlight the evidence behind
the interpretation. In a comparison, `self.grid` with `.highlight(r)` can
direct attention to one row while keeping alternatives visible.

## Exam patterns

A pattern video teaches a method the student reuses on every exam question of its
kind. `tum-mcp video-notes pattern PROJECT KEY` prints its parts. Selection entries
use `patterns: [{pattern: KEY, decision: "video", reason: "..."}]`. The outline has
these stages:

1. **When it applies:** the cues in a question that call for this pattern.
2. **The method:** each workflow step in its own `step` beat, with the formula, rule
   or code it applies on screen. Each case of a decision step gets a `case` beat:
   what the student sees, then the move.
3. **Worked example:** the first example, one `example` beat per workflow step, so the
   student sees each step used.
4. **Pitfalls:** each one as the wrong working, then the right one, and why.
5. **Recap:** the steps in order, with the marking notes and variations.

A further example that shows a new case gets its own chapter; one that repeats a case
goes to `left_to_page` as "repeats case N". Drill items are never shown, since
solving them would spoil the practice. The clip plays on the pattern's Exam page.

## Encounter and review

Single-part clips appear inside the existing Solution; multi-part clips get one
closed “Video solution (all parts)” disclosure. Opening does not autoplay or mark
written parts complete; closing pauses. Exercise clips never appear in Exam.

Test closed/open, sound, captions, chapter seeks and transcript at phone/desktop
widths. Review using the source-derived Exercise profile in
[media review](../../review-course/references/media.md). Do not impose concept
lesson expectations such as a new example or general theorem exposition.
