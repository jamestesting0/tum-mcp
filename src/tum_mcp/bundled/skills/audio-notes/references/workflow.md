# Prepared course to maintained audio

## Inputs and scope

Read AGENTS.md, the Study files under app/study/, the Exercise files under
app/exercises/ or the Exam files under app/exam/,
relevant .tum-mcp/state.json entries and existing audio records. Use the content schema already used by prepare-study;
`tum-mcp study schema content --definition NAME` describes an unfamiliar definition's fields. Reuse an existing source
check; otherwise `tum-mcp study inspect PROJECT` identifies stale units without
refreshing campus websites. A hash mismatch requires content review by the skill that
owns the source workspace (prepare-study for Study, prepare-exercises for Exercises,
prepare-exams for Exam), not an automatic rebind by audio-notes.

The prepared website is the only course-content input. Prefer `tum-mcp audio-notes brief`
to read a compact, spoiler-free projection of the assigned sources rather than opening raw
unit JSON files (which include practice questions, raw SVGs, and Explore sections). Include
distinct concepts and qualifications from the core blocks and flashcards; NEVER read or
adapt Study practice `questions` (prompts, options, scenarios, numbers, or feedback) or Exam
`drill` items into audio scripts so practice stays unspoiled.

If a requested workspace has not been prepared, complete its skill first when the
user's request includes that work. An audio-only request does not authorize
new course authoring, source refreshes, publication or campus actions. Continue
unblocked categories and report any unavailable or stale inputs.

## Single output root

Use PROJECT/audio/ directly. Do not add another course-named wrapper directory.

```text
audio/
  README.md                  Playback, actual voice, durations and update instructions
  SOURCES.md                 Prepared content identity and original source locators
  COVERAGE.md                Current coverage and unresolved gaps
  manifest.json              Published category receipts (written by publish)
  plan.json                  Desired categories, hashes and pending changes (publish keeps it current)
  voice.json                 Voice profiles: provider, route, voice, language, model, settings
  playlist.m3u               Relative tracks/ paths in the intended study order (publish)
  categories/01_category.json  The category script you write and check
  scripts/01_category.txt    Published editable narration
  tracks/01_category.m4a     One published audio file per category
  chapters/01_category.json  Section titles and measured start/end seconds
  .build/                    Candidates, chunks, downloads, logs and QA evidence
  archive/                   Recoverable superseded published files and receipts
```

Use matching stems across scripts, tracks and chapters. New stems use a minimum
two-digit numeric prefix and lowercase ASCII words separated by hyphens, such as
01_security-foundations. Assign a stable category key separately from its title.
Preserve existing stems/prefixes, even across title or playlist-order changes;
append unused numbers for new categories instead of renumbering existing files.
Disambiguate colliding slugs with the category key. Playlist order follows the
course sequence; it need not match a newly changed numeric order.

Use relative POSIX paths for course artifacts in records and playlists, all confined
to audio/, including on Windows. Reject absolute paths, parent traversal and
symlinks that escape that root. Preserve unrecognized files; do not treat the
directory as disposable. Configure speech downloads and temporary course outputs
under .build/. If a browser forces its own temporary download location, immediately
move the returned file into .build/ and leave no additional speech artifacts there.
Reusable model downloads and runtimes are the exception: use the host's shared
user storage in [local Kokoro setup](kokoro.md), not per-project copies. Track shared
dependencies by version/hash separately from course artifact paths. Provider
credentials stay in the established secret store/environment, never in audio/.

## Stable categories, modes, series and complete coverage

New unplanned lesson and exercise briefs and outlines default to `preview` under
`rules: 2`. Plans and existing scripts keep their explicit modes. Use a distinct
key and stem per mode. Preview coverage means spoken orientation to every objective
or every statement block in the preview brief, with no deferred items. Use the
listed aliases even if hiding a hint leaves a gap. Never count that as a worked
solution. The other modes are `study` (teach a Study unit from
scratch, split into a plan-owned multi-part series when heavy), `revision` (Exam decision
families by default, or explicitly requested Study-unit Revision), and `walkthrough`
(prepared exercises). A single Study unit may have **both** a `study` track/series and a
separate `revision` track with distinct keys and stems, but at most one active standalone
track or series per mode.

Series membership and per-part locator partitioning come from `audio/plan.json` (written via
`audio-notes plan`). Scripts fulfill their planned assignment and cannot self-declare series
membership or alter their assigned scope. Within a multi-part Study series, every required
block belongs to exactly one owning part, while broad learning objectives may span parts; no
Study objective may be deferred to `left_to_page`. Register all stems of a planned series
together in one `study task start --media ...` call; `study task finish` rejects incomplete
series.

`sources [--unit KEY | --topic KEY]` prints each source's required parts with fingerprints:
Study units and exercises list `preview_required`. Study units list full `required` (blocks and objectives) and `revision_required`
(objectives plus definitions, formulas, and pitfall/note callouts); exercises list statement
parts, guide steps, and answers; Exam patterns list cues, workflow steps, cases, marking,
pitfalls, variations, and examples (never drills); Exam concepts list one part. In
Study-unit Revision, also cover any extra block (such as a comparison table) needed to fulfill
an objective's decisions without deferring non-required blocks to `left_to_page`.

`outline` copies the assigned parts into a `rules: 2` draft with collision-proof chapter keys
(`concept-KEY` / `pattern-KEY` for Exam items). Blocks have no stable IDs, so `check`
compares copied fingerprints against current content. For full lessons, map each substantive concept,
definition, nonredundant example, mechanism, condition, comparison, and limitation to a named
chapter. COVERAGE.md lists parts left to the page and anything still unpublished.

## Change detection and receipts

`publish` computes every fingerprint and receipt: the semantic hash of each Study
unit (teaching content, not layout, citations or navigation) or Exam item
(everything but its citations), the category hash over its title and ordered units,
exact file hashes, the voice profile, narration chunk hashes and the validation
evidence. `study report PROJECT --section review` reads them back and marks a track
stale when its sources' teaching changes. Do not compute or edit these records by
hand.

Keep actual profiles per category; voice.json's preferred/fallback policy is not
proof that a track used that provider. On authorized Kokoro fallback, mark the
affected category's old-provider chunks ineligible for the new candidate and
generate that whole category with the selected Kokoro profile. Reuse unaffected
published categories. Record the fallback reason and pending/completed state under
.build/ so interrupted runs resume without retrying a known ElevenLabs gate.

Check the teaching review for every requested category before deciding reuse,
including metadata-only updates. Missing evidence or changed narration guidance
requires the review below even when the source and audio hashes still match.

| Comparison with published receipt | Required action |
| --- | --- |
| No receipt or new category | Write and generate the new category. |
| Added/changed teaching within a category | Revise its narration and affected chunks, then assemble a complete replacement track. |
| Authorized provider fallback for a category | Regenerate the full category with one profile; retain the previous usable track until validation succeeds. |
| Content removed or moved | Reconcile both affected categories and their coverage; retire empty categories from the active playlist with recoverable archives. |
| Only source references or navigation order changed | Review provenance/mapping and update records/playlist without resynthesizing identical speech. |
| Same inputs, profile, valid published file hashes and current teaching review | Reuse the existing category. |
| Teaching review absent or narration guidance changed | Review the existing script; backfill evidence if it passes, otherwise revise only affected speech and regenerate the changed chunks. |
| Missing, corrupt or externally edited file | Regenerate missing/corrupt output; preserve and reconcile personal edits before replacing them. |
| Script exists but track is absent/unverified | Resume generation; coverage is still pending. |

When no manifest exists, preserve any existing files as unverified and plan current
targets. Do not infer coverage, provider identity or an adoption/migration workflow
from filenames.

## Generation, validation and publication

Author via `brief` + compact draft + `compile` (or section-grouped `outline` + `check`);
`audio/categories/STEM.json` is the canonical script where sentences, chapters, pauses, and
coverage live. Complete the [teaching check](narration.md#teaching-check-before-synthesis)
on the whole script before synthesis, then save candidate notes to
`.build/STEM/candidate-review.md` (NEVER overwrite `.build/STEM/teaching-review.md` directly,
as that path holds the last committed publication's evidence): units, chapter-to-locator
mapping, walkthrough treatment decisions, parts left to the page, word count, and the failed
checks you repaired. Write "not applicable" for checks with no relevant source material; never
invent recall prompts or a numerical learning score. Fix clear in-scope problems yourself.

For local Kokoro, `synthesize PROJECT STEM [STEM ...]` resolves the shared runtime and verified
model cache, reuses unchanged speech across sentence edits or chapter regroupings via the
course-local text-keyed chunk cache (`.build/.chunk-cache/`), and synthesizes missing chunks in
one amortized CPU session. `narration` lists one file per sentence for external providers; its
name hashes text and voice profile (not pause timings), so pause-only edits reuse all existing
TTS chunks while invalidating assembly and listening evidence. For a new voice/profile, test a
short passage first (voice guidance).

`publish` holds the shared `audio.lock`, revalidates the script against the current plan and
source hashes, stages every output (track, script, chapters, `.build` evidence including
`teaching-review.md` and `timeline.json`, `plan.json`, `manifest.json`, and `playlist.m3u`),
and installs them via same-filesystem temp staging and rename swaps with rollback on failure,
so any error preserves the prior valid publication intact. Explicit chapter `pauses` replace
(never stack onto) the default gap. `publish` refuses missing or stale coverage, stale plans,
unplanned series, retired keys, deferred Study objectives, `predict` pauses in revision or at
chapter end, unspeakable symbols, absent narration files, or tracks that fail AAC M4A, decode,
-16 LUFS (±1 LU), -1.5 dBTP, or chapter checks. Never hand-write `manifest.json` or
`plan.json`; use `audio-notes plan` and `audio-notes publish`. All playback surfaces (local
app, hosted export, `playlist.m3u`, and downloadable ZIP) read ONLY active tracks in
`plan.category_order`. Update README.md and COVERAGE.md from the published receipts.

A published track has signal, script and coverage evidence, not listening
evidence. Publish it anyway: the student asked for audio. Report what was and was
not heard; the media review keeps delivery unscored until someone listens.

For a word reported inside a pause, listen from the end of one sentence
through the start of the next. A repeated word can be assigned to the wrong
side of the break. Check the actual onset against the timeline before
changing the pace. If the recording is clear, document what you heard at
those times with `--dispose`. A planned pause alone cannot settle the flag.

## Explore boundary

Default category lessons use core blocks and flashcards (never practice questions or drills).
Exclude `Unit.explore` from required narration, minutes and core coverage claims.
Do not silently promote optional context; an explicit request for supplementary audio
needs its own stated scope. See [Explore](../../prepare-study/references/explore.md).
