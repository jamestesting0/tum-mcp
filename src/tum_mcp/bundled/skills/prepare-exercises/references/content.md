# Structured exercise input

`tum-mcp study schema exercises` lists the authoritative schema's definitions; read one
with `--definition NAME`. `study inspect PROJECT` shows source freshness. Author app/exercises/sets.json and one file per problem, app/exercises/<set>/<problem>.json.

The v1 document binds course_key to one course and contains stable sets with
exercises. Preserve set/exercise/step keys across edits. Sources use inventory keys
and reviewed SHA256 values. Statements and solutions reuse the safe Study block
types (text, code, table, formula, diagram, UML diagram and line graph); no embedded HTML or executed code.
For a required picture, listing or answer template, include a plan `surfaces`
entry with `task` set to `item`, the `source` and pages, the student's `decision`,
the `required` block kind and `stage` of `attempt` or `solution`. Check a requested
proof or drawing in Solution even when Guide already contains it.

Declare every used source. Use optional parts for original subparts and objectives
for observable reasoning goals; the app lists objectives as goals when a student
opens its Guide, so phrase them without giving away the method. A step's purpose is
a private review note and is not shown. Prerequisites pair a Study unit key, and the
`block` key of the passage that teaches the idea when there is one, with an inline
explanation so Exercises can be prepared first; the app shows each prerequisite as a
Recall chip above the exercise that opens the explanation and, from it, that passage beside
the exercise. Later Study builds validate links. Check that the passage really teaches
what the task needs ([coverage](../../prepare-study/references/coverage.md#while-authoring)).
Link that passage instead of explaining the idea again in the statement or steps, and
use Study's terms (`{{term}}`), symbols and conventions, with maths set as in
[notation](../../prepare-study/references/content.md#notation).

Steps contain purpose, prompt, optional rich blocks, sources/check, requested hints
and reviewed explanation. Students answer on paper; the app shows no answer boxes
except the choice options, the code editor, and the graph and plot controls. Pick the
check by what the student should compare with:

Every authored question pairs its text with useful code, a diagram, formula, table
or plot. Shared statement context can support several guide steps; do not copy it
into each one. Preserve a released statement's wording (translated faithfully when it is not in the content
language), but show its relevant object
or a concrete application in the guide. A table that only repeats the prompt is
not supporting material.

| Check | Use and boundaries |
| --- | --- |
| choice | The only check the app grades. Four distinct options, each with feedback that names the misconception; the student can open why every option is right or wrong. Use it for genuine decisions, not to turn a calculation or proof into recognition. |
| numeric | One finite `answer` with an optional `unit`, and `feedback` that repairs the likeliest wrong value. |
| table | Caption, columns and labelled rows. Each cell is `given` text, `numeric` (key, answer, optional unit) or `text` (key, answer). The student sees the table with empty answer cells, fills them in on paper and compares. |
| graph | A safe diagram, a mode (`nodes`, `edges` or `path`), the answer and feedback. The student can select on the diagram; Compare shows the first answer by node label. Use a neutral frame that does not reveal the solution. |
| plot | A line graph with labelled axes and optional given series, increasing `x_values`, one target `y` each, a snap step and feedback. The student can place points; Compare shows the targets as a table. |
| text | One short `answer`, such as a name, a value with words or one line of code (`format: code` with a language), and feedback. Not for prose with many valid phrasings; use `self_check` for those. |
| self_check | A `model_answer` and a rubric of the essential points, with format `text` or `code`. A text model answer is a list of blocks in the shape of the answer: a filled table for cases, points for parallel items, a formula for a derivation. For code, the step writes into an editable file of the exercise's project (`file`) and points at the solved lines it produces with `solution_code` instead of a model answer. Code is never run, and nothing is graded by keywords. |

Every step has a check ([guidance](guidance.md)). For every check except `choice`, the
student presses Compare and sees the answer, the step's `explanation` and, for checks
that have one, the `feedback` under "If yours differs". Compare is the only reveal. The `explanation` is the
step's full working as blocks: it starts from the givens or an earlier step's result,
shows every operation with its rule, and ends at the answer. A one-sentence reason is
enough only when the answer needs no working. For a `self_check`, the model answer is the
working itself: the proof lines, or for code the solved lines with their walkthrough. The explanation then adds only what the model
answer does not show, such as one test traced through the code. The working may end at the answer, but it
does not copy a text model answer (the build rejects a copy). Give exactly one answer: the
clearest form, not a list of variants. Write the feedback as the repair for the likeliest
mistake.

## Say the task first

The first sentence of every question you write names what the student produces and
where: "Implement `Directory.size()` so that ...", "Explain why ...", "Draw the
sequence of calls for ...". Context follows only as far as the task needs it. A
title such as "The task" or a description of the situation alone is not a task. Do
not repeat the task in every step; each step prompt names its own move in one
sentence. A released statement keeps its wording; when it does not say what to hand
in, the first step does. Write no filler such as "Work through the steps" or "Compare
with the solution": the app already offers those controls.

## Point at the code

A programming exercise has one project, its `files` block, built and packed as in
[coding](coding.md). A step that needs code points at it with
`code: [{"path": ..., "lines": "8-9"}]` instead of quoting it; the app opens the file
at those lines beside the step. A writing step names the file in its prompt, sets the
self-check's `file` and points at the starter lines to change; its `solution_code`
points at the solved lines. Line ranges are checked against the files, so pack and
lint again whenever a file changes.

## Give the student everything the answer uses

A student sees only the statement, its blocks, the project's files, and the step
prompts up to the current one. Every class, method, field, value and constraint that an answer,
hint, explanation, rubric or later step relies on must appear there first, or the step
must ask the student to introduce it and name it ("call it `Unit`"). Introduce a name
once and use it consistently afterwards. When an answer needs the current design,
show it: a UML class diagram with the members, the code being changed, or the data in
a table. The project's files declare the fields and types the solved code uses.

Check every step by reading its answer next to only what the student has seen so far.
If the answer mentions something that is not there, add it to the question, the
prompt or a project file, never only to the answer.

## Show the question, not only tell it

A question students must picture from prose alone is harder than the subject. Every
question you write (distilled practice, Exam practice exams, worked practices
and drills) pairs its text with at least one block that shows the situation; the
build rejects text-only ones. Give it a case Study does not work: the lesson's example with
renamed variables tests recall, not the method. A released statement keeps the wording of its givens and tasks, but not
the sheet's framing ("This exercise should refresh your knowledge…", flagged as
`statement_framing`) or its wall of text: give each part its own block titled with its number, enumerations as points,
and the object the learner interprets in its original form. Inspect the entire parent
problem and continuations. Show the weighted graph, circuit, map, code, or blank
template before any Guide. Keep tables for real records and comparisons. A drawing
the student must produce stays in Solution. Open each part alone, then open Solution
directly and check that the requested proof, drawing, labels or code are complete.
Title a part
with its number only ("(a)", "2."); its words follow once (`repeated_title`). A frame, table or figure that belongs to a part follows it untitled, so it
sits under the part's heading ([headings](../../prepare-study/references/content.md#blocks)).
State each assumption the answer depends on inside the part it constrains, as a point
of its statement; do not add an assumptions or sources passage, because the citation
button already carries the sources (`study report` flags both). A step may restate the
one given it uses; do not repeat the list of givens. When a statement relies on a slide
or figure,
redraw what it needs beside the statement and cite it with `pages`. Choose the shape as
in [representations](../../prepare-study/references/representations.md#choose-the-representation):
code or signatures for code; UML for designs and interactions; a diagram or tree for
a graph-shaped structure; a grid for a board or array; a figure for a physical setup;
a formula for symbols; a table for comparisons or lookup; a matrix for a two-input
rule; and a plot for growth. Show a process over the object it changes, following the
shared representation guide. Write prompts, hints and
feedback as in [writing](../../prepare-study/references/writing.md).

In prompts, hints and feedback, put identifiers and short code in backticks
(`` `notify()` ``) so they render as inline code, as in prepare-study.

Make the visual carry information the question needs; never decorate. Keep the code
short enough to read on a phone, and do not let the visual reveal the answer.

Use rich step blocks for long mathematical givens, diagrams, code and tables. A table
the student fills in is the step's `table` check, not a block. Code
blocks accept `line_numbers: true` when a step refers to lines. Distilled practice sets
`kind: distilled` and `distilled_from` (original exercise keys). All
block/graph sources must be declared. The solution's `answers` give one short, direct
answer per original part, in order and labelled ("(a)"), in the form the part asks for: a
filled table, the graph, a formula, code. The working belongs in the guided steps; the
Solution repeats none of it. Keep a useful alternative or correction with the answer
it changes. Put shared assumptions in the statement before the parts that need them.
Omit `solution.notes`. When editing older notes, move useful reasoning into the relevant
guide and remove reports about authorship, source checks or what the solution shows.
For example, show the substitution in the proof and skip “Substitution is shown explicitly.”

`parts` lists the original parts' labels ("1.1.1", "(a)"); answers follow it in order.
For separate guides, give the first statement block of each part a stable `key`, map
the label to that key in `part_blocks` (for example `{"(a)": "cost", "(b)": "decision"}`),
and name the part on every step. The build checks that these anchors are titled,
distinct and in the original order. Title an anchor with its label only (`a`, `(b)`); a
sub-question takes its own label (`i`, `ii`) at level 2 under its question, with part
labels such as `b(i)`. The app prints each label inline before its question text,
indented by level, and drops a title that only repeats the problem number it shows. Each guide follows its part's whole statement,
including untitled diagrams/tables and nested subsections. A new peer or parent heading
ends the part, so shared context for a later question stays outside the preceding guide.
Keep shared givens before the parts they serve. Split lettered sub-questions into their own
blocks when each needs a guide; do not leave them in one list and collect their guides
afterwards. The app uses explicit keys, never a guess from the title or problem number.
Each anchored part has its own Guide and Solution controls. Its Solution reveals only
the corresponding answer in `answers`, without requiring any guide steps or revealing
another part. A step may omit
a check. Record whether a solution is authored or official (official requires
a declared official_source) for provenance; the app shows every solution simply as the
solution. Optional transfer contains a fresh prompt and comparison answer blocks. Set category, summary, week
and due_at are optional and appear in the exercise list; date values include a timezone.
The app shows `due_at` beside the exercise label only until it passes.

Semantic exercise changes start fresh progress while retaining old browser records;
reviewing source hashes or changing group labels alone preserves learning revision.
Do not copy student responses into authored data. Keep comments in .tum-mcp/comments.json.
The single builder installs shared assets and one payload, exposing only authored
workspaces. Preserve unaffected Study unit files and unchanged exercises byte-for-byte when possible.
