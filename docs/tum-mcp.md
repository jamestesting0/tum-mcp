# TUM MCP guide

Package: `@jamestesting888/tum-mcp`, CLI: `tum-mcp`, backend: Python 3.13.
The package combines read-only course retrieval, managed client installation and
six base course workflows and three optional extensions.

## Current capabilities

The sixteen `moodle_*` tools provide materials, announcements, forums and
own grades, feedback and submission reads. Artemis adds
available-course metadata, lectures and learning units, student PDF attachments,
released non-quiz statements, permitted exact-commit feedback and the template source
files of a programming exercise the student has already started. Zulip provides
bounded channel/topic search and cited discussion reads.

Website access is read-only. There are no public exercise workspace, test-run,
submission, start, deployment, rebuild or push workflows.
Local downloads, source inventories, study-site builds and checkpoint storage
are local operations; they do not post, submit or mark campus content as read.

`artemis_list_courses` defaults to active courses. Set `include_past=true` for an
explicit semester or full inventory; it adds the account's past courses, active
first with each course ID listed once. The archive request is skipped by default.
Each course returns an `active` flag and a `semester` label when available. Active
status alone does not establish a semester. Explicit older course IDs use the same
lecture, student attachment and released exercise statement tools, even when absent from
discovery. Artemis still decides access and which old content it retains; the
integration does not enroll, start an exercise or download staff archives.

`artemis_get_repository` reads the student's own existing participation: its commit
history and the files at the newest commit at or before the repository was set up,
which is the template Artemis copied. Later commits, the student's own work, are not
read. It keeps source files only, drops build scripts, wrappers, IDE settings, hidden and
binary files, never returns the repository URI or file text, and saves the files with
their digests in the local download folder. Without a participation it reports
`not_started`; it never starts the exercise.

Artemis lecture reads use the student overview/detail endpoints, verify the
selected course and omit unreleased units and personal completion records.
`artemis_get_attachment` retrieves a bounded page range from the student PDF,
which excludes hidden slides, and optionally saves that copy locally. Original
staff links are never fetched. Video/online links remain cited references;
unsupported or external content is reported as a retrieval gap.

Lecture routes were checked against the
[Artemis source](https://github.com/ls1intum/Artemis/blob/88824427f7ea38512606824c58b8858e539eb2eb/src/main/java/de/tum/cit/aet/artemis/lecture/web/LectureResource.java)
and the
[student file boundary](https://github.com/ls1intum/Artemis/blob/88824427f7ea38512606824c58b8858e539eb2eb/src/main/java/de/tum/cit/aet/artemis/core/web/FileResource.java).
Synthetic fixtures are the default. Live checks remain private and relevant to the requested task.

Past-course metadata uses Artemis's student
[course archive listing](https://github.com/ls1intum/Artemis/blob/59b5ca340b79db2336a8b234bd41fe5289716ecd/src/main/java/de/tum/cit/aet/artemis/course/web/CourseArchiveResource.java#L179-L196),
alongside its
[active-course dropdown](https://github.com/ls1intum/Artemis/blob/59b5ca340b79db2336a8b234bd41fe5289716ecd/src/main/java/de/tum/cit/aet/artemis/course/web/CourseOverviewResource.java#L246-L259).

## Build and test the local package

For normal installation, use `npm install --global @jamestesting888/tum-mcp@latest`
and `tum-mcp setup --client codex`. The following commands are for maintainers.

```sh
uv sync --locked
uv run ruff check src tests scripts
uv run ruff format --check src tests scripts
uv run pytest -q -m 'not live'
node npm/build.mjs
npm test
npm pack --ignore-scripts --pack-destination dist
npm run test:consumer
npm run test:upgrade
```

The npm artifact has an explicit file allowlist, a bundled backend wheel,
hash-pinned dependency requirements, backend integrity metadata, and pinned uv
artifacts with SHA-256 checksums. `npm install` has no lifecycle setup/login
hooks. uv's generated output-directory ignore file is overridden specifically so
the required backend enters the tarball. Inspect the tarball before distribution.

Install the tarball into a temporary directory for testing, then run its binary:

```sh
npm install --prefix /path/to/test-profile --ignore-scripts /path/to/package.tgz
/path/to/test-profile/node_modules/.bin/tum-mcp setup --client generic
```

Use `TUM_MCP_DATA_DIR` and `TUM_MCP_CONFIG_DIR` to isolate testing from real campus
state. Never change the maintainer's actual client configuration just to test
packaging. Setup provisions a private, versioned Python runtime using uv 0.12.5
and Python 3.13.15; an existing matching uv, including the verified cached download,
is reused. Source checkouts and system
Python are unnecessary for consumers. Supported bootstrap targets are macOS
arm64/x64, Windows arm64/x64, and glibc Linux arm64/x64; hands-on verification is
recorded separately. Campus sessions use permission-restricted local keys.
CI checks clean installation, updates, removal, MCP discovery and synthetic
browser workflows on macOS, Windows, Linux and both WSL engines. See the
[development guide](development.md#checks) for the verification layers.

`update` downloads and validates the latest release, replaces the invoked npm
installation and refreshes previously configured clients. `update --local`
refreshes the installed version without npm. Retained runtimes keep pinned
clients working, and newer installed versions are not silently downgraded.
[Update and removal behavior](setup.md#update-and-remove) covers ownership
receipts, conflict handling and explicit cleanup. Run `tum-mcp study refresh`
in a course folder to apply the new UI to that course. `uninstall` removes managed
clients and npm; `--client NAME` or `--keep-package` retains the package.
Customized files and saved data are preserved. If interrupted setup leaves `setup.lock`,
confirm that no setup process is running before removing that directory locally.
An invalid or incomplete runtime is never selected for serving. Failed validation
clears its ready marker so explicit setup can rebuild it; older runtimes remain
available to existing client registrations. Use an older reviewed package and
rerun its setup to restore that runtime, reviewing any client configuration diff.

For platforms outside the bootstrap targets, the source installation needs
Python 3.13+, uv, and Git: run `uv sync --locked`, then
`uv run tum-mcp setup --client generic` from the checkout. An installed Chromium browser is needed for
browser onboarding. See [setup](setup.md) for browser choices and WSL.

<a id="connections-and-scopes"></a>

## Connections and read access

```sh
tum-mcp login
tum-mcp doctor
tum-mcp discover artemis ACCOUNT_ID
tum-mcp discover artemis ACCOUNT_ID --include-past
tum-mcp discover zulip ACCOUNT_ID
tum-mcp --help
tum-mcp study build --help
```

`login` takes no arguments or connection options. Services marked Needs action
are preselected; other services remain opt-in. Move with up/down, toggle
services with Space, and press Enter. Missing, stale (8-hour) or invalidated
verification triggers a live identity check before the selector opens. Fresh
results are reused. `doctor` checks again.
A saved dedicated profile is the default: the last used saved profile comes
first, otherwise the saved profile of the last used (or first found) browser,
created on choice when it has none. Both choices open regular browser windows.
`(one-time)` uses a temporary profile that is discarded when the window closes.
After a manual sign-in with a saved profile, finish the browser's password prompt
and close the window when ready. An immediately restored session closes automatically.
Only selected tabs open in the browser context. Moodle,
Artemis, Zulip and TUMonline all follow this flow.
Sign-in/MFA stays in the browser. `TERM=dumb` uses numbered prompts: Enter accepts
the displayed defaults, and entering numbers replaces them. Esc
cancels and retains completed connections.

`logout` without arguments opens a saved-account selector without a network check.
Nothing is preselected. It removes only the chosen local sessions;
settings, permissions, downloads and other connections remain. The explicit
`logout SERVICE [ACCOUNT]` form does not need a terminal; ACCOUNT is needed only
when several accounts of the service are saved.
Both Esc and Ctrl+C cancel selectors; their keyboard guides show Esc.

Detection covers Chrome, Edge, Brave, Chromium, Vivaldi, Opera and selected
preview channels. Set `TUM_MCP_BROWSER` to an executable path for another
compatible Chromium build. Browsers must permit Playwright automation. Firefox
and Safari use different protocols and are outside this integration.
Service connections retain only service-owned cookies. One-time login discards
identity-provider cookies when the browser closes. Optional saved profiles retain
browser state and an encrypted campus-cookie copy, including shared TUM sign-in,
so session-only cookies survive restart. They allow the browser's saved passwords,
extensions and, where Google permits it, Chrome sync. Unrelated site cookies are excluded from
that copy. `tum-mcp manage browsers` creates, renames and removes these dedicated
profiles. Existing profiles cannot be added, and other browser data is not changed.
Interactive logout offers to clear selected services and shared TUM sign-in from
available saved profiles. [Setup and storage details](setup.md#login).

Zulip uses its read-only `/json/` routes with the browser session; no API key is
required. Reconnect through the same selector when a session expires.
See [Zulip's dispatcher](https://github.com/zulip/zulip/blob/12.0/zerver/lib/rest.py).
For Moodle, Artemis and Zulip, read access follows the authenticated account's server permissions. No local course,
channel, private-channel or personal-feedback grant is required. Older saved grant
fields remain readable for compatibility and do not restrict read access. Agents
prefer relevant current-semester courses and channels, inspect metadata first, and
page through only the content needed for the request. Explicit older-course requests
remain supported. Server-denied content, staff-only material and remote writes stay unavailable.

Moodle's `moodle_list_courses` defaults to recognized current-semester courses.
Set `include_past=true` for every enrolled semester, including dashboard-hidden
courses, paginated with current matches first. Keep the same flag across cursors.
`semester` identifies the current term; unrecognized terms appear in `unclassified`
and, with expanded discovery, in `courses`. Moodle still retrieves enrollment
metadata to classify semesters; the default reduces returned rows, not that fetch.
Unscoped `moodle_search_materials` searches only current courses by default;
`include_past=true` expands it to all enrolled semesters. A selected `course_id`
avoids enrollment discovery and checks only that course, including older or unlisted
IDs. Live course access is verified before cached content and indexed search results
are returned; denied pages and enrollment prompts stay blocked.

For “prepare Algorithms for WS23”, the skills enable historical discovery, match
winter 2023/24 rather than a newer course with the same title, and save that semester
and provider IDs in the project binding. Later syncs reuse the binding. Reads still
depend on server permissions and retained content; ambiguous matches need clarification.

### TUMonline permissions

TUMonline has a separate, account-specific policy. New connections allow study
names and degrees, public course catalog metadata and public curriculum positions
for a selected course by default. The position endpoint is anonymous: no student
session or identifier is sent. These positions are a partial view, not a full
program curriculum or personal enrollment list; page order can change upstream.
Course catalog searches accept a title or course number using 2–80 letters,
numbers, spaces, dots, underscores, plus signs, slashes or hyphens; continue pages
with the same query.
Full curriculum structure is unavailable because its public API requires a separate
service account.

Three personal categories are off until you allow them:

| Permission | Reads |
| --- | --- |
| Grades and progress | Your achievements (course, semester, date, grade, passed, credits, type, status, study) and the module and exam progress bars from My Studies. |
| Exams | Exams you are registered for, and exam offers searched by course title or number, with dates, rooms, registration and deregistration windows and your registration state. Examiner names are dropped. |
| Semester fee | The current semester's fee invoice, payment deadline, bookings and outstanding amount. The account holder and refund forms are dropped. |

The fee reader parses TUMonline's English fee page because it has no JSON
endpoint; a changed page fails with an error instead of guessing. Account
settings, other IT services and miscellaneous portal apps are not offered: they
hold credentials or link to external services rather than study records. No campus
write operations are provided, and nothing registers for, or deregisters from, an exam.

Run `tum-mcp manage tumonline --show` to inspect the policy and
`tum-mcp manage tumonline` in a terminal to move with the arrow keys, select
permissions with Space and save with Enter. On basic terminals, the command offers
a numbered text prompt instead: enter the numbers to allow, separated by commas.
When multiple accounts exist, add `--account ACCOUNT_ID`. Reconnecting preserves
the policy. `tum-mcp logout tumonline` removes the local TUMonline
credential and retains the policy; it does not revoke remote sessions. An expired
session requires `tum-mcp login` again. If the policy is missing or corrupt, use
`tum-mcp manage tumonline --account ACCOUNT_ID --disconnect` to remove that saved
session without resetting permissions or affecting other providers.

The policy governs what these TUMonline tools return to all MCP clients sharing
the same local configuration. A local program running as the same user can access
local files independently, and this policy does not govern other providers' tools,
including Moodle's own grades tools. Study names, grades, exams and fees are
personal, and permitted results may be transmitted to your configured agent or its
AI provider. TUMonline's upstream responses contain extra personal fields; the
integration holds each bounded response only in memory, projects the listed fields,
and does not save response bodies. Revoking a permission prevents subsequent reads, but
cannot recall a response already delivered to a client.

Settings live outside the installed package in `TUMMCP/config/preferences.json`.
Moodle sessions live under `TUMMoodle/local-session/`; Artemis, Zulip and TUMonline credentials
live under `TUMMCP/credentials/local/`. Each directory has an independent `session.key`.
Encrypted records and keys have owner-only permissions: 0700 directories / 0600
keys on POSIX; protected current-user DACLs on Windows through PowerShell. No
administrator privileges are requested. This avoids native credential-store
prompts but protects less than a native store. A copy of both ciphertext and key
is sufficient to decrypt a session. Do not share, sync publicly, or package them.

Missing or damaged keys fail closed. Restore the matching key from a private
backup. To start fresh, stop clients and move the affected **local storage folder**
to a private backup before reconnecting. Keep downloaded course materials when
repairing a login.

Zulip message text is retrieved live and is not persisted. Retrieved excerpts may
be transmitted to the coding agent's configured AI provider. Moodle caches
documents and extracted text locally in plaintext.

Course nicknames can be mapped in `mappings` using explicit per-service IDs.
The tools resolve one exact mapping; ambiguity never grants broader access.

## Diagnostics

`doctor` checks local configuration and runtime prerequisites, verifies saved
campus sessions, and checks optional GitHub CLI authentication. Use `--static`
for local checks and cached session status. Successful campus verification is saved
locally with a timestamp and reused by local status readers and the `login` selector
for 8 hours. After expiry, the session appears as **Not checked** until a fresh check.
The saved session remains available for that check.
A fresh live check replaces the previous result, including failures. Replacing
credentials or logging out invalidates their saved verification. Only the result,
timestamp and file metadata are recorded, not credentials or campus responses.
Git and Docker are not
prerequisites. Setup installs the native course completion guard and verifies owned
registrations where the client runtime supports it. Doctor distinguishes matching
files, initialized MCP transport and native host loading; see the
[client verification boundaries](setup.md#client-verification-boundaries).
Successful client probes are cached for 24 hours, independently of the eight-hour
campus verification lifetime. Changed local configuration, hooks, runtime or
environment invalidates the client cache. `doctor --refresh-clients` forces a new
client probe; `--static` continues to perform only local checks.

The default `doctor` and explicit `doctor --live` use bounded authenticated
identity checks on saved local sessions. Campus checks read Moodle's
course overview and Artemis/Zulip identity only;
it does not change server permissions. `doctor --json` emits schema-versioned JSON
without terminal styling. Add `--static` for local automation. Paths appear
in JSON for troubleshooting. Local diagnostics do not create state folders.

## Study workflows

`read-content` retrieves course information across the three websites. `sync-course`
uses read-only local status to initialize an explicitly chosen available course or
reconcile an existing project. Incomplete state is preserved for recovery.
`prepare-study` authors lessons; `prepare-exercises` authors guided released sheets
and `prepare-exams` builds a local Exam workspace in the same app. See the
[study guide](study.md) for examples, state structure and helper commands.

One project holds one course. Source revisions, coverage and course knowledge
avoid unnecessary rereads. Edited files and customized site templates are kept;
changed sources invalidate dependent units. Study projects, originals and learner
progress are preserved during package updates/removal.

## Client and skill setup

`setup --client codex` prepares a local plugin/marketplace entry using the
portable Agent Plugins schemas. Enable it in Codex Plugins, restart, and verify
real tool and skill loading. Setup reports required UI steps and never equates
writing files with activation.

The Codex adapter uses a contained Node launcher to pin the managed Python in
isolated mode; portable stdio manifests require a bare or contained executable.
The base pack contains seven skills: `read-content`, `sync-course`,
`prepare-study`, `prepare-exercises`, `prepare-exams`, `review-course` and `publish-course`. Optional extensions add
`prepare-lecture`, `audio-notes` and `video-notes`; choose them with
`tum-mcp install`.
Website-specific retrieval guidance is loaded from references within read-content.
Teaching and content guidance lives with prepare-study; the course app and its
synthetic example ship as reusable assets and define the site's design.
Audio Notes converts prepared content into category tracks and maintains coverage,
scripts, voice settings, candidates and archives under the course's `audio/` root.
Video Notes turns prepared topics into narrated explainer videos under `videos/`;
`tum-mcp video-notes` validates storyboards, measures narration, renders with an
optional pinned runtime and installs checked videos in the local app.
Publish Course uses the host GitHub CLI to create a public Pages website. Repository
history stays private unless you authorize a public fallback for a new personal
repository with `--allow-public-repository`. Earlier site versions are then visible.
The current full site includes all prepared workspaces, solutions, exam content,
images, installed video and audio notes, and lecture timestamp links. Original
downloads and private evidence stay local. The publisher verifies the deployed
commit and updates the site after successful builds. See [publishing](study.md#publish-a-study-website).
Old seven-skill, three-site and separate init/update packs are retired only when
managed copies remain unchanged. Personal overrides are preserved and require a deliberate merge into
the consolidated workflows before export.

`scripts/verify_campus_clients.py` checks real host discovery in disposable
profiles without running a model or changing actual user profiles. Host/model
routing quality is a separate evaluation from structural and discovery checks.
Claude's invocation metadata follows each workflow's selected policy; automatic
selection is enabled by default and never grants permission for a mutation.

`setup --client cursor` writes `~/.cursor/mcp.json` and installs the active skills
under `~/.cursor/skills/`.
`setup --client antigravity` installs the same skills under `~/.gemini/config/skills/`
and writes `~/.gemini/config/mcp_config.json`; an existing
legacy `~/.gemini/antigravity/mcp_config.json` is reused when no current file exists.
Both merge the `tum` stdio entry and preserve unrelated settings.
From WSL, append `--host windows` to any client setup command to target its
Windows profile. The generated `wsl.exe` command pins the distribution, Linux
user, managed Python and data paths, so clients share the WSL connection.
Use the same host option on uninstall. Native Windows uses the default host.
`doctor` in WSL shows local and Windows client registrations separately.
See [the WSL guide](setup.md#wsl) for interop requirements. Conflicting or
invalid configuration is preserved with an actionable error. Reload MCP servers
in the host after setup; actual host activation is not certified by writing files.
See the official [Cursor MCP documentation](https://cursor.com/docs/mcp) and
[Antigravity MCP documentation](https://antigravity.google/docs/mcp).

Both adapters install complete skill bundles, including references and website
assets. Existing MCP-only registrations gain skills through setup or `tum-mcp update`.
Ownership receipts track installed files: updates replace only unchanged managed
files, and uninstall removes only unchanged managed files and the MCP entry.
An edited managed file blocks that client's update or uninstall for review.
Unrelated skills, extra user files, sessions and personal work stay intact.
Without an ownership receipt, uninstall preserves manually installed skills.
Restart the client and verify that its skills and MCP tools appear; writing files
does not establish model-routing quality or native desktop activation.
See the official [Cursor skills guide](https://cursor.com/help/customization/skills)
and [Antigravity skills guide](https://antigravity.google/docs/skills?app=antigravity-ide).

Manual export remains available for other clients or a separate reviewed copy:

```sh
tum-mcp skills list
tum-mcp skills inspect read-content
tum-mcp skills customize read-content
tum-mcp skills diff read-content
tum-mcp skills validate
tum-mcp skills export /path/to/new/export-folder
```

Personal overrides stay in the user configuration directory. Installation
refuses conflicting/customized copies rather than overwriting them. Review an
exported diff and retain a backup when applying an update. Structural validation
checks metadata, real tool references, and invocation policy. It does not measure
model activation precision or recall. The original 95% targets, repeated held-out
trials, and two review passes have not been demonstrated for this pilot.
Export refuses symbolic links and
does not overwrite an existing destination.

The activation corpus covers the reading, study and audio workflows, with
development and held-out partitions. It covers explicit/implicit requests, unrelated
negatives, missing credentials and unsupported-action negatives. Old trial
results must not be reused against the consolidated skill labels. `skills evaluate TRIALS.jsonl` scores supplied fresh-session
records separately by host/version/model. Precision and recall count every
held-out row. Check positive and negative trial counts and case coverage before
interpreting them. Each observed positive case has equal weight in `case_recall`.
A repeated trace digest anywhere in that held-out group withholds this measure
until the input is reviewed. `duplicate_trace_ids` counts distinct repeated digests.
`unknown_selections` counts choices outside the corpus skill names, excluding
an explicit null choice. Each record follows `Trial` in
`skills/validation.py` and references its retained raw trace by SHA-256. The scorer
does not launch other agents or certify the supplied traces, summary quality,
or platform acceptance. Inspect traces and backend effects before approving a
release; no measured activation accuracy is claimed by the structural checks.

## Verification and release scope

Local source validation, real MCP protocol discovery, installation/migration
checks and browser study-site QA are separate gates. Model-routing accuracy and
human SSO/MFA on every desktop are not established by schema tests or generated
configuration. No measured skill-selection accuracy is claimed.

The existing desktop/WSL CI matrix must pass on the exact pushed revision before
it is described as verified. Test data and public fixtures are synthetic. Real
course material, local agent notes and screenshots stay under ignored local paths.
Maintainer checks include a reviewed tarball inventory, integrity checks and an
isolated consumer install. Never publish or stage npm packages as a test. Registry
publication is an explicit maintainer action.
`tum-mcp doctor` reads local configuration and does not check the npm registry.
