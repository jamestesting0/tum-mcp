# Past papers, mock exams and practice

## Replay a past paper

A variant is replayable when every question has a stored statement and solution.
Prepare task-specific `guidance` for every current classified past question assigned
to a pattern: objectives, steps, useful hints, checks and explanations. The student
may leave that guidance closed. A whole
paper shows every question with its solution and marking points behind a disclosure,
so students check themselves; there is no scoring. Follow prepare-exercises'
[guidance](../../prepare-exercises/references/guidance.md) for useful steps and hints:
one step per subgoal, and each step's explanation shows the full working that reaches
its answer. Keep the printed statement. Every frame in a guide step's `blocks`
is visible before the student answers. Show the input there if needed. Put the
worked sequence in `explanation` so Compare reveals it. For example, when asking
for a traversal, show the starting graph first and reveal the visits afterwards.

## Write a mock exam

Read `exam-report --section blueprint` first: profile (duration, points, aids, format),
`topics` and question formats. `topics` lists each topic in lecture order with its
points in every past sitting by date, and the patterns its questions used, with how many
sittings used each. When a sitting shows no points, first record its questions' points
from the pages ([patterns](patterns.md)), so topics are weighed by points. Use `kind: "exam"` and set `duration_minutes`; `instructions` says
what to answer and how. The app already shows the time, points and aids, so never
repeat them there. A mock exam simulates the real exam: its topics, order, recurring
parts, size, timing and points. Design to that evidence, then check:

1. **Coverage**: aim for the best score the student can get, not only the likeliest
   paper. The latest final is the template for the likely topics, their order and their
   points. Topics change, so hedge: a topic the latest final left out but the lectures
   still teach gets a short question or goes into the practice set, never nothing; the
   likely topics keep most of the points. Stay within the prepared scope: for part of the course, use that
   part's questions and share of the time; never add topics the request left out. A
   mock exam need not practise every cheatsheet idea.
2. **Recurring parts**: in each topic, keep the parts most sittings used, in their usual
   order, format and size. A choice item stays a choice item with as many options.
   Rotate the other parts as history does: as many as recent papers have, each a
   lecture method the recent papers did not ask. Cover every kind of part that past
   papers asked at least twice, as short sub-parts when needed, rather than spending a
   topic's points on one long part: each kind practised is a part the student can score.
   These parts belong in the mock, not only in the practice set. To keep the paper's size,
   shorten other parts of that topic instead of leaving one out.
3. **Novelty**: every question is a `variant` of past questions or targets `untested`
   core ideas. A variant names the questions it varies and what changed: a new
   `scenario` with the same parts (the usual change for a recurring problem), a cue,
   constraint, representation, combination or reversal. Changing only numbers
   (`scale`) is weak practice; keep it rare.
4. **Length and difficulty**: per-question minutes add up to the duration, at the latest
   paper's minutes per point; the points match the real exam and use its point steps;
   the difficulty mix resembles past papers.
5. **Answers**: solve every question yourself; marking criteria add up to its points.
   The first sentence says what the student produces; the solution uses only what
   the question shows; if it needs a class, method or value, put it in the question.
   Check every option of a choice item: a single-choice item has exactly one correct
   option, and each option is true or false from what the question shows alone.
   State every convention the answer depends on, such as how ties break or what an
   observed symbol means, and recheck each computed step against it.
6. **Shown, not only told**: every question pairs its text with the code, diagram, UML
   diagram, formula, table or plot it is about, chosen as in prepare-exercises'
   [content](../../prepare-exercises/references/content.md#show-the-question-not-only-tell-it).
   A coding question shows the code or signatures it builds on.

Say in your report how confident you are about each topic and why; never in the app.
A student may ask for a "prediction exam": write a mock exam, and never title or
describe it as a prediction, a leak or official.

`exam-report --section targets` flags similar statements, blueprint drift, topics out
of lecture order, recurring patterns the mock does not practise and guided past questions that stay text only. The build rejects text-only practice
questions and copies of past statements, even with text or code added around them.
A question's first pattern is its main one: it sets the question's topic (its first
concept's topic when it has no pattern) and is the only pattern that counts as practised.
Topic order compares the order in which the mock's topics first appear with lecture
order. A recurring pattern was the main pattern of questions in at least two considered
sittings, within a topic the mock covers; listing it after another pattern does not
practise it, so write the part that asks it.

## Write additional practice

Use a separate set with `kind: "practice"` for important core cheatsheet ideas that
the patterns and their drills leave unpractised. With few past papers, the patterns train
only the moves those papers asked. Compare each pattern's family with the lectures: a
method taught for it that no paper asked yet (a second algorithm for the same task, the
reverse computation, a variant of a design pattern) gets a practice question too.
The set is untimed; omit `duration_minutes` and `instructions`. No blueprint or timing
check applies.
Keep the same question, novelty, marking and solution standards as mock exams.
`uncovered_core` counts practice across patterns, mock exams and practice sets, per whole
entry, so it cannot see an unpractised method inside a practised entry.
It is advisory. Other uncovered ideas are fine and never block readiness.

The app labels forecasts as AI-written practice, never as a prediction or a leak.
