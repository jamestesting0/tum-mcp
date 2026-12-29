# Verification

Checks prove what they check. A passing render is not a teaching review, and a
teaching review is not proof that students learn.

## Before audio

- Resolve `storyboard check` errors. Review each warning and keep only
  deliberate choices. For early or assumed notation, cover the
  next line. Can a beginner work it out from what they have seen? A given can
  stay visible until the student needs to interpret it. If the explanation
  comes later, move its first useful example here. Keep the later application
  brief. When the report groups related course terms, check the first
  decision that depends on their difference. A shared definition may
  suffice if the distinction plays no role yet.
- Read a shortened claim literally, including in the recap. Try it on a
  contrasting case already in the source. Does it still hold? Restore any
  missing condition or operation. Distinguish what caused the change from
  how you rewrote or displayed the result.
- When changing representation, name the two roles the viewer must
  distinguish. Expand shorthand once. Check units, dimensions and order.
  Can the viewer explain why the words and picture agree **at that instant**?
  When building a sum, distinguish a running subtotal from the final
  result. Check that each equality holds as the terms appear.
  If the result looks unchanged, could the student tell whether you did
  the operation? Trace one column into its new row even when the matrix
  equals its adjoint. In a trace, mark the read even if the value stays put.
  When the input or question changes, check the labels still in view.
  Update stale values and headings, especially when reversing an argument.
- Compare the longest explanation with the action the objective asks the
  student to perform. What new possibility does each repeated test rule
  out? Keep the deciding cases. Use time saved on repeats to show how to
  distinguish two cases that look identical at first. Follow them through
  the same next step until the difference matters.
- Read the storyboard once as a student who remembers school basics but
  has forgotten earlier lectures. For each unfamiliar idea needed for the
  next step, check its `concepts` entry and where the viewer learns to use
  it. Ordinary words and self-explanatory marks need no glossary. Check
  that a viewer can point to the evidence as the voice uses it. At a
  detour, can they say what remains unanswered and where the result goes?
- Teaching review, written to a file you will pass to `publish`: every beat traced to
  its locators; R1 to R12 from [teaching](teaching.md) applied to a concept video, or
  the checks in [exercise walkthroughs](exercise-walkthroughs.md) to a solution video; every formula's
  `typst` compared with its `source_latex`; numbers, directions, units and conditions
  matched; objectives left to practice named. Fix problems first.

Stop at the prediction. What must the student still work out? If an earlier
sentence, heading or highlight already gives that answer, move the reveal
or ask for the next inference. Keep the evidence for it in view. Check
the order against the source, including the narration before the pause.
On a rewrite, compare each action in the objective with the revised
explanation. If the student must both justify and apply a rule, keep the
reason it holds when simplifying the example. For a reading, preserve
the evidence behind the interpretation. A ranked list still needs the
quantities that explain each score. Keep the original inputs and conditions.
Try to rebuild one unworked entry from the same picture. Where the source
provides raw inputs, make them recoverable before summarizing. When a job,
value or signal moves, check what it carries and where it resumes.

## After each render

At normal speed, try the opening, the hardest change and the ending. Check
where attention goes at a narrow size. Seek into a later chapter and check
that you can recover the question, labels and givens. Listen without the
picture too. Record any lost step by time and check it again after repair.
Listen for short names that sound like ordinary words. For example, check
that a job named A sounds like the letter when it competes with B. Correct
the pronunciation only at the affected occurrences and remeasure the audio.

- The JSON lists `lint`, `failures`, `layout` and `check`. Fix the reported line,
  then the beat, then the chapter.
- Open every contact sheet in `sheets` and inspect entry/middle/exit samples: readable
  text, no overlap, nothing in the caption band, the right state shown for the
  narration, and the formula entries in `formulas` matching the source. Use `frames`
  for any moment the user mentions. If you cannot view images, publish with
  `--visual-review not-performed` and say so.
- `check` must pass every rule for a final run: H.264 and AAC, faststart, size and
  frame rate, duration within 0.5 s of timing, audio within 0.1 s of video,
  -16 ± 1 LUFS, true peak at most -1.4 dBTP, ordered captions and chapters inside the
  video, a poster and no unwaived layout issue.

## Fresh review before publishing

The loss left in most lab videos is a sentence naming an operation the screen never shows, or
notation added while writing scenes that the plan never had. You made the video, so you see
what you meant to show; a review you write yourself does not count, and lab authors that
reviewed "fresh" in their own session added the very notation that lost the viewer.

Work at draft speed: `render --draft`, then `video-notes fresh-review PROJECT STEM --run RUN
--host claude` (or `codex`). It starts a separate read-only session that sees the whole
narration with every sentence ending and intermediate states for transitions. It checks each
working sentence against the sequence, reads the video from the first beat as a newcomer
and records its findings with the run. Missing or duplicate decisions, missing operations
and unexplained negative decisions require a fresh review. Fix what it lists by
showing the step or by removing notation, never by adding more to a crowded frame; render
`--draft` and run it again. When it lists nothing that matters, render `--final` once and
publish: `publish` requires a recorded fresh review of the final run or of its draft with the
same storyboard, scenes, timing and voice. Summarize it under `## Pause test` and
`## First-time viewer` in the teaching review, naming the reviewed run. Keep each finding,
its timestamp, and the frame or source evidence that settled it. Use the
latest matching review. If an older draft lacks the recorded decisions,
review the matching run again before publishing.

For a genuine gap, repair the video and review the new draft. If the
reviewer missed an existing step, inspect the flagged moment and record
one line per verified false alarm in the teaching review. Use the ID from
`findings`, the beat key, the sentence if flagged, and specific frame or
source evidence (at least 15 characters). For example,
`False alarm 0123456789ab-1 | b04 S2 at 01:17 shows the original input beside the result.`
The saved review retains the original findings. A new review issues new IDs.

Start a new read-only session for every independent review, including a recheck.
Give it only the current evidence and the same neutral questions. Keep old scores,
author reasoning, intended fixes and answer keys out of the packet. Compare findings
after the new verdict is frozen. A reviewer given only frames and captions cannot
score pronunciation, vocal rhythm or listening effort.

## Perception and source review

Follow [media review](../../review-course/references/media.md). Run `listen` for the
whole narration and its speech-aligned frames, not just sampled frames: transitions,
current state, referents, useful prior state, pronunciation, joins, captions and
chapter seeks.
Compare source formula entries, assumptions and every Exercise demand. Re-enter
chapters and check orientation. A correct endpoint with missing visible reasoning
does not pass; neither does an early result hidden by choosing a later screenshot.
Record actual inspected intervals and file hashes. Missing listening/playback stays
incomplete in the media review; transcripts, loudness, ASR and frame sheets cannot
substitute for it. It does not stop publication: publish the checked final run and
say that nobody has listened to it yet.

## Report

Say which videos were created, updated, reused or left text-first; the narrator
profile; durations; which checks ran; whether visual review was performed; and what
is pending (for example narration in a language without a voice). Never call a
video verified, accurate or effective beyond what was checked.
