# Verification

Checks prove what they check. A passing render is not a teaching review, and a
teaching review is not proof that students learn.

## Before audio

- `storyboard check` has no errors; its warnings are deliberate.
- Before narrating, read your own storyboard once as a student who knows only school maths
  and has forgotten earlier lectures: every word, symbol or picture is a `concepts` entry
  taught or recalled with a picture before it is said, or plainer phrasing. The rendered
  video gets the fresh check below; this pass only saves a render.
- Teaching review, written to a file you will pass to `publish`: every beat traced to
  its locators; R1 to R12 from [teaching](teaching.md) applied to a concept video, or
  the checks in [exercise walkthroughs](exercise-walkthroughs.md) to a solution video; every formula's
  `typst` compared with its `source_latex`; numbers, directions, units and conditions
  matched; objectives left to practice named. Fix problems first.

## After each render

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
narration with one frame as each sentence ends, checks every working sentence's operation against
its frame, reads the video from the first beat as a newcomer, and records its findings with the
run. A session that compared fewer working sentences than the run has (one that could not open
the packet compares none) records nothing; run it again. Fix what it lists by
showing the step or by removing notation, never by adding more to a crowded frame; render
`--draft` and run it again. When it lists nothing that matters, render `--final` once and
publish: `publish` requires a recorded fresh review of the final run or of its draft with the
same storyboard, scenes, timing and voice. Summarize it under `## Pause test` and
`## First-time viewer` in the teaching review, naming the run. Under `## Pause test`, answer
every sentence the latest fresh review found not shown by its id (`b05 S2: the product is now
written out`, or why it stays); `publish` lists any left unanswered. Showing the step and
running the review again is usually shorter than answering a long list.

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
