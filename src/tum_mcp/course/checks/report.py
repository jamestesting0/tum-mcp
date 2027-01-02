"""Code-derived review flags for prepared learning content; the agent revises or keeps each."""

import ast
import json
import operator
import re
import statistics
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from functools import cache
from importlib.resources import files
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, JsonValue

from tum_mcp.course.checks.plans import example_state_flags, read_plan
from tum_mcp.course.content.exercises import Exercise, ExerciseContent
from tum_mcp.course.content.latex import (
    INLINE_SPANS,
    decorated_variants,
    formula_parts,
    normalize_symbol,
    split_relation,
    symbol_latex,
    symbol_occurs,
)
from tum_mcp.course.content.study import (
    LITERAL_FIELDS,
    MARKS,
    Block,
    CodeBlock,
    DefinitionBlock,
    DerivationBlock,
    DiagramBlock,
    GraphStage,
    GridBlock,
    Question,
    Sourced,
    StudyContent,
    TableBlock,
    TextBlock,
    WalkthroughBlock,
    changed_lines,
    declared_meanings,
    has_visual,
    line_span,
)
from tum_mcp.course.content.terms import TermList
from tum_mcp.course.project.models import StudyState
from tum_mcp.course.project.paths import app_path
from tum_mcp.course.project.store import load_state, private_path

if TYPE_CHECKING:
    from tum_mcp.course.checks.plans import Plan
    from tum_mcp.course.content.exam import ExamContent
    from tum_mcp.course.lecture.content import LectureContent

Flag = Callable[[str, str, str], None]

# A prose paragraph frames an idea; anything longer becomes steps, points, a table or a figure.
PARAGRAPH_WORDS = 45
PARAGRAPH_SENTENCES = 2
RUN_ON_WORDS = 30
SECTION_WORDS = 70
STATEMENT_WORDS = 80
# A long question can split attention; these thresholds prompt review of its needed context.
QUESTION_WORDS = 80
QUESTION_TABLE_ROWS = 6
# A one-row table whose cell is a sentence holds the case's prose, not data.
SENTENCE_CELL_WORDS = 8
# Code the student reads line by line: a longer line, or code typed as plain text, is a
# summary of several classes squeezed into one line (a pilot's State walkthrough).
CODE_LINE_CHARS = 100
PLAIN_LANGUAGES = frozenset({"text", "plain", "plaintext", "txt", "none"})
CODE_SYNTAX = re.compile(r"[{};]|\w\(")
PARENTHESISED = re.compile(r"\([^()]*\)")


def _crowded(line: str) -> bool:
    """Two statements on one line, such as `f.open(); f.setState(OPEN);`; a for header's
    semicolons sit inside parentheses and do not count."""
    bare = line.split("//", 1)[0]
    while PARENTHESISED.search(bare):
        bare = PARENTHESISED.sub("", bare)
    return bare.count(";") > 1


TOP_LEVEL = re.compile(
    r"(?:public |private |protected |abstract |final |static |export |async )*"
    r"(?:class|interface|enum|record|struct|def|function|fn)\b"
)


def _unspaced(lines: list[str]) -> bool:
    """Classes or functions written back to back, with no blank line between them."""
    return any(
        TOP_LEVEL.match(line)
        and index
        and lines[index - 1].strip()
        and not lines[index - 1].lstrip().startswith(("@", "//", "#", "/*", "*"))
        for index, line in enumerate(lines)
    )


def _unindented(lines: list[str]) -> bool:
    """A braced listing of several lines where nothing inside a block is indented."""
    return (
        len(lines) > 3
        and "{" in "".join(lines)
        and not any(line[:1] in " \t" and line.strip() for line in lines)
    )


# A list this long and dense mixes several kinds of point; grouped parts or a table teach it.
LIST_POINTS = 6
LIST_CHARS = 500


def _code_blocks(value: object) -> Iterator[CodeBlock]:
    """Every code listing in a lesson, including the code stages of walkthroughs."""
    if isinstance(value, CodeBlock):
        yield value
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            yield from _code_blocks(getattr(value, name))
    elif isinstance(value, tuple | list):
        for entry in value:
            yield from _code_blocks(entry)


# Sentences about the material instead of the subject, such as "the lecture groups ...".
# An action hidden in a noun: "perform the computation of", "carry out an evaluation of".
NOMINALISATION = re.compile(
    r"\b(?:perform|performs|performing|carry out|carries out|conduct|conducts|undertake|"
    r"make|makes|achieve|achieves)\s+(?:a|an|the)?\s*\w+(?:tion|ment|sion|ance|ence)\s+of\b",
    re.IGNORECASE,
)
# A sheet's framing of an exercise, which states no given or task: "This exercise should
# refresh your knowledge…", "In this sheet you will…".
STATEMENT_FRAMING = re.compile(
    r"\b(?:this|the following|today's) (?:exercise|sheet|task|problem|worksheet)s? "
    r"(?:should|will|is meant to|aims? to|helps?|lets? you|is designed to)\b"
    r"|\brefresh your (?:knowledge|memory|skills)\b"
    r"|\bin this (?:exercise|sheet|task),? (?:we|you) (?:will|are going to|practi[sc]e)\b",
    re.IGNORECASE,
)
META_REFERENCE = re.compile(
    r"\b(?:the|this|our) (?:lecture|course|slides?|lesson|section|page|unit|chapter|textbook) "
    r"(?:groups?|says?|states?|shows?|focus(?:es)?|lists?|defines?|describes?|covers?|calls?|"
    r"presents?|introduces?|explains?|treats?|uses?|gives?|tests?|checks?|notes?|mentions?|"
    r"discuss(?:es)?|assumes?|emphasi[sz]es?|points?|marks?|refers?)\b"
    r"|\bauthored (?:example|network|dataset|domain|chain|trace|graph)\b"
    r"|\b(?:in|as) the (?:table|diagram|figure)(?: above| below)?(?: shows)?,",
    re.IGNORECASE,
)
STATEMENT_SOURCE_POINTER = re.compile(
    r"\bin the (?:table|diagram|figure) (?:above|below),"
    r"|\bthe lecture notes(?=\s*\()",
    re.IGNORECASE,
)
# Mathematics typed as plain text: Greek letters, math symbols, sub/superscripts, a function
# applied to a condition or several arguments (P(A|B), Q(S, a)) or a one-letter equation (V = 3).
PLAIN_MATH = re.compile(
    r"[\u0391-\u03a9\u03b1-\u03c9≤≥≠≈∑∏∫√∞∀∃¬∧∨⇒⇐⇔→←↔↦∈∉⊂⊆∪∩∅⊥⊤×÷²³⁰-⁹₀-₉ᵈⁿ]"
    r"|\b[A-Za-z]\s+[-+]\s+[A-Za-z]\s+[-+]\s+\d+\b"
    # A set, a predicate applied to variables, a product with a middle dot: X={1,2}, P(x), 0.6·200.
    r"|(?<![\w\\])[A-Za-z]\d{0,2}\s*=\s*\{"
    r"|(?<![\w\\])[A-Z]\([a-z](?:,\s*[a-z])*\)"
    r"|[\d)]\s*·\s*[\d(]"
    r"|(?:\d|\b[A-Za-z]\b|\))\s*−\s*[\w(]"
    r"|\b[A-Z][A-Za-z]{0,2}\([^()\n]*[|=,][^()\n]*\)"
    r"|(?<![\w.])[A-Za-z]\*?(?:\([^()\n]{1,12}\))?\s*[=<>]\s*[-\w(]"
    # U1 = ..., b^d, and a numeric quotient such as 0.192/0.72 (not a year such as 2025/26).
    r"|\b[A-Za-z]\d{1,2}\s*[=<>]\s*[-\w(]"
    # A subscripted name such as S1 or U3 (a state, utility or variable), written as text.
    r"|(?<![\w\\])[A-Z]\d{1,2}(?!\w)(?!\s*(?:sheets?|paper|pages?|format)\b)"
    r"|\w\^[\w{(]"
    r"|(?<![\w/.])(?!\d{4}/\d{2}\b)\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?(?![\w/])"
    # A sum or product worked in plain digits, such as 4+4+3=11 or 0.5 * 8 = 4.
    r"|(?<![\w.\\])\d+(?:\.\d+)?(?:\s*[-+*]\s*\d+(?:\.\d+)?)+\s*=\s*\d"
)
# Mathematics read aloud in words ("theta over two", "lambda squared", "one over n"); names such
# as "beta distribution" stay, because no operation follows them.
SPOKEN_GREEK = (
    r"(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|kappa|lambda|mu|nu|xi|pi|rho|sigma|tau"
    r"|phi|varphi|chi|psi|omega)"
)
SPOKEN_TERM = rf"(?:{SPOKEN_GREEK}|one|two|three|four|five|six|eight|ten|[a-z])"
SPOKEN_MATH = re.compile(
    rf"\b{SPOKEN_GREEK}\s+(?:over|squared|cubed|times|plus|minus|divided by|to the power of)\b"
    rf"|\b{SPOKEN_TERM}\s+over\s+{SPOKEN_TERM}\b"
    rf"|\bsquare root of\s+{SPOKEN_TERM}\b",
    re.IGNORECASE,
)
# Text that spells out an object the student should see: "the diagonal matrix with entries 1, 0",
# "a vector whose components are ...", "the graph has edges ...".
# Only a listing of the object's own values counts; "a graph with n vertices" states a size.
# Markdown bold left in text, outside code spans and LaTeX, which may use `**`.
MARKDOWN_BOLD = re.compile(r"(?<![*\w])\*\*(?=\S)[^*\n]+?(?<=\S)\*\*(?![*\w])")
CODE_OR_MATH = re.compile(r"`[^`]*`|\\\(.*?\\\)|\\\[.*?\\\]", re.DOTALL)
DESCRIBED_OBJECT = re.compile(
    r"\b(?:matrix|matrices|vectors?|tuple|table|graph|tree|grid|array)\b[^.;:]{0,30}?"
    r"\b(?:with|whose|has|have|having|contains?)\b[^.;:]{0,25}?"
    r"\b(?:entries|entry|components?|elements?|rows?|columns?|edges?|cells?|values)\b"
    r"\s*(?:are|is|of|equal to|=|:)?\s*(?:\\\(|[-\u2212]?\d|[A-Z]\s*[-\u2013\u2192]\s*[A-Z]\b)",
    re.IGNORECASE,
)
# Inline vectors and matrices read well up to a 2x2 or a short column; larger ones need a
# display formula, as Notion's "turn into block equation".
INLINE_MATRIX = re.compile(
    r"\\begin\{([pbvBV]?matrix|smallmatrix|array)\}(.*?)\\end\{\1\}", re.DOTALL
)
# An identity over this many distinct symbols inside a sentence asks the reader to decode
# notation and follow the claim at once: (<a| (x) <b|)(|c> (x) |d>) = <a|c><b|d>.
IDENTITY_SYMBOLS = 4
INLINE_MATRIX_ROWS = 3
INLINE_MATRIX_COLUMNS = 2
# Greek letters name quantities a newcomer must be told about before relying on them.
GREEK = re.compile(
    r"\\(?:var)?(alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|xi|pi|"
    r"rho|sigma|tau|upsilon|phi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Phi|Psi|"
    r"Omega)(?![A-Za-z])"
)
# A unit's opening may introduce a few new symbols and terms; more before any concrete case,
# picture or example leaves a first-time reader holding names they cannot yet picture.
OPENING_NEW_IDEAS = 3
CONCRETE_KINDS = frozenset(
    {"figure", "diagram", "plot", "table", "derivation", "code", "uml", "walkthrough"}
)
NON_PROSE = frozenset({"key", "sources", "pages", "kind", "image", "language", "course_key"})
DRAWN = frozenset({"diagram", "plot", "figure", "code"})
TITLE_CITATION = re.compile(r"\b(?:slides?|pages?|p\.)\s*\d", re.IGNORECASE)
ASIDE_TITLE = re.compile(r"\b(?:assumptions?|sources?|references?)\b", re.IGNORECASE)
FLAT_OUTLINE_UNITS = 4
# Thresholds set on three real courses: recipe lessons ran at 12-29 words of teaching text per
# stated minute while complete ones ran at 33 or more; lessons of 120-180 minutes held several
# topics.
WORDS_PER_MINUTE = 30
LONG_LESSON_MINUTES = 90
# Fields that name, cite or place content rather than teach it: keys, layout, the node keys,
# layers and image a step marks on its stage, a file or outline path. Code is left out too:
# a listing or a project's files is read differently from explanation and cannot stand in for it.
UNCOUNTED = NON_PROSE | {
    "layout", "shape", "level", "row", "col", "start", "end", "svg", "path", "code", "solution",
    "rebuilt_because", "origin", "node_values", "grid_values", "grid_marks", "grid_arrows",
    "regions", "series", "layers", "cells", "lines",
    "open", "steps_marker",
    "active", "frontier", "visited", "cutoff", "discarded", "visible_nodes", "frame",
}  # fmt: skip
LATEX_COMMAND = re.compile(r"\\[A-Za-z]+")
INLINE_CODE = re.compile(r"`[^`\n]+`")
# Drawings, as blocks or walkthrough stages: their labels and captions are no teaching prose.
DRAWINGS = frozenset({"diagram", "figure", "grid", "plot", "tree", "uml"})
# A trace this long needs the instance it runs on (a task set, a graph) on screen before it.
TRACE_STEPS = 5
INSTANCE_KINDS = frozenset({"table", "figure", "diagram", "grid", "code", "plot", "uml"})
TRACE_VERBS = re.compile(r"\b(trace|execute|simulate|step through|run|apply)\b", re.IGNORECASE)
# "1 + 0.5 × 6 = 4.5": numbers joined by + - × · * / and an equals sign, outside math and code.
NUMBER = r"\(?[-−]?\d+(?:\.\d+)?\)?"
EQUATION = re.compile(
    rf"(?<![\w.)])(?<![-+×·*/−])(?<![-+×·*/−] )({NUMBER}(?:\s*[-+×·*/−]\s*{NUMBER})+)"
    rf"\s*=\s*([-−]?\d+(?:\.\d+)?)(?!\w|\.\d|\s*[-+×·*/−^]\s*\(?\d)"
)
OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def _evaluate(node: ast.AST) -> float:
    match node:
        case ast.Expression(body=body):
            return _evaluate(body)
        case ast.Constant(value=int() | float() as value):
            return float(value)
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            return -_evaluate(operand)
        case ast.BinOp(left=left, op=op, right=right) if type(op) in OPERATORS:
            return OPERATORS[type(op)](_evaluate(left), _evaluate(right))
        case _:
            raise ValueError("unsupported arithmetic")


def _plain_latex(expression: str) -> str:
    for command, symbol in ((r"\times", "×"), (r"\cdot", "·"), (r"\,", " "), ("{", ""), ("}", "")):
        expression = expression.replace(command, symbol)
    return expression


def arithmetic_errors(text: str) -> list[str]:
    """Plain arithmetic written in prose whose stated result is wrong."""
    # Inline code stays unread; numeric LaTeX is read with its operators as plain symbols.
    plain = INLINE_SPANS.sub(
        lambda span: " " if span[1] is None else f" {_plain_latex(span[1])} ", text
    )
    errors = []
    for match in EQUATION.finditer(plain):
        expression = re.sub(r"[×·]", "*", match[1]).replace("−", "-")
        try:
            value = _evaluate(ast.parse(expression, mode="eval"))
        except (SyntaxError, ValueError, ZeroDivisionError):
            continue
        if abs(value - float(match[2].replace("−", "-"))) > 1e-6 * max(1.0, abs(value)):
            errors.append(f"{match[0].strip()} (computes to {value:g})")
    return errors


_GREEK_NAMES = (
    "alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|xi|rho|sigma|tau"
    "|upsilon|phi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Phi|Psi|Omega"
)
# A variable a reader may not recall: a Greek letter (not pi) or a subscripted letter.
CANDIDATE_VARIABLE = re.compile(
    rf"\\(?:var)?(?:{_GREEK_NAMES})(?![A-Za-z])(?:_\{{[^{{}}]*\}}|_[A-Za-z0-9])?"
    rf"|(?<![\\A-Za-z])[A-Za-z]_(?:\{{[^{{}}]*\}}|[A-Za-z0-9])"
)
_FILLER_WORDS = {"the", "a", "an", "symbol", "variable", "sub", "of", "is"}
# In a task (an exercise, a pattern's examples and drill) a lone letter such as k is a quantity
# the student is given or asked for; the imaginary unit, e, the identity and big-O are notation.
_NOTATION_GROUP = re.compile(
    r"\\(?:text[a-z]*|mathrm|operatorname|mbox|begin|end)\s*\{[^{}]*\}"
    r"|\\math(?:bb|cal|frak|scr|bf|sf)\s*(?:\{[^{}]*\}|[A-Za-z])"
)
_SCRIPT_GROUP = re.compile(r"([_^])\{[^{}]*\}")
_LONE_LETTER = re.compile(r"(?<![\\A-Za-z_^])[A-Za-z](?![A-Za-z_])")
_NOTATION_LETTERS = {"i", "e", "I", "O"}
# A meaning made only of these words says nothing about the variable ("Given quantities").
_GENERIC_WORDS = {
    "given", "known", "unknown", "supplied", "provided", "quantity", "quantities", "value",
    "values", "number", "numbers", "parameter", "parameters", "input", "inputs", "result",
    "constant", "constants", "term", "terms", "variables", "symbols", "and",
}  # fmt: skip


_TAG_RE = re.compile(r"<[^>]+>")
_NON_ALPHA_SPACE = re.compile(r"[^a-z ]")
_NON_ALPHA = re.compile(r"[^a-z]")
_NON_ALNUM_SPACE = re.compile(r"[^a-z0-9 ]")


def _find_unexplained(
    formulas: list[str], known: set[str], spans: list[str], task: bool
) -> list[str]:
    if not formulas:
        return []
    sorted_known = sorted(known)
    unique_spans = tuple(dict.fromkeys(spans))
    checked: set[str] = set()
    found: list[str] = []
    for latex in formulas:
        tokens = [match[0] for match in CANDIDATE_VARIABLE.finditer(latex)]
        if sorted_known:
            tokens += decorated_variants(latex, sorted_known)
        if task:
            plain = _SCRIPT_GROUP.sub(r"\1", _NOTATION_GROUP.sub(" ", latex))
            tokens += [m[0] for m in _LONE_LETTER.finditer(plain) if m[0] not in _NOTATION_LETTERS]
        for token in map(normalize_symbol, tokens):
            if token in known or token in checked:
                continue
            checked.add(token)
            if any(symbol_occurs(s, token) for s in unique_spans):
                continue
            found.append(token)
    return found


def unexplained_variables(context: JsonValue, task: bool = False) -> list[str]:
    """Greek, subscripted or decorated variables in a context's derivations and applied formulas
    that no meaning list and no inline mention in its text explains; in a task, lone letters
    too."""
    formulas: list[str] = []
    spans: list[str] = []
    known = {normalize_symbol(item["symbol"]) for item in declared_meanings(context)}

    def visit(value: JsonValue) -> None:
        if isinstance(value, dict):
            if value.get("kind") == "derivation":
                formulas.extend(
                    line["latex"] for group in value["groups"] for line in group["lines"]
                )
            elif isinstance(value.get("math"), list):
                formulas.extend(line for line in value["math"] if isinstance(line, str))
            if "latex" in value and isinstance(value.get("symbols"), list):
                known.update(normalize_symbol(item["symbol"]) for item in value["symbols"])
            # A meaning list's own symbol is no mention in the text.
            for key, item in value.items():
                if key != "symbol":
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, str) and r"\(" in value:
            spans.extend(match[1] for match in INLINE_SPANS.finditer(value) if match[1])

    visit(context)
    return _find_unexplained(formulas, known, spans, task)


# A figure label that types mathematics instead of writing it as LaTeX: Greek, scripts, kets
# or a letter run into its index ("x3"). The app typesets \\(x_3\\) like the text around it.
_LABEL_TEXT = re.compile(r"<text\b[^>]*>(.*?)</text>", re.S)
_TYPED_MATH = re.compile(
    r"[\u0391-\u03a9\u03b1-\u03c9\u2080-\u2089\u2070-\u2079\u00b2\u00b3\u27e8\u27e9\u2032]"
    r"|^[A-Za-z](?:_?[0-9]{1,2}|_[A-Za-z])$"
)


def typed_math_labels(context: JsonValue) -> list[str]:
    """Figure labels that type mathematics as characters instead of inline LaTeX."""
    found: list[str] = []

    def visit(value: JsonValue) -> None:
        if isinstance(value, dict):
            if value.get("kind") == "figure" and isinstance(value.get("svg"), str):
                for raw in _LABEL_TEXT.findall(value["svg"]):
                    label = _TAG_RE.sub("", raw).strip()
                    if "\\(" not in label and _TYPED_MATH.search(label):
                        found.append(label)
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(context)
    return found


def generic_meanings(context: JsonValue) -> list[str]:
    """Meanings that say only that a variable is given or is a value ("Given quantities")."""
    found: list[str] = []

    def visit(value: JsonValue) -> None:
        if isinstance(value, dict):
            symbols = value.get("symbols")
            for item in symbols if isinstance(symbols, list) else ():
                words = _NON_ALPHA_SPACE.sub(" ", str(item.get("meaning", "")).lower()).split()
                if words and all(w in _GENERIC_WORDS or w in _FILLER_WORDS for w in words):
                    found.append(str(item.get("symbol")))
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(context)
    return found


def renamed_meanings(context: JsonValue) -> list[str]:
    """Meanings that only spell the variable's name ("rho", "p sub i")."""
    found: list[str] = []

    def visit(value: JsonValue) -> None:
        if isinstance(value, dict):
            symbols = value.get("symbols")
            for item in symbols if isinstance(symbols, list) else ():
                words = _NON_ALPHA_SPACE.sub(" ", str(item.get("meaning", "")).lower()).split()
                said = "".join(word for word in words if word not in _FILLER_WORDS)
                latex = symbol_latex(str(item.get("symbol", ""))).lower().replace("\\var", "")
                name = _NON_ALPHA.sub("", latex)
                if said and said == name:
                    found.append(str(item["symbol"]))
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(context)
    return found


def _echo_words(text: str) -> str:
    cleaned = INLINE_SPANS.sub(" ", text) if "`" in text or r"\(" in text else text
    return " ".join(_NON_ALNUM_SPACE.sub(" ", cleaned.lower()).split())


def echoed_meanings(context: JsonValue) -> list[str]:
    """Meanings that the text beside their formula (an applied formula's text, a line's
    reason) already says."""
    found: list[str] = []

    def visit(value: JsonValue) -> None:
        if isinstance(value, dict):
            symbols = value.get("symbols")
            if isinstance(symbols, list) and (value.get("kind") == "derivation" or "math" in value):
                beside = [str(value.get("text") or "")] + [
                    str(line.get("reason") or "")
                    for group in value.get("groups", [])
                    for line in group.get("lines", [])
                ]
                said = _echo_words(" ".join(beside))
                for item in symbols:
                    meaning = _echo_words(str(item.get("meaning", "")))
                    if len(meaning.split()) >= 3 and meaning in said:
                        found.append(str(item["symbol"]))
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(context)
    return found


def redeclared_meanings(context: JsonValue) -> list[str]:
    """Variables given the same meaning on several formulas of one context; one serves all."""
    seen: dict[tuple[str, str], int] = {}
    for item in declared_meanings(context):
        key = (normalize_symbol(item["symbol"]), " ".join(item["meaning"].lower().split()))
        seen[key] = seen.get(key, 0) + 1
    return [symbol for (symbol, _), count in seen.items() if count > 1]


def variable_flags(item: str, context: JsonValue, task: bool = False) -> list[dict[str, JsonValue]]:
    typed: list[str] = []
    generic: list[str] = []
    renamed: list[str] = []
    echoed: list[str] = []
    declared: list[dict[str, str]] = []
    formulas: list[str] = []
    spans: list[str] = []
    known: set[str] = set()

    def visit(value: JsonValue) -> None:
        if isinstance(value, dict):
            kind = value.get("kind")
            svg = value.get("svg")
            if kind == "figure" and isinstance(svg, str):
                for raw in _LABEL_TEXT.findall(svg):
                    label = _TAG_RE.sub("", raw).strip()
                    if "\\(" not in label and _TYPED_MATH.search(label):
                        typed.append(label)
            is_derivation = kind == "derivation"
            has_math = "math" in value
            groups = value.get("groups")
            if is_derivation and isinstance(groups, list):
                for group in groups:
                    if isinstance(group, dict) and isinstance(lines := group.get("lines"), list):
                        for line in lines:
                            if isinstance(line, dict) and isinstance(
                                latex := line.get("latex"), str
                            ):
                                formulas.append(latex)
            elif isinstance(math_list := value.get("math"), list):
                formulas.extend(line for line in math_list if isinstance(line, str))
            symbols = value.get("symbols")
            if isinstance(symbols, list):
                symbol_dicts = [entry for entry in symbols if isinstance(entry, dict)]
                if symbol_dicts and (is_derivation or has_math):
                    for entry in symbol_dicts:
                        sym = str(entry["symbol"])
                        declared.append({"symbol": sym, "meaning": str(entry.get("meaning", ""))})
                        known.add(normalize_symbol(sym))
                if "latex" in value:
                    for entry in symbol_dicts:
                        known.add(normalize_symbol(str(entry["symbol"])))
                said: str | None = None
                if is_derivation or has_math:
                    beside = [str(value.get("text") or "")]
                    if isinstance(groups, list):
                        for group in groups:
                            if isinstance(group, dict) and isinstance(
                                lines := group.get("lines"), list
                            ):
                                for line in lines:
                                    if isinstance(line, dict):
                                        beside.append(str(line.get("reason") or ""))
                    said = _echo_words(" ".join(beside))
                for entry in symbol_dicts:
                    raw_meaning = str(entry.get("meaning", ""))
                    words = _NON_ALPHA_SPACE.sub(" ", raw_meaning.lower()).split()
                    if words and all(w in _GENERIC_WORDS or w in _FILLER_WORDS for w in words):
                        generic.append(str(entry.get("symbol")))
                    said_name = "".join(word for word in words if word not in _FILLER_WORDS)
                    latex_sym = (
                        symbol_latex(str(entry.get("symbol", ""))).lower().replace("\\var", "")
                    )
                    name = _NON_ALPHA.sub("", latex_sym)
                    if said_name and said_name == name:
                        renamed.append(str(entry["symbol"]))
                    if said is not None:
                        meaning = _echo_words(raw_meaning)
                        if len(meaning.split()) >= 3 and meaning in said:
                            echoed.append(str(entry["symbol"]))
            for key, child in value.items():
                if key == "symbol":
                    if not isinstance(child, str):
                        visit(child)
                else:
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
        elif isinstance(value, str) and r"\(" in value:
            spans.extend(match[1] for match in INLINE_SPANS.finditer(value) if match[1])

    visit(context)
    seen: dict[tuple[str, str], int] = {}
    for entry in declared:
        key = (normalize_symbol(entry["symbol"]), " ".join(entry["meaning"].lower().split()))
        seen[key] = seen.get(key, 0) + 1
    repeated = [symbol for (symbol, _), count in seen.items() if count > 1]
    missing = _find_unexplained(formulas, known, spans, task)

    flags: list[dict[str, JsonValue]] = []
    if typed:
        flags.append(
            {
                "item": item,
                "flag": "typed_math_label",
                "detail": f"{len(typed)} figure label(s) type mathematics as characters, such as "
                f"'{typed[0]}'. Write the whole label as inline LaTeX (\\(x_3\\), "
                "\\(|1\\rangle\\)) so the app typesets it like the text.",
            }
        )
    if generic:
        flags.append(
            {
                "item": item,
                "flag": "generic_meaning",
                "detail": f"{len(generic)} meaning(s) say only that a variable is given or is a "
                f"value, such as {generic[0]}. Say what each quantity is in this task, one "
                "variable per entry.",
            }
        )
    if repeated:
        flags.append(
            {
                "item": item,
                "flag": "redeclared_meaning",
                "detail": f"{len(repeated)} variable(s) carry the same meaning on several "
                f"formulas, such as {repeated[0]}. Keep it on the first; the app reuses it in "
                "this context.",
            }
        )
    if missing:
        flags.append(
            {
                "item": item,
                "flag": "unexplained_symbol",
                "detail": f"{len(missing)} variable(s) in displayed working have no meaning "
                f"here, such as {', '.join(missing[:3])}. Give a meaning where a reviser would "
                "stop to recall it (see the variables guide); leave obvious ones.",
            }
        )
    if echoed:
        flags.append(
            {
                "item": item,
                "flag": "echoed_meaning",
                "detail": f"{len(echoed)} meaning(s) are also said in the text beside the formula, "
                f"such as {echoed[0]}. Keep the meaning on the formula and cut it from the text.",
            }
        )
    if renamed:
        flags.append(
            {
                "item": item,
                "flag": "renamed_meaning",
                "detail": f"{len(renamed)} meaning(s) only spell the variable's name, such as "
                f"{renamed[0]}. Say what it is here.",
            }
        )
    return flags


def _strings(value: JsonValue, path: str = "") -> Iterator[tuple[str, str]]:
    match value:
        case str():
            yield path, value
        case list():
            for index, item in enumerate(value):
                yield from _strings(item, f"{path}[{index}]")
        case dict():
            for key, item in value.items():
                if key not in LITERAL_FIELDS and not _code_model_answer(value, key):
                    yield from _strings(item, f"{path}.{key}" if path else key)
        case _:
            return


def _sentences(text: str) -> int:
    return len([part for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part])


def _name(block) -> str:
    return block.title or block.kind


# At most this many authored paragraphs in a row in one rendered section before a list, steps,
# an example, a table, a figure or a formula breaks the run.
PROSE_RUN = 2
WORKED_CASE = re.compile(r"^(?:For example|For instance|Suppose|Consider|Imagine)\b")


def prose_runs(blocks) -> Iterator[tuple[int, int, str]]:
    """(block index, paragraphs in a row, section name) where a section's prose runs too long.
    A titled block opens a new section; untitled blocks continue it, so short blocks cannot
    hide a long run."""
    run, section, start = 0, "", None
    for index, block in enumerate(blocks):
        if block.title:
            run, section = 0, block.title
        if not isinstance(block, TextBlock):
            run = 0
            continue
        start = index if run == 0 else start
        run += len(block.paragraphs)
        ends = block.steps or block.points or index + 1 == len(blocks)
        following = None if ends else blocks[index + 1]
        if not ends and (not isinstance(following, TextBlock) or following.title):
            ends = True
        if ends:
            if run > PROSE_RUN:
                yield start, run, section or _name(block)
            run = 0


def _sentence_table(block) -> bool:
    return (
        isinstance(block, TableBlock)
        and len(block.rows) == 1
        and any(len(cell.split()) >= SENTENCE_CELL_WORDS for cell in block.rows[0])
    )


def _normalized(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


# Item-writing checks (Haladyna, Downing & Rodriguez 2002): a table whose headers say nothing,
# options that point at each other, a key that stands out by length or by echoing the stem.
GENERIC_HEADERS = frozenset(
    "given givens feature features information info detail details value values item items "
    "description property properties aspect aspects attribute field content case example examples "
    "explanation meaning significance illustration notes remarks comments".split()
) | {"what it illustrates", "what it shows", "what it means"}
GENERIC_CAPTIONS = frozenset({"case", "table", "example", "information", "details"})
OPTION_POINTER = re.compile(r"\b(?:all|none|both|neither) of (?:the )?(?:above|these|them)\b", re.I)
NEGATIVE_STEM = re.compile(r"\b(?:not|except|never|least)\b")
STEM_WORDS = re.compile(r"[^\W\d_]{4,}")
# Function words in the languages lessons are written in (English, German) say nothing about
# the answer.
COMMON_WORDS = frozenset(
    "that this with from which what when where there their they them then than these those "
    "does into each have most more only also because would could should about after before "
    "agent value "
    "eine einen einem einer eines nicht oder aber wenn dann dass auch noch sind wird werden "
    "kann muss nach über unter durch beim diese dieser dieses diesen jede jeder jedes welche "
    "welcher welches zwei drei sich ihre seine wie".split()
)


FROM_HEADERS = frozenset("from parent source tail".split())
TO_HEADERS = frozenset("to child target head successor".split())
EDGE_HEADERS = frozenset("edge edges arc arcs road roads".split())


def graph_as_table(block: object) -> bool:
    """A table that lists a graph's edges (from/to, or an edge column), which a drawing shows."""
    if not isinstance(block, TableBlock):
        return False
    headers = {_normalized(column) for column in block.columns}
    if headers & EDGE_HEADERS or (headers & FROM_HEADERS and headers & TO_HEADERS):
        return True
    # A two-column inventory can hide an entire network in free text.
    if not headers <= GENERIC_HEADERS:
        return False
    return any(
        re.search(r"\b(?:roads?|edges?|arcs?|successors?|neighbou?rs?)\b", row[0], re.I)
        and re.search(r"\b(?:to|costs?|from|directed|undirected)\b|→|↔", " ".join(row), re.I)
        for row in block.rows
    )


def generic_table(block: object) -> bool:
    """A table whose every header is a placeholder, or whose caption only names a table."""
    if not isinstance(block, TableBlock):
        return False
    headers = [_normalized(column) for column in block.columns]
    caption = _normalized(block.caption or "")
    return all(header in GENERIC_HEADERS for header in headers) or caption in GENERIC_CAPTIONS


def _stems(text: str) -> set[str]:
    return {word.rstrip("s") for word in STEM_WORDS.findall(text.lower())} - COMMON_WORDS


def option_flags(item: str, prompt: str, options, correct: str) -> list[dict[str, JsonValue]]:
    """Cues that let a student answer without the idea: pointer options, a long key, a key
    that alone repeats the stem's words, and an unmarked negative stem."""
    found: list[dict[str, JsonValue]] = []
    if any(OPTION_POINTER.search(option.text) for option in options):
        found.append(
            {
                "item": item,
                "flag": "all_of_above",
                "detail": "An option points at other options; give each option its own claim.",
            }
        )
    key = next((option for option in options if option.key == correct), None)
    others = [option for option in options if option.key != correct]
    if key is None or not others:
        return found
    lengths = sorted(len(option.text) for option in others)
    if len(key.text) > 1.5 * lengths[len(lengths) // 2] and len(key.text) - lengths[-1] > 20:
        found.append(
            {
                "item": item,
                "flag": "key_longest",
                "detail": "The correct option "
                "is much longer than the others; balance their length and detail.",
            }
        )
    shared = (_stems(prompt) & _stems(key.text)) - set().union(*(_stems(o.text) for o in others))
    if shared:
        found.append(
            {
                "item": item,
                "flag": "stem_key_overlap",
                "detail": "Only the correct "
                f"option repeats the stem's '{sorted(shared)[0]}'; reword so words do not "
                "give the answer away.",
            }
        )
    if NEGATIVE_STEM.search(prompt):
        found.append(
            {
                "item": item,
                "flag": "negative_stem",
                "detail": "The question asks "
                "for what is not true; ask positively, or write the negation in capitals.",
            }
        )
    return found


def stepped(block: object) -> bool:
    """A block that walks through a process one step at a time."""
    return (
        isinstance(block, WalkthroughBlock)
        or (isinstance(block, DiagramBlock) and len(block.frames) > 1)
        or (isinstance(block, CodeBlock) and bool(block.walkthrough))
        or (isinstance(block, DerivationBlock) and block.walkthrough)
    )


def _stage_content(block: Sourced) -> str:
    """Compare teaching objects without their section labels or separate explanations."""
    body = block.model_dump(
        mode="json",
        exclude=set(Sourced.model_fields)
        | {"caption", "description", "frames", "walkthrough", "explanation"},
    )
    return json.dumps(body, sort_keys=True)


def _shows_instance(block: Block, steps: tuple | None = None) -> bool:
    """A block that puts a worked instance on screen. A walkthrough does when its stage shows
    the instance from step 1; a diagram stage whose first step reveals only some nodes is a
    search tree being built, not the instance. Examples and derivations are other worked
    cases."""
    if block.kind in INSTANCE_KINDS:
        return True
    if not isinstance(block, WalkthroughBlock) or block.stage is None:
        return False
    # The run asked about, the primary by default: a variant shares the stage, not step 1.
    first_step = (steps or block.steps)[0]
    # A plot stage whose first step draws no series shows empty axes until a later step.
    if block.stage.kind == "plot":
        # A step without its own list draws every series of the stage.
        drawn = first_step.series
        if not (block.stage.series if drawn is None else drawn):
            return False
    if not isinstance(block.stage, GraphStage):
        return True
    first = first_step.visible_nodes
    return first is None or {node.key for node in block.stage.nodes} <= set(first)


def _instance_before(blocks: tuple[Block, ...]) -> bool:
    """Whether an instance is on screen at the end of `blocks`: within the current section,
    or in the one block just before the section opens."""
    opened = False
    for block in reversed(blocks):
        if _shows_instance(block):
            return True
        if opened:
            return False
        # A walkthrough's title names its run, and a definition shows no title of its own, so
        # neither ends the look-back.
        opened = bool(block.title) and block.kind not in {"walkthrough", "definition"}
    return False


def _words(value: JsonValue) -> int:
    """Words of teaching prose and maths; a LaTeX command name is notation, not a word."""
    match value:
        case str():
            # Inline `code` is code, like a code block, not teaching prose.
            prose = INLINE_CODE.sub(" ", value)
            return len(re.findall(r"\w+", LATEX_COMMAND.sub(" ", prose)))
        case list():
            return sum(_words(entry) for entry in value)
        case dict() if value.get("kind") not in DRAWINGS:
            return sum(_words(entry) for field, entry in value.items() if field not in UNCOUNTED)
        case _:
            return 0


def _sections(blocks: tuple) -> list[tuple[str, list]]:
    """Blocks grouped as the app shows them: a titled block and the untitled ones after it."""
    sections: list[tuple[str, list]] = []
    for block in blocks:
        if block.kind != "definition" and block.title or not sections:
            sections.append((block.key or _name(block), [block]))
        else:
            sections[-1][1].append(block)
    return sections


# A computed result stated in inline math: a calculation equal to a plain number
# ("\(2^3 = 8\)", "\(f(G) = 18\)") or a complexity bound ("\(O(b^d)\)"). A given such as
# "\(b = 2\)" has a bare symbol on the left and is not a result.
UNWORKED_RESULT = re.compile(
    r"\\\((\s*[^()=]*?(?:[-+*^/(]|\\cdot|\\times|\\frac|\\sum)[^=]*?=\s*-?\d+(?:\.\d+)?\s*"
    r"|\s*[^=]*?=\s*O\([^)]*\)\s*)\\\)"
)
# Bookkeeping a student should never read: where a file came from or who wrote it.
# A part heading's leading number, such as "(a)", "2." or "1.3".
ENUMERATOR = re.compile(r"^\s*(?:\(?[a-z0-9]{1,3}\)|\d+(?:\.\d+)*\.?|[a-z]\.)\s*", re.I)
PROVENANCE = re.compile(
    r"\b(?:user[- ]provided|agent[- ](?:written|authored)|uploaded by|imported from|"
    r"sample solution|official solution|provenance|subject to change|moodle (?:folder|page))\b",
    re.IGNORECASE,
)


# Four or more members run together in one sentence: "a, b, c and d".
INLINE_LIST = re.compile(
    r"(?:\b[\w-]+(?: [\w-]+){0,3}, ){2,}[\w-]+(?: [\w-]+){0,3},? (?:and|or) [\w-]+"
)


# Three or more labelled lines run together in one paragraph: "Premise 1: … Premise 2: …".
INLINE_STEPS = re.compile(r"(?:^|[.;]\s+)(?:[A-Z][a-z]+(?: \d+)?): ")


def visual_state_flags(item: str, value: JsonValue) -> list[dict[str, JsonValue]]:
    """A staged walkthrough needs changing marks, not only changing prose."""
    flags: list[dict[str, JsonValue]] = []

    def visit(value: JsonValue) -> None:
        if isinstance(value, list):
            for child in value:
                visit(child)
        elif isinstance(value, dict):
            if value.get("kind") == "walkthrough" and isinstance(stage := value.get("stage"), dict):
                marks = MARKS[str(stage["kind"])]
                variant = value.get("variant")
                runs = [value, *([variant] if isinstance(variant, dict) else [])]
                for run in runs:
                    states = [{key: step.get(key) for key in marks} for step in run["steps"]]
                    rows = stage.get("rows")
                    if (
                        stage["kind"] == "table"
                        and isinstance(rows, list)
                        and len(run["steps"]) < len(rows)
                        and not any(step.get("shown") for step in run["steps"])
                    ):
                        flags.append(
                            {
                                "item": item,
                                "flag": "unstepped_table",
                                "detail": f"Walkthrough '{value.get('title') or value.get('key')}' "
                                f"shows all {len(rows)} rows from its first step and has "
                                f"{len(run['steps'])} steps. Work each result in its own step and "
                                "reveal its row with `shown`, or draw the object the work acts on "
                                "(the board, the graph) and mark it step by step.",
                            }
                        )
                    if all(state == states[0] for state in states[1:]):
                        flags.append(
                            {
                                "item": item,
                                "flag": "static_walkthrough",
                                "detail": f"Walkthrough '{value.get('title') or value.get('key')}' "
                                f"changes its text but not its {stage['kind']} stage. "
                                f"Show the actual step state with {', '.join(sorted(marks))}, "
                                "or present an intentionally static figure outside a walkthrough.",
                            }
                        )
            for child in value.values():
                visit(child)

    visit(value)
    return flags


def _trace_table_flag(location: str, block: Block, flag: Flag) -> None:
    """A table listing successive process states, which a walkthrough would explain."""
    if isinstance(block, TableBlock) and (
        len(block.rows) >= 3
        and re.match(
            r"^\s*(step|action|operation|iteration|stage|phase|round|transition)\b",
            block.columns[0],
            re.I,
        )
        and any(
            len({row[index] for row in block.rows}) > 1
            and (
                re.search(
                    r"\b(state|snapshot|before|after|configuration|frontier|stack|queue|"
                    r"reached|visited)\b",
                    column,
                    re.I,
                )
                or (
                    all(re.fullmatch(r"\s*\d+[.)]?\s*", row[0]) for row in block.rows)
                    and not re.search(
                        r"\b(instruction|action|rule|reason|explanation|purpose)\b",
                        column,
                        re.I,
                    )
                )
            )
            for index, column in enumerate(block.columns[1:], start=1)
        )
    ):
        flag(
            location,
            "trace_as_table",
            f"Table '{_name(block)}' appears to list successive process states. Check "
            "whether stepping through the object would explain how each state follows. "
            "Keep a table when comparison, lookup or recorded observations are the "
            "learning task; do not turn an instruction list into a simulated process.",
        )


def _walkthrough_flags(location: str, block: WalkthroughBlock, flag: Flag) -> None:
    """Hidden nodes, merged operations, repeated reasons and dropped values in a walkthrough."""
    runs = (block.steps, *((block.variant.steps,) if block.variant else ()))
    if isinstance(block.stage, GraphStage):
        nodes = {node.key for node in block.stage.nodes}
        shown = set().union(
            *(
                nodes if step.visible_nodes is None else set(step.visible_nodes)
                for steps in runs
                for step in steps
            )
        )
        if hidden := sorted(nodes - shown):
            flag(
                location,
                "never_shown_nodes",
                f"Walkthrough '{_name(block)}' never shows {', '.join(hidden)}. "
                "Reveal each source element when it is used or stopped by a limit. "
                "If the source shows the whole structure, leave out `visible_nodes` "
                "so unreached nodes stay faint; drop them only if the source does "
                "not draw them.",
            )
    for steps in runs:
        for index, step in enumerate(steps, start=1):
            clauses = re.split(r"[,;]\s*then\b|(?<=[.!?])\s+then\b", step.action, flags=re.I)
            for clause in clauses[:-1]:
                preceding = re.split(r"[.!?;]\s+", clause)[-1]
                if preceding.strip() and not re.match(r"\s*(?:else\s+)?if\b", preceding, re.I):
                    flag(
                        location,
                        "merged_step_operations",
                        f"Walkthrough '{_name(block)}' step {index} joins operations "
                        f"in '{step.action}'. Compare with the source pages. Split "
                        "separate operations into one step per operation and keep every "
                        "state in this walkthrough; never merge to shorten it. One "
                        "atomic action touching several items stays one step.",
                    )
                    break
        reasons = Counter(
            " ".join(
                re.sub(
                    r"^[a-z][\w-]*(?:\s+\d+)?\b",
                    "<item>",
                    re.sub(r"\\[()\[\]]|\$+", "", step.why).casefold(),
                )
                .casefold()
                .split()
            )
            for step in steps
        )
        for count in reasons.values():
            if count >= 3:
                flag(
                    location,
                    "repeated_step_reason",
                    f"Walkthrough '{_name(block)}' gives the same reason on {count} "
                    "steps, allowing for renamed subjects. Check whether the step's own "
                    "facts and working justify its rule. Keep shared wording when that "
                    "evidence is shown; otherwise supply the missing reasoning.",
                )
        if isinstance(block.stage, GraphStage):
            nodes = {node.key for node in block.stage.nodes}
            for index, (previous, current) in enumerate(pairwise(steps), start=2):
                visible_before = (
                    nodes if previous.visible_nodes is None else set(previous.visible_nodes)
                )
                visible_now = nodes if current.visible_nodes is None else set(current.visible_nodes)
                dropped = sorted(
                    previous.node_values.keys()
                    & visible_before
                    & visible_now - current.node_values.keys()
                )
                if dropped:
                    flag(
                        location,
                        "dropped_node_value",
                        f"Walkthrough '{_name(block)}' step {index} drops the values of "
                        f"{', '.join(dropped)}. Each step lists the value of every "
                        "visible node, including unchanged ones.",
                    )


def _derivation_flags(item: str, blocks: tuple[Block, ...], flag: Flag) -> None:
    """Derivation lines with nothing to align on, or listing several statements."""
    derived = [
        line.latex
        for block in blocks
        if block.kind == "derivation"
        for group in block.groups
        for line in group.lines
    ]
    # A line listing several statements ("N=4,\quad M=1") is no transformation the app can
    # align; a line without a top-level relation has nothing to align on.
    listed = [latex for latex in derived if len(formula_parts(latex)) > 1]
    unaligned = [latex for latex in derived if latex not in listed and not split_relation(latex)[1]]
    if unaligned:
        flag(
            item,
            "unaligned_line",
            f"{len(unaligned)} derivation line(s) have no relation to align on, such as "
            f"'{unaligned[0][:60]}'. Write the relation (\\(x = \\dots\\)) or join the line to "
            "the one it continues.",
        )
    if listed:
        flag(
            item,
            "listed_derivation_line",
            f"{len(listed)} derivation line(s) list several statements, such as "
            f"'{listed[0][:60]}'. Give each line one transformation; put givens one per "
            "line or in the text before the derivation.",
        )


def _code_problem(code: str, language: str) -> str | None:
    """Why a listing does not read as code a programmer wrote, or None when it does."""
    lines = code.splitlines()
    longest = max((len(line) for line in lines), default=0)
    plain = language.lower() in PLAIN_LANGUAGES and bool(CODE_SYNTAX.search(code))
    crowded = any(_crowded(line) for line in lines) or _unindented(lines) or _unspaced(lines)
    if not (longest > CODE_LINE_CHARS or plain or crowded):
        return None
    return (
        "Code is squeezed into summary lines"
        + (f" up to {longest} characters" if longest > CODE_LINE_CHARS else "")
        + (" typed as plain text" if plain else "")
        + (
            " crowded together (several statements on a line, no indentation, "
            "or no blank line between declarations)"
            if crowded
            else ""
        )
        + ". Write the code as a programmer would in its language: one statement "
        "per line, indented blocks, a blank line between methods, meaningful "
        "names, and let each walkthrough step point at the lines it explains."
    )


def _code_flags(item: str, blocks: tuple[Block, ...], flag: Flag) -> None:
    """Code squeezed into summary lines instead of written as a programmer would."""
    for code in _code_blocks(blocks):
        if problem := _code_problem(code.code, code.language):
            flag(item, "compressed_code", problem)


def _list_flags(location: str, block: Block, flag: Flag) -> None:
    """A long mixed list, labelled lines run together, or members listed inside a sentence."""
    if isinstance(block, TextBlock) and (
        len(block.points) >= LIST_POINTS and sum(map(len, block.points)) > LIST_CHARS
    ):
        flag(
            location,
            "long_list",
            f"{len(block.points)} points in one list mix several kinds of idea. Group them "
            "under short labelled parts (such as idea, structure, strengths, limits, "
            "example), or put parallel facts in a table, so each point has its place.",
        )
    listed = [
        found.group(0)
        for paragraph in getattr(block, "paragraphs", ())
        if isinstance(block, TextBlock) and (found := INLINE_LIST.search(paragraph))
    ]
    if any(
        len(INLINE_STEPS.findall(paragraph)) >= 3
        for paragraph in getattr(block, "paragraphs", ())
        if isinstance(block, TextBlock)
    ):
        flag(
            location,
            "inline_steps",
            "Labelled lines run together in one paragraph; give each its own line, as a "
            "list, a derivation or a formula.",
        )
    if listed:
        flag(
            location,
            "inline_list",
            f"Members run together in a sentence: '{listed[0][:90]}'; give them as a list "
            "or table the student can scan.",
        )


def _prose_block_flags(location: str, block: Block, flag: Flag) -> None:
    """A worked case, calculation or long section told as prose."""
    if not isinstance(block, TextBlock):
        return
    if case := next((p for p in block.paragraphs if WORKED_CASE.match(p)), None):
        flag(
            location,
            "example_in_prose",
            f"'{_name(block)}': a worked case told as prose ('{case[:60]}'); give it as "
            "an example (given, working, result), a table or a walkthrough.",
        )
    words = sum(len(part.split()) for part in block.paragraphs)
    if words > SECTION_WORDS or len(block.paragraphs) > 2:
        flag(
            location,
            "long_section",
            f"'{_name(block)}': {words} words of prose in {len(block.paragraphs)} "
            "paragraph(s). Check whether it holds more than one idea; a hard idea reads "
            "better as short numbered steps.",
        )
    calculation = next((part for part in block.paragraphs if part.count("=") >= 2), None)
    if calculation is not None:
        flag(
            location,
            "prose_calculation",
            f"'{_name(block)}': a chain of calculations inside a sentence. Give each "
            "computed value as its own step: what is computed, the expression, the result.",
        )
    dense = [
        (len(part.split()), _sentences(part))
        for part in block.paragraphs
        if len(part.split()) > PARAGRAPH_WORDS
        or (_sentences(part) > PARAGRAPH_SENTENCES and len(part.split()) > RUN_ON_WORDS)
    ]
    if dense:
        words, sentences = dense[0]
        flag(
            location,
            "dense_paragraph",
            f"'{_name(block)}': {words} words, {sentences} sentences. Keep one or two "
            "framing sentences; give a procedure as labelled steps, conditions as points "
            "and cases as a table.",
        )


def _unworked_flags(item: str, blocks: tuple[Block, ...], flag: Flag) -> None:
    """A computed result stated in a section that shows no working."""
    for section, members in _sections(blocks):
        if any(stepped(block) or block.kind in {"code", "derivation"} for block in members):
            continue
        results = [
            found
            for block in members
            if isinstance(block, TextBlock)
            for text in (*block.paragraphs, *block.steps, *block.points)
            for found in UNWORKED_RESULT.findall(text)
        ]
        if results:
            flag(
                f"{item}/{section}",
                "unworked_result",
                f"'\\({results[0]}\\)' states a computed result with no working in its "
                "section. Show how it is reached: a derivation or a walkthrough.",
            )


def _drawing_flags(location: str, block: Block, flag: Flag) -> None:
    """One frame of a process drawn as a static diagram."""
    frame = block.frames[0] if isinstance(block, DiagramBlock) else None
    if frame and len(block.frames) == 1 and (frame.visited or frame.frontier or frame.state):
        flag(
            location,
            "single_frame_diagram",
            f"'{_name(block)}' shows one moment of a process. If students must follow "
            "how it gets there, step through it as a walkthrough.",
        )


def _table_kind_flags(location: str, block: Block, flag: Flag) -> None:
    """A graph listed as table rows, or a table whose headers name nothing."""
    if graph_as_table(block):
        flag(
            location,
            "graph_as_table",
            f"'{_name(block)}' lists a graph's edges as rows. Draw the graph as a "
            '`diagram` (`layout: "tree"` for a tree) with the costs on its edges, and '
            "run any search on that drawing in a walkthrough with the frontier as a "
            "state row.",
        )
    if generic_table(block):
        flag(
            location,
            "generic_table",
            "A table's headers or caption only say 'Feature', 'Information', 'Case' "
            "and the like; name what each column holds, or show the context another "
            "way.",
        )


def _prose_text_flags(value: JsonValue, item: str, flag: Flag, *, plain: bool = True) -> None:
    """Rendered text that types maths, spells out an object or copies an exemplar."""
    typed: dict[str, list[str]] = {}
    identities: dict[str, list[str]] = {}
    described: dict[str, list[str]] = {}
    tall: dict[str, list[str]] = {}
    copied: dict[str, list[str]] = {}
    marked: dict[str, list[str]] = {}
    if plain:
        for owner, text in _prose(value, item, notation=True):
            if found := _typed_math(text):
                typed.setdefault(owner, []).append(found[0])
    for owner, text in _prose(value, item):
        if bold := MARKDOWN_BOLD.search(CODE_OR_MATH.sub("", text)):
            marked.setdefault(owner, []).append(bold[0])
        if reused := _long_sentences(text) & _exemplar_sentences():
            copied.setdefault(owner, []).extend(sorted(reused))
        if spelled := DESCRIBED_OBJECT.search(text):
            described.setdefault(owner, []).append(spelled[0])
        for expression in INLINE_SPANS.finditer(text):
            latex = expression[1] or ""
            letters = set(re.findall(r"(?<![\\A-Za-z])[A-Za-z](?![A-Za-z])", latex))
            if "=" in latex and len(letters) >= IDENTITY_SYMBOLS:
                identities.setdefault(owner, []).append(latex[:60])
            for matrix in INLINE_MATRIX.finditer(latex):
                rows = [row for row in re.split(r"\\\\", matrix[2]) if row.strip()]
                columns = max(row.count("&") + 1 for row in rows) if rows else 0
                if len(rows) > INLINE_MATRIX_ROWS or columns > INLINE_MATRIX_COLUMNS:
                    tall.setdefault(owner, []).append(f"{len(rows)}x{columns}")
    for owner, samples in identities.items():
        flag(
            owner,
            "unexplained_identity",
            f"{len(samples)} general identity(ies) with several symbols inside a sentence, "
            f"such as '\\({samples[0]}\\)'. Say what each symbol stands for where it is "
            "used, show the worked case first, then give the identity as a formula block "
            "with its symbols and conditions.",
        )
    for owner, samples in described.items():
        flag(
            owner,
            "described_object",
            f"{len(samples)} text(s) spell out an object instead of showing it, such as "
            f"'{samples[0]}'. Show the matrix, vector, table or graph itself and let the "
            "text say what to notice in it.",
        )
    for owner, samples in tall.items():
        flag(
            owner,
            "tall_inline_math",
            f"{len(samples)} inline matrix or vector(s) of size {samples[0]} inside a "
            "sentence; set anything larger than a 2x2 matrix or a three-entry column as a "
            "formula block.",
        )
    for owner, samples in marked.items():
        flag(
            owner,
            "markdown_markup",
            f"{len(samples)} text(s) keep Markdown bold such as '{samples[0]}', which the "
            "app shows as asterisks. Drop the markers and keep the words.",
        )
    for owner, samples in copied.items():
        flag(
            owner,
            "exemplar_copy",
            f"{len(samples)} sentence(s) copied from a bundled exemplar, such as "
            f"'{samples[0]}'. Exemplars show a shape; write the course's own sentences "
            "from its sources.",
        )
    for owner, samples in typed.items() if plain else ():
        flag(
            owner,
            "plain_math",
            f"{len(samples)} text(s) type mathematics as plain characters or words, such "
            f"as '{samples[0]}'. Write every symbol, variable and formula as inline LaTeX: "
            r"\(P(A \mid B)\), \(\gamma\), \(V = 3\).",
        )


def _block_flags(
    item: str, blocks: tuple[Block, ...], flag: Flag, *, released: bool = False
) -> None:
    """The shared block checks on one list of blocks of an exercise or Exam item.

    A released statement keeps its sheet's wording, so only its representation is checked.
    """
    _code_flags(item, blocks, flag)
    for index, block in enumerate(blocks):
        _list_flags(f"{item}#{index}", block, flag)
        _table_kind_flags(f"{item}#{index}", block, flag)
    if released:
        return
    _derivation_flags(item, blocks, flag)
    _unworked_flags(item, blocks, flag)
    for index, run, section in prose_runs(blocks):
        flag(
            f"{item}#{index}",
            "prose_run",
            f"'{section}': {run} paragraphs in a row. Keep the sentence that leads in, "
            "then show the rest as points, numbered steps, an example, a table or a "
            "figure; restructure, do not cut ideas.",
        )
    for index, block in enumerate(blocks):
        named = f"{item}/{block.key or _name(block)}"
        _trace_table_flag(named, block, flag)
        _drawing_flags(named, block, flag)
        if isinstance(block, WalkthroughBlock):
            _walkthrough_flags(named, block, flag)
        _prose_block_flags(f"{item}#{index}", block, flag)


def block_lists(value: object, path: str = "") -> Iterator[tuple[str, tuple[Block, ...]]]:
    """Every list of content blocks inside an item, with its path; blocks are not entered."""
    if isinstance(value, Sourced):
        return
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            yield from block_lists(getattr(value, name), f"{path}/{name}" if path else name)
    elif isinstance(value, tuple):
        entries = cast(tuple[object, ...], value)
        if entries and all(isinstance(entry, Sourced) for entry in entries):
            yield path, cast(tuple[Block, ...], entries)
            return
        for index, entry in enumerate(entries):
            key = getattr(entry, "key", None)
            yield from block_lists(entry, f"{path}/{key if isinstance(key, str) else index}")


def _check_owners(value: object, path: str = "") -> Iterator[tuple[str, BaseModel]]:
    """Every step or item inside an item that carries a check, with its path."""
    if isinstance(value, Sourced):
        return
    if isinstance(value, BaseModel):
        if isinstance(getattr(value, "check", None), BaseModel):
            yield path, value
        for name in type(value).model_fields:
            yield from _check_owners(getattr(value, name), f"{path}/{name}" if path else name)
    elif isinstance(value, tuple):
        for index, entry in enumerate(cast(tuple[object, ...], value)):
            key = getattr(entry, "key", None)
            yield from _check_owners(entry, f"{path}/{key if isinstance(key, str) else index}")


# Checks whose answer is worked out, so a guide step's Compare shows that working.
WORKED_CHECKS = frozenset({"numeric", "table", "graph", "plot"})
# A part guided by one step whose working runs this many operations asks for a ruling.
SINGLE_STEP_OPERATIONS = 5


def _operations(blocks: tuple[Block, ...]) -> int:
    """How many operations a working shows: derivation lines and walkthrough steps."""
    return sum(
        sum(len(group.lines) for group in block.groups)
        if isinstance(block, DerivationBlock)
        else len(block.steps)
        if isinstance(block, WalkthroughBlock)
        else 0
        for block in blocks
    )


# A rendered block or check that shows code, in a dumped item.
CODE_MARKERS = (
    '"kind": "code"',
    '"kind": "files"',
    '"format": "code"',
    '"solution_code"',
    '"code": [{"path"',
)


def programming_sources(root: Path | None, *, state: StudyState | None = None) -> frozenset[str]:
    """Source keys of programming exercises, whose parts are answered in code."""
    if state is None:
        if root is None or not private_path(root, "state.json").is_file():
            return frozenset()
        state = load_state(root)
    artemis = {binding.key for binding in state.course.bindings if binding.provider == "artemis"}
    return frozenset(
        item.resource.key
        for item in state.resources
        if item.resource.binding in artemis and item.resource.kind == "exercise"
    )


def code_answer_flags(
    exercise: Exercise, programming: frozenset[str]
) -> list[dict[str, JsonValue]]:
    """A part of a programming exercise whose Solution and guide show no code at all."""
    if not programming & {source.key for source in exercise.sources}:
        return []
    flags: list[dict[str, JsonValue]] = []
    labels = exercise.parts or (None,)
    for label, answer in zip(labels, exercise.solution.answers, strict=False):
        shown = [answer, *(step for step in exercise.steps if step.part == label)]
        dumped = json.dumps([value.model_dump(mode="json") for value in shown])
        if not any(marker in dumped for marker in CODE_MARKERS):
            flags.append(
                {
                    "item": f"{exercise.key}/{label}" if label else exercise.key,
                    "flag": "answer_without_code",
                    "detail": f"Part {label or ''} of a programming exercise is answered in "
                    "words only. Its Solution is the code, and its guide writes that code into the "
                    "exercise's project files (`step-code`).",
                }
            )
    return flags


def project_flags(exercise: Exercise, programming: frozenset[str]) -> list[dict[str, JsonValue]]:
    """A coding exercise works in one project: each code step writes into an editable file,
    and each editable file has a solved version that its steps point into."""
    flags: list[dict[str, JsonValue]] = []

    def flag(location: str, kind: str, detail: str) -> None:
        flags.append({"item": location, "flag": kind, "detail": detail})

    block = next((item for item in exercise.statement if item.kind == "files"), None)
    files = {item.path: item for item in block.files} if block else {}
    written: set[str] = set()
    for step in exercise.steps:
        check = step.check
        if not (check and check.kind == "self_check" and check.format == "code"):
            continue
        location = f"{exercise.key}/steps/{step.key}"
        if not check.file:
            flag(
                location,
                "code_step_without_project",
                "This code step opens its own editor. Put the exercise's files in one `files` "
                "block and let the step write into its editable file with `file`.",
            )
            continue
        written.add(check.file)
        for ref in check.solution_code:
            first, last = line_span(ref.lines)
            source = files[ref.path]
            if source.solution is None or not any(
                start <= last and end >= first
                for start, end in changed_lines(source.code, source.solution)
            ):
                flag(
                    location,
                    "solved_lines_unchanged",
                    f"Lines {ref.lines} of the solved {ref.path} are the same as the starter. "
                    "Point at the lines this step writes.",
                )
    for path, item in files.items():
        if not item.editable:
            continue
        location = f"{exercise.key}/files/{path}"
        if item.solution is None:
            flag(
                location,
                "editable_without_solution",
                f"{path} is editable but has no solved version. Add `solution`: the whole file "
                "as a correct answer leaves it.",
            )
        elif item.solution == item.code:
            flag(
                location,
                "solution_unchanged",
                f"The solved {path} is the same as its starter. Solve it, or make it read-only.",
            )
        if path not in written:
            flag(
                location,
                "unwritten_editable",
                f"No step writes into {path}. Guide the work it needs, or make it read-only.",
            )
    if (
        block
        and block.origin == "rebuilt"
        and not block.rebuilt_because
        and programming & {source.key for source in exercise.sources}
    ):
        flag(
            exercise.key,
            "rebuilt_without_reason",
            "This Artemis exercise shows a project rebuilt from the statement. Read the real "
            "files with `tum-mcp study repository`, or say why not in `rebuilt_because`.",
        )
    return flags


def item_block_flags(item: str, value: BaseModel) -> list[dict[str, JsonValue]]:
    """The shared block, option and code checks on every part of one exercise or Exam item."""
    flags: list[dict[str, JsonValue]] = []

    def flag(location: str, kind: str, detail: str) -> None:
        flags.append({"item": location, "flag": kind, "detail": detail})

    for path, blocks in block_lists(value):
        _block_flags(f"{item}/{path}", blocks, flag, released=path.split("/")[0] == "statement")
    for path, owner in _check_owners(value):
        check = owner.check
        location = f"{item}/{path}"
        if check.kind == "choice" and isinstance(prompt := getattr(owner, "prompt", None), str):
            flags.extend(option_flags(location, prompt, check.options, check.correct))
        if check.kind == "self_check" and check.format == "code":
            for code in (check.model_answer, check.starter_code):
                if isinstance(code, str) and (problem := _code_problem(code, check.language or "")):
                    flag(location, "compressed_code", problem)
        if (
            isinstance(value, Exercise)
            and check.kind in WORKED_CHECKS
            and isinstance(getattr(owner, "explanation", None), str)
        ):
            flag(
                location,
                "step_without_working",
                f"A {check.kind} answer whose Compare gives one sentence of reasoning. Show the "
                "working that reaches it as blocks: a derivation, a walkthrough or proof lines, "
                "each operation with its rule.",
            )
    steps = value.steps if isinstance(value, Exercise) else ()
    for part in dict.fromkeys(step.part for step in steps):
        guide = [step for step in steps if step.part == part]
        working = guide[0].explanation if len(guide) == 1 else ""
        if not isinstance(working, str) and _operations(working) >= SINGLE_STEP_OPERATIONS:
            flag(
                f"{item}/steps/{guide[0].key}",
                "single_step_part",
                f"Part {part or ''} is guided by one step whose working runs "
                f"{_operations(working)} operations. Add a step at each of the solution's "
                "subgoals, so the student checks an intermediate result; a walkthrough stays "
                "whole in the part's last step.",
            )
    return flags


def exam_block_flags(
    exam: "ExamContent | None",
    *,
    pattern_dumps: Mapping[str, dict] | None = None,
) -> list[dict[str, JsonValue]]:
    """The shared checks on Exam patterns and forecast questions, which Study and Exercises get."""
    flags: list[dict[str, JsonValue]] = []

    def flag(location: str, kind: str, detail: str) -> None:
        flags.append({"item": location, "flag": kind, "detail": detail})

    items: list[tuple[str, BaseModel, dict | None]] = [
        *(
            (
                f"exam/pattern/{pattern.key}",
                pattern,
                pattern_dumps.get(pattern.key) if pattern_dumps is not None else None,
            )
            for pattern in (exam.patterns if exam else ())
        ),
        *(
            (
                f"exam/paper/{variant.key}/{question.key}",
                question.model_copy(
                    update={"statement": (*variant.shared(question.context), *question.statement)}
                ),
                None,
            )
            for sitting in (exam.sittings if exam else ())
            for variant in sitting.variants
            for question in variant.questions
            if question.statement
        ),
        *(
            (
                f"exam/mock/{mock.key}/{question.key}",
                question.model_copy(
                    update={"statement": (*mock.shared(question.context), *question.statement)}
                ),
                None,
            )
            for mock in (exam.mocks if exam else ())
            for question in mock.questions
        ),
    ]
    for item, value, pre_dumped in items:
        flags.extend(item_block_flags(item, value))
        dumped = pre_dumped if pre_dumped is not None else value.model_dump(mode="json")
        for path, text in _strings(dumped):
            for error in arithmetic_errors(text):
                flag(f"{item}#{path}", "arithmetic", error)
        _prose_text_flags(dumped, item, flag, plain=False)
    return flags


# A sentence about the recording instead of the subject. Attribution is right only for an
# explicit exam or course instruction, so a checker rules on each.
RECORDING_NARRATION = re.compile(
    r"\b(?:the|our) (?:lecturer|professor|instructor|speaker|recording|video|livestream)\b"
    r"|\bin this (?:part|segment|clip|recording)\b",
    re.IGNORECASE,
)
# Fields of a lecture entry that locate it rather than say anything.
LECTURE_LOCATORS = frozenset(
    {"key", "evidence", "interval", "thumbnail", "image", "sources", "pages", "passage"}
)


def lecture_flags(lectures: "LectureContent | None") -> list[dict[str, JsonValue]]:
    """The shared text checks on each lecture and on each of its notes and highlights."""
    flags: list[dict[str, JsonValue]] = []

    def flag(location: str, kind: str, detail: str) -> None:
        flags.append({"item": location, "flag": kind, "detail": detail})

    starts = {item.key: item.interval.start_s for item in lectures.evidence} if lectures else {}
    for lecture in lectures.lectures if lectures else ():
        base = f"lecture/{lecture.key}"
        moments = [highlight.interval.start_s for highlight in lecture.highlights] + [
            min(starts[key] for key in note.evidence if key in starts)
            for note in lecture.notes
            if any(key in starts for key in note.evidence)
        ]
        for index, chapter in enumerate(lecture.chapters):
            span = chapter.interval
            if not chapter.pages and not any(span.start_s <= at < span.end_s for at in moments):
                flag(
                    f"{base}#chapters[{index}]",
                    "empty_chapter",
                    f"Chapter '{chapter.title}' has no pages, notes or highlights. A chapter is a "
                    "topic the lecture teaches; a guest talk, administration, a break, the "
                    "recording's end or a topic outside the request belongs to no chapter.",
                )
        items: list[tuple[str, BaseModel | None, JsonValue]] = [
            (base, None, {"title": lecture.title, "summary": lecture.summary}),
            *(
                (
                    f"{base}/{entry.key}",
                    entry,
                    entry.model_dump(mode="json", exclude=LECTURE_LOCATORS),
                )
                for entry in lecture.entries
            ),
        ]
        for item, entry, dumped in items:
            if entry is not None:
                flags.extend(item_block_flags(item, entry))
            for path, text in _strings(dumped):
                for error in arithmetic_errors(text):
                    flag(f"{item}#{path}", "arithmetic", error)
            _prose_text_flags(dumped, item, flag)
            if words := math_words(dumped):
                flags.append(math_word_flag(item, words))
            sentences = [
                sentence
                for _, text in _prose(dumped, item)
                for sentence in re.split(r"(?<=[.!?])\s+", text)
            ]
            if meta := [s for s in sentences if META_REFERENCE.search(s)]:
                flag(
                    item,
                    "meta_reference",
                    f"{len(meta)} sentence(s) talk about the material instead of the subject, "
                    f"such as '{meta[0][:90]}'; state the idea itself.",
                )
            if narrated := [s for s in sentences if RECORDING_NARRATION.search(s)]:
                flag(
                    item,
                    "recording_narration",
                    f"{len(narrated)} sentence(s) narrate the recording, such as "
                    f"'{narrated[0][:90]}'. Keep attribution only for an explicit exam or course "
                    "instruction; otherwise state the idea directly.",
                )
            text = getattr(entry, "text", None)
            if isinstance(text, str) and (
                len(text.split()) > PARAGRAPH_WORDS
                or (_sentences(text) > PARAGRAPH_SENTENCES and len(text.split()) > RUN_ON_WORDS)
            ):
                flag(
                    item,
                    "dense_paragraph",
                    f"The note's message runs {len(text.split())} words in {_sentences(text)} "
                    "sentences. Keep the takeaway with its condition; give the working as "
                    "steps, the cases as points and an object as a block.",
                )
    return flags


# Common function words that show which language a passage is written in.
LANGUAGE_WORDS = {
    "en": frozenset("the and is are of to in that for with this on it as be by not".split()),
    "de": frozenset(
        "der die das und ist sind nicht mit ein eine den dem des zu von f\u00fcr auf wir sich wird "
        "werden auch".split()
    ),
}
LANGUAGE_NAMES = {"en": "English", "de": "German"}
LANGUAGE_MIN_WORDS = 10


def foreign_language(text: str, language: str) -> str | None:
    """The language a text is mostly written in, when it is not the expected one."""
    words = re.findall(r"[a-z\u00e4\u00f6\u00fc\u00df]+", text.lower())
    counts = {code: sum(word in found for word in words) for code, found in LANGUAGE_WORDS.items()}
    other = max((code for code in counts if code != language), key=lambda code: counts[code])
    if counts[other] >= LANGUAGE_MIN_WORDS and counts[other] > 2 * counts.get(language, 0):
        return other
    return None


def language_flags(
    languages: Mapping[str, str | None],
    content: StudyContent | None,
    exercises: ExerciseContent | None,
    exam: "ExamContent | None",
    *,
    unit_dumps: Mapping[str, dict] | None = None,
    exercise_dumps: Mapping[tuple[str, str], dict] | None = None,
    pattern_dumps: Mapping[str, dict] | None = None,
) -> list[dict[str, JsonValue]]:
    """Items written mostly in another language than their workspace's recorded language."""
    items: list[tuple[str | None, str, BaseModel, dict | None]] = [
        *(
            (
                languages.get("study"),
                unit.key,
                unit,
                unit_dumps.get(unit.key) if unit_dumps is not None else None,
            )
            for unit in (content.units if content else ())
        ),
        *(
            (
                languages.get("exercises"),
                exercise.key,
                exercise,
                exercise_dumps.get((group.key, exercise.key))
                if exercise_dumps is not None
                else None,
            )
            for group in (exercises.sets if exercises else ())
            for exercise in group.exercises
        ),
        *(
            (
                languages.get("exam"),
                f"exam/pattern/{pattern.key}",
                pattern,
                pattern_dumps.get(pattern.key) if pattern_dumps is not None else None,
            )
            for pattern in (exam.patterns if exam else ())
        ),
    ]
    flags: list[dict[str, JsonValue]] = []
    for language, item, value, pre_dumped in items:
        if language not in LANGUAGE_WORDS:
            continue
        dumped = pre_dumped if pre_dumped is not None else value.model_dump(mode="json")
        text = " ".join(part for _, part in _prose(dumped, item))
        if other := foreign_language(text, language):
            flags.append(
                {
                    "item": item,
                    "flag": "content_language",
                    "detail": f"Most of this item reads as {LANGUAGE_NAMES[other]}, but its "
                    f"workspace's language is {LANGUAGE_NAMES[language]}. Write it in "
                    f"{LANGUAGE_NAMES[language]}, translating a released statement faithfully; "
                    "list key terms in app/terms.json instead of bracketing translations.",
                }
            )
    return flags


def handbook_flags(problem: str | None) -> list[dict[str, JsonValue]]:
    """An invalid course.md frontmatter silently voids its review receipt and languages."""
    if problem is None:
        return []
    return [
        {
            "item": "course",
            "flag": "invalid_handbook",
            "detail": f"The .tum-mcp/course.md frontmatter is invalid ({problem}). Fix it; "
            "languages are two-letter codes such as en or de.",
        }
    ]


def missing_pair_flags(
    terms: TermList,
    languages: Mapping[str, str | None],
    known: tuple[str | None, str | None],
    present: Mapping[str, bool],
) -> list[dict[str, JsonValue]]:
    """A prepared workspace whose language differs from the student's or the course's, while
    the term list names no key term in two languages."""
    if terms.pairs or None in known:
        return []
    return [
        {
            "item": "course",
            "flag": "missing_pairs",
            "detail": f"The {workspace} language ({language}) differs from the student's or the "
            f"course's ({' or '.join(sorted({code for code in known if code != language}))}), "
            "but app/terms.json lists no pairs. List each key term once in both languages.",
        }
        for workspace, language in languages.items()
        if present.get(workspace) and language and any(code != language for code in known)
    ]


def term_flags(terms: TermList, *workspaces: BaseModel | None) -> list[dict[str, JsonValue]]:
    """Listed terms the build would mark nowhere, usually because the text uses a spelling the
    list does not name."""
    marker = terms.marker()
    if not marker.groups:
        return []
    for workspace in workspaces:
        if workspace is not None:
            marker.scan(workspace)
    return [
        {
            "item": "course",
            "flag": "unused_term",
            "detail": f"app/terms.json lists '{name}', but no explanatory prose uses it "
            "(headings, objectives, code and math are never marked). Add the spelling the "
            "prose uses as another form, or remove the entry.",
        }
        for name in marker.unused()
    ]


def _part_context(exercise: Exercise) -> Iterator[tuple[str | None, bool]]:
    """Check only the shared stem and this part's visible inputs before opening help."""
    statement = exercise.statement
    index = {block.key: position for position, block in enumerate(statement) if block.key}
    anchors = [
        index[exercise.part_blocks[part]] for part in exercise.parts if part in exercise.part_blocks
    ]
    if not anchors or len(anchors) != len(exercise.parts):
        yield None, has_visual(statement)
        return
    shared = statement[: min(anchors)]
    for part, start in zip(exercise.parts, anchors, strict=True):
        end = min((other for other in anchors if other > start), default=len(statement))
        yield part, has_visual((*shared, *statement[start:end]))


# A run of this many required pages that no lesson cites asks for a ruling.
UNCITED_PAGES = 5


def _page_range(locator: str) -> range | None:
    if found := re.search(r"(\d+)\s*[-\u2013]\s*(\d+)", locator):
        start, end = int(found[1]), int(found[2])
        return range(start, end + 1) if start <= end else None
    return None


def _cited(pages: str) -> set[int]:
    span = _page_range(pages)
    return set(span) if span else ({int(pages)} if pages.strip().isdigit() else set())


def uncited_page_flags(
    root: Path, content: StudyContent, flag: Flag, *, state: StudyState | None = None
) -> None:
    """A long range of a required source's pages that no lesson cites; it may be a title or
    repeated slides, so a checker rules on it (`coverage.cited_pages`)."""
    from tum_mcp.course.ledger.preparation import read_preparation
    from tum_mcp.course.project.store import load_state
    from tum_mcp.course.sources.text import cached_record

    folder = root / ".tum-mcp" / "preparation"
    scopes = sorted(folder.glob("*.json")) if folder.is_dir() else []
    if not scopes:
        return
    loaded_state = state if state is not None else load_state(root)
    hashes = {item.resource.key: item.sha256 for item in loaded_state.resources}

    def whole(source: str) -> range | None:
        """A locator without pages covers the whole document, when its text is cached."""
        record = cached_record(root, hashes[source]) if hashes.get(source) else None
        return range(1, len(record.pages) + 1) if record and record.kind == "pdf" else None

    for path in scopes:
        scope = read_preparation(root, path.stem)
        if scope is None or "study" not in scope.workspaces:
            continue
        for candidate in scope.inventory:
            if candidate.disposition != "required":
                continue
            span = _page_range(candidate.locator) or whole(candidate.source)
            citing = {
                unit.key: sum(1 for b in unit.blocks if b.sources[:1] == (candidate.source,))
                for unit in content.units
                if candidate.source in {s.key for s in unit.sources}
            }
            if span is None or not citing:
                continue
            cited = {
                page
                for unit in content.units
                for block in unit.blocks
                if block.pages and block.sources[:1] == (candidate.source,)
                for page in _cited(block.pages)
            }
            run: list[int] = []
            for page in [*span, span.stop]:
                if page in span and page not in cited:
                    run.append(page)
                    continue
                if len(run) >= UNCITED_PAGES:
                    home = max(citing, key=lambda key: citing[key])
                    flag(
                        f"study/{home}",
                        "uncited_pages",
                        f"Pages {run[0]}-{run[-1]} of {candidate.source} ({candidate.locator}), "
                        "which the preparation requires, are cited by no lesson. Teach their "
                        "points, or rule why they are left out (a title or repeated slides).",
                    )
                run = []


def _text_block_prose(blocks: tuple[Block, ...]) -> Iterator[str]:
    for block in blocks:
        if isinstance(block, TextBlock):
            yield from (*block.paragraphs, *block.steps, *block.points)


def _exercise_prose(exercise: Exercise) -> Iterator[tuple[str, Iterator[str]]]:
    yield "statement", _text_block_prose(exercise.statement)
    for step in exercise.steps:
        yield f"guide {step.key} prompt", iter((step.prompt,))
        yield f"guide {step.key} hint", iter(step.hints)
        yield f"guide {step.key} blocks", _text_block_prose(step.blocks)
        working = step.explanation
        yield (
            f"guide {step.key} explanation",
            (iter((working,)) if isinstance(working, str) else _text_block_prose(working)),
        )
        if step.check and step.check.kind == "self_check":
            answer = step.check.model_answer
            if isinstance(answer, tuple):
                yield f"guide {step.key} self-check", _text_block_prose(answer)
            elif isinstance(answer, str):
                yield f"guide {step.key} self-check", iter((answer,))
    yield "solution", _text_block_prose(exercise.solution.blocks)


def _practice_context(question: Question) -> str | None:
    """Catch dangling choices and missing setups visible without reading the answers."""
    if re.search(
        r"\b(?:as in|from|using|refer to|see|recall|given in) (?:the )?"
        r"(?:previous|preceding|last) (?:question|exercise|problem|item)\b",
        question.prompt,
        re.I,
    ):
        return "Repeat the needed givens here. Revision can present this question first."
    # A diagram, caption or passage may carry the comparison. A grid's accessibility
    # description is not printed, so only its visible labels and cells count here.

    grids = [
        grid for block in question.blocks if isinstance(block, GridBlock) for grid in block.grids
    ]
    visible = " ".join(
        [
            question.prompt,
            *(
                text
                for block in question.blocks
                if not isinstance(block, GridBlock)
                for text in (
                    block.title,
                    getattr(block, "caption", None),
                    *getattr(block, "paragraphs", ()),
                )
                if text
            ),
            *(grid.label or "" for grid in grids),
            *(cell for grid in grids for row in grid.cells for cell in row),
            *(label for grid in grids for label in (*grid.row_labels, *grid.col_labels)),
        ]
    )
    alternatives = {
        opt.text.split()[0].rstrip(":,.").casefold() for opt in question.options if opt.text.strip()
    }
    if (
        {"either", "neither"} <= alternatives
        and not re.search(
            r"\b(?:or|versus|vs|between|compare)\b|\band\b(?!\s+why\b)", visible, re.I
        )
        and len(grids) < 2
    ):
        return "Name both alternatives before offering either or neither."
    if (
        re.search(
            r"\bwhich (?:search|algorithm|strategy|method|approach)\b.*\bthis puzzle\b",
            question.prompt,
            re.I,
        )
        and len(grids) == 1
        and not re.search(
            r"\b(?:goal|target|reach|solve|slide|move|moves|allowed|must)\b", visible, re.I
        )
    ):
        return "State the start, legal moves, goal and criterion for choosing a method."
    return None


def quality_flags(
    content: StudyContent | None,
    exercises: ExerciseContent | None,
    *,
    focus_key: str | None = None,
    root: Path | None = None,
    unit_dumps: Mapping[str, dict] | None = None,
    exercise_dumps: Mapping[tuple[str, str], dict] | None = None,
    plans: dict[str, "Plan | None"] | None = None,
    state: StudyState | None = None,
) -> list[dict[str, JsonValue]]:
    """Item-local checks may be scoped. Preserve earlier introductions and course statistics."""
    flags: list[dict[str, JsonValue]] = []

    def flag(item: str, kind: str, detail: str) -> None:
        flags.append({"item": item, "flag": kind, "detail": detail})

    units = content.units if content else ()
    programming = (
        programming_sources(root, state=state) if exercises and exercises.sets else frozenset()
    )
    sizes = [len(unit.blocks) for unit in units]
    median = statistics.median(sizes) if sizes else 0
    if len(units) >= FLAT_OUTLINE_UNITS and not any(unit.path for unit in units):
        flag(
            "outline",
            "flat_outline",
            f"{len(units)} units in one flat list; give each a `path` such as its lecture, "
            "week or topic so the outline folds them into groups.",
        )
    seen_symbols: set[str] = set()
    seen_terms: set[str] = set()
    dumped_units: dict[str, dict] = {}
    dumped_exercises: dict[tuple[str, str], dict] = {}
    for unit in units:
        dumped_unit = (
            unit_dumps[unit.key]
            if unit_dumps is not None and unit.key in unit_dumps
            else unit.model_dump(mode="json")
        )
        # Empty placeholders preserve original arithmetic paths and item indices.
        opening, symbols, terms = _opening(unit.blocks, seen_symbols, seen_terms)
        seen_symbols |= symbols
        seen_terms |= terms
        if focus_key is not None and unit.key != focus_key:
            dumped_units[unit.key] = {}
            continue
        dumped_units[unit.key] = dumped_unit
        if root is not None:
            plan_key = f"study/{unit.key}"
            if plans is not None:
                if plan_key not in plans:
                    plans[plan_key] = read_plan(root, plan_key)
                plan = plans[plan_key]
            else:
                plan = read_plan(root, plan_key)
            if plan is not None:
                flags.extend(example_state_flags(plan, dumped_unit))
        flags.extend(variable_flags(unit.key, dumped_unit))
        flags.extend(visual_state_flags(unit.key, dumped_unit))
        if len(opening) >= OPENING_NEW_IDEAS:
            flag(
                unit.key,
                "dense_introduction",
                f"The opening introduces {', '.join(opening[:6])} before any picture, example "
                "or worked case. Check whether a first-time reader learns what the idea describes, "
                "why it matters and how it ties to what they know before its parts are named.",
            )
        drawings: dict[str, list[str]] = {}
        stage_by_index: dict[int, str] = {}
        for index, block in enumerate(unit.blocks):
            if isinstance(block, WalkthroughBlock) and block.stage is not None:
                drawn = _stage_content(block.stage)
                stage_by_index[index] = drawn
                drawings.setdefault(drawn, []).append(block.key or block.title or "untitled")
        for repeated in (keys for keys in drawings.values() if len(keys) > 1):
            flag(
                unit.key,
                "repeated_example",
                f"Walkthroughs {', '.join(repeated)} use the same teaching object. Check what "
                "each adds. Keep distinct source demonstrations or methods that teach different "
                "decisions; combine a contrast as a variant when it fits one explanation.",
            )
        if unit.blocks:
            first = unit.blocks[0]
            if first.kind not in {"text", "definition"} and not first.title:
                flag(
                    unit.key,
                    "untitled_opening",
                    f"The lesson opens with the untitled block '{_name(first)}'. Open with the "
                    "titled section it belongs to if the opening lacks context. A self-contained "
                    "opening whose purpose is already clear can stay.",
                )
        for index, block in enumerate(unit.blocks):
            location = f"{unit.key}/{block.key or _name(block)}"
            previous = unit.blocks[index - 1] if index else None
            if (
                previous is not None
                and index in stage_by_index
                and (index - 1) in stage_by_index
                and stage_by_index[index] == stage_by_index[index - 1]
            ):
                flag(
                    location,
                    "duplicate_stage",
                    f"Consecutive walkthroughs '{_name(previous)}' and '{_name(block)}' "
                    "repeat the same stage drawing and reset step numbering. If they continue "
                    "one run, derivation, proof, simulation or case history, this must be fixed: "
                    "keep the complete process in one walkthrough, with phases grouped by "
                    "`subgoal`. Separate blocks are valid for different inputs or decisions, "
                    "such as a before/after contrast; judge the actual working, not the titles.",
                )
            _trace_table_flag(location, block, flag)
            if (
                drawings
                and block.kind in MARKS
                and not (isinstance(block, DiagramBlock) and len(block.frames) > 1)
            ):
                if _stage_content(block) in drawings:
                    flag(
                        location,
                        "duplicate_stage",
                        f"Block '{_name(block)}' repeats a walkthrough's teaching object. "
                        "Use the walkthrough's first step when the copy adds nothing. Keep a "
                        "separate reference or comparison when it serves a distinct learning need.",
                    )
            if isinstance(block, WalkthroughBlock):
                _walkthrough_flags(location, block, flag)
            if isinstance(block, DefinitionBlock) and block.title and block.title != block.term:
                flag(
                    location,
                    "definition_title_unshown",
                    f"Definition '{block.term}' has the title '{block.title}', which Study does "
                    "not show: a definition shows its term and continues the section above. If "
                    "the title is meant to head a new section, put it on the text block that "
                    "opens that section; otherwise give the definition its term as its title.",
                )
            # Each run on its own: a variant is a second trace over the same stage.
            long_runs = (
                [
                    run
                    for run in (block.steps, *((block.variant.steps,) if block.variant else ()))
                    if len(run) >= TRACE_STEPS and not _shows_instance(block, run)
                ]
                if isinstance(block, WalkthroughBlock)
                else []
            )
            if long_runs and not _instance_before(unit.blocks[:index]):
                flag(
                    location,
                    "trace_without_inputs",
                    f"'{_name(block)}' runs {max(map(len, long_runs))} steps, and nothing in its "
                    "section before step 1 draws an instance. Check whether the student can see "
                    "what it works on; if not, show it right before the trace with every "
                    "quantity the first step uses: a table for a task set or values, a diagram "
                    "for a graph or map, or a walkthrough stage that shows it from step 1.",
                )
        worked = any(
            block.kind == "derivation"
            or (
                isinstance(block, TextBlock)
                and any(
                    "=" in step and re.search(r"\d", step) for step in (*block.steps, *block.points)
                )
            )
            for block in unit.blocks
        )
        if worked and not any(block.kind == "formula" for block in unit.blocks):
            flag(
                unit.key,
                "example_without_rule",
                "The lesson works numbers through but has no formula block. Check whether the "
                "topic has a reusable rule; if so, state it with its symbols and conditions and "
                "apply it once more to different numbers.",
            )
        _derivation_flags(unit.key, unit.blocks, flag)
        if len(unit.blocks) < median / 2:
            flag(
                unit.key,
                "thin_unit",
                f"{len(unit.blocks)} sections against a course median of {median:g}; check "
                "every outcome of its source is taught.",
            )
        words = _words(dumped_unit["blocks"])
        if words < WORDS_PER_MINUTE * unit.minutes:
            flag(
                unit.key,
                "thin_for_minutes",
                f"{words} words of teaching prose and maths (code and drawings not counted) "
                f"for {unit.minutes} stated minutes, under {WORDS_PER_MINUTE} a minute. A count "
                "is a signal, not a verdict: check that each objective's definition and rule "
                "are written out, or correct the stated minutes.",
            )
        if unit.minutes > LONG_LESSON_MINUTES:
            flag(
                unit.key,
                "long_lesson",
                f"{unit.minutes} stated minutes, over {LONG_LESSON_MINUTES}. A duration is a "
                "signal, not a verdict: check whether the lesson holds more than one topic, or "
                "correct the stated minutes.",
            )
        summary = _normalized(unit.summary)
        if any(_normalized(objective.text) == summary for objective in unit.objectives):
            flag(
                unit.key,
                "summary_repeats_objective",
                "The summary repeats an objective word for word; let it state the question the "
                "unit answers.",
            )
        if not has_visual(unit.blocks):
            flag(unit.key, "no_visual", "No diagram, table, formula, code or plot in the lesson.")
        for question in unit.questions:
            if missing := _practice_context(question):
                flag(f"{unit.key}/{question.key}", "practice_context", missing)
            carried = tuple(block for block in question.blocks if not _sentence_table(block))
            if not has_visual(carried):
                wrapped = (
                    " A one-row table of sentences is prose, not data."
                    if len(carried) < len(question.blocks)
                    else ""
                )
                flag(
                    f"{unit.key}/{question.key}",
                    "text_only_question",
                    "The question has no code, diagram, table, formula or plot carrying its "
                    f"context. Reframe it around a useful case, not a decorative picture.{wrapped}",
                )
        definitions = sum(block.kind == "definition" for block in unit.blocks)
        if definitions > 5:
            flag(
                unit.key,
                "many_terms",
                f"{definitions} definitions in one lesson; check whether it holds more than one "
                "topic.",
            )
        _code_flags(unit.key, unit.blocks, flag)
        for index, block in enumerate(unit.blocks):
            _list_flags(f"{unit.key}#{index}", block, flag)
        reading_blocks = (*unit.blocks, *(block for item in unit.explore for block in item.blocks))
        passages = [
            *((f"{unit.key}#{index}", block) for index, block in enumerate(unit.blocks)),
            *(
                (f"{unit.key}/explore/{item.key}#{index}", block)
                for item in unit.explore
                for index, block in enumerate(item.blocks)
            ),
        ]
        for blocks, prefix in (
            (unit.blocks, unit.key),
            *((item.blocks, f"{unit.key}/explore/{item.key}") for item in unit.explore),
        ):
            for index, run, section in prose_runs(blocks):
                flag(
                    f"{prefix}#{index}",
                    "prose_run",
                    f"'{section}': {run} paragraphs in a row. Keep the sentence that leads in, "
                    "then show the rest as points, numbered steps, an example, a table or a "
                    "figure; restructure, do not cut ideas.",
                )
        for location, block in passages:
            _prose_block_flags(location, block, flag)
        # A procedure is traced when it is stepped through, each step with what it does.
        traced = any(stepped(block) for block in unit.blocks)
        if not traced and any(TRACE_VERBS.search(item.text) for item in unit.objectives):
            if any(isinstance(block, TableBlock) for block in unit.blocks):
                flag(
                    unit.key,
                    "static_trace",
                    "An objective asks students to trace a procedure, but the lesson shows it only "
                    "as a finished table. Step through it with a walkthrough so each step says "
                    "what is done and why.",
                )
            else:
                flag(
                    unit.key,
                    "untraced_procedure",
                    "An objective asks students to trace or apply a procedure, but the lesson has "
                    "no walkthrough, stepped diagram or code walkthrough.",
                )
        _unworked_flags(unit.key, unit.blocks, flag)
        for block in unit.blocks:
            _drawing_flags(f"{unit.key}/{block.key or _name(block)}", block, flag)
        narrated = [
            sentence
            for block in reading_blocks
            if isinstance(block, TextBlock)
            for paragraph in (*block.paragraphs, *block.steps, *block.points)
            for sentence in re.split(r"(?<=[.!?])\s+", paragraph)
            if META_REFERENCE.search(sentence)
        ]
        if narrated:
            flag(
                unit.key,
                "meta_reference",
                f"{len(narrated)} sentence(s) talk about the material instead of the subject, "
                f"such as '{narrated[0][:90]}'; state the idea itself.",
            )
        nominal = [
            sentence
            for block in reading_blocks
            if isinstance(block, TextBlock)
            for paragraph in (*block.paragraphs, *block.steps, *block.points)
            for sentence in re.split(r"(?<=[.!?])\s+", paragraph)
            if NOMINALISATION.search(sentence)
        ]
        if nominal:
            flag(
                unit.key,
                "nominalisation",
                f"{len(nominal)} sentence(s) hide the action in a noun, such as "
                f"'{nominal[0][:90]}'; use the verb ('compute', not 'perform the computation of').",
            )
        cited = [
            block.title
            for block in (*reading_blocks, *(b for q in unit.questions for b in q.blocks))
            if isinstance(getattr(block, "title", None), str) and TITLE_CITATION.search(block.title)
        ]
        if cited:
            flag(
                unit.key,
                "citation_in_title",
                f"{len(cited)} title(s) carry a slide or page number, such as '{cited[0]}'; move "
                "it to the block's pages so the citation opens there.",
            )
        for question in unit.questions:
            words = len(question.prompt.split()) + sum(
                len(option.text.split()) for option in question.options
            )
            rows = max(
                (len(b.rows) for b in question.blocks if isinstance(b, TableBlock)), default=0
            )
            if len(question.blocks) > 1 or words > QUESTION_WORDS or rows > QUESTION_TABLE_ROWS:
                flag(
                    f"{unit.key}/{question.key}",
                    "long_question",
                    f"{len(question.blocks)} context block(s), {rows} table rows and {words} "
                    "words of prompt and options may split attention. Keep needed givens "
                    "together and remove repetition; do not cut teaching to meet a word count.",
                )
            prompt = question.prompt.casefold()
            for block in question.blocks:
                if not isinstance(block, TableBlock):
                    continue
                cells = [
                    cell.strip().casefold() for row in block.rows for cell in row if cell.strip()
                ]
                if cells and all(
                    re.search(r"(?<!\w)" + re.escape(cell) + r"(?!\w)", prompt) for cell in cells
                ):
                    flag(
                        f"{unit.key}/{question.key}",
                        "restated_context",
                        f"'{_name(block)}' repeats what the prompt already says; keep the data in "
                        "one place, or drop the table if the question is simple.",
                    )
            for option in question.options:
                if option.key != question.correct and len(option.feedback.split()) < 5:
                    flag(
                        f"{unit.key}/{question.key}",
                        "thin_feedback",
                        f"Option '{option.key}' feedback does not name the mistake behind it.",
                    )
                    break
            wrong = [
                " ".join(option.feedback.casefold().split())
                for option in question.options
                if option.key != question.correct
            ]
            explanation = " ".join(question.explanation.casefold().split())
            if len(set(wrong)) < len(wrong) or (
                explanation and any(explanation in feedback for feedback in wrong)
            ):
                flag(
                    f"{unit.key}/{question.key}",
                    "repeated_feedback",
                    "Wrong options share one feedback or repeat the explanation shown after "
                    "Check; name the mistake behind each option.",
                )
            if question.correct is not None:
                flags.extend(
                    option_flags(
                        f"{unit.key}/{question.key}",
                        question.prompt,
                        question.options,
                        question.correct,
                    )
                )
        for location, block in (
            *((f"{unit.key}#{i}", block) for i, block in enumerate(unit.blocks)),
            *(
                (f"{unit.key}/{question.key}", block)
                for question in unit.questions
                for block in question.blocks
            ),
        ):
            _table_kind_flags(location, block, flag)
    for group in exercises.sets if exercises else ():
        # A set summary is teaching text: what the sheet practises, not where it came from.
        if (
            group.summary
            and group.exercises
            and (META_REFERENCE.search(group.summary) or PROVENANCE.search(group.summary))
        ):
            flag(
                group.exercises[0].key,
                "meta_reference",
                f"The summary of '{group.title}' talks about the material or its origin; say what "
                "the sheet practises and keep provenance in the ledger.",
            )
        for exercise in group.exercises:
            if focus_key is not None and exercise.key != focus_key:
                dumped_exercises[(group.key, exercise.key)] = {}
                continue
            flags.extend(item_block_flags(exercise.key, exercise))
            flags.extend(code_answer_flags(exercise, programming))
            flags.extend(project_flags(exercise, programming))
            if root is not None and programming & {source.key for source in exercise.sources}:
                from tum_mcp.course.content.projects import drift

                flags.extend(
                    {"item": exercise.key, "flag": "project_drift", "detail": problem}
                    for problem in drift(root, exercise)
                )
            dumped_ex = (
                exercise_dumps[(group.key, exercise.key)]
                if exercise_dumps is not None and (group.key, exercise.key) in exercise_dumps
                else exercise.model_dump(mode="json")
            )
            dumped_exercises[(group.key, exercise.key)] = dumped_ex
            flags.extend(variable_flags(exercise.key, dumped_ex, task=True))
            flags.extend(visual_state_flags(exercise.key, dumped_ex))
            for part, pictured in _part_context(exercise):
                if not pictured:
                    flag(
                        f"{exercise.key}/{part}" if part else exercise.key,
                        "text_only_question",
                        f"{f'Part {part}: ' if part else ''}Check the visible statement "
                        "against the original. "
                        "Restore any supplied diagram, code or blank template before Guide. "
                        "Keep a purely verbal question in prose and leave inferred results hidden.",
                    )
            if len(exercise.parts) > 1 and not any(step.part for step in exercise.steps):
                flag(
                    exercise.key,
                    "shared_guide",
                    f"{len(exercise.parts)} parts share one guide; name each step's `part` so "
                    "every part gets its own guide.",
                )
            if exercise.solution.notes:
                flag(
                    exercise.key,
                    "solution_notes",
                    "Omit solution.notes. Drop authoring and verification commentary, move "
                    "givens to the statement and keep corrections with the affected answer. "
                    "Record attribution in origin, official_source and citations.",
                )
            for field, texts in _exercise_prose(exercise):
                narrated = []
                for text in texts:
                    for sentence in re.split(r"(?<=[.!?])\s+", text):
                        # Keep explicit provenance checks even when the statement also points
                        # at its own table or uses “lecture notes” as the name of a resource.
                        subject = (
                            STATEMENT_SOURCE_POINTER.sub(" ", sentence)
                            if field == "statement"
                            else sentence
                        )
                        if match := PROVENANCE.search(sentence) or META_REFERENCE.search(subject):
                            narrated.append(match.group())
                if narrated:
                    flag(
                        exercise.key,
                        "meta_reference",
                        f"{field}: '{narrated[0][:90]}' talks about the material or its origin. "
                        f"State the idea itself ({len(narrated)} matching sentence(s)).",
                    )
            framing = [
                sentence
                for block in exercise.statement
                if isinstance(block, TextBlock)
                for part in (*block.paragraphs, *block.steps, *block.points)
                for sentence in re.split(r"(?<=[.!?])\s+", part)
                if STATEMENT_FRAMING.search(sentence)
            ]
            if framing:
                flag(
                    exercise.key,
                    "statement_framing",
                    f"The statement frames the exercise instead of giving it, such as "
                    f"'{framing[0][:90]}'. Keep every given and task word for word and drop the "
                    "framing sentence.",
                )
            asides = [
                block.title
                for block in (*exercise.statement, *exercise.solution.notes)
                if block.title and ASIDE_TITLE.search(block.title)
            ]
            if asides:
                flag(
                    exercise.key,
                    "assumption_aside",
                    f"'{asides[0]}' sets assumptions or sources apart; state assumptions in the "
                    "problem statement and leave sources to the citation button.",
                )
            repeated = [
                block.title
                for block in exercise.statement
                if isinstance(block, TextBlock)
                and block.title
                and block.paragraphs
                and _normalized(block.paragraphs[0]) == _normalized(ENUMERATOR.sub("", block.title))
            ]
            if repeated:
                flag(
                    exercise.key,
                    "repeated_title",
                    f"The part heading '{repeated[0]}' repeats its own text; title the part with "
                    "its number only and keep the words once.",
                )
            for block in exercise.statement:
                if not isinstance(block, TextBlock):
                    continue
                markers = [
                    re.match(r"^(?:\(([a-z])\)|([a-z])\.)\s", point) for point in block.points
                ]
                letters = [match.group(1) or match.group(2) for match in markers if match]
                if any(ord(right) - ord(left) == 1 for left, right in pairwise(letters)):
                    flag(
                        exercise.key,
                        "duplicate_list_marker",
                        "Use an alphabetic ordered list for lettered items without typed markers.",
                    )
                words = sum(len(p.split()) for p in (*block.paragraphs, *block.steps))
                parts = len(re.findall(r"\bProblem \d+(?:\.\d+)+", " ".join(block.paragraphs)))
                if words > STATEMENT_WORDS or parts > 1:
                    flag(
                        exercise.key,
                        "dense_statement",
                        f"'{_name(block)}': {words} words, {parts} parts in one block. Keep the "
                        "wording, but give each part its own block, lists as points, givens as "
                        "a table and the setting as a figure.",
                    )
            for step in exercise.steps:
                item = f"{exercise.key}/{step.key}"
                if step.check is None:
                    flag(
                        item,
                        "step_without_check",
                        f"Step '{step.key}' has no check, so the student has nothing to compare "
                        "their answer with. Give it the check that fits the answer: numeric, "
                        "table, graph, plot, choice or text, or self_check with a rubric for a "
                        "proof or design.",
                    )
                blank = any(
                    isinstance(block, TableBlock)
                    and any(
                        cell.strip() in {"", "?", "…", "..."} for row in block.rows for cell in row
                    )
                    for block in step.blocks
                )
                if blank and (step.check is None or step.check.kind != "table"):
                    flag(
                        item,
                        "unanswered_table",
                        "The step shows a table to fill in, but Compare does not answer it; make "
                        "it the step's table check or move it to the step that does.",
                    )
                targets = 0
                if step.check and step.check.kind == "table":
                    targets = sum(c.kind != "given" for row in step.check.rows for c in row.cells)
                if step.check and step.check.kind == "graph":
                    targets = len(step.check.answers[0])
                # Compare answers that list several computed results in one running sentence
                # leave the student nothing to compare their working against.
                answer = (
                    step.check.model_answer
                    if step.check
                    and step.check.kind == "self_check"
                    and isinstance(step.check.model_answer, tuple)
                    else ()
                )
                if any(
                    isinstance(block, TextBlock)
                    and any(part.count("=") >= 3 for part in (*block.paragraphs, *block.points))
                    for block in (*step.blocks, *answer)
                ):
                    flag(
                        item,
                        "compressed_working",
                        "Several results are computed inside one sentence; show the working as "
                        "a derivation block, one transformation per line with its reason, and "
                        "one labelled group per requested result.",
                    )
                if targets >= 6 and len(step.hints) <= 1:
                    flag(
                        item,
                        "big_step",
                        f"{targets} answers with {len(step.hints)} hint(s); add a hint that "
                        "works the first operation, or split the step.",
                    )
    worded = [(unit.key, math_words(dumped_units[unit.key])) for unit in units] + [
        (exercise.key, math_words(dumped_exercises[(group.key, exercise.key)]))
        for group in (exercises.sets if exercises else ())
        for exercise in group.exercises
    ]
    flags.extend(math_word_flag(item, words) for item, words in worded if words)
    study_dump = (
        content.model_dump(mode="json", exclude={"units"})
        | {"units": [dumped_units[unit.key] for unit in content.units]}
        if content
        else None
    )
    exercises_dump = (
        exercises.model_dump(mode="json", exclude={"sets"})
        | {
            "sets": [
                group.model_dump(mode="json", exclude={"exercises"})
                | {
                    "exercises": [
                        dumped_exercises[(group.key, exercise.key)] for exercise in group.exercises
                    ]
                }
                for group in exercises.sets
            ]
        }
        if exercises
        else None
    )
    for name, value in (("study", study_dump), ("exercises", exercises_dump)):
        for path, text in _strings(value):
            for error in arithmetic_errors(text):
                flag(f"{name}:{path}", "arithmetic", error)
        _prose_text_flags(value, "", flag)
    if root is not None and content is not None:
        uncited_page_flags(root, content, flag, state=state)
    return flags


EXEMPLAR_WORDS = 8


def _long_sentences(text: str) -> set[str]:
    words = (re.findall(r"[a-z0-9]+", part.lower()) for part in re.split(r"(?<=[.!?])\s+", text))
    return {" ".join(found) for found in words if len(found) >= EXEMPLAR_WORDS}


@cache
def _exemplar_sentences() -> frozenset[str]:
    folder = files("tum_mcp") / "bundled/exemplars"
    names = ("study.json", "exercises.json", "exam-pattern.json", "lecture-note.json")
    return frozenset(
        sentence
        for name in names
        for _, text in _prose(json.loads((folder / name).read_text(encoding="utf-8")))
        for sentence in _long_sentences(text)
    )


def _texts(block) -> Iterator[str]:
    match block:
        case TextBlock():
            yield from (*block.paragraphs, *block.steps, *block.points)
        case _ if block.kind == "definition":
            yield block.statement
        case _:
            return


def _opening(
    blocks: tuple, seen_symbols: set[str], seen_terms: set[str]
) -> tuple[list[str], set[str], set[str]]:
    """New symbols and terms met before the unit's first concrete block, and all it introduces."""
    opening: list[str] = []
    symbols: set[str] = set()
    terms: set[str] = set()
    concrete = False
    for block in blocks:
        concrete = concrete or block.kind in CONCRETE_KINDS
        found: list[str] = []
        if block.kind == "definition":
            found.append(f"'{block.term}'")
            terms.add(block.term.casefold())
        if block.kind == "formula":
            for symbol in block.symbols:
                symbols.update(GREEK.findall(symbol.symbol))
        for text in _texts(block):
            for expression in INLINE_SPANS.finditer(text):
                for name in GREEK.findall(expression[1] or ""):
                    if name not in seen_symbols and name not in symbols:
                        found.append(rf"\(\{name}\)")
                    symbols.add(name)
        if not concrete:
            opening += [item for item in found if item not in opening]
    return opening, symbols, terms - seen_terms


# A one-letter symbol in running text ("each state has reward R"). Alone it may be a word
# ("Group B"), so it counts only where the same text already sets other symbols as LaTeX.
LONE_SYMBOL = re.compile(r"(?<=[a-z,] )[B-HJ-Z](?=[\s,.;:)]|$)")


# One expression split over several \\( \\) spans, or an operator outside them:
# "\\(h(n)=20\\) \\(-9\\)", "\\(C2\\)=3".
SPLIT_MATH = re.compile(r"\\\((?:(?!\\\)).){0,60}?\\\)(?:\s{0,2}\\\(|\s*[·×*+−=]\s*[\w(\\])", re.S)


def _typed_math(text: str) -> re.Match[str] | None:
    prose = INLINE_SPANS.sub(" ", text)
    return (
        SPLIT_MATH.search(text)
        or PLAIN_MATH.search(prose)
        or SPOKEN_MATH.search(prose)
        or (LONE_SYMBOL.search(prose) if prose != text else None)
    )


MATH_FIELDS = frozenset({"latex", "math"})
_MATH_SPAN = re.compile(r"\\\((.*?)\\\)|\\\[(.*?)\\\]", re.S)
_WORD_COMMAND = re.compile(
    r"\\(?:text|mathrm|operatorname|mathit|mathbf|mathsf|texttt|textbf|textit|begin|end)"
    r"\s*\{[^{}]*\}"
)
_COMMAND = re.compile(r"\\[A-Za-z]+")
_MATH_WORD = re.compile(r"(?<![A-Za-z])[A-Za-z]{4,}(?![A-Za-z])")


def math_words(value: JsonValue, field: str = "") -> list[str]:
    """Words set in math mode, which render as a product of italic letters (\\(P(A=true)\\))."""
    match value:
        case str():
            spans = (
                [value] if field in MATH_FIELDS else [a or b for a, b in _MATH_SPAN.findall(value)]
            )
            bare = (_COMMAND.sub(" ", _WORD_COMMAND.sub(" ", span)) for span in spans)
            return [word for span in bare for word in _MATH_WORD.findall(span)]
        case list():
            return [word for entry in value for word in math_words(entry, field)]
        case dict():
            return [
                word
                for key, entry in value.items()
                if key not in {"code", "svg"} and not _code_model_answer(value, key)
                for word in math_words(entry, key)
            ]
        case _:
            return []


def math_word_flag(item: str, words: list[str]) -> dict[str, JsonValue]:
    return {
        "item": item,
        "flag": "math_word",
        "detail": f"{len(words)} word(s) sit in math mode, such as '{words[0]}', and render as "
        r"italic letters multiplied together; write \(P(A=\text{true})\), or "
        r"\(\operatorname{diag}\) for a named function.",
    }


def plain_math(value: JsonValue) -> list[str]:
    """Mathematics typed as characters or words in the rendered text of any content."""
    return [found[0] for _, text in _prose(value, notation=True) if (found := _typed_math(text))]


# A quotient written with a slash in displayed mathematics, outside units and derivatives.
_UNIT_GROUP = re.compile(r"\\(?:mathrm|text|operatorname)\{[^{}]*\}|\bd\s*/\s*d")
_SLASH = re.compile(r"[\w)}!]\s*/\s*[\\\w({]")


def slash_quotients(latex: str) -> list[str]:
    stripped = _UNIT_GROUP.sub(" ", latex)
    return [match[0] for match in _SLASH.finditer(stripped)]


def _unsolved(file: JsonValue) -> JsonValue:
    """A files block's project file without its solved code, which is code, not maths."""
    return {k: v for k, v in file.items() if k != "solution"} if isinstance(file, dict) else file


def _code_model_answer(value: dict[str, JsonValue], field: str) -> bool:
    """A code-format self-check answer. A solved project file is still read for arithmetic:
    a wrong result in its comments blocks as before."""
    return field == "model_answer" and value.get("format") == "code"


def _prose(
    value: JsonValue, item: str = "", *, notation: bool = False
) -> Iterator[tuple[str, str]]:
    """Rendered text with the unit or exercise it belongs to; drawings and code are skipped.
    For the untypeset-maths scan (`notation`), so are the solved code of a files block's
    project files and an exercise's part labels: names such as δ or ΔT, not maths. Every
    other check reads them."""
    match value:
        case str():
            yield item, value
        case list():
            for entry in value:
                yield from _prose(entry, item, notation=notation)
        case dict() if value.get("kind") not in DRAWN:
            key = value.get("key") if "blocks" in value or "statement" in value else None
            # A nested step or question stays under the unit or exercise it belongs to.
            owner = (f"{item}/{key}" if item else key) if isinstance(key, str) else item
            if notation and "steps" in value and isinstance(value.get("parts"), list):
                value = _without_part_labels(value)
            if notation and value.get("kind") == "files" and isinstance(value.get("files"), list):
                value = value | {"files": [_unsolved(file) for file in value["files"]]}
            for field, entry in value.items():
                if (
                    field not in LITERAL_FIELDS
                    and field not in NON_PROSE
                    and not _code_model_answer(value, field)
                ):
                    yield from _prose(entry, owner, notation=notation)
        case _:
            return


PART_LABEL_CHARS = 8
# Letters and digits in any script, joined by dots or followed by a prime, in optional
# parentheses: (a), δ, ΔT, 2.1.3, b'. Markup, operators and spaces make it prose.
PART_LABEL = re.compile(r"\(?[^\W_]+(?:\.[^\W_]+)*['′]?\)?")


def _label_char(char: str) -> bool:
    """A letter of any script written plainly, or an ASCII digit. Superscript, subscript and
    modifier letters (x², xᵈ, xⁿ) normalize to other characters: they write an expression."""
    if char in "0123456789":
        return True
    return unicodedata.category(char) in {"Lu", "Ll", "Lt", "Lo"} and (
        unicodedata.normalize("NFKC", char) == char
    )


def _bare_label(part: str) -> bool:
    """A part name that is only an identifier, such as (a), δ, ΔT or 2.1.3: letters of any
    script and ASCII digits. A superscript or subscript (x², x₁) makes it an expression."""
    name = part.strip()
    return (
        len(name.strip("()")) <= PART_LABEL_CHARS
        and bool(PART_LABEL.fullmatch(name))
        and all(_label_char(char) for char in re.sub(r"[().'′]", "", name))
    )


def _without_part_labels(exercise: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """The exercise without the fields that render its part labels (δ, ΔT), the sheet's names
    for its parts: the parts, each step's part, each answer's label and the titles of the
    statement headings the parts start at. The same label typed anywhere else is prose."""
    parts = exercise["parts"]
    # Only a bare identifier is a label; a part named with its instruction is prose.
    labels: set[object] = (
        {part for part in parts if isinstance(part, str) and _bare_label(part)}
        if isinstance(parts, list)
        else set()
    )
    mapped = exercise.get("part_blocks")
    starts = mapped if isinstance(mapped, dict) else {}

    def drop(entries: JsonValue, field: str, keyed: bool = False) -> JsonValue:
        # A heading's title is its part's label only on the block that part starts at.
        if not isinstance(entries, list):
            return entries
        return [
            {name: inner for name, inner in entry.items() if name != field}
            if isinstance(entry, dict)
            and entry.get(field) in labels
            and (
                not keyed
                or (entry.get("key") is not None and starts.get(entry.get(field)) == entry["key"])
            )
            else entry
            for entry in entries
        ]

    trimmed = dict(exercise)
    if isinstance(parts, list):
        trimmed["parts"] = [part for part in parts if part not in labels]
    trimmed["steps"] = drop(exercise["steps"], "part")
    if "statement" in exercise:
        trimmed["statement"] = drop(exercise["statement"], "title", keyed=True)
    if isinstance(solution := exercise.get("solution"), dict) and "answers" in solution:
        trimmed["solution"] = solution | {"answers": drop(solution["answers"], "label")}
    return trimmed


SLIDE_RATIOS = (4 / 3, 16 / 9, 16 / 10)


def whole_slide(root: Path, image: str, cropped: dict | None) -> bool:
    """A figure image that is a full slide: a crop covering most of its page, or an uncropped
    PNG with a slide's proportions."""
    if cropped is not None:
        x0, y0, x1, y1 = cropped["box"]
        return (x1 - x0) * (y1 - y0) > 0.8
    path = app_path(root, image)
    if not path.is_file():
        return False
    with path.open("rb") as file:
        head = file.read(24)
    if not head.startswith(b"\x89PNG"):
        return False
    width, height = int.from_bytes(head[16:20]), int.from_bytes(head[20:24])
    return height > 0 and any(abs(width / height - ratio) < 0.02 for ratio in SLIDE_RATIOS)


def citation_flags(
    root: Path, state: StudyState, documents: dict[str, object]
) -> list[dict[str, JsonValue]]:
    """Cited pages past the end of their source. Only sources whose text was read (cached) are
    counted, so the check never extracts a document. `documents` maps a flag item to the
    content it covers."""
    from tum_mcp.course.sources.page_figures import figure_provenance
    from tum_mcp.course.sources.text import cached_record

    counts = {
        item.resource.key: len(record.pages)
        for item in state.resources
        if item.status == "current"
        and item.sha256
        and (record := cached_record(root, item.sha256)) is not None
    }
    flags: list[dict[str, JsonValue]] = []
    cropped = figure_provenance(root)

    def visit(item: str, value: object, location: str = "") -> None:
        if isinstance(value, dict):
            if value.get("kind") == "figure" and isinstance(image := value.get("image"), str):
                if whole_slide(root, image, cropped.get(image)):
                    flags.append(
                        {
                            "item": item,
                            "flag": "slide_image",
                            "detail": f"'{image}' shows a whole slide. Crop the figure with "
                            "`study figure` and write the slide's text as the lesson's own.",
                        }
                    )
            sources, pages = value.get("sources"), value.get("pages")
            if isinstance(pages, str) and isinstance(sources, list) and sources:
                first = sources[0] if isinstance(sources[0], str) else sources[0].get("key")
                last = int(pages.rpartition("-")[2])
                if first in counts and last > counts[first]:
                    flags.append(
                        {
                            "item": item,
                            "flag": "citation_page",
                            "detail": f"{location or item}: Pages {pages} of '{first}' exceed "
                            f"{counts[first]} pages.",
                        }
                    )
            for name, child in value.items():
                visit(item, child, f"{location}.{name}" if location else name)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit(item, child, f"{location}[{index}]")

    for item, value in documents.items():
        visit(item, value)
    return flags
