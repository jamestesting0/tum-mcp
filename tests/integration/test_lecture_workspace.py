"""Real local reading/navigation journeys for all prepared workspace subsets."""

import json
import os
import re
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from threading import Thread

import pytest
import test_lecture_build as lecture_fixtures
from documents import content_file
from playwright.sync_api import Browser, expect
from test_exercise_browser import switch_workspace

from tum_mcp.course.app.build import build
from tum_mcp.course.app.preview import Handler, PreviewServer

lecture_project = lecture_fixtures.lecture_project

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)


@pytest.fixture
def lecture_url(lecture_project: Path) -> Iterator[str]:
    path = content_file(lecture_project, "lectures")
    document = json.loads(path.read_text())
    document["lectures"][0]["notes"][0]["figure"] = {
        "kind": "figure",
        "alt": "Two possible terminal positions.",
        "sources": document["lectures"][0]["notes"][0]["sources"],
        "svg": (
            '<svg viewBox="0 0 240 100" fill="none" stroke="currentColor">'
            '<circle cx="60" cy="50" r="30"/><circle cx="180" cy="50" r="30"/></svg>'
        ),
    }
    path.write_text(json.dumps(document))
    build(lecture_project, publish=False)
    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(lecture_project / "app"))
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


@pytest.mark.parametrize("width,theme", [(390, "light"), (1440, "dark")])
def test_highlights_deep_links_thumbnails_and_workspace_return(
    course_browser: Browser, lecture_url: str, width: int, theme: str, tmp_path: Path
) -> None:
    context = course_browser.new_context(
        viewport={"width": width, "height": 844}, color_scheme=theme
    )
    errors, external = [], []
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "request",
        lambda request: (
            external.append(request.url) if not request.url.startswith(lecture_url) else None
        ),
    )
    try:
        page.goto(lecture_url + "#lectures")
        expect(page.get_by_role("heading", name="Lectures", exact=True)).to_be_visible()
        expect(page.locator(".topic-row .lecture-count")).to_have_text(
            "1 note \u00b7 2 highlights \u00b7 2 min of 10 min"
        )
        cover = page.locator(".topic-row img")
        expect(cover).to_be_visible(timeout=2000)
        directory = Path(os.environ.get("TUM_MCP_LECTURE_QA_PATH", str(tmp_path)))
        directory.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(directory / f"{width}-{theme}-list.png"))
        page.locator(".topic-row a").click()
        titles = [
            "Why first discovery gives a shortest path",
            "Mark a vertex when it enters the queue",
        ]
        expect(page.locator(".lecture-highlight h3")).to_have_text(titles)
        expect(page.locator(".lecture-note-text")).to_contain_text("both endpoints")
        figure = page.get_by_role("img", name="Two possible terminal positions.")
        expect(figure).to_be_visible()
        assert figure.locator("circle").count() == 2
        assert page.locator(".lecture-note img,.lecture-note .lecture-when").count() == 0
        assert "Keep in mind" not in page.locator("main").inner_text()
        # Each highlight shows its range and length; the frame opens the same moment.
        first = page.locator(".lecture-highlight").first
        time_link = first.locator(".lecture-when .lecture-time")
        expect(time_link).to_have_text("0:20\u20131:00")
        expect(first.locator(".lecture-when")).to_contain_text("40 s")
        assert time_link.get_attribute("href").endswith("?t=20")
        assert time_link.inner_text() in time_link.get_attribute("aria-label")
        thumb = first.locator(".lecture-thumb")
        assert thumb.get_attribute("href") == time_link.get_attribute("href")
        assert thumb.get_attribute("tabindex") == "-1"
        assert thumb.get_attribute("aria-hidden") == "true"
        page.wait_for_function(
            "() => [...document.querySelectorAll('.lecture-thumb img')]"
            ".every(image => image.complete && image.naturalWidth === 640)"
        )
        # Slide pages sit in the highlight's sources; the recording is the time link.
        first.locator(".citation summary").click()
        expect(first.locator(".citation[open] .citation-locator")).to_have_text("p. 2")
        page.keyboard.press("Escape")
        assert page.locator(".lecture-highlight").nth(1).locator(".citation").count() == 0
        page.evaluate("""async () => {
          document.activeElement.blur();
          window.scrollTo(0, 0);
          await new Promise(requestAnimationFrame);
        }""")
        page.screenshot(path=str(directory / f"{width}-{theme}-reading.png"), full_page=True)
        # Contents is docked on wide screens and opens over the page elsewhere.
        outline, title = page.locator(".page-outline"), titles[1]
        contents = page.locator(".contents-toggle")
        if width < 1200:
            expect(outline).to_be_hidden()
            contents.click()
        expect(contents).to_have_attribute("aria-expanded", "true")
        outline.get_by_role("link", name=title, exact=True).click()
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_focused()
        expect(outline.locator("[aria-current]")).to_have_text(title)
        if width < 1200:
            expect(outline).to_be_hidden()
        assert page.locator(".tabs,.home-reset,.review-toggle").count() == 0
        assert "AI-added" not in page.locator("main").inner_text()
        page.evaluate("location.hash = '#lectures/bfs-lecture/h-second'")
        expect(page.locator('[data-lecture-section="h-second"] h3')).to_be_focused()
        page.reload()
        expect(page.locator(".lecture-highlight").first).to_be_visible()
        switch_workspace(page, "Lessons")
        switch_workspace(page, "Exercises")
        switch_workspace(page, "Lectures")
        expect(page.locator(".lecture-highlight").first).to_be_visible()
        page.go_back()
        expect(page.get_by_role("heading", name="Exercises", exact=True)).to_be_visible()
        page.go_forward()
        expect(page.locator(".lecture-highlight").first).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert errors == external == []
    finally:
        context.close()


@pytest.mark.parametrize("kind", ["notes", "highlights", "empty"])
@pytest.mark.parametrize("width,theme", [(390, "light"), (1440, "dark")])
def test_notes_only_highlights_only_and_empty_selection(
    course_browser: Browser,
    lecture_url: str,
    lecture_project: Path,
    kind: str,
    width: int,
    theme: str,
    tmp_path: Path,
) -> None:
    path = content_file(lecture_project, "lectures")
    value = json.loads(path.read_bytes())
    lecture = value["lectures"][0]
    if kind == "notes":
        first = lecture["highlights"][0]
        lecture["notes"][0]["image"] = first["thumbnail"] | {"alt": "A path from A to B to C."}
        lecture["notes"][0]["evidence"] += first["evidence"]
        study_path = content_file(lecture_project, "study")
        study = json.loads(study_path.read_bytes())
        study["units"][0]["blocks"][0]["key"] = "first-block"
        study_path.write_text(json.dumps(study))
        lecture["notes"][0]["passage"] = {"unit": study["units"][0]["key"], "block": "first-block"}
    if kind != "notes":
        lecture["notes"] = []
    if kind != "highlights":
        lecture["highlights"] = []
    used = {key for item in lecture["notes"] + lecture["highlights"] for key in item["evidence"]}
    value["evidence"] = [item for item in value["evidence"] if item["key"] in used]
    path.write_text(json.dumps(value))
    build(lecture_project, publish=False)
    context = course_browser.new_context(
        viewport={"width": width, "height": 844}, color_scheme=theme
    )
    try:
        page = context.new_page()
        page.goto(lecture_url + "#lectures/bfs-lecture")
        expect(page.locator(".lecture-note")).to_have_count(1 if kind == "notes" else 0)
        expect(page.locator(".lecture-highlight")).to_have_count(2 if kind == "highlights" else 0)
        if kind == "notes":
            image = page.get_by_role("img", name="A path from A to B to C.")
            expect(image).to_be_visible()
            image.evaluate("image => image.decode()")
            assert page.locator(".lecture-when,.lecture-thumb").count() == 0
            page.locator(".lecture-note .citation summary").click()
            expect(page.locator(".lecture-note .lecture-time")).to_have_attribute(
                "href", "https://example.invalid/lectures/synthetic?t=20"
            )
            page.keyboard.press("Escape")
            # The note's moment and its Recall link read as one line.
            centers = page.locator(".lecture-note-foot").evaluate(
                """foot => [foot.querySelector('span').firstChild, foot.querySelector('button')]
                    .map(node => { const range = document.createRange();
                      range.selectNodeContents(node); const box = range.getBoundingClientRect();
                      return (box.top + box.bottom) / 2; })"""
            )
            assert abs(centers[0] - centers[1]) <= 1, centers
            page.evaluate("location.hash = '#lectures/bfs-lecture/n-adjacency'")
            expect(page.locator(".lecture-note")).to_be_focused()
        elif kind == "empty":
            # A lecture without additions still shows where each topic was taught.
            expect(page.get_by_role("heading", name="Shortest paths by layers")).to_be_visible()
            expect(page.locator(".lecture-chapter-time a")).to_have_attribute(
                "href", "https://example.invalid/lectures/synthetic?t=0"
            )
            chapter = page.locator(".lecture-chapter")
            assert chapter.evaluate("el => el.getBoundingClientRect().height") <= 88
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        folder = Path(os.environ.get("TUM_MCP_LECTURE_QA_PATH", str(tmp_path)))
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(folder / f"{kind}-{width}-{theme}.png"), full_page=True)
    finally:
        context.close()


@pytest.mark.parametrize(
    "selected",
    [
        ("study",),
        ("exercises",),
        ("lectures",),
        ("study", "exercises"),
        ("study", "lectures"),
        ("exercises", "lectures"),
        ("study", "exercises", "lectures"),
    ],
)
def test_all_workspace_subsets_route_without_two_way_fallthrough(
    lecture_project: Path, course_browser: Browser, selected: tuple[str, ...]
) -> None:
    for workspace in ("study", "exercises", "lectures"):
        if workspace not in selected:
            content_file(lecture_project, workspace).unlink()
    build(lecture_project, publish=False)
    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(lecture_project / "app"))
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        context = course_browser.new_context()
        try:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            label = {"study": "Lessons", "exercises": "Exercises", "lectures": "Lectures"}
            for workspace in selected:
                if len(selected) > 1:
                    switch_workspace(page, label[workspace])
                assert page.locator("main h1").inner_text() != "Course unavailable"
                assert page.locator(".workspace-name").inner_text() == label[workspace]
        finally:
            context.close()
            server.shutdown()
            thread.join(timeout=3)


def test_missing_routes_images_and_untrusted_copy_are_readable(
    lecture_project: Path, course_browser: Browser
) -> None:
    path = content_file(lecture_project, "lectures")
    content = json.loads(path.read_text())
    content["lectures"][0]["highlights"][0]["teaches"] = '<script>alert("unsafe")</script>'
    coverage = content["lectures"][0]["coverage"]
    coverage.update(status="partial", processed=[{"start_s": 0, "end_s": 540}])
    coverage["missing"] = [{"start_s": 540, "end_s": 600}]
    path.write_text(json.dumps(content))
    build(lecture_project, publish=False)
    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(lecture_project / "app"))
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        context = course_browser.new_context()
        try:
            page = context.new_page()
            page.route("**/lecture-assets/*.png", lambda route: route.abort())
            url = f"http://127.0.0.1:{server.server_port}/"
            page.goto(url + "#lectures/bfs-lecture/missing")
            expect(
                page.get_by_text("That lecture passage is no longer here.", exact=True)
            ).to_be_visible()
            # A frame that cannot load disappears; the highlight's text stays.
            expect(page.locator(".lecture-thumb").first).to_be_hidden()
            expect(page.locator(".lecture-thumb").nth(1)).to_be_hidden()
            # A lost stretch shows where it happened, not as provenance in the header.
            expect(page.locator(".lecture-chapter .lecture-gap")).to_have_text(
                "Audio unavailable 9:00–10:00"
            )
            assert page.get_by_text("Sources checked").count() == 0
            expect(page.locator(".lecture-teaches").first).to_have_text(
                '<script>alert("unsafe")</script>'
            )
            assert page.locator("main script").count() == 0
            page.goto(url + "#lectures/%E0%A4%A")
            expect(page.get_by_text("That lecture is no longer here.", exact=False)).to_be_visible()
        finally:
            context.close()
            server.shutdown()
            thread.join(timeout=3)


# Swaps the page's lectures for `value` and redraws, as an Ask agent edit does.
SHOW_LECTURES = """async value => {
    const { default: data } = await import('./data.mjs');
    data.lectures = value;
    dispatchEvent(new CustomEvent('course-data'));
}"""


@pytest.mark.parametrize("published", [False, True])
def test_recordings_of_one_day_are_labelled_by_part(
    course_browser: Browser, lecture_project: Path, lecture_url: str, published: bool
) -> None:
    # U4d: FAI's two recordings of a day showed the same date in the index and sidebar.
    # The parts follow the recordings, not the keys an author chose: the later recording's
    # key sorts first here, and the published site, which drops recording ids, swapped them.
    from tum_mcp.course.app.publish_projection import project

    lectures = lecture_fixtures.payload(lecture_project)["lectures"]
    [first] = lectures["lectures"]
    later = {**json.loads(json.dumps(first)), "key": "a-continued"}
    later["title"] = "Synthetic lecture: continued"
    later["recording"]["recording_id"] = first["recording"]["recording_id"] + 1
    lectures["lectures"].append(later)
    if published:
        lectures = project({"lectures": lectures})["lectures"]
    with course_browser.new_page(viewport={"width": 1440, "height": 900}) as page:
        page.goto(lecture_url + "#lectures")
        expect(page.locator(".topic-row")).to_have_count(1)
        page.evaluate(SHOW_LECTURES, lectures)
        rows = page.locator(".topic-row")
        expect(rows.filter(has_text="Part 1")).to_contain_text("why FIFO")
        expect(rows.filter(has_text="Part 2")).to_contain_text("continued")
        # Newest first, as across days; Next still follows the course from Part 1 to Part 2.
        expect(rows.nth(0)).to_contain_text("Part 2")
        page.goto(lecture_url + "#lectures/a-continued")
        dates = page.locator(".unit-list .unit-link > .small")
        expect(dates).to_have_text([re.compile(r"· Part 2$"), re.compile(r"· Part 1$")])
        expect(page.locator(".unit-header .eyebrow")).to_have_text(re.compile(r"· Part 2$"))
        page.goto(lecture_url + "#lectures/bfs-lecture")
        expect(
            page.get_by_role("navigation", name="Up next").get_by_role("link")
        ).to_have_attribute("data-route", "#lectures/a-continued")


def test_a_wrapped_step_title_keeps_the_body_line_height(
    course_browser: Browser, lecture_url: str
) -> None:
    # U4e: a highlight step title opening with its time link spread its wrapped lines apart.
    with course_browser.new_page(viewport={"width": 390, "height": 844}) as page:
        page.goto(lecture_url + "#lectures")
        expect(page.locator(".topic-row")).to_have_count(1)
        page.evaluate(
            """async () => {
                const { default: data } = await import('./data.mjs');
                const highlight = data.lectures.lectures[0].highlights[0];
                const step = at => ({ at, url: `${highlight.url.split('?')[0]}?t=${at}`,
                    action: 'Compare the distance of every vertex in the queue with the next layer',
                    why: 'The queue holds two layers at most.' });
                highlight.steps = [step(20), step(40)];
                dispatchEvent(new CustomEvent('course-data'));
            }"""
        )
        page.locator(".topic-row a").click()
        action = page.locator(".lecture-step-action").first
        expect(action).to_be_visible()
        pitch, line = action.evaluate(
            """title => {
                const lines = title.querySelector(':scope > span').getClientRects();
                const line = parseFloat(getComputedStyle(title).lineHeight);
                return [lines[1].top - lines[0].top, line];
            }"""
        )
        assert pitch <= line + 1, (pitch, line)


@pytest.mark.parametrize("width", [390, 1440])
def test_lesson_sources_open_exact_moment_and_recall_full_lesson(
    course_browser: Browser, lecture_url: str, width: int, tmp_path: Path
) -> None:
    with course_browser.new_page(viewport={"width": width, "height": 844}) as page:
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(lecture_url + "#lectures")
        count = page.evaluate("""async () => {
          const {default: data} = await import('./data.mjs');
          const unit = data.units[0], lecture = data.lectures.lectures[0];
          const block = unit.blocks[0]; block.key ||= 'link-test';
          lecture.highlights[0].passage = {unit: unit.key, block: block.key};
          location.hash = '#' + unit.key + '/content';
          return unit.blocks.length;
        }""")
        source = page.locator(".citation:has(.recording-source)").first
        source.locator("summary").click(timeout=4000)
        watch = source.locator(".recording-source a.lecture-time")
        expect(watch).to_have_text("Watch 0:20")
        expect(watch).to_have_attribute("href", "https://example.invalid/lectures/synthetic?t=20")
        page.screenshot(path=tmp_path / f"sources-{width}.png")
        source.get_by_text("Open in Lectures").click()
        entry = page.locator('[data-lecture-section="h-first"]')
        expect(entry.locator("h3")).to_be_focused()
        recall = entry.locator(".lecture-recall")
        recall.click()
        panel = page.locator("dialog.reference-panel")
        expect(panel).to_be_visible()
        expect(panel.locator(".reference-lesson [data-block-index]")).to_have_count(count)
        expect(panel.get_by_text("Open in Lessons")).to_be_visible()
        assert page.url.endswith("#lectures/bfs-lecture/h-first")
        page.screenshot(path=tmp_path / f"recall-{width}.png")
        panel.locator(".reference-lesson summary", has_text="Flashcards").click(timeout=3000)
        panel.locator('[data-card-action="flip"]').focus(timeout=3000)
        page.keyboard.press("ArrowRight")
        expect(panel.get_by_text("Card 2 of 3", exact=True)).to_be_visible(timeout=1000)
        page.keyboard.press("Escape")
        expect(recall).to_be_focused()
        assert not errors
