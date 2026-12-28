# Choosing checks

Run from the repository root after `uv sync --locked` with Python 3.13. Use the existing synthetic fixtures. For browser tests, install a supported Chromium browser and set `TUM_MCP_BROWSER_INTEGRATION=1`. A skipped test gives no evidence about the interaction.

| Change | First check | What else to inspect |
| --- | --- | --- |
| Course navigation or hover | `TUM_MCP_BROWSER_INTEGRATION=1 uv run pytest tests/integration/test_course_contents.py` | Check Back, keyboard, modified clicks and the visible state. For layout, include `tests/integration/test_course_app_spacing_browser.py`. |
| Playback or Read Along | `TUM_MCP_BROWSER_INTEGRATION=1 uv run pytest tests/integration/test_audio_notes.py` | Pause, browse a different lesson, return and finish. Check persisted position, shortcut conflicts and a narrow screen. |
| A question, citation or exam map | `TUM_MCP_BROWSER_INTEGRATION=1 uv run pytest tests/integration/test_exercise_browser.py tests/integration/test_exam_browser.py tests/integration/test_mobile_semester_map.py` | Open the references, answer a question and return. The extra WebKit case needs Playwright WebKit and `TUM_MCP_MOBILE_MAP_WEBKIT=1`. |
| Template refresh and migration | `uv run pytest tests/unit/test_study_template.py tests/integration/test_course_app_build.py` | Exercise both a managed app and one with a customised file. Verify authored data and identities survive. |
| Skill instructions or checks | `uv run pytest tests/unit/test_site_skills.py tests/integration/test_review_loop.py` | Inspect an actual authored item using the [learning review](learning.md). The tests cover packaging and mechanics. |
| Lab tooling | `uv run pytest skill-lab/tests` | Local synthetic suite. Real trials use a separate private workspace and connected read access. |

## Know what changes state

- A local `tum-mcp study build PROJECT --local-only` writes course output. A normal build can also update a configured publication. `tum-mcp study refresh` runs in a course directory and refreshes the local app. Use a disposable fixture for development.
- For the walkthrough, run `npm ci` in `website/` for a fresh checkout. Run `npm run course -- --build` there to sync and rebuild the synthetic project, then `npm run build` and `npm run check`. Inspect the affected walkthrough scene. See the [website guide](../../website/README.md) for prerequisites.
- Shared code needs broader coverage than a single regression. Follow [development checks](../development.md#checks) and the [release procedure](../development.md#releases). Test installation and upgrade from the packed artifact. Verify every required hosted job for the exact pushed commit. Never publish a test package.
- For an authorised release, compare the registry artifact with the tested tarball, check the tag against the commit, and verify any requested installed clients and course previews separately. Check for an existing publication before retrying an interrupted operation.
