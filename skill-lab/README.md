# Skill lab

Dev-only tooling that improves the bundled skills (`src/tum_mcp/bundled/skills/`) from
simulated student runs. It lives in this repository and is never part of the npm package or
the Python wheel. Method inspired by google-research/harness2 (Apache-2.0); prompts are
paraphrased. It runs on macOS and Linux: host profiles are isolated through `HOME`.

A trial is a simulated student: a connected TUM account, an empty folder and a scenario of
student messages. The agent (Claude Code or Codex) discovers the course itself, sets up its
own course project with sync-course, then builds and reviews content with the skills of one
**variant** (this repo at a base commit plus a candidate patch). A round compares variants on
the same scenario, judges the outputs blind and records what each change did.

`lab` below means `uv run skill-lab/lab.py`, run from the repository root.

For review calibration, resume a course checkpoint with `lab run ROUND --variant NAME
--from ROUND/RUN@TURN --plant`, then run `lab calibrate ROUND/RUN`. Planting edits only
the isolated trial workspace. The report gives recall by dimension and rejected-finding
share; existing findings and rejected or unrelated checks do not count as detection.
The catalogue spans all ten dimensions but only plants defects the course can hold.
Raw calibration records contain private course material and stay under `.omo/skill-lab/`.

Trials forward `study visuals` (including `--interact`), `review run-checker` and
`lecture prepare` through
the lab shim to a host broker, because the trial's sandbox has no browser or recording
network access and cannot start a nested session. Only those commands, their supported selectors and a project inside the
trial workspace are allowed. For a checker the trial names only `--packet ID` or `--plans`;
the lab runs it read-only with the trial's own host and model. The broker has a bounded
execution time and does not change the installed student CLI.
Recording preparation accepts canonical TUM-Live recording URLs, known language,
selected frame times and optional previews. The bound course and processor enforce
recording membership and eligible time; credentials stay inside the host processor.
It does not install a recognizer or accept arbitrary URLs, imported-file paths or
runtime-management commands.

Checkpoint reuse compares the materialized installed source and project metadata with
the source run's variant, including differences between base commits. Identical patched
variants can resume; changes to earlier-used skills or code still require a fresh run.
One exception: `--accept-code-drift REASON` resumes despite changed code when no later turn
uses a skill that binds or builds course workspaces (sync-course or a prepare skill), so the
restored content stays fixed input, as for media runs. Each restored project then gets the
variant's generated AGENTS.md instructions, as a sync under that version would write them.
The run records the reason, the changed files and the refreshed projects under `code_drift`.
Restoration pauses only the copied task's old session ownership, retaining its source
requirements and audit history. The source snapshot stays unchanged.

## Local checks

Run the dev-only synthetic tests separately; they are not part of CI:

```sh
uv run pytest skill-lab/tests
uv run ruff check src tests scripts skill-lab
uv run ruff format --check src tests scripts skill-lab
```

The published development guide covers application checks. Keep lab instructions
here so they do not enter the shipped documentation.

## One-time setup (human)

```sh
tum-mcp login          # be a connected student; repeat when the session expires
tum-mcp doctor

lab profile create     # prints one login command per host
CLAUDE_CONFIG_DIR="$PWD/.omo/skill-lab/profiles/claude/config" claude auth login
HOME="$PWD/.omo/skill-lab/profiles/codex/home" codex login
lab profile check      # host login, models, live campus state (no secrets printed)
```

Claude gets its own config folder (`CLAUDE_CONFIG_DIR`; macOS keeps its login in your
keychain under a separate entry) and Codex its own HOME, both under `.omo/skill-lab/profiles/`.
Your real `~/.claude`, `~/.codex`, their session lists and `~/Downloads/TUM Moodle` stay
untouched. Codex fills its model list after its first run in the profile.

Every run first checks the campus connection live and refuses to start unless Moodle is
Ready; a run whose Moodle session expires midway stops as `campus-session-expired`. Run
`tum-mcp login` and select Moodle, then repeat the run.

## Right first, then cheap before expensive

A finding from a judge, a review or a user is a class of mistake, not one instance. Fix it at
the cheapest point that makes it impossible, in this order:

1. **Prevent it by construction.** Make the right thing the default the agent gets without
   trying: a helper that places, sizes or formats correctly, a normalizer applied before use,
   an outline that writes the correct field. Examples: Dirac notation rewritten before Typst
   sets it, legends and symbol names placed in free space by `self.place`, board lines that
   fade in, `rules` written by the outline. Guidance alone is the weakest prevention.
2. **Catch it before the expensive step,** with an error that names the fix: storyboard check
   before narration, scene lint before rendering, a draft render before the final one.
3. **Catch it after rendering** only when nothing earlier can see it (the render trace, a fresh
   pause test). This is the most expensive place; each such finding should prompt asking how
   step 1 or 2 could have caught it.

Test changes on the cheapest level that can show the effect, and promote a change to the next
level only when it passes there. A full trial is the last check, not the first:

| Level | What runs | Cost | Shows |
|---|---|---|---|
| L0 replay | current checks and lint on every stored lab storyboard and scene (`video-replay-lab.py`) | seconds | which rules fire, false positives |
| L1 re-render | existing scenes through the working runtime (`video-notes render WORKSPACE STEM --draft`) | minutes | renderer and trace changes without an author |
| L2 plan trial | a trial that stops when its storyboards pass, judged on narration (`video-viewer.py --narration-only`) | 10-20 min | author behaviour, concept and coverage rules |
| L3 full trial | a scenario to published videos, with G5, G8 and G9 | 30-60 min per video | the teaching outcome |

Judges are noisy, so read them by their spread, not by one run. The same video's newcomer gap
count (G8) moved by about 8 between runs, more than most changes it was meant to compare, while
the pause test (G5, steps lost) and practice transfer (G9, solved of asked) held steady. Decide
on G5 and G9. Use G8 for the terms it names (the fix list) and as a count only when two runs
differ by more than 8 gaps; for a closer call, take the median of three G8 runs of each side.
Never compare a G8 count across judge models or prompts.

### Comparing teaching videos

Freeze the source decisions and the wrong turn each should rule out before an author sees
the case. Match decisions across versions by source, even if the beat keys change. Keep the
answer key outside both workspaces. In a visual-only trial compare the voice, sentence bytes,
cue times and duration first. Use `video_evidence.missing_screen_values` on each matched
group before rendering. Inspect every difference against the source. A diagram might now
encode the missing number, or a sum might have lost both of its inputs.

Use independent sessions for pictures, exact spoken words, and both together. The normal
L2 plan viewer includes screen items and cannot stand in for the words-only condition.
Freeze predictions before revealing results. Follow with changed inputs and a plausible
wrong solution for exercises. Check the original operation and its explanation separately
from whether a model could calculate the answer on its own.

The private judges call [video_evidence.py](skill_lab/video_evidence.py) for G5, G8 and G9.
Keep each raw attempt in a new directory. A missing frame, failed session or incomplete
response is unmeasured. Retry just that evaluation. Adjudicate source disputes. A skipped
decision in a delivered video scores zero in `operation_mean`. A failed delivery stays a
failed delivery. Compare full request times with repairs, review and listening included.
Report render cache hits separately. Keep changes experimental while transfer, cost or
end-to-end timing is unresolved.

For a struggling student's first viewing, call
[`video_student.study(track, captions, questions, output, judge)`](skill_lab/video_student.py)
with one rendered MP4 and its matching VTT, a dictionary of unseen problems keyed by ID,
a new private output path and an explicit `judge(folder, prompt)` callback.
The student diagnostic has no automatic provider. Native lab hosts cannot launch
Neon. Keep external T3 trials separate from native rounds. Start a fresh
session per phase, with no author history. Keep the model fixed across viewing
and solving. The default check expects Neon High. For an explicitly requested
Astra High trial, pass `model=video_student.ASTRA` to both phases. Verify
`codex:gpt-6.3-astra:high` against the requested provider, model and
`reasoningEffort`, and `gpt-6.3-astra` against the executed model. Report
these trials separately. Never switch on failure or quota exhaustion.
Keep raw logs outside the student's folder.
Return `verdict`, the provider's thread ID in `session`, `model_requested`
(`antigravity:gemini-4-neon:high` for Neon from provider, model and thought level),
`model_reported` (the actual `executedModel`, `gemini-4-neon-high` for Neon), the
completed image-open count `opens` and the list of `tools`
used (empty on the exam). For viewing, also return `opened_sheets`, the list of
sheet filenames from successful image reads in the tool log, including repeats.
Return the filenames of complete caption reads in `opened_captions`. Long
transcripts split at cue boundaries into numbered WebVTT files. Check each
read for truncation before counting it.
Put all attempts under one comparison directory.
The shared `.student-sessions` directory rejects repeated identities across
attempts and stages. Every sheet must appear in the log, including the final
partial sheet. Reading one twice cannot make up for a missed sheet.

The first session sees frames every two seconds with timed captions. For
a reviewer that can hear local audio, pass `include_audio=True` to `study`.
The packet adds numbered MP3 clips with start times in seconds. Cuts
prefer caption gaps near 72 seconds. Return `opened_audio` from successful
audio reads, including the final clip. The reviewer must also return a
timestamped `listening` observation. Inspect the log and phrase before
crediting it. Without audio, leave listening unmeasured. Asynchronous
hosts can call `prepare_view(track, captions, folder, include_audio=True)`
on a new `view` folder and use the same `LISTEN` prompt.

Freeze the first session's ratings,
first loss of attention and short notes before the next session sees the questions.
Only the notes cross over. Grade the method, decision, result and check independently
against the sealed key. A correct answer can come from prior knowledge. Check whether
the student could reconstruct the original example too. Sampled frames cannot
settle brief transitions. Compressed clips can introduce artifacts at joins.
Watch and listen to the actual draft. Retention needs a separate delayed test.
Keep this experiment outside normal video production.

For a pacing comparison, run `video_evidence.long_takes(timing)` on each
render's saved `timing.json`. It returns beat, sentence and playback
interval for each recording longer than ten seconds, longest first.
Use the same `seconds` value on both cuts. Compare the share of recordings
and listen where the student lost the thread. Check whether a change of
attention needs a separate cue or the picture needs to hold still. A
fluent reading of a passage can run long. Duration alone never fails a lesson.

If both drafts solve every item, keep those items as regression checks. Freeze
a harder question and key before the next change. Call
`video_student.exam_from_notes(notes, questions, output, judge)` with the exact notes
from each validated view and a new sibling output directory for each attempt.
Keep the original scores. Report what the notes support separately from correct
guesses. Compare each rating and problem individually so a gain in one cannot
hide a loss in another.

## A round

A round judges candidate skills against a **baseline**: runs that already exist, normally the
previous round's result. Nothing is rerun to get it. Only the very first round runs a baseline.

```sh
lab models --host claude
lab models --host codex

# First round only: run the current skills once per author; these runs become the baseline.
lab round new r0 --fresh --scenario course-workspaces --author claude \
  --matrix codex --judge codex:gpt-6.1-sol:xhigh --reason "first baseline"
lab variant r0 base
lab run r0 --variant base --all-authors     # Claude and Codex at once

# Every later round: --from takes the previous round's newest completed run per author as
# the baseline (or name them with --baseline ROUND/RUN, or later with `lab baseline`).
lab round new r1 --from r0 --scenario course-workspaces --author claude \
  --matrix codex --judge codex:gpt-6.1-sol:xhigh --reason "headings"
lab variant r1 candidate --patch .omo/skill-lab/rounds/r1/candidate.patch
lab run r1 --variant candidate --all-authors
lab collect r1
lab judge r1          # each baseline against the newest candidate run by the same author
lab review r1 --run candidate-1   # a workspace only the candidate built gets a single review

# your review of a run: leave passage comments in its app, then add overall notes
lab human r1 --run candidate-1 --note "Exercise guides now read per part."

# write the decision with prompts/reflect.md
lab ledger add r1 --decision .omo/skill-lab/rounds/r1/decision.md
lab round status r1
lab clean --keep 3
```

`lab collect` writes each run's `metrics.json` and saves the full `study report --json`
as `report.json` when available. `report_status` distinguishes `not_measured` (no
project), `failed` (including invalid report JSON), and `measured` (including zero).
The collector counts `quality` flags and counts only the named coverage gap lists:
uninspected sources, core and enrichment outcome gaps, sources without outcomes,
unprepared items, units without outcomes, and the three Exam cheatsheet gap lists.
Review uses `review.gate`. Render records `render.checked` and `render.passed` separately.

`delivery` has one row per requested workspace. Run creation freezes the request from
the scenario's turn `skills` and optional `expected_items` mapping. For example,
`demo-calibration` expects `study/components` regardless of what the demo writes.
Expected keys use `study/UNIT`, `exercises/SET/ITEM`, `exam/concept/KEY`,
`exam/pattern/KEY`, `exam/mock/MOCK/QUESTION`, or `lecture/RECORDING[/ENTRY]`.
An absent workspace has no content index. A partial workspace lacks readable or
expected items or has open readiness checks for the requested items. A complete
workspace has readable items, all expected keys, and passing applicable readiness.
For a content task with zero review rounds, delivery uses its current batch draft
readiness. With no explicit item keys, a workspace row uses its batch items when
available. Formal-review tasks and projects without a content-task batch retain
the item review checks. `review_passed` separately reports the formal review gate.
`delivered`, `lessons_built`, and `exercises_built` are legacy index-presence fields.
In particular, `delivered` means a Study or Exercises index exists, regardless of
what was requested or whether it is ready. An empty `delivery` means the requested
workspaces are unknown or none were declared.

Reports carrying `metrics_definition: requested-delivery-full-report-v3` use the
run's installed variant and browser dependencies to evaluate delivery. A lecture
with chapter bookmarks and no notes or highlights counts as readable. Use
`lab collect ROUND --run RUN --no-visuals` to score a saved run without adding
browser visits to its evidence. If a saved variant can no longer run its assessor,
delivery is `unmeasured` and its problem records the cause. An absent definition
identifies legacy metrics. Do not aggregate across
definitions. Recollect retained runs first, using matching turn prompts to recover
the request for runs that predate the saved request manifest.

Codex reports a thread's token usage
cumulatively, so `tokens` is each thread's final total and `turn_tokens` lists what each
turn added. It also counts command output characters, the plan and packet checker
sessions the broker ran, and the review verdicts by kind (pass, fail, uncertain).

Rounds run one after another. Within a round, `--all-authors` runs the round's author and
its `--matrix` authors at once, one trial per host. The judge pairs runs by author model only:
a baseline and a candidate compare when the same host, model and effort wrote them. Their
scenarios may differ. The judge sees the workspaces both built, and `unjudged` names a
workspace only one built. `sources/A` and `sources/B` retain each candidate's available
materials under their relative course roots. `same_materials` compares relative project
and file names and SHA-256 content digests for all discovered courses. It is `null`
when either inventory is missing or unverifiable. Available files do not establish
which files an author actually read. A candidate's new workspace is judged by `lab review`.

To compare several candidate patches in one round (INV and DOM from `prompts/`), create one
variant per patch, run each, then `lab judge r1 --pairs r0/base-1:inv-1 r0/base-1:dom-1`.
Compose the winners with `prompts/compose.md` into `composed`, run it, and keep it only if
`lab judge r1 --confirm` (both confirmation judges) prefers it.

To score a prediction exam against a real exam the author never saw, keep gold files of
the real sittings under `.omo/skill-lab/exam-forecast/gold/` and the held-out papers under
`exam-forecast/heldout/fold-<fold>/`, away from every input folder. `lab forecast ROUND
--fold F` prints the references from gold alone (no agent): the recurrence ceiling and
the recall of re-sitting the last training paper. `lab forecast ROUND --run RUN --fold F`
has the round's judge tag the run's mock exam from the closed vocabulary, without the
held-out exam, then computes recall, precision and structure in code. It also scans the
run for held-out access, watermark identities and prediction wording; any hit voids it.

Human review outranks the judge. `lab human` stores your notes in
`.omo/skill-lab/rounds/<round>/human/<run>.md` and collects the passage comments you left in
that run's app (`.tum-mcp/comments.json`). The change writers read it first, and the composer
keeps no edit a human finding contradicts. The blind judge never sees it, so its verdict stays
independent. To look at a run's app:

```sh
.omo/skill-lab/rounds/r1/variants/base/venv/bin/python -I -m tum_mcp study serve \
  ~/.skill-lab/workspaces/r1/base-1 --port 8811
```

Models are `host:model:effort[:fast]`; a bare `claude` or `codex` means that host's default author,
`claude:opus:medium` or `codex:gpt-6.2-sol:high` (standard speed). The optional `fast` tier selects
Codex priority service for supported models; omitting it means standard speed. Claude takes an alias (`opus`, `sonnet`, `haiku`, `fable`)
or a `claude-*` name with `low|medium|high|xhigh|max`; Codex takes a model from its list with
a supported effort. Judges default to `claude:claude-opus-5-5:xhigh` and
`codex:gpt-6.1-sol:xhigh` for confirmation; `ultra` is refused for judging. A baseline and
its candidates compare only within one host, model and effort; `--author` on `lab run` starts
another comparison group. A run whose host reports a different model is marked
`invalid-model`. Quality comparisons still work across speed tiers, but timing deltas and
ratios between fast and standard runs are not comparable; two fast runs can be compared.

Codex trials install the candidate's course-task guards alongside its skills and
filtered MCP entry. The lab verifies their enabled state and trusts only those exact
definitions through Codex's native hooks API. The guard uses the candidate's Python
backend; a stale guard from an older experiment cannot certify its task. Failure to
load or verify these guards stops installation before the model run. Other hook
entries are preserved.

## Judge attempts and eligibility

Each pair, review or forecast uses a separate attempt directory. The round charges
a session immediately before dispatch. Interrupted launches still count even when
there is no result. Inspect the launch records and raw outputs before changing a budget.
Earlier result files count once when they predate launch records.

Quality comparisons require the same host, model, effort, scenario and stage. The
speed tier can differ for quality, but time comparisons also require the same tier and
source inventory. A paired decision needs both complete scorecards, evidence and
a verified model for every judge. A missing or different source inventory prevents
an automatic win. The legacy `delivered` field still describes Study or Exercises.
Check the requested `delivery`, `stage`, `eligible` and `review_passed` separately.

## Offline exam comparison

Use `exam-transfer-fai` for Search or `exam-transfer-rts` for global time and interval
measurement in Real-Time Systems. Before creating the round, place the approved local
subset in `exam-transfer/fixtures/fai/` or `exam-transfer/fixtures/rts/` under the lab
state directory (normally `.omo/skill-lab/`). Keep each course separate. The fixture
contains a local course binding, generated project instructions, selected PDFs, any necessary
figures, and only the relevant Lessons and Exercises. Inspect those records for held-out
answers and stale citations. Keep keys, learner work, previous exam outputs and test material
outside the fixture. Complete the handbook and its review fields before freezing the
fixture. Changes to AGENTS.md, the handbook, state or any supplied tree make an attempt
ineligible. The draft must finish the sheet and patterns batch with positive readiness.
Review uses that exact checkpoint and requires a fresh passed round for the same batch.
The controller checks allowed paths and pins file hashes. It cannot
decide whether a passage gives away an answer. The host receives the supplied course
directories as read-only inputs. The lab checks their contents after successful turns
and on checkpoint restore. Keep a changed-input attempt for diagnosis only.

```sh
lab round new search-pair --fresh --scenario exam-transfer-fai \
  --author codex:gpt-6.3-astra:medium:fast --budget-runs 4 --budget-judges 0 \
  --turn-timeout-min 30 --reason 'Compare one retrieval change on the frozen subset'
lab variant search-pair base
lab run search-pair --variant base --until 1
lab run search-pair --variant base --from base-1@1
```

Record the draft result before the next stage. Review uses a fresh session on the
completed draft, with the same model, installed variant and input inventory. Use the actual
draft run ID in the checkpoint. Each arm has one slot per stage. Drafting permits three
plan checker launches. One review round can split into many packets, each needing a fresh
checker, so the review slot permits up to 24 launches. Include verification when sizing
the family. Before a new group of checks, the broker counts launches already spent
(including retries) plus unanswered packets. If the group cannot fit, it stops before
spending more calls. Concurrent requests still share the same launch limit. Both stages
retain the offline broker and 30-minute limit. A refusal or an unfinished task remains
a failed stage. A completed host turn alone does not establish a passed review.

The two verification passes in a round and the checker launch limit are separate.
If the round ends with `budget_spent`, compare `review status` with the scorecard.
The scorecard records the state at close. Later repairs still need a fresh check.
Keep any separately requested follow-up on a private copy and report its result
separately. A later pass cannot qualify the original one-round comparison.

Only after a demonstrated miss, install the candidate with `lab variant search-pair
candidate --patch PATH` and repeat both stages using its own draft. Compare like stages.
Keep solver trials and hidden scoring material private and separate from the author.
Only add a sanitised decision to the ledger. A model's answer or elapsed time cannot
establish a learner's gain.


## Boundaries

- Campus access is read-only. A filter in front of the TUM server hides and refuses
  `tum_logout`, `tum_connect`, `moodle_login`, `moodle_logout`, `moodle_clear_cache`,
  `zulip_save_checkpoint` and any tool marked destructive. The trial's `tum-mcp` command
  refuses `login`, `logout`, `setup`, `install`, `uninstall`, `update`, `manage`, `serve` and
  `study publish`.
- Claude trials cannot use web tools, `git push`, `gh`, `curl`, `wget` or `npm publish`.
  Codex trials run in the workspace-write sandbox without shell network; the TUM server runs
  outside the shell sandbox.
- Variants may change skills and study-side code, never campus, session, install or lab code.
- One live trial per host profile: a trial installs its variant into, and clears the logs of,
  its host's profile. A Claude and a Codex trial run side by side. `SKILL_LAB_SLOT=s2` selects
  a separate profile (`profiles/<host>-s2`), logged in on its own, so several trials of one
  host can run side by side. Downloads go to a folder per run.
- Each run's workspace lives outside this repository, in `~/.skill-lab/workspaces/`
  (linked from the run folder), so the trial agent never reads this repo's `AGENTS.md`.
- After the last turn the lab keeps only redacted transcripts: TUMonline, Zulip, personal
  records, forum reads and feedback become byte counts and hashes. A credential scan
  quarantines a run on any hit. Raw host session logs in the profile are deleted.
- Everything real stays in the gitignored `.omo/skill-lab/`. The synthetic tests in
  `skill-lab/tests/` run locally (`uv run pytest skill-lab/tests`), not in CI; they never
  log in, read campus or run a trial.

## Layout

| Path | Purpose |
| --- | --- |
| `lab.py`, `skill_lab/` | the command line and its modules |
| `prompts/` | change writers (INV, DOM), composer, reflector, judge |
| `scenarios/` | generic student scenarios; local overrides in `.omo/skill-lab/scenarios/` |
| `ledger.md` | sanitized round entries |
| `tests/` | synthetic-fixture tests |
