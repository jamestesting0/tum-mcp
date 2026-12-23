import json
import os
import shutil
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest
from documents import content_file
from playwright.sync_api import Browser, sync_playwright
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app import visuals as visuals_module
from tum_mcp.moodle.browser_runtime import browser_driver, launch_loopback_browser
from tum_mcp.moodle.browsers import BrowserChoice, discover_browsers


class _VisualsBrowser:
    """Lazily share one Chromium process across visuals tests; close before any cold launch."""

    def __init__(self) -> None:
        self._stack: ExitStack | None = None
        self._browser: Browser | None = None

    def get(self, choice: BrowserChoice) -> Browser:
        if self._browser is None:
            stack = ExitStack()
            try:
                stack.enter_context(browser_driver(choice))
                playwright = stack.enter_context(sync_playwright())
                launched = launch_loopback_browser(playwright.chromium, choice)
                stack.callback(launched.close)
            except BaseException:
                stack.close()
                raise
            self._stack = stack
            self._browser = launched
        return self._browser

    def close(self) -> None:
        if self._stack is not None:
            self._stack.close()
            self._stack = None
            self._browser = None


@pytest.fixture(scope="module")
def _shared_visuals_browser() -> Iterator[_VisualsBrowser]:
    shared = _VisualsBrowser()
    try:
        yield shared
    finally:
        shared.close()


@pytest.fixture
def reuse_visuals_browser(
    _shared_visuals_browser: _VisualsBrowser,
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reuse one Chromium instance per module for visuals/interaction checks."""
    if request.node.get_closest_marker("cold_visuals_browser"):
        _shared_visuals_browser.close()
        return

    @contextmanager
    def reuse_browser(choice: BrowserChoice) -> Iterator[Browser]:
        yield _shared_visuals_browser.get(choice)

    monkeypatch.setattr(visuals_module, "_open_browser", reuse_browser)


@pytest.fixture(scope="module")
def course_playwright():
    """Keep Playwright's event loop out of later async MCP tests; isolate each context."""
    with sync_playwright() as playwright:
        yield playwright


@pytest.fixture(scope="module")
def course_browser(course_playwright) -> Iterator[Browser]:
    choices = discover_browsers()
    assert choices, "The requested browser QA requires an existing Chromium browser."
    with browser_driver(choices[0]):
        browser = launch_loopback_browser(course_playwright.chromium, choices[0])
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def inputs(tmp_path: Path) -> Path:
    example = Path(__file__).parents[1] / "fixtures/course_app"
    path = tmp_path / "incoming.json"
    path.write_bytes((example / "snapshot.json").read_bytes())
    return path


@pytest.fixture(scope="session")
def built_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the private rich regression fixture once; each test gets a copy."""
    root = tmp_path_factory.mktemp("study-starter") / "Course space Ω"
    example = Path(__file__).parents[1] / "fixtures/course_app"
    result = CliRunner().invoke(
        app,
        [
            "study",
            "init",
            str(root),
            "--course",
            "Algorithms & Graphs",
            "--snapshot",
            str(example / "snapshot.json"),
            "--learner",
            "off",
        ],
    )
    assert result.exit_code == 0, result.output
    (root / "app").mkdir()
    content_file(root, "study").write_bytes((example / "content.json").read_bytes())
    from tum_mcp.course.app.build import build

    build(root, publish=False)
    return root


def _copy_project(source: Path, destination: Path) -> Path:
    """Copy a prebuilt project, hardlinking immutable app/assets and app/runtime files."""
    assets_dir = source / "app/assets"
    runtime_dir = source / "app/runtime"

    def _copy(src: str, dst: str) -> str:
        src_path = Path(src)
        if src_path.is_relative_to(assets_dir) or src_path.is_relative_to(runtime_dir):
            try:
                os.link(src, dst)
                return dst
            except OSError:
                pass
        return shutil.copy2(src, dst)

    return Path(shutil.copytree(source, destination, copy_function=_copy))


@pytest.fixture
def project(tmp_path: Path, built_project: Path) -> Path:
    return _copy_project(built_project, tmp_path / "Course space Ω")


def _build_demo(
    tmp_path_factory: pytest.TempPathFactory,
    *,
    name: str,
    flags: tuple[str, ...] = (),
    video_notes: bool = False,
) -> Path:
    base = tmp_path_factory.mktemp(name)
    config = base / "config"
    config.mkdir()
    if video_notes:
        (config / "extensions.json").write_text(
            '{"schema_version":1,"video_notes":true}', encoding="utf-8"
        )
    root = base / "demo"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TUM_MCP_CONFIG_DIR", str(config))
        mp.setenv("TUM_MCP_DATA_DIR", str(base / "data"))
        mp.setenv("TUM_MOODLE_DATA_DIR", str(base / "moodle"))
        mp.setenv("TUM_MOODLE_DOWNLOAD_DIR", str(base / "downloads"))
        result = CliRunner().invoke(app, ["study", "demo", str(root), *flags])
    assert result.exit_code == 0, result.output or repr(result.exception)
    return root


@pytest.fixture(scope="session")
def built_demo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the component-template demo once; mutating tests copy it."""
    return _build_demo(tmp_path_factory, name="study-demo")


@pytest.fixture
def demo_project(tmp_path: Path, built_demo: Path) -> Path:
    return _copy_project(built_demo, tmp_path / "demo")


@pytest.fixture(scope="session")
def built_demo_videos(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the video-enabled component demo once using an isolated config dir."""
    return _build_demo(
        tmp_path_factory,
        name="study-demo-videos",
        flags=("--videos",),
        video_notes=True,
    )


def _build_exercise_project(
    tmp_path_factory: pytest.TempPathFactory,
    built_project: Path,
    *,
    name: str,
) -> Path:
    from tum_mcp.course.app.build import build, read_content
    from tum_mcp.course.project.store import load_state

    root = Path(
        shutil.copytree(
            built_project, tmp_path_factory.mktemp(f"exercise-{name}") / "Course space Ω"
        )
    )
    content = read_content(root)
    source = next(unit for unit in content.units if unit.key == "weighted").sources[0]
    payload = json.loads((Path(__file__).parents[1] / f"fixtures/{name}.json").read_bytes())
    payload["course_key"] = load_state(root).course.key
    for exercise in payload["sets"][0]["exercises"]:
        exercise["sources"] = [source.model_dump(mode="json")]
        for block in (
            *exercise["statement"],
            *(b for a in exercise["solution"]["answers"] for b in a["blocks"]),
        ):
            block["sources"] = [source.key]
        for step in exercise["steps"]:
            for block in step.get("blocks", []):
                block["sources"] = [source.key]
            if step.get("check", {}).get("kind") == "plot":
                step["check"]["plot"]["sources"] = [source.key]
            if step.get("check", {}).get("kind") == "graph":
                step["check"]["graph"]["sources"] = [source.key]
    (content_file(root, "exercises")).write_text(json.dumps(payload))
    build(root, publish=False)
    return root


@pytest.fixture(scope="session")
def built_exercise_project(tmp_path_factory: pytest.TempPathFactory, built_project: Path) -> Path:
    """Build the default source-bound exercise fixture once; mutating tests copy it."""
    return _build_exercise_project(tmp_path_factory, built_project, name="exercises")


@pytest.fixture(scope="session")
def built_exercise_responses_project(
    tmp_path_factory: pytest.TempPathFactory, built_project: Path
) -> Path:
    """Build the responses exercise fixture once; mutating tests copy it."""
    return _build_exercise_project(tmp_path_factory, built_project, name="exercise-responses")


@pytest.fixture
def exercise_project(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    """Reuse one source-bound exercise fixture across build and browser scenarios."""
    fixture_name = (
        "built_exercise_responses_project"
        if getattr(request, "param", None) == "responses"
        else "built_exercise_project"
    )
    source = request.getfixturevalue(fixture_name)
    return _copy_project(source, tmp_path / "Course space Ω")
