"""KaTeX math, derivation walkthroughs and visual backgrounds in the bundled example."""

import json
import os
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from threading import Thread

import pytest
from playwright.sync_api import Browser, expect
from playwright.sync_api import TimeoutError as BrowserTimeout
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app.preview import Handler, PreviewServer
from tum_mcp.course.app.visuals import _open
from tum_mcp.course.content.latex import compile_latex

pytestmark = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1", reason="Explicit owned browser QA."
)

# The nearest ancestor that paints a background, which a drawing should blend into.
CARD = """element => {
  const paint = node => getComputedStyle(node).backgroundColor;
  let node = element.parentElement;
  while (node && paint(node) === 'rgba(0, 0, 0, 0)') node = node.parentElement;
  return [paint(element), paint(node || document.body)];
}"""


@pytest.fixture
def example_url(tmp_path: Path) -> Iterator[str]:
    root = tmp_path / "example"
    result = CliRunner().invoke(app, ["study", "demo", str(root)])
    assert result.exit_code == 0, result.output
    # The real preview server, so its Content-Security-Policy applies to KaTeX.
    with PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(root / "app"))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join(timeout=3)


@pytest.mark.parametrize("width,theme", [(390, "light"), (1280, "dark")])
def test_math_derivations_and_drawings_render_like_their_page(
    course_browser: Browser, example_url: str, width: int, theme: str
) -> None:
    context = course_browser.new_context(
        viewport={"width": width, "height": 900}, color_scheme=theme
    )
    errors: list[str] = []
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda message: errors.append(message.text) if "Content Security" in message.text else None,
    )
    try:
        page.goto(example_url + "#study/components/content")
        # Inline and block math are typeset by KaTeX under the CSP, not left as source.
        expect(page.locator(".inline-math .katex").first).to_be_visible()
        assert page.locator(".tex-equation .katex").count() >= 1
        assert "\\(" not in page.locator("main").inner_text()
        # A derivation aligns each line on its relation and states its reason.
        derivation = page.locator(".derivation:not(.walkthrough)").first
        assert derivation.locator(".derivation-relation .katex").count() >= 3
        assert derivation.locator(".derivation-reason").count() >= 3
        # A walkthrough reveals one line at a time, keeps earlier ones and can show all.
        walk = page.locator(".derivation.walkthrough")
        lines = walk.locator(".derivation-line")
        expect(lines.nth(1)).to_be_hidden()
        walk.get_by_role("button", name="Next step").click()
        expect(lines.nth(1)).to_be_visible()
        expect(lines.nth(0)).to_be_visible()
        expect(walk.locator("[aria-live]")).to_contain_text("Step 2 of 4")
        walk.get_by_role("button", name="All steps").click()
        expect(lines.nth(3)).to_be_visible()
        # Diagrams and UML sit on the background of the card that holds them.
        for region in page.locator(".graph-region, .uml-region").all():
            own, card = region.evaluate(CARD)
            assert own == card, (own, card)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert errors == []
    finally:
        context.close()


def test_formulas_wrap_at_authored_and_typeset_breaks(
    course_browser: Browser, example_url: str
) -> None:
    page = course_browser.new_page(viewport={"width": 390, "height": 900})
    page.goto(example_url + "#study/components/content")
    expect(page.locator(".tex-equation .katex").first).to_be_visible()
    cases = json.loads((Path(__file__).parents[1] / "fixtures/latex_scan.json").read_text())
    result = page.evaluate(
        r"""async cases => {
          const { inlineExpression, texElement, formulaParts, splitRelation } =
            await import('./runtime/reading/mathml.mjs');
          const box = document.createElement('div');
          box.style.width = '140px'; box.style.fontSize = '24px';
          const long = String.raw`x_1+x_2+x_3+x_4=1,\qquad y_1+y_2=2`;
          box.append(texElement(long, { display: true }));
          document.querySelector('main').append(box);
          const pieces = [...box.querySelectorAll('.tex-part')];
          const feedback = document.createElement('p');
          feedback.className = 'feedback'; feedback.style.width = '180px';
          const matrix = String.raw`\begin{pmatrix}1&1\\0&0\end{pmatrix}`;
          const inline = inlineExpression(`R^2=${matrix}${matrix}=${matrix}=R`);
          feedback.append('Multiplying gives ', inline, '.');
          box.after(feedback);
          await document.fonts.ready;
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          return {
            scan: cases.map(c => ({
              parts: formulaParts(c.latex).map(part => part.latex),
              split: splitRelation(c.latex),
            })),
            wraps: pieces.every(piece => piece.getClientRects().length > 1),
            displayOverflow: Math.max(...pieces.map(piece => piece.getBoundingClientRect().right))
              - box.getBoundingClientRect().right,
            inlineOverflow: feedback.scrollWidth - feedback.clientWidth,
            inlineRects: inline.querySelector('.tex-part').getClientRects().length,
            inlineBoxOverflow: inline.scrollWidth - inline.clientWidth,
            inlineOverflowX: getComputedStyle(inline).overflowX,
            inlineOverflowY: getComputedStyle(inline).overflowY,
          };
        }""",
        cases,
    )
    page.close()
    # The app cuts and aligns formulas where the build's scanner does (test_study_math).
    assert result["scan"] == [{"parts": c["parts"], "split": c["split"]} for c in cases]
    assert result["wraps"]
    assert result["displayOverflow"] <= 1
    assert result["inlineOverflow"] <= 1
    assert result["inlineRects"] > 1
    assert result["inlineBoxOverflow"] <= 1
    assert result["inlineOverflowX"] == result["inlineOverflowY"] == "visible"


# Formula blocks holding several relations set apart by \quad or \qquad, as RtS and QC wrote them:
# the LaTeX, its number of relations and how many of them are too wide to stay on one line.
RELATIONS = [
    (
        r"D_i = d_i - a_i, \qquad R_i = f_i - a_i, \qquad L_i = f_i - d_i, \qquad"
        r" E_i = \max(0, L_i), \qquad X_i = d_i - a_i - C_i",
        5,
        0,
    ),
    (
        r"\bar{t}_r = \frac{1}{n} \sum_{i=1}^{n} (f_i - a_i), \quad t_c = \max_i f_i - \min_i a_i,"
        r" \quad t_w = \sum_{i=1}^{n} w_i f_i, \quad L_{\max} = \max_i (f_i - d_i), \quad"
        r" N_{\mathrm{late}} = \sum_{i=1}^{n} \mathrm{miss}(f_i)",
        5,
        0,
    ),
    (r"f_i = \sum_{k=1}^{i} C_k \le d_i \quad \text{for all } i = 1, \dots, n", 2, 0),
    (
        r"a_j^* = \max\left(a_j, \; a_i^* + C_i\right), \qquad d_i^* = \min\left(d_i, \;"
        r" d_j^* - C_j\right) \qquad \text{for } T_i \to T_j",
        3,
        0,
    ),
    (
        r"\Delta T = T_1 - T'_1, \qquad T_{\mathrm{transit}} = \frac{T'_2 - T_2 - T_1 + T'_1}{2},"
        r" \qquad T_{\mathrm{slave}}^{\mathrm{new}} = T_{\mathrm{slave}} + (\Delta T"
        r" + T_{\mathrm{transit}})",
        3,
        0,
    ),
    (r"M_0=\lvert1\rangle\langle0\rvert,\qquad M_1=\lvert0\rangle\langle1\rvert", 2, 0),
    # Wider than the column even at the smallest math size: it breaks inside rather than
    # pushing the page sideways.
    ("R = " + " + ".join(f"a_{{{i}}}" for i in range(1, 41)) + r" \quad \text{for all } i", 2, 1),
]


@pytest.mark.parametrize("width", [1280, 390])
def test_a_formula_of_several_relations_wraps_only_between_them(
    course_browser: Browser, example_url: str, width: int
) -> None:
    # U3: "N_late =" ended one line and its sum began the next, on desktop and at 390 px.
    with course_browser.new_page(viewport={"width": width, "height": 900}) as page:
        page.goto(example_url + "#study/components/content")
        expect(page.locator(".tex-equation .katex").first).to_be_visible()
        result = page.evaluate(
            """async formulas => {
              const { renderFormula } = await import('./runtime/reading/formulas.mjs');
              const column = document.querySelector('.reading-material');
              const boxes = formulas.map(latex => renderFormula({ latex, plain: 'Relations.',
                  symbols: [{ symbol: 'x', meaning: 'a value' }] }));
              column.prepend(...boxes);
              await document.fonts.ready;
              for (let i = 0; i < 4; i++) await new Promise(done => requestAnimationFrame(done));
              return boxes.map(box => {
                const equation = box.querySelector('.tex-equation');
                const right = equation.getBoundingClientRect().right;
                const parts = [...equation.querySelectorAll('.tex-part')];
                return { parts: parts.length,
                  // A relation of several pieces has a box per piece; it is broken when one
                  // starts below the first line.
                  broken: parts.filter(part => {
                    const [first, ...rest] = part.getClientRects();
                    return rest.some(box => box.top >= first.bottom - 1);
                  }).length,
                  overflow: Math.max(...parts.map(part => part.getBoundingClientRect().right))
                    - right };
              }).concat([{ page: document.documentElement.scrollWidth - innerWidth }]);
            }""",
            [latex for latex, _, _ in RELATIONS],
        )
    *formulas, page_overflow = result
    for (latex, relations, broken), measured in zip(RELATIONS, formulas, strict=True):
        assert measured["parts"] == relations, (latex, measured)
        assert measured["broken"] == broken, (latex, measured)
        assert measured["overflow"] <= 1, (latex, measured)
    assert page_overflow["page"] <= 0


# The text 0.29.1 read from each formula for comments, recorded from that release: a comma
# cut, a comma inside a relation, a relation a ket hides from the cuts and a connective cut.
# A saved comment quotes this text, so grouping relations for layout must read the same.
RELEASED_FORMULA_TEXT = [
    (r"x, y \quad z", "x, y z"),
    (
        r"g(n) = g(n-1) + 1 \quad \text{with } g(0) = 0, g(1) = 1",
        "g(n)=g(n\u22121)+1 with g(0)=0, g(1)=1",
    ),
    (
        r"M_0=\lvert1\rangle\langle0\rvert,\qquad M_1=\lvert0\rangle\langle1\rvert",
        "M0\u200b=\u22231\u27e9\u27e80\u2223,M1\u200b=\u22230\u27e9\u27e81\u2223",
    ),
    (
        r"R_1: A \Leftrightarrow (B \lor C), \quad R_2: \neg A",
        "R1\u200b:A \u21d4(B\u2228C), R2\u200b:\u00acA",
    ),
    # A \quad that only the relations cut, inside brackets, a set, a ket or a floor: a ~ or \
    # space after it reads as a space, and a part with an infix \over or a cut KaTeX rejects
    # reads whole.
    (r"f(a,\quad~b)", "f(a, b)"),
    (r"S = \{x \mid x > 0,\quad~x \in \mathbb{Z}\}", "S={x\u2223x>0, x\u2208Z}"),
    (
        r"M_0=\lvert1\rangle\langle0\rvert,\qquad\ M_1=\lvert0\rangle\langle1\rvert",
        "M0\u200b=\u22231\u27e9\u27e80\u2223, M1\u200b=\u22230\u27e9\u27e81\u2223",
    ),
    (r"\lfloor x \quad~ y \rfloor", "\u230ax y\u230b"),
    (r"[a, b \quad\ c]", "[a,b c]"),
    (r"f(a\ \quad b), c", "f(a b), c"),
    (r"\sqrt[n \quad m]{x}, \quad y", "nmx\u200b, y"),
    (r"x = (a \over b \quad c)", "bc)x=(a\u200b"),
]


def test_a_formula_of_several_relations_reads_as_the_released_app_read_it(
    course_browser: Browser, example_url: str
) -> None:
    # Release gate: "x, y \quad z" read "x,y z" once its relations were grouped, so a comment
    # 0.29.1 saved on it was reported gone and deleted.
    with course_browser.new_page(viewport={"width": 1280, "height": 900}) as page:
        page.goto(example_url + "#study/components/content")
        expect(page.locator(".tex-equation .katex").first).to_be_visible()
        located = page.evaluate(
            """async cases => {
              const { texElement } = await import('./runtime/reading/mathml.mjs');
              const { annotateExam, locatePassage } =
                await import('./runtime/comments/anchors.mjs');
              const root = document.createElement('div'); document.body.append(root);
              return cases.map(([latex, quote], index) => {
                const item = `question:q${index}`;
                const material = annotateExam(
                  document.createElement('div'), item, 'r', 'statement');
                material.append(texElement(latex, { display: true })); root.append(material);
                const found = locatePassage(root, null, { view: 'exam', item_key: item,
                  field: 'statement', quote, prefix: '', suffix: '' });
                return found?.range ? 'found' : found?.gone ? 'gone' : 'unplaced';
              });
            }""",
            RELEASED_FORMULA_TEXT,
        )
    assert located == ["found"] * len(RELEASED_FORMULA_TEXT)


@pytest.mark.parametrize("native", [False, True])
def test_unbreakable_formula_keeps_a_readable_size(
    course_browser: Browser, example_url: str, native: bool
) -> None:
    with course_browser.new_page(viewport={"width": 320, "height": 900}) as page:
        if native:
            _ = page.route("**/katex.min.js", lambda route: route.abort())
        _ = page.goto(example_url + "#study/components/content")
        expect(page.locator(".reading")).to_be_visible()
        latex = r"\mathrm{" + "unbreakable" * 12 + "}"
        sizes = page.evaluate(
            """async ({ latex, mathml }) => {
              const { inlineExpression } = await import('./runtime/reading/mathml.mjs');
              const { renderFormula } = await import('./runtime/reading/formulas.mjs');
              const inline = inlineExpression(latex, mathml);
              const display = renderFormula({ latex, mathml, plain: 'Long formula', symbols: [] });
              const box = document.createElement('div');
              box.style.width = '240px';
              box.append(inline, display);
              document.body.prepend(box);
              box.scrollIntoView();
              await document.fonts.ready;
              for (let i = 0; i < 4; i++) await new Promise(done => requestAnimationFrame(done));
              return [inline, display].map(formula => {
                const ink = formula.querySelector('.katex-html > .katex-base')
                  || formula.querySelector('math');
                return parseFloat(getComputedStyle(ink).fontSize);
              });
            }""",
            {"latex": latex, "mathml": compile_latex(latex)},
        )
    assert all(size >= 15.9 for size in sizes), sizes


def test_visual_measurement_rejects_a_course_that_never_started(
    course_browser: Browser, example_url: str
) -> None:
    with course_browser.new_page() as page:
        page.set_default_timeout(1000)
        page.set_default_navigation_timeout(10000)
        _ = page.route("**/runtime/shell/app.mjs", lambda route: route.abort())
        with pytest.raises(BrowserTimeout):
            _open(page, example_url + "#study/components/content")
        expect(page.get_by_role("heading", name="Course unavailable", exact=True)).to_be_visible()


@pytest.mark.parametrize("width", [390, 1280])
def test_derivations_align_on_one_relation_inside_their_section(
    course_browser: Browser, example_url: str, width: int
) -> None:
    # Bra-kets before the relation, and lines too wide for reasons beside them.
    groups = [
        [
            r"\rho=\tfrac13(|0\rangle\langle0|+|1\rangle\langle1|+|-\rangle\langle-|)",
            r"|0\rangle\langle0|+|1\rangle\langle1|=|+\rangle\langle+|+|-\rangle\langle-|",
            r"=\begin{pmatrix}1/2&-1/6\\-1/6&1/2\end{pmatrix}",
        ],
        [
            r"D=2\begin{pmatrix}\cos^2(\theta/2)&\cos(\theta/2)\sin(\theta/2)\\"
            r"\cos(\theta/2)\sin(\theta/2)&\sin^2(\theta/2)\end{pmatrix}-I",
            r"G\begin{pmatrix}\cos\phi\\\sin\phi\end{pmatrix}="
            r"\begin{pmatrix}\cos(\phi+\theta)\\\sin(\phi+\theta)\end{pmatrix}",
        ],
        [
            r"YZ=iX,\qquad ZY=-iX",
            r"ZX=iY,\qquad XZ=-iY",
        ],
        [r"XY=iZ", r"YZ=iX,\qquad ZY=-iX"],
    ]
    page = course_browser.new_page(viewport={"width": width, "height": 900})
    page.goto(example_url + "#study/components/content")
    expect(page.locator(".tex-equation .katex").first).to_be_visible()
    lists = page.evaluate(
        """async groups => {
          const { renderDerivation } = await import('./runtime/reading/derivation.mjs');
          const reason = 'Because the bases agree.';
          const lines = latex => ({ lines: latex.map(l => ({ latex: l, reason })) });
          const box = renderDerivation({ groups: groups.map(lines) }, () => null);
          document.querySelector('main section, main').append(box);
          await document.fonts.ready;
          await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
          const centred = (math, outer) => {
            const cells = [...math.children].map(cell => cell.getBoundingClientRect())
              .filter(cell => cell.width > 0);
            const left = Math.min(...cells.map(cell => cell.left)) - outer.left;
            return Math.abs(left - (outer.right - Math.max(...cells.map(cell => cell.right))));
          };
          return [...box.querySelectorAll('.derivation-lines')].map(list => ({
            beside: list.classList.contains('beside'),
            offcentre: [...list.querySelectorAll('.derivation-math')]
              .map(math => centred(math, list.getBoundingClientRect())),
            overflow: list.scrollWidth - list.clientWidth,
            wholeOverflow: [...list.querySelectorAll('.derivation-whole')]
              .map(cell => cell.scrollWidth - cell.clientWidth),
            relations: [...list.querySelectorAll('.derivation-relation')]
              .map(cell => cell.textContent.trim() !== ''),
            lefts: [...new Set([...list.querySelectorAll('.derivation-relation')]
              .map(cell => Math.round(cell.getBoundingClientRect().left)))],
          }));
        }""",
        groups,
    )
    page.close()
    for found in lists:
        assert found["overflow"] <= 1
        assert all(overflow <= 1 for overflow in found["wholeOverflow"])
        assert all(found["relations"])
        # Beside a reason column the lines align on their relation; under their reasons each
        # line is a centred row.
        if found["beside"]:
            assert len(found["lefts"]) == (1 if found["relations"] else 0)
        else:
            assert max(found["offcentre"]) <= 2


def test_variables_open_their_meaning_by_click_and_keyboard(
    course_browser: Browser, example_url: str
) -> None:
    cases = json.loads((Path(__file__).parents[1] / "fixtures/symbol_marks.json").read_text())
    page = course_browser.new_page(viewport={"width": 390, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(example_url + "#study/components/content")
    expect(page.locator(".tex-equation .katex").first).to_be_visible()
    # The app marks exactly what the build's matcher marks (test_variable_meanings).
    marks = page.evaluate(
        """async cases => {
          const { symbolMarks } = await import('./runtime/reading/mathml.mjs');
          return cases.map(c => symbolMarks(c.latex, c.symbols)
            .map(([s, e, i]) => [c.latex.slice(s, e), i]));
        }""",
        cases,
    )
    assert marks == [case["marks"] for case in cases]
    # A block marks each variable where it first appears; a line still lists what it contains,
    # and K_j^\dagger never borrows the meaning of K_j.
    block = page.evaluate(
        r"""async () => {
          const { renderDerivation } = await import('./runtime/reading/derivation.mjs');
          const symbols = [{ symbol: '\\(K_j\\)', meaning: 'Kraus operator' },
            { symbol: '\\(\\rho\\)', meaning: 'Input state' }];
          const box = renderDerivation({ symbols, groups: [{ lines: [
            { latex: String.raw`\mathcal E(\rho)=\sum_j K_j\rho K_j^\dagger` },
            { latex: String.raw`\sum_j K_j^\dagger K_j=I` }] }] }, () => null);
          document.querySelector('main').append(box);
          const lines = [...box.querySelectorAll('.derivation-line')];
          return {
            marks: [...box.querySelectorAll('[data-v]')].map(mark => mark.dataset.v),
            listed: lines.map(line => line.querySelector('.visually-hidden')?.textContent || ''),
          };
        }"""
    )
    assert sorted(block["marks"]) == ["0", "1"]
    assert "Kraus operator" in block["listed"][1]
    # The preview's policy lets KaTeX size the arrow it draws for a vector.
    arrow = page.evaluate(
        """async () => {
          const { texElement } = await import('./runtime/reading/mathml.mjs');
          const math = texElement('\\\\vec r', { display: true });
          document.querySelector('main').append(math);
          return math.querySelector('svg').getBoundingClientRect().width;
        }"""
    )
    assert arrow > 0
    line = page.locator(".derivation-line.has-meanings").first
    line.scroll_into_view_if_needed()
    expect(page.locator("#" + line.get_attribute("aria-describedby"))).to_contain_text("Hadamard")
    line.locator("[data-v]").first.click()
    expect(page.locator(".symbol-bubble")).to_contain_text("the Hadamard gate")
    page.keyboard.press("Escape")
    line.focus()
    page.keyboard.press("Escape")
    expect(page.locator(".symbol-bubble")).to_have_count(0)
    page.keyboard.press("Enter")
    expect(page.locator(".symbol-bubble")).to_contain_text("the Hadamard gate")
    page.close()
    assert errors == []


def test_a_style_switch_is_never_cut_from_the_rest_of_its_group(
    course_browser: Browser, example_url: str
) -> None:
    # Release gate: cutting "(\scriptstyle a \quad b^2)" after its \quad set b^2 in display
    # style, and "(\rm x \quad y)" set y in italics; a part with a style switch stays whole.
    with course_browser.new_page(viewport={"width": 1280, "height": 900}) as page:
        page.goto(example_url + "#study/components/content")
        expect(page.locator(".tex-equation .katex").first).to_be_visible()
        styled = page.evaluate(
            """async cases => {
              const { texElement } = await import('./runtime/reading/mathml.mjs');
              return cases.map(([latex, glyph]) => {
                const box = document.createElement('div'); document.body.append(box);
                box.append(texElement(latex, { display: true }));
                const whole = document.createElement('div'); document.body.append(whole);
                katex.render(`\\\\displaystyle ${latex}`, whole, { throwOnError: true });
                const font = root => {
                  const node = [...root.querySelectorAll('.katex-html *')]
                    .find(item => item.childElementCount === 0 && item.textContent === glyph);
                  const style = getComputedStyle(node);
                  return `${style.fontStyle} ${style.fontSize} ${style.fontFamily}`;
                };
                return [font(box), font(whole)];
              });
            }""",
            [[r"(\scriptstyle a \quad b^2), c \quad d", "b"], [r"(\rm x \quad y), z \quad w", "y"]],
        )
    for split, whole in styled:
        assert split == whole


def test_a_declared_symbol_holding_a_quad_stays_one_click_target(
    course_browser: Browser, example_url: str
) -> None:
    # Gate review: grouping relations cut the vector [a \quad b] at its \quad, so the symbol
    # declared for it lost the element that opens its meaning on a click.
    with course_browser.new_page() as page:
        page.goto(example_url + "#study/components/content")
        expect(page.locator(".tex-equation .katex").first).to_be_visible()
        marked = page.evaluate(
            """async () => {
              // A derivation marks its declared symbols, as derivation.mjs does.
              const { texElement } = await import('./runtime/reading/mathml.mjs');
              const box = texElement(String.raw`v = [a \\quad b], \\qquad w = c`,
                  { display: true, symbols: [String.raw`[a \\quad b]`] });
              document.querySelector('.reading-material').prepend(box);
              return [...box.querySelectorAll('[data-v]')].map(item => item.textContent);
            }"""
        )
    assert any("a" in text and "b" in text for text in marked), marked
