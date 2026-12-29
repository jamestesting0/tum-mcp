"""Concepts a video relies on, made known before they are said.

A learner watching the first lab videos lost track at terms the narration used without
explaining them: "orthonormal", "adjoint", "eigenspace", "spectral decomposition". Mayer's
pre-training principle (know the names and characteristics of the main concepts before the
lesson) and concreteness fading (build an abstract idea from a concrete picture first) both
say the same thing: a concept is taught or recalled with a picture before the narration leans
on it. These checks hold a storyboard to that. They cannot know every term a viewer lacks, so
they look for the course's own defined terms and a list of common mathematical vocabulary; the
author declares the rest, and the review's first-time-viewer pass catches what both miss."""

import re
from collections.abc import Iterable

from tum_mcp.course.media.video_content import (
    Beat,
    ExerciseBeat,
    ExerciseStoryboard,
    PatternBeat,
    PatternStoryboard,
    Storyboard,
)

# Vocabulary for outline suggestions. A course definition always takes precedence.
LEXICON = (
    "eigenvalue eigenvector eigenspace eigenbasis eigenstate eigendecomposition "
    "orthonormal orthogonal adjoint conjugate-transpose complex-conjugate Hermitian unitary "
    "projector subspace span linear-combination linearly-independent inner-product "
    "outer-product tensor-product Kronecker-product spectral-decomposition diagonalize "
    "determinant null-space normalize normalized normalization norm "
    "observable amplitude superposition entangled entanglement density-matrix partial-trace "
    "commutator anticommutator completeness-relation POVM expectation-value variance "
    "standard-deviation random-variable probability-distribution conditional-probability "
    "joint-probability marginal likelihood posterior prior gradient partial-derivative "
    "Jacobian Hessian convex admissible heuristic branching-factor invariant isomorphism "
    "homomorphism bijection injective surjective qubit ket bra basis change-of-basis phase "
    "operator linearity expected-value expectation Taylor-series power-series series-expansion "
    "matrix-exponential factorial complex-number imaginary-part real-part imaginary-unit modulus "
    "global-phase"
).split()
# These also occur in ordinary prose. Suggest them to authors without requiring a
# maths lesson on e.g. "the basis of a claim" or "the second phase of the war".
AMBIGUOUS = frozenset(
    "basis phase norm span operator prior expectation marginal likelihood observable "
    "admissible projector entangled entanglement normalize normalized normalization "
    "determinant variance gradient".split()
)
REQUIRED = tuple(word.replace("-", " ") for word in LEXICON if word not in AMBIGUOUS) + (
    "entangled state",
    "entangled pair",
    "entangled qubit",
    "quantum entanglement",
    "gradient descent",
    "sample variance",
    "normalized vector",
    "normalized state",
    "normalization factor",
)
# Concepts one beat may make known, new and recalled together.
MAX_CONCEPTS = 3
# Notation that shows a concept on screen even when no sentence names it, with the declared
# names that cover it. A lab series showed each of these without teaching it; an independent
# review found the newcomer lost at every one (8 December 2026).
MATH_SIGNS: dict[str, tuple[re.Pattern[str], tuple[str, ...]]] = {
    "power series": (
        re.compile(
            # A factorial product or list of inequalities is not a series.
            r"^(?=.*[+−-])(?=.*\^)(?=.*!(?!=)).*(?:\bdots\b|\.\.\.|\u22ef|\u2026)"
            # An infinite sum of numbers alone need not teach power series.
            r"|sum_\(\s*(\w+)\s*=[^)]*\)\^\(?\s*(?:oo|infinity|\u221e)"
            r".*\^(?:\(\s*(?:\d+\s*)?)?\s*\1\b"
        ),
        ("series",),
    ),
    "complex exponential": (
        re.compile(r"\be\^\(\s*-?\s*i\b"),
        ("exponential", "euler", "phase factor"),
    ),
    "Kronecker delta": (re.compile(r"\bdelta_\(\s*\w+'?\s+\w+'?\s*\)"), ("delta",)),
    "commutator": (
        # A pair alone could be a queue or an interval. Look for its defining operation.
        re.compile(
            r"(?<![\w)])\[\s*(?:[A-Z]|sigma|hat)[^,\]]*,\s*(?:[A-Z]|sigma|hat)[^,\]]*\]"
            r"\s*(?:!=|≠|=)(?!\s*\([^)]*,)\s*(?:0\b|[^=[\]]*(?:[-−]|\bi\b))"
        ),
        ("commutator", "bracket"),
    ),
    "complex number": (
        re.compile(r"\b\d+\s*[+-]\s*\d*\s*i\b|\bi\s*\^\s*\(?\s*2\b"),
        ("complex", "imaginary"),
    ),
    "complex conjugate": (
        re.compile(r"overline\(|\^(?:\(\s*(?:\*|ast)\s*\)|\*|ast\b)"),
        ("conjugate", "conjugation", "dagger", "adjoint", "bra"),
    ),
    "equal up to a phase": (
        re.compile(r"\u2243|\btilde\.eq\b|\bsimeq\b"),
        ("up to", "global phase", "equivalent", "same state"),
    ),
    "diagonal matrix": (
        re.compile(r"\bdiag\(|\bmat\((?=[^)]*dots\.down)[^)]*[,;]\s*0\s*[,;)]"),
        (
            "diagonal",
            "spectral",
            "eigendecomposition",
            "diagonalization",
            "diagonalize",
            "diagonalizable",
            "diagonalized",
        ),
    ),
}


def pattern(term: str, said: Iterable[str] = ()) -> re.Pattern[str]:
    """Word-bounded, case-insensitive spoken forms of a term, singular or plural."""
    forms = []
    for form in (term, *said):
        words = re.split(r"[\s-]+", form.strip())
        if not words or not words[-1]:
            continue
        last = re.escape(words[-1].removesuffix("s") if len(words[-1]) > 3 else words[-1])
        body = r"[\s-]+".join([*map(re.escape, words[:-1]), last + r"(?:s|es)?"])
        forms.append(body)
    return re.compile(r"(?<![\w-])(?:" + "|".join(forms) + r")(?![\w-])", re.IGNORECASE)


SUFFIXES = ("izations", "ization", "izing", "ized", "izes", "ize", "ations", "ation", "ions",
            "ion", "ors", "or", "ing", "ed", "es", "s")  # fmt: skip


def _stem(word: str) -> str:
    for suffix in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    return word.removesuffix("e")  # eigenvalue and eigenvalues, phase and phases


def _related(form: str, term: str) -> bool:
    """Whether a spoken form shares a word with the term, up to its ending (normalized and
    normalization, projector and projection; not eigenvector and eigenvalue)."""

    def stems(phrase: str) -> set[str]:
        words = re.findall(r"[a-z]{3,}", phrase.casefold())
        result = {_stem(word) for word in words}
        for word in words:
            # A property can be named by its adjective (linear, unitary).
            # Keep short unrelated pairs such as par and parity separate.
            if match := re.fullmatch(r"([a-z]{3,}ar)it(?:y|ies)", word):
                result.update((match[1], match[1] + "y"))
        return result

    return not stems(term).isdisjoint(stems(form))


_COVERS = {term: pattern(names[0], names[1:]) for term, (_, names) in MATH_SIGNS.items()}
_PRIOR_TO = re.compile(r"prior\s+to\b", re.I)
_PRIOR_NOUN = re.compile(r"\b(?:a|the|this|that|our|your|its|my|their|his)\s+$", re.I)
_TECHNICAL = {
    "prior": re.compile(
        r"\bprior\s+(?:odds|probabilit(?:y|ies)|distributions?)\b"
        r"|\b(?:multiply|divide|set|update|estimate|compute)\s+(?:the|our|this|a)\s+prior"
        r"(?=\s+(?:by|to|with|from)\b|[.,;:]|$)",
        re.I,
    ),
    "norm": re.compile(
        r"\b(?:(?:vector|matrix|euclidean|frobenius|l[12])[- ]norm"
        r"|norm of (?:\w+ ){0,3}(?:vector|matrix))\b",
        re.I,
    ),
    "determinant": re.compile(
        r"\b(?:matrix determinant|determinant of (?:\w+ ){0,3}matrix)\b", re.I
    ),
}


def _said(beat: Beat | ExerciseBeat | PatternBeat, term: re.Pattern[str]) -> bool:
    # "Prior to the draw" can occur anywhere. In "set the prior to one
    # half" the determiner marks a noun. Check each mention independently.
    for sentence in beat.narration:
        match = term.search(sentence)
        while match:
            if (
                match[0].casefold() != "prior"
                or not _PRIOR_TO.match(sentence, match.start())
                or _PRIOR_NOUN.search(sentence[: match.start()])
            ):
                return True
            match = term.search(sentence, match.end())
    return False


# A problem may legitimately show its givens in unfamiliar notation. Flag early
# appearances for review without treating them as undeclared spoken concepts.
_DAGGER = re.compile(r"†|\bdagger\b")
_OPERATIONS = {
    **{term.casefold(): sign for term, (sign, _) in MATH_SIGNS.items()},
    "bra": re.compile(r"⟨[^|⟩⟨]+\|"),
    "ket": re.compile(r"\|[^|⟩⟨]+⟩"),
    "adjoint": _DAGGER,
    "conjugate transpose": _DAGGER,
    "dagger": _DAGGER,
    "outer product": re.compile(r"⟩\s*⟨"),
    "tensor product": re.compile(r"⊗|\btimes\.(?:o|circle)\b"),
    "conditional probability": re.compile(r"\b[Pp]\([^()|⟩]+\|[^()|⟩]+\)"),
}


_INDEX_BOUND = re.compile(
    r"\b(?:sum|prod)_\(\s*i\s*(?:=|∈|in\b)[^)]*\)"
    r"|\barg\s*(?:min|max)_(?:i\b|\(\s*i\b[^)]*\))"
)


def _mask_indices(math: str) -> str:
    """Keep the scope of a bound i through nested calls, stopping at the next addend."""
    pieces = []
    start = 0
    for bound in _INDEX_BOUND.finditer(math):
        if bound.start() < start:
            continue
        optimizer = bound[0].startswith("arg")
        end = bound.end()
        depth = 0
        while end < len(math):
            char = math[end]
            if not depth and (
                char in ")]},;="
                or (not optimizer and char in "+−-")
                or math.startswith("quad ", end)
            ):
                break
            depth += (char in "([{") - (char in ")]}")
            end += 1
        pieces.append(math[start : bound.start()])
        pieces.append(re.sub(r"\bi\b", "index", math[bound.start() : end]))
        start = end
    pieces.append(math[start:])
    return re.sub(r"_\([^()]*\)", lambda m: re.sub(r"\bi\b", "index", m[0]), "".join(pieces))


def _notation(typst: str) -> str:
    # A quoted annotation is prose. In x ∈ [A, B] the opening bracket
    # belongs to an interval, even when both endpoints are uppercase.
    math = re.sub(r'"(?:\\.|[^"\\])*"', " ", typst)
    math = re.sub(r"\{\{([^{}]*?)\s*:\s*[\w-]+\s*\}\}", lambda m: m[1].strip(), math)
    math = re.sub(r"\b(?:angle|chevron)\.([lr])\b", lambda m: "⟨" if m[1] == "l" else "⟩", math)
    math = math.replace("bracket.l", "[").replace("bracket.r", "]")
    # A star on the optimizer names the solution. Keep any conjugation
    # inside the objective available to both the check and the early warning.
    if "arg" in math:
        # Mask the binding itself, including its name (often the index i).
        # A star on the last factor of a subsequent identity still matters.
        math = re.sub(
            r"\b\w+\^(?:\*|ast\b|\(\s*(?:\*|ast)\s*\))"
            r"(?=\s*(?::?=|in\b|∈)\s*arg\s*(?:min|max)(?![a-zA-Z]))",
            "optimizer",
            math,
        )
    # In a subscript or bound sum, i can be an index. Leave other
    # operations (including the series itself) available to the checks.
    if "i" in math and ("_(" in math or "arg" in math):
        math = _mask_indices(math)
    return re.sub(r"(\bin\b|∈)\s*\[", r"\1 ", math)


def _dirac(line: str) -> bool:
    return bool(_OPERATIONS["bra"].search(line) or _OPERATIONS["ket"].search(line))


def _complex_context(concepts: list[str], formulas: list[tuple[str, str]]) -> bool:
    """A later beat can identify the meaning of an earlier star or overbar."""
    return any(
        re.search(r"\b(?:complex|imaginary|qubit|ket|unitary|hermitian|eigenstate)\b", name)
        for name in concepts
    ) or any(
        _DAGGER.search(line)
        or _dirac(line)
        or _OPERATIONS["complex exponential"].search(line)
        or _OPERATIONS["complex number"].search(line)
        for _, line in formulas
    )


_AVERAGE = re.compile(r"\b(?:centroids?|averages?|means?)\b", re.I)
_CONJUGATION = re.compile(r"\bconjugat(?:e[ds]?|ing|ion)\b", re.I)


def _conjugate_product(math: str) -> bool:
    """A squared magnitude alone also occurs in real optimization."""
    math = re.sub(r"_\(\s*(\w+)\s*\)", r"_\1", math)
    math = re.sub(r"lr\(\s*\|\s*(\w+)\s*\|\s*\)|\|\s*(\w+)\s*\|", r"abs(\1\2)", math)
    squared = set(re.findall(r"abs\(\s*(\w+)\s*\)\s*\^\s*\(?\s*2\b", math))
    if not squared:
        return False
    factors = re.sub(r"overline\(\s*(\w+)\s*\)", r"\1^ast", math)
    factors = re.sub(r"\^(?:\*|ast\b|\(\s*(?:\*|ast)\s*\))", "^ast ", factors)
    factors = re.sub(r"\b(?:dot|times)\b|[*·⋅×]", " ", factors)
    return any(
        match[1] in squared or match[2] in squared
        for match in re.finditer(r"\b(\w+)\^ast\s+\1\b|\b(\w+)\s+\2\^ast\b", factors)
    )


def _diagonal(math: str) -> bool:
    """A continuation mark also appears in dense matrices. Check the visible cells."""
    if re.search(r"\bdiag\(", math):
        return True
    for body in re.findall(r"\bmat\(([^()]*)\)", math):
        rows = [row.split(",") for row in body.split(";")]
        if not all(len(row) == len(rows) for row in rows):
            continue
        off = [cell.strip() for i, row in enumerate(rows) for j, cell in enumerate(row) if i != j]
        if (
            "0" in off
            and all(cell in ("0", "dots", "dots.v") for cell in off)
            and any(row[i].strip() == "dots.down" for i, row in enumerate(rows))
        ):
            return True
    return False


def _unambiguous(
    term: str, math: str, complex_context: bool, beat: Beat | ExerciseBeat | PatternBeat
) -> bool:
    # A star can mark an optimum, a bar can be a mean and ≃ can mean approximately.
    if term == "complex conjugate":
        if complex_context or re.search(r"(?<!\()\bi\b(?!\s*\^)", math):
            return True
        if _conjugate_product(math):
            return True
        if _said(beat, _CONJUGATION):
            return True
        return bool(re.search(r"(?:mat|vec|abs)\([^()]*overline\(", math)) and not _said(
            beat, _AVERAGE
        )
    if term == "diagonal matrix":
        return _diagonal(math)
    if term == "equal up to a phase":
        return _dirac(math) or bool(re.search(r"\b(?:ket|bra)\b", math))
    return True


def notation_warnings(board: Storyboard | ExerciseStoryboard | PatternStoryboard) -> list[str]:
    """Find notation a viewer meets before an explanation or is expected to know."""
    if board.rules < 2:
        return []
    warnings = []
    beats = board.beats()
    order = {beat.key: i for i, beat in enumerate(beats)}
    for concept in board.concepts:
        sign = _OPERATIONS.get(concept.term.casefold().replace("-", " "))
        if sign is None:
            continue
        assumed = concept.kind == "assumed"
        until = len(beats) if assumed else order.get(concept.beat or "", 0)
        for beat in beats[:until]:
            first = next(
                (
                    item.key
                    for item in beat.on_screen
                    if item.typst and sign.search(_notation(item.typst))
                ),
                None,
            )
            if first:
                when = "assumed" if assumed else f"before {concept.beat}"
                warnings.append(
                    f"{beat.key} {first}: possible {concept.term} {when}. "
                    "If the viewer must use it here, show the operation on this input first."
                )
                break
    return warnings


def concept_errors(
    board: Storyboard | ExerciseStoryboard | PatternStoryboard,
    defined: Iterable[str] = (),
    *,
    warnings: list[str] | None = None,
) -> list[str]:
    """`defined` holds the terms the course's Study lessons define."""
    from tum_mcp.course.media.speech import unwritten

    if board.rules < 2 or unwritten(board.model_dump(mode="json")):
        return []  # Judged once the outline's placeholders are written.
    beats = board.beats()
    order = {beat.key: index for index, beat in enumerate(beats)}
    errors: list[str] = []
    declared = [(concept, pattern(concept.term, concept.said)) for concept in board.concepts]
    names = [c.term.casefold() for c, _ in declared] + [
        form.casefold() for c, _ in declared for form in c.said
    ]
    seen: dict[str, str] = {}
    defined = tuple(defined)
    # Only the technical phrase establishes a requirement. A course definition
    # still has priority, and a bare word elsewhere can be ordinary prose.
    technical = {
        term: phrase
        for term, phrase in _TECHNICAL.items()
        if term not in defined and any(_said(beat, phrase) for beat in beats)
    }
    known = tuple(dict.fromkeys((*defined, *REQUIRED, *technical)))
    related: dict[str, list[tuple[str, str]]] = {}
    for term in known:
        if term.casefold() in seen:
            continue
        found = pattern(term)
        first = next((beat for beat in beats if _said(beat, technical.get(term, found))), None)
        if first is None:
            continue
        # A declared name covers a found term only as whole words: "value" does not cover
        # "eigenvalue", "inner product" covers "inner product".
        if any(found.search(name) for name in names):
            continue
        broader = next((name for name in names if pattern(name).search(term)), None)
        if broader:
            if warnings is not None and term in defined:
                related.setdefault(broader, []).append((first.key, term))
            continue
        seen[term.casefold()] = first.key
    # One general name may cover several definitions. A comparison in
    # one beat is fine. If scattered, check the earliest use by ear.
    if warnings is not None:
        for name, uses in related.items():
            if len({beat for beat, _ in uses}) > 1:
                uses.sort(key=lambda pair: order[pair[0]])
                examples = ", ".join(f"{term} ({beat})" for beat, term in uses)
                warnings.append(
                    f"Under '{name}', the course distinguishes {examples}. "
                    "If the distinction matters at first use, show what changes there."
                )
    # Constructions the formulas show without the narration naming them: a series written with
    # factorials and dots (a lab video turned one into cosine and sine with no lesson behind it).
    # Only a concept's own term covers notation: a lab author listed "phase factor" among the
    # spoken forms of "relative phase" and so never taught e^(iγ).
    terms = [c.term.casefold() for c, _ in declared]
    formulas = [
        (beat.key, _notation(item.typst)) for beat in beats for item in beat.on_screen if item.typst
    ]
    for term, (sign, _) in MATH_SIGNS.items():
        if term.casefold() in seen or any(_COVERS[term].search(name) for name in terms):
            continue
        complex_context = term == "complex conjugate" and _complex_context(terms, formulas)
        shown = next(
            (
                key
                for key, math in formulas
                if sign.search(math)
                and _unambiguous(term, math, complex_context, beats[order[key]])
            ),
            None,
        )
        if shown is not None:
            seen[term.casefold()] = shown
    if seen:
        listed = ", ".join(f"'{term}' ({beat})" for term, beat in list(seen.items())[:6])
        errors.append(
            f"concepts.undeclared: the narration or formulas use {listed}"
            f"{' ...' if len(seen) > 6 else ''}; declare each in `concepts` as new (taught "
            "here with a picture) or recall (a short visual refresher), or use plain words"
        )
    taught = [pattern(term) for term in known]
    for concept, _ in declared:
        for form in concept.said:
            # `said` holds other spellings of the same term. A lab author listed "bra" and
            # "conjugate" under "inner product" and "basis" under "ket", which declared them
            # without teaching them; the newcomer lost track at the conjugate.
            other = any(
                pattern(name).search(form)
                and not pattern(name).search(concept.term)
                and not _related(name, concept.term)
                for name in known
            )
            if other or not _related(form, concept.term):
                errors.append(
                    f"concepts.alias '{form}' under '{concept.term}': `said` lists other "
                    f"spellings of the same term; '{form}' is a concept of its own, so declare "
                    "it as one (new, recall or assumed)"
                )
    for concept, found in declared:
        mentioned = [beat for beat in beats if _said(beat, found)]
        if concept.kind == "assumed":
            # A lab author assumed "inner product" and "measurement operators" (a course
            # definition); a viewer who forgot them lost the calculation that used them.
            if any(term.search(form) for form in (concept.term, *concept.said) for term in taught):
                errors.append(
                    f"concepts.assumed '{concept.term}': the course or university mathematics "
                    "teaches it, so it is not school background; recall it with a picture"
                )
            continue
        if (
            concept.kind == "recall"
            and concept.unit is None
            and not any(pattern(term).fullmatch(concept.term) for term in defined)
        ):
            # A lab video "recalled" eigenvalues, which no lesson of the course teaches; the
            # viewer had nothing to recall. Such a concept is taught here, with a picture.
            errors.append(
                f"concepts.recall_from '{concept.term}': name the Study `unit` that teaches it; "
                "if no lesson does, teach it here as new (a beat with a picture), and report "
                "the gap to prepare-study"
            )
        if concept.beat is None or concept.beat not in order:
            errors.append(
                f"concepts.untaught '{concept.term}': give the beat that "
                + ("teaches" if concept.kind == "new" else "recalls")
                + " it in `beat`"
            )
            continue
        home = beats[order[concept.beat]]
        early = [beat.key for beat in mentioned if order[beat.key] < order[concept.beat]]
        if early:
            errors.append(
                f"concepts.early '{concept.term}': said in {', '.join(early[:3])} before "
                f"{concept.beat} {'teaches' if concept.kind == 'new' else 'recalls'} it; "
                "teach it first or say it in plain words there"
            )
        if not _said(home, found):
            errors.append(
                f"concepts.unsaid '{concept.term}': {concept.beat} should name it while it "
                "shows it, so the viewer links the word to the picture"
            )
        if concept.kind == "new" and len(home.narration) < 2:
            errors.append(
                f"concepts.thin '{concept.term}': {concept.beat} gives a new concept one "
                "sentence; show a concrete case, say what it means, then state it"
            )
    homes: dict[str, list[str]] = {}
    recalled: dict[str, list[str]] = {}
    for concept in board.concepts:
        if concept.kind == "new" and concept.beat:
            homes.setdefault(concept.beat, []).append(concept.term)
        elif concept.kind == "recall" and concept.beat:
            recalled.setdefault(concept.beat, []).append(concept.term)
    for beat, terms in homes.items():
        if len(terms) > 1:
            errors.append(
                f"concepts.dense {beat}: teaches {len(terms)} new concepts "
                f"({', '.join(terms[:4])}); give each its own beat and picture"
            )
    # A lab author recalled six concepts (eigenvalue to spectral decomposition) in one
    # six-sentence beat; a refresher needs its own picture and sentence each.
    for beat in sorted({*homes, *recalled}):
        terms = homes.get(beat, []) + recalled.get(beat, [])
        sentences = len(beats[order[beat]].narration) if beat in order else 0
        needed = 2 * len(homes.get(beat, [])) + len(recalled.get(beat, []))
        if len(homes.get(beat, [])) > 1 or len(terms) < 2:
            continue  # reported as dense or thin
        if len(terms) > MAX_CONCEPTS or sentences < needed:
            errors.append(
                f"concepts.crowded {beat}: makes {len(terms)} concepts known "
                f"({', '.join(terms[:5])}) in {sentences} sentence(s); at most "
                f"{MAX_CONCEPTS} per beat, two sentences for each new one and one for each "
                "recalled one, each with its own picture"
            )
    return errors
