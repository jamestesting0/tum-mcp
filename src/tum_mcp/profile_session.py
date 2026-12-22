import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from typing import Final

from filelock import Timeout
from playwright._impl._errors import TargetClosedError
from playwright.sync_api import BrowserContext, BrowserType, Error, sync_playwright

from tum_mcp.browser_profiles import profile_lock
from tum_mcp.moodle.browser_runtime import browser_driver
from tum_mcp.moodle.browsers import BrowserChoice, BrowserSetupError
from tum_mcp.profile_cookies import restore_cookies, retain_cookies
from tum_mcp.profile_paths import profile_root, protect_directory, windows_driver_path

_LOGIN_STORES: Final = ("Login Data", "Login Data For Account")
_COOKIE_STORES: Final = ("Cookies", "Network/Cookies")
_V10_PREFIX: Final = b"v10"
_V11_PREFIX: Final = b"v11"
_HAS_LOGIN_PREFIX: Final = "SELECT 1 FROM logins WHERE substr(password_value, 1, 3) = ? LIMIT 1"
_HAS_NOTE_PREFIX: Final = "SELECT 1 FROM password_notes WHERE substr(value, 1, 3) = ? LIMIT 1"
_HAS_COOKIE_PREFIX: Final = "SELECT 1 FROM cookies WHERE substr(encrypted_value, 1, 3) = ? LIMIT 1"
_DELETE_V10_SYNC_METADATA: Final = (
    "DELETE FROM sync_entities_metadata WHERE storage_key IN "
    "(SELECT id FROM logins WHERE substr(password_value, 1, 3) = ?)"
)


def _safe_profile_file(profile_dir: Path, relative: str) -> Path | None:
    current = profile_dir
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink():
            return None
    return current if current.is_file() else None


def _query_has_prefix(path: Path, query: str, prefix: bytes) -> bool:
    try:
        with closing(
            sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=2.0)
        ) as connection:
            return connection.execute(query, (prefix,)).fetchone() is not None
    except (sqlite3.Error, OSError):
        return False


def repair_macos_login_stores(profile_dir: Path) -> bool:
    """Remove legacy macOS v10 password rows once the profile uses Chromium's v11 key.

    Chromium on macOS enables `KeychainKeyProviderUserDataDirProtection` for custom
    `--user-data-dir` profiles, encrypting new entries with a separate `v11` key while
    marking the legacy `v10` key as temporarily unavailable. Any leftover `v10` row in
    `Login Data` then makes `LoginDatabase::GetAllLogins()` abort the entire store as a
    service failure, hiding every newly saved `v11` password too.
    """
    if profile_dir.is_symlink() or not profile_dir.is_dir():
        return False
    login_dbs = tuple(
        path for name in _LOGIN_STORES if (path := _safe_profile_file(profile_dir, name))
    )
    if not login_dbs:
        return False
    poisoned = tuple(
        db
        for db in login_dbs
        if _query_has_prefix(db, _HAS_LOGIN_PREFIX, _V10_PREFIX)
        or _query_has_prefix(db, _HAS_NOTE_PREFIX, _V10_PREFIX)
    )
    if not poisoned:
        return False
    cookie_dbs = tuple(
        path for name in _COOKIE_STORES if (path := _safe_profile_file(profile_dir, name))
    )
    uses_v11 = any(
        _query_has_prefix(db, _HAS_LOGIN_PREFIX, _V11_PREFIX) for db in login_dbs
    ) or any(_query_has_prefix(db, _HAS_COOKIE_PREFIX, _V11_PREFIX) for db in cookie_dbs)
    if not uses_v11:
        return False
    repaired = False
    for db in poisoned:
        try:
            with closing(sqlite3.connect(db, timeout=2.0)) as connection:
                _ = connection.execute("PRAGMA foreign_keys = ON")
                tables = {
                    str(name)
                    for (name,) in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                with connection:
                    if "sync_entities_metadata" in tables and "logins" in tables:
                        _ = connection.execute(_DELETE_V10_SYNC_METADATA, (_V10_PREFIX,))
                    if "logins" in tables:
                        cursor = connection.execute(
                            "DELETE FROM logins WHERE substr(password_value, 1, 3) = ?",
                            (_V10_PREFIX,),
                        )
                        repaired = repaired or cursor.rowcount > 0
                    if "password_notes" in tables:
                        cursor = connection.execute(
                            "DELETE FROM password_notes WHERE substr(value, 1, 3) = ?",
                            (_V10_PREFIX,),
                        )
                        repaired = repaired or cursor.rowcount > 0
        except (sqlite3.Error, OSError):
            continue
    return repaired


def _wait_for_windows_to_close(context: BrowserContext) -> None:
    while pages := context.pages:
        page = pages[0]
        try:
            _ = page.wait_for_event("close", timeout=0)
        except TargetClosedError:
            if (
                context.browser is None
                or not context.browser.is_connected()
                or page in context.pages
            ):
                return


@contextmanager
def login_context(
    engine: BrowserType,
    browser: BrowserChoice,
    *,
    headless: bool = False,
    on_launch: Callable[[], None] | None = None,
    manual_sign_in: Callable[[], bool] | None = None,
) -> Iterator[BrowserContext]:
    """Open a one-time window or a saved profile; `on_launch` runs once a saved profile has
    launched, before its campus cookies are restored."""
    profile = browser.profile
    if profile is None:
        context = engine.launch_persistent_context(
            user_data_dir="",
            executable_path=browser.executable,
            headless=headless,
            # Keep one-time login a regular window without Chromium's automation infobar.
            ignore_default_args=["--enable-automation"],
        )
        try:
            yield context
        finally:
            context.close()
        return
    root = profile_root(browser)
    if not root.is_dir():
        raise BrowserSetupError(
            "Saved browser profile is missing. Set it up again or use temporary."
        )
    try:
        with profile_lock(browser):
            protect_directory(browser, root)
            profile_dir = root / profile.directory
            if sys.platform == "darwin" and not browser.windows_host:
                _ = repair_macos_login_stores(profile_dir)
            context = engine.launch_persistent_context(
                user_data_dir=windows_driver_path(profile.root)
                if browser.windows_host
                else profile.root,
                executable_path=browser.executable,
                headless=headless,
                args=[f"--profile-directory={profile.directory}"],
                # Saved profiles keep the real keychain, sync and extensions such as a
                # password manager.
                ignore_default_args=[
                    "--enable-automation",
                    "--password-store=basic",
                    "--use-mock-keychain",
                    "--disable-sync",
                    "--disable-extensions",
                ],
            )
            try:
                if on_launch is not None:
                    on_launch()
                restore_cookies(context, profile)
                try:
                    yield context
                finally:
                    with suppress(TargetClosedError):
                        if context.browser is not None and context.browser.is_connected():
                            retain_cookies(context, profile)
                if manual_sign_in is not None and manual_sign_in():
                    _wait_for_windows_to_close(context)
            finally:
                with suppress(TargetClosedError):
                    context.close()
                if sys.platform == "darwin" and not browser.windows_host:
                    _ = repair_macos_login_stores(profile_dir)
    except Timeout:
        raise BrowserSetupError("Saved browser profile is in use. Close it and retry.") from None
    except Error:
        raise BrowserSetupError(
            "Saved browser could not complete login. Close other windows using this profile "
            "and retry."
        ) from None


def open_profile(browser: BrowserChoice) -> None:
    if browser.profile is None:
        raise BrowserSetupError("Choose a saved profile to open.")
    with browser_driver(browser), sync_playwright() as driver:
        with login_context(driver.chromium, browser) as context:
            if not context.pages:
                context.new_page()
            _wait_for_windows_to_close(context)
