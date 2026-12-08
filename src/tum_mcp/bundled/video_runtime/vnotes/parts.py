"""Find declared symbols in Typst math and mark them as named parts. Pure Python without Manim:
the renderer colours the parts it marks, and the storyboard check uses the same matching to
report a declared symbol no formula contains."""

import re

# Text a symbol may not continue: a longer name (`theta` in `vartheta`), a function call, a
# field access, a string or an existing group label.
_BEFORE = r"(?<![A-Za-z0-9_.\"{:\\])"
# Typst's math functions have names of two or more letters (cos, det, arrow); a one-letter
# symbol before a bracket is the symbol applied to something, as in d(v) or f(x).
_AFTER_NAME = r"(?![A-Za-z0-9_(])"
_AFTER_LETTER = r"(?![A-Za-z0-9_])"
_PROTECTED = re.compile(r'"[^"]*"|\{\{.*?\}\}')


def _protected(text: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in _PROTECTED.finditer(text)]


def _spans(text: str, spelling: str) -> list[tuple[int, int]]:
    spelling = spelling.strip()
    if not spelling:
        return []
    blocked = _protected(text)
    after = _AFTER_NAME if len(spelling) > 1 and spelling[-1].isalpha() else _AFTER_LETTER
    pattern = re.compile(_BEFORE + re.escape(spelling) + after)
    return [
        (match.start(), match.end())
        for match in pattern.finditer(text)
        if not any(start <= match.start() < end for start, end in blocked)
    ]


def occurs(text: str, spelling: str) -> bool:
    return bool(_spans(text, spelling))


def wrap(text: str, symbols: list[tuple[str, str]]) -> tuple[str, list[str]]:
    """Mark every occurrence of each (name, spelling) as a `{{ ... : name }}` group, longest
    spelling first so `arrow(v)` is one part rather than containing `v`. Returns the marked
    text and the names it found."""
    chosen: list[tuple[int, int, str]] = []
    for name, spelling in sorted(symbols, key=lambda item: -len(item[1].strip())):
        for start, end in _spans(text, spelling):
            if all(end <= s or start >= e for s, e, _ in chosen):
                chosen.append((start, end, name))
    out = text
    for start, end, name in sorted(chosen, reverse=True):
        out = out[:start] + "{{ " + out[start:end] + " : " + name + " }}" + out[end:]
    return out, sorted({name for _, _, name in chosen})


_RELATION = re.compile(r"(?<![<>!:=])=(?![=>])")


def mark_relation(text: str) -> str:
    """Mark the first top-level "=" as the group `relation`, so worked lines can be aligned on
    it. Text inside strings or existing groups is left alone."""
    blocked = _protected(text)
    for match in _RELATION.finditer(text):
        if not any(start <= match.start() < end for start, end in blocked):
            return text[: match.start()] + "{{ = : relation }}" + text[match.end() :]
    return text


# Dirac notation written with bare bars and angle brackets ("| 0 ⟩", "⟨ + | psi ⟩") lets Typst
# pair a "(" with a "⟩", which stretched one bracket to the height of the whole line and left
# the real ")" small (seen by the user in a lab video). Each ket becomes one self-contained
# lr() group; a bra or a bracket pair is written with escaped, non-pairing delimiters.
# A bracket's contents never span "=": "⟨0| = mat(...) , M_1 = |1⟩" is a bra and a ket.
_PIECE = r"\s*((?:[^|\u27e8\u27e9\\=]|\\[^|\u27e8\u27e9])+?)\s*"
_OPEN = r"(?<!\\)\u27e8"
_BAR = r"(?<!\\)\|"
_CLOSE = r"(?<!\\)\u27e9"
_SANDWICH = re.compile(_OPEN + _PIECE + _BAR + _PIECE + _BAR + _PIECE + _CLOSE)
_BRAKET = re.compile(_OPEN + _PIECE + _BAR + _PIECE + _CLOSE)
_KET = re.compile(_BAR + _PIECE + _CLOSE)
_BRA = re.compile(_OPEN + _PIECE + _BAR)
# A one-token fraction inside a trigonometric argument reads inline: cos(θ/2), not a stacked
# fraction that makes the brackets twice as tall as the line.
_TRIG = re.compile(r"\b(sin|cos|tan)\(\s*([A-Za-z0-9]+)\s*/\s*([A-Za-z0-9]+)\s*\)")


# A bar pair written with spaces ("| alpha |^(2)", as LaTeX conversion writes it) is set as two
# loose bars, 40% wider than abs(alpha)^(2) (seen in a lab video). A pair without a relation,
# separator or unbalanced bracket inside becomes abs(); a single bar, as in P(A | B), stays.
_LOOSE_BAR = re.compile(r"(?<![\\(|])\|(?!\|)")  # not a norm's double bar
# Lab authors also spell the brackets out: "| psi angle.r", "angle.l 0 |".
_SPELLED = re.compile(r"\b(?:angle|chevron)\.([lr])\b")
_NOT_INSIDE = re.compile(r"[=<>,;\u27e8\u27e9]")


def _balanced(text: str) -> bool:
    depth = 0
    for char in text:
        depth += char in "([{"
        depth -= char in ")]}"
        if depth < 0:
            return False
    return depth == 0


def _absolute(text: str) -> str:
    bars = [match.start() for match in _LOOSE_BAR.finditer(text)]
    pieces, last, index = [], 0, 0
    while index < len(bars) - 1:
        start, end = bars[index], bars[index + 1]
        inner = text[start + 1 : end]
        before, after = text[:start].rstrip()[-1:], text[end + 1 :].lstrip()[:1]
        # "psi | M | psi" is the middle of a bracket whose ends were already escaped.
        between = before.isalnum() and after.isalnum()
        if not inner.strip() or between or not _balanced(inner) or _NOT_INSIDE.search(inner):
            index += 1
            continue
        if inner[:1].isspace() or inner[-1:].isspace():
            pieces += [text[last:start], _glued(text[:start], f"abs({inner.strip()})")]
            last = end + 1
        index += 2  # a pair, rewritten or already tight: its closing bar opens nothing
    return "".join([*pieces, text[last:]])


def _glued(before: str, call: str) -> str:
    """A call written straight after a name would join it: "T" + "lr(" reads as "Tlr(", an
    unknown variable Typst refuses (five lab formulas such as T|1⟩ failed to compile)."""
    return " " + call if before[-1:].isalnum() or before[-1:] == "_" else call


# A norm written with spaced double bars ("|| M lr(|psi⟩) ||^(2)") is set as four loose bars.
_NORM = re.compile(r"(?<![\\|])\|\|(\s*(?:(?!\|\|).)+?\s*)\|\|(?!\|)")


def _norms(text: str) -> str:
    def one(match: re.Match[str]) -> str:
        inner = match[1]
        if "=" in inner or not _balanced(inner) or inner == inner.strip():
            return match[0]
        return _glued(match.string[: match.start()], f"norm({inner.strip()})")

    return _NORM.sub(one, text)


def dirac(text: str) -> str:
    """Typst math with Dirac notation, absolute values and simple trigonometric fractions made
    safe to set. No spaces are emitted next to the delimiters: Typst spaces an escaped bar
    otherwise."""
    text = _SPELLED.sub(lambda m: "\u27e8" if m[1] == "l" else "\u27e9", text)
    text = _SANDWICH.sub(lambda m: f"\\\u27e8{m[1]}\\|{m[2]}\\|{m[3]}\\\u27e9", text)
    text = _BRAKET.sub(lambda m: f"\\\u27e8{m[1]}\\|{m[2]}\\\u27e9", text)
    text = _KET.sub(lambda m: _glued(m.string[: m.start()], f"lr(|{m[1]}\u27e9)"), text)
    text = _BRA.sub(lambda m: f"\\\u27e8{m[1]}\\|", text)
    return _absolute(_norms(_TRIG.sub(r"\1(\2\\/\3)", text)))
