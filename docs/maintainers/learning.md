# Improving what the agent teaches

The harness includes the agent's instructions, examples, defaults, content models, checks and review process. Judge them together by what a student can do with the result of an ordinary short request.

## Review a real learning task

1. **Check the scope first.** Trace the requested dates or topics to the actual pages, sheets and available recordings. Compare the prepared items with that inventory. Name missing evidence and partial coverage. A polished page cannot compensate for a missing exam method.
2. **Follow one unfamiliar problem.** Can a learner recognise the cue, distinguish a tempting alternative, execute the steps, check the result and explain when the method fails? Time a first attempt without opening the solution. Record wrong turns, repeated lookups and unnecessary navigation.
3. **Inspect the explanation against the source.** Keep the critical worked examples and omit repeats. Each needs its inputs, picture or equivalent representation, decisions and reasons, intermediate states and endpoint. Define notation on first use. Put the citation where the student can verify the claim.
4. **Change the input.** Test the same skill on a held-out problem. Recognising a memorised answer gives weak evidence of transfer. If no learner took the test, report the observed content quality and the remaining uncertainty.

| Workspace | A useful check |
| --- | --- |
| Lessons and Lectures | Could a newcomer reproduce the decisive step from this explanation? Show a sequence when state changes, or an annotated figure when the relationship is static. |
| Exercises | Can the learner attempt the original question before seeing assistance, then find the first step where their reasoning diverged? |
| Exam cheat sheet | Can the student go from course overview to a small group of related ideas, compare nearby concepts and return without losing their place? |
| Exam patterns | Does the prompt contain the cue that actually selects this method? Show a contrasting case, work a complete instance and ask for an independent attempt with different inputs. |
| Audio and video | Listen without looking at the screen. Does the narration name the quantities and operations? In video, does the board show the exact state the voice refers to? |

For example, a shortest-path lesson can show a graph and queue without teaching the update. A concrete trace gives the current distance 4, edge weight 3, previous best 9, comparison 7 < 9 and the resulting distance and predecessor. A fresh edge of weight 6 tests whether the learner knows when to leave the previous best alone.

## Turn one defect into a reusable improvement

First locate the earliest owner that can prevent the mistake. Prefer a correct default, helper or normalisation. If the choice needs judgement, improve the planning instruction or exemplar. For a detectable error, identify the broken field and a concrete repair at the earliest check. Reserve post-render detection for effects that require the rendered result.

Replay the failing item first. Then compare a baseline and candidate on the same small, source-backed task with fresh authoring and blind review. Keep a second course or problem out of tuning. Record correctness, coverage, first-attempt quality, time, cost and repair count, including unsuccessful runs. Check that the change solves the original failure without forcing extra material on a simpler task. Passing a schema, playing a clip or clicking through a guide proves only that particular operation.

Use the [Skill Lab procedure](../../skill-lab/README.md) for experiments. Keep the connected account read-only, isolate variants and keep course material, transcripts and profiles private. Only synthetic cases belong in committed regression fixtures.

The [content standards](../content-standards.md), [planning reference](../../src/tum_mcp/bundled/skills/prepare-study/references/planning.md) and [exam skill](../../src/tum_mcp/bundled/skills/prepare-exams/SKILL.md) own the authoring details.
