import time
from typing import assert_never

import anyio
from filelock import FileLock, Timeout
from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

from tum_mcp.browser_profiles import remembered_profile
from tum_mcp.moodle.auth import Cookie, LoginProgress, Session, SessionStore
from tum_mcp.moodle.browser_runtime import browser_driver
from tum_mcp.moodle.browsers import BrowserSetupError, discover_browsers
from tum_mcp.moodle.config import BASE_URL, Paths
from tum_mcp.moodle.errors import ErrorCode, MoodleError
from tum_mcp.profile_session import login_context


async def login(paths: Paths) -> None:
    store = SessionStore(paths)
    try:
        with FileLock(paths.file("login.lock"), timeout=0):
            await _login(store)
    except Timeout:
        raise MoodleError(ErrorCode.SETUP_REQUIRED, "A login window is already open.") from None


async def _login(store: SessionStore) -> None:
    generation = store.begin_login()
    started = time.time()
    progress = LoginProgress(operation_id=generation, state="authenticating", started_at=started)
    store.set_progress(progress)
    try:
        await anyio.to_thread.run_sync(_sign_in, store, progress)
    except (MoodleError, BrowserSetupError, TimeoutError, BrowserError) as error:
        match error:
            case MoodleError() | BrowserSetupError():
                message = error.message
            case TimeoutError():
                message = "Sign-in timed out. Run moodle_login to try again."
            case BrowserError():
                message = (
                    "The browser closed or could not start. Install a Chromium browser if missing, "
                    "then retry sign-in."
                )
            case unreachable:
                assert_never(unreachable)
        store.set_progress(progress.model_copy(update={"state": "failed", "message": message}))
        raise MoodleError(ErrorCode.AUTH_REQUIRED, message) from None


def _sign_in(store: SessionStore, progress: LoginProgress) -> None:
    generation = progress.operation_id
    available = discover_browsers()
    if not available:
        raise BrowserSetupError("Install a Chromium browser, then retry local sign-in.")
    # The saved profile chosen at the last tum-mcp login, under the same lock; else one-time.
    selected = remembered_profile(available) or available[0]
    with browser_driver(selected), sync_playwright() as playwright:
        waited_for_login = False
        with login_context(
            playwright.chromium, selected, manual_sign_in=lambda: waited_for_login
        ) as context:
            page = next(iter(context.pages), None) or context.new_page()
            page.goto(BASE_URL, wait_until="domcontentloaded")
            deadline = time.monotonic() + 600
            while page.locator('a[href*="/login/logout.php"]').count() == 0:
                if store.generation() != generation:
                    raise MoodleError(ErrorCode.SESSION_EXPIRED, "Login was cancelled.")
                if time.monotonic() >= deadline:
                    raise TimeoutError
                waited_for_login = True
                page.wait_for_timeout(1000)
            response = context.request.get(f"{BASE_URL}/my/courses.php")
            if response.status != 200 or "logout.php" not in response.text():
                raise MoodleError(ErrorCode.AUTH_REQUIRED, "Could not verify Moodle sign-in.")
            cookies = [
                Cookie.model_validate(cookie)
                for cookie in context.cookies(BASE_URL)
                if cookie["domain"].lstrip(".") in {"moodle.tum.de", "www.moodle.tum.de"}
            ]
            if not cookies:
                raise MoodleError(ErrorCode.AUTH_REQUIRED, "No Moodle session was established.")
            store.save(Session(generation=generation, cookies=cookies, verified_at=time.time()))
            store.set_progress(progress.model_copy(update={"state": "connected"}))
