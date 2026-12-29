"""Draft storyboards and track scripts whose beats and chapters already address every required
part of their source item. The author writes the words, the pictures and the scene code; each
text still to write starts with the placeholder, and the checks refuse it until it is replaced."""

import json
import re
from itertools import islice
from pathlib import Path

from pydantic import JsonValue

from tum_mcp.course.content.exam import Pattern
from tum_mcp.course.content.exercises import Exercise
from tum_mcp.course.content.responses import Check
from tum_mcp.course.content.study import Block, StudyContent, TableBlock, Unit, WalkthroughBlock
from tum_mcp.course.media.audio import CURRENT_AUDIO_RULES, AudioMode, AudioPlan
from tum_mcp.course.media.sources import (
    Item,
    find,
    mode_source_error,
    part_fingerprint,
    required_parts_for_mode,
    teaching_hash,
)
from tum_mcp.course.media.speech import PLACEHOLDER, unwritten
from tum_mcp.errors import CampusError, Code

Json = dict[str, JsonValue]


def _locator(item: Item, kind: str, ref: str) -> Json:
    return {"kind": kind, "ref": ref, "fingerprint": part_fingerprint(item, kind, ref) or ""}


def _chunks(values: list[Json], size: int = 20) -> list[list[Json]]:
    it = iter(values)
    return [chunk for chunk in iter(lambda: list(islice(it, size)), [])] or [[]]


class _Beats:
    def __init__(self) -> None:
        self.count = 0

    def __call__(self, kind: str, locators: list[Json], what: str, **extra: JsonValue) -> Json:
        self.count += 1
        beat: Json = {
            "key": f"b{self.count:02d}",
            "kind": kind,
            "narration": [f"{PLACEHOLDER} say {what}."],
            "intent": f"{PLACEHOLDER} what the picture shows while saying {what}.",
            "locators": locators,
        }
        shown = extra.pop("shown", 0)
        if isinstance(shown, int) and shown:
            beat["on_screen"] = [
                {"key": f"{beat['key']}-{i}", "kind": "label", "text": f"{PLACEHOLDER} {what}"}
                for i in range(shown)
            ]
        return beat | extra


def _chapters(groups: list[tuple[str, list[Json], Json]]) -> list[Json]:
    return [
        {"key": f"c{n:02d}", "title": title, "beats": beats, **extra}
        for n, (title, beats, extra) in enumerate(groups, 1)
    ]


GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ",
    "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ",
    "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ",
    "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ",
    "Omega": "Ω",
}  # fmt: skip
ACCENTS = {"vec": "arrow", "hat": "hat", "bar": "overline", "tilde": "tilde"}
_GREEK = r"\\(" + "|".join(sorted(GREEK, key=len, reverse=True)) + r")(?![A-Za-z])"


def _typst(latex: str) -> str | None:
    """A Typst spelling for a simple LaTeX symbol (a letter, a Greek letter, an accent, a
    subscript or a dagger), or None when it needs an author."""
    text = latex.strip().removeprefix("\\(").removesuffix("\\)").strip()
    if "," in text or " " in text.strip("\\ "):
        text = text if re.fullmatch(r"\\[a-z]+\s+[A-Za-z]", text) else ""
    for name, typst in ACCENTS.items():
        text = re.sub(r"\\" + name + r"\s*\{(\\?[A-Za-z]+)\}", typst + r"(\1)", text)
        text = re.sub(r"\\" + name + r"\s*(\\[A-Za-z]+|[A-Za-z])", typst + r"(\1)", text)
    text = re.sub(_GREEK, lambda m: m[1].removeprefix("var"), text)
    text = re.sub(r"\^\{?\\dagger\}?", "^dagger", text)
    text = re.sub(r"_\{([^{}]+)\}", r"_(\1)", text)
    if not text or any(c in text for c in "\\{} ,") or len(text) > 40:
        return None
    return text


def _plain(meaning: str) -> str | None:
    """A meaning with its inline LaTeX turned into plain text, or None when that is unsafe."""

    def words(match: re.Match[str]) -> str:
        math = match[1]
        math = re.sub(r"\\vec\s*\{?([A-Za-z])\}?", "\\1\u20d7", math)
        math = re.sub(_GREEK, lambda m: GREEK[m[1]], math)
        for latex, text in (
            (r"\times", "×"), (r"\cdot", "·"), (r"\dagger", "†"), (r"\to", "→"),
            (r"\lvert", "|"), (r"\rangle", "⟩"), (r"\langle", "⟨"), (r"\rvert", "|"),
            (r"\ne", "≠"), (r"\le", "≤"), (r"\ge", "≥"), (r"\,", " "), (r"\in", "∈"),
        ):  # fmt: skip
            math = math.replace(latex, text)
        return re.sub(r"[{}]", "", math)

    plain = re.sub(r"\\\((.+?)\\\)", words, meaning)
    if "\\" in plain or len(plain) > 150:
        return None
    return plain


def _name(spelling: str) -> str:
    name = re.sub(r"[A-Z]", lambda m: m[0].lower() + "_cap", spelling)
    name = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:28] or "symbol"
    return name if name[0].isalpha() else f"s_{name}"[:31]


def _symbols(data: object) -> list[Json]:
    """Seed the storyboard's symbol table from every symbol meaning the source declares."""
    found: list[tuple[str, str]] = []

    def visit(value: object) -> None:
        if isinstance(value, dict):
            for item in value.get("symbols") or ():
                if isinstance(item, dict) and "symbol" in item and "meaning" in item:
                    latex = str(item["symbol"])
                    pieces = latex.split(",") if not latex.strip().startswith("(") else [latex]
                    found.extend((piece.strip(), str(item["meaning"])) for piece in pieces)
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(data)
    symbols: list[Json] = []
    names: set[str] = set()
    seen: set[str] = set()
    for latex, meaning in found:
        if latex in seen:
            continue
        seen.add(latex)
        typst = _typst(latex)
        base = name = _name(typst or latex)
        suffix = 2
        while name in names:  # a counter, so a taken suffix (a_2) is never generated again
            name = f"{base[:27]}_{suffix}"
            suffix += 1
        names.add(name)
        plain = _plain(meaning)
        symbols.append(
            {
                "name": name,
                "typst": typst or f"{PLACEHOLDER} Typst for {latex}"[:40],
                "meaning": plain or f"{PLACEHOLDER} in plain words: {meaning}"[:150],
            }
        )
        if len(symbols) == 40:
            break
    return symbols


def _notation_terms(text: str) -> list[str]:
    """Suggest names when the source uses only the notation. A mention in a
    formula alone is never evidence that an earlier lesson taught it."""
    if r"\lvert" not in text and r"\langle" not in text:
        return []
    text = re.sub(_GREEK, r" \1 ", text)
    terms = []
    if re.search(r"\\lvert(?![A-Za-z])[^\\|\0]+\\rangle(?![A-Za-z])", text):
        terms.append("ket")
        if re.search(r"\bi\s*\\lvert\s*[01+-]\s*\\rangle", text):
            terms.append("imaginary unit")
    if re.search(r"\\langle(?![A-Za-z])[^\\|\0]+\\rvert(?![A-Za-z])", text):
        terms.append("bra")
    return terms


def _concepts(item: Item, study: StudyContent | None, unit: str | None = None) -> list[Json]:
    """Seed the concepts the source relies on: terms this unit defines start as new; terms
    earlier lessons define and common mathematical vocabulary the source uses start as
    recall. The author writes each meaning, keeps or changes its kind, gives its beat and
    removes the ones the narration will not say."""
    from tum_mcp.course.media.video_concepts import LEXICON, pattern

    # Practice questions, Explore and internal IDs are not prerequisite instruction.
    # Keep block boundaries so the author can inspect the exact example before
    # treating a mention as something the learner has already been taught.
    def material(value: JsonValue) -> str:
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            return "\0".join(map(material, value))
        if isinstance(value, dict):
            return "\0".join(
                material(v)
                for k, v in value.items()
                if k not in {"key", "kind", "sources", "pages", "sha256", "svg"}
            )
        return ""

    text = material(
        item.model_dump(
            mode="json",
            exclude={"drill"} if isinstance(item, Pattern) else None,
            include={"summary", "objectives", "blocks", "title"}
            if isinstance(item, Unit)
            else None,
        )
    )
    units = [u.key for u in study.units] if study else []
    before = set(units[: units.index(unit)]) if unit in units else set(units)
    found: list[Json] = []
    seen: set[str] = set()
    definitions = study.definitions() if study else {}
    for term, info in definitions.items():
        if info["unit"] == unit:
            kind = "new"
        elif info["unit"] in before and pattern(term).search(text):
            kind = "recall"
        else:
            continue
        seen.add(term.casefold())
        entry: Json = {
            "term": term[:150],
            "kind": kind,
            "meaning": f"{PLACEHOLDER} in plain words: {info['statement']}"[:150],
        }
        if kind == "recall":
            entry["unit"] = str(info["unit"])
        found.append(entry)
    earlier = [
        (u.key, index, material(block.model_dump(mode="json")))
        for u in (study.units if study else ())
        if u.key in before
        for index, block in enumerate(u.blocks)
    ]
    explicit = []
    for word in LEXICON:
        # A literal search can skip most absent terms before the costlier
        # boundary checks. Allow the optional final s and either word separator.
        prefix = word.partition("-")[0].removesuffix("s")
        if not re.search(re.escape(prefix), text, re.IGNORECASE):
            continue
        term = word.replace("-", " ")
        if pattern(term).search(text):
            explicit.append(term)
    # Give explicit vocabulary priority over notation when the outline is full.
    for term in [*explicit, *_notation_terms(text)]:
        match = pattern(term)
        if any(match.search(s) or pattern(s).search(term) for s in seen):
            continue
        seen.add(term.casefold())
        first = next(((key, i) for key, i, body in earlier if match.search(body)), None)
        entry = {
            "term": term,
            "kind": "recall" if first else "new",
            "meaning": f"{PLACEHOLDER} show what it does on an input before naming it",
        }
        if first:
            entry["unit"] = first[0]
            entry["meaning"] = (
                f"{PLACEHOLDER} check blocks[{first[1]}] in {first[0]}. "
                "If only mentioned, teach as new. Show its use on the current input."
            )[:150]
        found.append(entry)
    return found[:40]


def sections(unit: Unit) -> list[list[int]]:
    """The unit's block indexes grouped into sections, each starting at a titled block."""
    found: list[list[int]] = []
    for index, block in enumerate(unit.blocks):
        if not found or (getattr(block, "title", None) and len(found) < 10):
            found.append([index])
        else:
            found[-1].append(index)
    return found


_EVIDENCE = "mark the decisive evidence and explain how it supports the conclusion"


def _picture(block: Block, ref: str) -> str:
    """Direct the author to prepared state, without copying prose into the script."""
    kind = block.kind
    if block.kind == "text" and block.steps:
        return f"{ref} (steps): keep the order visible and show why the next step follows"
    if isinstance(block, TableBlock):
        # A shared entry followed by a difference gives the author a possible
        # comparison. It says nothing about which field caused the difference.
        for column in range(len(block.columns) - 1):
            first: dict[str, int] = {}
            for index, row in enumerate(block.rows):
                other = first.setdefault(row[column], index)
                if block.rows[other][column + 1] != row[column + 1]:
                    return (
                        f"{ref} (table): consider rows {other + 1} and {index + 1}. "
                        f"They agree in column {column + 1} but differ in column {column + 2}. "
                        "If this matters, align both cases and explain the difference."
                    )
    if isinstance(block, WalkthroughBlock):
        steps = block.steps
        kind = block.stage.kind if block.stage else "state"
        ref += f" ({len(steps)} steps)"
        if block.variant:
            ref += " and its variant at the first differing decision"
        # A change in eligibility can precede the first visible grid update.
        # Name the source fields, never manufacture a decision from arbitrary prose.
        labels = list(
            dict.fromkeys(" ".join(row.label.split()) for step in steps for row in step.state)
        )
        if labels:
            ref += ", trace " + ", ".join(label[:42] for label in labels[:4])
        if any(step.grid_values for step in steps):
            return (
                f"{ref}: apply grid_values in order including clears, "
                "keep the axes fixed and narrate the event that enables each decisive change "
                "from steps[].why, including steps without cell updates"
            )
        if any(step.frontier or step.node_values for step in steps):
            return (
                f"{ref}: separate edges from frontier order, "
                "compare the values before each choice and update"
            )
    focus = {
        "text": _EVIDENCE,
        "definition": "point to the feature that makes the definition apply",
        "diagram": "label connections and trace the decisive path, marking omitted branches",
        "plot": "keep the scale and reference fixed, mark the decisive change on the curve",
        "figure": "locate the relevant feature in the whole figure before isolating it",
        "example": "follow the givens through each deciding step to the result",
        "derivation": (
            "build the rule from one input. Keep its operands visible. "
            "Check each line and its reason for equations to show with source_latex"
        ),
        "code": "mark the line and distinguish saved values from live state before each write",
        "table": "align comparable entries and show which inputs select or produce the result",
    }.get(kind, "show the givens, what determines the choice and how to check the result")
    return f"{ref} ({kind}): {focus}"


def _recall_hint(unit: Unit, study: StudyContent) -> str:
    """Suggest one earlier section to inspect. A shared title alone can mean different things."""
    summary = unit.summary.casefold()
    goals = "\n".join(o.text for o in unit.objectives).casefold()
    for prior in study.units:
        if prior.key == unit.key:
            break
        for start, head in enumerate(prior.blocks):
            title = (head.title or "").casefold()
            if not title or title not in summary or title not in goals or len(title.split()) < 2:
                continue
            phrase = re.compile(rf"(?<!\w){re.escape(title)}(?!\w)")
            if not phrase.search(summary) or not phrase.search(goals):
                continue
            # Include subsections, stopping at the next peer even in long units
            # where the outline groups several sections into a single chapter.
            end = start
            for block in prior.blocks[start + 1 :]:
                if block.title and block.level <= head.level:
                    break
                end += 1
            if any(
                b.kind in {"derivation", "example", "walkthrough", "diagram", "figure", "plot"}
                for b in prior.blocks[start : end + 1]
            ):
                ref = f"{prior.key} blocks[{start}]"
                if end > start:
                    ref += f" through blocks[{end}]"
                return (
                    f" Check {ref} for a relevant example. If needed, show how one familiar "
                    "input maps to the new picture before using the general rule."
                )
    return ""


def _unit(unit: Unit, beat: _Beats, study: StudyContent | None = None) -> Json:
    sections_ = sections(unit)
    point = f"{PLACEHOLDER} name the knowledge point"
    # Suggest a real starting state without claiming coverage of the full example.
    cases = [
        f"blocks[{i}] ({block.kind})"
        for i, block in enumerate(unit.blocks)
        if block.kind in {"walkthrough", "example", "diagram", "figure", "plot", "derivation"}
    ]
    opening = (
        f"{PLACEHOLDER} show one unresolved case with the first sentence. "
        "Point out what to follow and how to read it. Keep the outcome hidden."
    )
    if cases:
        opening += " Consider " + ", ".join(cases[:3]) + " for the starting picture."
    if study:
        opening += _recall_hint(unit, study)
    overview = [_locator(unit, "summary", "summary")] + [
        _locator(unit, "objective", objective.key) for objective in unit.objectives
    ]
    groups: list[tuple[str, list[Json], Json]] = [
        (
            "Overview",
            [
                beat("overview", chunk, "what to decide about the visible case", intent=opening)
                for chunk in _chunks(overview)
            ],
            {},
        )
    ]
    # A section with a derivation gets one mechanism beat, not one beat per block: a beat per
    # formula block made a survey that names every formula and teaches none. Its other blocks
    # start on the page; move one into a beat only when the mechanism needs it. A section
    # without a derivation keeps a beat per block: merged, a beat said more than its picture
    # showed (lab round vq4, FAI control: 3 lost steps against 0 with a beat per block).
    left: list[Json] = []
    for section in sections_:
        first = unit.blocks[section[0]]
        title = getattr(first, "title", None) or f"{PLACEHOLDER} chapter title"
        if not any(unit.blocks[i].kind == "derivation" for i in section):
            beats = [
                beat(
                    "instance"
                    if unit.blocks[i].kind in {"example", "walkthrough"}
                    else "mechanism",
                    [_locator(unit, "block", f"blocks[{i}]")],
                    f"what blocks[{i}] teaches",
                    intent=f"{PLACEHOLDER} {_picture(unit.blocks[i], f'blocks[{i}]')}",
                    point=point,
                )
                for i in section
            ]
            groups.append((str(title)[:150], beats, {}))
            continue
        lead = next(
            i for i in section if unit.blocks[i].kind in {"derivation", "example", "walkthrough"}
        )
        related = [
            f"blocks[{i}] ({unit.blocks[i].kind})"
            for i in section
            if i != lead
            and unit.blocks[i].kind
            in {"figure", "diagram", "walkthrough", "grid", "plot", "example", "derivation"}
        ]
        picture = _picture(unit.blocks[lead], f"blocks[{lead}]")
        if related:
            refs = ", ".join(related)
            if len(picture) + len(refs) > 450:
                refs = f"blocks[{section[0]}] through blocks[{section[-1]}]"
            picture = (
                f"{picture.rstrip('.')}. Inspect {refs}. Work each critical case in full. "
                "Move its locators into the relevant beats. Separate distinct questions."
            )
        beats = [
            beat(
                "instance" if unit.blocks[lead].kind in {"example", "walkthrough"} else "mechanism",
                [_locator(unit, "block", f"blocks[{lead}]")],
                f"how blocks[{lead}] works, shown step by step",
                intent=f"{PLACEHOLDER} {picture}",
                point=point,
            )
        ]
        groups.append((str(title)[:150], beats, {}))
        for i in section:
            if i == lead:
                continue
            block = unit.blocks[i]
            name = getattr(block, "title", None) or getattr(block, "term", None) or block.kind
            left.append(
                {
                    "locator": _locator(unit, "block", f"blocks[{i}]"),
                    "reason": f"{PLACEHOLDER} {block.kind} '{str(name)[:60]}': teach it in a beat "
                    "or give the `part` of the series that teaches it",
                }
            )
    groups.append(
        (
            "Recap",
            [
                beat(
                    "recap",
                    [_locator(unit, "summary", "summary")],
                    "the opening choice, the decisive evidence and when the result applies",
                )
            ],
            {},
        )
    )
    return {
        "unit": unit.key,
        "unit_hash": teaching_hash(unit),
        "objectives": [objective.key for objective in unit.objectives],
        "symbols": _symbols(unit.model_dump(mode="json")),
        "chapters": _chapters(groups),
        "left_to_page": left,
    }


def _step_picture(
    key: str, explanation: str | tuple[Block, ...], check: Check | None = None
) -> str:
    # A self-check puts the working in the model answer. The explanation can
    # supply a missing step or just commentary. Never take the givens in
    # step.blocks for worked answers or copy a solution into a draft label.
    model = check.model_answer if check and check.kind == "self_check" else None
    if check and check.kind == "self_check" and check.format == "code":
        ref = "check.solution_code" if check.solution_code else "check.model_answer"
        return (
            f"{key} {ref}: trace the decisive line on the given input. "
            "Use the explanation to connect the change to the result."
        )
    blocks = [
        (f"{name}[{i}]", block)
        for name, items in (("check.model_answer", model), ("explanation", explanation))
        if isinstance(items, tuple)
        for i, block in enumerate(items)
    ]
    prompt = (
        "If the source contrasts methods, show where a wrong method diverges and why. "
        "Build unfamiliar notation from the same input"
    )
    if not blocks:
        return f"{key}: {_EVIDENCE}. Show why the method fits before using it"

    def priority(entry: tuple[str, Block]) -> int:
        block = entry[1]
        if block.kind in {"walkthrough", "derivation", "example"}:
            return 0
        if block.kind == "text" and block.steps:
            return 1
        if block.kind in {"diagram", "figure", "code", "plot"}:
            return 2
        if isinstance(block, TableBlock):
            return 3
        if block.kind in {"text", "definition", "callout"}:
            return 5
        return 4

    ref, lead = min(blocks, key=priority)
    picture = _picture(lead, f"{key} {ref}")
    if isinstance(lead, TableBlock):
        picture = f"{picture.rstrip('.')}. {prompt}"
    if model:
        other = "explanation" if ref.startswith("check.") else "check.model_answer"
        companion = min(
            (entry for entry in blocks if entry[0].startswith(other)),
            key=priority,
            default=None,
        )
        if companion:
            other = companion[0]
        picture = f"{picture.rstrip('.')}. Also inspect {other}."
    return picture


def _exercise(exercise: Exercise, group: str, beat: _Beats) -> Json:
    statement = [
        _locator(exercise, "statement", f"statement[{i}]") for i in range(len(exercise.statement))
    ]
    setup = [
        beat(
            "setup",
            chunk,
            "the givens and what is asked",
            intent=(
                f"{PLACEHOLDER} show the problem and point to where the learner can start. "
                "Keep the answer hidden. Explain each later tool just before using it."
            ),
        )
        for chunk in _chunks(statement)
    ]
    answers = exercise.solution.answers
    groups: list[tuple[str, list[Json], Json]] = []
    if len(answers) > 1:
        groups.append(("The problem", setup, {}))
    for index, answer in enumerate(answers):
        label = getattr(answer, "label", None)
        steps = [s for s in exercise.steps if s.part == label] or (
            list(exercise.steps) if len(answers) == 1 else []
        )
        target = _locator(exercise, "answer", f"answers[{index}]")
        method = [_locator(exercise, "step", steps[0].key)] if steps else [target]
        # A single problem is already its own setup. Only a shared statement
        # needs a separate chapter before introducing each part.
        beats = (
            setup
            if len(answers) == 1
            else [beat("setup", [target], f"what part {index + 1} asks, with the givens alone")]
        )
        strategy = beat(
            "strategy", method, f"which condition in part {index + 1} selects the method"
        )
        if index == 0 and exercise.prerequisites:
            strategy["intent"] = (
                f"{PLACEHOLDER} show why this method fits. Check the linked prerequisites "
                "for a worked case. Show the first unfamiliar operation on an input "
                "before combining it with another rule."
            )
        beats.append(strategy)
        beats += [
            beat(
                "work",
                [_locator(exercise, "step", s.key)],
                f"the working of step {s.key}",
                intent=f"{PLACEHOLDER} " + _step_picture(s.key, s.explanation, s.check),
            )
            for s in steps
        ] or [beat("work", [target], "the working")]
        beats += [
            beat("verify", [target], f"an independent check against part {index + 1}'s givens"),
            beat("answer", [target], f"part {index + 1}'s checked result with its conditions"),
        ]
        title = f"Part {label}" if label else f"{PLACEHOLDER} chapter title"
        for chunk in _chunks(beats, 40):
            groups.append((str(title)[:150], chunk, {"answer": target}))
    return {
        "exercise": {"set": group, "exercise": exercise.key},
        "exercise_hash": teaching_hash(exercise),
        "symbols": _symbols(exercise.model_dump(mode="json")),
        "answers": [_locator(exercise, "answer", f"answers[{i}]") for i in range(len(answers))],
        "chapters": _chapters(groups),
    }


def _pattern(pattern: Pattern, beat: _Beats) -> Json:
    def at(kind: str, ref: str) -> Json:
        return _locator(pattern, kind, ref)

    cues = [at("cue", f"cues[{i}]") for i in range(len(pattern.cues))]
    opening = [beat("cue", chunk, "when this pattern applies") for chunk in _chunks(cues)]
    method: list[Json] = []
    for i, step in enumerate(pattern.workflow):
        method.append(
            beat(
                "step",
                [at("workflow", f"workflow[{i}]")],
                f"step {i + 1} and what it applies",
                shown=1,
            )
        )
        method.extend(
            beat(
                "case",
                [at("case", f"workflow[{i}].cases[{j}]")],
                f"case {j + 1} of step {i + 1}",
                shown=1,
            )
            for j in range(len(step.cases))
        )
    worked = [
        beat(
            "example",
            [at("example", "examples[0]"), at("workflow", f"workflow[{i}]")],
            f"step {i + 1} of the worked example",
            shown=1,
        )
        for i in range(len(pattern.workflow))
    ]
    groups: list[tuple[str, list[Json], Json]] = [
        ("When it applies", opening, {}),
        ("The method", method, {}),
        ("Worked example", worked, {}),
    ]
    if pattern.pitfalls:
        groups.append(
            (
                "Pitfalls",
                [
                    beat(
                        "pitfall",
                        [at("pitfall", f"pitfalls[{i}]")],
                        f"pitfall {i + 1}: wrong, then right",
                        shown=2,
                    )
                    for i in range(len(pattern.pitfalls))
                ],
                {},
            )
        )
    closing = [at("marking", "marking")] if pattern.marking else []
    closing += [at("variation", f"variations[{i}]") for i in range(len(pattern.variations))]
    groups.append(
        (
            "Recap",
            [
                beat("recap", chunk, "the steps in order")
                for chunk in _chunks(closing or [at("workflow", "workflow[0]")])
            ],
            {},
        )
    )
    left = [
        {
            "locator": at("example", f"examples[{i}]"),
            "reason": f"{PLACEHOLDER} repeats case N, or work it in its own chapter",
        }
        for i in range(1, len(pattern.examples))
    ]
    return {
        "pattern": pattern.key,
        "pattern_hash": teaching_hash(pattern),
        "symbols": _symbols(pattern.model_dump(mode="json")),
        "chapters": _chapters(groups),
        "left_to_page": left,
    }


def video(root: Path, stem: str, language: str = "en") -> dict[str, JsonValue]:
    from tum_mcp.course.media.video_content import CURRENT_RULES, StoryboardFile
    from tum_mcp.course.media.video_density import working_math
    from tum_mcp.course.media.video_project import _planned, videos
    from tum_mcp.course.media.video_sources import read_sources

    path = videos(root, f"storyboards/{stem}.json")
    if path.exists():
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"videos/storyboards/{stem}.json exists; an outline is only a new draft.",
        )
    sources = read_sources(root)
    identity = _planned(root, stem)
    source = sources.get(identity)
    beat = _Beats()
    match source.data:
        case Unit() as unit:
            body = _unit(unit, beat, sources.study)
            # A later part of the unit's series ("study/unit#2") is that part of the series.
            body["part"] = int(identity.partition("#")[2] or 1)
            concepts = _concepts(unit, sources.study, unit.key)
        case Exercise() as exercise:
            body = _exercise(exercise, source.exercise.set if source.exercise else "", beat)
            concepts = _concepts(exercise, sources.study)
        case Pattern() as pattern:
            body = _pattern(pattern, beat)
            concepts = _concepts(pattern, sources.study)
    board = {
        "video": stem,
        "rules": CURRENT_RULES,
        "title": str(source.data.title)[:150],
        "language": language,
        **body,
        "concepts": concepts,
    }
    StoryboardFile.model_validate(board)
    working = working_math(source.data)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(board, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {
        "storyboard": f"videos/storyboards/{stem}.json",
        "beats": beat.count,
        "to_write": len(unwritten(board)),
        **({"working": working} if working else {}),
    }


def _source(value: str) -> tuple[str, str, str | None]:
    kind, _, key = value.partition(":")
    group, _, key = key.rpartition("/") if kind == "exercise" else ("", "", key)
    if kind not in {"unit", "exercise", "pattern", "concept"} or not key:
        raise CampusError(
            Code.INVALID_RESPONSE,
            "Name sources as unit:KEY, exercise:SET/KEY, pattern:KEY or concept:KEY.",
        )
    return kind, key, group or None


def _infer_audio_mode(kinds: set[str]) -> AudioMode:
    if kinds in ({"unit"}, {"exercise"}):
        return "preview"
    if kinds <= {"concept", "pattern"}:
        return "revision"
    raise CampusError(
        Code.INVALID_RESPONSE,
        "Cannot infer one audio mode for mixed sources. Plan separate tracks for Study units, "
        "Exercises and Exam entries.",
    )


def _slug_key(text: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")[:80]
    if not slug or not slug[0].isalnum():
        slug = fallback
    return slug


def _unit_audio_chapters(
    unit: Unit,
    ref: Json,
    wanted_pairs: list[tuple[str, str]],
    used_chapter_keys: set[str],
) -> list[Json]:
    """Group a Study unit's assigned blocks by section headings (with heavy walkthroughs split
    into their own chapters) instead of lumping all blocks into one giant chapter."""
    from tum_mcp.course.content.study import WalkthroughBlock

    wanted_blocks: dict[int, tuple[str, str]] = {}
    wanted_other: list[tuple[str, str]] = []
    for part_kind, part_ref in wanted_pairs:
        if part_kind == "block" and part_ref.startswith("blocks[") and part_ref.endswith("]"):
            wanted_blocks[int(part_ref[7:-1])] = (part_kind, part_ref)
        else:
            wanted_other.append((part_kind, part_ref))

    groups: list[tuple[str, str, list[tuple[str, str]]]] = []
    for sec_idx, block_indices in enumerate(sections(unit), 1):
        sec_blocks = [i for i in block_indices if i in wanted_blocks]
        if not sec_blocks:
            continue
        sec_title = str(
            getattr(unit.blocks[sec_blocks[0]], "title", None)
            or getattr(unit.blocks[block_indices[0]], "title", None)
            or f"{unit.title} — Section {sec_idx}"
        )[:150]
        bucket: list[tuple[str, str]] = []
        for bi in sec_blocks:
            blk = unit.blocks[bi]
            if isinstance(blk, WalkthroughBlock) and len(blk.steps) > 8:
                if bucket:
                    groups.append(
                        (_slug_key(sec_title, f"{unit.key}-s{sec_idx}"), sec_title, bucket)
                    )
                    bucket = []
                wt_title = str(blk.title or f"{sec_title} Walkthrough")[:150]
                groups.append(
                    (
                        _slug_key(wt_title, f"{unit.key}-walk-{bi}"),
                        wt_title,
                        [wanted_blocks[bi]],
                    )
                )
            else:
                bucket.append(wanted_blocks[bi])
        if bucket:
            groups.append((_slug_key(sec_title, f"{unit.key}-s{sec_idx}"), sec_title, bucket))

    if not groups:
        groups.append((unit.key, str(unit.title)[:150], list(wanted_pairs)))
    elif wanted_other:
        # Attach objectives/summary to the final chapter (or first if single chapter) so every
        # required part is covered by construction without creating an empty meta-chapter.
        groups[-1][2].extend(wanted_other)

    chapters: list[Json] = []
    for base_key, ch_title, pairs in groups:
        covers = [ref | {"locator": _locator(unit, k, r)} for k, r in pairs]
        for n, chunk in enumerate(_chunks(covers, 200), 1):
            ckey = f"{base_key}-{n}"[:100] if len(covers) > 200 else base_key[:100]
            suffix = 2
            while ckey in used_chapter_keys:
                ckey = f"{base_key[:95]}-{suffix}"
                suffix += 1
            used_chapter_keys.add(ckey)
            chapters.append(
                {
                    "key": ckey,
                    "title": ch_title,
                    "covers": chunk,
                    "sentences": [
                        f"{PLACEHOLDER} open by naming {ch_title}, then teach each covered part."
                    ],
                }
            )
    return chapters


def _exercise_audio_chapters(
    exercise: Exercise,
    ref: Json,
    wanted_pairs: list[tuple[str, str]],
    used_chapter_keys: set[str],
) -> list[Json]:
    """Group a multi-part exercise into a shared setup chapter (when shared statement blocks
    precede the first part) plus one chapter per part in `exercise.parts`, keeping each part's
    statement block(s), steps, and solution answer together."""
    if not exercise.parts or not exercise.part_blocks:
        covers = [ref | {"locator": _locator(exercise, k, r)} for k, r in wanted_pairs]
        chapters: list[Json] = []
        base = exercise.key[:100]
        for n, chunk in enumerate(_chunks(covers, 200), 1):
            ckey = f"{base}-{n}"[:100] if len(covers) > 200 else base
            suffix = 2
            while ckey in used_chapter_keys:
                ckey = f"{base[:95]}-{suffix}"
                suffix += 1
            used_chapter_keys.add(ckey)
            chapters.append(
                {
                    "key": ckey,
                    "title": str(exercise.title)[:150],
                    "covers": chunk,
                    "sentences": [
                        f"{PLACEHOLDER} open by naming {exercise.title}, then walk the solution."
                    ],
                }
            )
        return chapters

    wanted_set = set(wanted_pairs)
    key_to_stmt_idx = {blk.key: i for i, blk in enumerate(exercise.statement) if blk.key}
    part_starts = [
        (part, key_to_stmt_idx[exercise.part_blocks[part]])
        for part in exercise.parts
        if exercise.part_blocks.get(part) in key_to_stmt_idx
    ]
    groups: list[tuple[str, str, list[tuple[str, str]]]] = []
    consumed: set[tuple[str, str]] = set()

    first_start = part_starts[0][1] if part_starts else len(exercise.statement)
    setup_pairs = [
        ("statement", f"statement[{i}]")
        for i in range(first_start)
        if ("statement", f"statement[{i}]") in wanted_set
    ]
    if setup_pairs:
        consumed.update(setup_pairs)
        groups.append(
            (
                _slug_key(f"{exercise.key}-setup", f"{exercise.key}-setup"),
                f"{exercise.label}: Setup"[:150],
                setup_pairs,
            )
        )

    for idx, (part, start_i) in enumerate(part_starts):
        end_i = part_starts[idx + 1][1] if idx + 1 < len(part_starts) else len(exercise.statement)
        bucket: list[tuple[str, str]] = []
        for s_i in range(start_i, end_i):
            pair = ("statement", f"statement[{s_i}]")
            if pair in wanted_set and pair not in consumed:
                bucket.append(pair)
                consumed.add(pair)
        for st in exercise.steps:
            if st.part == part:
                pair = ("step", st.key)
                if pair in wanted_set and pair not in consumed:
                    bucket.append(pair)
                    consumed.add(pair)
        if idx < len(exercise.solution.answers):
            pair = ("answer", f"answers[{idx}]")
            if pair in wanted_set and pair not in consumed:
                bucket.append(pair)
                consumed.add(pair)
        if bucket:
            part_title = f"Part {part}" if not part.lower().startswith("part") else part
            groups.append(
                (
                    _slug_key(f"{exercise.key}-{part}", f"{exercise.key}-part-{idx + 1}"),
                    f"{exercise.label}: {part_title}"[:150],
                    bucket,
                )
            )

    leftover = [pair for pair in wanted_pairs if pair not in consumed]
    if leftover:
        if groups:
            groups[-1][2].extend(leftover)
        else:
            groups.append((exercise.key[:100], str(exercise.title)[:150], leftover))

    chapters = []
    for base_key, ch_title, pairs in groups:
        covers = [ref | {"locator": _locator(exercise, k, r)} for k, r in pairs]
        for n, chunk in enumerate(_chunks(covers, 200), 1):
            ckey = f"{base_key}-{n}"[:100] if len(covers) > 200 else base_key[:100]
            suffix = 2
            while ckey in used_chapter_keys:
                ckey = f"{base_key[:95]}-{suffix}"
                suffix += 1
            used_chapter_keys.add(ckey)
            chapters.append(
                {
                    "key": ckey,
                    "title": ch_title,
                    "covers": chunk,
                    "sentences": [
                        f"{PLACEHOLDER} open by naming {ch_title}, then walk each step cleanly."
                    ],
                }
            )
    return chapters


def audio(
    root: Path,
    stem: str,
    sources: list[str] | None = None,
    title: str | None = None,
    *,
    mode: AudioMode | None = None,
    key: str | None = None,
) -> dict[str, JsonValue]:
    from tum_mcp.course.media.audio_project import CategoryScript, _default_key, _documents
    from tum_mcp.course.media.audio_project import audio as folder
    from tum_mcp.course.media.video_project import _read

    path = folder(root, f"categories/{stem}.json")
    if path.exists():
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"audio/categories/{stem}.json exists; an outline is only a new draft.",
        )
    study, exam, exercises = _documents(root)
    plan_record = _read(folder(root, "plan.json"), AudioPlan)
    planned = (
        next(
            (
                entry
                for entry in plan_record.categories.values()
                if entry.pending != "removed" and entry.stem == stem
            ),
            None,
        )
        if plan_record
        else None
    )

    parsed_sources: list[tuple[str, str, str | None]] = []
    if planned is not None:
        if mode is not None and planned.mode is not None and mode != planned.mode:
            raise CampusError(
                Code.WORKSPACE_CONFLICT,
                f"Planned stem '{stem}' has mode '{planned.mode}', not '{mode}'.",
            )
        if key is not None and key != planned.key:
            raise CampusError(
                Code.WORKSPACE_CONFLICT,
                f"Planned stem '{stem}' has key '{planned.key}', not '{key}'.",
            )
        parsed_sources = [(u.kind, u.unit, u.set) for u in planned.units]
        if sources:
            requested = [_source(v) for v in sources]
            if requested != parsed_sources:
                raise CampusError(
                    Code.WORKSPACE_CONFLICT,
                    f"Planned stem '{stem}' owns sources different from --source; "
                    "update the plan first.",
                )
        resolved_mode: AudioMode = (
            planned.mode or mode or _infer_audio_mode({k for k, _, _ in parsed_sources})
        )
        resolved_key = planned.key
        resolved_title = title or planned.title
        series_payload = planned.series.model_dump(mode="json") if planned.series else None
    else:
        if not sources:
            raise CampusError(
                Code.ACTION_REQUIRED,
                "Pass at least one --source (or plan this stem with audio-notes plan first).",
            )
        parsed_sources = [_source(v) for v in sources]
        kind_list = [kind for kind, _, _ in parsed_sources]
        kinds = set(kind_list)
        resolved_mode = mode or _infer_audio_mode(kinds)
        if err := mode_source_error(resolved_mode, kind_list):
            raise CampusError(Code.INVALID_RESPONSE, err)
        resolved_key = _default_key(stem, resolved_mode, kinds, key)
        resolved_title = title or ""
        series_payload = None

    assigned_by_target: dict[str, list[tuple[str, str]]] = {}
    if planned is not None and planned.assigned:
        for entry in planned.assigned:
            assigned_by_target.setdefault(entry.target, []).append(entry.pair)

    planned_hashes = (
        {u.target: u.semantic_sha256 for u in planned.units}
        if planned is not None and (planned.assigned or planned.series is not None)
        else {}
    )
    units: list[Json] = []
    chapters: list[Json] = []
    used_chapter_keys: set[str] = set()
    first_title = ""
    for kind, item_key, group in parsed_sources:
        item = find(study, exercises, exam, kind, item_key, group)
        if item is None:
            label = f"{kind}:{group}/{item_key}" if group else f"{kind}:{item_key}"
            raise CampusError(Code.STALE_RESULT, f"'{label}' is not a prepared source.")
        first_title = first_title or str(item.title)
        ref: Json = {"kind": kind, "unit": item_key, **({"set": group} if group else {})}
        units.append(ref)
        target_id = (
            f"exercises/{group}/{item_key}"
            if kind == "exercise"
            else (f"study/{item_key}" if kind == "unit" else f"exam/{kind}s/{item_key}")
        )
        if target_id in planned_hashes and teaching_hash(item) != planned_hashes[target_id]:
            raise CampusError(
                Code.STALE_RESULT,
                f"Source '{target_id}' changed since audio/plan.json was written; run "
                "`tum-mcp audio-notes plan` again before outlining.",
            )
        wanted_pairs = (
            assigned_by_target[target_id]
            if target_id in assigned_by_target
            else list(required_parts_for_mode(item, resolved_mode))
        )
        if resolved_mode != "preview" and isinstance(item, Unit):
            chapters.extend(_unit_audio_chapters(item, ref, wanted_pairs, used_chapter_keys))
            continue
        if resolved_mode != "preview" and isinstance(item, Exercise):
            chapters.extend(_exercise_audio_chapters(item, ref, wanted_pairs, used_chapter_keys))
            continue
        covers = [ref | {"locator": _locator(item, k, r)} for k, r in wanted_pairs]
        base_chapter_key = f"{kind}-{item_key}" if kind in {"concept", "pattern"} else item_key
        for n, chunk in enumerate(_chunks(covers, 200), 1):
            ckey = f"{base_chapter_key}-{n}"[:100] if len(covers) > 200 else base_chapter_key[:100]
            suffix = 2
            while ckey in used_chapter_keys:
                ckey = f"{base_chapter_key[:95]}-{suffix}"
                suffix += 1
            used_chapter_keys.add(ckey)
            chapters.append(
                {
                    "key": ckey,
                    "title": str(item.title)[:150],
                    "covers": chunk,
                    "sentences": [
                        f"{PLACEHOLDER} prepare the first attempt without giving an answer."
                        if resolved_mode == "preview" and kind == "exercise"
                        else f"{PLACEHOLDER} show what changes and what to notice in the reading."
                        if resolved_mode == "preview"
                        else f"{PLACEHOLDER} open by naming {item.title}, then say each part."
                    ],
                }
            )
    from tum_mcp.course.media.video_content import VoiceFile

    voice_file = _read(folder(root, "voice.json"), VoiceFile)
    profiles = voice_file.profiles if voice_file else {}
    selected_voice = next(iter(profiles), "narrator")
    if planned is not None:
        if planned.voice_key is not None:
            selected_voice = planned.voice_key
        elif planned.voice is not None:
            matched_voice = next(
                (vkey for vkey, vprof in profiles.items() if vprof == planned.voice), None
            )
            if matched_voice is not None:
                selected_voice = matched_voice
    script: Json = {
        "rules": CURRENT_AUDIO_RULES,
        "mode": resolved_mode,
        "key": resolved_key,
        "stem": stem,
        "title": (resolved_title or first_title)[:150],
        "voice": selected_voice,
        "units": units,
        "chapters": chapters,
    }
    if series_payload is not None:
        script["series"] = series_payload
    CategoryScript.model_validate(script)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(script, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {
        "script": f"audio/categories/{stem}.json",
        "key": resolved_key,
        "mode": resolved_mode,
        "rules": CURRENT_AUDIO_RULES,
        "chapters": len(chapters),
        "to_write": len(unwritten(script)),
    }
