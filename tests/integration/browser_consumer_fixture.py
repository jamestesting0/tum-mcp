# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
# Run through: npm run test:consumer -- /path/to/package.tgz
# The controller supplies the isolated, installed backend interpreter.
"""Owned-browser verification with synthetic data and no live campus requests."""

import json
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypedDict
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import (
    Browser,
    BrowserContext,
    BrowserType,
    Error,
    Route,
    expect,
    sync_playwright,
)
from study_browser_fixture import study_website

from tum_mcp.browser_profiles import create_profile, remove_profile
from tum_mcp.connect import ServiceChoice
from tum_mcp.moodle.auth import Cookie, Session, SessionStore
from tum_mcp.moodle.browser_runtime import browser_driver, launch_loopback_browser
from tum_mcp.moodle.browsers import BrowserChoice, BrowserSetupError, discover_browsers, is_wsl
from tum_mcp.moodle.config import Paths
from tum_mcp.moodle.secret_files import local_cipher
from tum_mcp.profile_cookies import ProfileCookies, cookie_file
from tum_mcp.profile_logout import clear_campus_signins
from tum_mcp.profile_session import login_context

HTML = """<!doctype html><title>Synthetic local sign-in</title>
<button onclick="document.cookie='MoodleSession=synthetic-browser-only; path=/; secure';
document.querySelector('output').textContent='Signed in';">Sign in fixture</button>
<output></output>"""


def fixture(route: Route) -> None:
    assert route.request.url.startswith("https://fixture.invalid/")
    route.fulfill(status=200, content_type="text/html", body=HTML)


class SmokeEvidence(TypedDict):
    passed: bool
    views: list[str]
    widths: list[int]


@contextmanager
def synthetic_browser_keychain() -> Iterator[None]:
    if sys.platform != "darwin":
        yield
        return
    original = BrowserType.launch_persistent_context

    def launch(engine: BrowserType, user_data_dir: str | Path, **options) -> BrowserContext:
        options["ignore_default_args"] = [
            flag
            for flag in options.get("ignore_default_args", [])
            if flag not in {"--password-store=basic", "--use-mock-keychain"}
        ]
        return original(engine, user_data_dir, **options)

    with patch.object(BrowserType, "launch_persistent_context", launch):
        yield


@synthetic_browser_keychain()
def saved_profile_journey(engine: BrowserType, choice: BrowserChoice) -> None:
    saved = create_profile(choice, "Synthetic profile")
    assert saved.profile is not None
    try:
        with login_context(engine, saved, headless=True) as context:
            context.add_cookies(
                [
                    {
                        "name": "session",
                        "value": "synthetic-only",
                        "domain": "www.moodle.tum.de",
                        "path": "/",
                        "secure": True,
                    },
                    {
                        "name": "unrelated",
                        "value": "never-copy-this",
                        "domain": "unrelated.invalid",
                        "path": "/",
                        "secure": True,
                    },
                    {
                        "name": "artemis",
                        "value": "synthetic-other-service",
                        "domain": "artemis.tum.de",
                        "path": "/",
                        "secure": True,
                    },
                    {
                        "name": "sso",
                        "value": "synthetic-shared-signin",
                        "domain": ".tum.de",
                        "path": "/",
                        "secure": True,
                    },
                ]
            )
        encrypted = cookie_file(saved.profile).read_bytes()
        assert b"synthetic-only" not in encrypted and b"never-copy-this" not in encrypted
        retained = ProfileCookies.model_validate_json(
            local_cipher(cookie_file(saved.profile).parent).decrypt(encrypted)
        )
        assert {(cookie.name, cookie.domain) for cookie in retained.cookies} == {
            ("session", "www.moodle.tum.de"),
            ("artemis", "artemis.tum.de"),
            ("sso", ".tum.de"),
        }
        with login_context(engine, saved, headless=True) as context:
            cookies = context.cookies("https://www.moodle.tum.de/")
            assert {(cookie["name"], cookie["value"]) for cookie in cookies} == {
                ("session", "synthetic-only"),
                ("sso", "synthetic-shared-signin"),
            }
            clear_campus_signins(context, (ServiceChoice.MOODLE,))
        with login_context(engine, saved, headless=True) as context:
            assert context.cookies("https://www.moodle.tum.de/") == []
            assert [
                (item["name"], item["value"]) for item in context.cookies("https://artemis.tum.de/")
            ] == [("artemis", "synthetic-other-service")]
        with login_context(engine, choice, headless=True) as context:
            assert context.browser is not None
            session = context.browser.new_browser_cdp_session()
            try:
                assert session.send("Target.getBrowserContexts")["browserContextIds"] == []
                try:
                    session.send("Browser.getBrowserCommandLine")
                except Error as error:
                    assert "--enable-automation" in str(error)
                else:
                    raise AssertionError("One-time login launched with --enable-automation.")
            finally:
                session.detach()
            assert context.cookies("https://www.moodle.tum.de/") == []
    except BrowserSetupError as error:
        raise AssertionError(
            "Synthetic saved-profile journey failed: " + error.message
        ) from error.__context__
    finally:
        remove_profile(saved)
    assert not cookie_file(saved.profile).exists()


def study_smoke(browser: Browser, site: Path, unit: str) -> SmokeEvidence:
    """Check installed assets and native UI without repeating long learning journeys."""
    from tum_mcp.course.app.build import TEMPLATE_FILES

    errors: list[str] = []
    missing: list[str] = []

    def serve(route: Route) -> None:
        url = urlsplit(route.request.url)
        assert url.netloc == "study.invalid"
        if url.path == "/_study/comments" or url.path.startswith("/_study/agent/"):
            route.fulfill(status=404, content_type="application/json", body='{"error":"Static QA"}')
            return
        assert url.path.startswith("/course/")
        name = url.path.removeprefix("/course/") or "index.html"
        if name == "videos/index.json":
            route.fulfill(content_type="application/json", body='{"videos":{}}')
            return
        if name == "audio/index.json":
            route.fulfill(content_type="application/json", body='{"tracks":[]}')
            return
        assert name in {*TEMPLATE_FILES, "data.mjs"}
        asset = site / name
        if not asset.is_file():
            missing.append(name)
            route.fulfill(status=404, body="Missing compiled asset")
            return
        mime = {".html": "text/html", ".css": "text/css", ".woff2": "font/woff2"}.get(
            asset.suffix, "text/javascript"
        )
        route.fulfill(content_type=mime, body=asset.read_bytes())

    for width in (390, 1440):
        context = browser.new_context(
            viewport={"width": width, "height": 900}, color_scheme="light"
        )
        try:
            context.set_default_timeout(5000)
            context.route("**/*", serve)
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"https://study.invalid/course/#{unit}/content")
            assert not missing, missing
            expect(page.locator(".unit-header h1")).to_be_visible()
            page.get_by_role("tab", name="Flashcards", exact=False).click()
            expect(page.get_by_role("tab", name="Flashcards", exact=False)).to_have_attribute(
                "aria-selected", "true"
            )
            page.locator(".flashcard").click()
            page.locator('[data-card-action="got"]').click()
            page.reload()
            page.locator(".flashcard").click()
            expect(page.locator('[data-card-action="got"]')).to_have_attribute(
                "aria-pressed", "true"
            )
            page.get_by_role("tab", name="Practice", exact=False).click()
            expect(page.get_by_role("button", name="Check", exact=True)).to_be_visible()
            if width < 800:
                page.get_by_role("button", name="Expand course outline", exact=True).click()
            page.get_by_role("button", name="Use dark theme", exact=True).click()
            expect(page.locator("html")).to_have_attribute("data-theme", "dark")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not missing, missing
            assert not errors, errors
        finally:
            context.close()
    return {"passed": True, "views": ["content", "flashcards", "practice"], "widths": [390, 1440]}


def main() -> None:
    assert os.environ.get("TUM_MOODLE_DATA_DIR"), (
        "Consumer QA requires TUM_MOODLE_DATA_DIR pointing to a disposable data directory."
    )
    from tum_mcp.course.project.paths import app_path

    journeys = os.environ.get("TUM_MCP_STUDY_BROWSER_JOURNEYS", "all")
    assert journeys in {"all", "primary"}, "Study browser journeys must be all or primary."
    browsers = discover_browsers()
    assert browsers, "No Chromium browser was found for the requested integration check."
    results = []
    for index, choice in enumerate(browsers):
        print(f"Verifying owned browser: {choice.label}", file=sys.stderr, flush=True)
        with browser_driver(choice), sync_playwright() as playwright:
            saved_profile_journey(playwright.chromium, choice)
            browser = launch_loopback_browser(playwright.chromium, choice)
            try:
                context = browser.new_context()
                context.route("**/*", fixture)
                page = context.new_page()
                page.goto("https://fixture.invalid/")
                page.get_by_role("button", name="Sign in fixture").click()
                assert page.locator("output").inner_text() == "Signed in"
                platform = page.evaluate("navigator.platform")
                if choice.windows_host:
                    assert platform == "Win32", "WSL sign-in did not run in a Windows browser."
                cdp = context.new_cdp_session(page)
                arguments = cdp.send("Browser.getBrowserCommandLine")["arguments"]
                assert "--remote-debugging-pipe" in arguments
                assert not any(value.startswith("--remote-debugging-port") for value in arguments)
                disabled = next(
                    value.partition("=")[2].split(",")
                    for value in reversed(arguments)
                    if value.startswith("--disable-features=")
                )
                assert ("TcpPortRandomizationWin" in disabled) == (platform == "Win32")
                # Cookie writes cross renderer/network processes. Observe their
                # completion instead of racing the CDP snapshot after the click.
                deadline = time.monotonic() + 5
                while True:
                    cookies = [
                        Cookie.model_validate(cookie)
                        for cookie in context.cookies("https://fixture.invalid/")
                    ]
                    if cookies or time.monotonic() >= deadline:
                        break
                    page.wait_for_timeout(50)
                assert len(cookies) == 1 and cookies[0].value == "synthetic-browser-only"
                store = SessionStore(Paths.default(), storage="file")
                store.save(
                    Session(
                        generation=store.begin_login(), cookies=cookies, verified_at=time.time()
                    )
                )
                assert b"synthetic-browser-only" not in store.file("session.enc").read_bytes()
                assert store.load().cookies[0].value == "synthetic-browser-only"
                store.logout()
                full_journey = journeys == "all" or index == 0
                started = time.monotonic()
                if full_journey:
                    study = study_website(browser)
                else:
                    project = Path(os.environ["TUM_MCP_STUDY_QA_PROJECT"])
                    site = app_path(project, "index.html").parent
                    study = study_smoke(browser, site, "components")
                results.append(
                    {
                        "browser": choice.name,
                        "windowsHost": choice.windows_host,
                        "platform": platform,
                        "pipeTransport": True,
                        "encryptedSession": True,
                        "savedProfile": True,
                        "studyWebsite": study,
                        "studyCoverage": "full" if full_journey else "smoke",
                        "studySeconds": round(time.monotonic() - started, 3),
                    }
                )
            finally:
                browser.close()
    print(json.dumps({"wsl": is_wsl(), "browsers": results, "liveCampusRequests": False}))


if __name__ == "__main__":
    main()
