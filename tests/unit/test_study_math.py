import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from tum_mcp.course.content.latex import (
    MATH_ATTRS,
    MATH_TAGS,
    compile_latex,
    formula_parts,
    safe_mathml,
    split_relation,
)
from tum_mcp.course.content.study import FormulaBlock


@pytest.mark.parametrize(
    "latex,element",
    [
        (r"\sum_{v\in V}\deg(v)=2|E|", "munder"),
        (r"d(v)=d(u)+1", "mi"),
        (r"\frac{-b\pm\sqrt{b^2-4ac}}{2a}", "mfrac"),
        (r"\begin{pmatrix}a&b\\c&d\end{pmatrix}", "mtable"),
        (r"\int_0^1 x^2\,dx=\frac{1}{3}", "msubsup"),
        (r"\binom{n}{k}p^k(1-p)^{n-k}", "mfrac"),
        (r"\begin{bmatrix}1&0\\0&1\end{bmatrix}", "mtable"),
        (r"\lvert\beta_{11}\rangle=\det(U)\,\lvert\psi\rangle", "mo"),
        (r"\gcd(a,b)=\Pr[X=1]+\liminf_{n} a_n", "msub"),
    ],
)
def test_latex_compiles_locally_to_inert_math(latex: str, element: str) -> None:
    markup = compile_latex(latex)
    assert 'display="block"' in markup
    assert safe_mathml(markup) == markup
    assert f"<{element}" in markup


def test_the_app_accepts_the_same_mathml_as_the_build() -> None:
    # The build's \det and \gcd carry movablelimits; an attribute only one side lists makes
    # the app drop a formula the build accepted.
    script = (
        Path(__file__).parents[2] / "src/tum_mcp/bundled/course_app/site/runtime/reading/mathml.mjs"
    ).read_text(encoding="utf-8")
    tags, attributes = re.findall(r"new Set\('([^']*)'\.split", script)[:2]
    assert (set(tags.split()), set(attributes.split())) == (MATH_TAGS, MATH_ATTRS)


@pytest.mark.parametrize(
    "latex",
    [
        r"\frac{a}",
        r"\badcommand{x}",
        r"\frac{a}{b",
        r"\left(x",
        r"\text{<script>alert(1)</script>}",
        r"\href{https://example.invalid}{x}",
        r"\newcommand{\x}{\x}\x",
        "{" * 65 + "x" + "}" * 65,
    ],
)
def test_invalid_or_active_latex_is_rejected_instead_of_silently_rendering(latex: str) -> None:
    with pytest.raises(ValueError):
        compile_latex(latex)


def test_formula_accepts_latex_only() -> None:
    base = {
        "kind": "formula",
        "title": "Expression",
        "sources": ["source"],
        "plain": "x squared",
        "symbols": [{"symbol": "x", "meaning": "Variable"}],
        "conditions": "Real x.",
    }
    assert FormulaBlock.model_validate(base | {"latex": "x^2"}).latex == "x^2"
    for expression in ({}, {"latex": "x^2", "mathml": compile_latex("x^2")}):
        with pytest.raises(ValidationError):
            FormulaBlock.model_validate(base | expression)


def test_delimiter_bars_keep_text_size_and_only_left_right_bars_stretch() -> None:
    # \lvert and | stay text-size delimiters without operator space; \mid keeps its space.
    ket = compile_latex(r"\tfrac{1}{2}\bigl(\lvert 0\rangle\bigr)")
    assert '<mo stretchy="false" lspace="0" rspace="0">&#x0007C;</mo>' in ket
    assert '<mo stretchy="false">&#x02223;</mo>' in compile_latex(r"P(A \mid B)")
    assert 'stretchy="true"' in compile_latex(r"\left| \frac{1}{2} \right|")
    # Bare bars, the inline slash and a ket's sign label take no operator space either.
    pair = compile_latex(r"(|00\rangle + |11\rangle)/\sqrt{2}")
    assert pair.count('lspace="0" rspace="0">&#x0007C;') == 2
    assert '<mo lspace="0" rspace="0">&#x0002F;</mo>' in pair
    assert "<mi>&#x0002B;</mi><mi>&#x027E9;</mi>" in compile_latex(r"|+\rangle")
    assert "<mo>&#x0002B;</mo>" in pair


SCAN = json.loads((Path(__file__).parents[1] / "fixtures/latex_scan.json").read_text())


@pytest.mark.parametrize("case", SCAN, ids=[case["latex"][:30] for case in SCAN])
def test_formula_scanner_matches_the_app(case: dict[str, object]) -> None:
    # The app reads the same table (test_course_app_math_browser); a bra \langle 0| must not
    # hide the relation after it, as it did in derivation alignment.
    assert formula_parts(case["latex"]) == case["parts"]
    assert list(split_relation(case["latex"])) == case["split"]


def test_build_typesets_declared_variables_and_the_summation_index_in_formula_prose() -> None:
    from tum_mcp.course.app.build import _inline_math
    from tum_mcp.course.content.study import compile_formulas

    raw = {
        "kind": "formula",
        "latex": r"N_{IDS}=\sum_{i=1}^{d}(d-i+1)b^i",
        "symbols": [{"symbol": "b"}, {"symbol": "d"}],
        "plain": "Level i is generated when the limit is at least i, that is d - i + 1 times.",
        "conditions": r"Use `b`, {{level d}} and \(d\). A tree of depth d.",
    }
    built = compile_formulas(raw)
    assert (
        built["plain"] == r"Level \(i\) is generated when the limit is at least \(i\), "
        r"that is \(d - i + 1\) times."
    )
    assert built["conditions"] == r"Use `b`, {{level d}} and \(d\). A tree of depth \(d\)."
    assert raw["plain"].startswith("Level i ")
    assert compile_formulas(built) == built
    found = {}
    _inline_math(built, found=found)
    assert {"d", "i", "d - i + 1"} <= found.keys()
