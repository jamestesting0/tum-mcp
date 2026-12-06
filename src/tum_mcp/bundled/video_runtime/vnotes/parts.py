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
