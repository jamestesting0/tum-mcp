"""Contents must follow the current page even when an old view still has queued work."""

import os

import pytest
import test_exercise_browser as fixtures
from playwright.sync_api import Browser, expect

exercise_url = fixtures.exercise_url

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)


def test_queued_contents_refresh_cannot_close_the_next_pages_outline(
    course_browser: Browser, exercise_url: str
) -> None:
    context = course_browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page = context.new_page()
        page.set_default_timeout(10000)
        _ = page.goto(exercise_url + "#bfs/content", timeout=10000)
        outline = page.locator(".page-outline")
        expect(outline).to_be_visible()
        tab = page.get_by_role("tab", name="Flashcards · 3", exact=True).element_handle()
        link = page.get_by_role("link", name="Go deep, then return", exact=True).element_handle()
        stale_refresh = page.evaluate_handle(
            """async ([tab, link]) => {
                const outline = document.querySelector('.page-outline');
                const request = window.requestAnimationFrame;
                let refresh;
                window.requestAnimationFrame = callback => {
                    if (callback.name !== 'refresh') return request(callback);
                    refresh = callback;
                    return 0;
                };
                try {
                    tab.click();
                    await Promise.resolve();
                } finally {
                    window.requestAnimationFrame = request;
                }
                if (!refresh) throw new Error('The tab did not queue an outline refresh');
                link.click();
                return { outline, refresh };
            }""",
            [tab, link],
        )
        expect(page.get_by_role("heading", name="Go deep, then return", exact=True)).to_be_visible()
        expect(outline).to_be_visible()
        assert stale_refresh.evaluate("({ outline }) => !outline.isConnected")
        stale_refresh.evaluate("({ refresh }) => refresh(performance.now())")
        expect(outline).to_be_visible()
        expect(page.locator(".contents-toggle")).to_have_attribute("aria-expanded", "true")
        expect(outline).to_contain_text("Two orders, two behaviors")
    finally:
        context.close()


def test_course_routes_hide_hover_urls_and_preserve_link_actions(
    course_browser: Browser, exercise_url: str
) -> None:
    context = course_browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page = context.new_page()
        page.goto(exercise_url + "#bfs/content")
        page.get_by_role("button", name="Hide contents", exact=True).click()
        toggle = page.get_by_role("button", name="Show contents", exact=True)
        toggle.hover()
        expect(toggle).to_have_attribute("aria-expanded", "false")
        link = page.get_by_role("link", name="Go deep, then return", exact=True)
        link.hover()
        expect(page.locator("body [title], body svg title, a[href^='#']")).to_have_count(0)
        expect(page.locator("a[data-route][href]")).to_have_count(0)
        route = link.get_attribute("data-route")
        assert route and route.startswith("#")
        for gesture in ({"modifiers": ["ControlOrMeta"]}, {"button": "middle"}):
            with context.expect_page(timeout=10000) as tab:
                link.click(**gesture)
            expect(tab.value).to_have_url(exercise_url + route)
            tab.value.close()
            expect(page).to_have_url(exercise_url + "#bfs/content")
        link.press("Enter")
        expect(page).to_have_url(exercise_url + route)
        expect(page.get_by_role("heading", name="Go deep, then return", exact=True)).to_be_visible()
        page.go_back()
        expect(page).to_have_url(exercise_url + "#bfs/content")
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        page.locator(".sidebar .unit-link[aria-current=page]").hover()
        expect(page.locator("body [title], body svg title, a[href^='#']")).to_have_count(0)
        expect(page.locator("a[data-route][href]")).to_have_count(0)
    finally:
        context.close()


@pytest.mark.parametrize("width", [390, 1440])
def test_contents_only_appears_with_two_visible_destinations(
    course_browser: Browser, exercise_url: str, width: int
) -> None:
    with course_browser.new_context(viewport={"width": width, "height": 900}) as context:
        page = context.new_page()
        page.goto(exercise_url + "#bfs/flashcards")
        toggle = page.locator(".contents-toggle")
        outline = page.locator(".page-outline")
        expect(page.locator("#panel-flashcards")).to_be_visible()
        expect(outline.locator("a")).to_have_count(0)
        expect(toggle).to_be_hidden(timeout=1000)
        expect(page.locator("html")).to_have_attribute("data-contents", "closed")

        page.locator("#tab-content").click()
        expect(toggle).to_be_visible()
        if width < 1200:
            toggle.click()
        expect(outline).to_be_visible()
        assert outline.get_by_role("link").count() >= 2

        page.locator("#tab-flashcards").press("Enter")
        expect(toggle).to_be_hidden()
        expect(outline).to_be_hidden()
        page.locator("#panel-flashcards").evaluate(
            """panel => {
                const heading = document.createElement('h2');
                heading.textContent = 'Only section';
                panel.append(heading);
            }"""
        )
        expect(outline.locator("a")).to_have_count(1)
        expect(toggle).to_be_hidden()
        page.locator("#tab-content").press("Enter")
        expect(toggle).to_be_visible()
        expect(toggle).to_have_attribute("aria-expanded", "true" if width >= 1200 else "false")
