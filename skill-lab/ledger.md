# Skill lab ledger

One entry per round, added with `lab ledger add ROUND --decision FILE`. Entries are written in
general terms: no course text, quotes, names, links, local paths or personal data. Raw evidence
stays in the gitignored `.omo/skill-lab/`. Later rounds read this file first.

## pattern-pilot-3 (2026-11-01)

- scenario: exam-patterns; confirm: None
- author: codex:gpt-6.1-terra:xhigh; probe judge: codex:gpt-6.1-sol:xhigh
- base: WORKTREE + 0 patch(es)

### Weakness
Exam patterns taught forking methods as flat step lists with prose pitfalls; picked by human
review of the course app and the user's own revision notes.

### Edits
| File | Change | Observed difference | Verdict |
| --- | --- | --- | --- |
| prepare-exams patterns reference | Decision steps with cases, one guided example per case, practice per case, wrong/right/why pitfalls | Course A: every pattern gained a decision step, but each invented a degenerate input (an empty sample, a single object) to have one; which-case feedback for the wrong case only said it did not apply. Pitfalls showed real wrong and corrected lines. | confounded |
| prepare-exams patterns reference, revised after course A | Forks only where exam questions need different moves; no degenerate inputs; feedback names the deciding given | Course B: no degenerate cases and feedback named the givens, but both patterns used a first-step decision to merge separate methods under the pattern limit, leaving a vague "apply the selected operation" step. | confounded |
| review-course skill, profiles, rubric and gallery | Patterns scored as items with pattern checks and calibration cases | Course A's review: the reviewer flagged practice that reused the example setting, but missed the invented forks and the weak feedback, and left most dimensions unscored because browser checks cannot run in the trial sandbox. | no observed effect |
| review-course gallery, degenerate-fork case added after course A | One calibration case for an invented fork | Course B's review: the reviewer flagged the merged methods under fork placement but kept them to respect the pattern limit, and again left the dimensions that need a browser unscored. | confounded |
| prepare-exams and review-course, revised after course B | A pattern limit is met by covering fewer question families, never by merging methods; pattern questions before scoring; every dimension scored when a check cannot run; merged-methods calibration case | Not yet re-run. | confounded |
| lab variant install | The working-tree base now includes new untracked, non-ignored files | The first runs lacked two new app modules and a guide page, so the review could not render; the rerun install contained them. | helped |

### Lesson
Cue: a skill adds an optional structure with completeness rules. Lesson: in the prepare-exams
patterns reference, say when the structure is not used and name its misuses (invented
degenerate cases, merged methods); add each misuse as a review calibration case. Evidence: the
first two rows. Confidence: low, one run per course. Models: codex gpt-6.1-terra xhigh.

### Decision
Revised. Keep the decision-step design and ship the guidance revisions; re-test on a course with
several past papers, and in a trial host that can run the browser checks, before relying on the
review checks. Not committed yet.

## formula-meanings (2026-11-01)

- scenario: exam-patterns-quantum; confirm: None
- author: codex:gpt-6.1-terra:xhigh; probe judge: codex:gpt-6.1-sol:xhigh
- base: WORKTREE + 0 patch(es)

### Weakness
Formulas outside Study gave no way to recall what their variables mean; picked by human
review of the course app.

### Edits
| File | Change | Observed difference | Verdict |
| --- | --- | --- | --- |
| Schema, build and app (variable meanings) | Derivations and applied formulas carry `symbols`; applied and cheatsheet formulas require them; a meaning reaches every formula of its context; a click opens it | One trial on a formula-heavy course: every applied formula carried meanings; Study derivations marked only compound or earlier-defined variables (two to five per lesson); no renamed, echoed or unexplained prompts. | confounded |
| prepare-study variables reference, linked from the three prepare skills | When a variable needs a meaning, when to leave it, how to phrase it, once per context | Meanings were short and contextual; the same meaning was still written again on several formulas of one pattern, and bit-index meanings stayed generic. | confounded |
| review-course rubric, profiles and calibration | `clarity.symbols_recall`; a meaning shown on demand is the one explanation | The review scored every dimension, capping the browser-dependent ones at 2, where the previous run left them unscored. | helped |
| prepare-exams patterns reference (earlier revisions, first re-run) | No invented forks; one pattern per method under a pattern limit | Both patterns were single methods without decision steps; no invented degenerate cases. | confounded |
| LaTeX validation | Reject control characters, which single-backslash JSON escapes produce | The trial wrote four such strings before the check existed; the build had accepted them. Its own review repaired them. | not yet re-run |
| study report | `redeclared_meaning` prompt for a meaning written on several formulas of one context | Added after this run. | not yet re-run |

### Lesson
Cue: a skill asks authors for LaTeX inside JSON. Lesson: validate LaTeX strings for control
characters at build time, since single-backslash escapes pass every other check. Evidence: the
LaTeX validation row. Confidence: medium, four cases in one run. Models: codex gpt-6.1-terra
xhigh.

### Decision
Shipped to the working tree. Keep variable meanings as designed; re-test the report prompts and
the escape check on the next real course preparation, including an exercise sheet. Not
committed yet.

## cohesion-polish (2026-11-01)

- scenario: exercises-quantum; confirm: None
- author: codex:gpt-6.1-terra:xhigh; probe judge: codex:gpt-6.1-sol:xhigh
- base: WORKTREE + 0 patch(es)

### Weakness
Human review of the course app: misaligned derivations, repeated or wrong variable marks,
pitfalls without context, uneven control spacing, stale comments, and Study prose with abrupt
transitions; exercises were not yet piloted.

### Edits
| File | Change | Observed difference | Verdict |
| --- | --- | --- | --- |
| prepare-exams patterns reference and schema | Pitfalls need a `situation` | When the build rejected the four existing pitfalls, the trial gave each a specific task moment, naming the formula or state involved. | helped |
| Variables reference and schema (decorated forms, task quantities, generic meanings) | Decorated variables need their own meaning; lone letters count in tasks | The guided exercise defined its givens in a table and gave the polar-form variables specific meanings; no unexplained, generic or renamed prompts; one unexplained prompt left in a lesson. | confounded |
| Figures reference and app (LaTeX labels) | A math label is written as inline LaTeX and typeset | The new lesson's drawing labelled its point as LaTeX, rendered like the text. | helped |
| review-course rubric, profiles and calibration (Cohesion) | Tenth item dimension | Every item scored Cohesion 3 with evidence that describes order and placement, not a quoted transition; the review recorded no content finding on eight items. | not yet re-run |

### Lesson
Cue: a review scores its own course in the session that wrote it. Lesson: a 3 needs evidence
tied to each check and to a passage, or the review passes everything. Evidence: the Cohesion
row. Confidence: medium, every item in one run. Models: codex gpt-6.1-terra xhigh.

### Decision
Shipped to the working tree. Keep the situation field, LaTeX figure labels and variable rules;
an extra lesson the review adds for understanding is fine. Plan check-level review evidence
next and re-test Cohesion then. Not committed yet.

## review-rigor (2026-11-01)

- scenario: review-quantum; confirm: None
- author: codex:gpt-6.1-terra:xhigh; probe judge: codex:gpt-6.1-sol:xhigh
- base: WORKTREE + 0 patch(es)

### Weakness

One Codex gpt-6.1-terra xhigh review turn (4 min) on the cohesion-polish quantum course with seven planted defects found and undid 5 of 7: the wrong result, the meta line, the described pitfall, the dropped section opening and the misplaced section. It missed a paragraph whose point was moved to its end (cohesion.point_first) and a derivation whose variable meanings were removed. It never ran `study review-pack` and wrote no scorecard: because the browser interaction pass could not run in the sandbox, it left every item stale. `study visuals --exam` crashed on untitled Exam figures.

### Edits

- review-course: each pass starts from its review-pack, a fresh session gets the pack as its brief, and the scorecard is always saved; a pass that could not run in full is recorded and caps its dimensions at 2.
- study visuals: an untitled Exam visual is headed by its key (test added).
- lab calibrate: each defect is checked as undone (opening, order and meanings restored, or probe text gone), findings from before planting are ignored, and defects sit in separate blocks.
- Completion audit: per-check closest calls now require a quote, its exact content path and a reason; findings need a real check, location and fix, and item scores must equal their accepted findings' severities. Checks-passed counts exclude unexamined checks. Report-proven failures are prefilled; heuristic silence does not count as semantic success.
- The calibration catalogue now covers all ten dimensions. Rejected findings and findings for a different check cannot count as detection. The host broker allows only supported visual-check options and workspace-bound projects, with a bounded execution time.

### Lesson

The render broker works: the trial ran `study visuals` on the host and fixed its own label overlaps from the result. A review skill that makes its record depend on checks the host cannot run gets no record at all; the record must be saved with the gap named.

### Decision

Keep the implementation and its regression gates. The pilot corrected 5 of 7 seeded defects,
but it produced no current verified scorecard; this measures corrections, not validated
reviewer recall. The post-pilot skill changes have not had a second model trial under the
one-pilot budget. No claim of improved reviewer accuracy is established. Interaction review
still needs a browser session. The MCP spike was omitted in favor of the smaller lab-only
shim broker, whose actual host render execution was demonstrated by this trial.

## cheatsheet-coverage (2026-11-02)

- scenario: cheatsheet-fai; confirm: None
- author: codex:gpt-6.1-terra:xhigh; probe judge: codex:gpt-6.1-sol:xhigh
- base: WORKTREE + 0 patch(es); resumed from pattern-pilot-3/fixed-1@5 (FAI)

### Weakness

One Codex gpt-6.1-terra xhigh trial (two turns, about 7 minutes) wrote a twelve-entry sheet for
two topics with section paths, two `workflow_from` methods and ten exam requirements, then ran
`study review-pack --item exam/sheet --pass cheatsheet` and saved a scored sheet review with one
accepted representation finding. Every requirement came from the past exam: the report listed
17 content sources without requirements, and the review still scored coverage 3. Pitfalls and
details typed mathematics as characters (Greek letters, ≥, m−1), two displayed formulas wrote
quotients with a slash, one line repeated its own formula, and meaning lists that named a
variable as bare LaTeX (`\lambda` instead of `\(\lambda\)`) showed the raw command in the app.
The entries were formula-led, which fits these statistics topics; a significance entry that
reads naturally as a two-by-two decision table stayed a line, and the review did not flag it.

### Edits

- Coverage: `unrecorded_sources` is an invariant on the sheet's coverage, raised while any
  current content source has no exam requirement; the sheet cannot score coverage 3 with it open.
  The cheatsheet guide says a request limited to one past exam or some topics still reads the
  lecture material, and an unrelated source gets one `out_of_scope` requirement with a reason.
- `exam-report` and the sheet's review pack report typed mathematics (`sheet_plain_math`,
  invariant), slash quotients in displayed formulas (`slash_quotient`, fix or keep; units and
  derivatives excluded) and a line repeating its formula (`line_repeats_formula`).
- App: meaning-list symbols render as mathematics whether written `\(\lambda\)` or `\lambda`,
  in cheatsheet entries and Study formula blocks (browser regression added).
- Notation: a slash inside a fraction avoids nesting another fraction.

### Lesson

The new review route works end to end: the trial found the pass, saved a verified sheet review
and used sections and `workflow_from` unprompted. Advisory report lines were read but not acted
on; a coverage gap must be an invariant to change a score.

### Decision

Keep the implementation and the post-pilot gates. Representation diversity on non-formula
material is not yet shown by a trial: this course's sampled topics were formula-led. The
post-pilot fixes have tests and a rebuilt view of the trial's sheet but no second paid trial.
No lecture trial was run, by the user's choice.

## cheatsheet-coverage-2 and cheatsheet-coverage-3 (2026-11-02)

- scenarios: cheatsheet-fai-2 (resumed from pattern-pilot-3/fixed-1@5), cheatsheet-fai-fresh (empty folder)
- author: codex:gpt-6.1-terra:xhigh; base: WORKTREE + 0 patch(es)

### Weakness

Neither trial could test non-formula cheatsheet material. Both chose two non-statistics lectures
(search, constraint satisfaction, intelligent agents) and declined to author entries because only
text extracts of the slides were local: a resumed run has no original files (the lab removes each
run's downloads), and the fresh sync stored text records only. Following prepare-exams ("look at
every slide page you rely on"), the agent asked for the PDFs instead of writing from extracts.

### Decision

No skill change. Declining to author from unverifiable extracts is the intended behaviour. The lab
cannot yet supply original Moodle files to a Codex trial, so representation diversity on
non-formula material remains untested by a trial.

## cheatsheet-coverage-4 (2026-11-02)

- scenario: cheatsheet-fai-fresh (empty folder); author: codex:gpt-6.1-terra:xhigh; base: WORKTREE
- lab fix first: Codex trials get their Moodle download folder as an extra writable folder

### Weakness

The trial synced FAI, downloaded the lecture PDFs and wrote twelve entries on search and constraint
satisfaction in sections, then reviewed them (turns of 9, 25 and 37 minutes). Coverage now held:
56 exam requirements over 41 sources, 31 of them `out_of_scope` with reasons. Entries were mostly
text with two tables; a variable legend was written as a prose paragraph and table cells typed
variables as plain letters (`b,d`), and nothing flagged either. The review scored clarity,
representation and organization 2 only because it could not open the app interactively, not for
content: the save-with-gap rule capped content dimensions a browser check does not judge. The run
ended "failed" on a host websocket disconnect after the last turn's work was saved.

### Decision

Keep. Follow-ups (user): desktop-only checks by default; Study prose checks and variable meanings
for maths in cheatsheet details; a collapse control for long entries; only checks that need the
browser cap the dimensions they judge.

## pilot-terra-high (2026-11-05)

- scenario: workspace-sections; confirm: None
- author: codex:gpt-6.1-terra:high; probe judge: codex:gpt-6.1-sol:xhigh
- base: WORKTREE + 0 patch(es)

### Weakness
A cheap pilot (one Study lesson, one guided exercise, one cheatsheet section; 18 minutes)
of the per-item review-loop harness. The agent followed the draft checks, but: the plan gate
was self-checked yet recorded as fresh (`plan-record` defaulted to fresh) and no command could
check plans freshly; a definition taught only by restating itself passed the plan check; the
cheatsheet was never linted, and its lint failed on a course-wide coverage flag no scoped
draft can clear; the snapshot error hid its cause and the content contract described the
per-item layout wrongly, so the agent read the package source; the lab refused `--interact`;
text-only scenario questions and a visual-free guide raised nothing; a link-less two-entry
semester map took a full screen; the student message cited a skill file.

### Edits
| File | Change | Observed difference | Verdict |
| --- | --- | --- | --- |
| sync, lint, plans, report, exam map | Snapshot errors name the field; lint lists items and does not block on course-wide flags; definitions need an example; advisory text_only_question flag; map hidden without links | On the trial's course the new checks fire where the review later found problems | keep |
| review CLI, runner | `run-checker --plans`; `plan-record` defaults to same | Synthetic tests | keep |
| lab broker and shim | `--interact`, `--json` and a lab-chosen read-only checker on the host | The next round's trial ran every interaction check | keep |
| prepare skills, content contract | Sheet lint, per-item layout, plan gate commands, asking without citing files, derived outcome states | Not yet re-run | pending |

### Lesson
Cheap trials expose harness friction fast: every time the agent read the package source, a
message or contract was missing. Self-checks must be recorded as such by default.

### Decision
Keep all. Confidence: medium, one run; content edits not yet exercised by a new authoring trial.

## loop-terra-high (2026-11-05)

- scenario: workspace-sections-review; confirm: None
- author: codex:gpt-6.1-terra:high; probe judge: codex:gpt-6.1-sol:xhigh
- base: WORKTREE + 0 patch(es)

### Weakness
The review loop's first trial (two rounds, 6 minutes) on the pilot's course after its fixes.
Checkers were host subagents forked from the maker's session, so not fresh. The one-section
cheatsheet could never pass: a course-wide flag (sources without exam requirements) became a
coverage finding against the item. Seven `review fix` calls failed on a content error that
named the merged document path instead of the item file. Checkers passed the text-only
advisory flags without ruling on them. The last round's fixes ended unverified, so 1 of 3
items passed. The agent guessed lint arguments and `--help` went to the broker.

### Edits
| File | Change | Observed difference | Verdict |
| --- | --- | --- | --- |
| review loop, checks registry | Course-wide flags hold a separate `course` gate entry; sheet inventory check scoped to sources the sheet read; scorecard and status count fixes awaiting a check | On the trial's course the sheet's coverage now shows under `course`; status names the extend step | keep |
| content errors, lint, shim | Errors name the item file; lint all items or a bare key; help runs locally | Synthetic tests | keep |
| review-course skill, checker prompt | Forked subagents are not fresh; every report flag is a finding or ruled out in evidence | Not yet re-run | pending |

### Lesson
A scoped review must separate item quality from course-wide coverage, and a host's subagents
are fresh only if they start empty. The last round's fixes always end unverified; say so.

### Decision
Keep all. The loop itself worked end to end: packets, records, fixes, verification and the
gate behaved as designed; 11 findings opened, 5 verified, none rejected. Confidence: low, one run.

## loop-quality (2026-11-06)

- scenario: workspace-sections-review; confirm: None
- author: codex:gpt-6.1-terra:high; probe judge: codex:gpt-6.1-sol:xhigh
- base: WORKTREE + 0 patch(es)

### Weakness

The earlier two-round baseline passed informal definitions, prose-heavy explanation
and text-only practice. This candidate used the same saved starting point and model;
the baseline was not rerun.

### Edits

Per-concept teaching evidence, refined-definition flags, quoted verification of
rewritten passages and required advisory rulings were exercised by the candidate.
Its two rounds took 20.4 minutes, versus 6.2 for the saved baseline. The candidate
corrected both definitions to the precise conditional form, added a concrete test
instance and improved the opening. It recorded 29 findings versus 11 in the baseline,
but those totals do not measure recall. Invalid visual answers and queued broker
requests prevented an efficient, fully verified result. The gate stayed closed.

Post-trial corrections make missing question context non-waivable, flag run-together
labelled steps, demand source evidence for objectives, and show exchanges instead of
narrating them. A finding ruling must name its relevant check. The runner permits one
targeted answer repair, broker requests run independently, and plan errors name the
needed example link. A measured zero-gap definition transition was repaired.

### Lesson

A required ruling is insufficient when a checker can waive a true invariant.
Use code for reliable missing-context detection, require a relevant finding for a
finding ruling, and keep semantic checks critical of their own source interpretation.
One candidate is evidence of better corrections, not proof of general reviewer
accuracy or final content quality.

### Decision

Keep the harness corrections and their focused tests. The raw candidate is not
gate-passing: 18 fixes await fresh verification and other sheet gaps remain open.
Post-trial semantic guidance has not had a third model run. Preserve that limit
rather than calling this content ready to publish. No baseline rerun or release.

## search-quality (2026-11-06)

- scenario: search-sections-review; confirm: None
- author: codex:gpt-6.1-terra:high; probe judge: codex:gpt-6.1-sol:xhigh
- base: WORKTREE + 0 patch(es)

### Weakness

The conceptual pilot did not establish that harder procedural teaching would work.
This fresh authoring trial prepared one algorithmic lesson, one released exercise
and one sheet section, followed by at most two review rounds.

### Edits

The trial used codex gpt-6.1-terra high and took 33.5 minutes. Reviews caught incomplete
priority-frontier updates, cutoff rules, trace reasons, hints, citations and an
unsupported comparison of asymptotic bounds. Eleven findings were freshly verified;
22 late fixes were explicitly left unverified. The gate remained closed.

Independent keys compare 51 final lesson/exercise values and states successfully.
Installed-browser review at desktop and phone widths exercised trace navigation,
Guide and Solution without page errors or page-level overflow. Phone comparison
tables still had tall cells. The trial is not a mobile-quality pass.

The original walkthrough-inspection crash was reproduced from the saved authored
content and fixed by inspecting its stage. Browser tests cover that path, passage
spacing and the search glyph, whose missing shared styling was found visually.
Post-trial guidance prevents filler second calculations, glossary-style expansion
to satisfy retrieval coverage, and long conditions repeated inside compact cells.

### Lesson

A review loop can improve correctness while making teaching longer and less focused.
Evaluate its edits as content: a second example must add reasoning, and retrieval
coverage must not silently expand a narrowly requested lesson. Real rendering found
a crash and an icon defect that schema and semantic checks alone missed.

### Decision

Keep the concrete runtime fixes, gate protections and revised guidance. Do not claim
that a two-round budget makes the authored course ready: late fixes and phone-table
defects remain visible in the saved trial. The final rule revisions have focused
regression evidence, not another model trial. No baseline rerun or release.

## solo-four-spaces (2026-11-06)

- scenario: multi-course-workspaces; one solo candidate, no baseline rerun
- author and independent checkers: codex:gpt-6.1-terra:high
- base: WORKTREE; post-pilot repairs evaluated separately

### Weakness

The previous pilot did not establish quality across all four workspaces or across
different subject demands. This batch prepared three lessons, two released
exercises, two exam patterns and lecture notes.

### Observation

Authoring took about 40.1 minutes. The review turn reached its 45-minute deadline;
the recorded run failed after 85.7 minutes. No project gate passed. Reviews made
useful corrections but also repeated findings, demanded lesson-style teaching in
revision workflows, treated independent practice as guided practice and confused
new authored values with claims of source provenance.

Direct inspection found equation clipping missed by empty visual selections,
phone overflow from long inline mathematics, ineffective misconception examples,
an incomplete public event path, and audio decoding that rejected small accumulated
clock jitter. Runtime repairs have focused regressions and real-content evidence.
The decoder still rejects an actual missing-frame-sized PCM deficit.

The primary completed the selected lecture after the fix, compared the recovered
transcript with materials and inspected its meaningful source image. This is
ASR/material/image evidence, not independent source-audio listening.

### Edits and evidence

- Checkers now receive canonical workspace guidance with their packets. A focused
  fresh revision review accepted the concise workflow, independent drill and
  authored application values while retaining a useful reasoning finding.
- The first probe answer and its automatic repair failed evidence validation.
  Explicit manual recovery obtained the required concept-to-instance evidence;
  the validator was preserved. The prompt now names the required field directly.
- A fresh software review found further teaching defects, and one alleged plan
  ordering requirement unsupported by the saved plan. Primary corrections improve
  the example, practice and rendered explanation; they are not called freshly
  verified model verdicts.
- Organization checks no longer require duplicate course maps or extra lessons to
  fill a bounded single-unit group. Genuine missing coverage remains separate.
- Desktop and phone inspection exercised the actual learning controls. Formula
  clipping and page overflow are fixed; long code and indivisible calculations
  can still require local horizontal scrolling.

### Decision

Keep the surgical runtime repairs and refined guidance. Preserve the failed
original run and distinguish its results from primary repairs and focused probes.
This round does not establish reliable automatic convergence, student learning
gains, lower model cost or publication readiness. No commit, push or release.

### Final release correction pass (2026-11-06)

Reused the existing prepared items without regenerating a baseline. Eight fresh
packets recorded in the first bounded pass; the second recorded seven directly and
one after explicit recovery of a missing visual-note field through normal validation.
The correction pass found and fixed three protocol defects: named-list reordering
did not invalidate review evidence, accepted answers could leave an old refused
answer artifact behind, and the answer example omitted the note required for weak
visual scores. Targeted regressions reproduce each defect.

Removed internal per-finding fingerprint history from checker inputs while retaining
it in the ledger: 11.9% fewer serialized characters across 27 measured packets.
This is a size measurement, not a claimed timing improvement. Lecture notes can now
use the shared sourced SVG renderer without pretending an authored drawing is a
recording frame; source, SVG-safety and semantic-revision checks remain enforced.

Final primary corrections addressed coefficient feedback, redundant trace labels,
guide wording and structure, explicit state dispatch, and the illustrated search
comparison. Six keys verify 35 nonduplicated fields; removed duplicate columns remain
covered in the combined action/state checks. Desktop/phone inspection and native
authored-Java execution pass. These are primary repairs after review, not evidence
that the original author autonomously completed a satisfactory course or passed all
publication gates.

At the user's request, obsolete pilot caches were removed while concise results,
the active verification workspace and account profiles were preserved. Old-format
compatibility work was dropped. Installed consumer fixtures were ported to the
per-item layout; installation, browser journeys and lifecycle safeguards were kept.

## xcf5-fai (2026-11-17)

- scenario: exam-fai-integrated; confirm: None
- author: codex:gpt-6.1-terra:high; probe judge: codex:gpt-6.1-sol:xhigh
- base: 13b5b79f0ac6 + 0 patch(es)

### Weakness
Exam patterns were template minimums: steps named moves without the rule they apply, one pattern per
search method or per question, toy-sized drills, prose-only practice in a coding course, and the
course's own mock exam labelled as an unofficial student copy. Review checkers gave up on large
pattern packets.

### Edits
| File | Change | Observed difference | Verdict |
| --- | --- | --- | --- |
| prepare-exams patterns reference, SKILL.md | Every rule step shows its rule under `apply`; methods differing only in one step's rule are cases on that step; practice at the exam's size and answer format; code patterns practise code | Steps without Apply 9/10 patterns -> 0; four search patterns -> one with 6-7 past instances and a decision step; PSE practice exam gained code and diagram questions | helped |
| exam-report `bare_rules` flag | Flags a pattern whose steps mostly show nothing to apply | Fires on 13/13 baseline patterns, 0 candidate patterns | helped |
| SKILL.md evidence | Without past exams the exercises set question types; read repositories that are available | Candidate read 22 Artemis repositories; first wording stopped the turn when templates were missing, fixed by "a missing one never stops the work" | helped |
| study import, Sitting.relevance description, SKILL.md registry | An imported copy of a course file resolves to the course resource; relevance is fit to the course, never request scope | Mock registered official with official solution; relevance current | helped |
| `study schema --example exam-pattern` | A complete valid pattern file to start from | Schema lookups per authoring turn 62 -> 24 | helped |
| review packets | Long items get proportionally fewer checks per checker reply | Refused packets per FAI review: 8 (xc2) -> 1 (xc4), 3 short ones (xc5), 0 (xc6) | helped |
| PastQuestion number | Rejects merged part ranges such as "1 e-f" | All 60 past subquestions registered one by one from xc4 on | helped |

| prepare-exams SKILL.md, trimmed (xc3) | Shorter Patterns step without the grouping rule, relying on the reference | Nine thin patterns, search methods split again; the agent did not read the reference for it | hurt (reverted) |
| Lab: staged Exam scenarios, `Turn.extends`, `lab run --until` | Cheatsheet and patterns, their review, mock exam, practice, final review as separate turns; a stage resumes from the previous stage's checkpoint | A mock-exam or practice change reruns only those turns (about 10 minutes instead of a full Exam build) | helped |
| Exam format: set `kind` exam or practice | Mock exams simulate the real exam (timed, blueprint-checked); practice sets cover important ideas patterns leave unpractised, untimed, listed separately | FAI: 90-minute six-question mock plus a two-question practice set; PSE: 75-minute five-question mock plus six practice questions; no core idea left unpractised | helped |
| `untrained_core` lint flag (xc5, withdrawn) | Flag core ideas no practice trains | Withdrawn by user decision: uncovered cheatsheet ideas are not a blocker; the exam report keeps an advisory count | no observed effect |
| `hidden_cases` flag, patterns reference | One `apply` holds one rule; situation lists ("For X ...; for Y ..." or "Label: rule.") become cases | Caught one FAI and two PSE patterns; no false positives on four earlier runs; zero flagged after (xc6) | helped |
| Practice sets carry no `instructions` | A practice set's only authored line described the page | App check found filler on the PSE practice page; every later practice set (FAI and PSE) came without instructions on the first try | helped |
| self-check format error | Names the format and the answer type given | PSE repeated the old error four times in one turn; not repeated in later PSE stages | helped |

| Mock exam scope (SKILL step 6, forecast reference) | A mock exam simulates the real exam's style within the prepared scope and takes that part's share of the time | Before: "simulates the real exam" produced a whole-course mock and seven cheatsheet entries outside the requested lectures (29 min). After: a 20-minute four-question mock within the lectures, cheatsheet unchanged (23 min including review) | helped |
| `study schema --example exam-mock` | A complete valid mock exam file | PSE tried the missing example and made 14 schema lookups for one mock; later mocks validated first time, but no round isolated the example | kept, effect not isolated |
| Review offer wording | Offer the review round in a short question of the agent's own | Skill-file links in every earlier offer; none in the next two offers (one round) | helped |

| Mock-exam instructions | Instructions say what to answer and how; the app already shows time, points and aids | App check found the time and aids repeated under the header; then both courses put forecast doubts there, fixed by keeping doubts in the report; the last PSE mock says only what to answer | helped |
| Practice for untested lecture methods | The practice set also covers methods of a pattern's family that no past paper asked | Held-out check: four of eight held-out problems asked methods the two past papers never did (an ordering heuristic, smoothing, value iteration, a second traversal order); the staged round's own prompt limited practice to cheatsheet ideas, so it could not test this | the cut-off FAI full-course run practised smoothing, value iteration and the CSP ordering heuristics, covering all eight held-out problems | helped |
| Whole-course request scope | Prepare the released material and name the unreleased weeks; never pause | PSE confirmation paused the whole Exam request because later weeks were unreleased and delivered nothing; both PSE reruns prepared weeks 0-4 and named the rest | helped |

| Exercise task kinds without past exams | Every kind of task the exercises ask becomes a pattern, or a practice question when one exercise asks it | A PSE run left UML class modelling, a graded exercise, practised nowhere; the rerun practises it | helped |
| Checks once per batch | Lint and recheck a written batch once; fix every finding before the next check | The FAI full-course run hit the two-hour turn limit after 47 lint and 32 verify calls; the final FAI round wrote sheet and patterns in 24 min (44 before) and the mock in 7 (23 before) | helped |

### Lesson
Cue: a richer content standard. Lesson: the author's time follows content size; measure where a
slower run spends time (lookups, lint loops, refused review packets) before trimming content.

Cue: one round reran a whole workspace to test one part. Lesson: stage scenarios by part and resume
from the last unchanged stage; a mock-exam change then costs about ten minutes, not a full build.

Cue: splitting one skill rule into two. Lesson: when a rule is split, carry every clause over; the
mock/practice split dropped "size it to the request's share", and the next run widened the scope.

Cue: a confirmation scenario built from an iteration scenario. Lesson: rewrite its whole request
and every canned reply for the new scope; one leftover reply ("use only the past exams") narrowed
the course, and a dropped file path left one past exam unread.

### Decision
Keep every change marked helped. Final confirmations: PSE (weeks 0-4, no past exams) 33 min with
review, UML modelling now practised, clean mock instructions, every Java answer compiles. FAI
(lectures 1-4, staged) 61 min and 76.3M tokens against 56.6 min and 77.6M at baseline, now with
review, a scoped mock and a practice set for lecture methods the past papers never asked; all
eight answer checks pass and no quality flags remain. A whole-course FAI run exceeded two hours in
one turn; the batching change targets that and was confirmed only at the smaller scope.

## pff-b (2026-11-30)

- scenario: exam-fai-forecast-b; confirm: None
- author: claude:claude-opus-5-5:medium; probe judge: codex:gpt-6.1-sol:xhigh
- base: cfe8e9809b11 + 0 patch(es)

### Weakness

Prediction (mock) exams built from past papers copied the latest paper's size but left out
parts that past papers asked again and again (CSP formulation was missed by every run). Runs
differed mainly in which small recurring parts they happened to include. The written rule to
cover repeated parts was followed unevenly. Two harness frictions slowed authoring: the plan
check was treated as a review needing the student's go-ahead, and Exam cross-checks reported
only their first problem, so one fix took one lint cycle.

### Edits

- exam-report blueprint lists each topic in lecture order with its points per past sitting and
  the patterns its questions used, with how many sittings used each.
- exam-report flags a mock out of lecture order and recurring patterns (seen in at least two
  sittings, within the mock's topics) that no mock question practises.
- A mock variant can name a new `scenario` with the same parts.
- forecast guidance: aim for the best score, not the likeliest paper; the latest final is the
  template for likely topics; hedge a still-taught topic with a short question or practice;
  recurring parts stay in the mock and other parts shrink to fit; choice options are decided
  from what the question shows; state every convention an answer depends on.
- Registry guidance: read subquestion points from margin boxes; record missing points before
  weighing topics. Plan check runs without asking. Exam cross-checks report every problem.
- Lab: `lab forecast` scores a mock against a held-out real exam (gold tags, tagger without the
  held-out paper, integrity scans).

### Lesson

A checked target in exam-report changed behaviour where guidance text alone did not: agents
read the flag, and once told that flagged parts belong in the mock itself, both round 4 runs
covered the part every earlier run missed. Neither round 5 run did: one labelled the pattern
on a question that never asks that part, which clears the flag. Identical runs differ by 0.04-0.11 recall, so a gain needs
two runs per arm. Topic-presence rules back-tested on origins up to 2022 were all equally
noisy; hedging a still-taught topic is safer than tuning a rule to one held-out paper.

### Decision

Kept. Recall is the points-weighted share of the held-out real exam's parts the mock practises
(scored by a tagger that never sees that exam; on the real WS24/25 paper its tags matched gold on
8 of 9 problems; the CSP problem was not calibrated because the calibration parser dropped it).

- Fold A (predict WS24/25 from earlier papers, two runs per arm on one frozen upstream): main
  0.809 / 0.853 (mean 0.831); rounds 3-5 0.912, 0.853, 0.838, 0.941, 0.816, 0.853 (mean 0.869).
  Re-sitting the last paper scores 0.757; the ceiling is 0.985. The planned 0.908 target was not
  met by any round mean (best round 0.890); the +0.038 gain is about the 0.044 run-to-run gap.
- Fold B (predict 2024 from papers up to 2022, one fresh full run with every change): recall
  0.827, precision 0.872, against 0.436 for re-sitting the last paper and a 0.872 ceiling; 3 of
  the 6 missed part kinds never appeared before 2024. Topics in lecture order; integrity scans clean.
  One answer is flagged wrong (BFS tie order, depth-limited completeness) and one recurring part
  (FOL interpretation) is missed. The review turn (turn 5) was not run. No arm met the
  zero-wrong-answers criterion in every run: flagged answers per run were 0 and 1 for the baseline,
  1-4 in rounds 1-2 and 1-3 in rounds 3-5, so correctness flags rose with these changes.
- Not shipped: count only a mock question's primary pattern in the recurring-pattern flag (one
  run cleared the flag by a label alone). The plan-check rule moved into prepare-exams after the
  loop sentence did not change behaviour; it is not yet confirmed by a run.

## rr0-rr2 (2026-12-03)

- scenarios: rts-scheduling-ptp (Lecture 6 lesson, PTP exercises), rts-scheduling-ptp-review
  (review turn resumed from rr1/candidate-1@2 with planted defects)
- authors: claude:claude-opus-5-5:medium, codex:gpt-6.2-sol:medium; four blind judges at xhigh
  (two per author, labels shuffled, run outside `lab judge` because no baseline completed)
- base: f617773 (0.29.1); candidate: PR #86 `src/` without the Moodle client

### Weakness

A review of three real course runs (RtS, QC, FAI; harness 0.26-0.29.0) found traces without
their inputs, thin recipe lessons, multiple-choice-only practice (142 of 142 questions),
check-less exercise steps, hand-cropped figures, a learning record turned on by inference,
and a review round that never converged (556 packets, 90 over 256 KB, 920 findings). On 0.29.1
with these authors at medium, most did not reproduce: both baselines showed each trace's task
table and had checked exercises. Practice was still 100 % multiple choice.

### Edits

Course app heading, math and comment fixes; learning record off by default; numeric practice
questions; report signals `trace_without_inputs`, `thin_for_minutes`, `long_lesson`,
`step_without_check`; review packets with passage files, verify passes limited to what
changed, read-only checker launches; queued Moodle requests.

### Lesson

- Numeric questions were used by Claude (5 of 18) and not by Codex (0 of 15): an optional form
  in the schema plus one guidance paragraph moved one author only.
- All four judges preferred the candidate, for worked examples followable from the screen
  (timeline stages, task tables) and, for Claude, compute-it practice. Both candidates lost on
  practice hints (none) and on coverage of the Spring heuristics and utility curves.
- `figure_without_provenance` was dropped before shipping: 92 flags on generated drawings in
  a live Codex run, while hand crops without a record did not recur.
- Review on one planted checkpoint: 16/16 planted defects found by both arms; the candidate
  took 64 min against 92, wrote 2.3 MB of packets against 10 MB (none over 256 KB against 17)
  and ran 42 checker sessions against 54 (-22 %, short of the planned -40 %).
- Codex at medium was slow on this scenario: 25-96 min for the lesson turn, often in a long
  reply after asking a question.

### Decision

Kept (PR #86). Next round candidates: hints on practice questions; a check that numeric
practice exists where a lesson computes values; coverage of every outcome by practice.

## vq0-vq5 (2026-12-06/07)

- scenarios: video-qc-concept, video-qc-exercise, video-fai-control (development);
  video-qc-holdout-concept, video-qc-holdout-exercise, video-fai-holdout-concept (v3 holdouts);
  video-qc-fresh-concept, video-qc-fresh-exercise, video-qc-fresh2-concept (later holdouts)
- authors: codex:gpt-6.2-sol:medium; pause-test judges codex:gpt-6.2-sol:medium; closing gate
  review codex:gpt-6.2-sol:xhigh
- base: 8c8cd053; candidates v1-v5 on branch claude/video-teaching-quality (v5 f6bb787c)

### Weakness

Video Notes formulas appeared whole while the narration talked about their symbols; nothing on
screen said which symbol was which, worked lines replaced each other, and a new formula
arrived every 5-12 s. Every storyboard and render check passed these videos.

### Edits

Scope checks (formula rate, time per worked line, work share, repeated intents); a symbol
table coloured and named on screen (`name`, `legend`, `part`); a render trace with
`symbols.introduced`, `visual.formula_static`, `visual.replaced_working`, fill, size and pace;
worked source lines required on screen as aligned board steps (`working.lines`,
`working.board`); equations a reason or walkthrough action states required on screen
(`working.inline`); one mechanism beat only for sections with a derivation.

### Lesson

- A blind pause test (frames at each sentence end plus the spoken text; a second pass with the
  source separating video-dropped from source-compressed steps) found what the automated
  gates missed: v3 passed G1-G4 on three holdouts and still lost 4, 2 and 5 steps.
- The common cause was arithmetic said aloud from a reason or walkthrough action and never
  shown; requiring those equations on screen took the same three videos to 0, 1 and 2.
- Merging every section into one beat cost a formula-free lecture 3 lost steps against 0 on
  main; limiting it to derivation sections removed the loss, but the author then covered a
  fraction of the lecture (2:57, 16 parts left to the page).
- Two frame-difference and content-word measures did not predict lost steps; no check was
  built on them.
- Single runs per arm; the designer saw the development cases and the v3 holdouts.

### Decision

Gate review (GPT 6.2 sol xhigh): revise, standard not met. Fixed after it: teaching findings
lost on recheck, layout waivers silencing teaching rules, a crash of LaTeX-styled boards and
timing reused from before the reading holds. Open: rebuilds of storyboards written before these
checks, cue-level tracing (naming order, which board step and equation is shown when), source
coverage when parts are left to the page (the series), and the user's viewing.

## vq6-vq9 (2026-12-07)

- scenarios: video-qc-holdout-concept (development, the user's G7 video), video-fai-control (G6);
  fresh holdouts per round: video-qc-fresh3-concept/-exercise (vq6),
  video-qc-fresh4-concept/-exercise (vq7), video-qc-fresh5-concept/-exercise (vq8),
  video-fai-fresh-concept and video-qc-fresh6-exercise (vq9)
- authors: codex:gpt-6.2-sol:medium; judges codex:gpt-6.2-sol:medium; closing gate review
  codex:gpt-6.2-sol:xhigh
- candidates v6-v9 on branch claude/video-teaching-quality (v9 0b69785d)

### Weakness

The user watched the v4 measurements video and lost track at concepts it used but never
taught ("orthonormal", the adjoint, the video's own "branch" picture, eigenvalues stated in one
line). The pause test (G5) had passed it: its judge already knows the subject.

### Edits

Pace 1.15x; `concepts` (new, recall, assumed) taught or recalled before they are said;
cue-level render trace; unit series with coverage across parts; first rules kept only for
videos made before them. Then, judged by learning evidence rather than workarounds: a
predict-then-see moment in every video, "Key ideas before you watch" above the player, and two
fresh-context reviews recorded before publishing (a first-time viewer pass and a pause test on
`pause-packet` frames).

### Lesson

- A first-time viewer judge (school maths only, earlier lectures forgotten; G8) reproduced the
  user's G7 report on the same video; an outcome judge answering the unit's practice after the
  video (G9) moved with it (2 of 3 on the G7 video, 3 of 3 from v8).
- Authors met each mechanical rule without teaching: mathematics typed as labels, six concepts
  recalled in one beat, a lecture left to the page as "reference:", storyboards without
  `rules`, university terms marked assumed. Each was closed, with diminishing returns.
- The loss left in most videos was a sentence naming an operation the screen never showed. A
  fresh reviewer in the authoring loop (v9) took the development video from 5 lost steps (vq6,
  vq8) to 2; the fresh FAI lecture lost 1 with 6 core gaps and 5 of 6 practice answers.
- G8 counts move with length, vocabulary and the judge's persona (the FAI control's code
  reading); single runs per arm.

- Videos made as a chain (foundations first, later "Key ideas" linking back) halved the
  newcomer's core gaps on the lecture the user could not follow (24, then 10 after watching the
  first two lectures); its practice score was 3 of 3 after the chain, 1 of 3 alone.

### Decision

Second gate review (GPT 6.2 sol xhigh): revise. Its code findings were fixed (e356dc5d): waits
counted as showing something, a symbol-name loop, fragment matching of worked lines, unchecked
later series parts, legacy timing hashes and eligibility, reviews accepted on headings alone,
predict beats without a question. Open: per-glyph visibility and Transform identity in the
trace, the user's viewing of the chain (G7), and an in-loop fresh reviewer on hosts that cannot
start one.

### Follow-up: drift, speed, the series step and judge noise (8 December 2026)

- vq17's measurements video drifted from its plan (22 newcomer gaps rendered, 11 planned): the
  Codex author could not start a fresh reviewer, reviewed in its own session and added
  notation. `video-notes fresh-review` now starts the separate read-only session itself, and
  `publish` requires its record (8df3f128).
- Final renders took 54 of vq17's 80 minutes. Profiling one (8.8-minute measurements video,
  469 s) found contact sheets at 350 s: each decoded the track from the start and converted
  every frame to RGB. Seeking to the keyframe before the first sample and converting only the
  shown frames gives pixel-identical sheets (10 sample groups compared) in 10 s instead of
  362 s; the final render takes 137 s (62 s when its chapters are reused). More parallel
  chapter jobs saved little (74 s at 2, about 60 s at 6). Reviewing the draft keeps final
  renders to one per video (3e4c2c7a); not yet measured in a trial.
- The gates video's Taylor-series step failed in every run: the course teaches no series, and
  a series shown only as `x^2/2! + ... ` escaped the concept check. A formula with factorials
  and dots is now a 'power series' to declare (replay: flagged in vq10 and vq17); the lesson
  itself belongs in Study.
- Judge noise: decide on G5 and G9; G8 counts only beyond a spread of 8 or as a median of
  three runs (README, "Right first, then cheap before expensive").

### vq18: one measurements video on 03f06e98 (L3, 32 minutes)

- Gates pass, G5 1 step lost (b06), G8 28 gaps (follow: partly, lost at the dagger box in b03),
  G9 3 of 3. The G7 video on the same lecture had 37 gaps and 2 of 3.
- Draft first held: 11 draft renders, 4 final ones (vq17: 18 renders for three videos, nearly
  all final).
- All four fresh reviews were empty and recorded as passes. The broker ran the trial's Codex
  checker, but the brief followed the default host and told it "your only tools are Read, Grep
  and Glob"; Codex, which reads through its shell, read nothing. Now the brief follows the
  command that runs, the packet holds every beat (the newcomer pass missed the overview and
  definition beats where G8 found most gaps), and a review records only with a `shown`
  verdict for every working sentence. Rerun with the lab's checker on vq18's published run:
  16 sheets opened, 49 sentences judged, newcomer findings matching G8 (|0⟩ in b02, the dagger
  in b03, the surviving direction, the inner product stated without a picture). Drift is still
  unmeasured in a trial: vq18's author never received a review.

### vq19: the same video on 6ee0a046 (L3, 30 minutes)

- The fresh review now works in the loop: three reviews, each judging all 56-57 working
  sentences, then one final render, published. Draft first held (15 drafts, 1 final).
- No measurable gain over vq18: G5 2 steps lost (b02, b07), G8 32 gaps, G9 2 of 3 (vq18: 1, 28,
  3 of 3; inside judge noise). The reviewer's lists did not shrink (not shown 28, 22, 26;
  newcomer 72, 76, 66): about 70 items a run is too many to act on, and most newcomer items
  (qubit, ket, basis, adjoint, unitary) are plan decisions the render loop cannot fix.
- Next: rank the review to the few blocking items, and send newcomer terms back to the plan
  (`concepts`), where the narration-only check (L2) can judge them before any render.

### vq20: the three-lecture series on 1b55bb7e (L3, 63 minutes), then two runtime fixes

- Series, scored in order: qubits G5 3, G8 21, G9 5 of 5; gates G5 3, G8 31, G9 4 of 4;
  measurements G5 3, G8 20, G9 3 of 3 (vq17: 4/31/4 of 5, 5/28/4 of 4, 0/22/3 of 3, 80 min).
  Same teaching outcome within judge noise, 21% faster; every fresh review read its packet.
- Looking at the frames found what no judge named: a beat that ended by fading its working
  played its hold (the time left for reading) on an emptied screen, in 17 of 43 holds (125 of
  311 s). The runtime now runs closing fades at the end of the hold; re-rendering the same
  scenes: 0 of 43. Formulas also lost their shape: `| alpha |^(2)` set 40% wider than
  `abs(alpha)^(2)`, kets written with `angle.r` escaped the Dirac normalizer, `T|1⟩` became the
  unknown variable `Tlr`, and a bracket could span "=". Replayed over 1858 lab formulas: 131
  set differently, 58 that failed to compile now compile, none newly fails.
- Left: the gates video's matrix exponential (two sentences for an infinite series; the course
  has no lesson on series) and a stray φ label in the qubits video.

### User viewing of vq20 and an independent Opus 5.5 review (8 December 2026)

- The user found the pause after each concept too long and labels laid over their diagram (½θ
  on its arrow, |0⟩ and |1⟩ on the sphere). A separate Opus 5.5 reviewer, given only the three
  videos, measured 340 s of end-of-beat silence (15-25% of each video; 34 of 65 holds 5 s or
  more, fixed steps up to 10.9 s), found letters that changed meaning between videos (α a
  weight, then a phase), unlabelled diagram parts, steps past school mathematics and spaced
  norm bars.
- Causes and fixes: authors met the reading-time rule with `pause_s` up to 10, so a narrated
  beat now holds at most 2 s (`pace.hold`, 3 s for a question). Labels were set at computed
  points, which the lint missed (it caught literal lists only), and the crossing check skipped
  math labels and an arrow's own line (only its tip was a leaf). Now `self.tag(item, at=...)`
  places a label beside its point when played, avoiding lines drawn in the same play; the lint
  refuses legends, labels and short math set at a chosen point, also through a variable; the
  crossing check covers short math labels and samples lines every 0.04 units. A letter keeps
  its meaning across a course's earlier concept videos (`symbols.series`). Spaced norm bars
  become norm().
- Re-rendering the vq20 qubits scene rewritten with tag: ½θ, α and β clear of the triangle;
  |0⟩ and |1⟩ on the sphere now reported. Replay: 67 holds and 88 placements in vq17-vq20
  would now be refused before rendering. Left to content: series depth in the gates video and
  diagrams without axis or box labels.

### Loop round 1 (vq21): one qubits video on 3690aad1 (31 minutes)

- G5 1 step lost (b07), G8 19 gaps (13 of them "late" terms in the overview), G9 5 of 5
  (vq20's qubits video: 3, 21, 5 of 5). End-of-beat silence 18 s in all (vq20: about 60 s);
  28 tag() and 13 place() calls; no layout or teaching issue reported; four fresh reviews on
  drafts, one final render.
- Independent Opus 5.5 review: silence 10% of the runtime, only the question hold over 2 s;
  overlaps down to near-touches. Left: notation before explanation (complex numbers, i, the
  conjugate bar, ≃, e^{iγ} in two sentences), labels set away from what they name (about 9),
  five sentences naming what the screen does not show, key results set as small grey notes.
  Its advice to hold questions 5-8 s and derivation steps 2-3 s was not taken: the user asked
  for short holds and a viewer can pause.
- Round 2 changes: complex numbers, real and imaginary parts, the conjugate and "equal up to
  a phase" are concepts to declare (replay: fire on vq18, vq20 and vq21 where the review found
  them); a board note that states a result is set in ink at 46 pt; the fresh review counts
  labels set away from what they name.

### Loop round 2 (vq22): one qubits video on 55a2155d (41 minutes)

- G5 1 (b07), G8 20, G9 5 of 5; silence 15 s; one final render; no layout issue reported.
- Why notation stayed untaught: the author filed other concepts under a concept's `said`
  forms ("bra" and "conjugate" under inner product, "basis" and "amplitude" under ket,
  "phase factor" under relative phase), which declared them without teaching. Replay found
  the same in vq20 ("power series", "Taylor series", "factorial" under matrix exponential;
  "eigenvector", "eigenspace" under eigenvalue), where the gates video lost every viewer.
  `said` now holds spellings of the term only (`concepts.alias`), and only a concept's term
  covers notation a formula shows.
- Independent Opus review: θ and φ arcs, segments and poles unlabelled (6), labels away from
  what they name (8), skipped steps (4). An angle mark with no name within 1 unit of its middle
  is now reported (`layout.unlabelled_angle`); tag(label, at=arc) sets it there.

### Loop round 3 (vq23): one qubits video on 97c63720 (36 minutes)

- G5 3 (skipped lines at b03 and b06; the θ arc left behind when the arrow turns at b11),
  G8 17, G9 5 of 5; silence 12 s; one final render; no layout issue reported. Concepts now
  declared one by one (complex number, imaginary unit, complex exponential, bra); 36 tag()
  calls, 2 place() calls.
- Independent Opus review: no overlaps, crowding in 4 places, silence fine. Left: a formula
  error (α = cos(θ/2) where |α| is meant), labels away from what they name (8, as in rounds 1
  and 2: legends at the screen edge, a tag anchored at the wrong corner), five sentences the
  screen does not show, e^{iγ} recalled in one line, a recap that adds a new idea.
- Across rounds 1-3 the harness classes closed (overlaps, long holds, untaught notation by
  alias, unlabelled arcs) while G5 (1, 1, 3) and G8 (19, 20, 17) stayed within judge noise.
  What remains is the author's judgement inside the rules: where a label is anchored, which
  step is written out, how deep a recall goes. Not yet the standard for the three-video run.

### Loop round 4 changes (on top of f935e089)

- A legend without `near` is placed, when played, beside the shown items whose text uses its
  symbols (legends had sat in a free corner up to 500 px away); one played before any of its
  symbols is on screen is reported (`layout.legend_early`). A legend the author moved stays.
- `publish` requires the teaching review's `## Pause test` to answer, by id, each sentence the
  latest fresh review of the run (or its same-content draft) found not shown.
- Not built: comparing each formula with its source. The round-3 error (α = cos(θ/2)) copies
  the source's formula but drops its condition ("real amplitudes"); a text comparison would
  pass it, so it stays with the teaching review.

### Loop round 4 (vq24): one qubits video on 1d73c106 (40 minutes)

- G5 3, G8 23, G9 5 of 5; 11 minutes (rounds 1-3: about 9); silence 14 s; one final render.
  Answering unshown sentences changed the author's work: fresh reviews went 39, 27, 19 not
  shown, and the board showed 35 steps (round 3: 13).
- Independent Opus review, verdict "no, one focused revision pass": the same dropped
  condition as round 3 (α = cos(θ/2) for the lengths), e^{iγ} in one sentence and ≃ never
  named, labels away from what they name (10), overlaps (5, round 3 had none), sentences not
  shown (7). Good: one worked example carried through, correct arithmetic, a useful recap.
- Four rounds: every class the harness could rule out closed and stayed closed, while the
  judges stayed flat (G5 1, 1, 3, 3; G8 19, 20, 17, 23) and each review found the same kinds
  of author judgement left. More rules of this kind move the author's effort around rather than
  converge. Next levers to test: one revision pass driven by a ranked independent review, and
  a stronger author model or effort on the same scenario.

### Decision (8 December 2026)

Rounds 2-4 did not beat round 1 (vq21) on any measure. The checks that close loopholes the
reviews found stay (`concepts.alias`, unlabelled angles, legends beside their symbols). The
round-4 rule that `publish` needs an answer for every unshown sentence is removed: it made
the video two minutes longer with no gain a viewer would see. The loop stops here.

## exam-transfer-pair (2026-12-26)

- scenario: exam-transfer-fai; confirm: None
- author: codex:gpt-6.3-astra:medium:fast; probe judge: none
- base: 93bb71d0405e + 0 patch(es)

### Weakness

A correct ranking rule left a course-specific stopping event unresolved. In a separate practice item the worked key was correct but a reused explanation contradicted it. A later author also expanded an existing lesson during an exam-only comparison.

### Edits

Added one-layer topic browsing, direct term lookup and an in-place comparison in the local course app. Kept the whole graph and linear sheet. In isolated trials tested stating the decision-changing convention in the closed claim, then allowing a complete worked self-check answer to stand alone. Added pinned offline inputs, separate draft and review checkpoints, a packet-budget check and verification of preserved materials.

### Lesson

A changed stopping event recovered two simulated points. Five other tasks were already solved without materials. The score therefore says little about learning. Repeated generic feedback can be correct even when a repeated numerical claim is wrong. Count verification packets as well as the first pass before spending on review. Reject altered inputs even if the exam output survives a clean replay.

### Decision

Keep the navigation and lab safeguards in local development. Hold both teaching patches. One candidate failed correctness and the next changed a frozen input. A complete review exceeded the pilot ceiling. Stop before confirmation, scale or publication. Fresh learner observations remain required.

## traces-v2b (2026-12-27)

- scenario: exam-transfer-fai; confirm: None
- author: codex:gpt-6.3-astra:medium:fast; probe judge: none
- base: 955cb7de4f32 + 0 patch(es)

### Weakness

A visible guided step exposed a worked sequence before the student could try it. An unrelated example supplied a number in new feedback. A review rejected an accurate quote of a punctuation-only list entry at its exact location. Retries then left too little room for verification.

### Edits

Explain which frames appear before the attempt. Flag repeated solution sequences, copied numerical feedback and isolated list periods for inspection. Accept a complete literal passage as a finding at the reported location. Count spent launches and outstanding packets together between groups.

### Lesson

Both drafts passed preparation. Neither full review fit its existing limit. Replaying the same two rejected checker answers against the updated installed package recorded both findings. One broader rewrite reversed an important decision on repeats. A shorter experiment clarified the order but exceeded its word budget and omitted evidence for a tie. Separate subject probes showed no clear advantage.

### Decision

Keep the verified safeguards. Hold both teaching rewrites. Isolate the feedback and rubric instruction on one smaller family. Compare only like stages and count simulated decisions separately from student outcomes.

## prefix-v3 (2026-12-27)

- scenario: exam-transfer-fai; confirm: None
- author: codex:gpt-6.3-astra:medium:fast; probe judge: none
- base: 9928da56f314 + 0 patch(es)

### Weakness

Some self-check rubrics demanded a justification even when the prompt requested only a selection. Feedback sometimes claimed the search continued after the answer was already settled. The early report missed long instructions in the scan line, numbered steps and linked explanations.

### Edits

Tested a drill instruction on one smaller family. Replayed faulty and changed examples separately from fresh authoring. Checked the same paragraph limits already used in review on more of the sheet. Kept the new warnings advisory.

### Lesson

Both drafts finished and all drill keys matched the diagrams. The correction replay showed a rubric benefit. The fresh drills tied. The unaided reader solved the new decisions using assumptions. The revised method missed one selection and neither sheet showed the marked evidence needed to prove a local tie rule. Both full reviews ran out of verification passes with unverified edits even though the checker totals were within budget.

### Decision

Reject the complete variants. Keep specific authoring safeguards with direct replay evidence only. Stop generic wording experiments on these examples. Treat rereading cost, support in the text, answer accuracy and human learning as separate outcomes.

## interval-v4 (2026-12-27)

- scenario: exam-transfer-fai; confirm: None
- author: codex:gpt-6.3-astra:medium:fast; probe judge: none
- base: 85abd9c4ccf7 + 0 patch(es)

### Weakness

Some case prompts contained only the correct option verbatim. Long Guide calculations sometimes jumped from a question to all the results. Inline workflow formulas could lack an explanation even when the author supplied one elsewhere in the workflow.

### Edits

Tested a next-action choice using the existing workflow order and feedback. Flagged direct prompt giveaways for review. Separately replayed a hint that works the first operation and leaves the decision open. Extended the inline formula renderer and tested local definitions against conflicting cases.

### Lesson

The baseline and candidate produced correct drill keys. The candidate used both action choices. Independent readers solved all three new tasks even without notes, so the comparison shows no gain. Each full review left one repair unverified. A separate check accepted the repaired Guide calculation and a standalone practice example. Neither check qualifies the full workspace.

### Decision

Keep the targeted changes and the existing verification limits. Hold both drafts. Do not infer teaching quality from the number of rows in a solution. Use timed first attempts, fresh questions and delayed recall with students before estimating marks per hour.

### Follow-up outside the comparison

Fresh checks on private copies confirmed the two outstanding repairs. Each sheet also needed a small clarification. After those fixes both complete batches passed in a second round. The scored attempts remain failed. A separate controller bug would have rejected even a passing review because the app stores a batch identifier and fingerprint together. The regression now uses the app's serialized review model.

## clock-v5 (2026-12-27)

- scenario: exam-transfer-rts; confirm: None
- author: codex:gpt-6.3-astra:medium:fast; probe judge: none
- base: f3a20bc5c661 + 0 patch(es)

### Weakness

In the second course, some worked solutions omitted the applicability check when the Guide was closed. A table supplied an answer before the student had attempted it. Several drills only changed the numbers from the examples. Self-check solutions could repeat a model-answer paragraph below the rubric.

### Edits

The existing review loop revised the examples and drills, then checked the complete batch. A separate browser regression reproduced two copies of one paragraph. The renderer now omits the extra explanation only on an exact paragraph match. The frozen trial used the previous renderer.

### Lesson

The sheet and both patterns passed one round with two verification passes. All 18 findings were verified. New problems asked students to test claims, including an excluded endpoint. Readers solved four fresh questions unaided, with draft notes and with reviewed notes. This ceiling leaves the effect on learning unknown.

### Decision

Keep the existing review limits. Check worked solutions with the Guide closed and test whether a drill changes the decision a student must make. Retain the exact-match display fix. Use timed first attempts and delayed transfer with learners before estimating marks per hour.
