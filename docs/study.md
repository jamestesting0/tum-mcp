# Course study projects

Six base skills cover source reading, course sync, Study preparation, Exercises
preparation, exam preparation and publishing. They run in your local agent, using the connected
MCP tools to read course sources. The CLI validates and stores the resulting local
files; it does not run an AI model.
The optional `prepare-lecture` skill adds a Lecture workspace; install it with
`tum-mcp install lecture`. See [Lecture](lecture-notes.md).
The optional `audio-notes` skill turns prepared lessons into spoken tracks; install
it with `tum-mcp install audio-notes`. The optional `video-notes` skill turns prepared
topics into depth-first visual explanations and selected Exercises into solution
walkthroughs; install it with `tum-mcp install video-notes`.

## Start with one course

Use `sync-course` for both initial setup and later source updates. For a new project,
provide the course title and semester when known. The agent verifies
its availability, resolves source IDs and asks about ambiguous mappings. A project
cannot switch course or semester. Use a separate directory for another course.

```text
Initialize ./pse-ws26 for Patterns in Software Engineering (WS26/27).
Use its available Artemis teaching material and record any missing sources.
```

The agent inventories Moodle materials, announcements and forums; Artemis
lectures, learning units, student slides and statements; and mapped Zulip course
discussions. It reads only enabled sources. An unavailable login or partially
retrieved source is recorded as a gap rather than an empty course.

```text
pse-ws26/
  AGENTS.md                 Managed agent guide, then your own rules
  materials/
    content/                Lectures, slides and reading
    exams/                  Available revision material
    exercises/              Released statements and practice references
    other/                  Announcements and course information
  .tum-mcp/
    course.md               Cited course structure, logistics, rules and unknowns
    state.json              Course binding, source versions and coverage
    notes/                  Detailed course/agent notes when needed
  app/                      Shared Study, Exercises, Exam and optional Lecture website
    study/                  Study index and one file per unit
    exercises/              Exercise-set index and one file per problem
    exam/                   Exam index, concepts and patterns
    lectures/               Optional Lecture index and entries
  audio/                    Optional category audio derived from the prepared website
  videos/                   Optional explainer videos derived from the prepared website
```

`AGENTS.md` starts with a managed agent guide; keep your own rules and standing
preferences outside it. The guide tells the agent that it works for a student of this
course, which skill handles which kind of request, how to read short requests such as
"this week" or "the exam", where each kind of course information lives, and how to
answer as a tutor: from the course's own sources and notation, with the next step
before a full solution. `study sync` replaces an outdated guide and
keeps the rest of the file; an edited guide is kept and reported for review.

The guide sends the agent to `.tum-mcp/course.md` first. That short handbook explains
the course's goals, lectures/tutorials, weekly work and platforms, assessment/bonus
conditions, conventions (textbook, notation, answer format), communication and
preparation map. Its `content_language` names the language the course is taught in,
`student_language` the language you write to the agent in, and `languages` the language
chosen for each workspace (see [Course languages](#course-languages)). Claims carry source
links/locators and checked dates; unknowns and conflicting announcements stay visible.
Detailed source content remains in materials/. All TUM MCP course state, plans and
agent notes live under .tum-mcp/.

For requests spanning workspaces, the agent records the original request and expected
outputs in `.tum-mcp/batches/ID.json` (`study schema batch`) before drafting.
Forecast questions use `exam/mock/MOCK/QUESTION` item keys. A pattern batch also
checks its visible cheatsheet. Write every declared Study, Exercise and pattern plan
before launching the fresh plan checker; it checks the pending plans together.
Repair pending lesson plans together before another batch check. The first pass keeps
all blockers. A later new reason must name a concept changed since the previous check
or map to new source evidence; otherwise it is recorded as advice. Earlier unresolved
reasons remain blockers when repeated.
Study and Exercise source requirements first pass
`study report PROJECT --section coverage-plan --preparation ID`, independently of
authored content. Plans name that `preparation`; their approval records its fingerprint
so later scope changes require a fresh plan check. Study and
Exercise demand mappings, approved plans, computed checks and current browser evidence
must pass `study report PROJECT --section readiness --batch ID` before the combined
`review start PROJECT --batch ID`. Missing outputs do not consume the review round.
The independent review then checks the quality and meaning of those mappings; a ready
draft is not a claim that every teaching decision is already correct.
Mixed batches also review course structure and links between their workspaces.
Content preparation stops there and asks whether to review, unless review was already
requested. Approval defaults to one review-and-repair round; its report includes scores,
repairs and unresolved verification. Score coverage identifies how many current items
have complete checks; averages over that subset are not an overall repaired-batch score.
Extra rounds require the student's request.

Before moving on from an authored item, the agent follows its published procedure
on the worked input and a relevant boundary case, and reads an Exercise solution
without its guide. A correct trace or executable answer key does not prove that
the displayed instructions include their loops, branches and exits. This author
check happens before browser readiness and the optional formal review; it adds no
review round. The assembled draft then checks prerequisites and cross-item consistency.

Packaged completion hooks enforce this stopping point in Codex, Claude Code, Cursor
and Antigravity using each host's native lifecycle. Setup installs the guard and
checks registration. Codex setup asks its runtime for the exact owned hook hashes,
records only those trust entries, then verifies them. It never enables all hooks or
changes approval/sandbox policy. Other hosts use their own hook configuration;
workspace trust and administrator settings still apply. The bridge requires Node.js,
as supplied by the npm installation. An author registers an explicit
batch with `study task start PROJECT --batch ID`; review is off unless its requested
budget is supplied with `--review-rounds`. Use the `--owner HOST:ID` supplied by
the host context when starting, finishing or pausing a task.
`study task finish PROJECT` checks current
evidence before handoff. The guard only continues a task owned by that chat. User
interruptions pause it; three continuations with no file progress stop it as stalled,
with incomplete work still reported. Completed tasks do not restart on later edits.

`sync-course` reads the relevant authoritative sources and maintains the handbook;
the CLI scaffolds it without pretending to understand the course. Its review receipt
records the local generation and hashes of supporting sources. `study inspect`
reports changed supporting sources and coverage gaps so refreshes can focus on
affected claims. A reviewed local snapshot does not establish live freshness or
complete understanding. See the bundled sync-course context reference for the full
source-review workflow.

## State-based workflow

`sync-course` starts with `tum-mcp study status PROJECT`, a read-only local check:

| Mode | Action |
| --- | --- |
| `initialize` | Verify the chosen available course, then initialize its inventory. |
| `sync` | Reuse the bound course/semester and known source IDs; check the requested changes. |
| `recover` | Inspect incomplete, damaged or conflicting local state before writing. |

Existing material without state is inspected before adoption. Damaged state and
customized instructions are preserved; they are never treated as an empty project.
The status check does not authenticate services or prove upstream freshness.
The underlying `study init` and `study sync` commands remain separate.

## Keep it current

Ask `sync-course` to compare the project with connected upstream sources. It
reuses the saved course, semester, source IDs and reliable revisions. It retrieves
changed material and updates course knowledge. Incomplete listings never imply withdrawal. Withdrawn sources
keep their local originals; edited or deleted managed files are reported for review.
Unchanged payloads can be reused when their source binding, URL, locator and
reliable revision match. Pending content stays pending across repeated checks;
a metadata-only check cannot make unfetched content current.

The agent updates course facts outside the inventory block. The helper checks
that its managed block has not been edited before replacing it. LF/CRLF
conversions are accepted, and synchronization preserves the existing line-ending style. A failed write
restores files when possible and reports any remaining conflict.

## Prepare the website

Ask `prepare-study` to create or extend the Study workspace in `app/`. The agent
writes one file per unit under `app/study/` from your stored course material, and `tum-mcp study build`
installs the shared course app and checks every cited source. Units follow the
course's lecture or week sequence when useful, or consistent topics, with at most
one category level. Lessons use the language chosen for Study; a key term's
source-language form appears in its bubble. Study teaches proofs, derivations and code in full and checks a
decisive step; writing them yourself is Exercises work, prepared when you ask. Code listings
have a Wrap lines toggle. Every unit has:

- Content: a short lesson with objectives, source links, assumptions and worked
  examples, using formulas, tables, code, graphs, UML diagrams, flowcharts, drawn figures
  or plots where they help. Graphs keep the rows and columns the author chose; UML
  diagrams and flowcharts are laid out automatically; plots draw functions from their
  formula. On a phone a drawing shrinks only until its text reaches 12 px and scrolls
  sideways beyond that. A hard idea comes as short numbered steps instead of a long paragraph. A
  term to learn appears in bold beside its meaning, inside the section that introduces
  it; a dotted term anywhere in the app opens its definition in place. Algorithm traces
  step through one operation at a time and show the algorithm's state (a queue, the
  domains) beside the drawing, marking what changed.
- Flashcards for recall. On a keyboard, arrows move, Space flips and 1/2 rate a card.
- When related material is available, the lesson groups lectures, exercises and exam
  patterns below its objectives. Select a group to choose from the full titles.
  A single destination opens directly beside the lesson or full screen on a phone.
- Practice questions with options in a stable shuffled order, an optional hint and
  feedback for every option, or a computed value the student types and checks. A
  question about a situation shows it (a graph, a drawing, a table, a formula) beside
  the question and states each fact once. In Practice and Revision, Left and Right
  change question and Enter checks your answer. Up and Down select an option.
  Text fields keep their editing keys. Focus the audio player to seek while practising.

The agent uses stored material first, so local content edits work offline. Ask for
an upstream refresh when you want new course content; an existing check is reused
within the same request. Unchanged units and reviewed material are retained. The
skill audits objective coverage, technical accuracy and distractors, and writes in
short, direct sentences that keep necessary terms and conditions.

Selected source examples may record a `script` (one line per state on the cited pages;
older plans may give only a `states` count), `phases` (their names) and `input` (the source
graph or grid behind a derived walkthrough picture, such as the map behind a search tree)
and `marks` (outcome states the source shows, `cutoff` or `discarded`, each of which the
walkthrough must mark at least once). Report and lint flag a walkthrough with fewer
steps than script lines, one missing its `subgoal` groups, and a unit that never draws
the planned input. Keep the whole process in one walkthrough; extra steps are allowed.
Summary-only sources and constructed examples need no script. Graph nodes and grid
cells use `discarded` for rejected or pruned items, distinct from cutoff and unreached
states; answer keys can check graph roles with `@discarded`. A node or cell marked
current and discarded or cut off in one step shows its outcome. A selected picture's teaching
payload includes how to read its regions, boundaries, directions and legend.

The report also raises signals to inspect where a lesson may not deliver its stated time
or a followable trace. They are heuristics, not verdicts: a walkthrough of five or more
steps with no drawn instance (a stage, table, figure, diagram or similar block) in its
section before step 1 (`trace_without_inputs`; any such block clears it, so check that it
is the trace's own instance), a lesson with fewer than 30 words of teaching prose and maths
per stated minute, not counting code or drawings (`thin_for_minutes`), more than 90 stated
minutes (`long_lesson`), and an exercise guide step without a check (`step_without_check`).
A definition shows its term and continues the section above, so a title that differs
from its term is not shown (`definition_title_unshown`); a section's title belongs on the
text block that opens it.

The course home introduces the course, resumes where you left off and lists topics
with progress. Each view ends with a Next link through cards and practice to the
next unit. Revision pools cards and questions from the topics you choose (all topics
until you choose) and can focus on cards marked Again and questions you missed. A
question you missed stays there after **Try again**; it leaves once you answer it
correctly from a fresh start. Revision reuses the original items and progress, so
changing the topic selection never clears results, and it remembers your selection
for this course. Continue reopens the last Revision view and filter. If you study
in two tabs at the same address, each card and question keeps its own latest result.
Reset progress clears these results across both tabs.

A unit's header links the Lecture, exercises and Exam
patterns that build on it. In the local preview, a citation opens the stored course
file at the cited page. Formulas and inline
notation such as `\(v_i\)` are validated at build and typeset in the browser by the
bundled KaTeX, as in Notion: TeX fonts and spacing, text-size inline vectors and
matrices, and long inline math that wraps after its relations on a phone. Screen
readers get KaTeX's MathML copy. Derivation blocks show working line by line, aligned
on the relation, and can step through it. Code and dollar signs stay literal. The app has light and dark themes and a phone layout.

Content lives in one file per item under `app/`; shared renderer modules and CSS keep the
site extensible. Source hashes identify affected units. A stale source stops a
build until the explanation is reviewed. Unchanged units retain their revision;
revised questions receive separate progress. Customized templates are preserved
and reported, so the agent must review compatibility when extending them.

```sh
tum-mcp study inspect ./pse-ws26
tum-mcp study find ./pse-ws26 "observer pattern"   # stored pages that mention every word
tum-mcp study text ./pse-ws26 --key KEY --pages 3-5 --images   # page text plus a PNG of each page
tum-mcp study build ./pse-ws26
tum-mcp study report ./pse-ws26   # review flags, the course map and what the sources leave uncovered
tum-mcp study visuals ./pse-ws26  # measure every drawn visual and draw contact sheets
```

Slide text finds and quotes a page, but it drops figures and scrambles tables and
formulas, so the agent looks at every slide or sheet page it relies on. Hosts that
display PDFs, such as Claude Code, open the page directly; for the others, such as
Codex, `study text --images` renders up to 12 pages to PNGs under `.tum-mcp/cache/`,
once per file version, without Poppler or any other system tool.

The agent records what each lecture states students should learn, and which sheet
problems are prepared, in `.tum-mcp/coverage.json`. `study report` lists outcomes
that are not yet taught, sources not yet read and problems still pending, so a request
to cover a whole course is judged against the course's own outcomes.

The Study overview shows known core gaps under **Not prepared yet**, including outcomes
that are partly prepared. Unknown source coverage and optional reading backlog stay
in the local agent report. They do not create learner-facing panels or count as prepared.
The core list updates on build after the agent reviews and updates the ledger; it does
not track the student's progress. Exercises uses the same expandable presentation for
pending sheets. Preparation queues and the full source inventory stay local;
published sites contain prepared learning content, not authoring queues.

`study visuals` opens every lesson, practice question, exercise step and Exam
visual, including exercise Solution, Compare and transfer-answer blocks, in an installed
Chrome, Edge or Chromium at desktop (1280 px) width; `--phone` adds phone (390 px) and
narrow (600 px) widths. It reports lines through nodes, labels that overlap or sit on a
line, text under 12 px, clipped text and drawings that differ from their block. Each
walkthrough is measured and photographed at its first and its last step for every run,
including grid stages and long walkthroughs reached through the jump menu. An overlap that
appears only as a search tree grows is caught. Walkthrough controls (previous, the step
position with a jump menu, next) sit in one row under the picture; only short walkthroughs
show step dots. Boards, mazes and other spatial work use a `grid` stage whose arrows and
labels never cover a cell's value. A drawing wider than the reading column is
scaled down to its 12 px text floor, then widened into the free margin beside the column;
one that still scrolls sideways at desktop width is listed under `notes`. It writes
contact sheets to `.tum-mcp/visuals/` and records the result in
`.tum-mcp/visual-check.json`. Editing an item or updating the app makes its result stale,
and `study report` lists items whose check is missing, stale or failing. Browser checks
record a digest of each contact sheet. If a sheet is missing, has changed, or has no
recorded digest, rerun `study visuals` at the affected width. Other passing widths
can be reused. Readiness and reviewer packet links check those same digests.
Interaction checks do not require screenshots.

With stock templates, a rebuild can reuse passing checks for unchanged items when the
renderer, browser and checks still match. If the build preserves custom templates, run
both visual and interaction checks on that build. A later change to that build requires
fresh checks.

Authoring and review are separate. A prepare skill first drafts and checks its work
(Phase A): it reads each source once into a digest (`.tum-mcp/digests/`, `study digests`),
writes a structured plan per item (`.tum-mcp/plans/`) that one fresh reader checks before
any writing (`review run-checker --plans`, or `review plan-record` for a subagent's
answer), writes an answer key for anything
computed (`.tum-mcp/checks/<item>.py`, compared with the content by `study verify`), lints
each item as it is written (`study lint --item`) and finishes with the build, the render
check and the interaction smoke (`study visuals --interact`). The interaction check
opens Study and Exercise learning states, measures rendered formulas, and fails the
readiness receipt for any clipped formula or formula with its own scrollbar. An outer
table may scroll as a unit when its formulas remain reachable. Use `--phone` to
check phone and narrow layouts as well. It then asks before the review loop.

Ask `review-course` to run the review loop (Phase B, `tum-mcp review`). Each round writes
bounded packets per kind of item (study unit, exercise, exam pattern, cheatsheet, mock
question, lecture entry, course): the checks with a pass and a fail example each
(`review checklist --profile P`), the items' block ids, the report flags, the answer
keys' results and the cited sources' digests. Each item's passages are listed in the
packet, as in 0.29.1, and written once to its `passage_file`,
`.tum-mcp/review/passages/ITEM-HASH.txt`, named by its item and content so a later round never
rewrites it, one per line (path, a tab, then the text, each escaped as in a
JSON string), so a checker with only file reading and search can page and grep them.
An oversized item is split at
30 requested checks, visual scores, fixes and rulings per batch, and at 10 to 30 for an
item longer than one packet's text. Every batch points at the item's one passage file
and keeps its outline, sources and captures, with the same content fingerprint.
All batches must be recorded before the item has current scores or passes the gate.
Fresh checkers, sessions that did
not write the content, answer with a verdict per check and quoted findings; `review
record` refuses answers for changed content or unquoted passages. In a Codex session,
`review record` and `review plan-record` refuse `--provenance fresh`: Codex spawned agents
replay the author's conversation, so fresh verdicts there come from `review run-checker`.
The maker fixes by
check (`review fix` is refused while the quoted passage is unchanged and takes several
`--finding`), rejects a wrong finding with its reason or keeps a score-2 finding the content
cannot fix. `review findings` lists the open findings, one line each, grouped by block. A
defect is filed once, under the check that owns it, with the other checks it fails linked
to it. Reworded retries with the same owner, location and quote keep the existing
open or fixed finding. Finish all original findings and draft repairs before `review verify`:
fresh checkers confirm or reopen each fix and judge again every check the repairs made
stale, so the round can close with current verdicts. A verify pass judges the changed
blocks and how they fit their surroundings; a defect an edit causes elsewhere opens a
finding like any other. After that pass, repair only findings
it opened, then run `review verify` again. This second pass asks everything stale only
for items changed since the first pass, including checks, visuals, fixed findings and
rulings. Each round permits at most two verify passes. Repairs after the second remain
unverified until the student asks for another round.
Close-round names every fixed but unverified finding and every stale or incomplete item;
stale verdicts never count as current scores. Checkers get the cited
slide pages as images, the lesson's heading outline and the terms earlier lessons define. A verdict holds
until the blocks it covered change, so a later loop asks only about new and changed
items. `review close-round` computes the gate and writes `.tum-mcp/loop/scorecard.md`;
the gate passes an item when correctness and coverage score 3, every teaching check
passes and the other dimensions are at least 2 with a kept reason. An open invariant flag
(a disagreeing answer key, arithmetic, typed mathematics, a static trace, an unworked
result, text-only question, a cited page past the source's end, a paper students cannot practise) holds its
dimension below 3. The loop stops when the gate passes or its round budget is spent, and
`review status` always names the next action. Each drawn visual is judged from the
contact sheets for fidelity, form, layout, legibility, focus and convention, calibrated
against a gallery of rated examples (`study visuals --gallery`). Scores and findings
stay in `.tum-mcp/`; the app never shows them.

A repair can split an overloaded item while retaining its original key for one part.
After the complete repaired batch passes its draft checks, `review repair-scope` includes
the added items in the same round and records why. It preserves source coverage and
the approved budget. Added items await independent review; their scores are never copied
from the original item. The final report distinguishes the repair from its verification.
A Lecture repair may also drop an entry, such as a highlight that repeats a slide, while
the lecture stays in review; its selection review checks the new omission.

Checkers rule on advisory flags rather than silently ignoring them. A ruling that
opens a finding must name the relevant check; an unrelated finding cannot clear it.
Missing question context is not advisory: authored questions pair their text with
useful code, a diagram, formula, table or plot, and a checker cannot waive that gate.
Teaching checks assess every concept, including additions made after planning, and
objective checks require source evidence rather than promoting illustrative asides.
Checkers read changed blocks against their cited pages and the reference selection.
A demand for another worked example names the decision existing runs cannot show;
otherwise it is not a defect. Walkthroughs start each reason with a step-specific clause
and name a board's coordinate convention
once before using it in a calculation.
Graph walkthroughs distinguish `cutoff` nodes generated at a depth limit from
expanded nodes, and include them in the reached tree. Graph and grid legends explain
every drawn state, including unmarked, shaded and not-yet-reached states when present.
Keep one continuous process in one walkthrough with phases grouped by `subgoal`.
Consecutive walkthroughs that repeat a stage need a ruling: a split process must be
joined, while different inputs or decisions can justify separate blocks.
Review packets retain each planned example beside its actual teaching block.
The checker compares inputs, representation, decisive working and tests, and the endpoint
or comparison against the source and rendering. A concept mention or different example
does not satisfy that selection. Changing a teaching plan invalidates its earlier review.
State labels distinguish running values from final results, and Pitfall is reserved for
a wrong move. Values needed for comparisons across steps remain on the drawing.
The headless checker gets up to two targeted repairs of missing or invalid entries.
If entries still fail, it saves the valid answers, keeps the packet pending and reports
the remaining problems with a failing exit status. Uncertain verdicts require a
`missing` field naming the specific artifact or source page that cannot be opened and
why. A sampled check whose likeliest failures pass is a pass; incomplete inspection is
not unavailable evidence.

Workspace profiles keep the shared dimensions but tailor their evidence: exercise
reviews preserve released statements and assess each part's guide and answer rather
than requiring a second lesson. Exam checks distinguish cheatsheets, patterns and papers;
Lecture checks recording fidelity and added explanation without requiring quizzes.
Exam patterns and the cheatsheet have item scores (the cheatsheet in one pass against the
sources' exam requirements). Every current classified past question appears in its
pattern packet, with statement, solution and guide; changing one reopens the affected
checks. Forecast questions, Lecture selection
and Lecture entries have their own checks; the course pass checks their organization.

## Course languages

Each workspace (Study, Exercises, Exam, Lecture) has its own language. When the course
is taught in a language other than the one you write in, the agent asks once, before
it first prepares a workspace, which of the two to use, and records the answer in
`.tum-mcp/course.md`. Audio and video notes use the language of the workspace they come
from.

The agent lists key terms once in `app/terms.json`, in both languages, plus short
explanations of difficult words (`study schema terms`). The build marks each term's
first use in every unit, exercise, Exam page and lecture: a dotted term whose bubble
shows the other language ("German · Kettenregel" in an English lesson, "English · chain
rule" in a German one) and any explanation. Code, method, class and variable names are
never translated. `study report` flags a listed term that no text uses.

## Preview the app

From the course project folder, launch the prepared app with:

```sh
tum-mcp study
```

The launcher opens the default browser and remembers a port for each course folder,
starting at `8765`. Running the command again for the same course reopens its
running preview. Keep the original terminal open and press Ctrl+C there to stop it.
In WSL, the command opens the Windows browser through Windows interop. If automatic
opening is unavailable, open the printed URL.

When the course's usual port is busy, the launcher prints a temporary URL. The
browser stores progress separately at each address, so use the course's usual
URL to see your usual progress. If you previously used a shared port for several
courses, use `tum-mcp study --port 8765` once that port is free to view progress
saved there.

Use `tum-mcp study --port PORT` to require a specific port or `--port 0` to use
any free port. For an unattended preview, use
`tum-mcp study serve ./pse-ws26 --port 0`. It prints the URL without opening a browser.

The preview binds `127.0.0.1`, serves `app/` and has two bounded same-origin
endpoints: one saves comments, the other runs Ask agent (below). It makes no campus
requests.
No course credentials are copied into the website. Browser storage holds progress
locally. Nothing is published by these commands.

## Passage comments

Select text in Content, Flashcards, Practice, Exercises or Lecture, then click
**Comment** to record what is unclear. You can also use Ctrl/Command+Alt+M after
selecting text. The local preview saves notes in `.tum-mcp/comments.json`, separately
from learning progress. Click a numbered marker or highlighted text to open its notes
beside the quote. Notes can be edited, resolved or reopened; changed passages retain
their original quotes, and Revision notes keep their original topic and item.

Tell your agent: **“Address the open comments in this study project.”** The skill
reads the notes, checks the cited material, improves the affected explanation and
verifies the result before recording a resolution. Notes and status changes sync
automatically while the preview is open. Your draft is kept if a note changes
elsewhere; choose Use latest or Keep mine before saving. Reload after the agent
rebuilds the teaching content.

## Ask agent

Click the sparkle button in the top corner, beside the contents button, or press
Ctrl/Command+Alt+K. Ask opens beside the page or fills a narrow screen. It works
in the local preview on the computer running Study, including on touchscreens.
Published courses omit Ask. Choose an account to use.

- **Claude:** sign in with your Claude subscription, or paste an Anthropic API key.
  Needs Claude Code (`npm install -g @anthropic-ai/claude-code`).
- **ChatGPT:** sign in with your ChatGPT subscription, or paste an OpenAI API key.
  Needs Codex (`npm install -g @openai/codex`).
- **Cursor:** sign in with your Cursor plan, or paste a Cursor API key. Needs the Cursor
  CLI (`curl https://cursor.com/install -fsS | bash`). Its model menu starts on Auto.
- **Antigravity** uses your Google account through the
  [Antigravity CLI](https://antigravity.google/cli). Install it so `agy acp --help`
  works in the terminal where you start Study. Choose **Add account** and sign in
  with Antigravity. Google may reuse your CLI sign-in or open a browser. **Disconnect**
  stops Study from using the account and leaves the CLI signed in. The model and
  thinking choices come from the CLI. This agent works with your selected context
  and a temporary copy of the course's authored JSON files. It can revise existing
  items, but cannot run terminal commands to fetch source pages.

To dictate a question in English, click the microphone beside Send. The first time,
choose **Set up dictation** for a one-time download of about 540 MB and allow microphone
access when your browser asks. The same setup works across your local courses.
Recording starts when the timer appears. The microphone turns into a red stop
button. Click it to put the words in your draft, or press Escape to discard them.
You can dictate while the agent replies. The separate **Stop agent** button ends
the reply and leaves the microphone running. Recording stops after five minutes.
Review the text before you send it, especially names and numbers.

Speech recognition runs on your computer. Study keeps the audio in memory and sends
only the message you choose to send, with the context shown in Ask. Dictation pauses
course playback and keeps your original place attached to the question.
If your message still includes dictated words, Ask tells the agent to check likely
mishearings against the course context and ask when the difference matters.
This guidance applies to that message only. Your chat keeps the wording you sent.

You can connect several accounts at once. The round account button at the top of the
panel lists them. Choose one to switch, or remove one with the button beside it.
**Add account** connects another; once its sign-in finishes, the panel returns to the
chat with the new account in use. Chats belong to the course, not to an account, so
any account can continue one with its earlier messages. The model menu follows Claude
Code and Codex: it lists the current model of each family, so new models appear on
their own. Sign-in opens the provider's own login page; tum-mcp never sees subscription
tokens. The agents run from their own homes under the tum-mcp data folder, so your
personal Claude Code and Codex settings are untouched. A pasted Anthropic key is
stored encrypted with your other tum-mcp credentials; a pasted OpenAI key is stored
by Codex.

The card above the message box follows the section in view. Click or tap an entry,
question or graph node to keep it attached while you scroll. Select words to quote
them exactly. You can do either before opening Ask. Choose the pin (**Follow page**)
to go back to the current page.

Typing or dictating holds the context for that draft, even if you close Ask. If you
choose something else, **Use** switches the draft to it. The × removes the attachment
for this message. **Add context** brings it back. If the material changed while you
were writing, select it again or remove the attachment and send your draft.

For audio playing over a lesson, use **Ask about this audio** on the floating player
to ask about the current moment without leaving the lesson. Play, pause, skip and
seek also select the recording. Click a passage to return to reading while playback
continues. For an Audio Note or Video Note, the card shows the time and chapter,
such as "Paused 4:12 · Bayes' rule". The agent gets the
track, the timestamp and chapter, what was said just before that point, what the video
shows up to that point, and the Study passage, exercise answer or Exam item behind it.
It can then answer about the exact moment and cite times as `[mm:ss]`. Selecting a
sentence in Read-Along asks about that sentence. Paused media from another page does
not replace the section you are reading until you use its player again. Follow-up
messages send only what changed since the last one. The agent also gets where the
passage lives in the course, its sources and the course items that build on it. Two
menus under the message box choose the model and the reasoning effort. While the agent
works, a log above its answer shows its thinking, the notes it writes and each step; it
folds to one line when the answer arrives, and is kept with the chat in short form.
Answers show tables, lists, code and math. Ask a question, or say what to improve: "this is
explained badly" or "add an example". The agent edits a working copy. The preview
checks the changed items, verifies the original files still match, then applies the
changes and builds the app. If another editor changed the same file, the preview
keeps that version and reports the location of the agent's recovery copy.

For a local recording, select a Read along sentence or pause on a video cue before
typing. Ask can propose changing one spoken line, a sentence's pace or pause, a video
beat's pause, or a keyed label or number on screen. Check the time and both values,
then choose **Apply edit**. Rendering runs locally and can take several minutes.
The original stays playable. Reopen the chat to see progress or cancel before
installation. **Replay change** switches to the verified version. Undo and Redo
restore the matching source and recording together.

This requires current structured sources, the original voice, local media tools
and a clean listening check. Video also requires a fresh frame review under the
selected ChatGPT, OpenAI key or Claude subscription profile. Other video profiles,
imported recordings, new drawings and changes across multiple items need separate
authoring. A stale lesson or failed check stops the edit. The preview keeps private
revision copies under `.tum-mcp/agent/media/` and never updates a hosted site.

**Undo** restores the previous version and **Redo** puts the edit back while the
affected files still match. If a rebuild is interrupted, reopen the chat and retry
the same action. Other lessons remain editable throughout the turn.

While the agent works, one line shows its current step; afterwards the steps
fold above the answer. Edited items count as unreviewed until the next
review round. Chats stay in `.tum-mcp/agent/`, the newest 50 per course, listed under
the clock icon. Ask agent works only in the local preview, never on a published
site.

## Prepare weekly exercises

Ask `prepare-exercises` to prepare released weekly sheets in the same app. Study
and Exercises can be prepared in either order. When both exist, the workspace selector
at the bottom of the outline switches between them and remembers your place; on phones
it sits inside the open outline. The exercise list groups exercises by sheet and shows
each sheet's summary and due date when the sources provide them; an exercise shows its
deadline under its label until it passes.

Each sub-question keeps its statement, supporting blocks, Guide and Solution together.
Shared givens come first. Work on paper, open that question's Solution directly (as a
table, graph, formula or code), or use its guide for one step at a time with optional
hints. Solutions open independently and reveal only their own question's answer.
Corrections appear beside the result they change. Older exercises can show shared
explanations inside the last Solution.
Multiple-choice steps are checked; for every other step you work on paper and press
**Compare**, the one place that shows the answer, its reasoning and a hint for the
likeliest mistake. The Recall row under the statement opens, next to the exercise on
desktop or as a full-page view on mobile, the Study passages it uses, the cheatsheet
entries it practises and up to two exam patterns of those entries. Closing it returns to
the same step and scroll position. The agent links every exercise, cheatsheet entry,
lecture note and Study unit to each workspace that exists, or records why none fits
(`study links`); a new lecture reopens those decisions, and readiness waits for them.
A link added to an older item does not reopen its review. A sheet whose problems are not all prepared
says which ones are still missing. A programming exercise opens as an editor workspace, as
in the Artemis online editor: its files, the code and the task side by side. The Files and Task
buttons fold and open their panels, and the dividers resize them. The task can grow until
the editor is 360 pixels wide, and dragging it far enough to the right folds it. Where the file tree does
not fit beside the task, opening one folds the other. The app remembers the layout per
course; on a phone a Files | Code | Task switch shows one at a time. A writing step opens
its file at the lines to change, and Compare shows the solved lines with notes that
explain them: choosing a note highlights its lines. Each editable file switches between Yours and Solution, where the lines the
task changed are marked. In Solution, a dot marks each explained section: choosing it opens
the note under the section, with a link to the step that writes it. Code is never run, and nothing is graded by keywords.

The files come from Artemis when you have started the exercise there: the agent reads them
as Artemis copied them from the template, never your later work, and never starts, pushes
or builds anything (`artemis_get_repository`, then `tum-mcp study repository`). Build
scripts, IDE settings and hidden files stay out, and `study lint` flags any file that no
longer matches the template. Without a repository, for example for a question in a PDF
exam, the agent rebuilds the files from the statement and the workspace says "Built from
the problem statement".
Finishing the last step marks the exercise completed in the outline; you can also
right-click any entry to mark it. A Next link leads to the following exercise. Large
programming exercises can come with small distilled practice exercises that train one
idea each and link back to the original.

Choices, code drafts, hints and completion marks stay in this browser. Each exercise
keeps its own project drafts. If an older draft could belong to several exercises,
use **Load old draft** in the intended exercise. If the editor warns that a draft
could not be saved, copy your code before closing or reloading the page.

Changing a checked choice clears its verdict. If two tabs change the same step,
reopen the step and expand **Another saved response** to choose which answer to keep.
Semantic changes start fresh progress for that exercise and clear its automatic
completion. The older browser records remain available. A source-only refresh
preserves progress. Reset clears responses and automatic completions in that
workspace. Manual marks and older marks whose origin is unknown stay in place.
Exercise passage comments stay private and are excluded from hosted exports.

## Prepare for exams

Ask `prepare-exams` to build the **Exam** workspace from the course's past exams,
exercises and materials. Past exams come from `materials/exams` (Moodle) or files you hold yourself:

```bash
tum-mcp study import ./pse-ws26 --file "Klausur WS23.pdf" --kind exam --title "Endterm WS23/24"
tum-mcp study duplicates ./pse-ws26 --near   # identical and likely duplicate copies
tum-mcp study exam-report ./pse-ws26         # what the agent reads before authoring
```

Imported files stay private and survive campus syncs. Copies of the same exam from
different places count once. A Jupyter notebook or a code file imports as numbered text
that is never run; a notebook's saved outputs are marked as unverified.

- **Cheatsheet**: a semester map of the exam-relevant ideas and one-line entries
  grouped by topic and section: facts, rules, comparisons, code and frameworks as well as
  formulas and methods. Open an entry for compact recall detail: the rule, conditions,
  decision or common mistake, followed by links to the exact prepared Study passage
  and related practice. Entries can also name prepared Exercises using
  `exercises: [{"set": "sheet-key", "exercise": "question-key"}]`; builds reject missing
  targets. A method can reuse a pattern's workflow. A complete one-line fact has nothing
  to open. Click a map node to read the same entry under the map and expand it; a long
  entry ends with Collapse. Lesson, Exercise and Practise open beside the sheet or
  full screen on a phone. Back retraces references and Close returns to the entry. The map can be dragged, zoomed and opened full screen, where
  the entry sits beside it.
- **Exam patterns**: recurring question types with recognition cues, a solving workflow
  whose steps open to the exact formula, rule or code they apply (click a variable for
  its meaning), marking points, a worked practice that applies each workflow step,
  and drills with help initially hidden. Open Guide for staged prompts, optional hints
  and explained answers, or Solution for the complete answer. Previously prepared
  drills without guides remain readable; fresh preparation requires a guide.
- The **Recall** row under a past or mock question opens linked cheatsheet entries,
  exam methods and lesson passages. Solution stays separate and closed.
- **Practice exams**: work through real past papers question by question with
  guidance, or read a whole paper and open each question's solution to check yourself;
  forecast practice exams follow the real exam's length and weighting with new
  variants and untested topics.

Fresh past-paper preparation requires task-specific guides. Older questions without
guides remain accessible with their solutions and an explicit missing-guidance note;
the app does not invent a generic Guide for them.

Right-click any entry in the sidebar, in any workspace, to mark it as completed.

Statistics such as "seen in 4 of 6 exams" are history, never a prediction.
Prepared Exam content is included in public course-app publication; its original
documents and private source metadata stay local.

## Publish a study website

Say "publish the study app". The `publish-course` agent handles validation, the
build, public export, GitHub setup, incremental uploads and deployment
verification, then returns the website link. You do not need to run commands or
choose workspace flags. If GitHub needs authentication, the agent starts sign-in
and you complete account authorization.

The website is public. The repository defaults to private. If the account cannot
serve Pages from a private repository, publication stops. To also make a new
personal repository and its history public, use `--allow-public-repository` with
`--public-site`. Earlier versions of the site will be visible.

The full site includes prepared Study, Exercises, Exam and Lecture content,
statements, hints, solutions, required images and installed video and audio notes.
Review the content for its intended audience. Saved version 2 settings exclude
media until you adopt the current scope with `--public-site`.

Names use `study-<course>-<semester>` in lowercase with hyphens. A collision gets
a stable course suffix; an existing repository is never made public. Settings in
`.tum-mcp/github.json` bind updates to that course, semester and repository. A
failed setup retries the same saved repository rather than creating duplicates.

Older selective publication settings do not silently expand on an automatic
build. Ask to publish the complete app once to adopt the new contract, retaining
the same repository, URL and automatic-upload preference. A site published before
video and audio notes could be published keeps them local until you ask to publish
them.

The export removes local-document citations and their source metadata. Canonical
external Lecture recording links remain: notes open their cited times, and
highlight ranges and thumbnails open the original recording. The recording
service may still require the visitor's campus login. Internal Recall panels,
definitions and links between workspaces remain available.

Only the generated renderer, sanitized learning data, required images and
installed media are uploaded. Media means each installed video's track, captions,
poster and transcript, and each installed audio track with its script and the
playlist download; a track voiced by ElevenLabs carries "(elevenlabs.io)" in its
title, as that service's free plan requires. Downloaded originals, raw lecture
evidence, credentials, AGENTS.md, course inventory, link packets, authoring plans,
passage comments, personal progress, media drafts, storyboards, scene code, media
build files and arbitrary files stay local. Sites are limited to 900 MiB and media
files to 40 MiB each. When one playlist ZIP would exceed that limit, the hosted
player offers numbered downloads in playlist order. Each track must fit in one
volume. A large first upload continues over several short publish
calls, and the site changes only once every file has arrived. Git itself is
not required: the publisher uses authenticated GitHub API calls through the host's
`gh` CLI. Publication settings contain no credentials.

After setup, successful `tum-mcp study build PROJECT` commands update that same
repository automatically once the review gate covers every item; a draft that is
still under review stays local (`held`) until then, and asking to publish anyway
runs `study publish sync`. Unchanged verified exports require no network calls
or commits. The study skills finish related edits in one build. Remote edits
are preserved for review; the publisher never force-pushes.

Ask the agent to update, pause or resume the published app as needed. Internally,
it uses `study publish status` once, `study publish --public-site` for first
publication or full-app adoption, and `study publish sync` for updates/recovery.
These are agent tools, not a checklist for the student. The existing pause/resume
controls and `study build --local-only` remain available.

Uploads are verified against the Pages build and GitHub checks for the exact
commit. Pending deployment exits with code 2 and is resumable; the agent keeps
verifying instead of asking you to retry a command. A successful
repository update alone is not a deployed site. Authentication, plan or network
failures preserve the local build. Polling has a budget of at most 60 seconds,
in addition to bounded API requests.
The `tum-mcp study` launcher prints local, hosted and repository URLs, plus pending
or paused status. Study progress remains per browser; passage comments and Ask agent
require the local preview and are disabled in the hosted export. Device synchronization
and offline support are not included.

## Create and maintain audio notes

Install the optional workflow with `tum-mcp install audio-notes`.
Use `prepare-study`, `prepare-exercises` or `prepare-exams` to author the course, then ask `audio-notes` to
convert that prepared content into spoken tracks. For example:

```text
Create audio notes from this prepared study website, one file per category.
Keep course outputs under audio/; prefer free ElevenLabs with local Kokoro fallback.
```

Audio Notes supports four listening goals (`rules: 2`).

- **Pre-learning (`mode: "preview"`)** is the default for new lessons and exercises.
  Before reading, hear the idea behind each objective and what to notice in the text.
  Before attempting an exercise, hear what each part asks, how to get started and
  what to watch out for. The brief withholds guide steps, solved code and answers.
  With the default Kokoro settings, speech ranges from `0.80x` for a difficult
  step to `0.86x` for framing. A voice profile with an explicit speed overrides
  the `0.82x` base. Check the speaking rate as well as the pauses.
  Request a full lesson or a worked walkthrough for the complete solution.
  In the course player, a preview can lead straight into another preview.
  Playback stops before a full track so you can try the sheet first. Select
  Next track when you want to continue. External playlist players control
  their own autoplay.
  Existing plans retain their modes. For new unplanned sources, `brief`, `outline`
  and compact drafts without a mode infer preview for units or exercises.
  Specify `study` or `walkthrough` explicitly when importing older unplanned drafts.

- **Study Lessons (`mode: "study"`):** Teach prepared `app/study/` units from scratch for a
  walking listener with no screen—using a **Zoom-Lens Macro-to-Micro Opening** (a brisk 25–35 s
  real-world question naming the topic plus a 2–3 pillar plain-English big-picture map with zero
  formulas or Big-O, never a dry syllabus list or an unanchored cold story drop-in), then
  zooming into one vivid concrete story, concrete tiny numbers before every rule, plain-English
  meaning before technical names, role-based spoken math (never spelling visual subscripts aloud),
  1-sentence zoom-out bridges across chapters, smart adaptive prosodic pacing (moving briskly near
  `0.99x` with `0.24 s` gaps on framing and story, steadily near `0.91x` / `0.36 s` on
  explanations, and measured near `0.84x` / `0.54 s` on complex math and derivations; `1.8 s`
  chapter breaks; `1.2–1.8 s` digestion pauses only after completed ideas), and 1–2 gentle
  hands-free predict-then-hear checks (`2.5–3.0 s` pause followed immediately by the spoken answer
  in the same chapter) without spoiling Study practice questions. Heavy units split cleanly into a
  plan-owned multi-part series (`part: 1..N`).
- **Quick Revision (`mode: "revision"`)** refreshes a student who has already
  studied. Group prepared `app/exam/` concepts and patterns by the decision a
  question requires. Connect a recognizable cue to the rule, a worked case
  and a common mistake. Slow down for the condition that changes the answer.
  End with a short reminder, without a timed quiz. Keep the scope clear when
  covering only selected topics. Explicit **Study-unit Revision** uses one
  `app/study/` unit, including its objectives, definitions, formulas, callouts
  and required comparisons. Keep it separate from Exam material.
- **Exercise Walkthroughs (`mode: "walkthrough"`):** Talk smoothly through a prepared
  `app/exercises/` solution step by step (adaptive prosody around base `0.92x`, `0.24–0.50 s`
  tier gaps, `1.6 s` chapter breaks)—givens, what each part asks, why the method fits,
  intermediate states, and every verified answer in order.

All tracks use the language of the workspace they adapt and keep its assumptions, signs and
limitations. Audio Notes does not independently research the course or invent new syllabus
claims, and an audio-only request does not refresh campus sources or rebuild the website.

Before synthesis, Audio Notes runs `check` and a two-pass teaching review (a **struggling-student
minute-by-minute ear test** on spoken prose and gap/pause timings only, plus a source-key fidelity
check). Teaching reviews are bound to the script and narration-guidance fingerprints; pause-only
edits reuse existing TTS chunks while invalidating assembly and listening evidence. Audio supports
uninterrupted hands-free listening: no screen, spoken response or mandatory interaction. Exact
Study dependencies are disclosed where a visual construction cannot be taught through sound alone.
These checks do not replace human listening.

Use `tum-mcp audio-notes schema --example lesson-preview` or
`tum-mcp audio-notes schema --example exercise-preview` to see a complete compact
draft. Copy the identifiers and hashes from your own brief. An exercise brief
keeps the problem's givens, including table rows, and omits marked hints in
statement prose. A hint-only block can leave a gap in the statement numbers.

Under `tum-mcp audio-notes`, `sources [--unit | --topic]` lists `preview_required`
for lessons and exercises alongside their full requirements. Study units
also list `revision_required` and omit practice questions.
`plan` records playback order, voices, Study series and decision families in
`audio/plan.json`. The `brief` command supplies coverage aliases and, for full
tracks, planning aids for procedures, equations and code. The `compile` command expands
a compact alias + inline-pause draft into `audio/categories/STEM.json` bound to the current source
hash and validates it (and `outline` produces a section-grouped `rules: 2` draft when editing
directly). The agent registers all stems of a request or series together with `study task start
PROJECT --media audio/STEM ...`, finished only once the complete series is published and listened.
`check` validates a category script (mode/source match, plan/series alignment, fresh semantic
hashes and fingerprints, coverage, deferred Study objectives, pause bounds, unspeakable symbols,
raw code operators and `Write:` placeholders, plus warnings for symbol soup, bare `"order 1/t"`
phrasing, distracting pauses after intro signposts, speech entries over 28 words, spoken case
homophones, print-only font cues, leaked authoring prose, possible practice-question spoilers and
dense procedural stretches). Previews orient the listener to every required part
without deferrals. For modes that allow deferral, record what belongs on the
page and why in `left_to_page`.
`synthesize` runs local Kokoro across one or more stems in a single amortized CPU session with
a course-local text-keyed chunk cache (`.build/.chunk-cache/`), `narration` lists one file per
sentence for other providers, and `publish` applies mode-aware single-gap pause scheduling,
assembles one AAC M4A with chapters at -16 LUFS in the shared media runtime, validates it, and
installs tracks, scripts, chapters, `.build` evidence (including `teaching-review.md` copied from
`candidate-review.md` and `timeline.json`), manifest, plan and playlist via staged same-filesystem
renames with rollback on failure.
`listen` then transcribes one or more published tracks (sharing one Whisper session when
batched) with the local speech recognizer (`tum-mcp lecture runtime install`), verifies
`timeline.json` against the receipt, lines every sentence up with the script and its planned
timing, re-listens to doubtful sentences in isolation without duplicating neighbors, and flags
unclear or missing words, dropped numbers and negations, ordered meaning-bearing spans (`only if`,
`if and only if`, `at least`/`at most`, `before`/`after`, conditional direction across clauses,
quantifiers, raw vs. adjusted clocks), collapsed planned pauses (`>= 0.5 s` and terminal,
measured directly from decoded PCM silence), unplanned silences, and both articulation and
elapsed pace. It checks what was said and when, not how natural the voice sounds.

All course-specific audio files stay inside the project's `audio/` directory:

```text
audio/
  categories/01_category.json  Category script: sources, chapters and sentences
  scripts/01_category.txt    Published narration text, matching the track name
  tracks/01_category.m4a     One final AAC M4A per category
  chapters/01_category.json  Section titles and measured timestamps
  manifest.json             Last verified published coverage and fingerprints
  plan.json                 Current categories and missing/changed/pending work
  voice.json                Actual provider, voice and settings; no credentials
  playlist.m3u              Tracks in the intended study order
  README.md                 Playback, durations and update details
  SOURCES.md                Prepared content and original source locators
  COVERAGE.md               Source concepts mapped to narration and audio
  .build/                   Candidates, resumable chunks, downloads and QA
  archive/                  Recoverable superseded versions
```

Published tracks appear in the local app (`tum-mcp study`) in an **Audio** workspace:
**Lessons**, **Exam** and **Exercises** playlists (ordered from one unified
`plan.category_order` projection; switcher tabs and sidebar folders hide automatically when
only one playlist exists) with Play / Continue controls, series part navigation (`Part 1..N`),
a pinned desktop bottom transport bar and mobile thumb-zone Now Playing view with Prev/Next
track, chapter-segmented scrub bar with hover chapter previews, ascending playback speed
(`0.75×`–`2×`), split chapters (each with a Recall link to its Lesson passage, exercise,
cheatsheet entry or pattern) beside a read-along transcript that follows the voice and plays
from any sentence you tap, optional Key ideas glossary, and a floating mini player that keeps
playing while you move to Lessons, Exercises, Lectures or Exam. Each track resumes where you
stopped. **Download playlist** saves a ZIP of
every track (chapters included), an M3U playlist and a short README for any phone or
podcast player; each track also downloads on its own. A published study site plays
the same installed tracks (see publishing above).

Names remain stable across updates, using prefixes and slugs such as
`01_security-foundations`. New content within a category updates that complete
track; a new category receives a new track. Existing audio is compared with
semantic content and file hashes, so unchanged speech can be reused. Scripts alone
do not count as completed audio coverage. Manual edits are preserved and reconciled.

The skill prefers free ElevenLabs when custom-text generation and downloading work.
Its anonymous website and authenticated API have different access requirements.
If free usage runs out or that route is unavailable, local Kokoro is the automatic
fallback unless the user explicitly restricts the provider. Affected categories
are regenerated with one Kokoro profile; completed categories remain intact.
Each category keeps its actual profile on later updates, and mixed providers across
categories are disclosed. Usage limits are respected; no paid usage or quota
workarounds are implied. Only reviewed narration goes to a cloud speech provider.

Kokoro weights, voices and pronunciation assets are cached once per execution
host/user, outside the course, with a reusable isolated runtime. The skill specifies
Windows, macOS and Linux locations, version/hash verification and safe cache reuse.
Course manifests record portable dependency identities rather than requiring a
previous machine's model paths. Setup is lazy, only when local synthesis is needed.
Actual OS/architecture, runtime and course-language compatibility are checked before
generation; unsupported or restricted hosts retain pending work with an explanation.

Candidates are validated before replacing usable tracks. Incomplete generations
remain pending with reusable work under `.build/`. Ask **“Complete the audio notes
for the updated study website”** to reconcile added, changed, removed or moved
material with the previous verified coverage. This is an agent skill, not a new
`tum-mcp study` CLI subcommand or a built-in speech service.

## Create and maintain video notes

Install the optional workflow with `tum-mcp install video-notes`. After
`prepare-study` has authored the course, ask for explainer videos, for example:

```text
Plan explainer videos for the topics in this study website that benefit from animation,
then make the BFS one first.
```

The agent proposes which topics get a video and records a reason for each topic it
leaves text-first. A concept video develops one central question. For example,
it might trace a changing value or show which phrase supports an interpretation.
A long lesson becomes a short series (`"parts": N` in the selection). The Study
page lists the playable parts in order. The video teaches or recalls unfamiliar
ideas before relying on them. **Key ideas** beneath the player lists their
meanings and links to the lessons that define them.

Each video gives the viewer at least one chance to work out a step. The givens
stay visible during a short "Pause and try it" hold. The next beat shows how
to decide. Additional practice questions are optional. Storyboard
checks require `overview`, substantive beats with a `point`, and a final `recap`.
Videos use the prepared content. Report a missing example to `prepare-study`.

For an explicitly requested Exercise walkthrough, prepare and check the problem
with `prepare-exercises`, then use `video-notes exercise PROJECT SET/KEY` to bind
the exact problem. Cover all parts, justify the method, show transformations and
their meaning, and independently verify the result. The storyboard must establish
the shared problem and include setup, strategy, work, verification and an answer
for each part, with a distinct final-answer emphasis and a complete summary for
multi-part problems. Concise removes detours,
not instruction: a longer clear solution beats a short opaque one.

An Exam pattern video teaches the method a student reuses on every question of its
kind; `video-notes pattern PROJECT KEY` binds the pattern. It says when the pattern
applies, shows each workflow step with the formula, rule or code it applies and each
case of a decision step, works an example through every step, shows each pitfall as
wrong then right working, and ends with the steps in order. Drill items are never
shown. The video plays on the pattern's Exam page.

A video request registers each planned video with `tum-mcp study task start PROJECT
--media video/STEM`; the task finishes once the video is published and current, and each
stage command names the next one, so the agent carries the video through to publication.

Behind the skill, `tum-mcp video-notes` does the checkable work. `outline` writes a
draft storyboard with one chapter per source section, one mechanism beat for each
section that holds a derivation, with that section's other parts already located in
`left_to_page`, and a beat per block elsewhere. The author either moves a part on the
page into a beat, names the part of the unit's series that teaches it, or keeps it on the
page with a reason that fits the part (`repeat:` or `proof:` for a derivation, `table:` for a
table, `reference:` for code or a formula to look up, `list:` for a text list). It
also seeds a `symbols` table from the source's symbol meanings and suggests
`concepts` from definitions, vocabulary and notation. Check the cited earlier
lesson before treating a term as recalled. Teach it as new if the earlier
lesson only mentions it. Drop unused suggestions.
The checks refuse text still marked `Write:`, survey pacing
(a new formula faster than one per 10 s in a chapter, a derivation under 7 s per worked
line, an exercise part that spends less than half its time on working, the same intent
sentence in more than two beats), formulas without declared symbols, one spelling with
two meanings in a chapter, a course or mathematical term said but not declared, a concept
said before the beat that teaches or recalls it, a new concept given one sentence or
sharing its beat with another, more than three concepts made known in one beat, and a part left to the page that no part of the series
teaches. When a single step selects a word or phrase from a passage, testing
an alternative in the same step can count toward working time, up to the time
spent explaining it. Calculations need their own working time.
Videos published or timed before these rules have no `rules` field; they keep the
earlier checks, pace and 40 pt formulas so they rebuild unchanged. A new storyboard without
the field is refused. `schema --example` prints each
beat kind with its rule. The tool rejects storyboards whose sources changed. It
measures one narration file per sentence and renders the scenes with a pinned Manim
and Typst runtime (no LaTeX needed). It enforces that animations fit their narration
frame by frame; sentence cues align reveals to measured speech. It reports
overlapping or off-screen text. Labels can wrap at a measured scene width without
shrinking; crowded scenes need recomposition rather than smaller type.
Each run produces entry/middle/exit contact sheets
for review, and the final video is checked for codec,
sync, loudness, captions and chapters before publication. A render fails when a
teaching chapter only shows text labels or clears the screen at every step, and
storyboards reject arithmetic typed as plain labels; tables use the `self.grid`
helper. The renderer colours every declared symbol; `self.name` writes a symbol's
meaning beside it, `self.legend` keeps a list on screen and `self.board` keeps worked
lines while the next one is added. The render traces the screen after every animation
and times it against the sentences. Mathematical work needs a cue per spoken step.
The final prediction question may hold still, and a comparison with math confined
to a grid can share one cue. Checks also flag a symbol on screen and not named by
the end of the sentence that shows it, an item is not on screen by the end of the sentence
that says it, a worked line is not a board step, a new formula is not pointed at, a line
is replaced instead of carried, content fills under 30 % of the frame, a new formula is
below 56 pt, or formula narration runs outside 125 to 165 words a minute (about 145 is the
chosen pace). A layout waiver excuses layout only. The render result's `teaching` block
summarises these. Before publishing, `video-notes fresh-review` checks the narrated
steps against the frames and reports where a newcomer might lose the thread.
Record the latest matching run in the teaching review. Fix gaps and review again.
For a verified false alarm, record the finding ID, beat and specific evidence.
Publication requires a matching review with each finding addressed. The saved
teaching review retains the original flags. After publishing, `video-notes listen` transcribes the narration, checks each
sentence and its timing against the cues and takes a frame while each sentence is
spoken. Unchanged chapters are
reused, interrupted runs resume, and a failed publication restores the previous
files.

Video colors derive from the current app CSS. New projects use light; explicit
dark remains supported. A rendered video has a fixed theme, independent of the
app's theme switch.

Narration follows the Audio Notes policy: the free ElevenLabs website when it really
generates and downloads the text, otherwise local Kokoro, with no accounts or
payments. For current English videos with local Kokoro, an explicit
`settings.adaptive_pacing` of `true` and a numeric `settings.speed` from 0.80
through 1.00 enable sentence-level speeds and gaps. Synthesize at the speed
returned by `video-notes narration`. Timing supplies the pauses. Unchanged
effective voice settings and sentence text can reuse the existing recording.
When moving sentences between beats or splitting a timed lesson, add
`--reuse-from OLD_STEM` to `video-notes narration` before replacing the
old timing. This copies unique local Kokoro WAVs for the same source and
matching voice and speed. Check the joins and regenerate timing for each part.
Other profiles keep their original pace. Kokoro has no German voice, so a German topic without a working voice
keeps its narration pending; a silent draft can be rendered for review but is never
published.

```text
videos/
  plan.json                  Which topics get videos, and why others are text-first
  storyboards/03_topic.json  Beats, narration, on-screen items and source locators
  scenes/03_topic/chapters.py  Manim scenes using the bundled helpers
  tracks/03_topic.mp4        Published H.264/AAC video
  captions/03_topic.vtt      Captions from measured narration
  chapters/03_topic.vtt      Chapter markers (and a JSON copy)
  posters/03_topic.jpg       Poster frame
  narration/03_topic.txt     Transcript
  manifest.json              Verified receipts for published videos
  style.json, voice.json     Course look and actual narrator profiles
  README.md, COVERAGE.md     Generated overview and coverage
  .build/                    Narration audio, timing, runs and caches
  archive/                   Superseded published files
```

Published videos appear above the topic's Content in the local app (`tum-mcp study`)
with chapters, captions and a direct **Transcript** link, and show a notice when the topic
changed after the video was made. A series shows the available parts above one player,
with full-width topic rows on narrow screens and tabs where there is room.
Directly beneath the player, **Key ideas** opens as a borderless editorial glossary
(open by default on single videos, collapsed on multi-part series) beside the direct
**Transcript** link. Switching pauses the current video, and each part keeps its
position while Content is open. The arrow keys move between tabs. Enter or Space
selects the focused part. After updating TUM MCP, open or build the course to pick
up the new player. Publish the course to update the hosted layout and media.
Existing video files can be reused.

Exercise videos mount only when Solution (or
“Video solution (all parts)”) opens, never autoplay, pause on close, and do not
change written-answer progress. A published study site plays the same installed
videos; copy files from `videos/tracks/` to watch them elsewhere. `tum-mcp video-notes inspect PROJECT` reports planned, stale, pending and
published videos, and `tum-mcp study demo PROJECT --videos` adds a synthetic preview
clip.

`study schema audio-plan`, `audio-manifest` and `review` describe typed records.
`study report PROJECT --section review` has a separate `media` section for
pending/broken/stale outputs, source-bound revisions, evidence and audio/video
averages. Media needs script, signal and listening evidence over the whole track;
video also needs frames and playback evidence. `audio-notes listen` and
`video-notes listen` supply the listening evidence (and, for video, speech-aligned
frames); they cover what was said and when, not how natural the voice sounds. Fresh
checkers score every dimension the evidence supports, a repaired item is checked
again before it is saved, and a dimension without evidence stays unscored. Reviews
never claim mastery or exam readiness.

The render runtime (about 320 MB) installs on first use with
`tum-mcp video-notes runtime install`. Windows x64 needs nothing else. macOS 14+ on
Apple Silicon needs `brew install cairo` and the Xcode Command Line Tools; Linux and
WSL on x86_64 with glibc 2.28+ need `libcairo2-dev`, `libpango1.0-dev` and a C
compiler. `runtime status` prints the exact command and never runs it for you.
Windows on ARM, Intel Macs, Linux ARM64 and musl Linux are not supported: Manim's
OpenGL dependencies publish no wheels there.

## Materials you download yourself

Files from other websites are not downloaded for you. Save them yourself and add them
with `tum-mcp study import PROJECT --file FILE --kind exam --title TITLE`.
Imported originals stay private and are never uploaded. Prepared app content
derived from them can be published with the complete course app; its source
metadata is removed from the public export.

## The course app

The shared course app is packaged in `bundled/course_app/site/`, separately from the
skill instructions. It owns layout, styling and interaction for Study, Exercises,
Lecture and Exam. After upgrading TUM MCP, the next `tum-mcp study`,
`study serve`, build or publication applies the bundled UI to an unmodified course.
The updater checks each course on use, so it never needs to scan your folders.
Reload any already-open tabs after that first launch or build.

Opening a preview only runs a local build when the bundled interface has changed.
It never publishes. If the build is blocked, the launcher reports the problem and
opens the previous preview. Customized templates stay together. To retry a local
update after resolving a conflict, run this from the course folder:

```sh
tum-mcp study refresh
```

Refresh runs a local build with the UI bundled in the installed package. If a
customized UI file conflicts with the update, the command names the file and
preserves the current UI. Use the existing publish flow to update a hosted copy.
Courses with automatic publishing enabled will also upload the refreshed UI on
the next eligible content build. `tum-mcp study template` shows the bundled files
and their combined revision for reproducible development.

To see every component with synthetic data:

```sh
tum-mcp study demo ./component-preview
tum-mcp study serve ./component-preview
```

The demo creates one small Study unit and one exercise covering prose, code, tables,
formulas, graphs, UML diagrams, a flowchart, plots, cards and response controls.
It also includes pending Study topics and exercise sheets, plus private report examples
of unknown coverage and optional backlog. It is a
format reference, not necessarily a good teaching or question-authoring example; actual
course authoring follows reviewed sources and the preparation skills. Rich learning
pilots stay in private test fixtures. It uses no campus account, and an existing
edited demo is preserved.

## Local helper inputs

Agents use `tum-mcp study schema snapshot`, `schema content` and `schema exercises` for
validated input schemas. After authenticated tools verify availability, the agent
stages a source snapshot with exact course identity, coverage and resource revisions.
The helper does not authenticate the snapshot or grant any campus access itself.

```sh
tum-mcp study init PROJECT --course "Exact course title" --snapshot snapshot.json
tum-mcp study sync PROJECT --snapshot snapshot.json
```

Import paths are confined to the snapshot directory. Data is stored under the
bound project; credentials and unrelated personal records must never enter it.
Keep real course projects private and out of package artifacts. Uninstalling the
package preserves projects; remove your own project directory separately when wanted.

## Optional Explore reading

Prepared topics can include an **Explore** tab after Practice for useful supporting
context and further reading. It appears only when that topic has authored material
and opens directly on the reading. Core Content stays sufficient for the course tasks.
Explore has no required completion, cards, questions or minutes, and Continue/Next
keeps the core learning sequence.

Authors classify passages against course outcomes and task dependencies, using the
bundled prepare-study `references/explore.md` policy and private coverage ledger.
Core gaps, optional backlog and unrecorded coverage remain separate in agent reports;
only known core gaps appear on the learner overview. Optional items
carry their own source versions and stable keyed blocks. Changes still need source,
teaching and visual review but preserve saved core practice progress. Local passage
comments remain item-scoped; published sites include optional reading with Study and
exclude private comments/classification reasons. `study demo PROJECT` shows an example.

## Learning record

A course can keep a private record of how its student is doing, so a new chat continues
where the last one stopped. It is off by default and nobody asks about it at setup:
`study init` records it as off unless the student explicitly asked for it
(`study init ... --learner on`). Saying "keep a learning record for this course" (or
`tum-mcp study learner enable .`) turns it on; after that it records without asking again.
A later `study init` without `--learner`, or any `study sync`, keeps the existing choice.

| Stored in `.tum-mcp/learner/` | Never stored |
| --- | --- |
| Attempts on exercises and questions: solved, needed a hint, wrong, skipped | Chat text or quotes |
| Mistakes, each with the course source that corrects it, and when they were resolved | Guessed ability or scores |
| The next study step agreed in a chat | TUMonline data, names, credentials |

Two different corrections for the same question on the same day are kept separately.
Repeating the same correction with the same source records it once.

For study, practice and "what next" requests the agent reads `study learner brief .`: at
most 1.2 KB with open mistakes and the lessons to review for them, items due again (1, 3,
7, 14 and 30 days after a miss, pushed out by later successes) and the last plan. Other
requests never read it. Files are owner-only, never built into the app and never
published. `study learner show .` prints everything; `study learner forget . ID`,
`--item sheet-1`, `--before DATE` or `--all` deletes for good; `disable` stops
recording. Preferences about how to help ("hints before solutions") go in the course
`AGENTS.md` under `## Preferences`.

## Local course relationships

Every course project can answer how its items connect. The agent's `read-content` skill
uses two read-only commands. They follow the links the course already holds and write
nothing. No install, background process, index, embeddings or provider call is involved.

`study context PROJECT "topic" --limit 4 --max-bytes 8000` connects Study, Exercises, Exam
and Lecture items through the links authors write: exercise prerequisites, cheatsheet
units, passages, exercises and pattern workflows, pattern worked examples, mock variants,
past-question guidance, lecture-note passages and unit lectures. Use `--item REF` or
`--concept KEY` (a cheatsheet entry key) for an exact selector, and `--purpose exercises`
(or study, exam, lectures, review) for the workspace the answer needs: an exact selector
lists itself first, then its authored links in that workspace. Each item cites only the
sources and pages it cites itself, items carry their semester-map `topic`, and `gaps`
reports links an author recorded as not fitting.

`study impact PROJECT --source KEY` lists every direct dependent as a compact row with
its owner (lesson, exercise, exam item or lecture) and evidence status, then possible
review targets reached through authored links. Unknown and unmapped sources remain
explicit. After a source refresh, `sync-course` runs it for each changed key.
If the response includes `next_cursor`, repeat the command with `--cursor VALUE`
until that field disappears. Direct rows come first. The limit applies to review
candidates per page. For paged results, owners describe the current page and
totals cover the whole traversal. Restart after a snapshot change. A traversal
or verification warning can remain even when every available row has been read.

For teaching, reuse one narrow packet within the request, then read its actual source
pages. Long queries may match partial terms; those matches are navigation only. Context
defaults are 12 items / 24,000 UTF-8 bytes, at most two hops, 256 nodes, 2,048 examined
edges, 64 distinct checked payloads and four lectures. All limits are reported, and a
partial packet is not supported teaching. Packets stay private and are never exported
to the course website. They describe course content, not a student's mastery or
readiness.
