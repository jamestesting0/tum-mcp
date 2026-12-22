# Hands-Free Revision & Walkthrough Design (`mode: "revision"` & `mode: "walkthrough"`)

Use this guide for **Quick Revision** tracks (`mode: "revision"`) and **Exercise Walkthrough** tracks (`mode: "walkthrough"`). For teaching a Study unit from scratch to a first-time learner, use [study design](study-design.md) instead.

The listener may be tired, walking outside, unable to see formulas, or jumping straight to a chapter. Keep every sentence calm, human, and self-contained; never demand speaking, tapping, writing, or pausing the player; and never invent new course facts or examples.

## 1. Quick Revision (`mode: "revision"`): Guided Refresher, NEVER a Vocabulary Dump

A student listening to Revision audio has studied the topic before, **but their memory is rusty**. They do **NOT** want a robot blasting flashcard definitions, exam metadata (*"Topic X appears first in true-or-false questions..."*), or 12-second raw LaTeX symbol chains at high speed!

Your job is to act like a **calm, crystal-clear coach walking them through the whole topic in ~5–8 minutes** so the ideas reconnect in their head and every critical rule, boundary, and trap actually sticks.

### Two Sources, Never Mixed
- **Exam Revision (default):** Adapts prepared `app/exam/` concepts and solving patterns grouped into bounded **decision families** (e.g., 4–6 related concepts + 1–2 solving patterns). Declare explicit family membership in `audio-notes plan` so no entry is omitted or duplicated across families.
- **Study-unit Revision (explicitly requested on a Study unit, e.g., when `app/exam/` is not prepared yet):** Adapts one prepared `app/study/units/<key>.json` unit. Never silently substitute Study-derived material when the user asks for an Exam cheatsheet or prepared exam-pattern track, and never mix Study units with Exam entries in one track.
  - Required locators are computed deterministically: every **learning objective** plus every **`definition`**, **`formula`**, and **`callout`** (`pitfall` and `note`) block.
  - **Cover objective-demanded distinctions beyond block types:** If an objective requires a comparison or selection living in a `table`, `text`, or `derivation` block, cover that block too and record its locator in `chapter.covers`. Do NOT pad `left_to_page` with non-required blocks.

### Walk the Listener Through a Connected Story (Zero Vocab Dumping)
1. **Open by re-anchoring the core idea AND carry ONE tiny concrete mental anchor throughout:**
   - *Bad (mindless vocab dump):* `"Markov decision processes appear first in true-or-false questions. An MDP models sequential decisions in a fully observable, stochastic environment. It is a five-tuple: states S, actions A..."`
   - *Good (calm guided refresher with a tiny anchor):* `"Let us refresh Markov Decision Processes. Picture a robot in a tiny hallway trying to reach a plus-ten charging dock, always knowing which square it stands on, but with noisy moves where trying to go forward can slip sideways. Because outcomes are random, one fixed path fails — you need a complete backup plan mapping every state to its best action, called a policy."` `[1.2 s pause]`
   - **Concrete hallway numbers FIRST — BEFORE stating EVERY single formula, convention, or pattern recipe (ZERO exceptions!):**
     - **Discounting:** Walk step 0 (`10`), step 1 (`9`), step 2 (`8.1`) FIRST, pause `1.4 s`, THEN state the general discounting rule and the `R_max / (1 - gamma)` cap (`10 / 0.1 = 100`)!
     - **Bellman (BOTH conventions grounded in concrete numbers BEFORE naming the abstract rule — never drop transition rewards without numbers!):** Stand one square from the `+10` dock (`80%` chance forward reaches `+10`, `20%` chance lands in a `0` dead-end → average next value is `80%` of `10`, which is `8`, `[1.4 s pause]`). Under **state rewards** (step cost `-1` for standing here, `gamma = 0.9`), add `-1` outside: `-1 + 7.2 = 6.2` `[1.6 s pause]`. Under **transition rewards**, suppose reaching the dock earns `+10` while slipping costs `-1`: each outcome's reward sits inside the average (`80%` of `+10` plus `20%` of `-1` = `7.8`, `[1.6 s pause]`). Now both Bellman forms are 100% concrete and effortless!
     - **Policy Evaluation:** Lock the move to always go right along a 2-step chain (`Square A -> Square B -> +10 Dock`) so the maximum vanishes and you solve plain straight-line equations by plugging Square B into Square A (*back-substitution*).
     - **Pattern 2 (Bounding Unknowns — concrete example FIRST, then 3-step recipe!):** Walk `R + 9 >= 5 -> R >= -4` and the negative-division sign flip (`-2R >= 6 -> R <= -3`) FIRST, pause `1.5 s`, THEN recap the 3-step exam checklist!
2. **Role-based spoken math, zero cold words, max ONE Big-O per sentence:**
   - **Never say `"five-tuple"`, `"right-hand side"`, or `"Gaussian elimination"`, and never drop `"discounted"`, `"Bellman equation"`, or `"nonlinear"` before explaining what they mean in 5–10 plain words!** (e.g., *"nonlinear — meaning picking the maximum bends the math so you cannot solve it like plain straight-line equations"*; *"solving n straight-line equations takes work proportional to n cubed, written big O of n cubed"*).
   - **Max ONE Big-O expression per sentence**, with a `1.6 s` pause separating Value Iteration's cost from Policy Iteration's cost so exponents never blur together!
   - **Never spell chalkboard subscripts aloud** (`U i plus one`, `U i`, `pi i plus one`, `U pi` — `speech.subscript_jargon` warns!). Speak crystal-clear human roles. Keep terminology 100% consistent.
3. **Keep Exam Pattern chapters punchy, conceptual, and hands-free (NEVER a dry subscript checklist!):**
   - Never run 4+ dense/math sentences or >45 seconds without a `1.1–1.2 s` digestion pause right after a completed rule, calculation, or exam case (`pacing.dense_stretch` warns!). Avoid redundant back-to-back pauses on trivial 1-sentence recaps — spend your pauses where real ideas or calculations land.
   - Focus spoken Pattern chapters on **fast exam-cue dispatch and traps ONLY** — NEVER re-explain concept rules you literally just taught 2 minutes earlier! Give one 15-second concrete numerical anchor per pattern, avoid awkward phrases like `"plus minus one"` (say *"subtracting one"*), place ONE clean pause after a 3-cue dispatch (not mid-list!), summarize exam-marking principles in 1 natural sentence without dry paper-formatting boilerplate, and move multi-row worked tables + past-paper skin/variation lookup lists cleanly to `left_to_page`.

### Smart Adaptive Cadence, Clean Pauses, Zero Unseen-Table Fragments
- **Built-in smart adaptive prosody (`rules: 2`):** Set local Kokoro Revision voice profiles to base **`speed: 0.94`** (`af_heart` or `bm_george`/`am_michael`). The harness moves briskly through framing, spotting cues, and recaps (`brisk: ~1.02x`, `0.22 s` gap), holds a crisp refresher pace for normal rules (`steady: ~0.94x`, `0.32 s` gap), and eases down smoothly onto dense formulas, calculations, and exam traps (`measured: ~0.86x`, `0.48 s` gap), with `1.6 s` chapter breaks. Use sparse inline `"pace"` overrides in a draft only when you want to adjust a specific line.
- **Digestion pauses ONLY after completed ideas (zero choppy double-stops):** Place **`1.2–1.6 s`** pauses (`equation` or `reset`) right after a core concept, concrete calculation, formula, or exam case finishes landing — **never** after an intro/setup sentence (`pause.after_signpost`), never right BEFORE the formula it belongs to, never right before a chapter's single closing sentence (`pause.penultimate`), and never on two consecutive sentences (`pause.choppy_double`). Never include `"predict"` quiz pauses in Revision (`check` rejects them).
- **Zero cross-chapter repetition:** State each definition, trigger, formula, and pitfall **once** cleanly; let pattern chapters focus on workflow order, decision cases, marking rules, and distinct traps while referring back to earlier concepts by name.
- **No unseen-diagram orphan numbers or labels:** Never drop unexplained exam labels (`"U one of C twelve"`) or numerical fragments from an unseen table/grid; either anchor them completely or move visual-heavy worked examples to `left_to_page` with a specific visual reason.

## 2. Exercise Walkthroughs (`mode: "walkthrough"`)

An exercise track talks the listener smoothly through one prepared solution under `app/exercises/` (`rules: 2` recommends Kokoro base `speed: 0.92`, adapting automatically across `~1.00x / 0.24 s` framing, `~0.92x / 0.34 s` reasoning, and `~0.85x / 0.50 s` active calculations, with `1.6 s` chapter breaks). Per part:
1. State what the part asks and every given value it uses (naming the graph, grid, or system layout cleanly before referencing nodes or edges).
2. Name the method and explain in plain words why it fits these givens.
3. Walk every guide step with its reason, restating active state (e.g., frontier and reached values) before any step that depends on it. Place `1.2–1.3 s` digestion pauses after completed formulas or major checkpoints (never after empty setup lines).
4. State each verified answer with its unit and condition, and close a multi-part exercise by recapping every answer in order.

Long algebra, a large table, or a purely visual diagram may move to `left_to_page` with a specific visual reason; still speak the result it gives so subsequent steps follow smoothly.

## 3. Chapter Re-entry & Delivery
- Every chapter opens by naming its subject and enough local context to stand alone; never begin with *"This"*, *"It"*, or *"Now divide it by that"*.
- Rewrite raw code operators, array indexing, Big-O, and identifiers into natural speech (`!=` → *"not equal to"*, `O(t)` → *"big O of t"*) and make negations, exceptions, units, and quantifiers unmistakable — `listen` verifies numbers, negations, ordered meaning spans, and real PCM silence on planned pauses.
- Use the shared eight-dimension [audio profile](../../review-course/references/media.md). Delivery requires full listening evidence (`listen` or human listening) bound to the exact artifact and publication hashes.
