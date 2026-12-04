# Interaction pass

Work the item in the app as a student, at desktop width (phone only when asked), with
`tum-mcp study serve PROJECT`. Drive a browser when the host can; otherwise work from the
data and the contact sheets and say which steps you could not try. This pass scores
Practice.

The app's own tests cover its controls; this pass is about the content as the student
meets it: what feedback, hints, Compare and the solution say, in the order they appear.
Work every question and step from the data, and walk at least one question and one
exercise step of the course in the browser, where text revealed only on interaction
(feedback, Compare, explanations) is read in context.

## Procedure

1. Practice questions: answer before Check. Pick a wrong option first; its
   feedback must name the mistake that leads there. The hint recalls the idea without
   naming the option. Then expand the explanation of every other option. For a numeric
   question, type a wrong value first: its feedback must name the usual slip, and the
   correct value with its unit must match the rounding the prompt states. Type a
   non-number once; the app refuses it without scoring.
2. Traces: step through every frame. Each caption says why its step happens, and the
   state rows change exactly as the caption says.
3. Exercise steps: attempt the step before opening hints, then inspect the useful hint
   levels. For a table, compare an incorrect paper answer with the revealed cells.
   For an interactive graph or plot, try an incorrect selection or value. The revealed
   answer and explanation must answer the step's demand.
4. Code steps: inspect the supplied declarations and trace the model answer against
   the task. Do not run course code; the app's code editor does not execute it.
5. Flashcards: the front asks one thing and the back answers exactly that.
6. Exam patterns: in every example (switch between them) and part, pick a wrong case first;
   its feedback must name what in this question rules it out. Read every case
   and every pitfall's situation, wrong line, correction and reason. Work each Practise item
   before its Compare or Solution.
7. Navigation: every control is reachable by keyboard and visible, the page never
   scrolls sideways, and returning to a step keeps the student's work.

## Findings

Name the step or question key and what happened: "`trace` step 3: Compare shows the
frontier but not the explored set the prompt asked for."
