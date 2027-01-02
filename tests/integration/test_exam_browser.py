import json
import os
import re
from collections.abc import Iterator
from functools import partial
from threading import Thread

import pytest
from documents import content_file
from material_fixture import exam_document, exam_project, with_guided_paper
from playwright.sync_api import Browser, Page, expect

from tum_mcp.course.app.build import build
from tum_mcp.course.app.preview import Handler, PreviewServer

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1",
    reason="Owned browser checks require TUM_MCP_BROWSER_INTEGRATION=1.",
)


@pytest.fixture(scope="module")
def exam_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = exam_project(tmp_path_factory.mktemp("exam-browser"))
    (root / "app").mkdir()
    document = with_guided_paper(exam_document(root))
    practice = json.loads(json.dumps(document["mocks"][0]))
    practice.update(key="core-practice", kind="practice", title="Core ideas")
    practice.pop("duration_minutes")
    practice.pop("instructions")
    for question in practice["questions"]:
        question["key"] = "core-" + question["key"]
    document["mocks"].append(practice)
    document["profile"]["notes"] = "Based on the latest available paper: February 2024."
    cases = document["patterns"][0]["workflow"][1]["cases"]
    cases[0]["apply"]["text"] = cases[0]["then"]
    cases[1]["apply"] = {"text": cases[1]["then"]}
    # These meanings belong to the workflow, even when only one step defines them.
    workflow = document["patterns"][0]["workflow"]
    workflow[0]["apply"]["text"] += r" Compare \(n_{\text{calls}} + x\)."
    workflow[0]["apply"]["symbols"] = [{"symbol": "x", "meaning": "Local count"}]
    cases[0]["apply"]["math"] = [r"n_{\text{calls}} + x"]
    workflow[2]["apply"]["math"][0] += "+ x"
    workflow[2]["apply"]["symbols"].append({"symbol": r"\(x\)", "meaning": "Different local count"})
    document["patterns"][0]["examples"][1]["steps"][1].update(
        prompt="The dashboard and log need different fields. How should they get them?",
        case_options="then",
    )
    strategy = document["patterns"][1]["workflow"][0]
    strategy["apply"] = {"text": strategy["do"]}
    drills = document["patterns"][0]["drill"]
    drills[1]["check"] = {
        "kind": "self_check",
        "rubric": ["Choose pull and explain why."],
        "model_answer": [
            {
                "kind": "text",
                "sources": ["slides"],
                "paragraphs": ["Use pull.", drills[1]["explanation"]],
            }
        ],
    }
    drills.append(
        {
            **drills[1],
            "key": "other-fields",
            "prompt": "The compass needs heading and the display needs speed. Push or pull?",
            "explanation": "Each view reads only its own field.",
        }
    )
    drills[1]["guide"] = [
        {
            "step": 1,
            "prompt": "Which object owns the changing state?",
            "hint": "Look at the fields the map and gauge need.",
            "answer": [
                {
                    "kind": "text",
                    "sources": ["slides"],
                    "paragraphs": ["The ship owns position and speed."],
                }
            ],
        },
        {
            "step": 2,
            "prompt": "Do the two views need the same field?",
            "hint": "Compare position with speed.",
            "answer": [
                {
                    "kind": "text",
                    "sources": ["slides"],
                    "paragraphs": [
                        "They need different fields: pass the ship so each view can pull its value."
                    ],
                }
            ],
        },
    ]
    # Exam replay accepts labelled steps without the exercise-only part-block contract.
    for step in document["sittings"][0]["variants"][0]["questions"][0]["guidance"]["steps"]:
        step["part"] = "(a)"
    # A meaning list may name its variable as bare LaTeX; the pilot's \lambda showed raw.
    for concept in document["concepts"]:
        for symbol in (concept.get("formula") or {}).get("symbols", []):
            symbol["symbol"] = symbol["symbol"].removeprefix("\\(").removesuffix("\\)")
    (content_file(root, "exam")).write_text(json.dumps(document), encoding="utf-8")
    build(root, publish=False)
    with PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(root / "app"))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join(timeout=3)


# Links that pass behind a card other than their own two, or through a region title.
CROSSINGS = """() => {
  const svg = document.querySelector('.exam-map-svg');
  const cards = [...svg.querySelectorAll('.exam-node')].map(g => ({
    key: g.dataset.concept, r: g.querySelector('rect').getBoundingClientRect() }));
  const titles = [...svg.querySelectorAll('.exam-region text')]
    .map(t => t.getBoundingClientRect());
  const inside = (x, y, r) =>
    x > r.left + 1 && x < r.right - 1 && y > r.top + 1 && y < r.bottom - 1;
  const found = [];
  for (const path of svg.querySelectorAll('[data-edge]')) {
    const own = [path.dataset.start, path.dataset.end], m = path.getScreenCTM();
    for (let d = 0; d <= path.getTotalLength(); d += 3) {
      const p = path.getPointAtLength(d);
      const x = m.a * p.x + m.c * p.y + m.e, y = m.b * p.x + m.d * p.y + m.f;
      const behind = cards.some(c => !own.includes(c.key) && inside(x, y, c.r));
      if (behind || titles.some(t => inside(x, y, t))) { found.push(own.join('>')); break; }
    }
  }
  return found;
}"""


def open_page(browser: Browser, url: str, width: int, errors: list[str]) -> Page:
    context = browser.new_context(viewport={"width": width, "height": 900})
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url + "#exam")
    page.get_by_role("heading", name="Exam", exact=True).wait_for()
    return page


def no_overflow(page: Page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_cheatsheet_scans_filters_flags_and_maps(
    course_browser: Browser, exam_url: str, width: int
) -> None:
    errors: list[str] = []
    page = open_page(course_browser, exam_url, width, errors)
    expect(page.locator(".exam-profile")).to_contain_text("90 minutes")
    expect(page.locator(".exam-profile-note")).to_have_text(
        "Based on the latest available paper: February 2024."
    )
    page.locator(".exam-list a", has_text="Cheatsheet").click()
    page.get_by_role("heading", name="Cheatsheet", exact=True).wait_for()
    entries = page.locator(".exam-entry")
    expect(entries).to_have_count(6)
    expect(page.locator(".exam-sheet .unit-summary, .exam-toolbar")).to_have_count(0)
    if width < 720:
        page.get_by_role("button", name="All entries").click()
    page.locator("#concept-observer .exam-entry-row").click()
    # Every entry cites the same slides, so the page cites them once and no entry repeats it.
    expect(page.locator(".page-citation")).to_have_count(1)
    expect(page.locator(".exam-entry .citation")).to_have_count(0)
    expect(page.locator("#concept-observer .exam-cue.cue")).to_have_text("When you see")
    # An entry a pattern lists opens to that pattern's steps and leads on to practising them.
    steps = page.locator("#concept-observer .exam-entry-steps")
    expect(steps.locator(".exam-workflow > li").first).to_be_visible()
    panel = page.locator("dialog.reference-panel")
    steps.get_by_role("button", name=re.compile("^Worked practice")).click()
    expect(panel.locator(".pattern-example").first).to_be_visible()
    page.keyboard.press("Escape")
    steps.get_by_role("button", name=re.compile("^Practise")).click()
    expect(panel.locator(".exam-drill-item").first).to_be_visible()
    expect(page).to_have_url(re.compile("#exam/sheet"))
    panel.get_by_role("link", name="Open in Exam patterns").click()
    expect(panel).to_have_count(0)
    target = page.locator('[data-pattern-target="practise"]')
    expect(target.get_by_role("heading", name="Practise", exact=True)).to_be_visible()
    assert target.bounding_box()["y"] < 300
    if width < 800:
        page.get_by_role("button", name="Expand course outline", exact=True).click()
    page.locator('a[data-route="#exam/sheet"]').first.click()
    if width < 720:
        page.get_by_role("button", name="All entries").click()
    page.locator("#concept-observer .exam-entry-row").click()
    # An opened formula entry lists what each variable means in general.
    page.locator("#concept-cohesion .exam-entry-row").click()
    expect(page.locator(".symbols dd", has_text="method pairs sharing no field")).to_be_visible()
    # An entry taller than the screen ends with Collapse, which closes it and returns to its title.
    page.set_viewport_size({"width": width, "height": 320})
    page.locator("#concept-observer .exam-entry-row").click()
    page.locator("#concept-observer .exam-entry-row").click()
    collapse = page.locator("#concept-observer .exam-entry-collapse")
    expect(collapse).to_be_visible()
    collapse.click()
    expect(page.locator("#concept-observer > details")).not_to_have_attribute("open", "")
    expect(page.locator("#concept-observer > details > summary")).to_be_focused()
    page.set_viewport_size({"width": width, "height": 900})
    assert "\\" not in page.locator("#concept-cohesion .symbols").inner_text()
    expect(page.locator("#concept-cohesion .symbols dt .katex").first).to_be_visible()
    if width < 720:
        page.locator(".exam-list-start button").click()
    page.get_by_role("button", name="Full graph", exact=True).click()
    if width >= 720:
        node = page.locator('.exam-node[data-concept="loose-coupling"]')
        node.click()
        expect(page.locator(".exam-map-card")).to_contain_text("Depend on interfaces")
        expect(page.locator('.exam-node[data-concept="observer"]')).to_have_class(
            "exam-node core related"
        )
        node.focus()
        page.keyboard.press("ArrowRight")
        assert page.evaluate("document.activeElement.dataset.concept") != "loose-coupling"
        # No link passes behind a card it does not join or through a topic's title.
        assert page.evaluate(CROSSINGS) == []
        canvas = page.locator(".exam-map-scroll")
        canvas.scroll_into_view_if_needed()
        box = canvas.bounding_box()
        assert box is not None
        before = page.locator(".exam-map-svg").get_attribute("viewBox")
        page.mouse.move(box["x"] + 40, box["y"] + 40)
        page.mouse.down()
        page.mouse.move(box["x"] + 140, box["y"] + 90, steps=6)
        page.mouse.up()
        moved = page.locator(".exam-map-svg").get_attribute("viewBox")
        assert moved != before
        page.keyboard.down("Control")
        page.mouse.wheel(0, -300)
        page.keyboard.up("Control")
        page.wait_for_function(
            "before => document.querySelector('.exam-map-svg').getAttribute('viewBox') !== before",
            arg=moved,
        )
        zoomed = page.locator(".exam-map-svg").get_attribute("viewBox")
        assert zoomed and moved and float(zoomed.split()[2]) < float(moved.split()[2])
        # A node shows the same entry as the list, with its details, and stays open while the
        # student follows a connection to the next node.
        card = page.locator(".exam-map-card")
        page.locator('.exam-node[data-concept="observer"]').focus()
        page.keyboard.press("Enter")
        card.locator(".exam-entry-row").click()
        expect(card.locator(".exam-workflow > li").first).to_be_visible()
        expect(card.locator("[data-exam-item]")).to_have_count(0)
        assert page.evaluate(
            "(() => { const ids = [...document.querySelectorAll('[id]')].map(e => e.id);"
            " return ids.length === new Set(ids).size; })()"
        )
        expect(card.locator(".exam-map-connections")).to_have_count(0)
        page.locator('.exam-node[data-concept="loose-coupling"]').dispatch_event("click")
        expect(card).to_have_attribute("aria-label", "Loose coupling")
        page.locator('.exam-node[data-concept="observer"]').dispatch_event("click")
        expect(card.locator("details.exam-entry-details")).to_have_attribute("open", "")
        page.get_by_role("button", name="Full screen", exact=True).click()
        expect(page.locator(".exam-map")).to_have_class(re.compile("expanded"))
        # Full screen keeps the entry beside the map, and Escape closes it before full screen.
        frame, pane = page.locator(".exam-map-scroll").bounding_box(), card.bounding_box()
        assert frame and pane and pane["x"] >= frame["x"] + frame["width"] - 1
        page.keyboard.press("Escape")
        expect(card).to_be_hidden()
        expect(page.locator(".exam-map")).to_have_class(re.compile("expanded"))
        page.get_by_role("button", name="Exit full screen", exact=True).click()
        expect(page.locator(".exam-map")).not_to_have_class(re.compile("expanded"))
    else:
        expect(page.locator(".exam-map-scroll")).to_be_visible()
        page.locator(".exam-map-topic summary", has_text="Structural patterns").click()
        page.locator(".exam-map-item", has_text="Decorator").click()
        expect(page.locator(".exam-map-card")).to_contain_text("Untested")
    no_overflow(page)
    assert errors == []


@pytest.mark.parametrize("width", [390, 1440])
def test_patterns_drills_and_worked_practice(
    course_browser: Browser, exam_url: str, width: int
) -> None:
    errors: list[str] = []
    page = open_page(course_browser, exam_url, width, errors)
    page.goto(exam_url + "#exam/patterns")
    page.get_by_role("heading", name="Design an Observer", exact=True).wait_for()
    links = page.locator(".sidebar .unit-group", has_text="Exam patterns").locator(".unit-title")
    expect(links).to_have_text(
        ["Design an Observer", "Build a part-whole tree", "Swap an algorithm"]
    )
    expect(page.locator(".exam-instances tbody tr")).to_have_count(3)
    # The table names each past exam, so the header does not repeat the last one.
    assert "(last:" not in page.locator("main").inner_text()
    # The decision step lists its cases; the pitfall shows its wrong and right lines.
    expect(page.locator(".workflow-cases li")).to_have_count(2)
    # What a step or case applies opens under it; the answer template is no separate section.
    expect(page.get_by_role("heading", name="Answer template")).to_have_count(0)
    applies = page.locator(".exam-workflow .workflow-apply")
    expect(applies).to_have_count(3)
    expect(applies.locator(".apply-panel").first).to_be_hidden()
    for index in range(3):
        applies.nth(index).locator("summary").click()
    expect(applies.nth(0).locator(".apply-panel code.inline-code")).to_have_text("List<Observer>")
    expect(page.locator(".workflow-cases .apply-panel")).to_contain_text("o.update(state)")
    expect(page.locator(".workflow-cases .apply-text")).to_have_count(0)
    expect(applies.nth(2).locator(".apply-math .katex")).to_be_visible()
    # An applied formula's variables open their meaning in this pattern.
    applies.nth(2).locator(".apply-math [data-v]").first.click()
    expect(page.locator(".symbol-bubble")).to_contain_text("update calls one notify makes")
    page.keyboard.press("Escape")
    for index, selector in [(0, ".apply-text .inline-math"), (1, ".apply-math")]:
        expression = applies.nth(index).locator(selector)
        expect(expression.locator("[data-v]").first).to_be_visible()
        expression.press("Enter")
        bubble = page.locator(".symbol-bubble")
        expect(bubble).to_contain_text("update calls one notify makes")
        if index == 0:
            expect(bubble).to_contain_text("Local count")
        else:
            expect(bubble).not_to_contain_text("local count", ignore_case=True)
        page.keyboard.press("Escape")
    pitfall = page.locator(".pitfall")
    # The moment the mistake happens comes first, with its step.
    expect(pitfall.locator(":scope > :first-child")).to_have_text(
        "Step 3 Placing the notify call in the subject's state change."
    )
    expect(pitfall.locator(".pitfall-line")).to_have_text(
        ["Incorrect: notify() inside update()", "Correct: notify() after the state changes"]
    )
    # Legacy practice remains readable; prepared guidance stays optional for a new task.
    drill = page.locator(".exam-drill-item").first
    expect(drill.locator("code.inline-code")).to_have_text("List<Display>")
    expect(drill.get_by_label("Your answer")).to_have_count(0)
    expect(drill.get_by_role("button", name="Check")).to_have_count(0)
    expect(page.locator(".exam-drill-item summary", has_text="Compare")).to_have_count(0)
    drill.locator(".segment", has_text="Solution").click()
    expect(drill.locator(".expected-value")).to_have_text("Subject")
    expect(drill.locator(".disclosure-panel")).to_contain_text("The subject owns registrations")
    full = page.locator(".exam-drill-item").nth(1)
    expect(full.locator(".pill-content")).to_be_hidden()
    full.get_by_role("button", name="Guide", exact=True).click()
    guide = full.locator(".exam-drill-guide")
    expect(guide.locator(".exam-guided-step:visible")).to_have_count(1)
    guide.get_by_role("button", name="Previous step", exact=True).click()
    expect(guide.locator(".exam-guided-step:visible")).to_contain_text(
        "Do the two views need the same field?"
    )
    guide.get_by_role("button", name="Next step", exact=True).click()
    expect(guide.locator(".exercise-feedback").first).to_be_empty()
    guide.get_by_role("button", name="Hint", exact=True).click()
    expect(guide).to_contain_text("Look at the fields the map and gauge need.")
    # Consult a rule without restarting practice or revealing the solution.
    recall = page.locator(".exam-pattern button.recall-chip").first
    recall.click()
    page.get_by_role("button", name="Open cheatsheet").click()
    panel = page.locator("dialog.reference-panel[open]")
    panel.get_by_role("button", name="Close", exact=True).click()
    expect(recall).to_be_focused()
    expect(guide.locator(".exam-guided-step:visible")).to_contain_text(
        "Look at the fields the map and gauge need."
    )
    expect(guide.locator(".exercise-feedback").first).to_be_empty()
    guide.get_by_role("button", name="Compare", exact=True).click()
    expect(guide.locator(".exercise-feedback").first).to_contain_text(
        "The ship owns position and speed."
    )
    guide.get_by_role("button", name="Next step", exact=True).click()
    expect(guide.locator(".exam-guided-step:visible")).to_contain_text(
        "Do the two views need the same field?"
    )
    guide.get_by_role("button", name="Previous step", exact=True).click()
    expect(guide.locator(".exercise-feedback").first).to_contain_text(
        "The ship owns position and speed."
    )
    full.locator(".segment", has_text="Solution").click()
    expect(full.locator(".disclosure-panel")).to_contain_text("update(Ship s)")
    expect(full.get_by_text("Different fields: pass the subject.", exact=True)).to_have_count(1)
    expect(full.locator(".model-answer")).to_contain_text("Different fields: pass the subject.")
    other = page.locator(".exam-drill-item").nth(2)
    other.locator(".segment", has_text="Solution").click()
    expect(other.locator(".disclosure-panel")).to_contain_text(
        "Each view reads only its own field."
    )
    expect(full.locator(".exam-drill-guide")).to_have_count(0)
    # One example at a time; the which-case question uses the workflow's cases.
    practice = page.locator(".pattern-example:visible .exam-guided-step")
    expect(practice).to_have_count(3)
    which = practice.nth(1)
    expect(which.locator(".option")).to_have_count(2)
    which.get_by_label("Observers need different fields").check()
    which.get_by_role("button", name="Check").click()
    expect(which.locator(".feedback")).to_contain_text("No display needs another field.")
    practice.nth(2).get_by_role("button", name="Compare").click()
    expect(practice.nth(2)).to_contain_text("Loop over displays.")
    page.get_by_role("button", name="Example 2").click()
    expect(practice.nth(0)).to_contain_text("Which object changes?")
    expect(which.locator(".option")).to_have_count(2)
    which.get_by_label("Let them pull").check()
    which.get_by_role("button", name="Check").click()
    expect(which.locator(".feedback")).to_contain_text("speed for one, fuel for the other")
    page.get_by_role("button", name="Example 1").click()
    expect(which.locator(".feedback")).to_contain_text("No display needs another field.")
    page.goto(exam_url + "#exam/patterns/strategy-swap")
    expect(page.locator(".exam-workflow .workflow-apply")).to_have_count(0)
    no_overflow(page)
    assert errors == []


def test_sidebar_entries_can_be_marked_completed(course_browser: Browser, exam_url: str) -> None:
    errors: list[str] = []
    page = open_page(course_browser, exam_url, 1440, errors)
    sheet = page.locator(".sidebar a.unit-link", has_text="Cheatsheet")
    sheet.click(button="right")
    page.get_by_role("menuitem", name="Mark as completed").click()
    expect(sheet.locator(".done-mark")).to_be_visible()
    expect(page.get_by_role("menu")).to_have_count(0)
    page.reload()
    expect(sheet.locator(".done-mark")).to_be_visible()
    sheet.focus()
    page.keyboard.press("Shift+F10")
    page.get_by_role("menuitem", name="Mark as not completed").press("Enter")
    expect(sheet.locator(".done-mark")).to_have_count(0)
    expect(sheet).to_be_focused()
    assert errors == []


@pytest.mark.parametrize("width", [390, 1440])
def test_guided_past_paper_uses_exercise_steps(
    course_browser: Browser, exam_url: str, width: int
) -> None:
    errors: list[str] = []
    page = open_page(course_browser, exam_url, width, errors)
    page.goto(exam_url + "#exam/paper/ws23-a")
    expect(page.locator(".exam-card").first).to_contain_text("Questions")
    page.locator(".exam-card").first.click()
    page.get_by_role("heading", name="Question 1", exact=True).first.wait_for()
    page.locator(".segment", has_text="Guide").first.click()
    page.get_by_role("button", name="Compare").click()
    expect(page.locator(".exercise-feedback .expected-value")).to_have_text("station")
    page.get_by_role("button", name="Previous step", exact=True).click()
    page.get_by_role("heading", name="Write notifyObservers().").wait_for()
    page.get_by_role("button", name="Next step", exact=True).click()
    expect(page.locator(".exercise-feedback .expected-value")).to_have_text("station")
    page.locator("button.primary", has_text="Next step").click()
    page.get_by_role("heading", name="Write notifyObservers().").wait_for()
    editor = page.get_by_label("Your code (Java)")
    expect(editor).to_have_value("public void notifyObservers() {\n    // your code\n}")
    page.get_by_role("button", name="Compare").click()
    expect(page.locator(".model-code")).to_contain_text("o.update(temperature);")
    page.goto(exam_url + "#exam/paper/ws23-a/ws23-a-2")
    expect(page.locator("main")).to_contain_text("Guidance has not been prepared")
    expect(page.get_by_role("button", name="Guide", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Solution", exact=True).click()
    expect(page.locator(".pill-content")).to_contain_text("Introduce a SortStrategy interface.")
    no_overflow(page)
    assert errors == []


@pytest.mark.parametrize("width", [390, 1440])
def test_practice_exam_shows_each_solution_on_demand(
    course_browser: Browser, exam_url: str, width: int
) -> None:
    errors: list[str] = []
    page = open_page(course_browser, exam_url, width, errors)
    page.goto(exam_url + "#exam/mock/forecast-1")
    expect(page.locator(".exam-mode .notice")).to_contain_text("Not a past exam")
    expect(page.locator(".exam-question")).to_have_count(2)
    sequence = page.locator('.exam-question[data-question="f1-1"] svg.uml')
    expect(sequence.locator(".uml-participant")).to_have_count(3)
    expect(sequence.locator('[data-fragment="loop"]')).to_contain_text("for each member")
    expect(sequence.locator('[data-message="return"] .uml-line.dashed')).to_have_count(1)
    expect(sequence.locator(".uml-participant circle")).to_have_count(1)
    expect(page.get_by_role("heading", name="Question 1", exact=True)).to_have_count(0)
    expect(page.get_by_role("heading", name="Question 1 \u00b7 10 points")).to_have_count(1)
    first = page.locator('.exam-question[data-question="f1-1"]')
    solution = first.locator(".pill-panel")
    expect(solution.locator(".pill-content")).to_be_hidden()
    recall = first.locator(".exam-question-actions > .recall-row")
    assert recall.evaluate("""row => {
        const stem = row.closest('.exam-question').querySelector('.exam-stem');
        const solution = row.parentElement.querySelector('.pill-panel .segmented > .segment');
        const bounds = row.getBoundingClientRect(), toggle = solution.getBoundingClientRect();
        return bounds.top >= stem.getBoundingClientRect().bottom &&
            (toggle.left >= bounds.right + 20 || toggle.top >= bounds.bottom);
    }""")
    expect(solution.locator(".recall-row, .recall-chip")).to_have_count(0)
    sheet = recall.get_by_role("button", name="Cheatsheet", exact=True)
    sheet.click()
    panel = page.locator("dialog.reference-panel")
    expect(panel.locator(".exam-entry-panel")).to_be_visible()
    expect(panel.locator(".exam-detail")).to_contain_text("Subject keeps a list of observers.")
    expect(panel.locator(".exam-detail")).to_be_visible()
    expect(panel.locator(".exam-workflow")).to_be_visible()
    expect(panel.get_by_role("button", name="Back", exact=True)).to_have_count(0)
    expect(panel.locator(".pattern-example, .exam-marking")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(sheet).to_be_focused()
    recall.get_by_role("button", name="Exam pattern", exact=True).click()
    expect(panel.locator(".exam-workflow")).to_be_visible()
    expect(panel.locator(".pattern-example").first).to_be_visible()
    expect(panel.get_by_role("heading", name="Practise", exact=True)).to_be_visible()
    expect(panel.get_by_role("heading", name="Worked practice", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(solution.locator(".pill-content")).to_be_hidden()
    solution.get_by_role("button", name="Solution", exact=True).click()
    expect(solution).to_contain_text("Loop over members.")
    expect(first.locator(".exam-marking")).to_contain_text("Notification implemented (10)")
    expect(page.get_by_role("button", name="Start")).to_have_count(0)
    no_overflow(page)
    assert errors == []


@pytest.mark.parametrize("width", [390, 1440])
def test_mock_exams_and_untimed_practice_have_separate_lists(
    course_browser: Browser, exam_url: str, width: int
) -> None:
    errors: list[str] = []
    page = open_page(course_browser, exam_url, width, errors)
    expect(page.locator(".exam-list .topic-group")).to_have_text(
        ["Exam patterns", "Past papers", "Mock exams", "Practice"]
    )
    page.locator('.exam-list a[data-route="#exam/mock/core-practice"]').click()
    expect(page.locator(".exam-mode .unit-header .eyebrow")).to_have_text("Practice")
    expect(page.locator(".exam-mode .unit-header")).not_to_contain_text("minutes")
    expect(page.locator(".exam-mode .notice")).to_have_count(0)
    question = page.locator(".exam-question").first
    question.get_by_role("button", name="Solution", exact=True).click()
    expect(question.locator(".pill-content")).to_contain_text("Loop over members.")
    no_overflow(page)
    page.goto(exam_url + "#exam/mock/forecast-1")
    expect(page.locator(".exam-mode .unit-header .eyebrow")).to_have_text("Mock exam")
    expect(page.locator(".exam-mode .unit-header")).to_contain_text("90 minutes")
    expect(page.locator(".sidebar .unit-group > summary")).to_have_text(
        ["Exam patterns", "Past papers", "Mock exams", "Practice"]
    )
    no_overflow(page)
    assert errors == []


@pytest.mark.parametrize("width", [320, 720, 1440])
def test_three_inputs_reach_distinct_ports(course_browser, exam_url, width):
    # Force the long routes found on a dense sheet. Two inputs go past a blocker
    # on the same side, the third crosses from the opposite column.
    def dense_sheet(route):
        response = route.fetch()
        data = json.loads(response.text().removeprefix("export default ").strip().rstrip(";"))
        chart = data["exam"]["map"]
        chart.update(width=400, height=540)
        chart["regions"] = [dict(chart["regions"][0], x=16, y=16, width=368, height=508)]
        points = {
            "observer": (32, 60),
            "strategy": (32, 156),
            "composite": (32, 252),
            "decorator": (208, 60),
            "loose-coupling": (32, 444),
        }
        for item in chart["nodes"]:
            x, y = points[item["key"]]
            item.update(column=0, x=x, y=y)
        chart["edges"] = [
            {"start": key, "end": "loose-coupling", "kind": "requires"}
            for key in ["observer", "strategy", "decorator"]
        ]
        route.fulfill(response=response, body="export default " + json.dumps(data) + ";")

    with course_browser.new_context(viewport={"width": width, "height": 860}) as context:
        page = context.new_page()
        page.route("**/data.mjs*", dense_sheet)
        page.goto(exam_url + "#exam/sheet")
        page.get_by_role("button", name="Full graph", exact=True).click()
        arrows = page.locator(".exam-edge[marker-end]")
        expect(arrows).to_have_count(3)
        ends = arrows.evaluate_all("""paths => paths.map(path => {
            const p = path.getPointAtLength(path.getTotalLength());
            return [p.x, p.y];
        })""")
        assert all(
            (x - u) ** 2 + (y - v) ** 2 >= 9**2
            for i, (x, y) in enumerate(ends)
            for u, v in ends[:i]
        )
        assert page.evaluate(CROSSINGS) == []


def test_selected_paper_keeps_blank_choices_and_draft_across_recall_and_reload(
    course_browser: Browser, exam_url: str
) -> None:
    with course_browser.new_page(viewport={"width": 390, "height": 844}) as page:
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def partial_paper(route):
            response = route.fetch()
            data = json.loads(response.text().removeprefix("export default ").rstrip(";\n"))
            paper = data["exam"]["sittings"][0]["variants"][0]
            paper["instructions"] = "Select all matching roles."
            paper["questions"][1].pop("solution")
            first = paper["questions"][0]
            first.update(
                printed_options=["A. Publisher", "B. Reader", "C. Subscriber"], multiple=True
            )
            route.fulfill(response=response, body=f"export default {json.dumps(data)};\n")

        page.route("**/data.mjs", partial_paper)
        base = exam_url + "#exam/paper/ws23-a"
        page.goto(base)
        expect(page.locator("main")).to_contain_text("1 of 2 questions available")
        expect(page.locator(".exam-card")).to_have_count(1)
        page.locator(".exam-card").click()
        expect(page.locator("main")).to_contain_text("Select all matching roles.")
        group = page.locator("#exercise-question .exercise-choices")
        expect(group.locator("label")).to_have_text(["A. Publisher", "B. Reader", "C. Subscriber"])
        expect(group.locator(":checked")).to_have_count(0)
        group.locator("input").last.check()
        page.get_by_role("button", name="Exam pattern", exact=True).first.click()
        panel = page.locator("dialog.reference-panel")
        expect(panel.get_by_text("Show worked steps for this question")).to_be_visible()
        expect(panel.locator(".pattern-example:visible")).to_have_count(0)
        page.keyboard.press("Escape")
        expect(group.locator("input").last).to_be_checked()
        page.reload()
        expect(group.locator("input").last).to_be_checked()
        page.goto(base + "/exam")
        expect(page.locator("main")).to_contain_text("That page is no longer here.")
        assert errors == []


def test_whole_paper_guide_does_not_reveal_answers(course_browser: Browser, exam_url: str) -> None:
    with course_browser.new_page() as page:
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(exam_url + "#exam/paper/ws23-a/exam")
        first = page.locator(".exam-question").first
        first.get_by_role("button", name="Guide", exact=True).click()
        first.get_by_role("button", name="Compare", exact=True).click(timeout=4000)
        expect(first.locator(".exercise-feedback .expected-value")).to_have_text("station")
        expect(page.locator(".solution-answer")).to_have_count(0)
        first.get_by_role("button", name="Solution", exact=True).click()
        expect(first.locator(".exam-marking")).to_contain_text("Notify loop")
        expect(page.locator(".exam-question").last.locator(".solution-answer")).to_have_count(0)
        assert not errors
