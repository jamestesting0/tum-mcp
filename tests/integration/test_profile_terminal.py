import os
from pathlib import Path

import pytest
from test_cli_terminal import run_selector

from tum_mcp.browser_profiles import create_profile, read_preferences, remember_browser
from tum_mcp.moodle.browsers import BrowserChoice

pytestmark = pytest.mark.skipif(os.name == "nt", reason="PTY keyboard QA uses POSIX terminal APIs.")


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("terminal", ["xterm-256color", "dumb"])
def test_enter_uses_the_last_profile_or_saves_one_for_the_last_browser(
    tmp_path: Path,
    terminal: str,
    saved: bool,
) -> None:
    browser = BrowserChoice("Second browser", "second")
    selected = create_profile(browser, "Study") if saved else browser
    remember_browser(selected)
    code, output = run_selector(
        tmp_path, b"1\n" if terminal == "dumb" else b" \r", browser_keys=b"\r", terminal=terminal
    )
    assert code == 0, output
    assert "BROWSER=second" in output
    (profile,) = read_preferences().profiles
    if saved:
        assert "Second browser (Study)" in output and profile == selected.profile
    else:
        assert "Second browser - saved profile (recommended)" in output
        assert profile.executable == "second" and profile.name == "TUM"
    assert "PROFILE=" + profile.id in output
