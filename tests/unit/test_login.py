from pathlib import Path
from unittest.mock import MagicMock

import anyio
import pytest
from playwright.sync_api import Error as BrowserError

from tum_mcp import browser_profiles as profiles
from tum_mcp.moodle import login as login_module
from tum_mcp.moodle.auth import SessionStore
from tum_mcp.moodle.browsers import BrowserChoice
from tum_mcp.moodle.config import Paths
from tum_mcp.moodle.errors import MoodleError


@pytest.mark.parametrize(
    "scenario",
    [(BrowserError("internal browser details"), "browser"), (TimeoutError(), "timed out")],
)
def test_login_failure_is_actionable_and_keeps_browser_details_private(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: tuple[BrowserError | TimeoutError, str],
) -> None:
    failure, message = scenario
    context = MagicMock()
    context.__enter__.side_effect = failure
    monkeypatch.setattr(login_module, "sync_playwright", lambda: context)
    monkeypatch.setattr(
        login_module, "discover_browsers", lambda: (BrowserChoice("Synthetic", "unused"),)
    )
    paths = Paths(tmp_path)

    with pytest.raises(MoodleError, match=message):
        anyio.run(login_module.login, paths)

    status = SessionStore(paths).status()
    assert status["state"] == "AUTH_REQUIRED"
    assert message in status["message"]
    assert "internal browser details" not in status["message"]


def test_agent_login_opens_the_remembered_saved_profile_under_its_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a synthetic browser engine that never shows the signed-in Moodle page.
    chrome = BrowserChoice("Chrome", "chrome")
    engine = MagicMock()
    driver = MagicMock()
    driver.__enter__.return_value.chromium = engine
    monkeypatch.setattr(login_module, "sync_playwright", lambda: driver)
    monkeypatch.setattr(login_module, "discover_browsers", lambda: (chrome,))
    paths = Paths(tmp_path)

    # Without a remembered saved profile, the agent opens a one-time window.
    with pytest.raises(MoodleError, match="Could not verify"):
        anyio.run(login_module.login, paths)
    engine.launch_persistent_context.assert_called_once()
    temporary = engine.launch_persistent_context.call_args.kwargs
    assert temporary["user_data_dir"] == "" and temporary["executable_path"] == "chrome"
    assert not temporary["headless"]
    assert "--enable-automation" not in temporary.get("args", ())
    assert "--enable-automation" in temporary["ignore_default_args"]
    engine.launch_persistent_context.reset_mock()

    # A remembered saved profile in use elsewhere is never opened twice.
    saved = profiles.create_profile(chrome, "Study")
    profiles.remember_browser(saved)
    with profiles.profile_lock(saved), pytest.raises(MoodleError, match="in use"):
        anyio.run(login_module.login, paths)
    engine.launch_persistent_context.assert_not_called()

    # Once free, the agent opens that profile with sync and extensions available.
    with pytest.raises(MoodleError, match="Could not verify"):
        anyio.run(login_module.login, paths)
    launch = engine.launch_persistent_context.call_args.kwargs
    assert launch["user_data_dir"] == saved.profile.root
    assert "--enable-automation" not in launch.get("args", ())
    assert {
        "--enable-automation",
        "--disable-sync",
        "--disable-extensions",
        "--password-store=basic",
        "--use-mock-keychain",
    } <= set(launch["ignore_default_args"])
    engine.launch.assert_not_called()


def test_agent_can_use_the_saved_session_while_the_login_window_is_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MOODLE_SESSION_STORAGE", "file")
    chrome = BrowserChoice("Chrome", "chrome")
    profiles.remember_browser(profiles.create_profile(chrome, "Study"))
    driver = MagicMock()
    engine = driver.__enter__.return_value.chromium
    context = engine.launch_persistent_context.return_value
    page = MagicMock()
    context.pages = [page]
    page.locator.return_value.count.side_effect = [0, 1]
    context.request.get.return_value = MagicMock(status=200, **{"text.return_value": "logout.php"})
    context.cookies.return_value = [
        {"name": "session", "value": "synthetic-only", "domain": "www.moodle.tum.de"}
    ]
    monkeypatch.setattr(login_module, "sync_playwright", lambda: driver)
    monkeypatch.setattr(login_module, "discover_browsers", lambda: (chrome,))
    paths = Paths(tmp_path)

    def close_window(event: str, *, timeout: float) -> None:
        assert SessionStore(paths).status()["state"] == "SAVED_SESSION"
        assert event == "close" and timeout == 0
        context.pages = []

    page.wait_for_event.side_effect = close_window
    anyio.run(login_module.login, paths)
    page.wait_for_event.assert_called_once()
