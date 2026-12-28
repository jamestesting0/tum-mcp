# From a request to an open course

## Find the owner

Start in [the CLI](../../src/tum_mcp/cli.py) for terminal actions. It loads the study group from [course/cli.py](../../src/tum_mcp/course/cli.py). For a tool call, start at [server.py](../../src/tum_mcp/server.py) and follow its provider registration. Keep credentials, session handling and account read policy in the existing provider and shared service layers. A course preview needs no new campus permission.

The [bundled skills](../../src/tum_mcp/bundled/skills/) guide the agent through the commands. A skill changes what the agent decides to author. The content model defines what the build accepts. The shared renderer determines what a student sees. Choose the owner by looking at the saved item before changing a prompt or CSS.

## Trace one exercise

1. Course setup and sync record the project and source inventory. Check the [coverage ledger](../../src/tum_mcp/course/ledger/) and source pages before authoring. Keep the exercise, solution and their page references distinct.
2. The agent writes an item under the project's `app/exercises/`. [The content loader](../../src/tum_mcp/course/content/store.py) assembles per-item files. The [checks](../../src/tum_mcp/course/checks/) and [review loop](../../src/tum_mcp/course/review/) evaluate evidence about them.
3. [The builder](../../src/tum_mcp/course/app/build.py) validates and assembles the payload. Under the project update lock, `_build_locked` applies the generated data module, managed templates and digest record. Preserve exercise keys and revision continuity. Editing generated `app/data.mjs` loses the change on rebuild.
4. [The shell](../../src/tum_mcp/bundled/course_app/site/runtime/shell/app.mjs) reads the fragment and dispatches to [Exercises](../../src/tum_mcp/bundled/course_app/site/runtime/exercises/exercises.mjs). An extra book icon belongs here if the right citations already exist. Group shared references in the header and keep distinct documents and page links reachable. Check the [exercise journey](../../tests/integration/test_exercise_browser.py) with an actual disclosure.
5. The browser owns much of the student's progress. For instance, [completion](../../src/tum_mcp/bundled/course_app/site/runtime/shell/completion.mjs) uses course identity, route and automatic exercise revision. A fresh browser profile can prove a clean start, but cannot prove saved work survived an upgrade.

## Diagnose an old interface or old content

| Inspect in order | What the observation means |
| --- | --- |
| Installed CLI and active client | The [npm build](../../npm/build.mjs) ships a Python wheel. [Client refresh](../../src/tum_mcp/updates.py) handles managed copies. Check for local overrides and a still-running client with an older skill loaded. |
| Bundled templates vs the course record | [Preview launch](../../src/tum_mcp/course/app/preview_launch.py) calls `update_preview_ui`. It rechecks an outdated record after locking and rebuilds locally. An unchanged record avoids a rebuild. A missing record does not trigger an automatic refresh. |
| Course files vs the recorded digests | A customised renderer can keep the old set together. Inspect and port the edits deliberately. Never delete the record or overwrite the set to make a version check pass. |
| Running page vs course files | Reload a tab that already imported the old modules. Check the specific interaction and saved state. An updated CLI alone says nothing about an open tab. |
| Authored items vs source and review evidence | Refreshing templates cannot teach a missing step. Check which skill and inputs produced the item. If the evidence is missing, record that uncertainty. Re-author only within the requested scope. |

## If a build reports a publication error

In `build`, the local write happens before the optional publication handoff to `after_build`. Check the local record and the remote result separately before retrying. Preserve successful local edits. A local-only build or preview refresh does not deploy. A published course and the [synthetic walkthrough](../../website/README.md) have separate deployment paths.
