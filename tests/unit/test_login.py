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
    engine.launch.assert_called_once_with(executable_path="chrome", headless=False)
    engine.launch_persistent_context.assert_not_called()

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
    assert {"--disable-sync", "--disable-extensions"} <= set(launch["ignore_default_args"])
    assert engine.launch.call_count == 1
