# Registry and patterns

## Extract every question

Read the rendered parent problem from its introduction through its last continuation.
Include the cover rules, figures, legends, subparts, available choices and separate
answer sheets. Record the source revision and PDF page spans on the blocks. Solve
once with the key closed. Separate what the examiner supplies, what stays blank,
what the student must decide and what appears only in feedback. Keep that distinction
for every reuse of a part. Check against the original again after rendering.

### Design the first attempt

For each worked example and drill, record in the plan's case what students read,
which decision they make, what they hand in and where the original asks it.
Use the same reasoning load, scale and answer shape as the complete source task.
A short illustration can introduce an idea. Also give a full exam-sized attempt.
Record each required input, template and completed drawing in plan `surfaces`.
Use `task` of `example` (one-based number as a string), `drill`, `past` (question
key), or `item` for one mock question. Set `stage` to `attempt` or `solution`.
For instance, a practice search with two one-way roads can declare

```json
{"task":"drill","key":"roads","source":"Problem 1, pp. 1–2","decision":"Choose the next frontier node","required":"diagram","graph":{"kind":"graph","edges":2,"directed":true,"links":[{"start":"s","end":"a","label":"2","directed":true},{"start":"a","end":"g","label":"3","directed":true}]}}
```

Include every edge in `links` for a structured graph. Keep labels short enough
to read together on a phone. Try a top-to-bottom layout with a key for estimates.
Check the rendered input before opening help, including the narrow Recall panel.

- Traversal or search starts with a labelled drawing, arrows only where directed,
  costs on links, estimates beside nodes, the start and goal, priority, tie and
  stopping rules. Specify whether cost means summed weights or edge count. Keep the drawing visible as choices change. Show the frontier
  and a changed parent in the working. A comparison table belongs after the traces.
- For colouring, keep the map or constraint graph, fixed colours, palette, symbols
  and remaining domains. Show the same layout through a failed branch and recovery.
  If students must construct the graph, give the constraints and a blank scaffold.
  Keep the edges they must infer for Solution.
- Supply actual code with positions, circuit wires, gate labels and cuts, timing
  axes or precedence links. Leave output positions blank. Keep genuine tables for
  looking up data, pairing jobs and durations or filling cache or scheduling rows.
  A two-column inventory of named givens destroys structure in spatial tasks.
- Repeat every needed input in standalone practice. Name the methods when the
  examiner does. If selecting the method is tested, leave that inference open.
  Give the student an optional trace sheet in Guide only if the exam omits it.
  Recompute each changed instance, every distractor, hint, rubric and answer.
  Show why the first tempting wrong move fails. A new task should change a decision.

### Register the parts

For each variant, list every subquestion with its number, points as printed (never
inferred), format and locator. TUM papers often print a subquestion's points only as the
margin boxes beside it (0, 1, 2: the highest box is its points) or in brackets after a
part; look at the page and record them, because the blueprint weighs topics by points
only when every question has them. Store the statement when it will be shown: worked
practices, guided past papers and the near-copy check need it. Compare each stored
statement with its page before review. Keep the original instructions, options,
labels and blanks, translating faithfully when needed. Put teaching prompts and
simpler wording in the Guide.
Statement block titles stay neutral ("Question 3") so they never name the method.

Give each question a status:

| Status | When |
| --- | --- |
| `classified` | One to three patterns (the first is primary) and the concepts it tests. |
| `out_of_scope` | No longer taught or outside the course; give the reason. |
| `unreadable` | The scan or text cannot be read reliably; give the reason. |

Use `confidence: low` when the classification is a judgment call; `exam-report`
lists those for review. Nothing is dropped: the report shows every question's state.

## Define a pattern by its solving strategy

A pattern is a transferable way to solve a family of questions, not a topic name and
not one year's numbers. Reuse an existing pattern when the same workflow solves the
new question; create a new one only when the first steps differ. A pattern explains
choices and limits for a student who has studied the topic; it never re-teaches a
concept. The page shows a Recall row for its `concepts`, which opens the Study passage.

- **Cues**: what a student can see in the question text (a structure, a given, a
  phrasing). Never the concept's name, because the exam does not print it.
- **Workflow**: the steps an expert takes, each one action, with an optional reason.
  Write it so a student who studied the topic can follow it under exam time without
  recalling anything elsewhere: each step acts on the question's givens, and every step
  that writes an equation, computes a value or applies a rule shows it under `apply`.
  A rule includes an order key, a tie or stop rule, a test and a code idiom. A step that
  computes without its formula is refused (`bare_workflow`). Only a judgement step that
  applies no rule, such as weighing two designs, has no `apply`.
  It must solve every listed instance; check it against each one. When the method only
  holds under conditions, the first step checks them; when the answer can be verified,
  the last step says how.
- **Decision steps**: only where this pattern's past questions, variations or forecasts
  really need different next moves; most patterns have none. Never invent a degenerate
  input (an empty sample, a single object, a zero count) to create a fork: an edge that
  matters is a pitfall or a line in the cheatsheet entry. The cases share the steps before
  and after the fork; a first step that only picks which method to use means one pattern
  per method, and a limit on how many patterns to write is met by covering fewer question
  families, never by merging methods into one. The step names the decision and
  lists two to six `cases`: `when` is something visible in the
  working ("substituting gives \(0/0\)"), `then` is the next move. Place each fork by
  what it decides:

  | The fork | Where it goes |
  | --- | --- |
  | Picks a final formula or value (the Master theorem's three results) | A cheatsheet entry, reached through Recall |
  | Changes the next move (\(0/0\) -> L'Hopital, \(c/0\) -> one-sided limits) | Cases on a decision step |
  | Changes only the rule one shared step applies (the frontier's order key in BFS, UCS, greedy and A\*) | Cases on that step, in one pattern |
  | Changes the first moves | A separate pattern |

  Cases never overlap: every listed instance falls under exactly one.
- **Apply**: what a step or a case applies, which the student opens under it with a
  click. `do` or `then` names the move in one line; `apply` shows it: `text` (the rule in
  words, inline math allowed), `math` (up to four display formulas, written exactly as
  the answer uses them) and `code` with its `language` (the lines this step writes). Give
  it when the visible line names a formula, rule, answer frame or code the student still
  needs to see, so "form the weighted projectors" never stands alone. A step that
  computes a value shows the formula it computes with, in `math` or inline in `text`
  (\(EU(a) = \sum_s P(s \mid a)\,U(s)\)); "multiply each utility by its probability and
  sum" in words is not a formula (`bare_workflow`). A complete one-line verbal rule with
  nothing to compute can stand alone. One `apply` holds one rule: rules for different
  situations ("For DFS ...; for UCS ...", "Tree: Composite. Wrapper: Adapter.") are
  cases on that step (`hidden_cases`). An expansion adds a missing formula, code, condition or
  useful working detail; never copy or merely paraphrase `do` or `then` into `apply.text`.
  The answer's shape (a proof frame, a table to fill, a code skeleton) is
  visible blank when supplied. Fill that same shape step by step. An applied formula
  gives its variables' meanings in this pattern (`symbols`, required; a meaning written once
  serves every formula of the pattern), following
  [variable meanings](../../prepare-study/references/variables.md).
- **Marking points**: what earns points. `official` only from a marking scheme or
  official solution; otherwise `inferred`. Never grade prose by keywords.
- **Pitfalls**: where students actually lose points, each as `situation` (the moment in a
  task where it happens, as the student meets it: "Turning the amplitude after \(k\)
  iterations into a probability"), `wrong` (what a student writes there, the actual working
  or code, not a description of it), `right` (its correction) and `why` (the rule the wrong
  line breaks), one line each, with `step` when it belongs to one workflow step. Take them from marking schemes, solutions and exercise feedback.
- **Variations**: how the pattern changed across sittings (a new constraint, another
  representation, a reversed question).
- **Worked practice** (`examples`, required): questions solved through the workflow, past
  ones with their stored statement and solution or authored ones. When one calculates,
  its solution is a `derivation`, one transformation per line with the workflow step it
  applies as its reason.
  - How many: one example without a decision step. With one, the examples cover every
    case once, shaped like the course's exams: cases that past papers ask together become
    parts of one question (`part` on each step); a case that needs its own setting gets
    its own example. Each example adds a case the earlier ones left open.
  - Steps: each example, or each part, applies every workflow step in order (several
    steps may apply one workflow step). Ask for one move and show its worked answer
    as the step's `apply` shows. For a long calculation in worked practice or a drill
    Guide, give a `hint` that works the first operation on the actual inputs and
    says how to continue. For example, compute one row and say how to combine
    the rows. Leave the remaining rows and the decision for the student. If that
    first operation would reveal the answer, point to the deciding input instead.
    On a decision step ask for the part the student must work out. Give `case` and one
    `case_feedback` line per case naming the given that decides it ("the counts sum to
    12, so the maximum is inside the interval"); "not this case" teaches nothing. Ask about
    this question ("Substitute \(x=2\). Which case is this?"), not a bare "Which case
    applies?". By default the options are the workflow's `when` conditions.
    If the problem already names the condition, set `case_options: "then"` and
    ask for the next move. The options now show the distinct `then` actions
    in the same order. For example, with BFS given and a node waiting, ask
    where the new children go. Explain why the waiting node keeps its place.
    Check that neither the prompt nor an earlier answer gives the choice away.
    This works in drill guides too. The student answers on paper; a choice is checked, anything
    else is compared. For code patterns, the steps that matter write code from a starter
    signature and compare with a model answer.
  - Size and format: match the exam. Use an input as large as the exam's (the same
    number of nodes, rows or classes) and its answer format (tick a sequence, fill a
    table, write code). When exams ask the reverse question (find the value that gives a
    stated result), practise it too.
  - The question states its task in the first sentence, adds no filler such as "work
    through the steps", and shows everything the answers use: the current classes as UML
    or code, a network as a drawing, comparable records as a table, a programming task's files as a `files` block that
    steps point into with `code` references. A step that expects a new name gives it
    ("call it `Unit`"). Solve it yourself; record an official solution only when it is one.
- **Drill** (required): items attempted without help, each self-contained like the worked
  practice. Every case is practised again here in a new setting; name it in `cases`
  (never shown). Prepare an optional `guide` using the same step fields as worked
  practice: a specific `prompt`, an optional useful `hint`, a check where appropriate
  and `answer` blocks with the full working from the step's inputs to its result, as in
  a guided exercise, linked to the relevant workflow `step`. Guide stays
  closed for the initial attempt; it opens one move at a time in a Guide | Solution
  panel. Hints give a next move without giving the result. Keep each prompt aligned
  with the actual question, and retain a complete standalone Solution.
  Each item opens a Solution with its expected answer, the explanation and,
  for a full problem, a worked `solution`; only a multiple choice is checked on screen.
  A `self_check` already shows its full `model_answer` in that panel. Omit `solution`
  when it would repeat that answer; both fields are visible together.
  Solve each version from its own inputs. Check every hint, Guide step and
  explanation against that working. For a rejected sequence, give the first
  differing position, the expected value and the actual value. End the trace
  there. For a repeating choice, check the tie at the instant of selection.
  Match the rubric to what the question actually asks the student to submit.
  Try solving the drill without its key workflow step. Ask for the relevant working
  or change the givens if a student can get full credit while skipping that step.
  Order items so neighbours need different cases. In a programming course, a drill on a
  code pattern asks for code from a starter file or signature, never a prose
  explanation of the code.

Show the assessed object before any help, including on past questions reused by key.
Use `prose_reason` only for an intrinsically verbal task with no missing visual input.
Check that a learner can attempt it with every answer and guide closed. Follow prepare-exercises'
[content](../../prepare-exercises/references/content.md#show-the-question-not-only-tell-it).

The order of patterns comes from `exam-report --section stats`: sitting occurrence,
points share when every mark is known, and recent appearance. It is a study guide,
not a forecast; with few exams the app says so.
