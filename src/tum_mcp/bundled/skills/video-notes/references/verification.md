# Verification

Checks prove what they check. A passing render is not a teaching review, and a
teaching review is not proof that students learn.

## Before audio

- `storyboard check` has no errors; its warnings are deliberate.
- First-time viewer pass, written under a `## First-time viewer` heading in the teaching
  review (`publish` refuses a review without it): read the narration as a student who
  knows only school maths and has forgotten earlier lectures, beat by beat. List every
  word, symbol or picture that viewer could not explain at the moment it is said; each
  one is a `concepts` entry taught or recalled with a picture before that beat, or a
  plainer phrasing. A one-line definition with nothing shown does not make it known. The
  checks find course terms and common vocabulary only. You know the material, so you
  cannot see these gaps yourself: start a fresh agent (Claude Code: the Agent tool; Codex:
  `spawn_agent`) and give it only the
  transcript (`videos/.build/STEM/transcript.txt`, written by `storyboard check`) and the storyboard's
  on-screen items, and this brief: "You are a first-year student who knows school
  mathematics only and has forgotten earlier lectures. Read the narration in order. For
  every word, symbol or picture you could not explain in your own words when it is used,
  say where, and whether nothing explained it, it got a one-line definition with nothing
  shown, or it was explained only later." Fix what it finds and record its findings under
  the heading.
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

## Pause test before publishing

The most common loss in lab videos: a sentence names an operation (square the magnitudes,
apply the adjoint, keep one component) while the screen shows only its input or its result.
Work at draft speed: render `--draft`, run `video-notes pause-packet PROJECT STEM --run RUN`
on the draft run, fix, and repeat; render `--final` once, when the draft passes. A final run
costs about five draft runs (a lab author rendered final 18 times for three videos, two thirds
of its time). The pause packet writes one
sheet per working beat with a frame as each sentence ends, the sentences and a brief. Give the
folder to a fresh agent with that brief: in Claude Code the Agent tool, in Codex
`spawn_agent`, with nothing but the folder and the brief. You made the video, so you see the
steps you meant to show; a review you write yourself does not count. A lab series reviewed by
its own author lost four and five steps per video; one reviewed fresh lost one or two. Show every operation it cannot see on
screen while its sentence is spoken, render again, and record the result under a
`## Pause test` heading in the teaching review, saying what was checked and changed, and
name the run id you reviewed: the final run, or the draft run with the same storyboard,
scenes, timing and voice. `publish` refuses a current-rules video whose review lacks either
section's findings or names neither.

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
