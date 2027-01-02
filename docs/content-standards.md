# Content standards

What every prepared page must meet, in one place. Each requirement names what enforces it:
an invariant flag holds readiness until fixed, a ruled flag must be ruled on by a fresh
checker, a review check is judged in review, and "skill" means the authoring skills teach
it without a mechanical check. A new flag or review check gets its row here; a unit test
fails while a flag has no row or a row names a check that no longer exists.

## Study

| ID | Requirement | Enforced by |
| --- | --- | --- |
| S1 | A rendered section never runs more than two authored paragraphs in a row; the rest is points, steps, an example, a table, a figure or a formula | `prose_run`, `long_section` |
| S2 | A paragraph holds one idea in a few sentences; a long, dense list is grouped into labelled parts or a table | `dense_paragraph`, `inline_list`, `inline_steps`, `long_list` |
| S3 | A worked case shows what is given, the working and the result (`example`, table or walkthrough), not a story; code is real code in its language, one statement per line | `example_in_prose`, `unworked_result`, `prose_calculation`, `compressed_working`, `compressed_code` |
| S4 | Each idea has the shape that fits it: comparisons as tables, procedures stepped, models drawn, parallel cases as tables or examples | `no_visual`, `static_trace`, `static_walkthrough`, `graph_as_table`, `trace_as_table`, `unstepped_table`, `slide_image`, `representation.shape_fits` |
| S5 | Objects the text names are shown, not described | `described_object`, `representation.shown_not_described` |
| S6 | Every symbol and formula is LaTeX, with words in math set as text; text carries no Markdown markup | `plain_math`, `math_word`, `markdown_markup` |
| S7 | Terms are defined before use and never redefined differently | `forward_term`, `definition_refined` |
| S8 | No narration of the source or the page | `meta_reference`, `clarity.no_meta` |
| S9 | Facts, values and citations match the cited pages | `arithmetic`, `citation_page`, `answer_key`, `correctness.source_match` |
| S10 | The unit covers its recorded outcomes. An outcome that asks the student to prove, derive or implement is covered when its method is worked in full and a decisive step is checked; construction practice belongs in Exercises, made only on request | `thin_unit`, `unrecorded_sources`, `coverage.ledger_outcomes` |
| S16 | Every teaching point on the pages a unit cites, and on the pages of the outcomes assigned to it, is taught there or in a linked unit; a page range or a deck-wide outcome is not evidence of coverage; a long required page range no lesson cites asks for a ruling | ruled `uncited_pages`, `coverage.cited_pages` |
| S17 | Content uses its workspace's language, recorded in the handbook as a two-letter code; when it differs from the course's or the student's, key terms are listed once in `app/terms.json` and their bubble gives the other language; a diagram the source shows whole is read with regions, not run as a process | skill, `content_language`, `unused_term`, `missing_pairs`, `invalid_handbook`, `representation.process_shown` |
| S11 | Sentences are the course's own, written from its sources; exemplars lend a shape, never text | `exemplar_copy` |
| S12 | Critical source demonstrations and teaching figures are considered in planning for any concept kind. Review compares each planned example with its actual teaching block, source picture and rendering for inputs, representation, decisive working and tests, endpoint and comparison or result. A concept mention or another example cannot substitute. A source process lists its states in a `script`, the source object behind a derived picture as its `input`, and the outcome states it shows as `marks`; the unit gives each script line a step, draws the input and marks each outcome on the picture. Repeats that add nothing are left out; useful continuations are allowed | the plan check (each selected demonstration names its example, script and input), `source_states_missing`, `source_input_missing`, `source_marks_missing`, `repeated_example`, `coverage.examples_selected`, `correctness.source_match`, `redundancy.said_once` |
| S13 | Each step connects its own facts to its rule; calculations show original inputs and working, arguments show premises and inference. Repeated wording needs a ruling on whether the step's evidence is shown. Visible graph annotations retain the values the source shows | ruled `repeated_step_reason`, invariant `dropped_node_value`, `intuition.reasons` |
| S14 | Repeated content must add a distinct teaching purpose. One continuous process stays in one walkthrough with phases as `subgoal`; a confirmed split across consecutive copies is a must-fix. When its plan records source states or phases, the walkthrough meets that state floor and groups its steps by those phases. Each step shows the state after one operation at source granularity or finer; never merge operations to shorten the run. One atomic action touching several items stays one step. Different inputs or decisions can justify separate blocks, and a static reference needs a reason. A lesson opens with enough context | invariant `source_states_missing`, `source_phases_missing`, ruled `duplicate_stage`, `merged_step_operations`, `untitled_opening`, `representation.process_shown`, `redundancy.said_once` |
| S15 | A staged explanation reveals every source element needed for its reasoning. Labels distinguish running from final values and callout kinds match their content. Every drawn node or cell state has a legend or direct explanation. Values needed for comparison stay on their drawing. For graphs, every stage node appears somewhere in the runs; a node stopped by a depth limit uses `cutoff`, not `visited`. A source shown whole stays whole; extraneous nodes are removed | invariant `never_shown_nodes`, `clarity.one_reading`, `representation.process_shown`, skill |

## Practice (Study practice, Revision, guides, exam drills and mocks)

| ID | Requirement | Enforced by |
| --- | --- | --- |
| P1 | The prompt and visible case stand alone in shuffled Revision. Name compared methods, givens, rules and goal. Solve before revealing options, hints or Recall | `practice_context`, `practice.standalone`, `clarity.one_reading` |
| P2 | Context appears only when it carries data the question needs, with real headers | `generic_table`, `text_only_question` |
| P3 | A visual idea gets a visual context, never a description of it | `representation.picture_carries_data` |
| P4 | Usually three or four options with one defensible key and parallel length and grammar | `key_longest` |
| P5 | Distractors come from real misconceptions | `practice.plausible_options` |
| P6 | No "all/none of the above", no unmarked negative stem | `all_of_above`, `negative_stem` |
| P7 | No word shared only by the stem and the key | `stem_key_overlap` |
| P8 | Feedback names the specific error of each option; the explanation appears once | `repeated_feedback` |
| P9 | Multiple choice uses one layout everywhere: prompt, context, options, Check, feedback, Explain; a numeric practice question uses Check with a typed value; every other step uses Compare | skill |
| P10 | Each multiple-choice mock question provides the printed options in order or a choice check for each group | `missing_choices` |

## Exercises

| ID | Requirement | Enforced by |
| --- | --- | --- |
| X1 | A released statement keeps its original wording and gives its givens; a part is titled with its number and its words appear once | `statement_framing`, `summary_repeats_objective`, `repeated_title` |
| X2 | Guides and solutions follow S1-S6 | `prose_run`, `plain_math` |
| X3 | The exercise links the Study passages, cheatsheet entries and patterns it uses (Recall) | `undecided_link` |
| X4 | Every guide step's Compare shows the working from the step's inputs to its answer, each operation with its rule; a part's guide follows its solution's subgoals; the Solution gives each part's answer only, as code for a programming task | ruled `step_without_working`, ruled `single_step_part`, ruled `answer_without_code`, `unworked_result`, `prose_calculation`, `practice.complete_answer` |
| X5 | Study teaches what an exercise needs on other cases; it never teaches or practises a released exercise's own case | ruled `exercise_case_in_study`, `practice.new_case` |
| X6 | A programming exercise works in one project faithful to its source: each code step writes into an editable file, each editable file has a solved version that its steps point into, and a project from Artemis matches the template byte for byte | `code_step_without_project`, `editable_without_solution`, `solution_unchanged`, `unwritten_editable`, `solved_lines_unchanged`, `project_drift`, `rebuilt_without_reason` |

## Exam

| ID | Requirement | Enforced by |
| --- | --- | --- |
| E1 | Every pattern step that computes or applies a rule shows it under `apply` | `bare_workflow`, `redundant_workflow_detail` |
| E2 | Cheatsheet entries give procedures as steps and set mathematics as LaTeX | `method_without_steps`, `sheet_plain_math`, `sheet_dense_paragraph` |
| E3 | Practice is guided before it is unguided; every listed paper can be replayed | `unguided_practice`, `unreplayable_paper` |
| E4 | Cheatsheet entries link the lessons and exercises that teach and practise them | `undecided_link` |
| E5 | The cheatsheet has a semester map; every idea on it links what it builds on or contrasts with | `unlinked_map` |

## Lecture notes

| ID | Requirement | Enforced by |
| --- | --- | --- |
| L1 | A note stands alone for a student who skipped the lecture: setup, takeaway with condition, the lecturer's working or example, why it matters | `coverage.note_stands_alone` |
| L2 | A frame of the slide or board is attached when it carries the point, legible and never decorative | `coverage.note_stands_alone` |
| L3 | A note adds what the slides do not say and never narrates | `clarity.no_meta`, `recording_narration` |
| L4 | A note links the Study passage that teaches it | `undecided_link` |
| L5 | Mathematics in the summary, notes and highlights is LaTeX; a note's message is one takeaway with its condition | `plain_math`, `math_word`, `dense_paragraph` |
| L6 | A note shows the object it is about (a formula, graph, code or slide crop) instead of describing it | `described_object`, `representation.shown_not_described` |
| L7 | The lecture is organised as chapters of its taught topics in recording order, and each selection decision stays inside one chapter; a guest talk, administration or the recording's end gets no chapter | lecture readiness, `empty_chapter` |
| L8 | A linked Study passage never keeps teaching a claim the lecture corrected | `integration.lecture_links` |

## App text

| ID | Requirement | Enforced by |
| --- | --- | --- |
| U1 | No label, date or count is shown twice in one card or header; no line describes the page | skill |
| U2 | Lecture titles name the topic, never the date | lecture readiness |
