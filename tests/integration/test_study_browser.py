import json
import os
import re
import struct
from functools import partial
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest
from playwright.sync_api import Browser, expect
from playwright.sync_api import TimeoutError as BrowserTimeout
from pydantic import TypeAdapter
from study_browser_fixture import study_website

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1",
    reason="Owned browser checks require TUM_MCP_BROWSER_INTEGRATION=1.",
)


def test_study_website_journeys_pass_in_the_checkout(course_browser: Browser) -> None:
    assert study_website(course_browser)["passed"]


TREE_WALKTHROUGH = """async () => {
    const { renderWalkthrough } = await import('./runtime/reading/walkthrough.mjs');
    const keys = 'abcdefghijklmno'.split('');
    const nodes = keys.map(key => ({ key, label: key.toUpperCase() }));
    const edges = keys.slice(1).map((key, index) =>
        ({ start: keys[Math.floor(index / 2)], end: key, directed: true }));
    const step = (shown, values, active) => ({ action: `Expand ${active}`, why: 'Deepest first.',
        active: [active], frontier: [], visited: [], edges: [], state: [],
        visible_nodes: shown, node_values: values });
    const stage = { kind: 'diagram', layout: 'tree', description: 'The tree.', nodes, edges };
    const block = { stage,
        steps: [step(['a', 'b', 'c'], { a: 'f = 3' }, 'a'),
                step(keys, { a: 'f = 3', o: '\\(f = 12\\)' }, 'o')] };
    document.querySelector('main').replaceChildren(renderWalkthrough(block, () => null));
}"""


def test_tree_walkthrough_keeps_the_lecture_shape_reveals_nodes_and_writes_values(
    course_browser: Browser, project: Path
) -> None:
    from tum_mcp.course.app.preview import Handler, PreviewServer

    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(project / "app"))
    ) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
                page.locator("[data-block-index]").first.wait_for()
                page.evaluate(TREE_WALKTHROUGH)
                hidden = page.locator('[data-node-key="o"]')
                expect(hidden).to_have_attribute("visibility", "hidden")
                expect(page.locator('[data-node-key="a"] .node-value')).to_have_text("f = 3")
                page.get_by_role("button", name="Next step", exact=True).click()
                expect(hidden).to_have_attribute("visibility", "visible")
                expect(page.locator('[data-node-key="o"] .node-value')).to_contain_text("f")
                boxes = page.evaluate("""() => Object.fromEntries(
                    [...document.querySelectorAll('[data-node-key]')]
                    .map(group => { const box = group.getBBox(); return [group.dataset.nodeKey,
                        [box.x, box.y, box.x + box.width, box.y + box.height]]; }))""")
        finally:
            server.shutdown()
            worker.join(timeout=3)
    centre = {key: (box[0] + box[2]) / 2 for key, box in boxes.items()}
    middle = {key: (box[1] + box[3]) / 2 for key, box in boxes.items()}
    levels = ["a", "bc", "defg", "hijklmno"]
    for level in levels:
        assert len({round(middle[key]) for key in level}) == 1
        xs = [centre[key] for key in level]
        assert xs == sorted(xs) and len(set(xs)) == len(xs)
    for index, key in enumerate("abcdefg"):
        left, right = "abcdefghijklmno"[2 * index + 1], "abcdefghijklmno"[2 * index + 2]
        assert abs(centre[key] - (centre[left] + centre[right]) / 2) < 1
    for one in boxes.values():
        for other in boxes.values():
            if one is not other:
                assert (
                    one[2] <= other[0]
                    or other[2] <= one[0]
                    or one[3] <= other[1]
                    or other[3] <= one[1]
                )


@pytest.mark.parametrize("width", [1280, 1440])
@pytest.mark.parametrize("contents", ["open", "closed"])
@pytest.mark.parametrize("valued", [False, True])
def test_wide_tree_fits_available_reading_space(
    course_browser: Browser, project: Path, width: int, contents: str, valued: bool
) -> None:
    from tum_mcp.course.app.preview import Handler, PreviewServer

    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(project / "app"))
    ) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with course_browser.new_context(viewport={"width": width, "height": 900}) as context:
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
                page.locator("[data-block-index]").first.wait_for()
                page.evaluate(
                    """async ({contents, valued}) => {
                      const { renderWalkthrough } =
                        await import('./runtime/reading/walkthrough.mjs');
                      const reading = document.querySelector('.reading');
                      reading.parentElement.classList.add('has-contents');
                      document.documentElement.dataset.contents = contents;
                      const nodes = Array.from({length: 15}, (_, i) =>
                        ({key: String(i), label: `City ${i}`, shape: 'box'}));
                      const edges = nodes.slice(1).map((item, i) =>
                        ({start: String(Math.floor(i / 2)), end: item.key}));
                      const step = {action: 'Expand', why: 'Continue.', active: ['0'],
                        visited: [], frontier: ['1'], edges: [], state: []};
                      if (valued) step.node_values = Object.fromEntries(
                        nodes.map(item => [item.key, '2 + 3 = 5']));
                      const block = {stage: {kind:'diagram', layout:'tree',
                        description:'Tree', nodes, edges}, steps:[step]};
                      const smallBlock = {stage: {...block.stage,
                        nodes: nodes.slice(0, 3), edges: edges.slice(0, 2)},
                        steps: [{...step, active: [], frontier: []}]};
                      const small = renderWalkthrough(smallBlock, () => null);
                      small.id = 'small-test-tree';
                      const wide = renderWalkthrough(block, () => null);
                      wide.id = 'wide-test-tree';
                      // An unopened example tab: drawn while hidden, then shown.
                      const later = document.createElement('div');
                      later.hidden = true;
                      later.append(renderWalkthrough(smallBlock, () => null));
                      later.id = 'later-test-tree';
                      reading.append(small, wide, later);
                      await new Promise(resolve =>
                        requestAnimationFrame(() => requestAnimationFrame(resolve)));
                    }""",
                    {"contents": contents, "valued": valued},
                )
                graph = page.locator("#wide-test-tree .graph-region")
                metrics = graph.evaluate("""region => {
                  const r = region.getBoundingClientRect();
                  const card = (region.closest('.surface') || region).getBoundingClientRect();
                  const main = document.querySelector('main').getBoundingClientRect();
                  const outline = document.querySelector('.page-outline');
                  const o = outline && outline.getClientRects().length
                    ? outline.getBoundingClientRect() : null;
                  const nodes = [...region.querySelectorAll('[data-node-key]')]
                    .map(n => n.getBoundingClientRect());
                  return {scroll: region.scrollWidth - region.clientWidth,
                    inside: nodes.every(n => n.left >= r.left - 1 && n.right <= r.right + 1 &&
                      n.left >= card.left && n.right <= card.right &&
                      n.left >= main.left && n.right <= main.right &&
                      (!o || n.right <= o.left + 1)),
                    natural: Number(region.querySelector('svg').dataset.naturalWidth)};
                }""")
                assert metrics["natural"] > 850
                assert metrics["scroll"] <= 1 and metrics["inside"], metrics
                expect(page.locator("#wide-test-tree .walk-legend-item")).to_have_count(3)
                expect(page.locator("#small-test-tree .walk-legend")).to_have_count(0)
                assert page.locator("#small-test-tree .graph-region").evaluate(
                    "region => !region.style.width && !region.style.marginLeft"
                )
                shown = page.locator("#later-test-tree").evaluate("""async later => {
                  const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
                  await frame();
                  later.hidden = false;
                  for (let i = 0; i < 3; i += 1) await frame();
                  const region = later.querySelector('.graph-region');
                  const box = region.closest('.surface') || region;
                  return {width: box.style.width, margin: box.style.marginLeft};
                }""")
                assert shown == {"width": "", "margin": ""}, shown
                if width == 1440 and contents == "open" and valued:
                    from tum_mcp.course.app.visuals import _shoot

                    shot = _shoot(page, "#wide-test-tree", width)
                    assert shot is not None
                    assert struct.unpack(">I", shot[16:20])[0] >= metrics["natural"] * 12 / 14
                    page.evaluate("""async () => {
                      document.documentElement.dataset.reference = 'open';
                      await new Promise(resolve =>
                        requestAnimationFrame(() => requestAnimationFrame(resolve)));
                    }""")
                    assert graph.evaluate("""region => {
                      const main = document.querySelector('main').getBoundingClientRect();
                      return region.getBoundingClientRect().right <= main.right - 440 + 1;
                    }""")
        finally:
            server.shutdown()
            worker.join(timeout=3)


def test_walkthrough_marks_only_the_traversed_direction(
    course_browser: Browser, project: Path
) -> None:
    from tum_mcp.course.app.preview import Handler, PreviewServer

    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(project / "app"))
    ) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with course_browser.new_context() as context:
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
                page.locator("[data-block-index]").first.wait_for()
                page.evaluate("""async () => {
                    const { renderWalkthrough } = await import('./runtime/reading/walkthrough.mjs');
                    const step = (start, end) => ({ action: `Move ${start} to ${end}`,
                        why: 'Follow this directed edge.', active: [end], visited: [start],
                        frontier: [], edges: [{start, end}], state: [] });
                    const block = { label: 'Forward', stage: {kind: 'diagram',
                        description: 'Two directed links.',
                        nodes: [{key: 's', label: 'S', row: 0, col: 0},
                                {key: 'g', label: 'G', row: 0, col: 1}],
                        edges: [{start: 's', end: 'g', directed: true},
                                {start: 'g', end: 's', directed: true}]},
                        steps: [step('s', 'g'), step('g', 's')],
                        variant: { label: 'Reverse', steps: [step('g', 's'), step('s', 'g')] } };
                    const walk = renderWalkthrough(block, () => null);
                    document.querySelector('main').replaceChildren(walk);
                }""")
                forward = page.locator('[data-edge-key="s--g"]')
                reverse = page.locator('[data-edge-key="g--s"]')
                expect(forward).to_have_class("edge active")
                legend = page.locator(".walk-legend")
                expect(legend.locator(".walk-legend-item")).to_have_count(2)
                expect(legend.locator(".active")).to_have_count(1)
                expect(legend.locator(".visited")).to_have_count(1)
                expect(reverse).to_have_class("edge")
                previous = page.get_by_role("button", name="Previous step", exact=True)
                expect(previous).to_be_enabled()
                previous.click()
                expect(reverse).to_have_class("edge active")
                page.get_by_role("button", name="Next step", exact=True).click()
                expect(forward).to_have_class("edge active")
                page.get_by_role("button", name="Next step", exact=True).click()
                expect(forward).to_have_class("edge")
                expect(reverse).to_have_class("edge active")
                page.get_by_role("button", name="Reverse", exact=True).click()
                expect(forward).to_have_class("edge active")
                expect(reverse).to_have_class("edge")
                page.evaluate("""async () => {
                    const { renderBlockBody } = await import('./runtime/reading/reading.mjs');
                    const frame = (key, caption) => ({ active: [key], visited: [],
                        frontier: [], edges: [], state: [], caption });
                    const blocks = [
                        {kind: 'diagram', description: 'Two states.',
                         nodes: [{key:'a',label:'A',row:0,col:0},
                                 {key:'b',label:'B',row:0,col:1}], edges: [],
                         frames: [frame('a','First state'),frame('b','Second state')]},
                        {kind: 'code', language: 'python', code: 'x = 1\\nx = 2',
                         walkthrough: [{lines:'1',note:'Set one.'},{lines:'2',note:'Set two.'}]},
                        {kind:'derivation', walkthrough:true, symbols:[], groups:[{lines:[
                            {latex:'1+1=2',reason:'Add.'}, {latex:'2+1=3',reason:'Add one.'}
                        ]}]}
                    ];
                    document.querySelector('main').append(...blocks.map(renderBlockBody));
                }""")
                for selector in (
                    ".surface.diagram",
                    ".code-walkthrough",
                    ".derivation.walkthrough",
                ):
                    stepper = page.locator(selector)
                    count = stepper.locator(".diagram-controls .small, .code-walk-count")
                    previous = stepper.get_by_role(
                        "button", name=re.compile("Previous (step|stop)")
                    )
                    following = stepper.get_by_role("button", name=re.compile("Next (step|stop)"))
                    previous.click()
                    expect(count).to_contain_text("Step 2 of 2")
                    following.click()
                    expect(count).to_contain_text("Step 1 of 2")
                    page.keyboard.press("ArrowLeft")
                    expect(count).to_contain_text("Step 2 of 2")
                    page.keyboard.press("ArrowRight")
                    expect(count).to_contain_text("Step 1 of 2")
        finally:
            server.shutdown()
            worker.join(timeout=3)


def test_local_browser_preserves_defaults_and_disables_windows_port_randomization(
    course_browser: Browser,
) -> None:
    def flags(browser: Browser) -> tuple[str, set[str]]:
        session = browser.new_browser_cdp_session()
        try:
            arguments = TypeAdapter(tuple[str, ...]).validate_python(
                session.send("Browser.getBrowserCommandLine")["arguments"]
            )
        finally:
            session.detach()
        disabled = next(
            value.partition("=")[2].split(",")
            for value in reversed(arguments)
            if value.startswith("--disable-features=")
        )
        return arguments[0], set(disabled)

    executable, actual = flags(course_browser)
    with course_browser.new_context() as context:
        windows = context.new_page().evaluate("navigator.platform") == "Win32"
    with course_browser.browser_type.launch(
        executable_path=executable, headless=True, args=["--enable-automation"]
    ) as baseline:
        _, expected = flags(baseline)
    if windows:
        expected.add("TcpPortRandomizationWin")
    assert actual == expected


@pytest.mark.parametrize("missing", [None, "runtime/study/flashcards.mjs"])
def test_secondary_browser_smoke_loads_compiled_assets_and_rejects_missing_modules(
    course_browser: Browser, project: Path, missing: str | None
) -> None:
    from browser_consumer_fixture import study_smoke

    site = project / "app"
    if missing is not None:
        (site / missing).unlink()
        with pytest.raises((AssertionError, BrowserTimeout)):
            study_smoke(course_browser, site, "bfs")
    else:
        result = study_smoke(course_browser, site, "bfs")
        assert result["passed"]
        assert result["views"] == ["content", "flashcards", "practice"]
        assert result["widths"] == [390, 1440]


IMAGE_WALKTHROUGH = """async () => {
    const { renderWalkthrough } = await import('./runtime/reading/walkthrough.mjs');
    const { renderBlockBody } = await import('./runtime/reading/reading.mjs');
    const step = (action, more) => ({ action, why: 'Rows plus columns.', active: [], frontier: [],
        visited: [], edges: [], state: [], ...more });
    const block = { stage: { kind: 'figure', alt: 'Two boards.', image: 'figures/board.png' },
        steps: [step('Measure tile 1.',
                     { regions: [{ x: 0.1, y: 0.2, w: 0.25, h: 0.5, label: '3' }] }),
                step('The next state.', { frame: 'figures/board-2.png' })] };
    document.querySelector('main').replaceChildren(renderWalkthrough(block, renderBlockBody));
}"""


def test_an_image_walkthrough_outlines_regions_on_the_picture_and_swaps_frames(
    course_browser: Browser, project: Path
) -> None:
    from PIL import Image

    from tum_mcp.course.app.preview import Handler, PreviewServer

    figures = project / "app" / "figures"
    figures.mkdir(exist_ok=True)
    Image.new("RGB", (800, 400), "white").save(figures / "board.png")
    Image.new("RGB", (800, 400), "lightgray").save(figures / "board-2.png")
    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(project / "app"))
    ) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with course_browser.new_context(viewport={"width": 390, "height": 844}) as context:
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
                page.locator("[data-block-index]").first.wait_for()
                page.evaluate(IMAGE_WALKTHROUGH)
                image = page.locator(".figure-frame img")
                expect(image).to_have_js_property("complete", True)
                expect(page.locator(".figure-outline")).to_have_count(1)
                expect(page.locator(".figure-region-label")).to_have_text("3")
                picture, overlay, outline = (
                    page.locator(selector).bounding_box()
                    for selector in (".figure-frame img", ".figure-regions", ".figure-outline")
                )
                page.get_by_role("button", name="Next step", exact=True).click()
                expect(image).to_have_attribute("src", "figures/board-2.png")
                expect(page.locator(".figure-outline")).to_have_count(0)
        finally:
            server.shutdown()
            worker.join(timeout=3)
    assert picture and overlay and outline
    assert all(abs(picture[key] - overlay[key]) < 1 for key in ("x", "y", "width", "height"))
    assert abs(outline["x"] - (picture["x"] + 0.1 * picture["width"])) < 3
    assert abs(outline["width"] - 0.25 * picture["width"]) < 4


def test_a_visual_hidden_at_a_width_is_skipped_without_waiting(course_browser: Browser) -> None:
    import time

    from tum_mcp.course.app.visuals import _shoot

    with course_browser.new_context(viewport={"width": 390, "height": 900}) as context:
        page = context.new_page()
        page.set_content('<div id="shown">a</div><div id="hidden" style="display:none">b</div>')
        started = time.monotonic()
        assert _shoot(page, "#hidden", 390) is None
        assert time.monotonic() - started < 5
        assert _shoot(page, "#shown", 390)


def test_a_tree_without_a_reveal_order_keeps_unreached_nodes_faint(
    course_browser: Browser, project: Path
) -> None:
    from tum_mcp.course.app.preview import Handler, PreviewServer

    faint = TREE_WALKTHROUGH.replace("visible_nodes: shown, ", "")
    faint = faint.replace(
        "document.querySelector('main').replaceChildren",
        "block.label = 'First run'; block.variant = {label: 'Second run', "
        "steps: structuredClone(block.steps)}; block.contrast = 'Independent restart.'; "
        "document.querySelector('main').replaceChildren",
    )
    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(project / "app"))
    ) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with course_browser.new_context() as context:
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
                page.locator("[data-block-index]").first.wait_for()
                page.evaluate(faint)
                leaf, root = (
                    page.locator('[data-node-key="o"]'),
                    page.locator('[data-node-key="a"]'),
                )
                expect(leaf).to_have_attribute("visibility", "visible")
                expect(leaf).to_have_class(re.compile(r"\bunreached\b"))
                expect(
                    page.locator(".walk-legend").get_by_text("Not reached yet", exact=True)
                ).to_be_visible()
                expect(root).not_to_have_class(re.compile(r"\bunreached\b"))
                page.get_by_role("button", name="Next step", exact=True).click()
                expect(leaf).not_to_have_class(re.compile(r"\bunreached\b"))
                page.get_by_role("button", name="Previous step", exact=True).click()
                page.get_by_role("button", name="Second run", exact=True).click()
                expect(leaf).to_have_class(re.compile(r"\bunreached\b"))
        finally:
            server.shutdown()
            worker.join(timeout=3)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_cutoff_and_discarded_nodes_are_reached_and_legend_respects_state_precedence(
    course_browser: Browser, project: Path, theme: str
) -> None:
    from tum_mcp.course.app.preview import Handler, PreviewServer

    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(project / "app"))
    ) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
                page.locator("[data-block-index]").first.wait_for()
                page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
                page.evaluate("""async () => {
                  const { renderWalkthrough } = await import('./runtime/reading/walkthrough.mjs');
                  const nodes = 'abcdef'.split('').map(key => ({key, label: key.toUpperCase()}));
                  const edges = 'bcdef'.split('').map(end => ({start:'a', end, directed:true}));
                  const step = (active, frontier, cutoff, visited, discarded) =>
                    ({action:'Discard E after its repeated-state test.',
                      why:'E repeats a reached state. C stops at the depth limit.',
                      active, frontier, cutoff, visited, discarded, edges:[], state:[]});
                  const block = {stage:{kind:'diagram', layout:'tree',
                    description:'Tree', nodes, edges},
                    steps:[step(['a','c','e'], ['b','c','e'], ['c'],
                                ['b','c','d','e'], ['e']),
                           step(['a'], [], [], ['d'], [])]};
                  document.querySelector('main').replaceChildren(
                    renderWalkthrough(block, () => null));
                }""")
                legend = page.locator(".walk-legend")
                expect(legend.get_by_text("Cut off", exact=True)).to_be_visible()
                expect(legend.get_by_text("Discarded", exact=True)).to_be_visible()
                states = [
                    ("a", "active"),
                    ("b", "frontier"),
                    ("c", "cutoff"),
                    ("d", "visited"),
                    ("e", "discarded"),
                ]
                for key, state in states:
                    element = page.locator(f'[data-node-key="{key}"]')
                    expect(element).to_have_class(re.compile(rf"\b{state}\b"))
                    for other in {"active", "frontier", "cutoff", "visited", "discarded"} - {state}:
                        expect(element).not_to_have_class(re.compile(rf"\b{other}\b"))
                expect(page.locator('[data-node-key="f"]')).to_have_class(
                    re.compile(r"\bunreached\b")
                )
                expect(page.locator('[data-node-key="c"]')).not_to_have_class(
                    re.compile(r"\bunreached\b")
                )
                expect(page.locator('[data-node-key="e"]')).not_to_have_class(
                    re.compile(r"\bunreached\b")
                )
                page.screenshot(path=str(project.parent / f"discarded-graph-{theme}.png"))
                page.get_by_role("button", name="Next step", exact=True).click()
                expect(page.locator('[data-node-key="e"]')).not_to_have_class(
                    re.compile(r"\b(discarded|unreached)\b")
                )
                expect(page.locator('[data-node-key="c"]')).not_to_have_class(
                    re.compile(r"\bunreached\b")
                )
                page.evaluate(TREE_WALKTHROUGH)
                expect(
                    page.locator(".walk-legend").get_by_text("Cut off", exact=True)
                ).to_have_count(0)
                expect(
                    page.locator(".walk-legend").get_by_text("Discarded", exact=True)
                ).to_have_count(0)
                # Explicitly shown nodes without a semantic mark still have a visible style.
                page.evaluate("""async () => {
                  const { renderWalkthrough } = await import('./runtime/reading/walkthrough.mjs');
                  const first = {action:'Inspect the input.', why:'No node has been selected.',
                    active:[], frontier:[], visited:[], edges:[], state:[],
                    visible_nodes:['a','b']};
                  const last = {...first, action:'Select A.', active:['a']};
                  document.querySelector('main').replaceChildren(renderWalkthrough({
                    stage:{kind:'diagram', description:'A pair.', nodes:[
                      {key:'a',label:'A'}, {key:'b',label:'B'}], edges:[]},
                    steps:[first,last]}, () => null));
                }""")
                expect(
                    page.locator(".walk-legend").get_by_text("No current role", exact=True)
                ).to_be_visible()
        finally:
            server.shutdown()
            worker.join(timeout=3)


def test_search_ignores_discarded_node_keys(course_browser: Browser, project: Path) -> None:
    server, worker = _serve(project)
    try:
        with course_browser.new_context() as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
            page.locator("[data-block-index]").first.wait_for()
            matches = page.evaluate("""async () => {
                const { default: data } = await import('./data.mjs');
                const block = data.units[0].blocks[0];
                block.discarded = ['discardednodeidentifier'];
                block.paragraphs = ['Searchable explanationword.'];
                const { search } = await import('./runtime/shell/search.mjs');
                return [search('discardednodeidentifier').length,
                        search('explanationword').length];
            }""")
            assert matches == [0, 1]
    finally:
        server.shutdown()
        worker.join(timeout=3)


def test_search_finds_a_definition_by_its_section_title_and_its_term(
    course_browser: Browser, project: Path
) -> None:
    # Release gate: a definition titled apart from its term shows that title as a heading,
    # yet search indexed only the term, so the heading on the page found nothing.
    server, worker = _serve(project)
    try:
        with course_browser.new_context() as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
            page.locator("[data-block-index]").first.wait_for()
            titles = page.evaluate("""async () => {
                const { default: data } = await import('./data.mjs');
                data.units[0].blocks.push({ kind: 'definition', key: 'threshold',
                    title: 'Frontier threshold', term: 'Relaxation',
                    statement: 'Lower a distance estimate.', sources: [] });
                const { search } = await import('./runtime/shell/search.mjs');
                return ['Frontier threshold', 'Relaxation'].map(query =>
                    search(query)[0]?.title);
            }""")
            # Each is a title hit, so it ranks first.
            assert titles == ["Frontier threshold", "Relaxation"]
    finally:
        server.shutdown()
        worker.join(timeout=3)


LONG_WALK = """async ({ count, long }) => {
    const { renderWalkthrough } = await import('./runtime/reading/walkthrough.mjs');
    const why = long ? 'This reason is long on purpose. '.repeat(40) : 'Deepest first.';
    const nodes = [{ key: 'a', label: 'A', row: 0, col: 0 },
        { key: 'b', label: 'B', row: 0, col: 1 }];
    const steps = Array.from({ length: count }, (_, i) => ({
        subgoal: `Limit ${Math.floor(i * 3 / count)}`, action: `Step number ${i + 1}.`, why,
        active: [i % 2 ? 'b' : 'a'], frontier: [], visited: [], edges: [], state: [] }));
    const walk = renderWalkthrough({ stage: { kind: 'diagram', description: 'Two nodes.',
        nodes, edges: [{ start: 'a', end: 'b' }] }, steps }, () => null);
    const filler = document.createElement('div'); filler.style.height = '2000px';
    const top = document.createElement('div'); top.style.height = '600px';
    document.querySelector('main').replaceChildren(top, walk, filler);
}"""


def _serve(project: Path):
    from tum_mcp.course.app.preview import Handler, PreviewServer

    server = PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(project / "app")))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    return server, worker


def test_a_long_walkthrough_keeps_one_row_of_adjacent_controls_and_jumps(
    course_browser: Browser, project: Path
) -> None:
    server, worker = _serve(project)
    try:
        for width in (1440, 390):
            with course_browser.new_context(viewport={"width": width, "height": 800}) as context:
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
                page.locator("[data-block-index]").first.wait_for()
                page.evaluate(LONG_WALK, {"count": 60, "long": False})
                controls = page.locator(".walk-controls")
                expect(controls.locator(".walk-dot")).to_have_count(0)
                boxes = page.evaluate(
                    """() => ['Previous step', 'Next step', 'All steps', 'jump'].map(name => {
                        const button = [...document.querySelectorAll('.walk-controls button')]
                            .find(item => name === 'jump' ? item.matches('.walk-jump')
                                : (item.getAttribute('aria-label') || item.textContent) === name);
                        const box = button.getBoundingClientRect();
                        return { top: box.top, bottom: box.bottom,
                            left: box.left, right: box.right };
                    })"""
                )
                previous, following, whole, position = boxes
                assert max(box["top"] for box in boxes) < min(box["bottom"] for box in boxes)
                assert 0 <= position["left"] - previous["right"] <= 8
                assert 0 <= following["left"] - position["right"] <= 8
                assert whole["right"] <= width
                jump = controls.locator(".walk-jump")
                expect(jump.locator(".walk-jump-count")).to_have_text("Step 1 of 60")
                expect(jump.locator(".walk-jump-group")).to_have_text("Limit 0")
                jump.click()
                page.locator(".walk-menu-group").nth(2).click()
                expect(jump.locator(".walk-jump-count")).to_have_text("Step 41 of 60")
                expect(jump).to_be_focused()
                jump.click()
                expect(page.locator('.walk-menu-step[aria-current="step"]')).to_be_focused()
                page.keyboard.press("ArrowDown")
                page.keyboard.press("Enter")
                expect(jump.locator(".walk-jump-count")).to_have_text("Step 42 of 60")
                jump.click()
                page.keyboard.press("Escape")
                expect(page.locator(".walk-menu")).to_be_hidden()
                page.keyboard.press("ArrowRight")
                expect(jump.locator(".walk-jump-count")).to_have_text("Step 43 of 60")
                page.keyboard.press("ArrowLeft")
                expect(jump.locator(".walk-jump-count")).to_have_text("Step 42 of 60")
    finally:
        server.shutdown()
        worker.join(timeout=3)


def test_stepping_a_long_explanation_keeps_the_page_still(
    course_browser: Browser, project: Path
) -> None:
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 1280, "height": 700}) as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
            page.locator("[data-block-index]").first.wait_for()
            page.evaluate(LONG_WALK, {"count": 26, "long": True})
            centre = "item => item.scrollIntoView({block: 'center'})"
            page.locator(".walk-controls").evaluate(centre)
            place = """() => [
                Math.round(document.scrollingElement.scrollTop
                    + document.querySelector('main').scrollTop),
                Math.round(document.querySelector('.walk-controls').getBoundingClientRect().top)]"""
            before = page.evaluate(place)
            assert 0 < before[1] < 700, "the controls sit in view under the picture"
            following = page.get_by_role("button", name="Next step", exact=True)
            for number in range(2, 6):
                following.click()
                expect(page.locator(".walk-jump-count")).to_have_text(f"Step {number} of 26")
                assert page.evaluate(place) == before
    finally:
        server.shutdown()
        worker.join(timeout=3)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_grid_stage_marks_cells_draws_moves_and_keeps_written_values(
    course_browser: Browser, project: Path, theme: str
) -> None:
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
            page.locator("[data-block-index]").first.wait_for()
            page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
            page.evaluate("""async () => {
                const { renderWalkthrough } = await import('./runtime/reading/walkthrough.mjs');
                const at = (grid, cell, mark) => ({ grid, cell, mark });
                const stage = { kind: 'grid', description: 'Start and goal.', grids: [
                    { key: 'start', label: 'Start', cells: [['1', ''], ['', '2']],
                      row_labels: ['0', '1'], col_labels: ['0', '1'] },
                    { key: 'goal', label: 'Goal', cells: [['', '1'], ['2', '']],
                      shaded: ['2:2'] }] };
                const steps = [
                    { action: 'Tile 1.', why: 'One column right.', state: [],
                      grid_marks: [at('start', '1:1', 'active'), at('goal', '1:2', 'active')],
                      grid_arrows: [{ start: { grid: 'start', cell: '1:1' },
                        end: { grid: 'goal', cell: '1:2' }, label: '0 + 1' }] },
                    { action: 'Tile 2.', why: 'One row down, one left.', state: [],
                      grid_marks: [at('start', '1:1', 'visited'), at('start', '2:2', 'active'),
                        at('goal', '1:1', 'discarded'), at('goal', '1:1', 'frontier')],
                      grid_values: [{ grid: 'start', cell: '1:2', value: '1' }],
                      grid_arrows: [{ start: { grid: 'start', cell: '2:2' },
                        end: { grid: 'start', cell: '1:1' } }] },
                    { action: 'Done.', why: 'Written values stay.', state: [], grid_marks: [] }];
                const walk = renderWalkthrough({ stage, steps }, () => null);
                document.querySelector('main').replaceChildren(walk);
            }""")
            cell = lambda key: page.locator(f'[data-cell="{key}"]')  # noqa: E731
            expect(cell("start:1:1")).to_have_class("grid-cell active")
            expect(cell("goal:1:2")).to_have_class("grid-cell active")
            expect(page.locator(".grid-arrow")).to_have_count(1)
            expect(page.locator(".grid-arrow-label")).to_have_text("0 + 1")
            expect(page.locator(".walk-legend .walk-legend-item")).to_have_text(
                ["Current", "Discarded", "Done", "Shaded", "No current role"]
            )
            page.get_by_role("button", name="Next step", exact=True).click()
            expect(cell("start:1:1")).to_have_class("grid-cell visited")
            expect(cell("start:2:2")).to_have_class("grid-cell active")
            expect(cell("goal:1:2")).to_have_class("grid-cell")
            expect(cell("goal:1:1")).to_have_class("grid-cell discarded")
            page.screenshot(path=str(project.parent / f"discarded-grid-{theme}.png"))
            elbow = re.compile(r"^M\S+ \S+L\S+ \S+L")
            expect(page.locator(".grid-arrow")).to_have_attribute("d", elbow)
            expect(page.locator(".grid-arrow-label")).to_have_count(0)
            value = page.locator(".grid-value").nth(1)
            expect(value).to_have_text("1")
            page.get_by_role("button", name="Next step", exact=True).click()
            expect(page.locator(".grid-arrow")).to_have_count(0)
            expect(cell("goal:1:1")).to_have_class("grid-cell")
            expect(value).to_have_text("1")
            page.get_by_role("button", name="Previous step", exact=True).click()
            page.get_by_role("button", name="Previous step", exact=True).click()
            expect(value).to_have_text("")
    finally:
        server.shutdown()
        worker.join(timeout=3)


GRID_CLEARANCE = """() => {
    const hits = [];
    for (const figure of document.querySelectorAll('.grid-figure')) {
        const values = [...figure.querySelectorAll('.grid-value')]
            .filter(item => item.textContent.trim()).map(item => item.getBBox());
        const cells = [...figure.querySelectorAll('.grid-cell rect')].map(item => item.getBBox());
        const meets = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width
            && a.y < b.y + b.height && b.y < a.y + a.height;
        for (const path of figure.querySelectorAll('.grid-arrow')) {
            const points = [...path.getAttribute('d').matchAll(/[ML]([-\\d.]+) ([-\\d.]+)/g)]
                .map(match => [Number(match[1]), Number(match[2])]);
            const boxes = points.slice(1).map(([x, y], index) => {
                const [px, py] = points[index];
                return { x: Math.min(x, px) - 3, y: Math.min(y, py) - 3,
                    width: Math.abs(x - px) + 6, height: Math.abs(y - py) + 6 };
            });
            const [hx, hy] = points.at(-1);
            boxes.push({ x: hx - 9, y: hy - 9, width: 18, height: 18 });
            for (const box of boxes) {
                if (values.some(value => meets(box, value))) hits.push('arrow');
            }
        }
        for (const label of figure.querySelectorAll('.grid-arrow-label')) {
            const box = label.getBBox();
            if ([...values, ...cells].some(item => meets(box, item))) hits.push(label.textContent);
        }
    }
    return hits;
}"""


@pytest.mark.parametrize("width", [1440, 390])
def test_grid_arrows_and_labels_never_cover_a_cell_value(
    course_browser: Browser, project: Path, width: int
) -> None:
    scenarios = json.loads(
        (Path(__file__).parents[1] / "fixtures/grid_scenarios.json").read_bytes()
    )
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": width, "height": 900}) as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
            page.locator("[data-block-index]").first.wait_for()
            page.evaluate(
                """async block => {
                    const { renderBlockBody } = await import('./runtime/reading/reading.mjs');
                    document.querySelector('main').replaceChildren(renderBlockBody(block));
                }""",
                scenarios["static"],
            )
            expect(page.locator(".grid-arrow")).to_have_count(1)
            assert page.evaluate(GRID_CLEARANCE) == []
            for block in scenarios["walkthroughs"]:
                page.evaluate(
                    """async block => {
                        const { renderWalkthrough } =
                            await import('./runtime/reading/walkthrough.mjs');
                        const walk = renderWalkthrough(block, () => null);
                        document.querySelector('main').replaceChildren(walk);
                    }""",
                    block,
                )
                following = page.get_by_role("button", name="Next step", exact=True)
                for number in range(len(block["steps"])):
                    assert page.evaluate(GRID_CLEARANCE) == [], (block["key"], number + 1)
                    following.click()
    finally:
        server.shutdown()
        worker.join(timeout=3)


def _rebuild_with_blocks(project: Path, blocks: list[dict]) -> None:
    from documents import content_file

    from tum_mcp.course.app.build import build

    path = content_file(project, "study")
    content = json.loads(path.read_bytes())
    unit = next(item for item in content["units"] if item["key"] == "graphs")
    unit["blocks"] += [{"sources": ["graphs"], **block} for block in blocks]
    path.write_text(json.dumps(content))
    build(project, publish=False)


# Selects the text from the start of `first` to the end of `last` in the reading view, outside
# definition headings.
SELECT_PASSAGE = """([first, last]) => {
    const root = document.querySelector('.commented-reading > div');
    const find = part => {
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        let text;
        while ((text = walker.nextNode())
            && (!text.data.includes(part) || text.parentElement.closest('.definition-heading')));
        return text;
    };
    const start = find(first), end = find(last), range = document.createRange();
    range.setStart(start, start.data.indexOf(first));
    range.setEnd(end, end.data.indexOf(last) + last.length);
    getSelection().removeAllRanges(); getSelection().addRange(range);
}"""


def test_a_definition_titled_apart_from_its_term_shows_its_title_as_a_heading(
    course_browser: Browser, project: Path
) -> None:
    # U1: RtS scheduling lost 4 of its 10 headings ("Problems and metrics" among them) because
    # a definition's own title was never shown. It shows as a heading above its term, inside
    # the section the definition continues, one level below that section's heading at most.
    statement = "A short statement."
    _rebuild_with_blocks(
        project,
        [
            {
                "kind": "text",
                "key": "intro",
                "title": "Intro section",
                "paragraphs": ["Scheduling starts here."],
            },
            {
                "kind": "definition",
                "key": "notation",
                "title": "Problems and metrics",
                "term": "Three-field notation",
                "statement": statement,
                "level": 3,
            },
            {
                "kind": "definition",
                "key": "lateness",
                "title": "Lateness",
                "term": "Lateness",
                "statement": statement,
            },
            {"kind": "definition", "key": "tardiness", "term": "Tardiness", "statement": statement},
            # Content valid on 0.29.1: a titled definition left at the default level 1 inside
            # a level-2 section, before a level-3 subsection of that section.
            {"kind": "text", "title": "Sub", "level": 2, "paragraphs": ["Deeper."]},
            {
                "kind": "definition",
                "title": "Slack heading",
                "term": "Slack time",
                "statement": statement,
            },
            {"kind": "text", "title": "Subsub", "level": 3, "paragraphs": ["Deeper still."]},
        ],
    )
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#graphs/content")
            section = page.locator('section.read-section[data-block="intro"]')
            heading = section.get_by_role("heading", name="Problems and metrics")
            expect(heading).to_be_visible()
            # Level 3 right under a level-1 section would skip a level: it shows at level 2.
            assert heading.evaluate("element => element.localName") == "h3"
            assert (
                section.get_by_role("heading", name="Intro section").evaluate(
                    "element => element.localName"
                )
                == "h2"
            )
            # The heading sits right above its term; no section, block index or list changes.
            expect(page.locator('[data-block="notation"]')).to_have_class("definition-item")
            assert heading.evaluate(
                """element => [element.getAttributeNames(), element.nextElementSibling
                    .firstElementChild.dataset.block]"""
            ) == [["class"], "notation"]
            expect(section.locator("dl.definitions dt")).to_have_text(
                ["Three-field notation", "Lateness", "Tardiness"]
            )
            # A title equal to the term, or none, shows no heading.
            expect(page.get_by_role("heading", name="Lateness")).to_have_count(0)
            outline = page.locator(".page-outline a")
            expect(outline.filter(has_text="Problems and metrics")).to_have_count(1)
            expect(outline.filter(has_text="Lateness")).to_have_count(0)
            # In the outline it is an entry under its section's heading.
            nested = page.locator(
                ".page-outline li", has=page.locator(":scope > a", has_text="Intro section")
            )
            expect(nested.locator("ol a", has_text="Problems and metrics")).to_have_count(1)
            # Below a deeper section it stays below that section's heading, so the next
            # subsection skips no level and stays nested under its own section.
            levels = [
                page.get_by_role("heading", name=re.compile(f"^{name}")).evaluate(
                    "element => element.localName"
                )
                for name in ("Sub(?!sub)", "Slack heading", "Subsub")
            ]
            assert levels == ["h3", "h4", "h4"]
            sub = page.locator(
                ".page-outline li",
                has=page.locator(":scope > a", has_text=re.compile("^Sub(?!sub)")),
            )
            expect(sub.locator("ol a")).to_have_text(["Slack heading", "Subsub"])
    finally:
        server.shutdown()
        worker.join(timeout=3)


def test_a_definition_heading_leaves_every_other_element_as_it_was(
    course_browser: Browser, project: Path
) -> None:
    # Sections, block indexes and passages are what comments, exercise labels and fields are
    # keyed by. With its title equal to its term, a definition renders exactly as in 0.29.1,
    # so giving it a title of its own may add the heading and nothing else.
    server, worker = _serve(project)
    try:
        with course_browser.new_context() as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#graphs/content")
            page.locator("[data-block-index]").first.wait_for()
            compared = page.evaluate("""async () => {
                const { renderReading } = await import('./runtime/reading/reading.mjs');
                const text = (title, paragraph) => ({ kind: 'text', title,
                    paragraphs: [paragraph], points: [], sources: [] });
                const term = (title, word, level) => ({ kind: 'definition', title, term: word,
                    statement: `${word} means this.`, level, sources: [] });
                const blocks = [
                    term('Opening title', 'First', 3), term(undefined, 'Second'),
                    text('Part one', 'Read on.'), term('Mid title', 'Third', 2),
                    text(undefined, 'Then this.'), term('Late title', 'Fourth', 1),
                    term('Fifth', 'Fifth'), text('Part two', 'More.'),
                ];
                const plain = blocks.map(block => block.kind === 'definition' && block.title
                    ? { ...block, title: block.term } : block);
                const shown = renderReading({ blocks }, { withVideo: false });
                const levels = [...shown.querySelectorAll('.definition-heading')]
                    .map(item => [item.textContent, item.localName]);
                shown.querySelectorAll('.definition-heading').forEach(item => item.remove());
                return { levels, same: shown.innerHTML === renderReading({ blocks: plain },
                    { withVideo: false }).innerHTML };
            }""")
    finally:
        server.shutdown()
        worker.join(timeout=3)
    assert compared == {
        # One level below its section's heading, whatever level it was saved with: the
        # opening section has none (level 1, h2) and "Part one" is level 1 (h2).
        "levels": [["Opening title", "h2"], ["Mid title", "h3"], ["Late title", "h3"]],
        "same": True,
    }


LOCATE_STUDY_PASSAGE = """async anchor => {
    const { locatePassage } = await import('./runtime/comments/anchors.mjs');
    const { default: data } = await import('./data.mjs');
    const root = document.querySelector('.commented-reading > div');
    const found = locatePassage(root, data.units.find(unit => unit.key === 'graphs'), anchor);
    return found && { gone: Boolean(found.gone), text: found.range?.toString(),
        section: found.section?.dataset.blockIndex };
}"""

# The text of each range the page draws as a saved note.
MARKED_PASSAGES = """() => [...(CSS.highlights.get('study-comments') || [])]
    .map(range => range.toString())"""

# Whether a note's popover or a definition heading's term bubble is open.
CLICK_STATE = """() => ({
    popover: Boolean(document.querySelector('.comment-popover:popover-open')),
    bubble: Boolean(document.querySelector('.definition-heading .term-bubble')),
})"""

# Saves an anchor from the passage the page selection (SELECT_PASSAGE) holds.
SELECTED_ANCHOR = """async () => {
    const { selectedPassage } = await import('./runtime/comments/anchors.mjs');
    const { default: data } = await import('./data.mjs');
    const root = document.querySelector('.commented-reading > div');
    return selectedPassage(root, data.units.find(unit => unit.key === 'graphs'))?.anchor ?? null;
}"""


def test_comments_around_a_titled_definition_are_placed_and_saved_as_before(
    course_browser: Browser, project: Path
) -> None:
    # Comments saved while a definition showed no heading (as 0.29.1 shows every definition)
    # on the passage right before it, right after it and across it stay where they were once
    # its title shows: the heading is no passage text, so quotes and context read as before.
    from documents import content_file

    from tum_mcp.course.app.build import build
    from tum_mcp.course.app.comments import read_comments

    _rebuild_with_blocks(
        project,
        [
            {
                "kind": "text",
                "title": "Intro section",
                "paragraphs": ["Scheduling starts here."],
            },
            {
                "kind": "definition",
                "key": "notation",
                "title": "Three-field notation",
                "term": "Three-field notation",
                "statement": "A short statement.",
            },
            {"kind": "text", "paragraphs": ["The moved sentence lives here."]},
        ],
    )
    notes = {
        "before": ("starts here", "starts here"),
        "after": ("moved sentence", "moved sentence"),
        "across": ("starts here", "Three-field"),
    }
    deletes: list[str] = []
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
            page = context.new_page()
            page.on(
                "request",
                lambda request: (
                    deletes.append(request.post_data or "")
                    if request.method == "POST" and '"delete"' in (request.post_data or "")
                    else None
                ),
            )
            page.goto(f"http://127.0.0.1:{server.server_port}/#graphs/content")
            expect(page.get_by_text("The moved sentence lives here.")).to_be_visible()
            for count, (text, passage) in enumerate(notes.items(), start=1):
                page.evaluate(SELECT_PASSAGE, list(passage))
                page.keyboard.press("Control+Alt+m")
                page.get_by_role("textbox", name="Comment", exact=True).fill(text)
                page.get_by_role("button", name="Save", exact=True).click()
                expect(page.locator(f'.comment-marker[data-count="{count}"]')).to_be_visible()
            # A triple-click on the paragraph above the definition ends the selection at the
            # start of the element after it, which becomes the heading once the title shows.
            toolbar = page.locator(".selection-toolbar")
            page.get_by_text("Scheduling starts here.").click(click_count=3)
            expect(toolbar).to_be_visible()
            tripled = page.evaluate(SELECTED_ANCHOR)
            page.evaluate("getSelection().removeAllRanges()")
            saved = {item["text"]: item for item in read_comments(project)["comments"]}
            placed = {
                text: page.evaluate(LOCATE_STUDY_PASSAGE, item["anchor"])
                for text, item in saved.items()
            }
            path = content_file(project, "study")
            content = json.loads(path.read_bytes())
            unit = next(item for item in content["units"] if item["key"] == "graphs")
            next(block for block in unit["blocks"] if block.get("key") == "notation")["title"] = (
                "Problems and metrics"
            )
            path.write_text(json.dumps(content))
            build(project, publish=False)
            page.reload()
            expect(page.get_by_role("heading", name="Problems and metrics")).to_be_visible()
            page.wait_for_load_state("networkidle")
            located = {
                text: page.evaluate(LOCATE_STUDY_PASSAGE, item["anchor"])
                for text, item in saved.items()
            }
            # The same passages selected again save the same anchors, across the heading too.
            again = {}
            for text in notes:
                page.evaluate(SELECT_PASSAGE, list(notes[text]))
                again[text] = page.evaluate(SELECTED_ANCHOR)
            page.get_by_text("Scheduling starts here.").click(click_count=3)
            expect(toolbar).to_be_visible()
            tripled_again = page.evaluate(SELECTED_ANCHOR)
            page.evaluate("getSelection().removeAllRanges()")
            # The notes are drawn on their passages only, never on the heading between them.
            marked = page.evaluate(MARKED_PASSAGES)
            # A heading with a term reference holds a button; a selection may still cross it.
            next(block for block in unit["blocks"] if block.get("key") == "notation")["title"] = (
                "Problems and {{Three-field notation}}"
            )
            path.write_text(json.dumps(content))
            build(project, publish=False)
            page.reload()
            expect(page.locator(".definition-heading button")).to_have_count(1)
            page.wait_for_load_state("networkidle")
            page.evaluate(SELECT_PASSAGE, list(notes["across"]))
            across_term = page.evaluate(SELECTED_ANCHOR)
            marked_term = page.evaluate(MARKED_PASSAGES)
            page.evaluate("getSelection().removeAllRanges()")
            # Clicks on the heading reach it: its term opens, and no note opens.
            heading = page.locator(".definition-heading")
            heading.locator("button").click()
            term_click = page.evaluate(CLICK_STATE)
            page.mouse.click(5, 5)
            box = heading.bounding_box()
            assert box
            page.mouse.click(box["x"] + 5, box["y"] + box["height"] / 2)
            heading_click = page.evaluate(CLICK_STATE)
            page.mouse.click(5, 5)
            # A click on a note's own text still opens it.
            x, y = page.evaluate("""() => {
                const box = [...CSS.highlights.get('study-comments')][0].getClientRects()[0];
                return [box.left + 2, box.top + box.height / 2];
            }""")
            page.mouse.click(x, y)
            passage_click = page.evaluate(CLICK_STATE)
    finally:
        server.shutdown()
        worker.join(timeout=3)
    assert all(item and not item["gone"] for item in placed.values())
    # Each is placed in the section it was saved in, on the same text; the range across the
    # definition now also spans the heading drawn between its two ends.
    crossing = located.pop("across")
    assert crossing == {
        **placed.pop("across"),
        "text": "starts here.Problems and metricsThree-field",
    }
    assert located == placed
    for text, anchor in again.items():
        kept = {key: saved[text]["anchor"][key] for key in anchor if key != "unit_revision"}
        assert {key: anchor[key] for key in kept} == kept
    assert tripled["quote"] == "Scheduling starts here."
    assert {**tripled_again, "unit_revision": None} == {**tripled, "unit_revision": None}
    assert deletes == []
    assert [item["id"] for item in read_comments(project)["comments"]] == [
        item["id"] for item in saved.values()
    ]
    for drawn in (marked, marked_term):
        assert not any("Problems" in text for text in drawn)
        assert all(word in "".join(drawn) for word in ("starts here", "moved", "Three-field"))
    assert term_click == {"popover": False, "bubble": True}
    assert heading_click == {"popover": False, "bubble": False}
    assert passage_click["popover"]
    assert across_term is not None
    assert across_term["quote"] == saved["across"]["anchor"]["quote"]


def test_a_note_saved_on_a_definition_by_a_development_build_hides_no_other_note(
    course_browser: Browser, project: Path
) -> None:
    # Gate review: builds between 0.29.1 and this one gave a titled definition its own section
    # and saved notes after it with that definition's index and title. Such a note matched the
    # definition entry, which holds no passage, and the error hid every note on the lesson.
    _rebuild_with_blocks(
        project,
        [
            {"kind": "text", "title": "Intro section", "paragraphs": ["Scheduling starts here."]},
            {
                "kind": "definition",
                "key": "notation",
                "title": "Problems and metrics",
                "term": "Three-field notation",
                "statement": "A short statement.",
            },
            {"kind": "text", "paragraphs": ["The sentence after it."]},
        ],
    )
    raw = project / ".tum-mcp/comments.json"
    requests: list[str] = []
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
            page = context.new_page()
            page.on(
                "request",
                lambda request: (
                    requests.append(request.post_data or "") if request.method == "POST" else None
                ),
            )
            page.goto(f"http://127.0.0.1:{server.server_port}/#graphs/content")
            expect(page.get_by_text("The sentence after it.")).to_be_visible()
            page.evaluate(SELECT_PASSAGE, ["starts here", "starts here"])
            page.keyboard.press("Control+Alt+m")
            page.get_by_role("textbox", name="Comment", exact=True).fill("A valid note")
            page.get_by_role("button", name="Save", exact=True).click()
            expect(page.locator('.comment-marker[data-count="1"]')).to_be_visible()
            document = json.loads(raw.read_bytes())
            [valid] = document["comments"]
            blocks = page.evaluate(
                """async () => (await import('./data.mjs')).default.units
                    .find(unit => unit.key === 'graphs').blocks.map(block => block.key ?? null)"""
            )
            legacy = valid["anchor"] | {
                "block_index": blocks.index("notation"),
                "block_title": "Problems and metrics",
                "quote": "The sentence after it.",
                "prefix": "A short statement.",
                "suffix": "",
                "version": 2,
            }
            document["comments"].append(valid | {"id": str(uuid4()), "anchor": legacy})
            raw.write_text(json.dumps(document), encoding="utf-8")
            requests.clear()
            page.reload()
            expect(page.get_by_text("The sentence after it.")).to_be_visible()
            page.wait_for_load_state("networkidle")
            # The valid note shows on its section; the other is left unplaced beside the
            # definition it was saved on, where it can still be read, and nothing is deleted.
            markers = page.locator(".comment-marker")
            expect(markers).to_have_count(2)
            expect(page.locator(".comment-error")).to_have_text(["", ""])
            labels = markers.evaluate_all("items => items.map(item => item.ariaLabel)")
    finally:
        server.shutdown()
        worker.join(timeout=3)
    assert labels == ["1 comment on Intro section", "1 comment on Problems and metrics"]
    assert requests == []


@pytest.mark.parametrize(
    ("latex", "quote"),
    [
        (r"x, y \quad z", "x, y z"),
        # A \quad hidden from the line breaks by the parentheses, then a ~ space KaTeX draws.
        (r"f(x,\quad~y)", "f(x, y)"),
    ],
)
def test_a_note_saved_on_a_formula_by_the_released_app_survives_an_unchanged_reload(
    course_browser: Browser, project: Path, latex: str, quote: str
) -> None:
    # Release gate: 0.29.1 read "x, y \quad z" as "x, y z" and saved that quote. Grouping the
    # formula's relations for layout read it as "x,y z", so the unchanged note was reported
    # gone, a delete request was posted and the note was removed from storage. Cutting
    # "f(x,\quad~y)" between its relations likewise dropped the space of its ~.
    from tum_mcp.course.app.build import read_content, unit_revision
    from tum_mcp.course.app.comment_models import Anchor, Create
    from tum_mcp.course.app.comments import change_comment, read_comments

    _rebuild_with_blocks(
        project,
        [
            {
                "kind": "formula",
                "title": "Coordinate pairs",
                "latex": latex,
                "plain": "x, y and z",
                "symbols": [{"symbol": r"\(x\)", "meaning": "the first coordinate"}],
            }
        ],
    )
    unit = next(item for item in read_content(project).units if item.key == "graphs")
    current = read_comments(project)
    saved = change_comment(
        project,
        Create(
            op="create",
            id=uuid4(),
            course_identity=current["course_identity"],
            expected_revision=current["revision"],
            text="Why a quad here?",
            anchor=Anchor(
                unit_key=unit.key,
                unit_revision=unit_revision(unit),
                block_index=len(unit.blocks) - 1,
                block_title="Coordinate pairs",
                # As 0.29.1 saved a selection of the whole formula.
                quote=quote,
            ),
        ),
    )
    requests: list[str] = []
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
            page = context.new_page()
            page.on(
                "request",
                lambda request: (
                    requests.append(request.post_data or "") if request.method == "POST" else None
                ),
            )
            page.goto(f"http://127.0.0.1:{server.server_port}/#graphs/content")
            expect(page.locator(".tex-equation .katex").last).to_be_visible()
            page.wait_for_load_state("networkidle")
            expect(page.locator('.comment-marker[data-count="1"]')).to_be_visible()
            [anchor] = [item["anchor"] for item in saved["comments"]]
            located = page.evaluate(LOCATE_STUDY_PASSAGE, anchor)
    finally:
        server.shutdown()
        worker.join(timeout=3)
    assert requests == []
    assert located == {"gone": False, "text": located["text"], "section": located["section"]}
    assert [item["text"] for item in read_comments(project)["comments"]] == ["Why a quad here?"]


def test_the_outline_shows_a_heading_with_math_once(course_browser: Browser, project: Path) -> None:
    # U2: QC's outline read "Decode ∣ 𝛽 11 ⟩ ∣β 11⟩": innerText also read KaTeX's MathML copy.
    _rebuild_with_blocks(
        project,
        [
            {
                "kind": "text",
                "title": r"Decode \(\lvert\beta_{11}\rangle\)",
                "paragraphs": ["Apply the inverse circuit."],
                "points": [],
            }
        ],
    )
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#graphs/content")
            expect(page.locator(".read-section h2 .katex").first).to_be_visible()
            entry = page.locator(".page-outline a").filter(has_text="Decode")
            expect(entry).to_have_count(1)
            text = entry.evaluate("link => link.textContent")
            assert text.count("β") == 1 and text.count("⟩") == 1, text
    finally:
        server.shutdown()
        worker.join(timeout=3)


def test_a_tree_node_whose_value_repeats_its_label_shows_it_once(
    course_browser: Browser, project: Path
) -> None:
    # U4a: the RtS Bratley tree's root read "start start": its value repeated its label.
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 1440, "height": 900}) as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#bfs/content")
            page.locator("[data-block-index]").first.wait_for()
            page.evaluate(
                """async () => {
                    const { renderWalkthrough } = await import('./runtime/reading/walkthrough.mjs');
                    const stage = { kind: 'diagram', layout: 'tree', description: 'A tree.',
                        nodes: [{ key: 'r', label: 'start' }, { key: 'a', label: 'T1' }],
                        edges: [{ start: 'r', end: 'a', directed: true }] };
                    const step = { action: 'Expand the root.', why: 'It is first.',
                        active: ['r'], frontier: ['a'], visited: [], edges: [], state: [],
                        node_values: { r: 'start', a: 'f = 2' } };
                    const walk = renderWalkthrough({ stage, steps: [step] }, () => null);
                    document.querySelector('main').replaceChildren(walk);
                }"""
            )
            expect(page.locator('[data-node-key="a"] .node-value')).to_have_text("f = 2")
            expect(page.locator('[data-node-key="r"] .node-value')).to_have_count(0)
            expect(page.locator('[data-node-key="r"]')).to_have_text("start")
    finally:
        server.shutdown()
        worker.join(timeout=3)


def test_a_numeric_practice_question_checks_the_entered_value(
    course_browser: Browser, project: Path
) -> None:
    # F4: a lesson that computes a value could only offer four precomputed values to pick
    # from; Practice must take the student's own number and say whether it is right.
    from documents import content_file

    from tum_mcp.course.app.build import build

    path = content_file(project, "study")
    content = json.loads(path.read_bytes())
    question = content["units"][0]["questions"][0]
    del question["options"], question["correct"]
    slip = "Each edge has two endpoints, so it adds two to the degree sum, not one."
    question["answer"] = {"kind": "numeric", "answer": 12, "unit": "degrees", "feedback": slip}
    path.write_text(json.dumps(content), encoding="utf-8")
    build(project, publish=False)
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 390, "height": 800}) as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#graphs/practice")
            value = page.get_by_role("textbox", name="Your answer")
            check = page.get_by_role("button", name="Check", exact=True)
            value.fill("twelve")
            check.click()
            # Text that is not a number is explained instead of silently keeping Check off.
            expect(page.locator(".practice-question")).to_contain_text("Enter a number such as")
            expect(value).to_have_attribute("aria-invalid", "true")
            assert page.locator(".feedback").count() == 0
            value.fill("6")
            expect(value).not_to_have_attribute("aria-invalid", "true")
            check.click()
            expect(page.get_by_role("heading", name="Not quite", exact=True)).to_be_focused()
            feedback = page.locator(".feedback")
            expect(feedback).to_contain_text(slip)
            expect(feedback).to_contain_text("Correct answer: 12 degrees")
            expect(feedback).to_contain_text(question["explanation"].split("\\(")[0])
            expect(value).to_be_disabled()
            page.get_by_role("button", name="Try again", exact=True).click()
            value = page.get_by_role("textbox", name="Your answer")
            expect(value).to_have_value("")
            value.fill(" 12.0 ")
            page.get_by_role("button", name="Check", exact=True).click()
            expect(page.get_by_role("heading", name="Correct", exact=True)).to_be_visible()
            expect(page.locator(".feedback")).not_to_contain_text(slip)
            assert page.locator(".option-explanations").count() == 0
            # The first, wrong attempt stays the saved result, so the set's summary offers it
            # for review with the value the student typed.
            page.get_by_role("button", name="Next question", exact=True).last.click()
            page.locator(".practice-question .option").first.click()
            page.get_by_role("button", name="Check", exact=True).click()
            page.locator(".summary-item").first.click()
            dialog = page.get_by_role("dialog")
            expect(dialog).to_contain_text("Your answer: 12.0")
            expect(dialog).to_contain_text(question["explanation"].split("\\(")[0])
    finally:
        server.shutdown()
        worker.join(timeout=3)


def test_a_negative_numeric_answer_can_be_typed_and_a_decimal_comma_is_explained(
    course_browser: Browser, project: Path
) -> None:
    # Review of F4: the field opened the phone decimal pad, which may have no minus key and
    # types a comma in German locales; a comma or the minus sign copied from rendered math
    # (U+2212) left Check disabled with no message, so a negative lateness could not be entered.
    from documents import content_file

    from tum_mcp.course.app.build import build

    path = content_file(project, "study")
    content = json.loads(path.read_bytes())
    question = content["units"][0]["questions"][0]
    del question["options"], question["correct"]
    question["answer"] = {"kind": "numeric", "answer": -1.5, "feedback": "Lateness is C - d."}
    path.write_text(json.dumps(content), encoding="utf-8")
    build(project, publish=False)
    server, worker = _serve(project)
    try:
        with course_browser.new_context(viewport={"width": 390, "height": 800}) as context:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#graphs/practice")
            value = page.get_by_role("textbox", name="Your answer")
            expect(value).not_to_have_attribute("inputmode", "decimal")
            value.fill("-1,5")
            value.press("Enter")
            expect(page.locator(".practice-question")).to_contain_text(
                "Enter a number such as -1 or 2.5, with a point for decimals."
            )
            expect(value).to_have_attribute("aria-invalid", "true")
            assert page.locator(".feedback").count() == 0
            value.fill("\u22121.5")
            value.press("Enter")
            expect(page.get_by_role("heading", name="Correct", exact=True)).to_be_visible()
    finally:
        server.shutdown()
        worker.join(timeout=3)
