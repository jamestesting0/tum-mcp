# TUM MCP

Connect your coding agent to **Moodle, Artemis, Zulip and TUMonline**. Read course
sources with citations and turn them into a private study app. Unofficial and
independent of TUM.

[**npm package**](https://www.npmjs.com/package/@jamestesting888/tum-mcp) ·
[Release notes](CHANGELOG.md) · [Setup guide](docs/setup.md)

## Get started

Requires **Node.js 22.14+**, a Chromium browser and your TUM account.

```sh
npm install --global @jamestesting888/tum-mcp@latest
tum-mcp setup     # Connect your coding clients and pick extensions
tum-mcp login     # Sign in with your TUM account
tum-mcp doctor    # Check that everything works
```

Setup also works with standalone CLIs. Choose Antigravity for `agy` or Cursor
for `cursor-agent` or its `agent` symlink. Each client needs setup only once.

Then create a folder for one course, open an agent chat in it and run `$sync-course`
(Codex, Antigravity, Cursor) or `/sync-course` (Claude Code). You are all set: the
agent collects the course's materials and you get your own learning harness for that
course.

### Recommended models

| Provider | Best model | Free option |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/pricing/) | GPT-6.3 Astra (Medium) | GPT-6 Luna (Max) |
| [Claude Code](https://code.claude.com/docs/en/quickstart) | Claude Opus 5.5 (Medium) | — |
| [Cursor](https://cursor.com/docs/models-and-pricing) | Claude Opus 5.5 (Medium) | Auto |
| [Antigravity](https://antigravity.google/docs/models/) | Gemini 4 Neon (High) | Gemini 4 Hydrogen |

Free options are subject to usage limits and account availability.

## Read and study

Ask your agent to explain course material, find announcements or catch up on a
Zulip channel.

- Campus access is read-only and follows your account permissions. Submissions,
  posting and exercise execution are unavailable.
- Moodle and Artemis courses stay readable across semesters while your account has
  access. Requests use the current semester unless you name one, such as "prepare
  Algorithms for WS23" (winter 2023/24).

| Workflow | Example request |
| --- | --- |
| `read-content` | “Explain this week's lecture with source citations.” |
| `sync-course` | “Set up a project for this course and collect its materials.” |
| `prepare-study` | “Build lessons, flashcards and practice in a study website.” |
| `prepare-exercises` | “Add guided exercises from this week's released sheet.” |
| `prepare-exams` | “Make a cheatsheet and practice exams from the past papers.” |
| `review-course` | “Score my lessons and exercises and fix what is hard to learn from.” |
| `publish-course` | “Publish my reviewed study site for phone access.” |

### Your course app

- Each project holds one course. Run `tum-mcp study` in its folder to open the app.
  The launcher remembers a local port for each course and reopens its running preview.
  Press Ctrl+C in the terminal that started the preview to stop it.
- In the local preview, [Ask agent](docs/study.md#ask-agent) follows the page.
  Click or tap an item to keep it in context, or select a passage to quote it.
  Your draft keeps that context while you browse. You can ask questions or
  request edits with Claude Code, Codex, Cursor or Antigravity.
  For Audio and Video Notes, Ask can use the current playback time. Choose
  **Ask about this audio** on the floating player from any workspace.
- After an upgrade, opening or building a course automatically updates its
  unmodified interface. Reload any tab you already had open.
- Ask the agent to refresh the app when sources change, or to address comments you
  left in it.
- To add your own resources, such as past exams from other websites, put them in a
  temporary folder and ask the agent to sort them into the course.
- Lessons, Exercises and Exam can each be prepared on their own. They link to each
  other once they exist. When a new lesson teaches a method used by an
  earlier exercise, Recall can open that specific passage. On wide screens, drag
  the divider to give the exercise or the passage more room.
- In a combined request, the agent can keep preparing lessons and lecture notes
  while an exercise waits for clarification. The readiness report shows what
  still needs attention in each workspace.
- Lessons go from the source's reasoning to worked steps, then to practice.
  Use **Recall** beside Check to review the relevant lesson passages without
  losing your draft. Questions that combine methods can link several passages.
  When a recording is linked, open the lecture at the relevant time from
  **Sources** in the lesson. Use **Recall** in the lecture to read the passage.
- In the Exam cheatsheet, open a topic to explore its concepts or choose
  **Full graph** to see the whole course. Select a group to zoom in.
  Choose an entry to read it, follow a connection or try a question in place.
  When you open an exam pattern in **Recall**, its worked examples and practice
  questions are available in the same panel.
- Video Notes series use one player. Choose a part above the video and scan its
  Key Ideas glossary and transcript directly below it. Ask for a worked
  example with a pause to try the next step. For English videos with local
  Kokoro, you can also ask for slower delivery during calculations and
  quicker transitions.
- Audio Notes prepare you to read a lesson or start an exercise without giving
  away the solution. Ask for a full lesson, worked walkthrough or quick revision
  when you need more detail. Audio Notes organize tracks into Lessons, Exam and Exercises playlists
  with a persistent player, previous/next track controls, `0.75×`–`2×` playback
  speed and synchronized Read Along. Drag the timeline or skip 15 seconds
  in either direction, even while reading in another workspace. Press Space to
  pause or resume. Press Left or Right once to skip 15 seconds or twice to
  change tracks. Close the floating player to restore flashcard shortcuts.
- Exercise guides follow the solution step by step. Compare shows the full working;
  Solution shows only the answer.

### Languages

- Each workspace (Lessons, Exercises, Exam, Lectures) has its own language. When the course
  is taught in a language other than the one you write in, the agent asks once per
  workspace and remembers your answer.
- Audio and video notes use the language of the workspace they come from.
- A translated key term shows its other-language form in a bubble at its first use in each
  unit. Code and method names are never translated.

### Preparation and review

1. The agent checks coverage and completes the draft.
2. It then offers review: approve one round of checking and repair, or ask for more.
3. Browser checks flag formulas that clip, scroll on their own or get too small to read.

[Study guide and demo](docs/study.md)

### TUMonline

- By default: study names and degrees, the public course catalog and partial
  curriculum positions per course.
- After you allow them with `tum-mcp manage tumonline`: grades and progress, exams
  and semester fee status.
- Not available: enrollments and full curricula.

[TUMonline permissions](docs/tum-mcp.md#tumonline-permissions)

## Optional extensions

| Workflow | Example request |
| --- | --- |
| `prepare-lecture` | “Make notes for this week's recording and mark the parts worth rewatching.” |
| `audio-notes` | “Turn my Study lessons into audio tracks I can revise with hands-free.” |
| `video-notes` | “Make a visual walkthrough of this exercise's solution.” |

```sh
tum-mcp install    # Choose extensions, then reload your client
tum-mcp doctor     # See what is installed
tum-mcp uninstall  # Remove them
```

Voice and video tools are set up the first time you use them.

[Lecture and recognition](docs/lecture-notes.md) ·
[Video Notes](docs/study.md#create-and-maintain-video-notes) · [Setup details](docs/setup.md)

## Course project

After initialization, a course project looks something like this:

```text
course/
  .tum-mcp/                 Private course state, comments and lecture evidence
  app/                      Lessons, Exercises, Exam and optional Lectures website
    exam/                   Exam index, cheatsheet entries, patterns and mocks
    exercises/              Exercise-set index and individual guided problems
    lecture-assets/         Optional: highlight thumbnails and meaningful note images
    lectures/               Optional: Lectures index and individual lectures
    study/                  Course index and individual lessons
  audio/                    Optional: scripts, tracks and chapters for Audio Notes
  materials/                Course content, exams, exercises and other sources
  videos/                   Optional: storyboards, scenes and explainer videos for Video Notes
  AGENTS.md                 Course instructions and inventory
```

## Privacy, updates and removal

Sessions are encrypted locally. Your agent uses your configured AI provider to
process selected material. Publishing requires local GitHub CLI authentication
and an eligible GitHub plan. **The website is public.** Repository history stays
private by default. If Pages needs a public repository, the publisher asks for
separate consent to expose the new personal repository and earlier site versions.
The full site includes all prepared workspaces, solutions, exam content, images
and installed video and audio notes. Local-document references are removed.
External lecture timestamp links remain. Review content before publishing.
[Publishing details](docs/study.md#publish-a-study-website).

```sh
tum-mcp update    # Upgrade the package and refresh managed clients
tum-mcp uninstall
```

Sessions, downloads, course projects and edited skills are preserved. Reload the
client after updates. [Update and removal options](docs/setup.md#update-and-remove).

The next launch or build of each course picks up the bundled interface.
Local customizations are preserved. [Course app details](docs/study.md#the-course-app).

[Command guide](docs/tum-mcp.md) · [Development](docs/development.md) ·
[Maintainer guides](https://github.com/jamestesting0/tum-mcp/tree/main/docs/maintainers) ·
[MIT](LICENSE) · [NOTICE](NOTICE) · [Report a problem](https://github.com/jamestesting0/tum-mcp/issues)
