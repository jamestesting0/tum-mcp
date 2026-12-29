# The course app

The package ships one shared course app. `tum-mcp study build` installs it on the
first build and generates `data.mjs` from your authored files. Later launches and
builds update unmodified interfaces automatically. Report any conflict and preserve
local edits. Run `tum-mcp study refresh` from the course root when the student
asks to apply the packaged UI. `tum-mcp study template` lists the bundled files
and their revision. The app decides layout, typography, colors, components,
keyboard behavior and responsive design. Keep teaching text focused on the
course material and leave markup and styling to the app.

Check the outline, Home, lesson header and Revision together. A single lesson
keeps its lecture or week number when its group folds. Multiple lessons share one
group heading. The short line identifies the place in the course, while the title
names the lesson. Fix conflicting group paths at their source.

To see every component with synthetic data, run `tum-mcp study demo PROJECT` in a
separate directory and open it with `tum-mcp study serve PROJECT`. The demo shows
formats; it is not a model of good teaching or question design.
It also shows unprepared Study topics and exercise sheets. Unknown coverage and
optional backlog are demonstrated in the private agent report.

## What students see

- **Course home:** the course introduction, a Start or Continue link, topics in course
  order with their progress, and a link to review missed items. Full rows are clickable.
  The coverage ledger adds “Not prepared yet” for known core learning-outcome gaps,
  separate from the student's progress. Unknown coverage and optional backlog stay
  in private agent reports. Hosted queues include only sources referenced by the
  published Study units.
- **Units:** Content, Flashcards and Practice. A Next link leads through the three
  views and on to the next unit; the last unit leads to Revision. A conditional
  **Explore** tab follows Practice only for units with authored supporting reading.
  It opens directly on the reading, returns to Content, and does not affect
  core minutes, progress, cards, questions or Start/Continue. See [Explore](explore.md).
- **Revision:** cards and questions pooled from chosen topics (all topics until the
  student chooses), optionally only the cards marked Again and questions missed at the
  first attempt. A retry after seeing the answer does not clear a miss; a later correct
  answer from a fresh start does. Pooled items keep their original progress.
- **Connections:** a unit's header links its Lecture, the exercises whose
  prerequisites name it and the Exam patterns whose entries cite it. Marked terms
  open their definition in place. Exercises and Exam items name the ideas they build on
  in a Recall row: each chip opens a one-line reminder, and from it the Study passage
  (and, in Exam, the cheatsheet entry) beside the page. In the local preview, a citation opens the stored course file at its page.
- **Exercises and Lecture:** separate workspaces in the same app when prepared.
  Lecture lists lectures newest first. Notes precede watchable Highlights.
  A note shows its kind, title, the situation it answers, its message, the lecturer's
  working as steps and consequences as points, then "Watch mm:ss" and an optional
  Recall link to the Study passage;
  highlights show a range, duration and recording thumbnail. Notes may include a
  frame of the slide or board. Either section may be absent.
- **Contents:** a button lists the current page's headings in every workspace; wide
  screens can keep the list beside the text. Clear, short block titles make it useful.
- **Progress** stays in the student's browser. Passage comments and Ask agent work in
  the local preview only, never on a published site.

The builder keeps the shared renderer under `app/runtime/` and libraries and fonts
under `app/assets/`. Author content in its workspace directory. A build migrates
managed flat templates when their files are unedited.

## Where authored fields appear

| Field | Appears as |
| --- | --- |
| `introduction` | The opening text on the course home |
| unit `path` and `label` | Outline groups and the unit's eyebrow line |
| `title`, `minutes` | Outline, home topic list, unit header and Next link |
| `summary`, `objectives` | The Content view's header |
| block `title`, `level`, `sources` | A section, subsection or detail heading with a sources icon; an untitled block continues the current passage |
| block `insight` | A light bulb after a titled block's heading that opens the optional text in place; the page must read fully without it |
| flashcard `front`, `back` | One card that flips; its sources appear after reveal |
| question `prompt`, `blocks`, `options`, `explanation`, `hint` | Practice and Revision; the blocks sit between prompt and options, options appear in a stable shuffled order, the hint is one optional button before checking; after a check the app marks the chosen and correct options, shows the chosen option's feedback and the explanation, and keeps the other options' feedback on request. A numeric question (`answer`) shows an answer field with its unit and checks the exact value; text that is not a number asks for a number with a point for decimals; after a wrong value it shows its feedback and the correct value |
| `definition` block | The term in bold above its full-width meaning, inside the section before it; consecutive terms form one list; `{{term}}` mentions open it in place |
| `app/terms.json` entry | A dotted underline at the term's first use in each unit, exercise, Exam page and lecture; its bubble shows the term in the other language, then any gloss |
| text `steps` | A numbered sequence after the paragraphs, one action per step; a step or point opening with a short `Label: ` shows the label in bold |
| `figure` block | The drawing or image at full width with its caption; the `alt` text names it for screen readers |

Keep titles and labels short enough to scan in an outline. Long text wraps, but it
crowds navigation. Questions must stand alone because Revision pools them; see
[practice](practice.md).

## When a course needs more

Course authoring never edits the installed app. If a course genuinely needs a block
type or behavior the app lacks, report it instead of working around it. App changes
belong in the package's shared modules, with a validated schema field, safe rendering,
an accessible fallback and the package's browser tests, so every course gains them.
Build preserves and reports project files that differ from the installed app; review
whether such customized files support the content before extending it.
