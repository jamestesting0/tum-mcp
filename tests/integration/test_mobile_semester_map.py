import json
import os
import re
from functools import partial
from pathlib import Path
from threading import Thread

import pytest
from documents import content_file
from material_fixture import exam_document, exam_project
from playwright.sync_api import expect

from tum_mcp.course.app.build import build
from tum_mcp.course.app.preview import Handler, PreviewServer

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Owned browser QA."
)


@pytest.fixture(scope="module")
def map_site(tmp_path_factory):
    root = exam_project(tmp_path_factory.mktemp("mobile-semester-map"))
    (root / "app").mkdir()
    document = exam_document(root)
    next(concept for concept in document["concepts"] if concept["key"] == "decorator")["title"] = (
        r"Decorator with a long component interface \(X_{1}\) and nested responsibilities"
    )
    for item in document["concepts"]:
        if item["key"] in {"observer", "strategy"}:
            item["path"] = ["Design", "Notifications"]
        elif item["key"] == "loose-coupling":
            item["path"] = ["Design", "Principles"]
    document["links"].append({"start": "loose-coupling", "end": "decorator", "kind": "requires"})
    content_file(root, "exam").write_text(json.dumps(document))
    build(root, publish=False)
    with PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(root / "app"))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join(timeout=3)


def assert_map_actions(card, count):
    controls = card.locator(".exam-map-actions > :visible")
    expect(controls).to_have_count(count)
    assert controls.evaluate_all("""items => {
        const boxes = items.map(el => el.getBoundingClientRect());
        const mid = el => { const r = el.getBoundingClientRect(); return r.y + r.height / 2; };
        return items.every((el, i) => {
            const icon = el.querySelector('svg'), caption = el.querySelector('span');
            return icon && caption?.offsetWidth && icon.getBoundingClientRect().width >= 16
                && Math.abs(mid(icon) - mid(items[0].querySelector('svg'))) <= 1
                && Math.abs(mid(caption) - mid(items[0].querySelector('span'))) <= 1
                && el.scrollWidth <= el.clientWidth && boxes[i].width >= 44 && boxes[i].height >= 44
                && (!i || boxes[i].left >= boxes[i-1].right)
                && !el.hasAttribute('title') && !el.hasAttribute('href');
        });
    }""")


def assert_relation_branches(card):
    relations = card.locator(".exam-relations")
    expect(relations).to_be_visible()
    assert relations.evaluate("""tree => {
        const rows = [...tree.querySelectorAll('[data-related], .exam-compare > summary')]
            .filter(el => el.offsetHeight);
        return rows.length && tree.scrollWidth <= tree.clientWidth && rows.every(row => {
            const label = row.querySelector(':scope > span')?.getBoundingClientRect();
            const icon = row.querySelector(':scope > svg')?.getBoundingClientRect();
            const box = row.getBoundingClientRect();
            return label && icon && icon.width >= 16 && box.height >= 44
                && row.scrollWidth <= row.clientWidth && label.right < icon.left
                && Math.abs(label.top + label.height/2 - icon.top - icon.height/2) <= 1
                && icon.right <= tree.getBoundingClientRect().right;
        });
    }""")


def assert_disclosure_aligned(card, text):
    label = card.locator(".exam-detail-label")
    expect(label.locator("span:visible")).to_have_text(text)
    assert label.evaluate("""label => {
        const mid = el => {
            const box = el.getBoundingClientRect();
            return box.top + box.height / 2;
        };
        const arrow = label.querySelector('svg');
        const text = [...label.querySelectorAll('span')].find(el => el.offsetHeight);
        return getComputedStyle(label.closest('summary'), '::before').content === 'none'
            && arrow.getBoundingClientRect().width > 0 && Math.abs(mid(arrow) - mid(text)) <= 1;
    }""")


@pytest.mark.parametrize("width", [320, 728, 1440])
def test_layered_semester_map(course_browser, map_site, width):
    with course_browser.new_context(viewport={"width": width, "height": 844}) as context:
        page = context.new_page()
        page.goto(map_site + "#exam/sheet")
        layers = page.locator(".exam-layers")
        expect(layers).to_be_visible(timeout=3000)
        if width < 720:
            expect(page.locator(".exam-topic").first).to_be_hidden()
            layers.get_by_role("button", name="All entries").click()
            expect(layers).to_be_hidden()
            expect(page.locator(".exam-topic").first).to_be_visible()
            expect(page.locator(".exam-list-start")).to_be_focused()
            page.locator(".exam-list-start button").click()
            expect(layers).to_be_visible()
        else:
            expect(page.locator(".exam-topic").first).to_be_visible()
        expect(page.get_by_role("button", name="Jump to list")).to_have_count(0)
        expect(page.locator(".exam-map-svg")).to_have_count(0)
        branch = layers.locator(".exam-branch")
        expect(branch).to_have_count(2)
        branch.filter(has_text="Behavioral patterns").click()
        expect(branch).to_have_count(2)
        expect(layers.locator(".exam-entry")).to_have_count(0)
        branch.filter(has_text="Notifications").click()
        item = branch.filter(has_text="Observer")
        item.focus()
        page.keyboard.press("Enter")
        expect(layers.locator(".exam-entry")).to_contain_text("A subject notifies")
        expect(layers.locator(".exam-relations")).to_contain_text("Loose coupling")
        assert_relation_branches(layers)
        quick = layers.get_by_role("button", name="Try a question", exact=True)
        expect(quick).to_have_attribute("aria-haspopup", "dialog")
        assert_map_actions(layers, 2)
        quick.click()
        expect(layers).to_be_visible()
        expect(page.locator("dialog.reference-panel .exam-drill-prompt").first).to_be_visible()
        page.locator("dialog.reference-panel").get_by_role(
            "button", name="Close", exact=True
        ).click()
        expect(quick).to_be_focused()
        assert_disclosure_aligned(layers, "Show details")
        layers.locator(".exam-entry-row").click()
        assert_disclosure_aligned(layers, "Hide details")
        expect(quick).to_be_hidden()
        steps = layers.locator("details.workflow-apply")
        steps.first.locator("summary").click()
        practise = layers.get_by_role("button", name="Practise", exact=False)
        practise.click()
        panel = page.locator("dialog.reference-panel")
        expect(panel.locator(".exam-drill-prompt").first).to_be_visible()
        panel.get_by_role("link", name="Open in Exam patterns").click()
        page.wait_for_url("**/#exam/patterns/observer-design/practise")
        expect(layers).to_have_count(0)
        page.go_back()
        expect(practise).to_be_focused()
        expect(steps.first).to_have_attribute("open", "")
        related = layers.get_by_role("button", name="Loose coupling", exact=True)
        related.click()
        # A rule without an embedded workflow can have a single linked drill.
        expect(quick).to_have_attribute("aria-haspopup", "dialog")
        layers.get_by_role("button", name="Decorator", exact=False).click()
        expect(quick).to_have_count(0)
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        expect(related).to_be_focused()
        if width == 1440:
            page.set_viewport_size({"width": 720, "height": 844})
            expect(page.locator("main")).not_to_have_attribute("inert", "")
            expect(related).to_be_focused()
            page.set_viewport_size({"width": width, "height": 844})
        expect(practise).to_be_visible()
        layers.get_by_role("button", name="Notifications", exact=True).click()
        expect(item).to_be_focused()
        page.keyboard.press("Escape")
        expect(branch.filter(has_text="Notifications")).to_be_focused()
        layers.get_by_role("button", name="Find", exact=True).click()
        search = layers.get_by_role("searchbox")
        search.fill("missing concept")
        expect(layers).to_contain_text("No matches")
        search.fill("interface decorator")
        expect(layers.locator(".exam-layer-results button").first).to_contain_text("Decorator")
        search.fill("decorator")
        search.press("Enter")
        expect(layers).to_contain_text("Both wrap")
        # Comparing rules stays in place. Only opening the peer adds a return step.
        contrast = layers.locator(".exam-compare")
        contrast.locator("summary").click()
        expect(contrast.locator(".exam-entry-line")).to_be_visible()
        assert_relation_branches(layers)
        expect(layers.locator("[aria-current]")).to_contain_text("Decorator")
        if width < 720:
            layers.get_by_role("button", name="All entries").click()
            page.locator(".exam-list-start button").click()
            expect(layers.locator("[aria-current]")).to_contain_text("Decorator")
            expect(contrast).to_have_attribute("open", "")
            expect(page.locator(".exam-topic").first).to_be_hidden()
            page.emulate_media(media="print")
            expect(page.locator(".exam-topic").first).to_be_visible()
            page.emulate_media(media="screen")
        peer = contrast.get_by_role("button", name="Open entry for Composite")
        peer.click()
        expect(layers.locator("[aria-current]")).to_contain_text("Composite")
        page.keyboard.press("Escape")
        expect(peer).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        # A graph detour should keep the selected rule and the in-place comparison.
        full = layers.get_by_role("button", name="Full graph", exact=True)
        full.click()
        selected = page.locator('.exam-node.selected[data-concept="decorator"]')
        expect(selected).to_be_in_viewport(ratio=0.99)
        page.get_by_role("button", name="Browse topics").click()
        expect(full).to_be_focused()
        expect(contrast).to_have_attribute("open", "")
        layers.get_by_role("button", name="Semester", exact=True).click()
        expect(branch).to_have_count(2)
        page.get_by_role("button", name="Full graph", exact=True).click()
        expect(page.locator(".exam-map-svg")).to_be_visible()
        page.get_by_role("button", name="Browse topics", exact=True).click()
        expect(layers).to_be_visible()
        expect(page.locator(".exam-map-svg")).to_have_count(0)
        layers.get_by_role("button", name="Find", exact=True).click()
        search.fill("Cohesion metric")
        search.press("Enter")
        expect(page.locator("#concept-cohesion summary").first).to_be_focused()


def test_phone_reopens_the_same_rule_from_its_sheet_link(course_browser, map_site):
    with course_browser.new_context(viewport={"width": 390, "height": 844}) as context:
        page = context.new_page()
        page.goto(map_site + "#exam/sheet/observer")
        for _ in range(2):
            expect(page.locator("#concept-observer summary").first).to_be_focused()
            page.locator(".exam-list-start button").click()
            layers = page.locator(".exam-layers")
            expect(layers.locator("[aria-current]")).to_have_text("Observer")
            layers.get_by_role("link", name="View in full sheet").click()
            expect(layers).to_be_hidden()
        expect(page.locator("#concept-observer summary").first).to_be_focused()


@pytest.mark.parametrize("width", [320, 390])
def test_phone_lists_both_halves_of_a_wide_tree_in_order(course_browser, map_site, width):
    def four_topics(route):
        response = route.fetch()
        data = json.loads(response.text().removeprefix("export default ").strip().rstrip(";"))
        exam = data["exam"]
        # Leave at least one mapped concept in each original topic.
        for key in ("observer", "decorator"):
            item = next(c for c in exam["concepts"] if c["key"] == key)
            item["topic"] = key
            exam["topics"].append({"key": key, "title": item["title"]})
        route.fulfill(response=response, body="export default " + json.dumps(data) + ";")

    with course_browser.new_context(viewport={"width": width, "height": 700}) as context:
        page = context.new_page()
        page.route("**/data.mjs*", four_topics)
        page.goto(map_site + "#exam/sheet")
        # A two-sided desktop layout previously carried its right-hand connectors
        # off screen when the arms stacked, even though the page itself fitted.
        arms = page.locator(".exam-canopy .exam-arm")
        expect(arms).to_have_count(2)
        rows = arms.locator(".exam-branch")
        expect(rows).to_have_count(4)
        assert rows.evaluate_all("""buttons => buttons.every((button, index) => {
            const box = button.getBoundingClientRect();
            return getComputedStyle(button, '::before').content === 'none'
                && box.left === buttons[index % 2].getBoundingClientRect().left
                && (index < 2 || box.top >= buttons[index - 2].getBoundingClientRect().bottom)
                && (index % 2 === 0 || box.left > buttons[index - 1].getBoundingClientRect().right)
                && box.width >= (innerWidth - 56) / 2 && box.height >= 44;
        })""")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_final_map_level_reads_as_a_group_without_moving_the_page(course_browser, map_site, width):
    def one_topic(route):
        response = route.fetch()
        data = json.loads(response.text().removeprefix("export default ").strip().rstrip(";"))
        exam = data["exam"]
        topic = exam["topics"][0]
        topic["title"] = "Propositional logic"
        exam["topics"] = [topic]
        for item in exam["concepts"]:
            item.update(topic=topic["key"], path=[])
        route.fulfill(response=response, body="export default " + json.dumps(data) + ";")

    with course_browser.new_context(viewport={"width": width, "height": 844}) as context:
        page = context.new_page()
        page.route("**/data.mjs*", one_topic)
        page.goto(map_site + "#exam/sheet")
        layers = page.locator(".exam-layers")
        expect(layers.locator(".exam-hub")).to_contain_text("Propositional logic")
        page.evaluate("document.fonts.ready")
        assert layers.locator(".exam-hub span").first.evaluate("""label => {
            const range = new Range();
            range.setStart(label.firstChild, 0);
            range.setEnd(label.firstChild, 'Propositional'.length);
            return range.getClientRects().length === 1;
        }""")
        if width > 1000:
            assert layers.locator(".exam-branch").evaluate_all("""buttons => buttons.length >= 4
                && buttons.every(button => {
                    const line = getComputedStyle(button, '::before');
                    return line.height === '1px' && line.clipPath === 'none'
                        && parseFloat(line.width) > 0;
                })""")
        rows = layers.locator(".exam-level .exam-entry")
        expect(rows).to_have_count(layers.locator(".exam-branch").count())
        expect(rows.first.locator(".exam-entry-line")).to_be_visible()
        details = layers.locator(".exam-level .exam-entry-details")
        layers.get_by_role("button", name="Expand all").click()
        expect(layers.locator(".exam-level .exam-entry-details[open]")).to_have_count(
            details.count()
        )
        layers.get_by_role("button", name="Collapse all").click()
        expect(layers.locator(".exam-level .exam-entry-details[open]")).to_have_count(0)
        details.first.locator("summary").first.click()
        expect(details.first).to_have_attribute("open", "")
        full = layers.get_by_role("button", name="Full graph")
        full.scroll_into_view_if_needed()
        top = layers.bounding_box()["y"]
        full.click()
        graph = page.locator(".exam-map:not(.exam-layers)")
        expect(graph).to_be_visible()
        assert graph.bounding_box()["y"] == pytest.approx(top, abs=1)
        assert not graph.locator(".exam-map-scroll").get_attribute("title")
        graph.get_by_role("button", name="Browse topics").click()
        expect(details.first).to_have_attribute("open", "")
        assert layers.bounding_box()["y"] == pytest.approx(top, abs=1)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("width,height", [(320, 568), (390, 844), (1280, 900)])
def test_whole_course_clusters_zoom_and_return(course_browser, map_site, width, height):
    def semester(route):
        response = route.fetch()
        data = json.loads(response.text().removeprefix("export default ").strip().rstrip(";"))
        exam = data["exam"]
        chart = exam["map"]
        for i in range(6):
            key = f"topic-{i}"
            title = f"Additional topic {i}"
            exam["topics"].append({"key": key, "title": title, "order": 3 + i})
            chart["regions"].append(dict(chart["regions"][0], topic=key, title=title))
            exam["concepts"].append(dict(exam["concepts"][0], key=key, title=title, topic=key))
            chart["nodes"].append(dict(chart["nodes"][0], key=key, column=i + 2))
        route.fulfill(response=response, body="export default " + json.dumps(data) + ";")

    with course_browser.new_context(viewport={"width": width, "height": height}) as context:
        page = context.new_page()
        page.set_default_timeout(4000)
        page.route("**/data.mjs*", semester)
        page.goto(map_site + "#exam/sheet")
        layers = page.locator(".exam-layers")
        expect(layers).to_be_visible()
        if width < 720:
            assert layers.evaluate("""root => {
                const mid = e => e.getBoundingClientRect().top + e.getBoundingClientRect().height/2;
                const row = [...root.querySelectorAll('.exam-layer-tools button')];
                return row.every(el => el.offsetHeight === 44 && mid(el) === mid(row[0])
                    && Math.abs(mid(el) - mid(el.querySelector('svg'))) < 1)
                    && [...root.querySelectorAll('.exam-branch')].every(el => {
                        const preview = el.querySelector('svg'), count = el.querySelector('.small');
                        const right = preview.getBoundingClientRect().right;
                        return Math.abs(mid(preview) - mid(count)) < 1
                            && count.getBoundingClientRect().left >= right;
                    });
            }""")
        else:
            assert layers.evaluate("""root => {
                const boxes = side => [...root.querySelectorAll(side + ' .exam-branch')]
                    .map(el => el.getBoundingClientRect());
                const right = boxes('.east'), left = boxes('.west');
                return left.length === 4 && left.every((b,i) =>
                    b.top === right[i].top && b.height === right[i].height);
            }""")
        layers.get_by_role("button", name="Behavioral patterns").click()
        layers.get_by_role("button", name="Full graph").click()
        graph = page.locator(".exam-map-svg")
        expect(graph.locator(".exam-cluster")).to_have_count(8)
        cluster = graph.locator(".exam-cluster").first
        cluster.hover()
        expect(cluster.locator(".cluster-hit")).to_have_css("stroke", "none")
        assert cluster.locator(".cluster-halo").evaluate(
            "el => getComputedStyle(el).stroke !== 'none'"
        )
        assert not page.locator(".exam-map-scroll").get_attribute("title")
        expect(graph.locator("[data-dot]")).to_have_count(11)
        expect(page.locator(".exam-map-scroll")).to_have_attribute("data-scale", re.compile("."))
        assert graph.evaluate("""svg => {
            const frame = svg.getBoundingClientRect();
            const marks = [...svg.querySelectorAll('[data-dot],.cluster-name')];
            return marks.every(el => {
                const box = el.getBoundingClientRect();
                return box.left >= frame.left && box.top >= frame.top
                    && box.right <= frame.right && box.bottom <= frame.bottom
                    && (el.hasAttribute('data-dot') || marks.every(other => {
                        const b = other.getBoundingClientRect();
                        return el === other || b.left >= box.right || b.right <= box.left
                            || b.top >= box.bottom || b.bottom <= box.top;
                    }));
            });
        }""")
        initial = camera(page)[2]
        page.get_by_role("button", name="Zoom in").click()
        assert camera(page)[2] > initial
        for _ in range(3):
            page.get_by_role("button", name="Zoom in").click()
        page.locator(".exam-map-scroll").focus()
        page.keyboard.press("Tab")
        assert graph.evaluate("""svg => {
            const b = document.activeElement.querySelector('.cluster-name').getBoundingClientRect();
            const r = svg.getBoundingClientRect();
            return b.top >= r.top && b.bottom <= r.bottom && b.right > r.left && b.left < r.right;
        }""")
        page.get_by_role("button", name="Fit", exact=True).click()
        assert camera(page)[2] == pytest.approx(initial)
        graph.get_by_role("button", name="Behavioral patterns").click()
        graph.get_by_role("button", name="Notifications").press("Enter")
        graph.locator('[data-concept="observer"]').click()
        expect(page.locator(".exam-map-card")).to_contain_text("A subject notifies")
        expect(graph.locator(".selected")).to_have_count(1)
        # Reading a neighbour must leave the other nodes, zoom and topic in place.
        card = page.locator(".exam-map-card")
        observer = graph.locator('[data-concept="observer"]').element_handle()
        page.get_by_role("button", name="Zoom in").click()
        camera_before = camera(page)
        neighbour = graph.locator('[data-concept="loose-coupling"]')
        neighbour.click()
        expect(card).to_contain_text("Depend on interfaces")
        assert observer.evaluate("el => el.isConnected")
        assert camera(page) == pytest.approx(camera_before)
        expect(neighbour).to_have_attribute("aria-pressed", "true")
        expect(graph.locator('[data-concept="decorator"]')).to_have_count(0)
        quick = card.get_by_role("button", name="Try a question")
        quick.click()
        panel = page.locator("dialog.reference-panel")
        expect(panel.locator(".exam-drill-prompt").first).to_be_visible()
        panel.get_by_role("link", name="Open in Exam patterns").click()
        page.wait_for_url("**/#exam/patterns/observer-design/practise")
        expect(page.locator(".main .exam-drill-prompt").first).to_be_visible()
        page.go_back()
        expect(quick).to_be_focused()
        expect(neighbour).to_have_attribute("aria-pressed", "true")
        expect(graph.locator('[data-concept="observer"]')).to_be_visible()
        assert camera(page) == pytest.approx(camera_before)
        expect(page.locator(".exam-map-heading h2")).to_have_text("Notifications")
        assert_map_actions(card, 2)
        expect(card.get_by_role("button", name="Show connections")).to_have_count(0)
        related = card.locator('[data-related="decorator"]')
        expect(related).to_be_visible()
        if width == 1280:
            expect(page.locator(".page-outline a").first).to_have_text("Semester map")
        page.get_by_role("button", name="Full screen", exact=True).click()
        expect(page.locator(".exam-map.expanded")).to_be_visible()
        if width == 1280:
            expect(page.locator(".exam-map:fullscreen")).to_be_visible()
        page.get_by_role("button", name="Zoom in").click()
        before = camera(page)
        frame = page.locator(".exam-map-frame")
        original = frame.bounding_box()
        quick.click()
        embedded = card.locator("dialog.reference-panel[open]")
        expect(embedded).to_have_count(1)
        expect(quick).to_be_hidden()
        expect(embedded.locator(".exam-drill-prompt").first).to_be_in_viewport()
        assert frame.bounding_box() == original
        assert camera(page) == pytest.approx(before)
        back_to_entry = embedded.get_by_role("button", name="Back to Loose coupling")
        chip = embedded.locator(".unit-header button.recall-chip").first
        chip.click()
        expect(embedded.locator(".term-bubble")).to_be_visible()
        assert embedded.evaluate("el => el.scrollWidth <= el.clientWidth")
        embedded.get_by_role("button", name="Open cheatsheet").click()
        expect(embedded.locator(".exam-entry-panel")).to_be_visible()
        expect(page.locator("dialog.reference-panel[open]")).to_have_count(1)
        embedded.get_by_role("button", name="Back", exact=True).click()
        expect(chip).to_be_focused()
        back_to_entry.click()
        expect(quick).to_be_focused()
        assert_relation_branches(card)
        related.click()
        expect(graph.locator(".selected")).to_have_attribute("data-concept", "decorator")
        expect(card.locator(".exam-entry-title")).to_contain_text("Decorator")
        page.get_by_role("button", name="Back", exact=True).click()
        expect(related).to_be_focused()
        expect(neighbour).to_have_attribute("aria-pressed", "true")
        assert camera(page) == pytest.approx(before)
        quick.click()
        embedded.get_by_role("link", name="Open in Exam patterns").click()
        page.wait_for_url("**/#exam/patterns/observer-design/practise")
        expect(page.locator(".main .exam-drill-prompt").first).to_be_visible()
        page.go_back()
        expect(quick).to_be_focused()
        expect(neighbour).to_have_attribute("aria-pressed", "true")
        related.press("Enter")
        expect(card).to_contain_text("Decorator with a long")
        expect(graph.locator('[data-concept="observer"]')).to_be_visible()
        back = page.get_by_role("button", name="Back", exact=True)
        back.click()
        expect(neighbour).to_have_attribute("aria-pressed", "true")
        graph.locator('[data-concept="observer"]').press("Enter")
        expect(graph.locator(".selected")).to_have_attribute("data-concept", "observer")
        link = page.locator(".exam-map-card").get_by_role("link", name="View in full sheet")
        link.click()
        page.wait_for_url("**/#exam/sheet/observer")
        expect(page.locator("#concept-observer summary").first).to_be_focused()
        page.go_back()
        expect(graph.locator(".selected")).to_have_attribute("data-concept", "observer")
        expect(link).to_be_focused()
        assert_disclosure_aligned(card, "Show details")
        card.locator(".exam-entry-row").click()
        assert_disclosure_aligned(card, "Hide details")
        steps = card.locator("details.workflow-apply")
        steps.first.locator("summary").click()
        practice = page.locator(".exam-map-card").get_by_role(
            "button", name="Practise", exact=False
        )
        practice.click()
        panel = page.locator("dialog.reference-panel")
        expect(panel.locator(".exam-drill-prompt").first).to_be_visible()
        panel.get_by_role("link", name="Open in Exam patterns").click()
        page.wait_for_url("**/#exam/patterns/observer-design/practise")
        expect(page.locator(".main .exam-drill-prompt").first).to_be_visible()
        page.go_back()
        expect(steps.first).to_have_attribute("open", "")
        expect(practice).to_be_focused()
        page.get_by_role("button", name="Back", exact=True).click()
        expect(graph.locator('[data-concept="observer"]')).to_be_visible()
        page.keyboard.press("Escape")
        expect(graph.get_by_role("button", name="Notifications")).to_be_focused()
        page.get_by_role("button", name="All topics").click()
        expect(graph.locator(".exam-cluster")).to_have_count(8)
        # One-entry topics and disconnected entries have no further graph to open.
        graph.get_by_role("button", name="Additional topic 0").click()
        expect(card).to_contain_text("Additional topic 0")
        expect(graph.locator(".exam-cluster")).to_have_count(8)
        expect(card.locator("[data-related]")).to_have_count(0)
        page.get_by_role("button", name="Browse topics").click()
        expect(layers.locator(".exam-hub")).to_contain_text("Behavioral patterns")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def camera(page) -> tuple[float, float, float]:
    x, y, width, height = map(float, page.locator(".exam-map-svg").get_attribute("viewBox").split())
    return (
        x + width / 2,
        y + height / 2,
        float(page.locator(".exam-map-scroll").get_attribute("data-scale")),
    )


def test_desktop_map_preserves_compact_controls_and_free_pan_zoom(course_browser, map_site):
    with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
        page = context.new_page()
        page.goto(map_site + "#exam/sheet")
        page.get_by_role("button", name="Full graph", exact=True).click()
        expect(page.get_by_role("button", name="Fit", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Full screen", exact=True)).to_be_visible()
        expect(page.locator(".exam-map-topic-select")).to_have_count(0)
        expect(page.locator(".exam-map-move")).to_have_count(0)
        expect(page.locator(".exam-map-overview")).to_be_hidden()
        tools = page.locator(".exam-map-frame .exam-map-tools")
        expect(tools.get_by_role("button")).to_have_count(4)
        expect(tools.get_by_role("button").last).to_have_accessible_name("Full screen")
        assert tools.evaluate("el => getComputedStyle(el).position") == "absolute"
        canvas = page.locator(".exam-map-scroll")
        canvas.focus()
        before = page.locator(".exam-map-svg").get_attribute("viewBox")
        page.keyboard.press("ArrowLeft")
        assert page.locator(".exam-map-svg").get_attribute("viewBox") != before
        before = float(page.locator(".exam-map-svg").get_attribute("viewBox").split()[2])
        page.get_by_role("button", name="Zoom out", exact=True).click()
        assert float(page.locator(".exam-map-svg").get_attribute("viewBox").split()[2]) > before


@pytest.mark.parametrize(
    "width,height",
    [(320, 568), (390, 844), (844, 390), (719, 900), (720, 900), (768, 1024), (1440, 900)],
)
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_semester_graph_is_visible_readable_and_keeps_one_surface(
    course_browser,
    map_site,
    tmp_path: Path,
    width: int,
    height: int,
    theme: str,
) -> None:
    with course_browser.new_context(
        viewport={"width": width, "height": height}, color_scheme=theme
    ) as context:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(map_site + "#exam/sheet")
        page.get_by_role("button", name="Full graph", exact=True).click()
        expect(page.locator(".exam-map-svg")).to_be_visible()
        # A polled string predicate runs through eval, which the app's CSP refuses.
        expect(page.locator(".exam-map-scroll")).to_have_attribute("data-scale", re.compile("."))
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        usable = page.locator('.exam-node[tabindex="0"]')
        assert usable.count() > 0
        # Always open on the entire course. Zoom in to read a specific topic.
        assert usable.evaluate_all("""nodes => {
            const frame = document.querySelector('.exam-map-scroll').getBoundingClientRect();
            return nodes.every(node => {
                const b = node.getBoundingClientRect();
                return b.top >= frame.top && b.right <= frame.right
                    && b.left >= frame.left && b.bottom <= frame.bottom;
            });
        }""")
        if width < 720:
            initial = camera(page)[2]
            page.get_by_label("Jump to topic").select_option("structural")
            assert camera(page)[2] >= initial
        elif height < 400:
            # The landscape overview prioritizes fitting the whole course.
            for _ in range(2):
                page.get_by_role("button", name="Zoom in").click()
        metrics = usable.evaluate_all("""nodes => nodes.map(node => {
            const box=node.getBoundingClientRect();
            return {width:box.width, height:box.height,
                font:parseFloat(getComputedStyle(node.querySelector('text')).fontSize),
                scale:node.getScreenCTM().a, viewBox:node.ownerSVGElement.getAttribute('viewBox')};
        })""")
        if width < 720:
            assert all(
                item["font"] * item["scale"] >= 11.6 and item["height"] >= 44 for item in metrics
            )
            expect(page.get_by_role("button", name="Fit", exact=True)).to_be_in_viewport()
            expect(page.locator('.exam-node[data-concept="decorator"]')).to_be_in_viewport(
                ratio=0.99
            )
            page.get_by_role("button", name="Fit", exact=True).click()
            frame = page.locator(".exam-map-scroll").bounding_box()
            boxes = usable.evaluate_all(
                "nodes => nodes.map(node => node.getBoundingClientRect().toJSON())"
            )
            assert all(
                box["left"] >= frame["x"]
                and box["right"] <= frame["x"] + frame["width"]
                and box["top"] >= frame["y"]
                and box["bottom"] <= frame["y"] + frame["height"]
                for box in boxes
            ), (frame, boxes)
            fitted = page.evaluate("""() => {
                const svg = document.querySelector('.exam-map-svg'), box = svg.getBBox();
                const frame = document.querySelector('.exam-map-scroll');
                return { content: box.height * Number(frame.dataset.scale) + 32,
                         frame: frame.clientHeight };
            }""")
            assert abs(fitted["frame"] - fitted["content"]) <= 40, fitted
        else:
            assert all(
                item["width"] >= 36
                and item["height"] >= 36
                and item["font"] * item["scale"] >= 9.65
                for item in metrics
            ), metrics
        inline_scale = camera(page)[2]
        before_fit = inline_scale
        page.get_by_role("button", name="Fit", exact=True).click()
        assert camera(page)[2] <= before_fit
        page.get_by_role("button", name="Zoom in", exact=True).click()
        page.get_by_role("button", name="Zoom out", exact=True).click()
        page.locator('.exam-node[data-concept="loose-coupling"]').focus()
        page.keyboard.press("Enter")
        card = page.locator(".exam-map-card")
        expect(card).to_contain_text("Depend on interfaces")
        page.screenshot(path=str(tmp_path / f"map-inline-{width}-{height}-{theme}.png"))
        handle = page.locator(".exam-map-svg").element_handle()
        trigger = page.get_by_role("button", name="Full screen", exact=True)
        trigger.scroll_into_view_if_needed()
        reading = page.evaluate("[scrollY, document.querySelector('main').scrollTop]")
        page.locator(".exam-map").evaluate("el => el.requestFullscreen = undefined")
        trigger.click()
        dialog = page.get_by_role("dialog", name="Semester map", exact=True)
        expect(dialog).to_be_visible()
        expect(dialog.locator(".exam-map-heading")).to_be_hidden()
        expect(dialog.locator(".exam-map-legend")).to_be_visible()
        assert dialog.evaluate("""dialog =>
          dialog.querySelector('.exam-map-tools').getBoundingClientRect().bottom <=
          dialog.querySelector('.exam-map-legend').getBoundingClientRect().top""")
        expect(dialog.locator(".exam-map-tools button").last).to_have_accessible_name(
            "Exit full screen"
        )
        assert handle.evaluate("svg => svg === document.querySelector('.exam-map-svg')")
        assert page.locator(".exam-map-svg").count() == 1
        if width < 720:
            # Full screen opens closer than the fitted inline map, ready to pan and zoom.
            expect(page.locator(".exam-map-scroll")).not_to_have_attribute(
                "data-scale", str(inline_scale)
            )
            assert camera(page)[2] > inline_scale
        page.get_by_role("button", name="Zoom in", exact=True).click()
        canvas = page.locator(".exam-map-scroll")
        canvas.focus()
        before_move = camera(page)
        page.keyboard.press("ArrowRight")
        assert camera(page) != before_move
        page.get_by_role("button", name="Fit", exact=True).click()
        assert card.evaluate("el => el.scrollHeight >= el.clientHeight")
        if width in {390, 1440} or height == 390:
            page.screenshot(path=str(tmp_path / f"map-workspace-{width}-{height}-{theme}.png"))
        page.keyboard.press("Escape")
        expect(card).to_be_hidden()
        expect(dialog).to_be_visible()
        page.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        expect(trigger).to_be_focused()
        assert handle.evaluate("svg => svg === document.querySelector('.exam-map-svg')")
        # Escape also dismissed the selected card. The shorter page can end above the old position.
        # Wait for the map's scheduled refit before sampling the final scroll range.
        limit, y, top = page.evaluate("""async () => {
          await new Promise(requestAnimationFrame);
          return [document.documentElement.scrollHeight - innerHeight,
                  scrollY, document.querySelector('main').scrollTop];
        }""")
        assert [y, top] == [min(reading[0], max(0, limit)), reading[1]]
        trigger.click()
        page.evaluate("location.hash = '#exam'")
        expect(page.locator("dialog.exam-map-modal")).to_have_count(0)
        page.set_viewport_size({"width": width + 1, "height": height})
        expect(page.locator(".exam-map-svg")).to_have_count(0)
        assert not handle.evaluate("svg => svg.isConnected")
        assert page.evaluate("document.documentElement.style.overflow !== 'hidden'")
        assert errors == []


def touch(session, kind, points) -> None:
    session.send(
        "Input.dispatchTouchEvent",
        {
            "type": kind,
            "touchPoints": [
                {"x": x, "y": y, "id": identifier, "radiusX": 2, "radiusY": 2, "force": 1}
                for identifier, x, y in points
            ],
        },
    )


def test_real_chromium_touch_preserves_inline_scroll_and_expanded_pan_pinch(
    course_browser, map_site
) -> None:
    with course_browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    ) as context:
        page = context.new_page()
        page.goto(map_site + "#exam/sheet")
        page.get_by_role("button", name="Full graph", exact=True).click()
        canvas = page.locator(".exam-map-scroll")
        expect(canvas).to_be_visible()
        expect(canvas).to_have_attribute("data-scale", re.compile("."))
        page.get_by_label("Jump to topic").select_option("behavioral")
        # The sheet is a separate phone view. Expand the text alternative so this
        # small graph has a full page of content below it for the scroll gesture.
        for summary in page.locator(".exam-map-topic > summary").all():
            summary.click()
        page.locator(".exam-map-heading").scroll_into_view_if_needed()
        assert page.evaluate("document.documentElement.scrollHeight > innerHeight + scrollY + 120")
        box = canvas.bounding_box()
        session = context.new_cdp_session(page)
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        before_horizontal = camera(page)
        touch(session, "touchStart", [(0, x, y)])
        touch(session, "touchMove", [(0, x - 70, y)])
        touch(session, "touchEnd", [])
        assert camera(page) != before_horizontal
        before_view = camera(page)
        before_scroll = page.evaluate("scrollY + document.querySelector('main').scrollTop")
        # The swipe scrolls on after the last touch; wait for the page's scroll to end so
        # the locked position read below is final.
        page.evaluate("""() => { window.pageScrollEnded = new Promise(resolve =>
            addEventListener('scrollend', event => {
                if (event.target === document || event.target === document.querySelector('main'))
                    resolve();
            }, true)); }""")
        touch(session, "touchStart", [(1, x, y)])
        for index in range(1, 7):
            touch(session, "touchMove", [(1, x, y - index * 20)])
        touch(session, "touchEnd", [])
        page.evaluate("""Promise.race([window.pageScrollEnded, new Promise((_, reject) =>
            setTimeout(() => reject(new Error('the page scroll did not end')), 5000))])""")
        assert (
            page.evaluate("scrollY + document.querySelector('main').scrollTop") > before_scroll + 20
        )
        assert camera(page) == before_view
        expect(page.locator(".exam-node.selected")).to_have_count(0)
        page.get_by_role("button", name="Full screen", exact=True).click()
        expect(page.get_by_role("dialog", name="Semester map")).to_be_visible()
        box = canvas.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        before = camera(page)
        locked_scroll = page.evaluate("scrollY + document.querySelector('main').scrollTop")
        touch(session, "touchStart", [(2, x, y)])
        touch(session, "touchMove", [(2, x - 80, y + 10)])
        touch(session, "touchEnd", [])
        assert camera(page) != before
        before = camera(page)
        page.evaluate("""window.nativeContacts = new Set();
            document.addEventListener('pointerdown',
                e => window.nativeContacts.add(e.pointerId), true);
            document.addEventListener('pointerup',
                e => window.nativeContacts.delete(e.pointerId), true);""")
        touch(session, "touchStart", [(3, x - 25, y), (4, x + 25, y)])
        touch(session, "touchMove", [(3, x - 60, y), (4, x + 60, y)])
        assert camera(page)[2] > before[2]
        # CDP ends all contacts on touchEnd. Inject only the one-contact release;
        # movement before and after it still comes from the native touch device.
        canvas.evaluate("""element => element.dispatchEvent(new PointerEvent('pointerup', {
            pointerId:[...window.nativeContacts][1], pointerType:'touch', bubbles:true
        }))""")
        before = camera(page)
        before_box = page.locator(".exam-map-svg").get_attribute("viewBox")
        touch(session, "touchMove", [(3, x - 10, y + 40)])
        page.wait_for_function(
            "box => document.querySelector('.exam-map-svg').getAttribute('viewBox') !== box",
            arg=before_box,
        )
        assert camera(page) != before
        touch(session, "touchCancel", [])
        page.get_by_role("button", name="Fit", exact=True).click()
        target = page.locator('.exam-node[tabindex="0"]').first
        node_box, frame = target.bounding_box(), canvas.bounding_box()
        px = (
            max(node_box["x"], frame["x"])
            + min(node_box["x"] + node_box["width"], frame["x"] + frame["width"])
        ) / 2
        py = (
            max(node_box["y"], frame["y"])
            + min(node_box["y"] + node_box["height"], frame["y"] + frame["height"])
        ) / 2
        page.touchscreen.tap(px, py)
        expect(page.locator(".exam-map-card")).to_be_visible()
        assert page.evaluate("scrollY + document.querySelector('main').scrollTop") == locked_scroll
        page.get_by_role("button", name="Exit full screen", exact=True).click()
        session.detach()


@pytest.mark.skipif(
    os.environ.get("TUM_MCP_MOBILE_MAP_WEBKIT") != "1", reason="Explicit WebKit source lane."
)
def test_webkit_map_tap_controls_dialog_and_resize(map_site, course_playwright) -> None:
    with course_playwright.webkit.launch() as browser:
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
            page.goto(map_site + "#exam/sheet")
            page.get_by_role("button", name="Full graph", exact=True).click()
            expect(page.locator(".exam-map-svg")).to_be_visible()
            page.locator('.exam-node[data-concept="loose-coupling"]').tap()
            page.get_by_role("button", name="Full screen", exact=True).tap()
            expect(page.get_by_role("dialog", name="Semester map")).to_be_visible()
            page.get_by_role("button", name="Zoom in", exact=True).tap()
            card = page.locator(".exam-map-card")
            assert_map_actions(card, 2)
            quick = card.get_by_role("button", name="Try a question")
            quick.tap()
            panel = card.locator("dialog.reference-panel[open]")
            expect(panel.locator(".exam-drill-prompt").first).to_be_in_viewport()
            for width, height in [(844, 390), (390, 844)]:
                page.set_viewport_size({"width": width, "height": height})
                assert panel.evaluate("""async el => {
                    await new Promise(requestAnimationFrame);
                    await new Promise(requestAnimationFrame);
                    const back = el.querySelector('.reference-return').getBoundingClientRect();
                    const question = el.querySelector('.exam-drill-prompt').getBoundingClientRect();
                    return question.top >= back.bottom
                        && question.top < el.getBoundingClientRect().bottom
                        && el.scrollWidth <= el.clientWidth;
                }""")
            panel.get_by_role("button", name="Back to Loose coupling").tap()
            expect(quick).to_be_visible()
            assert_relation_branches(card)
            page.set_viewport_size({"width": 844, "height": 390})
            assert_relation_branches(card)
            card.locator('[data-related="decorator"]').tap()
            expect(card.locator(".exam-entry-title")).to_contain_text("Decorator")
            page.get_by_role("button", name="Fit", exact=True).click()
            page.get_by_role("button", name="Exit full screen", exact=True).click()
            expect(page.get_by_role("button", name="Full screen", exact=True)).to_be_focused()
            expect(page.locator(".exam-map-svg")).to_be_visible()
        finally:
            browser.close()
