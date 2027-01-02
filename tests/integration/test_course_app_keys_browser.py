"""Pagers follow the arrow keys while focus is inside them, but never steal them from a field."""

import json
import os
import re
import shutil
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from threading import Thread

import pytest
from documents import content_file
from playwright.sync_api import Browser, expect

from tum_mcp.course.app.build import build
from tum_mcp.course.app.preview import Handler, PreviewServer

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)


@pytest.fixture(scope="module")
def example_url(tmp_path_factory: pytest.TempPathFactory, built_demo: Path) -> Iterator[str]:
    root = Path(shutil.copytree(built_demo, tmp_path_factory.mktemp("keys-example") / "example"))
    # A second practice question, so there is a next one to page to.
    path = content_file(root, "study")
    content = json.loads(path.read_text(encoding="utf-8"))
    question = content["units"][0]["questions"][0]
    first = content["units"][0]["blocks"][0]
    first["key"] = first.get("key") or "method"
    question["recall"] = [
        {"block": first["key"], "label": "Overview", "cue": "What is being compared?"},
        {"block": "invariant", "label": "Invariant", "cue": "Which property must hold throughout?"},
    ]
    legacy = {**question, "key": "older-item"}
    del legacy["recall"]
    content["units"][0]["questions"].append(legacy)
    numeric = {
        **question,
        "key": "count-levels",
        "prompt": "How many levels appear in the worked example using inline notation?",
        "answer": {"kind": "numeric", "answer": "3", "feedback": "Include the root."},
    }
    del numeric["options"], numeric["correct"], numeric["recall"]
    content["units"][0]["questions"].append(numeric)
    path.write_text(json.dumps(content), encoding="utf-8")
    build(root, publish=False)
    with PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(root / "app"))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_practice_and_guides_page_with_arrow_keys(
    course_browser: Browser, example_url: str
) -> None:
    page = course_browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(example_url + "#study/components/practice")
    count = page.locator("main p.small", has_text="Question").first
    expect(count).to_contain_text("Question 1 of")
    # No click first: the arrows page as soon as practice is shown.
    page.keyboard.press("ArrowRight")
    expect(count).to_contain_text("Question 2 of")
    # On a radio button Down still chooses the next option; Left pages.
    radios = page.locator(".practice-question input[type=radio]")
    radios.first.check()
    page.keyboard.press("ArrowDown")
    expect(radios.nth(1)).to_be_checked()
    expect(count).to_contain_text("Question 2 of")
    page.keyboard.press("ArrowLeft")
    expect(count).to_contain_text("Question 1 of")
    page.goto(example_url + "#exercises/preview/controls")
    page.locator(".segment", has_text="Guide").first.click()
    step = page.locator(".step-count").first
    expect(step).to_have_text("Step 1 of 5")
    # Right after opening the Guide, its steps follow the arrows.
    page.keyboard.press("ArrowRight")
    expect(step).to_have_text("Step 2 of 5")
    # Paging by key leaves focus where it was, so no step button shows as pressed.
    assert page.evaluate("() => !document.activeElement.closest('.step-navigation')")
    # With focus back on the page, the guide last used still follows them.
    page.locator("main h1").click()
    page.keyboard.press("ArrowRight")
    expect(step).to_have_text("Step 3 of 5")
    page.close()


def test_recall_opens_the_whole_section_with_one_citation(
    course_browser: Browser, example_url: str
) -> None:
    page = course_browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(example_url + "#study/components/content")
    expect(page.locator("main h1")).to_be_visible()
    # A titled block followed by untitled ones (its formula, figure or derivation).
    result = page.evaluate(
        """async () => {
          const { default: data } = await import('./data.mjs');
          const { openReference } = await import('./runtime/shell/reference-panel.mjs');
          const unit = data.units[0], blocks = unit.blocks;
          const start = blocks.findIndex(
            (b, i) => b.title && blocks[i + 1] && !blocks[i + 1].title);
          openReference(unit, blocks[start], document.body);
          const panel = document.querySelector('dialog.reference-panel');
          const opening = panel.querySelector(`.read-section[data-block-index="${start}"]`);
          return {
            bodies: panel.querySelectorAll('.block-body').length,
            source: panel.querySelectorAll('.reference-panel-header .source-note').length,
            all: blocks.every((block,i) => panel.querySelector(`[data-block-index="${i}"]`)),
            repeated: opening.querySelectorAll('.source-note').length,
          };
        }"""
    )
    page.close()
    assert result["bodies"] > 1
    # The panel's title cites the section, so its opening repeats no citation.
    assert result["source"] == 1 and result["all"]
    assert result["repeated"] == 0


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("route", ["#study/components/practice", "#revision?view=practice"])
def test_practice_recall_keeps_the_draft_and_route(
    course_browser: Browser, example_url: str, width: int, route: str
) -> None:
    with course_browser.new_page(viewport={"width": width, "height": 850}) as page:
        page.goto(example_url + route)
        radio = page.locator(".practice-question input[type=radio]").first
        radio.check()
        recall = page.get_by_role("button", name="Recall", exact=True)
        recall.click()
        panel = page.locator("dialog.reference-panel[open]")
        expect(panel).to_be_visible()
        expect(panel.locator("#reference-panel-title")).not_to_be_empty()
        expect(panel.get_by_role("link", name="Open in Lessons")).to_have_attribute(
            "data-route", re.compile("#.+/content")
        )
        expect(panel.locator(".passage-cue")).to_have_text("What is being compared?")
        panel.get_by_role("button", name="Invariant", exact=True).click()
        expect(panel.locator(".passage-cue")).to_have_text("Which property must hold throughout?")
        expect(panel.locator("a[data-route]").last).to_have_attribute(
            "data-route", "#components/content/invariant"
        )
        panel.get_by_role("button", name="Overview", exact=True).click()
        expect(panel.locator(".passage-cue")).to_have_text("What is being compared?")
        assert panel.evaluate("(p) => p.scrollWidth <= p.clientWidth + 1")
        panel.get_by_role("button", name="Close", exact=True).click()
        expect(recall).to_be_focused()
        expect(radio).to_be_checked()
        expect(page.get_by_role("button", name="Check", exact=True)).to_be_enabled()
        assert page.url.endswith(route)
        if width == 1440:
            recall.click()
            page.get_by_role("button", name="Next question", exact=True).first.click()
            expect(panel).to_have_count(0)


def test_numeric_draft_and_perfect_score_survive_recall(
    course_browser: Browser, example_url: str
) -> None:
    with course_browser.new_page(viewport={"width": 1440, "height": 900}) as page:
        page.goto(example_url + "#study/components/practice")
        check = page.get_by_role("button", name="Check", exact=True)
        for _ in range(2):
            page.locator("label.option").filter(has_text=re.compile(r"^4$")).click()
            check.click()
            page.get_by_role("button", name="Next question", exact=True).last.click()
        answer = page.locator(".practice-question input:not([type=radio])")
        answer.fill("3")
        page.get_by_role("button", name="Recall", exact=True).click()
        # A legacy item has no authored guide. Both methods are visible in its stem.
        guide = page.get_by_role("group", name="Related passages")
        expect(guide.get_by_role("button")).to_have_text(["Inline notation", "Worked example"])
        page.locator("dialog.reference-panel").get_by_role(
            "button", name="Close", exact=True
        ).click()
        expect(answer).to_have_value("3")
        check.click()
        mark = page.locator("[data-study-progress=components].practice-complete")
        expect(mark.locator("svg")).to_be_visible()
        expect(mark.locator(".visually-hidden")).to_have_text("3 of 3 correct")


def test_recall_without_a_match_offers_an_index_not_a_guessed_answer(
    course_browser: Browser, example_url: str
) -> None:
    with course_browser.new_page(viewport={"width": 390, "height": 800}) as page:
        page.goto(example_url + "#study/components/practice")
        page.get_by_role("button", name="Next question", exact=True).first.click()
        page.get_by_role("button", name="Recall", exact=True).click()
        index = page.get_by_role("group", name="Lesson sections")
        expect(index).to_be_visible()
        expect(index.locator("[aria-pressed=true]")).to_have_count(0)
        index.get_by_role("button", name="Inline notation", exact=True).click()
        expect(page.locator("dialog.reference-panel h2")).to_have_text("Inline notation")
        expect(index).not_to_be_visible()
