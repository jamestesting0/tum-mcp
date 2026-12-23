"""Native loopback Chromium launch flags (macOS renderer warmup, Windows port randomization)."""

import os
import sys

import pytest
from playwright.sync_api import Browser
from pydantic import TypeAdapter

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1"
    and os.environ.get("TUM_MCP_NATIVE_BROWSER_INTEGRATION") != "1",
    reason="Owned browser QA requires TUM_MCP_BROWSER_INTEGRATION=1.",
)


def test_local_browser_preserves_defaults_and_disables_windows_port_randomization(
    course_browser: Browser,
) -> None:
    def flags(browser: Browser) -> tuple[str, set[str]]:
        session = browser.new_browser_cdp_session()
        try:
            arguments = TypeAdapter(tuple[str, ...]).validate_python(
                session.send("Browser.getBrowserCommandLine")["arguments"]
            )
        finally:
            session.detach()
        disabled = next(
            value.partition("=")[2].split(",")
            for value in reversed(arguments)
            if value.startswith("--disable-features=")
        )
        return arguments[0], set(disabled)

    if sys.platform == "darwin":
        assert course_browser.contexts, "macOS needs a ready renderer before the first test context"
        startup = course_browser.contexts[0].pages[0]
        assert startup.url == "about:blank"
        assert startup.evaluate("document.readyState") == "complete"
    executable, actual = flags(course_browser)
    with course_browser.new_context() as context:
        assert not context.pages
        windows = context.new_page().evaluate("navigator.platform") == "Win32"
    with course_browser.browser_type.launch(
        executable_path=executable, headless=True, args=["--enable-automation"]
    ) as baseline:
        _, expected = flags(baseline)
    if windows:
        expected.add("TcpPortRandomizationWin")
    assert actual == expected
