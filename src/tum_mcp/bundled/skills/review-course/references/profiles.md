# Workspace profiles

Read the shared [rubric](rubric.md), then apply the row for the artifact being reviewed.
Profiles change the evidence and checks, not the meaning of 1, 2 and 3. Equal scores
across different artifacts do not establish equal difficulty or learning value.

## Study

Use the ten item dimensions. Read as a student meeting the topic for the first time who
knows the teaching profile's prerequisites. Judge the explanation with Explore and
insights closed before reviewing optional teaching. Practice requires new application cases, not new wording for a worked
case; retrieval cards may recall definitions. Coverage follows assigned core outcomes,
not every page of a source. Judge derivation variable meanings by `clarity.symbols_recall`:
meanings where a reader would stop to recall a variable, none on the obvious ones.

## Exercises

Use the same ten dimensions, with these replacements for Study-specific checks:

| Dimension | Exercise evidence |
| --- | --- |
| Correctness | Compare the released statement, givens and each requested result against the source. Recompute solutions and Compare answers; state conventions before they matter. |
| Coverage | Map every original part, including secondary demands such as feasibility, to its answer. A matching part label alone is not completeness. |
| Practice | Hints offer a next move without giving the result. Steps give the student increasing responsibility where the task permits it. Compare answers precisely the step's demand; an authored transfer changes a meaningful condition. |
| Intuition | Judge the guide and solution: why each move is allowed, what choice it resolves and where its assumptions matter. Do not demand a lesson-style opening, a new worked example or a misconception for every released question. |
| Organization | Preserve original part order and put each guide immediately after its part and supporting blocks, using `part_blocks`. Check this with guides closed and open. Use prerequisites for earlier teaching instead of adding a second lesson. |
| Cohesion | Shared checks on the statement, each guide step and the solution: each step follows from the one before and says so where a student could not tell (`cohesion.linked`). |
| Clarity | Shared checks, plus `clarity.symbols_recall` on the Guide's and Solution's derivations: a variable the student must recall from the lecture or an earlier part opens its meaning in this exercise, with its value when the task gives one. |

Cognitive load, representation and redundancy retain their shared checks.

A programming exercise works in one project. Open it in the app and judge it with the
checks above:
- `correctness.statement_fidelity`: a project from Artemis passes lint without
  `project_drift`; a rebuilt one matches the statement (each UML class with exactly its
  members, no invented class or method), and every file a step relies on is in it.
- `coverage.all_parts`: every part's work lands in an editable file that a step writes.
- `practice.student_control`: the starter files leave the work to the student; a
  `TODO` names the place, never the answer.
- `correctness.answer_key`: the solved files meet the rubric and the statement's
  constraints, and change only what the tasks ask for.

Statements keep every given and task verbatim, but omit the sheet's framing sentences
that contribute neither. `meta_reference` reads statements as well as guides and solutions.
Do not change a released case to satisfy `practice.new_case`: apply that check to authored
transfer practice, not the original problem. Do not penalize the same missing answer in
Practice and Coverage: a missing original demand belongs to Coverage; a Compare answer
that fails its step belongs to Practice.

Use existing check ids, with `correctness.statement_fidelity`, `practice.student_control`
and `intuition.method_choice` for these specific checks. A finding still belongs to one
dimension. If no guide or solution exists to judge, record the gap; never award an
automatic 3 because the Study check does not apply.

Six checks judge new teaching: `clarity.notation_unpacked`, `intuition.motivated`,
`intuition.concrete_first`, `intuition.general_rule`, `organization.outline` and
`intuition.concepts_instanced`. Apply them only to teaching the guide adds. An idea taught
earlier passes when the step links the passage that teaches it.

Where two checks meet, one owns the finding:
- A missing original demand is `coverage.all_parts`; a Compare that misses its step's
  demand is `practice.complete_answer`.
- A value that does not match recomputation is `correctness.recomputed`; a non-numeric
  answer that disagrees with your solution is `correctness.answer_key`.
- A statement that drops or changes a given is `correctness.statement_fidelity`;
  `correctness.source_match` covers the guide and Solution.
- Why a method fits is `intuition.method_choice`; a missing rule for one operation is
  `intuition.reasons`.

`organization.outline` accepts the source's part labels and neutral headings such as
"Part (b)". When the preparation records that the student asked for some parts only,
`coverage.all_parts` judges those parts.

Judge repetition in the rendered view. Each guide step's Compare holds the full working
for that step; the Solution gives each part's answer only. Working repeated in the
Solution is a `redundancy.said_once` finding. An independent Exam drill shows its model
answer and optional worked solution in one panel, so repeating the same working there is
a defect.

## Exam

For pattern practice, judge both ways of using the task: an initial attempt with
help closed, and the optional Guide with staged prompts, useful hints and explained
answers. The complete Solution must work alone. Guidance supports the current
question rather than exposing its result in the prompt or copying the full solution
into a hint. Missing author-prepared guidance is a gap even though its use is optional
for the student. Cheatsheet expansions must add usable recall rather than only links.

Exam patterns are scored items (`exam/pattern/<key>`) with the ten dimensions. The
cheatsheet is one item (`exam/sheet`) read in the single `cheatsheet` pass on six
dimensions with the rubric's [Cheatsheet](rubric.md#cheatsheet) checks. Each forecast
question is an `exam-mock-question` item (`exam/mock/MOCK/QUESTION`). A pattern packet's
`past_questions` includes every current classified paper question assigned to that
pattern, even when its worked examples are synthetic. Read every member's actual
statement, solution and guidance against its cited source, using the existing fidelity,
coverage, correctness and teaching checks. A changed member invalidates the pattern's
review. Do not replace this with checking only exam-report metadata. The course pass
checks paper organization and links, without inventing separate past-question item keys.

Read as a revising student who has studied the material. Exam stays concise and never
re-teaches: depth is one tap away through Recall, which must open the passage that
teaches each concept. Keep help optional and neutral before an attempt. Review each complete problem
against rendered source pages including the parent, continuations and answer spaces.
Solve the initial view cold. Reject missing figures, flattened networks, supplied
inferences, answer leaks and detached parts. Open Solution without Guide and compare
every requested output, intermediate state and marking point. Repeat from Recall.
For mocks and untimed sets check for repeated questions across sets and verify that
the changed condition changes the work. Check paper-level instructions, order,
optional selections and attainable marks. Treat prose exceptions individually.

- Cheatsheet: start from its packet (profile `exam-sheet`) and the coverage report's
  `cheatsheet` section. Open the cited source pages and look for
  exam-relevant material of any kind that no entry holds before judging the entries. A
  complete one-line fact needs no expansion; a method needs its steps, a formula its
  meanings, a comparison its table. A correct entry need not introduce its concept with a
  worked example.
- Pattern: compare each workflow line with its expanded Apply. The expansion must add
  usable information; a complete one-line verbal rule needs no Apply. An exact or
  paraphrased repeat is a redundancy finding, not evidence that the rule was shown.
- Pattern: before scoring, answer: does a listed exam question need each decision step and
  each case (`cognitive_load.moves_fit`)? Do the cases share the steps around them, or is
  each a different method that needs its own pattern (`organization.fork_placement`)? Does
  every which-case feedback name the given that decides it (`practice.case_feedback`)? Does
  each step or case that uses a formula, rule or code show it under `apply`, and is each
  pitfall the actual wrong working in the task moment where it happens, with its rule
  (`representation.shown_not_described`)? Does every applied formula open its variables'
  meanings in this pattern, without the text restating them (`clarity.symbols_recall`)?
- Pattern: score it with this table; the shared checks apply unless a row replaces them.

  | Dimension | Pattern evidence |
  | --- | --- |
  | Correctness | Recompute every example, part and Practise answer; each case's move is valid for its condition; cases never overlap (`correctness.cases_exclusive`); pitfall lines are really wrong and right, and sourced. |
  | Coverage | Every listed past instance and example needs only the listed cases (`coverage.cases_complete`). |
  | Clarity | Cues name what the question shows, never the concept; each case reads as a visible condition and one move (`clarity.case_observable`); every applied formula's variables open their meaning in this pattern, and every cheatsheet formula lists its variables' general meanings (`clarity.symbols_recall`, strict). |
  | Cohesion | Only `cohesion.one_term` and no unexplained jump between steps; no linking sentences. |
  | Cognitive load | Workflow steps, cases and pitfall lines stay one line each; no case the exams do not need. |
  | Representation | A named formula, rule or code that the student still needs to see appears under `apply`, written as the answer uses it. A complete one-line verbal rule may stand alone. Pitfalls show the wrong working or code itself, in the task moment where it happens (`representation.shown_not_described`). |
  | Practice | Which-case feedback names what decides each case (`practice.case_feedback`); Practise items are new settings and neighbours need different cases (`practice.interleaved`). |
  | Intuition | Each step and case says why its move fits; each pitfall names the rule its wrong line breaks; conditions are checked where the method has them (`intuition.reasons`, `intuition.limits`). |
  | Organization | Lookups stay in the cheatsheet, forks are decision steps, different first moves are separate patterns (`organization.fork_placement`); examples are shaped like the exam's questions (`organization.example_shape`). |
  | Redundancy | Cases, reasons and pitfalls do not restate each other or the cheatsheet (`redundancy.said_once`, `redundancy.exam_compresses`). |
- Past paper or mock: every demand has an answer; points reconcile; official, authored
  and inferred marking remain distinct. Compare coverage with the available blueprint,
  recording missing evidence rather than presenting historical frequency as a prediction.

## Lecture

Each recording also has one `lecture-selection` item, including recordings with no
selected additions. Its evidence contains the full retained transcript without
word-level alignment. Read all of it and the author's selection decisions, then
compare the reasoning with the cited materials. Check omitted explanations as
carefully as selected ones. Repeated topic titles alone cannot justify omission.
Confirm each clip earns its watching time and each brief conclusion fits a note.
Missing comparison material stays an evidence limitation. Use no highlight quota.

Each note and highlight is a separate `lecture-entry` item. Record its findings
against that item and check the recording/transcript evidence before judging fidelity.

- Check claims, limiting conditions and timestamps against the supplied recording evidence.
- Each note's title and context let a student who missed the lecture see what the remark
  answers. Context unsupported by the evidence, or a message that only makes sense with the
  lecture in mind, is a finding against that entry.
- Preserve useful explanations beyond the slides, without copying an entire Study lesson.
- Check processed and missing intervals; a complete-looking passage does not prove full
  recording coverage.
- Judge structure and visuals with the shared checks. Do not require quizzes, flashcards,
  invented prediction prompts or a rearranged recording to satisfy Study's teaching moves.
- Check visual value: where the lecturer's board, slide figure or demonstration carries
  the explanation (a spatial picture, notation, a circuit, hardware), the section shows a
  legible, source-backed visual near the passage: a course-material figure cited by page,
  a captured frame, or a drawn diagram that is not presented as a capture. A text-only
  section is fine when a picture would add nothing; a missing central visual is a
  `representation.shape_fits` finding.

Synthetic template examples can test whether a check is usable. They cannot validate
recording fidelity, real-exam representativeness or learning outcomes.

## Audio and Video Notes

Use the separate [media profile and evidence contract](media.md): eight dimensions
for hands-free audio, ten for concept or Exercise video, never Practice. The actual
source variant selects the profile. Page reviews and media reviews have distinct
revisions and averages. Technical success is not listening/playback evidence.
