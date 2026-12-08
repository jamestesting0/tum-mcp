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

# Mathematical vocabulary a viewer may not have yet. A hit must be declared as a concept.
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
# Concepts one beat may make known, new and recalled together.
MAX_CONCEPTS = 3
# Notation that shows a concept on screen even when no sentence names it, with the declared
# names that cover it. A lab series showed each of these without teaching it; an independent
# review found the newcomer lost at every one (8 December 2026).
MATH_SIGNS: dict[str, tuple[re.Pattern[str], tuple[str, ...]]] = {
    "power series": (
        re.compile(
            r"!.*(?:dots|\.\.\.|\u22ef|\u2026)|(?:dots|\.\.\.|\u22ef|\u2026).*!"
            r"|sum_\(.*\)\^\(?\s*(?:oo|infinity|\u221e)"
        ),
        ("series",),
    ),
    "complex exponential": (
        re.compile(r"\be\^\(\s*-?\s*i\b"),
        ("exponential", "euler", "phase factor"),
    ),
    "Kronecker delta": (re.compile(r"\bdelta_\(\s*\w+'?\s+\w+'?\s*\)"), ("delta",)),
    "commutator": (
        re.compile(r"\[\s*(?:[A-Z]|sigma|hat)[^,\]]*,\s*(?:[A-Z]|sigma|hat)[^\]]*\]"),
        ("commutator", "bracket"),
    ),
    "complex number": (
        re.compile(r"\b\d+\s*[+-]\s*\d*\s*i\b|\bi\s*\^\s*\(?\s*2"),
        ("complex", "imaginary"),
    ),
    "complex conjugate": (
        re.compile(r"overline\(|\^\(\s*(?:\*|ast)\s*\)|\^\*"),
        ("conjugate", "dagger", "adjoint", "bra"),
    ),
    "equal up to a phase": (
        re.compile(r"\u2243|\btilde\.eq\b|\bsimeq\b"),
        ("up to", "global phase", "equivalent", "same state"),
    ),
    "diagonal matrix": (
        re.compile(r"dots\.down|\bdiag\("),
        ("diagonal", "spectral", "eigendecomposition", "diagonaliz"),
    ),
}
# Spoken words that only look like a lexicon term.
EVERYDAY = {"prior": ("prior to",)}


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
    words = {_stem(w) for w in re.findall(r"[a-z]+", term.casefold()) if len(w) > 2}
    return any(_stem(w) in words for w in re.findall(r"[a-z]+", form.casefold()) if len(w) > 2)


def _said(beat: Beat | ExerciseBeat | PatternBeat, term: re.Pattern[str]) -> bool:
    return any(term.search(sentence) for sentence in beat.narration)


def concept_errors(
    board: Storyboard | ExerciseStoryboard | PatternStoryboard,
    defined: Iterable[str] = (),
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
    for term in (*defined, *(word.replace("-", " ") for word in LEXICON)):
        if term.casefold() in seen:
            continue
        found = pattern(term)
        first = next((beat for beat in beats if _said(beat, found)), None)
        if first is None:
            continue
        # A declared name covers a found term only as whole words: "value" does not cover
        # "eigenvalue", "inner product" covers "inner product".
        if any(pattern(name).search(term) or found.search(name) for name in names):
            continue
        everyday = EVERYDAY.get(term.casefold(), ())
        if everyday and all(
            any(e in s.casefold() for e in everyday) for s in first.narration if found.search(s)
        ):
            continue
        seen[term.casefold()] = first.key
    # Constructions the formulas show without the narration naming them: a series written with
    # factorials and dots (a lab video turned one into cosine and sine with no lesson behind it).
    # Only a concept's own term covers notation: a lab author listed "phase factor" among the
    # spoken forms of "relative phase" and so never taught e^(iγ).
    terms = [c.term.casefold() for c, _ in declared]
    for term, (sign, covers) in MATH_SIGNS.items():
        if term.casefold() in seen or any(word in name for name in terms for word in covers):
            continue
        shown = next(
            (
                beat
                for beat in beats
                if any(item.typst and sign.search(item.typst) for item in beat.on_screen)
            ),
            None,
        )
        if shown is not None:
            seen[term.casefold()] = shown.key
    if seen:
        listed = ", ".join(f"'{term}' ({beat})" for term, beat in list(seen.items())[:6])
        errors.append(
            f"concepts.undeclared: the narration says {listed}"
            f"{' ...' if len(seen) > 6 else ''}; declare each in `concepts` as new (taught "
            "here with a picture), recall (a short visual refresher) or assumed (school "
            "background), or say it in plain words instead"
        )
    taught = [pattern(term) for term in defined] + [
        pattern(word.replace("-", " ")) for word in LEXICON
    ]
    known = [*defined, *(word.replace("-", " ") for word in LEXICON)]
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
            if any(term.search(concept.term) for term in taught):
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
