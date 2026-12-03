"""A few real student journeys; logic edges are not multiplied by every viewport."""

import json
import os
import re
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from threading import Thread

import pytest
from documents import content_file
from playwright.sync_api import Browser, Page, expect
from playwright.sync_api import TimeoutError as BrowserTimeout

from tum_mcp.course.app.build import build
from tum_mcp.course.app.preview import Handler, PreviewServer
from tum_mcp.course.app.publish_site import export_site

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1",
    reason="Owned browser checks require TUM_MCP_BROWSER_INTEGRATION=1.",
)
# The fixture's second step names \(d(B)\); a heading's accessible name omits its math.
REASON_STEP = re.compile(r"^Why does this replace .*\? You can work on paper\.$")


def switch_workspace(page: Page, name: str) -> None:
    """Use the same footer on desktop and in the mobile outline."""
    page.locator(".outline-toggle").wait_for(state="visible")
    expand = page.get_by_role("button", name="Expand course outline", exact=True)
    if expand.is_visible():
        expand.click()
    page.locator(".workspace-trigger").click()
    page.get_by_role("menuitemradio", name=name, exact=True).click()
    expect(page.locator(".workspace-trigger")).to_have_attribute(
        "aria-label", "Switch workspace, " + name
    )


@pytest.fixture
def exercise_url(exercise_project: Path) -> Iterator[str]:
    build(exercise_project, publish=False)
    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(exercise_project / "app"))
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


@pytest.mark.parametrize("width", [390, 1440])
def test_optional_guidance_and_workspace_round_trip(
    course_browser: Browser, exercise_url: str, width: int, tmp_path: Path
) -> None:
    # Given a generated combined course, in an isolated browser context.
    context = course_browser.new_context(viewport={"width": width, "height": 900})
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(exercise_url)
        # When working independently, then requesting only the help that is useful.
        switch_workspace(page, "Exercises")
        page.get_by_role("heading", name="Exercises", exact=True).wait_for()
        page.set_default_timeout(2000)
        page.get_by_role("link", name=re.compile("Exercise 1.*Improve a tentative")).filter(
            visible=True
        ).first.click()
        expect(page.get_by_role("heading", name="The problem", exact=True)).to_be_visible()
        page.locator(".reading .segment", has_text="Guide").first.click()
        # Students answer on paper: a compared step offers no answer box.
        expect(page.get_by_label("Your answer", exact=True)).to_have_count(0)
        page.get_by_role("button", name="Hint", exact=True).click()
        hint = page.locator("#content").get_by_text("A path cost includes all edges", exact=False)
        expect(hint).to_be_visible()
        switch_workspace(page, "Study")
        switch_workspace(page, "Exercises")
        expect(hint).to_be_visible()
        page.get_by_role("button", name="Compare", exact=True).click()
        compared = page.locator(".exercise-feedback .feedback")
        expect(compared.locator(".expected-value")).to_have_text("3")
        expect(compared).to_contain_text("If yours differs: Include the cost of reaching A")
        page.locator("button.primary", has_text="Next step").click()
        prompt = page.get_by_role("heading", name=REASON_STEP)
        expect(prompt).to_be_focused()
        position = prompt.bounding_box()
        assert position is not None and 0 <= position["y"] < 900
        if width >= 800:
            assert page.evaluate("scrollY === 0")
            footer = page.locator(".sidebar-footer").bounding_box()
            assert footer and 800 < footer["y"] + footer["height"] <= 900
        page.get_by_role("button", name="Compare", exact=True).click()
        expect(
            page.get_by_text("Replace 5 with 3 because 3 is cheaper.", exact=False)
        ).to_be_visible()
        page.locator(".reading").get_by_text("Solution", exact=True).click()
        expect(
            page.locator(".solution-answers").get_by_text("The candidate distance is", exact=False)
        ).to_be_visible()
        # Then no extra mode/form is required and the existing reading layout stays usable.
        assert errors == []
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        directory = Path(os.environ.get("TUM_MCP_EXERCISE_QA_PATH", str(tmp_path)))
        directory.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(directory / f"{width}-guided-solution.png"))
    finally:
        context.close()


def test_repeat_clicks_and_reload_keep_one_comparison(
    course_browser: Browser, exercise_url: str
) -> None:
    # Given a numeric step that the student works out on paper.
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation/candidate")
        prompt = page.get_by_role("heading", name="What is the cost through A?", exact=True)
        # When Compare is activated twice, it compares once and does not advance.
        page.get_by_role("button", name="Compare", exact=True).dblclick()
        expect(page.get_by_role("heading", name="Answer", exact=True)).to_be_visible()
        expect(prompt).to_be_visible()
        expect(page.get_by_text("Correct", exact=True)).not_to_be_visible()
        # Then the comparison survives a real reload.
        page.reload()
        expect(page.get_by_role("heading", name="Answer", exact=True)).to_be_visible()
    finally:
        context.close()


def test_paper_only_review_and_direct_solution_do_not_require_a_form(
    course_browser: Browser, exercise_url: str
) -> None:
    # Given a proof exercise whose student may work entirely on paper.
    context = course_browser.new_context(viewport={"width": 390, "height": 900})
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-minimum-proof")
        # When opening the solution directly and comparing the guided step.
        expect(page.get_by_role("button", name="Mark reviewed", exact=True)).to_have_count(0)
        page.locator(".reading").get_by_text("Solution", exact=True).click()
        expect(
            page.locator(".solution-answers").get_by_text(
                "Take the first unsettled vertex", exact=False
            )
        ).to_be_visible()
        page.locator(".reading .segment", has_text="Guide").first.click()
        page.get_by_role("button", name="Compare", exact=True).click()
        # Then comparison is available with no typed response or automatic correctness claim.
        expect(page.get_by_label("Your answer", exact=True)).not_to_be_visible()
        expect(page.get_by_text("The minimum-choice rule says", exact=False)).to_be_visible()
        expect(page.get_by_text("Correct", exact=True)).not_to_be_visible()
        # Finishing marks the exercise completed in the outline.
        page.get_by_role("button", name="Finish", exact=True).click()
        page.get_by_role("button", name="Expand course outline", exact=True).click()
        outline_entry = page.locator(".sidebar a.unit-link", has_text="Exercise 2")
        expect(outline_entry.locator(".done-mark")).to_be_visible()
        expect(outline_entry).not_to_contain_text("Reviewed")
    finally:
        context.close()


def test_choice_feedback_revision_recovery_and_workspace_reset(
    course_browser: Browser, exercise_url: str, exercise_project: Path
) -> None:
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#bfs/flashcards")
        page.locator(".flashcard").click()
        page.locator('[data-card-action="got"]').click()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation/transfer-choice")
        page.get_by_label("Replace with 6", exact=True).check()
        page.get_by_role("button", name="Check", exact=True).click()
        verdict = page.locator(".exercise-feedback > .feedback")
        expect(verdict).to_contain_text("Include the cost of reaching the neighbor")
        explanations = page.locator(".option-explanations")
        expect(explanations).not_to_have_attribute("open", "")
        explanations.locator("summary").click()
        expect(explanations.locator("li.right")).to_contain_text("Keep 8")
        page.get_by_label("Keep 8", exact=True).check()
        expect(page.get_by_text("Not quite", exact=True)).not_to_be_visible()
        page.get_by_role("button", name="Check", exact=True).click()
        page.get_by_role("button", name="Finish", exact=True).click()
        path = content_file(exercise_project, "exercises")
        payload = json.loads(path.read_bytes())
        payload["sets"][0]["exercises"][0]["steps"][0]["prompt"] += " Explain the path cost."
        path.write_text(json.dumps(payload))
        build(exercise_project, publish=False)
        page.reload()
        # A changed exercise starts fresh, while the older record stays in storage.
        expect(page.get_by_label("Keep 8", exact=True)).not_to_be_checked()
        expect(page.get_by_text("Exercise updated · previous responses", exact=True)).to_have_count(
            0
        )
        records = """() => Object.keys(localStorage)
            .filter(key => key.startsWith('course-exercises:'))
            .filter(key => JSON.parse(localStorage.getItem(key))?.steps?.['transfer-choice']?.draft)
            .length"""
        assert page.evaluate(records) == 1
        page.get_by_label("Replace with 6", exact=True).check()
        page.reload()
        assert page.evaluate(records) == 2
        page.evaluate("localStorage.setItem('study-space:other-course:progress:v1', 'keep')")
        page.locator(".course-title").click()
        page.get_by_role("button", name="Reset progress", exact=True).click()
        page.get_by_role("button", name="Reset", exact=True).click()
        assert (
            page.evaluate("localStorage.getItem('study-space:other-course:progress:v1')") == "keep"
        )
        assert (
            page.evaluate(
                "Object.keys(localStorage)"
                ".filter(key => key.startsWith('course-exercises:')).length"
            )
            == 0
        )
        page.goto(exercise_url + "#bfs/flashcards")
        page.reload()
        page.locator(".flashcard").click()
        expect(page.locator('[data-card-action="got"]')).to_have_attribute("aria-pressed", "true")
    finally:
        context.close()


def test_exercise_passage_comment_saves_privately_and_survives_reload(
    course_browser: Browser, exercise_url: str, exercise_project: Path
) -> None:
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        page.locator('[data-field="statement:0"] p').first.evaluate("""element => {
            const range = document.createRange(); range.selectNodeContents(element);
            getSelection().removeAllRanges(); getSelection().addRange(range);
        }""")
        page.keyboard.press("Control+Alt+m")
        page.get_by_role("textbox", name="Comment", exact=True).fill(
            "Explain why discovery is not final."
        )
        page.get_by_role("button", name="Save", exact=True).click()
        marker = page.get_by_role("button", name=re.compile("1 comment on"))
        expect(marker).to_be_visible()
        page.reload()
        expect(marker).to_be_visible()
        document = json.loads((exercise_project / ".tum-mcp/comments.json").read_bytes())
        assert document["schema_version"] == 2
        assert document["comments"][0]["anchor"]["exercise_key"] == "sample-relaxation"
        assert "Explain why discovery" not in (exercise_project / "app/data.mjs").read_text()
    finally:
        context.close()


LOCATE_EXERCISE_PASSAGE = """async anchor => {
    const { locatePassage } = await import('./runtime/comments/anchors.mjs');
    const found = locatePassage(document.querySelector('.commented-reading > div'), null, anchor);
    return found && { gone: Boolean(found.gone), text: found.range?.toString(),
        field: found.section?.dataset.field };
}"""


def test_an_exercise_comment_whose_passage_a_split_moved_on_is_placed_as_before(
    course_browser: Browser, exercise_url: str, exercise_project: Path
) -> None:
    # Statement passages are numbered by section. A definition titled apart from its term
    # opened a section of its own (statement:1+1), so an unchanged passage after it left
    # statement:1; the comment found statement:1 without its quote and deleted the note.
    # 0.29.1 reads statement:1+1 as part of statement:1, and so does placing a comment.
    from tum_mcp.course.app.comments import read_comments

    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    sources = exercise["statement"][0]["sources"]
    exercise["statement"] += [
        {"kind": "text", "title": "Compare", "sources": sources, "paragraphs": ["Compare first."]},
        {
            "kind": "definition",
            "key": "candidate",
            "title": "Candidate distance",
            "term": "Candidate distance",
            "statement": "The distance through A.",
            "sources": sources,
        },
        {"kind": "text", "sources": sources, "paragraphs": ["Keep the smaller distance for B."]},
    ]
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        # The second passage stays in statement:1, but its saved context ran on into the
        # definition that the split moves to statement:1+1.
        for count, passage in enumerate(["Keep the smaller", "Compare first"], start=1):
            page.locator('[data-field="statement:1"] p', has_text=passage).evaluate(
                """element => {
                const range = document.createRange(); range.selectNodeContents(element);
                getSelection().removeAllRanges(); getSelection().addRange(range);
            }"""
            )
            page.keyboard.press("Control+Alt+m")
            page.get_by_role("textbox", name="Comment", exact=True).fill(passage)
            page.get_by_role("button", name="Save", exact=True).click()
            expect(page.locator(f'.comment-marker[data-count="{count}"]')).to_be_visible()
        saved, before = read_comments(exercise_project)["comments"]
        assert {saved["anchor"]["field"], before["anchor"]["field"]} == {"statement:1"}
        exercise["statement"][2]["title"] = "Relaxation rule"
        path.write_text(json.dumps(payload))
        build(exercise_project, publish=False)
        page.reload()
        expect(page.get_by_role("heading", name="Relaxation rule")).to_be_visible()
        page.wait_for_load_state("networkidle")
        # Each is highlighted where 0.29.1 has it, the moved one in the split-off section.
        found = [page.evaluate(LOCATE_EXERCISE_PASSAGE, item["anchor"]) for item in (saved, before)]
        assert found == [
            {"gone": False, "text": "Keep the smaller distance for B.", "field": "statement:1+1"},
            {"gone": False, "text": "Compare first.", "field": "statement:1"},
        ]
        assert read_comments(exercise_project)["comments"] == [saved, before]
    finally:
        context.close()


# Release gate: a lead-in longer than the 80 saved characters, so the saved prefix no longer
# reaches the heading, and the same follow-on; nothing in the context tells the two apart.
LEAD_IN = (
    "Take the jobs in the order given above, schedule each as early as its release allows,"
    " and keep the machine busy."
)


# Saves an anchor with the runtime at `path` on the passage from the start of `first` to the
# end of `last` (the `nth` element holding `first`) in the statement.
SAVE_EXERCISE_PASSAGE = """async ([path, first, last, nth]) => {
    const { selectedPassage } = await import(path);
    const root = document.querySelector('.commented-reading > div');
    const holding = part => [...root.querySelectorAll('#exercise-question :is(p, dd)')]
        .filter(element => element.textContent.includes(part));
    const start = holding(first)[nth], end = holding(last).find(element => element === start
        || start.compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING);
    const text = (element, part) => [...element.childNodes].find(node => node.data?.includes(part));
    const range = document.createRange();
    range.setStart(text(start, first), text(start, first).data.indexOf(first));
    range.setEnd(text(end, last), text(end, last).data.indexOf(last) + last.length);
    return selectedPassage(root, { title: 'Exercise' }, range)?.anchor ?? null;
}"""


@pytest.mark.parametrize(
    ("blocks", "passage", "expected"),
    [
        # Two copies with the same context: 0.29.1 finds both and places neither, and the
        # label must not tell the copy commented on from the other.
        (
            [
                {"kind": "text", "title": "(a)", "paragraphs": [LEAD_IN, "Compute.", "Justify."]},
                {"kind": "definition", "key": "bound", "term": "Bound", "statement": LEAD_IN},
                {"kind": "text", "paragraphs": ["Compute.", "Justify."]},
            ],
            ["Compute.", "Compute.", 1],
            None,
        ),
        # Running from the definition into the text after it: 0.29.1 places it.
        (
            [
                {"kind": "text", "title": "(a)", "paragraphs": ["Use the rule."]},
                {
                    "kind": "definition",
                    "key": "bound",
                    "term": "Bound",
                    "statement": "An upper limit.",
                },
                {"kind": "text", "paragraphs": ["Compute the bound.", "Justify."]},
            ],
            ["upper limit.", "Compute", 0],
            {"gone": False, "text": "upper limit.b.Compute", "field": "statement:1+1"},
        ),
    ],
    ids=["twin", "across"],
)
def test_a_question_label_on_a_split_off_definition_is_not_read_as_passage_text(
    course_browser: Browser,
    exercise_url: str,
    exercise_project: Path,
    blocks: list[dict],
    passage: list,
    expected: dict | None,
) -> None:
    # Review: a statement section titled like "(b)" shows the label "b." before its text.
    # Once a definition titled "(b)" opened a section of its own, it got that label, which
    # 0.29.1 never showed, inside the text placing reads as 0.29.1 read it. A comment on the
    # second of two copies was then highlighted on the first, and one running from the
    # definition into the next text was reported gone, which deletes the note.
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    sources = exercise["statement"][0]["sources"]
    added = [{"sources": sources, **block} for block in blocks]
    added[1]["title"] = "Bound"
    exercise["statement"] += added
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    runtime = exercise_project / "app/runtime/comments"
    legacy = Path(__file__).parents[1] / "fixtures/course_app/anchors-0.29.1.mjs"
    (runtime / legacy.name).write_bytes(legacy.read_bytes())
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        expect(page.get_by_text("Justify.").first).to_be_visible()
        # Saved by 0.29.1, which shows this page as this build does while the definition is
        # titled by its own term.
        anchor = page.evaluate(
            SAVE_EXERCISE_PASSAGE, [f"./runtime/comments/{legacy.name}", *passage]
        )
        assert anchor["field"] == "statement:1"
        added[1]["title"] = "(b)"
        path.write_text(json.dumps(payload))
        build(exercise_project, publish=False)
        page.reload()
        expect(page.locator(".question-label", has_text="b.")).to_be_visible()
        page.wait_for_load_state("networkidle")
        assert page.evaluate(LOCATE_EXERCISE_PASSAGE, anchor) == expected
    finally:
        context.close()


def test_an_exercise_comment_beside_a_split_off_section_is_saved_as_0291_saves_it(
    course_browser: Browser, exercise_url: str, exercise_project: Path
) -> None:
    # Review: a new comment took its context from its own statement section alone, cut where a
    # definition titled apart from its term now opens one (statement:1+1), while placing reads
    # on through it. A comment before a split-off copy with the same lead-in was unplaced once
    # saved and, after the sentence was edited, highlighted on the copy. Each passage is saved
    # as 0.29.1 saves it: under statement:1, with the context running on.
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    sources = exercise["statement"][0]["sources"]
    exercise["statement"] += [
        {
            "kind": "text",
            "title": "First",
            "sources": sources,
            "paragraphs": [LEAD_IN, "Compute the bound."],
        },
        {
            "kind": "definition",
            "key": "bound",
            "title": "Bounds in general",
            "term": "Bound",
            "statement": "An upper limit.",
            "sources": sources,
        },
        {
            "kind": "text",
            "sources": sources,
            "paragraphs": [LEAD_IN, "Compute the bound.", "Explain."],
        },
    ]
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    own = "./runtime/comments/anchors.mjs"
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        expect(page.get_by_role("heading", name="Bounds in general")).to_be_visible()
        saved = [
            page.evaluate(
                SAVE_EXERCISE_PASSAGE, [own, "Compute the bound.", "Compute the bound.", nth]
            )
            for nth in (0, 1)
        ]
        assert [anchor["field"] for anchor in saved] == ["statement:1", "statement:1"]
        assert saved[0]["suffix"].startswith("BoundAn upper limit.")
        placed = [page.evaluate(LOCATE_EXERCISE_PASSAGE, anchor) for anchor in saved]
        assert placed == [
            {"gone": False, "text": "Compute the bound.", "field": "statement:1"},
            {"gone": False, "text": "Compute the bound.", "field": "statement:1+1"},
        ]
        exercise["statement"][-3]["paragraphs"][1] = "Compute the upper bound."
        path.write_text(json.dumps(payload))
        build(exercise_project, publish=False)
        page.reload()
        expect(page.get_by_text("Compute the upper bound.")).to_be_visible()
        page.wait_for_load_state("networkidle")
        # Never moved to the copy in the split-off section.
        assert page.evaluate(LOCATE_EXERCISE_PASSAGE, saved[0]) is None
    finally:
        context.close()


def test_a_development_comment_on_a_split_off_field_is_never_moved_to_the_field_above(
    course_browser: Browser, exercise_url: str, exercise_project: Path
) -> None:
    # Only a development build saved comments on a split-off field (statement:1+1), with the
    # context cut at that section's end. Such a comment is read as 0.29.1 reads statement:1,
    # so a copy above with the same context makes it ambiguous; once the commented copy was
    # edited away, the copy above must not be taken for it.
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    sources = exercise["statement"][0]["sources"]
    paragraphs = [LEAD_IN, "Compute the bound.", "Justify."]
    exercise["statement"] += [
        {"kind": "text", "title": "Part one", "sources": sources, "paragraphs": list(paragraphs)},
        {
            "kind": "definition",
            "title": "Bounds in general",
            "term": "Bound",
            "statement": "An upper limit.",
            "sources": sources,
        },
        {"kind": "text", "sources": sources, "paragraphs": list(paragraphs)},
    ]
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    anchor = {
        "workspace": "exercises",
        "view": "exercises",
        "set_key": "sheet-1",
        "exercise_key": "sample-relaxation",
        "step_key": None,
        "field": "statement:1+1",
        "quote": "Compute the bound.",
        "prefix": LEAD_IN[-80:],
        "suffix": "Justify.",
    }
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        expect(page.get_by_role("heading", name="Bounds in general")).to_be_visible()
        both = page.evaluate(LOCATE_EXERCISE_PASSAGE, anchor)
        exercise["statement"][-1]["paragraphs"][1] = "Compute the upper bound."
        path.write_text(json.dumps(payload))
        build(exercise_project, publish=False)
        page.reload()
        expect(page.get_by_text("Compute the upper bound.")).to_be_visible()
        page.wait_for_load_state("networkidle")
        edited = page.evaluate(LOCATE_EXERCISE_PASSAGE, anchor)
    finally:
        context.close()
    # 0.29.1's rule finds both copies in statement:1, and then only the one above.
    assert (both, edited) == (None, None)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        # Release gate: the other problem has the same sentence after different words.
        (
            ["The release time is 3.", "Compute the bound."],
            ["The deadline is 7.", "Compute the bound."],
        ),
        # Review: parallel problems with the same words that differ only by their heading.
        (
            ["Use the schedule above.", "Compute the bound."],
            ["Use the schedule above.", "Compute the bound."],
        ),
        (
            ["Compute the bound.", "Justify your answer."],
            ["Compute the bound.", "Justify your answer."],
        ),
        (
            [LEAD_IN, "Compute the bound.", "Justify your answer."],
            [LEAD_IN, "Compute the bound.", "Justify your answer."],
        ),
    ],
    ids=["different-lead-in", "same-lead-in", "shared-follow-on", "same-long-lead-in"],
)
def test_a_comment_on_an_edited_sentence_is_not_moved_to_the_same_words_elsewhere(
    course_browser: Browser,
    exercise_url: str,
    exercise_project: Path,
    first: list[str],
    second: list[str],
) -> None:
    # A comment on "Compute the bound." in one statement section was moved, after that
    # sentence was edited, to another problem that used the same sentence. The saved context
    # names the first problem's heading, which still stands, so it is no evidence of a move.
    from tum_mcp.course.app.comments import read_comments

    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    sources = exercise["statement"][0]["sources"]
    exercise["statement"] += [
        {"kind": "text", "title": "First bound", "sources": sources, "paragraphs": list(first)},
        {"kind": "text", "title": "Second bound", "sources": sources, "paragraphs": list(second)},
    ]
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        page.locator('[data-field="statement:1"] p', has_text="Compute the bound.").evaluate(
            """element => {
            const range = document.createRange(); range.selectNodeContents(element);
            getSelection().removeAllRanges(); getSelection().addRange(range);
        }"""
        )
        page.keyboard.press("Control+Alt+m")
        page.get_by_role("textbox", name="Comment", exact=True).fill("Which bound?")
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page.locator('.comment-marker[data-count="1"]')).to_be_visible()
        [saved] = read_comments(exercise_project)["comments"]
        assert (saved["anchor"]["field"], saved["anchor"]["quote"]) == (
            "statement:1",
            "Compute the bound.",
        )
        edited = first.index("Compute the bound.")
        exercise["statement"][-2]["paragraphs"][edited] = "Compute the lower bound."
        path.write_text(json.dumps(payload))
        build(exercise_project, publish=False)
        page.reload()
        expect(page.get_by_text("Compute the lower bound.")).to_be_visible()
        page.wait_for_load_state("networkidle")
        found = page.evaluate(LOCATE_EXERCISE_PASSAGE, saved["anchor"])
        # Unplaced, never attached to the second problem, and kept for the author to resolve.
        assert found is None
        assert read_comments(exercise_project)["comments"] == [saved]
    finally:
        context.close()


def test_a_later_statement_section_keeps_its_number_when_a_definition_opens_a_section(
    course_browser: Browser, exercise_url: str, exercise_project: Path
) -> None:
    # Release review: 0.29.1 kept a definition titled apart from its term inside the section
    # above; this build gives it a section of its own. Numbering that new section shifted every
    # later statement field up by one, so a comment saved on "Part two" as statement:2 was
    # placed on the definition's section, which now held the same words under statement:2.
    from tum_mcp.course.app.comments import read_comments

    locate = """async anchor => {
        const { locatePassage } = await import('./runtime/comments/anchors.mjs');
        const root = document.querySelector('.commented-reading > div');
        const found = locatePassage(root, null, anchor);
        const host = found?.range?.startContainer.parentElement?.closest('.reading-material');
        return found && { gone: Boolean(found.gone), text: found.range?.toString(),
            heading: host?.querySelector('.section-heading :is(h2, h3, h4)')?.textContent };
    }"""
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    sources = exercise["statement"][0]["sources"]
    paragraphs = [LEAD_IN, "Compute the bound.", "Justify."]
    exercise["statement"] += [
        {"kind": "text", "title": "Part one", "sources": sources, "paragraphs": ["Use the rule."]},
        # Titled by its own term, it joins "Part one", as every definition did in 0.29.1.
        {
            "kind": "definition",
            "key": "bound",
            "title": "Bound",
            "term": "Bound",
            "statement": "An upper limit.",
            "sources": sources,
        },
        {"kind": "text", "sources": sources, "paragraphs": list(paragraphs)},
        {"kind": "text", "title": "Part two", "sources": sources, "paragraphs": list(paragraphs)},
    ]
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        part_two = page.locator('[data-comment-target="exercises"]', has_text="Part two")
        part_two.locator("p", has_text="Compute the bound.").evaluate("""element => {
            const range = document.createRange(); range.selectNodeContents(element);
            getSelection().removeAllRanges(); getSelection().addRange(range);
        }""")
        page.keyboard.press("Control+Alt+m")
        page.get_by_role("textbox", name="Comment", exact=True).fill("Which bound?")
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page.locator('.comment-marker[data-count="1"]')).to_be_visible()
        [saved] = read_comments(exercise_project)["comments"]
        assert saved["anchor"]["field"] == "statement:2"
        # The same content as 0.29.1 wrote it, rendered by this build's section rule.
        exercise["statement"][-3]["title"] = "Bound rule"
        path.write_text(json.dumps(payload))
        build(exercise_project, publish=False)
        page.reload()
        expect(page.get_by_role("heading", name="Bound rule")).to_be_visible()
        page.wait_for_load_state("networkidle")
        found = page.evaluate(locate, saved["anchor"])
        fields = page.locator('#exercise-question [data-comment-target="exercises"]').evaluate_all(
            "items => items.map(item => item.dataset.field)"
        )
    finally:
        context.close()
    # The definition's new section is numbered after the one it split from; 0.29.1 finds no
    # such field after a rollback and leaves a comment on it unplaced.
    assert fields == ["statement:0", "statement:1", "statement:1+1", "statement:2"]
    assert found == {"gone": False, "text": "Compute the bound.", "heading": "Part two"}
    assert read_comments(exercise_project)["comments"] == [saved]


def test_a_comment_on_an_edited_hint_is_kept_while_another_hint_holds_its_words(
    course_browser: Browser, exercise_url: str, exercise_project: Path
) -> None:
    # A hint edited to drop the passage no longer holds it, but another hint of the same
    # exercise now does. Deleting is irreversible, so the comment is kept unplaced, never
    # moved to the other hint; it is gone only once no shown passage of the exercise holds it.
    from tum_mcp.course.app.comments import read_comments

    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        page.locator(".reading .segment", has_text="Guide").first.click()
        page.get_by_role("button", name="Hint", exact=True).click()
        hint = page.locator('[data-field="hint:0"]')
        hint.evaluate("""element => {
            const range = document.createRange(); range.selectNodeContents(element);
            getSelection().removeAllRanges(); getSelection().addRange(range);
        }""")
        page.keyboard.press("Control+Alt+m")
        page.get_by_role("textbox", name="Comment", exact=True).fill("Which edges?")
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page.get_by_role("button", name=re.compile("1 comment on"))).to_be_visible()
        [saved] = read_comments(exercise_project)["comments"]
        assert saved["anchor"]["field"] == "hint:0"
        path = content_file(exercise_project, "exercises")
        payload = json.loads(path.read_bytes())
        step = payload["sets"][0]["exercises"][0]["steps"][0]
        step["hints"] = [
            "Every edge on the way counts.",
            f"{saved['anchor']['quote']} Add the distance to A and the weight from A to B.",
        ]
        path.write_text(json.dumps(payload))
        build(exercise_project, publish=False)
        page.reload()
        # The rebuilt exercise starts over, so both hints are asked for again.
        page.locator(".reading .segment", has_text="Guide").first.click()
        page.get_by_role("button", name="Hint", exact=True).click()
        expect(hint).to_have_text("Every edge on the way counts.")
        page.get_by_role("button", name="Hint", exact=True).click()
        expect(page.locator('[data-field="hint:1"]')).to_contain_text("Add the distance")
        found = page.evaluate(LOCATE_EXERCISE_PASSAGE, saved["anchor"])
        lost = page.evaluate(LOCATE_EXERCISE_PASSAGE, {**saved["anchor"], "quote": "Vanished."})
    finally:
        context.close()
    assert found is None
    assert lost == {"gone": True, "text": None, "field": None}
    assert read_comments(exercise_project)["comments"] == [saved]


def test_blocked_storage_keeps_the_current_session_usable(
    course_browser: Browser, exercise_url: str
) -> None:
    context = course_browser.new_context()
    try:
        context.add_init_script("""Storage.prototype.setItem = function () {
            throw new DOMException('Synthetic quota', 'QuotaExceededError');
        };""")
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation/candidate")
        page.get_by_role("button", name="Compare", exact=True).click()
        expect(page.get_by_role("heading", name="Answer", exact=True)).to_be_visible()
        expect(page.get_by_text("Progress cannot be saved", exact=False)).to_be_visible()
        switch_workspace(page, "Study")
        switch_workspace(page, "Exercises")
        expect(page.get_by_role("heading", name="Answer", exact=True)).to_be_visible()
    finally:
        context.close()


def test_missing_course_data_offers_recovery_instead_of_loading_forever(
    course_browser: Browser, exercise_url: str
) -> None:
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.route("**/data.mjs", lambda route: route.abort())
        page.goto(exercise_url)
        expect(page.get_by_role("heading", name="Course unavailable", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Reload course", exact=True)).to_be_visible()
    finally:
        context.close()


@pytest.mark.parametrize("missing", ["study", "exercises"])
def test_unprepared_workspace_has_a_path_back_to_prepared_content(
    course_browser: Browser, exercise_project: Path, missing: str
) -> None:
    content_file(exercise_project, missing).unlink()
    build(exercise_project, publish=False)
    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(exercise_project / "app"))
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        context = course_browser.new_context()
        try:
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/#{missing}")
            available = "Exercises" if missing == "study" else "Study"
            page.get_by_role("link", name="Open " + available, exact=True).click()
            expect(page.get_by_role("heading", level=1)).not_to_have_text(missing.capitalize())
            assert page.get_by_text("has not been prepared", exact=False).count() == 0
        finally:
            context.close()
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


@pytest.mark.parametrize("exercise_only", [False, True])
def test_static_exercises_under_a_project_prefix(
    course_browser: Browser, exercise_project: Path, tmp_path: Path, exercise_only: bool
) -> None:
    if exercise_only:
        (content_file(exercise_project, "study")).unlink()
    build(exercise_project, publish=False)
    host = tmp_path / "host"
    site = host / "course"
    site.mkdir(parents=True)
    for name, value in export_site(exercise_project).items():
        target = site / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(value)
    context = course_browser.new_context(
        viewport={"width": 1440 if exercise_only else 390, "height": 900}
    )
    with PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(host))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            page = context.new_page()
            requests = []
            errors = []
            console_errors = []
            failed_requests = []
            page.on("request", lambda request: requests.append(request.url))
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on(
                "console",
                lambda message: (
                    console_errors.append(message.text) if message.type == "error" else None
                ),
            )
            page.on(
                "requestfailed",
                lambda request: failed_requests.append((request.url, request.failure)),
            )
            base = f"http://127.0.0.1:{server.server_port}/course/"
            try:
                page.goto(base + "#exercises/sheet-1/sample-relaxation/candidate")
                page.get_by_role("button", name="Compare", exact=True).wait_for()
                page.get_by_role("button", name="Compare", exact=True).click()
                expect(page.get_by_role("heading", name="Answer", exact=True)).to_be_visible()
                page.reload()
                expect(page.get_by_role("heading", name="Answer", exact=True)).to_be_visible()
                assert errors == []
                assert all(url.startswith(base) for url in requests)
                assert not any("/_study/comments" in url for url in requests)
                if exercise_only:
                    expect(page.get_by_role("link", name="Study", exact=True)).to_have_count(0)
            except (BrowserTimeout, AssertionError) as error:
                pytest.fail(
                    f"Static exercise did not become usable: url={page.url!r}, "
                    f"failure={error!s}, "
                    f"page_errors={errors!r}, console_errors={console_errors!r}, "
                    f"failed_requests={failed_requests!r}, "
                    f"body={page.locator('body').inner_text()[:2000]!r}",
                    pytrace=False,
                )
        finally:
            context.close()
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


@pytest.mark.parametrize("exercise_project", ["responses"], indirect=True)
def test_table_math_code_and_graph_work_survives_edits_reload_and_navigation(
    course_browser: Browser, exercise_url: str, exercise_project: Path
) -> None:
    # Each new response contract gets one behavioral journey, rather than a viewport matrix.
    context = course_browser.new_context(viewport={"width": 390, "height": 844})
    try:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        route = exercise_url + "#exercises/responses/response-controls/"
        page.goto(route + "table")
        # The table is filled in on paper: answer cells stay empty, nothing is typed.
        expect(page.locator(".answer-table td.blank-cell")).to_have_count(2)
        expect(page.locator(".answer-table input")).to_have_count(0)
        page.get_by_role("button", name="Compare", exact=True).click()
        expected = page.locator(".expected-answer table")
        expect(expected.locator("tbody tr").first).to_contain_text("4")
        page.reload()
        expect(expected).to_be_visible()
        page.locator("button.primary", has_text="Next step").click()
        expect(page.locator(".exercise-response textarea")).to_have_count(0)
        page.get_by_role("button", name="Compare", exact=True).click()
        expect(page.get_by_text("Correct", exact=True)).not_to_be_visible()
        page.locator("button.primary", has_text="Next step").click()
        code = page.get_by_label("Your code (Python)", exact=True)
        expect(code).to_have_value("def add(a, b):\n    # Return the sum.\n    pass\n")
        code.fill("def add(a, b):\n    return a + b\n")
        expect(code).to_have_value("def add(a, b):\n    return a + b\n")
        switch_workspace(page, "Study")
        switch_workspace(page, "Exercises")
        expect(page.get_by_label("Your code (Python)", exact=True)).to_have_value(
            "def add(a, b):\n    return a + b\n"
        )
        page.get_by_role("button", name="Compare", exact=True).click()
        page.locator("button.primary", has_text="Next step").click()
        for name in ("A", "C"):
            page.get_by_role("button", name=name, exact=True).click()
        page.get_by_role("button", name="Undo", exact=True).click()
        for name in ("B", "C"):
            page.get_by_role("button", name=name, exact=True).click()
        page.reload()
        expect(page.get_by_text("Path: A → B → C", exact=True)).to_be_visible()
        page.get_by_role("button", name="Compare", exact=True).click()
        # The answer is drawn on the graph, with the same path in words as its caption.
        compared = page.locator(".feedback.compare")
        expect(compared.locator(".diagram-state")).to_contain_text("Path: A → B → C")
        expect(compared.locator(".graph g.active")).to_have_count(3)
        expect(compared.locator(".graph .edge.active")).to_have_count(2)
        for step, labels, shown in (
            ("graph-nodes", ["A", "B", "C"], "Nodes: A, B, C"),
            ("graph-edges", ["A → B", "B → C"], "Edges: A–B, B–C"),
        ):
            page.goto(route + step)
            for label in labels:
                page.get_by_role("checkbox", name=label, exact=True).check()
            page.get_by_role("button", name="Compare", exact=True).click()
            expect(page.locator(".feedback.compare .diagram-state")).to_contain_text(shown)
        assert errors == []
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        context.close()


def test_workspace_picker_is_single_keyboard_operable_and_pinned(
    course_browser: Browser, exercise_url: str
) -> None:
    context = course_browser.new_context(viewport={"width": 1440, "height": 600})
    try:
        page = context.new_page()
        page.goto(exercise_url)
        trigger = page.locator(".workspace-trigger")
        expect(trigger).to_have_count(1)
        assert page.locator("main .workspace-picker").count() == 0
        trigger.focus()
        trigger.press("Enter")
        expect(page.get_by_role("menuitemradio", name="Study", exact=True)).to_be_focused()
        page.keyboard.press("ArrowDown")
        expect(page.get_by_role("menuitemradio", name="Exercises", exact=True)).to_be_focused()
        page.keyboard.press("Escape")
        expect(trigger).to_be_focused()
        expect(page.get_by_role("menu", name="Choose workspace")).not_to_be_visible()
        trigger.click()
        page.locator("h1").click()
        expect(page.get_by_role("menu", name="Choose workspace")).not_to_be_visible()
        position = trigger.bounding_box()
        assert position and position["y"] > 480
        page.set_viewport_size({"width": 320, "height": 568})
        expand = page.get_by_role("button", name="Expand course outline", exact=True)
        if expand.is_visible():
            expand.click()
        trigger.click()
        page.keyboard.press("Escape")
        expect(trigger).to_be_focused()
        # Escape closes the menu first; a second press closes the mobile outline.
        page.keyboard.press("Escape")
        expect(page.get_by_role("button", name="Expand course outline", exact=True)).to_be_focused()
    finally:
        context.close()


@pytest.mark.parametrize("exercise_project", ["responses"], indirect=True)
@pytest.mark.parametrize("width", [390, 1440])
def test_line_graph_tap_keyboard_coordinates_and_saved_comparison(
    course_browser: Browser, exercise_url: str, width: int
) -> None:
    context = course_browser.new_context(viewport={"width": width, "height": 844}, has_touch=True)
    try:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(exercise_url + "#exercises/responses/response-controls/plot")
        left, middle, right = [page.get_by_label(f"y at x = {x}", exact=True) for x in (-1, 0, 1)]
        left.fill("0")
        right.fill("2")
        graph = page.locator(".plot-response svg[role=group]")
        # The fixture's vertical axis midpoint is x=0,y=1 at every responsive chart size.
        graph.scroll_into_view_if_needed()
        box = graph.locator(".plot-area").bounding_box()
        assert box
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        expect(middle).to_have_value("1")
        page.get_by_role("button", name="Compare", exact=True).click()
        expect(page.locator(".expected-answer tbody tr")).to_have_count(3)
        handle = page.get_by_role("slider", name="x = 0, y = 1", exact=True)
        handle.press("ArrowDown")
        expect(middle).to_have_value("0.5")
        expect(page.locator(".expected-answer")).to_have_count(0)
        middle.fill("1")
        page.reload()
        expect(middle).to_have_value("1")
        page.get_by_role("button", name="Compare", exact=True).click()
        page.get_by_role("button", name="Finish", exact=True).click()
        assert page.evaluate("""() => Object.entries(localStorage)
            .some(([key, value]) => key.endsWith(':completed:v1')
                && JSON.parse(value)['#exercises/responses/response-controls'] === true)""")
        page.get_by_role("button", name="Clear", exact=True).click()
        expect(left).to_have_value("")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert errors == []
    finally:
        context.close()


def test_section_references_are_compact_reachable_and_dismissible(
    course_browser: Browser, exercise_url: str
) -> None:
    context = course_browser.new_context(viewport={"width": 320, "height": 568})
    try:
        page = context.new_page()
        page.goto(exercise_url + "#weighted/content")
        # Every section cites the same source, so the page cites it once beside its eyebrow.
        expect(page.locator(".read-section .citation:visible")).to_have_count(0)
        note = page.locator(".page-citation")
        summary = note.locator("summary")
        expect(note.locator(".citation-panel")).not_to_be_visible()
        assert summary.get_attribute("aria-label") == "Sources for this page"
        summary.click()
        panel = note.locator(".citation-panel")
        expect(panel).to_be_visible()
        expect(panel).to_contain_text("Weighted paths")
        bounds = panel.bounding_box()
        assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= 320
        summary.press("Escape")
        expect(panel).not_to_be_visible()
        expect(summary).to_be_focused()
        summary.click()
        # Any click outside the note closes it; the open panel itself covers the title.
        page.mouse.click(160, 548)
        expect(panel).not_to_be_visible()
        assert not page.get_by_role("link", name="Back to exercises", exact=True).count()
        assert not page.get_by_role("link", name="Back to question", exact=True).count()
    finally:
        context.close()


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("exercise_project", ["responses"], indirect=True)
def test_step_arrows_keep_the_same_control_focus_and_alignment(
    course_browser: Browser, exercise_url: str, width: int
) -> None:
    context = course_browser.new_context(viewport={"width": width, "height": 844})
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/responses/response-controls/code")
        editor = page.get_by_label("Your code (Python)", exact=True)
        editor.fill("def add(a, b):\n    return a + b\n")
        previous = page.get_by_role("button", name="Previous step", exact=True)
        following = page.get_by_role("button", name="Next step", exact=True)
        before = following.bounding_box()
        assert before
        # Real mouse navigation keeps the actual toolbar DOM and focus in place.
        following.evaluate('element => { element.dataset.originalControl = "true"; }')
        following.click()
        expect(
            page.get_by_role("heading", name="Build the directed path from A to C.", exact=True)
        ).to_be_visible()
        expect(following).to_have_attribute("data-original-control", "true")
        expect(following).to_be_focused()
        after = following.bounding_box()
        assert after and abs(after["y"] - before["y"]) <= 2
        previous.click()
        expect(editor).to_have_value("def add(a, b):\n    return a + b\n")
        expect(previous).to_be_focused()
        final = previous.bounding_box()
        assert final and abs(final["y"] - before["y"]) <= 2
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        context.close()


def test_compare_is_the_one_place_a_step_reveals_its_reasoning(
    course_browser: Browser, exercise_project: Path, exercise_url: str
) -> None:
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    steps = payload["sets"][0]["exercises"][0]["steps"]
    ungraded = steps[0]
    ungraded.pop("check")
    ungraded["hints"] = ["Add the edge to the distance of A."]
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    context = course_browser.new_context()
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation/candidate")
        explanation = page.locator("#content").get_by_text(ungraded["explanation"], exact=True)
        # Hints run out without turning into a second way to reveal the answer.
        page.get_by_role("button", name="Hint", exact=True).click()
        expect(page.get_by_role("button", name="Next hint", exact=True)).to_have_count(0)
        expect(page.get_by_role("button", name="Show explanation", exact=True)).to_have_count(0)
        expect(explanation).to_have_count(0)
        # A step without a check is compared too, and shows its reasoning once.
        page.get_by_role("button", name="Compare", exact=True).click()
        expect(explanation).to_have_count(1)
        expect(page.locator("button.primary", has_text="Next step")).to_be_enabled()
    finally:
        context.close()


@pytest.mark.parametrize("width,theme", [(390, "light"), (1440, "dark")])
def test_study_passages_terms_and_answers_open_in_place_without_losing_work(
    course_browser: Browser, exercise_project: Path, exercise_url: str, width: int, theme: str
) -> None:
    # Given a Study definition the exercise names, a marked term in a step and two part answers.
    content_path = content_file(exercise_project, "study")
    content = json.loads(content_path.read_bytes())
    weighted = next(unit for unit in content["units"] if unit["key"] == "weighted")
    weighted["blocks"].insert(
        0,
        {
            "kind": "definition",
            "key": "relaxation",
            "sources": ["weighted"],
            "term": "Relaxation",
            "statement": "Replacing a distance estimate by a cheaper one found through a neighbor.",
            "conditions": [
                "A cheaper route replaces the stored estimate after comparing both costs. " * 5
                for _ in range(6)
            ],
        },
    )
    content_path.write_text(json.dumps(content))
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    exercise["prerequisites"][0]["block"] = "relaxation"
    exercise["steps"][1]["prompt"] = "Why does {{relaxation}} replace d(B)?"
    exercise["parts"] = ["(a) Compute the cost through A.", "(b) Decide whether to replace d(B)."]
    answer = exercise["solution"]["answers"][0]
    exercise["solution"]["answers"] = [answer | {"label": "(a)"}, answer | {"label": "(b)"}]
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    context = course_browser.new_context(
        viewport={"width": width, "height": 900}, color_scheme=theme
    )
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation/reason")
        prompt = page.get_by_role("heading", name="Why does Relaxation replace d(B)?")
        expect(prompt).to_be_visible()
        scroll = "(document.scrollingElement.scrollTop || document.querySelector('main').scrollTop)"
        # When the student opens the term, then the Study passage, then closes it.
        page.get_by_role("button", name="relaxation", exact=True).click()
        expect(page.get_by_role("status").filter(has_text="cheaper one")).to_be_visible()
        page.keyboard.press("Escape")
        # The Recall chip names the idea; its reminder leads on to the whole passage.
        chip = page.locator(".recall-chip", has_text="Relaxation")
        chip.click()
        page.get_by_role("button", name="Open lesson", exact=True).click()
        panel = page.get_by_role("dialog", name="Relaxation")
        expect(panel).to_contain_text("through a neighbor")
        if width < 1200:
            bounds = panel.bounding_box()
            assert bounds is not None
            assert abs(bounds["x"]) <= 1 and abs(bounds["y"]) <= 1
            assert abs(bounds["width"] - width) <= 1
            assert abs(bounds["height"] - 900) <= 1
            assert panel.evaluate("(dialog) => dialog.scrollHeight > dialog.clientHeight")
            panel.evaluate("(dialog) => { dialog.scrollTop = dialog.scrollHeight; }")
            close = panel.get_by_role("button", name="Close", exact=True).bounding_box()
            assert close is not None and close["y"] >= 0
        evidence = Path(os.environ.get("TUM_MCP_GUIDE_QA_PATH", str(exercise_project.parent)))
        evidence.mkdir(parents=True, exist_ok=True)
        page.evaluate("() => document.fonts.ready")
        page.screenshot(path=str(evidence / f"reference-{width}-{theme}.png"))
        # Measured with the panel open: a click first scrolls its target into view.
        before = page.evaluate(scroll)
        expect(panel.get_by_role("link", name="Open in Study")).to_have_attribute(
            "href", "#weighted/content/relaxation"
        )
        panel.get_by_role("button", name="Close", exact=True).click()
        # Then the same step, focus point and scroll position remain, and nothing navigated.
        expect(panel).to_have_count(0)
        expect(chip).to_be_focused()
        assert page.url.endswith("#exercises/sheet-1/sample-relaxation/reason")
        assert abs(page.evaluate(scroll) - before) <= 2
        # And the solution answers each original part under its own label.
        page.locator(".reading").get_by_text("Solution", exact=True).click()
        labels = page.locator(".solution-label")
        expect(labels).to_have_text(["(a)", "(b)"])
        assert errors == []
    finally:
        context.close()


def test_question_labels_sit_inline_and_nest_under_their_question(
    course_browser: Browser, exercise_project: Path, exercise_url: str
) -> None:
    # A pilot showed parts as headings "a" above their text, and some problems titled with
    # their own number; a label now prints as "a." before the text and "i." nests below it.
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    sources = exercise["statement"][0]["sources"]
    exercise["label"] = "Problem 2.1"
    exercise["parts"] = ["a", "b(i)", "b(ii)"]
    exercise["part_blocks"] = {"a": "first", "b(i)": "second", "b(ii)": "third"}
    text = partial(dict, kind="text", sources=sources)
    exercise["statement"] = [
        text(title="2.1", paragraphs=["Use the graph from the lecture."]),
        text(key="first", title="(a)", paragraphs=["Find the cost through A."]),
        text(title="b", paragraphs=["Compare the two routes."]),
        text(key="second", title="i", level=2, paragraphs=["Which route is cheaper?"]),
        text(key="third", title="ii", level=2, paragraphs=["What changes on a tie?"]),
    ]
    for step, part in zip(exercise["steps"], exercise["parts"], strict=True):
        step["part"] = part
    answer = exercise["solution"]["answers"][0]
    exercise["solution"]["answers"] = [answer | {"label": part} for part in exercise["parts"]]
    path.write_text(json.dumps(payload), encoding="utf-8")
    build(exercise_project, publish=False)
    page = course_browser.new_page(viewport={"width": 390, "height": 900})
    try:
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        question = page.locator("#exercise-question")
        expect(question.locator(".question-label")).to_have_text(["a.", "b.", "i.", "ii."])
        expect(question.get_by_role("heading")).to_have_count(0)
        left = page.evaluate(
            """() => Object.fromEntries([...document.querySelectorAll('.question-label')].map(
                label => [label.textContent, {label: label.getBoundingClientRect().left,
                    text: label.parentElement.getBoundingClientRect().left}]))"""
        )
        assert abs(left["a."]["label"] - left["b."]["label"]) < 1
        assert abs(left["i."]["label"] - left["b."]["text"]) < 1
        assert abs(left["i."]["label"] - left["ii."]["label"]) < 1
        expect(page.locator(".exercise-part")).to_have_count(3)
    finally:
        page.close()


@pytest.mark.parametrize("width,theme", [(390, "light"), (1440, "dark")])
def test_guides_follow_their_parts_and_keep_nested_context(
    course_browser: Browser, exercise_project: Path, exercise_url: str, width: int, theme: str
) -> None:
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    exercise = payload["sets"][0]["exercises"][0]
    sources = exercise["statement"][0]["sources"]
    exercise["parts"] = ["(a)", "(b)"]
    exercise["part_blocks"] = {"(a)": "cost", "(b)": "decision"}
    exercise["statement"] = [
        {
            "kind": "text",
            "title": "Shared data",
            "sources": sources,
            "paragraphs": ["Use the same graph for both parts."],
        },
        {
            "kind": "text",
            "key": "cost",
            "title": "Compute the cost",
            "sources": sources,
            "paragraphs": ["Find the cost through A."],
        },
        {
            "kind": "table",
            "sources": sources,
            "caption": "Costs",
            "columns": ["Current", "Candidate"],
            "rows": [["5", "3"]],
        },
        {
            "kind": "text",
            "title": "Context for the second question",
            "sources": sources,
            "paragraphs": ["Use the candidate cost for the next comparison."],
        },
        {
            "kind": "text",
            "key": "decision",
            "title": "Decide whether to replace",
            "level": 2,
            "sources": sources,
            "paragraphs": ["Compare the routes."],
        },
        {
            "kind": "text",
            "title": "Which route is cheaper?",
            "level": 3,
            "sources": sources,
            "paragraphs": ["Use the given costs."],
        },
        {
            "kind": "text",
            "title": "The tie case",
            "level": 3,
            "sources": sources,
            "paragraphs": ["Consider equal costs too."],
        },
    ]
    for step, part in zip(exercise["steps"], ["(a)", "(a)", "(b)"], strict=True):
        step["part"] = part
    answer = exercise["solution"]["answers"][0]
    second_answer = answer | {
        "label": "(b)",
        "blocks": [{"kind": "text", "sources": sources, "paragraphs": ["Keep the cheaper route."]}],
    }
    exercise["solution"]["answers"] = [answer | {"label": "(a)"}, second_answer]
    exercise["solution"]["notes"] = [
        {"kind": "text", "sources": sources, "paragraphs": ["Edge costs stay fixed in both parts."]}
    ]
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    context = course_browser.new_context(
        viewport={"width": width, "height": 900}, color_scheme=theme
    )
    try:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        parts = page.locator(".exercise-part")
        expect(parts).to_have_count(2)
        evidence = Path(os.environ.get("TUM_MCP_GUIDE_QA_PATH", str(exercise_project.parent)))
        evidence.mkdir(parents=True, exist_ok=True)
        page.evaluate("() => document.fonts.ready")
        page.screenshot(path=str(evidence / f"parts-closed-{width}-{theme}.png"))
        expect(parts.nth(0).get_by_role("region", name="Costs", exact=True)).to_be_visible()
        expect(
            parts.nth(0).get_by_role("heading", name="Context for the second question")
        ).to_have_count(0)
        # Each part ends with one Guide | Solution pill and one shared panel.
        for part in parts.all():
            expect(part.locator(".pill-panel .segment")).to_have_text(["Guide", "Solution"])
            assert part.evaluate("(part) => part.lastElementChild.matches('.exercise-part-help')")
        pills = parts.locator(".pill-panel")
        expect(page.locator(".solution-label")).to_have_count(0)
        first, second = pills.nth(0), pills.nth(1)
        first.get_by_role("button", name="Solution", exact=True).click()
        expect(first.locator('[data-field="solution:0"]')).to_be_visible()
        expect(page.locator('[data-field="solution:1"]')).to_have_count(0)
        expect(page.locator('[data-field="solution-note:0"]')).to_be_hidden()
        expect(parts.nth(1).get_by_role("heading", name="The tie case", level=4)).to_be_visible()
        # Choosing Guide swaps the panel in place; the choice survives a reload.
        first.get_by_role("button", name="Guide", exact=True).click()
        expect(first.locator('[data-field="solution:0"]')).to_have_count(0)
        page.reload()
        expect(first).to_have_attribute("data-open", "guide:0")
        expect(second).to_have_attribute("data-open", "")
        page.screenshot(path=str(evidence / f"parts-open-{width}-{theme}.png"))
        expect(
            first.get_by_role("heading", name=exercise["steps"][0]["prompt"], level=3)
        ).to_be_visible()
        first.get_by_role("button", name="Compare", exact=True).click()
        first.locator("button.primary", has_text="Next step").click()
        expect(first.get_by_role("heading", name=REASON_STEP)).to_be_focused()
        first.get_by_role("button", name="Compare", exact=True).click()
        first.locator("button.primary", has_text="Next step").click()
        # The last step of one part opens the next part's guide.
        expect(
            parts.nth(1).get_by_role("heading", name=exercise["steps"][2]["prompt"])
        ).to_be_focused()
        expect(second).to_have_attribute("data-open", re.compile("guide"))
        parts.nth(1).get_by_label(
            exercise["steps"][2]["check"]["options"][0]["text"], exact=True
        ).check()
        parts.nth(1).get_by_role("button", name="Check", exact=True).click()
        saved = page.evaluate(
            """async () => {
                const { default: data } = await import('./data.mjs');
                const { exercisePrefix } = await import('./runtime/exercises/exercise-state.mjs');
                const exercise = data.exercises.sets[0].exercises[0];
                const key = `${exercisePrefix}${exercise.key}:${exercise.revision}`;
                return JSON.parse(localStorage.getItem(key));
            }"""
        )
        assert saved["steps"][exercise["steps"][0]["key"]]["first"]["solutionViewed"] is True
        assert saved["steps"][exercise["steps"][2]["key"]]["first"]["solutionViewed"] is False
        page.locator(".exercise-help").get_by_text("Solution notes", exact=True).click()
        expect(page.locator('[data-field="solution-note:0"]')).to_be_visible()
        # Guide steps and solutions stay out of Contents; the parts' headings lead there.
        if width < 1200:
            page.get_by_role("button", name="Show contents", exact=True).click()
        outline = page.locator(".page-outline")
        expect(outline.get_by_role("link", name="Guide", exact=True)).to_have_count(0)
        expect(outline.get_by_role("link", name="Solution", exact=True)).to_have_count(0)
        if width < 1200:
            page.keyboard.press("Escape")
        # Opening one part's Solution leaves the other part's panel as it was.
        second.get_by_role("button", name="Solution", exact=True).click()
        expect(second.locator('[data-field="solution:1"]')).to_be_visible()
        second.get_by_role("button", name="Solution", exact=True).click()
        expect(second).to_have_attribute("data-open", "")
        second.get_by_role("button", name="Guide", exact=True).click()
        expect(parts.nth(1).get_by_role("button", name="Finish", exact=True)).to_be_enabled()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert errors == []
    finally:
        context.close()


def test_local_preview_opens_only_inventory_files(
    exercise_project: Path, exercise_url: str
) -> None:
    from http.client import HTTPConnection

    from tum_mcp.course.project.store import load_state

    stored = next(item.path for item in load_state(exercise_project).resources if item.path)
    host = exercise_url.removeprefix("http://").rstrip("/")

    def fetch(path: str) -> int:
        connection = HTTPConnection(host, timeout=5)
        try:
            connection.request("GET", "/" + path, headers={"Host": host})
            return connection.getresponse().status
        finally:
            connection.close()

    # A cited course file opens in the local preview; nothing else under materials does.
    assert fetch(stored) == 200
    assert fetch("materials/../.tum-mcp/state.json") == 404
    assert fetch(stored.rsplit("/", 1)[0] + "/unlisted.md") == 404


def test_outline_names_only_categories_that_add_information(
    course_browser: Browser, exercise_project: Path, exercise_url: str
) -> None:
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    first = payload["sets"][0]
    first.update(category="Exercise 1", title="Exercise 1: Shortest paths")
    groups = [first]
    for number, (category, title) in enumerate(
        [("Exercise 2", "Exercise 2: Search"), ("Tutorials", "Sheet 3"), ("Tutorials", "Sheet 4")],
        start=2,
    ):
        group = json.loads(json.dumps(first))
        group.update(key=f"sheet-{number}", category=category, title=title)
        for exercise in group["exercises"]:
            exercise["key"] = f"{exercise['key']}-{number}"
        groups.append(group)
    payload["sets"] = groups
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    context = course_browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises")
        listing = page.locator(".exercise-list")
        # "Exercise 2" only repeats its set's title, so it gets no heading of its own.
        expect(listing.get_by_text("Exercise 2", exact=True)).to_have_count(0)
        expect(listing.get_by_role("heading", name="Tutorials", exact=True)).to_have_count(1)
        # Each sheet heads its own problem rows, as a topic group does on the Study home.
        expect(listing.get_by_role("heading", level=3)).to_have_count(4)
        expect(listing.locator(".topic-row")).to_have_count(4 * len(first["exercises"]))
    finally:
        context.close()


@pytest.mark.parametrize("width", [390, 1440])
def test_study_overview_row_opens_from_the_status_area(
    course_browser: Browser, exercise_url: str, width: int
) -> None:
    # Given a built course overview with a progress label outside the topic text.
    with course_browser.new_context(viewport={"width": width, "height": 900}) as context:
        page = context.new_page()
        page.goto(exercise_url + "#home")
        row = page.locator(".topic-row").first
        link = row.get_by_role("link")
        destination = link.get_attribute("href")
        assert destination is not None
        row.scroll_into_view_if_needed()
        box = row.bounding_box()
        assert box is not None
        x, y = box["x"] + box["width"] - 6, box["y"] + box["height"] / 2
        # When hovering the far edge, the whole link shows feedback and opens the topic.
        page.mouse.move(x, y)
        assert link.evaluate("el => getComputedStyle(el).backgroundColor") != "rgba(0, 0, 0, 0)"
        page.mouse.click(x, y)
        # Then the same destination opens as clicking the title itself.
        expect(page).to_have_url(exercise_url + destination)


@pytest.mark.parametrize("prepared", [False, True])
def test_pending_sheets_remain_discoverable_without_prepared_exercises(
    course_browser: Browser, exercise_url: str, exercise_project: Path, prepared: bool
) -> None:
    # Given synthetic pending sheets, with or without any prepared exercises.
    path = exercise_project / "app/data.mjs"
    payload = json.loads(path.read_text().removeprefix("export default ").removesuffix(";\n"))
    payload["pending"] = [{"set": None, "source": "Sheet still to prepare", "labels": ["P1"]}]
    if not prepared:
        payload["exercises"]["sets"] = []
    path.write_text("export default " + json.dumps(payload) + ";\n")
    with course_browser.new_context() as context:
        page = context.new_page()
        page.goto(exercise_url + "#exercises")
        pending = page.locator(".pending-sheets")
        summary = pending.locator("summary")
        expect(summary).to_be_visible()
        expect(pending.get_by_text("Sheet still to prepare", exact=True)).not_to_be_visible()
        # When the student expands the pending summary with the keyboard.
        summary.focus()
        summary.press("Space")
        # Then the source and its unprepared problems are available even for an empty workspace.
        expect(pending.get_by_text("Sheet still to prepare", exact=True)).to_be_visible()
        expect(pending.get_by_text("P1", exact=True)).to_be_visible()
        summary.press("Enter")
        expect(pending.get_by_text("Sheet still to prepare", exact=True)).not_to_be_visible()


@pytest.mark.parametrize("has_study", [False, True])
@pytest.mark.parametrize("core_gap", [False, True])
def test_study_overview_shows_only_core_preparation_gaps(
    course_browser: Browser,
    exercise_url: str,
    exercise_project: Path,
    has_study: bool,
    core_gap: bool,
) -> None:
    # Legacy payloads may still include authoring-only preparation fields.
    path = exercise_project / "app/data.mjs"
    payload = json.loads(path.read_text().removeprefix("export default ").removesuffix(";\n"))
    payload["studyPreparation"] = {
        "pending": [
            {
                "source": "partial-source",
                "title": "Partially covered lecture",
                "outcomes": [
                    {
                        "key": "compare",
                        "text": "Compare <img src=x onerror=alert(1)> algorithms",
                        "status": "pending",
                        "locator": "Slide 3",
                    }
                ],
            }
        ],
        "unrecorded": [{"source": "unknown-source", "title": "Unreviewed lecture"}],
        "enrichmentPending": [{"source": "optional-source", "title": "Optional backlog"}],
    }
    if not core_gap:
        payload["studyPreparation"]["pending"] = []
    if not has_study:
        payload["units"] = []
        payload["workspaces"] = ["exercises"]
    path.write_text("export default " + json.dumps(payload) + ";\n")
    with course_browser.new_context() as context:
        page = context.new_page()
        page.goto(exercise_url + "#home")
        preparation = page.locator(".study-preparation")
        known = preparation.locator("details").filter(has_text="Not prepared yet")
        expect(preparation.locator("details")).to_have_count(1 if core_gap else 0)
        expect(page.get_by_text("Coverage not recorded", exact=True)).to_have_count(0)
        expect(page.get_by_text("Explore not prepared", exact=True)).to_have_count(0)
        expect(page.get_by_text("Unreviewed lecture", exact=True)).to_have_count(0)
        expect(page.get_by_text("Optional backlog", exact=True)).to_have_count(0)
        if core_gap:
            expect(known.locator("summary")).to_be_visible()
            known.locator("summary").click()
            expect(known).to_contain_text("Compare <img src=x onerror=alert(1)> algorithms")
            expect(known.locator("img")).to_have_count(0)
        else:
            expect(preparation).not_to_be_visible()
        expect(page.get_by_role("heading", name="Study", exact=True)).to_have_count(
            0 if has_study else 1
        )


def test_distilled_code_practice_writes_code_and_checks_literal_code(
    course_browser: Browser, exercise_url: str, exercise_project: Path
) -> None:
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    original = payload["sets"][0]["exercises"][0]
    source = original["sources"][0]["key"]
    starter = "List<Integer> sorted(List<Integer> items) {\n    // your code\n}"
    model = (
        "List<Integer> sorted(List<Integer> items) {\n"
        "    List<Integer> copy = new ArrayList<>(items);\n"
        "    copy.sort(null);\n    return copy;\n}"
    )
    payload["sets"][0]["exercises"].append(
        {
            "key": "copy-drill",
            "label": "Drill",
            "title": "Sort a copy",
            "kind": "distilled",
            "distilled_from": [original["key"]],
            "sources": original["sources"],
            "statement": [
                {
                    "kind": "code",
                    "title": "Starting point",
                    "sources": [source],
                    "language": "java",
                    "code": "List<Integer> sorted(List<Integer> items) {\n  // sort a copy\n}",
                    "explanation": "The caller keeps its list unchanged.",
                    "line_numbers": True,
                }
            ],
            "objectives": ["Sort without changing the input."],
            "steps": [
                {
                    "key": "write",
                    "purpose": "Write the method",
                    "prompt": "Write sorted().",
                    "explanation": "Copy, sort the copy, return it.",
                    "check": {
                        "kind": "self_check",
                        "format": "code",
                        "language": "java",
                        "starter_code": starter,
                        "model_answer": model,
                        "rubric": ["Sorts a copy", "Leaves the caller's list unchanged"],
                    },
                },
                {
                    "key": "finish",
                    "purpose": "Return it",
                    "prompt": "Write the final statement.",
                    "explanation": "Return the sorted copy.",
                    "check": {
                        "kind": "text",
                        "format": "code",
                        "language": "java",
                        "answer": "return copy;",
                        "feedback": "Return the copy, not the input.",
                    },
                },
            ],
            "solution": original["solution"],
        }
    )
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    context = course_browser.new_context()
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(exercise_url + "#exercises/sheet-1/copy-drill")
        expect(page.locator(".practice-for")).to_contain_text(original["title"])
        expect(page.locator(".code-region .code-line")).to_have_count(3)
        page.locator(".reading .segment", has_text="Guide").first.click()
        editor = page.get_by_label("Your code (Java)", exact=True)
        expect(editor).to_have_value(starter)
        editor.evaluate(
            "e => e.setSelectionRange(e.value.indexOf('{') + 1, e.value.indexOf('{') + 1)"
        )
        editor.press("Enter")
        editor.press_sequentially("return copy;")
        assert editor.input_value().startswith(
            "List<Integer> sorted(List<Integer> items) {\n    return copy;"
        )
        editor.press("Tab")
        assert "return copy;    " in editor.input_value()
        editor.press("Escape")
        editor.press("Tab")
        assert page.evaluate("document.activeElement.tagName") != "TEXTAREA"
        page.reload()
        expect(editor).to_have_value(re.compile(r"\{\n    return copy;"))
        page.get_by_role("button", name="Compare", exact=True).click()
        expect(page.locator(".model-code")).to_contain_text("copy.sort(null);")
        page.locator("button.primary", has_text="Next step").click()
        expect(page.get_by_label("java answer", exact=True)).to_have_count(0)
        page.get_by_role("button", name="Compare", exact=True).click()
        expect(page.get_by_text("Return the copy, not the input.", exact=False)).to_be_visible()
        expect(page.locator(".model-code")).to_contain_text("return copy;")
        page.locator(".practice-for a").click()
        expect(page.get_by_role("heading", name=original["title"], exact=True)).to_be_visible()
        assert errors == []
    finally:
        context.close()


@pytest.mark.parametrize("exercise_project", ["responses"], indirect=True)
def test_project_files_open_referenced_lines_and_keep_edits(
    course_browser: Browser, exercise_url: str
) -> None:
    # A coding exercise is an editor workspace; legacy model answers still compare.
    context = course_browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(exercise_url + "#exercises/responses/project-files/read")
        project = page.locator(".ide .project")
        expect(project.locator(".project-tab-item.active")).to_have_text("Counter.java")
        expect(project.locator(".tok-keyword").first).to_be_visible()
        expect(page.locator(".page-citation")).to_have_count(1)
        # With the outline open the page area is medium: the tree starts folded. Opening it
        # where it does not fit beside the task folds the task; opening the task folds it.
        workspace = page.locator(".ide")
        expect(project.locator(".project-tree")).to_be_hidden()
        expect(page.locator(".ide-rail")).to_have_count(0)
        page.locator(".ide-files-toggle").click()
        expect(project.locator(".project-tree")).to_be_visible()
        expect(workspace).to_have_attribute("data-task", "open")
        page.set_viewport_size({"width": 1100, "height": 900})
        expect(project.locator(".project-tree")).to_be_hidden()
        page.locator(".ide-files-toggle").click()
        expect(project.locator(".project-tree")).to_be_visible()
        expect(workspace).to_have_attribute("data-task", "closed")
        page.locator(".ide-task-toggle").click()
        expect(workspace).to_have_attribute("data-task", "open")
        expect(project.locator(".project-tree")).to_be_hidden()
        page.set_viewport_size({"width": 1280, "height": 900})
        reference = page.locator(".ide-task .code-ref")
        expect(reference.locator(".code-ref-path")).to_have_text("src/Main.java")
        expect(reference.locator(".code-line")).to_have_count(0)
        reference.get_by_role("button", name="Open in files").click()
        expect(project.locator(".project-tab-item.active")).to_have_text("Main.java")
        expect(project.locator(".code-line.marked")).to_have_count(3)
        assert page.evaluate("document.querySelector('.ide-task').scrollTop >= 0")
        page.goto(exercise_url + "#exercises/responses/project-files/write")
        # The writing step opens its own file, so no separate open button appears.
        expect(page.get_by_role("button", name="Open Counter.java")).to_have_count(0)
        editor = page.get_by_label("Edit src/Counter.java", exact=True)
        expect(editor).to_have_value(re.compile(r"// TODO: add one"))
        editor.evaluate(
            "e => e.setSelectionRange(e.value.indexOf('// TODO'), e.value.indexOf('// TODO') + 15)"
        )
        editor.press_sequentially("count++;")
        page.reload()
        expect(editor).to_have_value(re.compile(r"count\+\+;"))
        expect(project.locator(".project-tab.changed")).to_have_count(1)
        page.get_by_role("button", name="Compare", exact=True).click()
        expect(page.locator(".model-code")).to_contain_text("count++;")
        project.get_by_role("button", name="Reset file", exact=True).click()
        expect(editor).to_have_value(re.compile(r"// TODO: add one"))
        assert errors == []
    finally:
        context.close()


SOLVED_COUNTER = (
    "public class Counter {\n    private int count;\n\n    public void increment() {\n"
    "        count++;\n    }\n\n    public int value() {\n        return count;\n    }\n}\n"
)


@pytest.fixture
def solved_project_url(exercise_project: Path) -> Iterator[str]:
    from tum_mcp.course.content.store import read_document, write_document

    document = read_document(exercise_project, "exercises")
    exercise = next(
        item for group in document["sets"] for item in group["exercises"]
        if item["key"] == "project-files"
    )  # fmt: skip
    block = next(item for item in exercise["statement"] if item["kind"] == "files")
    block["origin"] = "rebuilt"
    block["files"][0]["solution"] = SOLVED_COUNTER
    check = next(step for step in exercise["steps"] if step["key"] == "write")["check"]
    del check["model_answer"]
    check["solution_code"] = [
        {"path": "src/Counter.java", "lines": "4-6",
         "walkthrough": [{"lines": "5", "note": "The field grows by one."},
                         {"lines": "6", "note": "The method returns nothing."}]}
    ]  # fmt: skip
    exercise["solution"] = {"answers": [{"code": [{"path": "src/Counter.java", "lines": "4-6"}]}]}
    exercise["statement"].insert(
        exercise["statement"].index(block) + 1,
        {"kind": "uml", "diagram": "class", "sources": block["sources"],
         "description": "The counter and its user.",
         "classes": [{"key": "main", "name": "Main"},
                     {"key": "counter", "name": "Counter",
                      "operations": [{"text": "+ add(): void"}]}],
         "relations": [{"kind": "dependency", "start": "main", "end": "counter"}]},
    )  # fmt: skip
    next(group for group in document["sets"] if exercise in group["exercises"])["due_at"] = (
        "2099-01-05T09:00:00+01:00"
    )
    write_document(exercise_project, "exercises", document)
    build(exercise_project, publish=False)
    with PreviewServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(exercise_project / "app"))
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/#exercises/responses/project-files/write"
        finally:
            server.shutdown()
            thread.join(timeout=3)


@pytest.mark.parametrize("exercise_project", ["responses"], indirect=True)
def test_solved_files_compare_and_the_workspace_layout_is_remembered(
    course_browser: Browser, solved_project_url: str
) -> None:
    context = course_browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(solved_project_url)
        page.get_by_role("button", name="Collapse course outline").click()
        workspace = page.locator(".ide")
        expect(workspace).to_have_attribute("data-size", "wide")
        expect(workspace.locator(".ide-origin")).to_have_text("Built from the problem statement")
        # A diagram in the task panel keeps its drawn size; only the bar's icons are small.
        expect(page.locator(".ide-task svg.uml")).to_be_visible()
        assert page.locator(".ide-task svg.uml").bounding_box()["height"] > 60
        # An upcoming deadline sits in the label row, beside the page's one citation.
        expect(page.locator(".ide-task .unit-header .due")).to_contain_text("Due")
        expect(page.locator(".ide-task .page-eyebrow .page-citation")).to_have_count(1)
        # No visible heading row is left holding only a citation under the title.
        assert page.evaluate(
            "[...document.querySelectorAll('.ide-task .section-heading')]"
            ".filter(row => row.offsetHeight)"
            ".every(row => [...row.children].some(child => !child.matches('.source-note')))"
        )
        page.get_by_role("button", name="Compare", exact=True).click()
        solved = page.locator(".ide-task .solved-code")
        expect(solved.locator(".code-line")).to_have_count(3)
        expect(solved.locator(".code-notes")).to_contain_text("The field grows by one.")
        # A note is a choice: it highlights its lines in the listing, and again clears them.
        note = solved.get_by_role("button", name=re.compile("The field grows by one"))
        note.click()
        expect(note).to_have_attribute("aria-pressed", "true")
        expect(solved.locator(".code-line.marked")).to_have_count(1)
        note.click()
        expect(solved.locator(".code-line.marked")).to_have_count(0)
        solved.get_by_role("button", name="Open solved file").click()
        version = workspace.locator(".project-views")
        expect(version.get_by_role("button", name="Solution")).to_have_attribute(
            "aria-pressed", "true"
        )
        pane = workspace.locator(".project-pane")
        expect(pane.locator(".code-gutter-row.changed")).to_have_count(1)
        expect(workspace.locator(".project-meta")).to_have_text("Java · read only")
        # The solved lines open with the note inside them, as a guide's note does.
        card = pane.locator(".code-note-card")
        expect(card).to_contain_text("The field grows by one.")
        expect(pane.locator(".code-editor-view .code-line.marked")).to_have_count(1)
        # The gutter keeps a gap for the card, so line numbers stay level with their lines.
        assert page.evaluate(
            "(() => { const row = document.querySelector('.code-gutter-row[data-line=\"6\"]');"
            " const line = document.querySelector('.code-editor-view .code-line[data-line=\"6\"]');"
            " return Math.abs(row.getBoundingClientRect().top"
            " - line.getBoundingClientRect().top) < 1; })()"
        )
        # The arrows walk the notes and keep focus as the card moves; at the last note the
        # other arrow takes it, and the keys keep working.
        card.get_by_role("button", name="Next note").press("Enter")
        expect(card).to_contain_text("The method returns nothing.")
        expect(card.get_by_role("button", name="Previous note")).to_be_focused()
        page.keyboard.press("ArrowUp")
        expect(card).to_contain_text("The field grows by one.")
        page.keyboard.press("Escape")
        expect(card).to_have_count(0)
        expect(pane.get_by_role("button", name="Explain line 5")).to_be_focused()
        explained = pane.locator(".code-editor-view .code-line[data-line='5']")
        # Hovering a closed section tints it, showing what a click opens.
        explained.hover()
        assert explained.evaluate("line => getComputedStyle(line).backgroundColor") not in (
            "rgba(0, 0, 0, 0)",
            "transparent",
        )
        # Choosing a section by its code opens its note with focus on it; again, closes it.
        explained.click()
        page.keyboard.press("ArrowDown")
        expect(card).to_contain_text("The method returns nothing.")
        pane.locator(".code-editor-view .code-line[data-line='6']").click()
        expect(card).to_have_count(0)
        explained.click()
        # The step link shows its step even when the address already names it, and opens a
        # folded task to show it.
        page.locator(".ide-task-toggle").click()
        expect(workspace).to_have_attribute("data-task", "closed")
        card.get_by_role("button", name=re.compile(r"^Step \d")).click()
        expect(workspace).to_have_attribute("data-task", "open")
        expect(page.locator(".ide-task [data-step-prompt]")).to_be_focused()
        # A long file leaves the tab bar its height.
        page.set_viewport_size({"width": 1440, "height": 260})
        assert workspace.locator(".project-bar").bounding_box()["height"] >= 38
        page.set_viewport_size({"width": 1440, "height": 900})
        divider = page.get_by_role("separator", name="Resize task")
        # The task may take more than half, as long as the editor keeps its minimum.
        assert int(divider.get_attribute("aria-valuemax") or 0) > (
            workspace.bounding_box()["width"] / 2
        )
        divider.focus()
        before = int(divider.get_attribute("aria-valuenow") or 0)
        divider.press("ArrowLeft")
        assert int(divider.get_attribute("aria-valuenow") or 0) == before + 16
        page.locator(".ide-task-toggle").click()
        expect(workspace).to_have_attribute("data-task", "closed")
        expect(page.locator(".ide-task-toggle")).to_contain_text("2/2")
        page.reload()
        expect(workspace).to_have_attribute("data-task", "closed")
        page.locator(".ide-task-toggle").click()
        expect(divider).to_have_attribute("aria-valuenow", str(before + 16))
        # Dragged well below its minimum, the task folds and reopens at its earlier width.
        box = divider.bounding_box()
        right = workspace.bounding_box()["x"] + workspace.bounding_box()["width"]
        page.mouse.move(box["x"] + 2, box["y"] + 100)
        page.mouse.down()
        page.mouse.move(right - 120, box["y"] + 100, steps=5)
        page.mouse.up()
        expect(workspace).to_have_attribute("data-task", "closed")
        page.locator(".ide-task-toggle").click()
        expect(divider).to_have_attribute("aria-valuenow", str(before + 16))
        # A task widened by keyboard takes the tree's room; narrowed again, it gives it back.
        expect(workspace).to_have_attribute("data-files", "open")
        divider.focus()
        for _ in range(40):
            divider.press("ArrowLeft")
        expect(workspace).to_have_attribute("data-files", "closed")
        for _ in range(40):
            divider.press("ArrowRight")
        expect(workspace).to_have_attribute("data-files", "open")
        phone = context.new_page()
        phone.on("pageerror", lambda error: errors.append(str(error)))
        phone.set_viewport_size({"width": 390, "height": 844})
        phone.goto(solved_project_url)
        narrow = phone.locator(".ide")
        expect(narrow).to_have_attribute("data-size", "narrow")
        phone.get_by_role("tab", name="Task").click()
        phone.locator(".ide-task .code-ref").get_by_role("button", name="Open in files").click()
        expect(narrow).to_have_attribute("data-view", "code")
        expect(phone.get_by_label("Edit src/Counter.java", exact=True)).to_be_visible()
        assert phone.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert errors == []
    finally:
        context.close()


def test_demo_walkthrough_and_state_diagram(course_browser: Browser, tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from tum_mcp.cli import app

    root = tmp_path / "demo"
    result = CliRunner().invoke(app, ["study", "demo", str(root)])
    assert result.exit_code == 0, result.output
    with PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(root / "app"))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        context = course_browser.new_context()
        try:
            page = context.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}/#components/content")
            walk = page.locator(".code-walkthrough")
            expect(walk.locator(".code-walk-note")).to_contain_text("takes one input")
            expect(walk.locator(".code-line.marked")).to_have_count(1)
            walk.get_by_role("button", name="Next stop").click()
            expect(walk.locator(".code-walk-note")).to_contain_text("twice")
            walk.get_by_role("button", name="Next stop").click()
            expect(walk.locator(".code-walk-note")).to_contain_text("takes one input")
            walk.get_by_role("button", name="Previous stop").click()
            expect(walk.locator(".code-walk-note")).to_contain_text("twice")
            state = page.locator('.uml-region[aria-label="UML state diagram"]')
            expect(state.locator(".uml-state")).to_have_count(5)
            expect(state.locator(".uml-transition")).to_have_count(6)
            # A plot's values stay folded under it until the reader asks for them.
            graph = page.locator(
                ".read-section", has=page.get_by_role("heading", name="Line graph")
            )
            values = graph.get_by_role("region", name="Graph data")
            expect(values).to_be_hidden()
            toggle = graph.get_by_role("button", name="Data")
            toggle.click()
            expect(toggle).to_have_attribute("aria-expanded", "true")
            expect(values.locator("thead th")).to_have_text(["Time", "Value"])
            expect(values.locator("tbody tr")).to_have_count(3)
            expect(page.locator(".project")).to_have_count(1)
            tree = page.locator(".tree")
            expect(tree.locator(".tree-row")).to_have_count(5)
            expect(tree.locator(".tree-note")).to_have_count(3)
            assert errors == []
        finally:
            context.close()
            server.shutdown()
            thread.join(timeout=3)


@pytest.mark.parametrize("exercise_project", ["responses"], indirect=True)
def test_steps_never_leave_empty_space_to_scroll_into(
    course_browser: Browser, exercise_url: str
) -> None:
    context = course_browser.new_context(viewport={"width": 1280, "height": 745})
    try:
        page = context.new_page()
        page.goto(exercise_url + "#exercises/responses/response-controls/choice")
        page.get_by_role("button", name="Check").wait_for()
        # Hidden labels far down the reading pane must not make the whole page scroll.
        assert page.evaluate("document.scrollingElement.scrollHeight <= innerHeight")
        page.goto(exercise_url + "#exercises/responses/response-controls/number")
        workspace, padding = page.locator(".exercise-workspace"), "0px"
        # Arrow on until a shorter step needs padding to hold the arrows in place.
        for _ in range(9):
            page.get_by_role("button", name="Next step", exact=True).click()
            padding = workspace.evaluate("e => e.style.paddingBottom")
            if padding not in ("", "0px"):
                break
        assert padding not in ("", "0px")
        # That padding goes once the student scrolls back up.
        page.locator("main").evaluate("m => m.scrollTo({ top: 0, behavior: 'instant' })")
        expect(workspace).to_have_css("padding-bottom", "0px")
    finally:
        context.close()


def test_a_one_step_guide_shows_no_step_counter_or_arrows(
    course_browser: Browser, exercise_url: str
) -> None:
    # U4b: a part guided by one step still read "Step 1 of 1" between two dead arrows.
    with course_browser.new_page(viewport={"width": 1440, "height": 900}) as page:
        page.goto(exercise_url + "#exercises/sheet-1/sample-minimum-proof/first-unsettled")
        expect(
            page.get_by_role("heading", name=re.compile("^Suppose a cheaper path"))
        ).to_be_visible()
        expect(page.locator(".step-count")).to_be_hidden()
        expect(page.get_by_role("button", name="Next step", exact=True)).to_be_hidden()
        expect(page.get_by_role("button", name="Previous step", exact=True)).to_be_hidden()


def test_recall_chips_name_the_linked_block_or_its_explanation(
    course_browser: Browser, exercise_project: Path, exercise_url: str
) -> None:
    # U4c: an untitled linked block took its chip label from the section around it, and chips
    # were deduplicated by label, so RtS PTP examples linking two untitled blocks of one
    # section (the message diagram and the correction formula) lost one of them.
    content_path = content_file(exercise_project, "study")
    content = json.loads(content_path.read_bytes())
    weighted = next(unit for unit in content["units"] if unit["key"] == "weighted")
    at = next(
        i for i, block in enumerate(weighted["blocks"]) if block.get("key") == "tentative-distance"
    )
    weighted["blocks"][at + 1 : at + 1] = [
        {
            "kind": "callout",
            "key": "estimate-note",
            "tone": "note",
            "sources": ["weighted"],
            "text": "An estimate only ever decreases.",
        },
        {
            "kind": "text",
            "key": "estimate-rule",
            "sources": ["weighted"],
            "paragraphs": ["The estimate is final once its vertex is settled."],
            "points": [],
        },
    ]
    content_path.write_text(json.dumps(content))
    path = content_file(exercise_project, "exercises")
    payload = json.loads(path.read_bytes())
    payload["sets"][0]["exercises"][0]["prerequisites"] = [
        {"unit": "weighted", "block": "tentative-distance", "explanation": "What d(v) holds."},
        {"unit": "weighted", "block": "estimate-note", "explanation": "How d(v) changes."},
        {"unit": "weighted", "block": "estimate-rule", "explanation": "When d(v) is final."},
    ]
    path.write_text(json.dumps(payload))
    build(exercise_project, publish=False)
    with course_browser.new_page(viewport={"width": 1440, "height": 900}) as page:
        page.goto(exercise_url + "#exercises/sheet-1/sample-relaxation")
        expect(page.locator(".recall-row .recall-chip")).to_have_text(
            ["Tentative distance", "How d(v) changes.", "When d(v) is final."]
        )
        # A chip labelled by its explanation still leads to its own passage.
        page.locator(".recall-chip", has_text="When d(v) is final.").click()
        page.get_by_role("button", name="Open lesson", exact=True).click()
        expect(page.get_by_role("dialog")).to_contain_text("final once its vertex is settled")
