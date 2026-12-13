import sys
from enum import Enum

import typer
from filelock import Timeout
from pydantic import ValidationError

from tum_mcp.browser_profiles import (
    BrowserPreferences,
    browser_choices,
    create_profile,
    read_preferences,
    remember_browser,
    remembered_profile,
    remove_profile,
    rename_profile,
)
from tum_mcp.commands.choices import choose
from tum_mcp.commands.terminal_input import numbered_input
from tum_mcp.commands.ui import heading, select_browser, terminal_console
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.browsers import BrowserChoice, BrowserSetupError, discover_browsers


class Action(Enum):
    OPEN = "open"
    CREATE = "create"
    SETUP = "setup"
    RENAME = "rename"
    REMOVE = "remove"
    DONE = "done"


def choose_login_browser(browsers: tuple[BrowserChoice, ...]) -> BrowserChoice:
    if not browsers:
        return select_browser(browsers)
    preferences = read_preferences()
    choices = browser_choices(browsers, preferences=preferences)
    saved = [item for item in choices if item.profile is not None]
    # The last used browser leads even when its remembered saved profile has gone missing.
    last = preferences.last_browser
    once = sorted(
        (item for item in choices if item.profile is None), key=lambda item: item.executable != last
    )
    # The remembered saved profile stays first. Otherwise the last or first browser's saved
    # profile is recommended first, created on choice when that browser has none yet.
    first: BrowserChoice | None = remembered_profile(
        browsers, preferences=preferences, choices=choices
    ) or next((item for item in saved if item.executable == once[0].executable), None)
    entries: list[tuple[BrowserChoice | Action, str]] = (
        [(first, first.login_label)]
        if first is not None
        else [(Action.CREATE, f"{once[0].label} - saved profile (recommended)")]
    )
    entries.extend((item, item.login_label) for item in saved if item != first)
    entries.extend((item, f"{item.label} (one-time)") for item in once)
    entries.append((Action.SETUP, "Set up a saved profile…"))
    selected = choose("Choose browser", tuple(entries))
    match selected:
        case BrowserChoice():
            browser = selected
        case Action.CREATE:
            browser = create_profile(once[0], "TUM")
        case Action.SETUP:
            browser = setup_profile(browsers, preferences=preferences)
        case _:
            raise BrowserSetupError("Choose a browser or set up a saved profile.")
    remember_browser(browser)
    return browser


def profile_name(default: str) -> str:
    name = numbered_input(f"Profile name [{default}]: ").strip() or default
    if len(name) > 80:
        raise BrowserSetupError("Profile names must contain at most 80 characters.")
    return name


def setup_profile(
    browsers: tuple[BrowserChoice, ...], *, preferences: BrowserPreferences | None = None
) -> BrowserChoice:
    last = (preferences if preferences is not None else read_preferences()).last_browser
    browser = select_browser(tuple(sorted(browsers, key=lambda item: item.executable != last)))
    return create_profile(browser, profile_name(browser.name))


def manage_browsers() -> None:
    """Set up, open, rename or remove saved browser profiles."""
    if not sys.stdin.isatty():
        raise CampusError(
            Code.ACTION_REQUIRED, "Run tum-mcp manage browsers in your interactive terminal."
        )
    console = terminal_console()
    heading(console, "Browsers")
    try:
        browsers = discover_browsers()
        while True:
            preferences = read_preferences()
            saved = tuple(item.browser for item in preferences.profiles)
            available = {
                item.profile.id
                for item in browser_choices(browsers, preferences=preferences)
                if item.profile
            }
            entries: list[tuple[BrowserChoice | Action, str]] = [
                (
                    item,
                    item.login_label
                    + (" · browser not found" if item.profile.id not in available else ""),
                )
                for item in saved
            ]
            entries.extend(((Action.SETUP, "Set up a saved profile…"), (Action.DONE, "Done")))
            selected = choose("Saved browsers", tuple(entries))
            match selected:
                case Action.DONE:
                    return
                case Action.SETUP:
                    if not browsers:
                        select_browser(browsers)
                    remember_browser(setup_profile(browsers, preferences=preferences))
                    console.print("Profile saved. Run tum-mcp login to sign in with it.")
                case BrowserChoice(profile=profile) if profile is not None:
                    action = choose(
                        profile.name,
                        (
                            (Action.OPEN, "Open"),
                            (Action.RENAME, "Rename"),
                            (Action.REMOVE, "Remove"),
                        ),
                    )
                    if action == Action.OPEN:
                        from tum_mcp.profile_session import open_profile

                        console.print(
                            "Manage saved passwords in the browser's settings. "
                            "Close every window of this profile to return here."
                        )
                        open_profile(selected)
                    elif action == Action.RENAME:
                        rename_profile(selected, profile_name(profile.name))
                    else:
                        message = "Remove this profile and its saved browser data?"
                        if choose(message, ((False, "Cancel"), (True, "Remove"))):
                            remove_profile(selected)
                            console.print("Profile removed.")
                case _:
                    raise KeyboardInterrupt
    except (EOFError, KeyboardInterrupt):
        console.print("Cancelled.")
        raise typer.Exit(130) from None
    except Timeout:
        raise BrowserSetupError("Saved profile is in use. Close it and retry.") from None
    except ValidationError:
        raise BrowserSetupError(
            "Saved browser profile settings are invalid; run tum-mcp manage browsers "
            "to remove the profile, then set it up again."
        ) from None
