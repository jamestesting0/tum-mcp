# Reviewing a course interaction

Use the [design contract](../course-app-design.md#6-motion-and-interaction) for the hard hover rule and [shared spacing](../development.md#study-renderer) for layout. Start with a task the student is trying to finish. Remove duplicate controls before adding explanations.

## Walk through the task

- **Find a problem.** Hover the contents icon and a long exercise title. Expect a quiet change of emphasis, no tooltip and no local route in the status bar. Tab to both, check their accessible names and use Enter. Repeat on touch. Nothing essential should require hovering.
- **Recall a method.** In lesson practice and pooled Revision, draft an answer and open Recall. Switch between the passages for both methods. Check each cue, the source lesson and the destination of Open in Lessons, including an earlier prerequisite. Neither cue should give away this case. Close it and check the draft, focus and scroll position on desktop and phone. A perfect practice score gets one check mark with an accessible count.
- **Review an Ask edit.** Try a long writing step and an update with a local file link. The step count stays on one line, the log scrolls independently and Undo stays visible beside a short description of the change.
- **Read the problem.** A header source control can collect the sheet and solution references. Check the actual pages reached. Keep a separate citation when it anchors a distinct passage that would lose context if moved.
- **Watch a video.** Click Full screen, then use Space to pause and resume without leaving full screen. Repeat after clicking Captions. Escape exits full screen. When a keyboard user tabs to a button, Space activates that button.
- **Explore the exam map.** Start with the whole course in view. Drill into one topic at a time. Show the related entries together at the final level. Check the longest label, each connector, the selected branch and the way back. After opening a worked question, Back should restore orientation and reading position.
- **Switch activities.** Read Along opens at the current sentence, including paused playback. A manual scroll lets the learner read ahead. While the player owns shortcuts, check both directions, double taps, typing in a field, and the flashcard controls after closing the player. A completed track stays complete after advancing and reopening.

## Inspect the edges

Use narrow and wide layouts, light and dark themes, long labels and the last item in a scrolled panel. Check icon centres, hit areas, line wrapping and focus rings. Compare spacing to an existing component with the same relationship. Make sure a sticky player or drawer cannot cover the final action. Repeat at the other width after fixing one.

For a stale or duplicated state, reproduce the transition that created it. A screenshot taken after a full reload can miss a jump, lost focus, a stale queued update or a position saved against the wrong track. Pair the visual check with an assertion about the state that must survive. See [choosing checks](testing.md).
