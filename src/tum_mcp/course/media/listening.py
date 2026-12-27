"""Machine listening for published narration: speech recognition aligned with the script and
its planned timing. It checks what was said and when, not how natural the voice sounds."""

import array
import hashlib
import json
import math
import re
import shutil
import tempfile
import wave
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from difflib import SequenceMatcher
from pathlib import Path
from typing import Final, NotRequired, TypedDict

from pydantic import Field, ValidationError

from tum_mcp.course.media.inventory import MediaItem
from tum_mcp.course.media.video_content import canonical, sha256
from tum_mcp.course.project.models import Digest
from tum_mcp.course.project.store import confined
from tum_mcp.course.review.media import covers_duration
from tum_mcp.course.review.media_projection import file_hash
from tum_mcp.course.review.models import MediaEvidence
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write
from tum_mcp.settings import Frozen

METHOD_VERSION: Final = 4
LEGACY_METHOD_VERSIONS: Final = frozenset({2, 3, METHOD_VERSION})
WINDOW = 590.0
STEP = 580.0
MATCH_FLOOR = 0.8
OFFSET_LIMIT = 0.75
GAP = 3
PACE = (100, 185)
NEGATIONS = {"not", "no", "never", "cannot", "without", "none", "neither", "nor", "unless"}
ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
GERMAN_NUMBERS = (
    "null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn "
    "vierzehn fünfzehn sechzehn siebzehn achtzehn neunzehn zwanzig"
).split()
GERMAN_TENS = "_ _ zwanzig dreißig vierzig fünfzig sechzig siebzig achtzig neunzig".split()


def _german_integer(number: int) -> str:
    if number < 20:
        return GERMAN_NUMBERS[number]
    if number < 100:
        tens, ones = divmod(number, 10)
        unit = "ein" if ones == 1 else GERMAN_NUMBERS[ones]
        return (unit + "und" if ones else "") + GERMAN_TENS[tens]
    if number < 1000000:
        scale, word = (100, "hundert") if number < 1000 else (1000, "tausend")
        high, low = divmod(number, scale)
        return (
            ("ein" if high == 1 else _german_integer(high))
            + word
            + (_german_integer(low) if low else "")
        )
    return str(number)


GERMAN_CRITICAL = {_german_integer(n) for n in range(100)} | set(
    "nicht nie kein keine keinen keiner keinem keines ohne niemals weder noch außer höchstens "
    "mindestens größer kleiner vor nach links rechts komma prozent sekunden meter".split()
)
SIGN_OR_NUMBER = (
    NEGATIONS
    | set(ONES)
    | set(TENS[2:])
    | {
        "minus",
        "negative",
        "plus",
        "positive",
        "point",
        "hundred",
        "thousand",
        "million",
        "billion",
    }
)
# Directional, boundary and clock-convention tokens whose swap flips technical meaning.
MEANING_TOKENS = frozenset(
    {
        "before",
        "after",
        "given",
        "upper",
        "lower",
        "minimum",
        "maximum",
        "raw",
        "adjusted",
        "unadjusted",
        "strictly",
    }
)
# Multi-word logical/inequality/quantifier spans checked longest-first so 'if and only if' does
# not double-count 'only if', and 'less than or equal' does not double-count 'less than'.
MEANING_SPANS: tuple[tuple[str, ...], ...] = (
    ("if", "and", "only", "if"),
    ("less", "than", "or", "equal"),
    ("greater", "than", "or", "equal"),
    ("only", "if"),
    ("at", "least"),
    ("at", "most"),
    ("strictly", "less"),
    ("strictly", "greater"),
    ("less", "than"),
    ("greater", "than"),
    ("for", "all"),
    ("for", "every"),
    ("there", "exists"),
    ("for", "some"),
)
_GIVEN_STOPWORDS = frozenset(
    {"the", "a", "an", "of", "probability", "that", "is", "are", "be", "not", "no"}
)
_CLAUSE_BOUNDARIES = frozenset(
    {
        "and",
        "or",
        "by",
        "times",
        "equals",
        "plus",
        "minus",
        "divided",
        "over",
        "whereas",
        "while",
        "but",
        "then",
        "if",
        "when",
        "so",
        "for",
        "versus",
        "vs",
    }
)
_QUANTIFIER_SPANS = frozenset(
    {("for", "all"), ("for", "every"), ("there", "exists"), ("for", "some")}
)
_OPERAND_SKIP = frozenset({"the", "a", "an", "to", "or", "equal"})


def _span_occurrences(seq: list[str]) -> list[tuple[int, int, tuple[str, ...]]]:
    """Find non-overlapping occurrences of protected multi-word spans longest-first,
    returned in left-to-right token occurrence order."""
    used = [False] * len(seq)
    found: list[tuple[int, int, tuple[str, ...]]] = []
    for span in MEANING_SPANS:
        n = len(span)
        idx = 0
        while idx + n <= len(seq):
            if not any(used[idx : idx + n]) and tuple(seq[idx : idx + n]) == span:
                found.append((idx, idx + n, span))
                for pos in range(idx, idx + n):
                    used[pos] = True
                idx += n
            else:
                idx += 1
    found.sort(key=lambda item: item[0])
    return found


def _right_operand(seq: list[str], end: int) -> str | None:
    cursor = end
    while cursor < len(seq):
        tok = seq[cursor]
        if tok in _CLAUSE_BOUNDARIES:
            return None
        if tok not in _OPERAND_SKIP:
            return tok
        cursor += 1
    return None


def _span_sequence_edits(
    want: list[str],
    got: list[str],
    timings: list[tuple[float, float]],
) -> list[tuple[str, list[str], list[str], float | None, float | None]]:
    """Position-aware ordered comparison of protected multi-word spans and bound operands."""
    want_occ = _span_occurrences(want)
    got_occ = _span_occurrences(got)
    want_seq = [span for _, _, span in want_occ]
    got_seq = [span for _, _, span in got_occ]
    edits: list[tuple[str, list[str], list[str], float | None, float | None]] = []

    def _span_timing(occ_list: list[tuple[int, int, tuple[str, ...]]], lo: int, hi: int):
        if not timings or not occ_list:
            return (timings[0][0] if timings else None, timings[-1][1] if timings else None)
        idx_lo = min(lo, len(occ_list) - 1)
        idx_hi = min(max(hi - 1, idx_lo), len(occ_list) - 1)
        t_start = timings[min(occ_list[idx_lo][0], len(timings) - 1)][0]
        t_end = timings[min(max(occ_list[idx_hi][1] - 1, 0), len(timings) - 1)][1]
        return t_start, t_end

    matcher = SequenceMatcher(None, want_seq, got_seq, autojunk=False)
    for op, a, b, c, d in matcher.get_opcodes():
        if op == "equal":
            # Check bound-variable swaps for matched quantifier spans (e.g. for all x there exists y
            # -> for all y there exists x).
            matched_q: list[tuple[tuple[str, ...], str | None, str | None, int]] = []
            for wi, gi in zip(range(a, b), range(c, d), strict=True):
                span = want_occ[wi][2]
                if span in _QUANTIFIER_SPANS:
                    w_op = _right_operand(want, want_occ[wi][1])
                    g_op = _right_operand(got, got_occ[gi][1])
                    matched_q.append((span, w_op, g_op, gi))
            all_w_ops = {w_op for _, w_op, _, _ in matched_q if w_op}
            for span, w_op, g_op, gi in matched_q:
                if (
                    w_op
                    and g_op
                    and w_op != g_op
                    and w_op.rstrip("s") != g_op.rstrip("s")
                    and (g_op in all_w_ops or (len(w_op) == 1 and len(g_op) == 1))
                ):
                    t0, t1 = _span_timing(got_occ, gi, gi + 1)
                    edits.append(("replace", [*span, w_op], [*span, g_op], t0, t1))
            continue
        exp = [word for span in want_seq[a:b] for word in span]
        hrd = [word for span in got_seq[c:d] for word in span]
        t0, t1 = _span_timing(got_occ, c, d)
        edits.append((op, exp, hrd, t0, t1))
    return edits


def _given_swaps(want: list[str], got: list[str]) -> list[tuple[list[str], list[str]]]:
    """Detect conditional direction inversion or cross-clause condition swaps across every
    'given' clause in a sentence."""
    want_pos = [idx for idx, tok in enumerate(want) if tok == "given"]
    got_pos = [idx for idx, tok in enumerate(got) if tok == "given"]
    if not want_pos or len(want_pos) != len(got_pos):
        return []

    def nearest(seq: list[str], pos: int, step: int) -> str | None:
        cursor = pos + step
        while 0 <= cursor < len(seq):
            tok = seq[cursor]
            if tok in _CLAUSE_BOUNDARIES:
                return None
            if tok not in _GIVEN_STOPWORDS:
                return tok
            cursor += step
        return None

    want_pairs = [(nearest(want, p, -1), nearest(want, p, 1)) for p in want_pos]
    got_pairs = [(nearest(got, p, -1), nearest(got, p, 1)) for p in got_pos]
    all_want_rights = {r for _, r in want_pairs if r}
    swaps: list[tuple[list[str], list[str]]] = []
    for (w_left, w_right), (g_left, g_right) in zip(want_pairs, got_pairs, strict=True):
        if w_left and w_right and w_left != w_right and w_left == g_right and w_right == g_left:
            swaps.append(([w_left, "given", w_right], [g_left, "given", g_right]))
        elif (
            len(want_pairs) >= 2
            and w_right
            and g_right
            and w_right != g_right
            and g_right in all_want_rights
        ):
            swaps.append(
                (
                    [*([] if not w_left else [w_left]), "given", w_right],
                    [*([] if not g_left else [g_left]), "given", g_right],
                )
            )
    return swaps


class TimedWord(TypedDict):
    word: str
    start: float
    end: float


class ExpectedSentence(TypedDict):
    key: str
    text: str
    start: float
    end: float
    pause_after: NotRequired[dict[str, float | str]]


class WordEdit(TypedDict):
    operation: str
    expected: list[str]
    heard: list[str]
    start: float | None
    end: float | None


class AlignedSentence(ExpectedSentence):
    heard: str
    match: float
    missing: list[str]
    gap: int
    offset: float | None
    spoken_words: int
    spoken_seconds: float
    first_word_start: NotRequired[float | None]
    last_word_end: NotRequired[float | None]
    critical_edits: list[WordEdit]
    rechecked: NotRequired[bool]


class ListeningCheck(TypedDict):
    match: float
    words_per_minute: int
    elapsed_words_per_minute: NotRequired[int]
    flags: list[str]
    sentence_flags: dict[str, list[str]]
    track_flags: list[str]
    pauses_checked: NotRequired[list[dict[str, float | str | bool | None]]]


class ListeningReceipt(Frozen):
    evidence: MediaEvidence
    publication_sha256: Digest
    dispositions: dict[str, str] = Field(default_factory=dict)


class ListeningReport(Frozen, extra="ignore"):
    item: str
    artifact_sha256: Digest
    duration: float = Field(gt=0, allow_inf_nan=False)
    method_version: int | None = None
    flags: list[str]
    sentence_flags: dict[str, list[str]] | None = None
    track_flags: list[str] | None = None


def _report_path(item: str) -> str:
    return f".tum-mcp/media-review/{item.replace('/', '-')}-listening.json"


def _receipt_path(root: Path, relative: str) -> Path:
    return confined(root, relative.removesuffix(".json") + ".receipt.json")


def _read_report(
    root: Path,
    item: str,
    artifact: str,
    publication: str,
    duration: float,
    tolerance: float,
    *,
    allowed_versions: frozenset[int] = frozenset({METHOD_VERSION}),
) -> tuple[ListeningReport, ListeningReceipt]:
    relative = _report_path(item)
    path = confined(root, relative)
    try:
        data = path.read_bytes()
    except FileNotFoundError as error:
        raise CampusError(Code.ACTION_REQUIRED, "Listening report is missing.") from error
    try:
        report = ListeningReport.model_validate_json(data)
    except ValidationError as error:
        raise CampusError(
            Code.INVALID_RESPONSE, "Listening report is corrupt. Run listen again."
        ) from error
    if report.method_version not in allowed_versions:
        raise CampusError(Code.ACTION_REQUIRED, "Listening method changed. Run listen again.")
    if report.item != item or report.artifact_sha256 != artifact:
        raise CampusError(Code.ACTION_REQUIRED, "Listening report belongs to a different artifact.")
    try:
        receipt = ListeningReceipt.model_validate_json(_receipt_path(root, relative).read_bytes())
    except (FileNotFoundError, ValidationError) as error:
        raise CampusError(
            Code.ACTION_REQUIRED, "Listening receipt is missing or corrupt. Run listen again."
        ) from error
    evidence = receipt.evidence
    if (
        evidence.path != relative
        or evidence.kind != "listening"
        or evidence.sha256 != sha256(data)
        or evidence.artifact_sha256 != artifact
    ):
        raise CampusError(Code.ACTION_REQUIRED, "Listening report changed. Run listen again.")
    if receipt.publication_sha256 != publication:
        raise CampusError(
            Code.ACTION_REQUIRED, "Published narration receipt changed. Run listen again."
        )
    if (
        abs(report.duration - duration) > tolerance
        or not covers_duration(evidence.intervals, duration, tolerance)
        or any(interval.end > duration + tolerance for interval in evidence.intervals)
    ):
        raise CampusError(
            Code.ACTION_REQUIRED, "Listening intervals do not cover the published track."
        )
    if report.sentence_flags is None or report.track_flags is None:
        raise CampusError(Code.INVALID_RESPONSE, "Listening report is missing flag details.")
    return report, receipt


def verify_listening(root: Path, item: MediaItem) -> str:
    """Require full current evidence with every sentence flag addressed."""
    if item.publication_sha256 is None:
        raise CampusError(Code.ACTION_REQUIRED, "Published narration receipt is missing.")
    is_v2_audio = item.modality == "audio" and int(item.projection.get("rules", 1) or 1) >= 2
    allowed = frozenset({METHOD_VERSION}) if is_v2_audio else LEGACY_METHOD_VERSIONS
    report, receipt = _read_report(
        root,
        item.item,
        item.artifact_sha256,
        item.publication_sha256,
        item.duration,
        1 / 30 if item.modality == "video" else 0.05,
        allowed_versions=allowed,
    )
    reasons = [
        flag
        for key, flags in (report.sentence_flags or {}).items()
        if not receipt.dispositions.get(key, "").strip()
        for flag in flags
    ]
    reasons.extend(report.track_flags or [])
    if reasons:
        raise CampusError(
            Code.ACTION_REQUIRED, f"Unresolved listening flags: {'; '.join(reasons)}."
        )
    return sha256(canonical(receipt.model_dump(mode="json")))


def _dispose(
    root: Path,
    item: str,
    artifact: str,
    publication: str,
    duration: float,
    tolerance: float,
    entries: tuple[str, ...],
    *,
    allowed_versions: frozenset[int] = frozenset({METHOD_VERSION}),
) -> dict:
    """Record author reasons against the already inspected, unchanged report."""
    report, receipt = _read_report(
        root,
        item,
        artifact,
        publication,
        duration,
        tolerance,
        allowed_versions=allowed_versions,
    )
    flagged = report.sentence_flags or {}
    reasons = dict(receipt.dispositions)
    supplied: set[str] = set()
    for entry in entries:
        key, _, reason = entry.partition("=")
        if key not in flagged:
            raise CampusError(Code.ACTION_REQUIRED, f"Unknown flagged sentence: {key}.")
        if not reason.strip():
            raise CampusError(Code.ACTION_REQUIRED, f"Provide a reason for sentence {key}.")
        if key in supplied:
            raise CampusError(Code.ACTION_REQUIRED, f"Give one reason for sentence {key}.")
        supplied.add(key)
        reasons[key] = reason.strip()
    updated = receipt.model_copy(update={"dispositions": reasons})
    private_write(
        _receipt_path(root, receipt.evidence.path), updated.model_dump_json(indent=2).encode()
    )
    return {
        "item": item,
        "flags": report.flags,
        "dispositions": reasons,
        "report": receipt.evidence.path,
        "evidence": [receipt.evidence.model_dump(mode="json", exclude_defaults=True)],
    }


def _integer(value: int) -> list[str]:
    if value < 20:
        return [ONES[value]]
    if value < 100:
        return [TENS[value // 10]] + ([ONES[value % 10]] if value % 10 else [])
    if value < 1000:
        rest = _integer(value % 100) if value % 100 else []
        return [ONES[value // 100], "hundred", *rest]
    if value < 10000:
        if value % 1000 == 0:
            return [ONES[value // 1000], "thousand"]
        # Four digits read as a year: 1956 "nineteen fifty six", 2005 "two thousand five".
        if 2000 <= value < 2010:
            return ["two", "thousand", *([ONES[value % 10]] if value % 10 else [])]
        if 1100 <= value < 2100:
            tail = _integer(value % 100) if value % 100 else ["hundred"]
            return [*_integer(value // 100), *tail]
        return [ONES[value // 1000], "thousand", *_integer(value % 1000)]
    return [str(value)]


_UNICODE_FRACTIONS: Final[dict[str, tuple[str, ...]]] = {
    "½": ("one", "half"),
    "¼": ("one", "quarter"),
    "¾": ("three", "quarters"),
    "⅓": ("one", "third"),
    "⅔": ("two", "thirds"),
    "⅛": ("one", "eighth"),
    "⅜": ("three", "eighths"),
    "⅝": ("five", "eighths"),
    "⅞": ("seven", "eighths"),
}


def _token_spans(text: str, language: str = "en") -> list[tuple[str, int, int]]:
    result: list[tuple[str, int, int]] = []
    mapping = dict(zip(ONES, GERMAN_NUMBERS, strict=False)) if language == "de" else {}
    mapping.update({"point": "komma", "twenty": "zwanzig"})
    for match in re.finditer(
        (r"[+−-]?\d+,\d+|" if language == "de" else "") + r"\d+(?:\s*\.\s*\d+){2,}|"
        r"[+−-]?(?:0\s*\.\s*\d+|(?i:zero)\s*\.\s*\d+|\d+(?:(?:\s+\.\s*|\.)\d+)?|\.\d+)|"
        r"[½¼¾⅓⅔⅛⅜⅝⅞]|"
        r"[A-ZÄÖÜ]?[a-zäöüß]+(?:['’][a-z]+)?|[A-ZÄÖÜ]+",
        text,
    ):
        raw = match.group().lower().replace("’", "'")
        if language == "de" and "," in raw:
            raw = raw.replace(",", ".")
        if raw in _UNICODE_FRACTIONS:
            words = list(_UNICODE_FRACTIONS[raw])
        elif raw[0].isdigit() and raw.count(".") >= 2:
            segments = [part.strip() for part in raw.split(".")]
            words = []
            for idx, seg in enumerate(segments):
                if idx:
                    words.append("point")
                words.extend(_integer(int(seg)))
        elif raw.startswith("zero") and "." in raw:
            _, _, fraction = "".join(raw.split()).partition(".")
            words = ["zero", "point", *(ONES[int(digit)] for digit in fraction)]
        elif raw[0] in "+−-." or raw[0].isdigit():
            prev = text[: match.start()]
            is_compound_hyphen = (
                raw[0] == "-"
                and bool(prev)
                and (
                    prev[-1].isalnum()
                    or (len(prev) >= 2 and prev[-1] == " " and prev[-2].isdigit())
                )
            )
            sign = (
                []
                if is_compound_hyphen
                else {"-": ["minus"], "−": ["minus"], "+": ["plus"]}.get(raw[0], [])
            )
            whole, _, fraction = "".join(raw.split()).lstrip("+−-").partition(".")
            if not sign and not fraction and len(whole) >= 2 and whole.startswith("0"):
                words = [ONES[int(digit)] for digit in whole]
            elif language == "de":
                words = [*sign, _german_integer(int(whole or "0"))]
            else:
                words = [*sign, *_integer(int(whole or "0"))]
            if fraction:
                words += ["point", *(ONES[int(digit)] for digit in fraction)]
        elif raw.endswith("n't"):
            base = raw[:-3]
            words = [{"ca": "can", "wo": "will", "sha": "shall"}.get(base, base), "not"]
        elif raw == "cannot":
            words = ["can", "not"]
        else:
            words = [raw.replace("'", "")]
        if language == "de":
            words = [mapping.get(word, word) for word in words]
        result.extend((word, match.start(), match.end()) for word in words)
    return result


def tokens(text: str, language: str = "en") -> list[str]:
    """Lowercase spoken words; digits become the words a narrator says for them."""
    return [word for word, _, _ in _token_spans(text, language)]


def _sentence_bounds(
    expected: list[ExpectedSentence] | list[AlignedSentence], index: int
) -> tuple[float, float]:
    """Half-open ownership interval [lower, upper) clipped at neighbor midpoints."""
    sentence = expected[index]
    lower, upper = sentence["start"] - 0.35, sentence["end"] + 0.35
    if index:
        lower = max(lower, (expected[index - 1]["end"] + sentence["start"]) / 2)
    if index + 1 < len(expected):
        upper = min(upper, (sentence["end"] + expected[index + 1]["start"]) / 2)
    return lower, upper


def _align_one(
    sentence: ExpectedSentence,
    words: list[TimedWord],
    lower: float,
    upper: float,
    language: str = "en",
) -> AlignedSentence:
    heard = [word for word in words if lower <= (word["start"] + word["end"]) / 2 < upper]
    want = tokens(sentence["text"], language)
    text = " ".join(word["word"].strip() for word in heard)
    ends: list[int] = []
    cursor = 0
    for word in heard:
        cursor += len(word["word"].strip())
        ends.append(cursor)
        cursor += 1
    got: list[str] = []
    timings: list[tuple[float, float]] = []
    for word, start, end in _token_spans(text, language):
        got.append(word)
        timings.append(
            (heard[bisect_right(ends, start)]["start"], heard[bisect_left(ends, end)]["end"])
        )
    matcher = SequenceMatcher(None, want, got, autojunk=False)
    missing: list[str] = []
    edits: list[WordEdit] = []
    gap = 0
    for operation, a, b, c, d in matcher.get_opcodes():
        if operation == "equal":
            continue
        removed, inserted = want[a:b], got[c:d]
        missing.extend(removed)
        gap = max(gap, b - a)
        if any(
            word in SIGN_OR_NUMBER
            or (
                language == "de"
                and (word in GERMAN_CRITICAL or "hundert" in word or "tausend" in word)
            )
            or word in MEANING_TOKENS
            or word.isdecimal()
            for word in (*removed, *inserted)
        ):
            start = timings[c][0] if c < len(timings) else timings[-1][1] if timings else None
            end = timings[d - 1][1] if d > c else start
            edits.append(
                {
                    "operation": operation,
                    "expected": removed,
                    "heard": inserted,
                    "start": start,
                    "end": end,
                }
            )
    already_flagged = {(e["operation"], tuple(e["expected"]), tuple(e["heard"])) for e in edits}
    for op, exp, hrd, t0, t1 in _span_sequence_edits(want, got, timings):
        sig = (op, tuple(exp), tuple(hrd))
        if sig not in already_flagged:
            edits.append(
                {
                    "operation": op,
                    "expected": exp,
                    "heard": hrd,
                    "start": t0,
                    "end": t1,
                }
            )
            already_flagged.add(sig)
    for exp_swap, hrd_swap in _given_swaps(want, got):
        sig = ("replace", tuple(exp_swap), tuple(hrd_swap))
        if sig not in already_flagged:
            edits.append(
                {
                    "operation": "replace",
                    "expected": exp_swap,
                    "heard": hrd_swap,
                    "start": timings[0][0] if timings else None,
                    "end": timings[-1][1] if timings else None,
                }
            )
            already_flagged.add(sig)
    base: ExpectedSentence = {
        "key": sentence["key"],
        "text": sentence["text"],
        "start": sentence["start"],
        "end": sentence["end"],
    }
    if "pause_after" in sentence:
        base["pause_after"] = sentence["pause_after"]
    return {
        **base,
        "heard": text,
        "match": round(1 - len(missing) / len(want), 3) if want else 0.0,
        "missing": missing,
        "gap": gap,
        "critical_edits": edits,
        "offset": round(heard[0]["start"] - sentence["start"], 2) if heard else None,
        "spoken_words": len(got),
        "spoken_seconds": round(heard[-1]["end"] - heard[0]["start"], 2) if heard else 0.0,
        "first_word_start": heard[0]["start"] if heard else None,
        "last_word_end": heard[-1]["end"] if heard else None,
    }


def align(
    expected: list[ExpectedSentence], words: list[TimedWord], language: str = "en"
) -> list[AlignedSentence]:
    return [
        _align_one(sentence, words, *_sentence_bounds(expected, index), language)
        for index, sentence in enumerate(expected)
    ]


_PCM_FRAME_SAMPLES = 320  # 20 ms at 16 kHz
_PCM_SILENCE_RMS = 250.0  # ~ -42 dBFS (well below -16 LUFS speech, safely above AAC noise floor)


def _measure_pcm_silence(
    windows: list[tuple[Path, float]],
    win_lo: float,
    win_hi: float,
) -> float | None:
    """Measure the longest contiguous low-energy run strictly inside [win_lo, win_hi]
    from retained 16 kHz mono 16-bit PCM WAV windows."""
    if not windows or win_hi <= win_lo:
        return None
    # Allow a tiny +/-0.10 s margin for AAC frame priming/padding, capped to interval length.
    pad = 0.10
    read_lo = max(0.0, win_lo - pad)
    read_hi = win_hi + pad
    begin = int(round(read_lo * 16000))
    finish = int(round(read_hi * 16000))
    if finish <= begin:
        return None
    last_index = len(windows) - 1
    pcm_bytes: bytes | None = None
    for index, (win_path, win_start) in enumerate(windows):
        if not win_path.is_file() or win_path.is_symlink() or win_path.is_junction():
            continue
        win_sample = int(round(win_start * 16000))
        rel_start = begin - win_sample
        if rel_start < 0:
            continue
        try:
            with wave.open(str(win_path), "rb") as source:
                if (
                    source.getframerate() != 16000
                    or source.getsampwidth() != 2
                    or source.getnchannels() != 1
                ):
                    continue
                total_frames = source.getnframes()
                if rel_start >= total_frames:
                    continue
                if index < last_index and finish > win_sample + total_frames:
                    continue
                rel_end = min(finish - win_sample, total_frames)
                if rel_end <= rel_start:
                    continue
                source.setpos(rel_start)
                pcm_bytes = source.readframes(rel_end - rel_start)
                break
        except (OSError, wave.Error):
            continue
    if not pcm_bytes:
        return None
    samples = array.array("h")
    samples.frombytes(pcm_bytes)
    best_frames = 0
    current_frames = 0
    n_samples = len(samples)
    for offset in range(0, n_samples - _PCM_FRAME_SAMPLES + 1, _PCM_FRAME_SAMPLES):
        chunk = samples[offset : offset + _PCM_FRAME_SAMPLES]
        rms = math.sqrt(sum(s * s for s in chunk) / _PCM_FRAME_SAMPLES)
        if rms < _PCM_SILENCE_RMS:
            current_frames += 1
            if current_frames > best_frames:
                best_frames = current_frames
        else:
            current_frames = 0
    return round(min(best_frames * (_PCM_FRAME_SAMPLES / 16000.0), win_hi - win_lo + pad), 2)


def _clipped_word_silence(
    words: list[TimedWord],
    win_lo: float,
    win_hi: float,
    *,
    is_terminal: bool,
    elapsed_dur: float,
    context_lo: float,
    context_hi: float,
) -> float | None:
    """Measure the longest word-free interval clipped strictly inside [win_lo, win_hi]."""
    if win_hi <= win_lo:
        return None
    # Require word evidence near this pause so empty transcripts become 'indeterminate'.
    nearby = [w for w in words if context_lo <= (w["start"] + w["end"]) / 2 <= context_hi]
    if is_terminal:
        if not nearby or elapsed_dur <= win_lo:
            return None
    elif len(nearby) < 2:
        return None
    clip_lo = max(0.0, win_lo - 0.12)
    clip_hi = min(elapsed_dur, win_hi + 0.12) if elapsed_dur > 0 else win_hi + 0.12
    # Collect occupied speech intervals overlapping [clip_lo, clip_hi].
    occupied = sorted(
        (max(clip_lo, w["start"]), min(clip_hi, w["end"]))
        for w in words
        if w["end"] > clip_lo and w["start"] < clip_hi
    )
    cursor = clip_lo
    best = 0.0
    for s_lo, s_hi in occupied:
        if s_lo > cursor:
            best = max(best, s_lo - cursor)
        cursor = max(cursor, s_hi)
    if clip_hi > cursor:
        best = max(best, clip_hi - cursor)
    return round(min(best, win_hi - win_lo + 0.12), 2)


def judge(
    aligned: list[AlignedSentence],
    words: list[TimedWord],
    *,
    duration: float | None = None,
    language: str = "en",
) -> ListeningCheck:
    sentence_flags: dict[str, list[str]] = {}
    for item in aligned:
        flags: list[str] = []
        if not tokens(item["text"], language):
            flags.append(f"unassessed {item['key']}: listen to the original audio")
        elif item["match"] < MATCH_FLOOR:
            flags.append(f"unclear {item['key']}: heard '{item['heard'][:120]}'")
        elif item["gap"] >= GAP:
            flags.append(f"dropped {item['key']}: {item['gap']} words in a row not heard")
        for edit in item["critical_edits"]:
            removed, inserted = ", ".join(edit["expected"]), ", ".join(edit["heard"])
            match edit["operation"]:
                case "delete":
                    flags.append(f"missing {item['key']}: {removed}")
                case "insert":
                    flags.append(f"added {item['key']}: {inserted}")
                case _:
                    flags.append(f"substituted {item['key']}: {removed} → {inserted}")
        if item["offset"] is not None and abs(item["offset"]) > OFFSET_LIMIT:
            flags.append(f"timing {item['key']}: speech starts {item['offset']:+.2f} s from plan")
        if flags:
            sentence_flags[item["key"]] = flags
    track_flags: list[str] = []
    if language not in {"en", "de"}:
        sentence_flags["review:language"] = [
            f"Review numbers and negation manually for language {language}."
        ]
    # Keep speech outside all alignment windows separate from reviewed sentences.
    bounds = [_sentence_bounds(aligned, i) for i in range(len(aligned))]
    starts = [lo for lo, _ in bounds]
    outside = {}
    for word in words:
        mid = (word["start"] + word["end"]) / 2
        index = bisect_right(starts, mid) - 1
        if index < 0 or mid >= bounds[index][1]:
            if word["word"].strip():
                outside.setdefault(index, []).append(word)
    for index, group in outside.items():
        sentence_flags.setdefault(f"review:gap:{index + 1}", []).append(
            f"Review {len(group)} unassigned words at "
            f"{group[0]['start']:.2f}-{group[-1]['end']:.2f} s"
        )

    planned = [(a["end"], b["start"]) for a, b in zip(aligned, aligned[1:], strict=False)]
    for before, after in zip(words, words[1:], strict=False):
        gap = after["start"] - before["end"]
        if gap > 2.0 and not any(
            a - (0.85 if (b - a) >= 1.0 else 0.5) <= before["end"]
            and after["start"] <= b + (0.6 if (b - a) >= 1.0 else 0.5)
            for a, b in planned
        ):
            track_flags.append(f"silence {before['end']:.1f}-{after['start']:.1f} s")
    elapsed_dur = (
        duration if duration and duration > 0 else (aligned[-1]["end"] if aligned else 0.0)
    )
    session = _LISTEN_SESSION.get()
    pcm_windows = session.windows if session is not None else []
    pauses_checked: list[dict[str, float | str | bool | None]] = []
    for idx, cur in enumerate(aligned):
        pause = cur.get("pause_after")
        if not isinstance(pause, dict):
            continue
        planned_s = float(pause.get("seconds", 0.0))
        if planned_s < 0.5:
            continue
        is_terminal = idx + 1 >= len(aligned)
        win_lo = cur["end"]
        if is_terminal:
            win_hi = (
                min(elapsed_dur, cur["end"] + planned_s)
                if elapsed_dur > win_lo
                else cur["end"] + planned_s
            )
            context_lo, context_hi = cur["start"] - 0.35, win_hi + 0.35
        else:
            nxt = aligned[idx + 1]
            win_hi = nxt["start"]
            context_lo, context_hi = cur["start"] - 0.35, nxt["end"] + 0.35

        source_kind = "pcm"
        measured_gap = _measure_pcm_silence(pcm_windows, win_lo, win_hi)
        if measured_gap is None:
            source_kind = "words"
            measured_gap = _clipped_word_silence(
                words,
                win_lo,
                win_hi,
                is_terminal=is_terminal,
                elapsed_dur=elapsed_dur,
                context_lo=context_lo,
                context_hi=context_hi,
            )
        threshold = round(max(0.3, planned_s * 0.65, planned_s - 0.6), 2)
        if measured_gap is None:
            source_kind = "none"
            status = "indeterminate"
            ok = False
            track_flags.append(
                f"pause_indeterminate {cur['key']}: planned {planned_s:.1f}s could not be verified"
            )
        elif measured_gap >= threshold:
            status = "verified"
            ok = True
        else:
            status = "failed"
            ok = False
            track_flags.append(
                f"pause_short {cur['key']}: planned {planned_s:.1f}s, heard {measured_gap:.2f}s"
            )
        pauses_checked.append(
            {
                "key": cur["key"],
                "kind": str(pause.get("kind", "pause")),
                "planned_seconds": planned_s,
                "measured_seconds": measured_gap,
                "source": source_kind,
                "status": status,
                "ok": ok,
            }
        )
    spoken = sum(item["spoken_seconds"] for item in aligned)
    total_spoken_words = sum(item["spoken_words"] for item in aligned)
    pace = round(60 * total_spoken_words / spoken) if spoken else 0
    if spoken and not PACE[0] <= pace <= PACE[1]:
        track_flags.append(f"pace {pace} words per minute")
    elapsed_wpm = round(60 * total_spoken_words / elapsed_dur) if elapsed_dur else 0
    expected = sum(len(tokens(item["text"], language)) for item in aligned)
    heard = sum(round(item["match"] * len(tokens(item["text"], language))) for item in aligned)
    result_check: ListeningCheck = {
        "match": round(heard / expected, 3) if expected else 0.0,
        "words_per_minute": pace,
        "elapsed_words_per_minute": elapsed_wpm,
        "flags": [*(flag for flags in sentence_flags.values() for flag in flags), *track_flags],
        "sentence_flags": sentence_flags,
        "track_flags": track_flags,
    }
    if pauses_checked:
        result_check["pauses_checked"] = pauses_checked
    return result_check


def _resolve_video_executable() -> Path | None:
    from tum_mcp.course.media import video_runtime

    if getattr(video_runtime.call_worker, "__module__", None) != video_runtime.__name__:
        return None
    if not video_runtime.status().installed:
        raise CampusError(
            Code.ACTION_REQUIRED,
            "Install the render runtime: tum-mcp video-notes runtime install",
        )
    return video_runtime.python_path()


class _ListenSession:
    """Request-local retained PCM windows and verified video-runtime executable."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.windows: list[tuple[Path, float]] = []
        self._video_executable_checked = False
        self._video_executable: Path | None = None

    def video_executable(self) -> Path | None:
        if not self._video_executable_checked:
            self._video_executable = _resolve_video_executable()
            self._video_executable_checked = True
        return self._video_executable

    def cleanup(self) -> None:
        self.windows.clear()
        if not self.folder.is_dir() or self.folder.is_symlink() or self.folder.is_junction():
            return
        for path in self.folder.glob("window-*.wav"):
            path.unlink(missing_ok=True)
        recheck = self.folder / "recheck"
        if recheck.is_dir() and not recheck.is_symlink() and not recheck.is_junction():
            shutil.rmtree(recheck, ignore_errors=True)


_LISTEN_SESSION: ContextVar[_ListenSession | None] = ContextVar(
    "course_media_listen_session", default=None
)


@contextmanager
def _listen_session(folder: Path) -> Iterator[_ListenSession]:
    session = _ListenSession(folder)
    token = _LISTEN_SESSION.set(session)
    try:
        yield session
    finally:
        _LISTEN_SESSION.reset(token)
        session.cleanup()


def _slice_retained_window(
    windows: list[tuple[Path, float]],
    start: float,
    end: float,
    destination: Path,
) -> Path | None:
    begin = int(start * 16000)
    finish = int(end * 16000)
    if finish <= begin:
        return None
    last_index = len(windows) - 1
    for index, (win_path, win_start) in enumerate(windows):
        if not win_path.is_file() or win_path.is_symlink() or win_path.is_junction():
            continue
        win_sample = int(round(win_start * 16000))
        rel_start = begin - win_sample
        if rel_start < 0:
            continue
        try:
            with wave.open(str(win_path), "rb") as source:
                if (
                    source.getframerate() != 16000
                    or source.getsampwidth() != 2
                    or source.getnchannels() != 1
                ):
                    continue
                total_frames = source.getnframes()
                if rel_start >= total_frames:
                    continue
                if index < last_index and finish > win_sample + total_frames:
                    continue
                rel_end = min(finish - win_sample, total_frames)
                if rel_end <= rel_start:
                    continue
                source.setpos(rel_start)
                pcm = source.readframes(rel_end - rel_start)
        except (OSError, wave.Error):
            continue
        with wave.open(str(destination), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(pcm)
        return destination
    return None


def _recognize(build: Path, track: Path, language: str) -> tuple[list[TimedWord], float]:
    from tum_mcp.course.media.video_runtime import call_worker
    from tum_mcp.lecture_processing import runtime, transcription

    worker = runtime.active_session()
    installed = worker.is_installed() if worker is not None else runtime.status().installed
    if not installed:
        raise CampusError(
            Code.ACTION_REQUIRED,
            "Listening uses the local speech recognizer: tum-mcp lecture runtime install.",
        )
    folder = build / "listen"
    session = _LISTEN_SESSION.get()
    retain = session is not None and session.folder == folder
    executable = session.video_executable() if session is not None else None
    if folder.is_dir() and not folder.is_symlink() and not folder.is_junction():
        for path in folder.glob("window-*.wav"):
            path.unlink(missing_ok=True)
    windows = call_worker(
        {
            "action": "pcm16k",
            "file": str(track),
            "output": str(folder),
            "window": WINDOW,
            "step": STEP,
        },
        executable=executable,
        timeout=900,
    )
    if retain and session is not None:
        session.windows = [
            (Path(window["file"]), float(window["offset"])) for window in windows["windows"]
        ]
    words: list[TimedWord] = []
    model = "small.en" if language == "en" else "base"
    try:
        for index, window in enumerate(windows["windows"]):
            heard = transcription.recognize(Path(window["file"]), 0, model=model, language=language)
            until = (
                windows["windows"][index + 1]["offset"] + (WINDOW - STEP) / 2
                if index + 1 < len(windows["windows"])
                else float("inf")
            )
            since = window["offset"] + (WINDOW - STEP) / 2 if index else 0.0
            for segment in heard.segments:
                for word in segment.words:
                    start = word.start + window["offset"]
                    if since <= start < until:
                        words.append(
                            {
                                "word": word.word,
                                "start": start,
                                "end": word.end + window["offset"],
                            }
                        )
    finally:
        if not retain:
            for path in folder.glob("window-*.wav"):
                path.unlink(missing_ok=True)
    return words, windows["duration"]


def _better_recheck(again: AlignedSentence, before: AlignedSentence) -> bool:
    """Accept isolated recheck when it strictly improves match without worsening critical edits,
    recovers an unclear sentence, or breaks a match tie with fewer critical edits/gaps/offset."""
    if before["match"] < MATCH_FLOOR and again["match"] >= MATCH_FLOOR:
        return True
    if again["match"] > before["match"] and len(again["critical_edits"]) <= len(
        before["critical_edits"]
    ):
        return True
    if again["match"] == before["match"]:
        again_rank = (
            -len(again["critical_edits"]),
            -again["gap"],
            -abs(again["offset"]) if again["offset"] is not None else -999.0,
        )
        before_rank = (
            -len(before["critical_edits"]),
            -before["gap"],
            -abs(before["offset"]) if before["offset"] is not None else -999.0,
        )
        return again_rank > before_rank
    return False


def _recheck(
    build: Path,
    track: Path,
    language: str,
    aligned: list[AlignedSentence],
    track_words: list[TimedWord] | None = None,
) -> None:
    """Re-listen to each doubtful sentence alone: whole-track recognition drops or merges words
    at segment edges, so only a sentence that is still wrong in isolation stays flagged."""
    from tum_mcp.course.media.video_runtime import call_worker
    from tum_mcp.lecture_processing import transcription

    model = "small.en" if language == "en" else "base"
    doubtful = [(idx, s) for idx, s in enumerate(aligned) if _doubtful(s)]
    if not doubtful:
        return
    folder = build / "listen"
    session = _LISTEN_SESSION.get()
    windows = session.windows if session is not None and session.folder == folder else []
    for idx, sentence in doubtful[:24]:
        lo, hi = _sentence_bounds(aligned, idx)
        start = max(0.0, sentence["start"] - 0.3)
        end = sentence["end"] + 0.5
        clip_path: Path | None = None
        temp_dir: tempfile.TemporaryDirectory[str] | None = None
        try:
            if windows:
                temp_dir = tempfile.TemporaryDirectory(prefix="recheck-", dir=folder)
                clip_path = _slice_retained_window(
                    windows, start, end, Path(temp_dir.name) / "clip.wav"
                )
            if clip_path is None:
                executable = session.video_executable() if session is not None else None
                output_dir = folder / "recheck" if windows else folder
                cut = call_worker(
                    {
                        "action": "pcm16k",
                        "file": str(track),
                        "output": str(output_dir),
                        "window": WINDOW,
                        "step": STEP,
                        "start": start,
                        "end": end,
                    },
                    executable=executable,
                    timeout=300,
                )
                clip_path = Path(cut["windows"][0]["file"])
            heard = transcription.recognize(clip_path, 0, model=model, language=language)
        finally:
            if temp_dir is not None:
                temp_dir.cleanup()
        words: list[TimedWord] = [
            {"word": w.word, "start": w.start + start, "end": w.end + start}
            for segment in heard.segments
            for w in segment.words
        ]
        # Use the exact same half-open ownership interval [lo, hi) for isolated alignment,
        # removal from track_words, and splicing back in so neighbor words can never duplicate.
        owned = [w for w in words if lo <= (w["start"] + w["end"]) / 2 < hi]
        again = _align_one(sentence, owned, lo, hi, language)
        if _better_recheck(again, sentence):
            sentence.update(again)
            if track_words is not None:
                kept = [w for w in track_words if not (lo <= (w["start"] + w["end"]) / 2 < hi)]
                track_words[:] = sorted((*kept, *owned), key=lambda w: w["start"])
                for neighbor in (idx - 1, idx, idx + 1):
                    if 0 <= neighbor < len(aligned):
                        was_rechecked = aligned[neighbor].get("rechecked")
                        n_lo, n_hi = _sentence_bounds(aligned, neighbor)
                        aligned[neighbor].update(
                            _align_one(aligned[neighbor], track_words, n_lo, n_hi, language)
                        )
                        if was_rechecked:
                            aligned[neighbor]["rechecked"] = True
        sentence["rechecked"] = True


def _doubtful(sentence: AlignedSentence) -> bool:
    return (
        sentence["match"] < MATCH_FLOOR
        or bool(sentence["critical_edits"])
        or sentence["gap"] >= GAP
        or (sentence["offset"] is not None and abs(sentence["offset"]) > OFFSET_LIMIT)
    )


def _write(
    root: Path,
    item: str,
    artifact_sha256: str,
    publication_sha256: str,
    expected: list[ExpectedSentence],
    words: list[TimedWord],
    duration: float,
    recheck: Callable[[list[AlignedSentence]], None],
    language: str = "en",
) -> tuple[dict, list[dict], list[AlignedSentence]]:
    aligned = align(expected, words, language)
    recheck(aligned)
    verdict = judge(aligned, words, duration=duration, language=language)
    if not aligned:
        raise CampusError(
            Code.ACTION_REQUIRED, "There are no published narration sentences to check."
        )
    report = {
        "item": item,
        "artifact_sha256": artifact_sha256,
        "method_version": METHOD_VERSION,
        "language": language,
        "comparison_tokens": sum(len(tokens(s["text"], language)) for s in expected),
        "method": "speech recognition (Whisper) aligned with the published script and timing",
        "covers": "Recognition compared with the script, timed gaps, pauses and pace. "
        "Check flagged words and intervals against the recording.",
        "duration": duration,
        **verdict,
        "sentences": aligned,
    }
    relative = _report_path(item)
    path = confined(root, relative)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode()
    private_write(path, data)
    evidence = {
        "kind": "listening",
        "path": relative,
        "sha256": hashlib.sha256(data).hexdigest(),
        "artifact_sha256": artifact_sha256,
        "intervals": [{"start": 0, "end": duration}],
    }
    receipt = ListeningReceipt(
        evidence=MediaEvidence.model_validate(evidence), publication_sha256=publication_sha256
    )
    private_write(_receipt_path(root, relative), receipt.model_dump_json(indent=2).encode())
    summary = {
        "item": item,
        "match": verdict["match"],
        "words_per_minute": verdict["words_per_minute"],
        "elapsed_words_per_minute": verdict.get("elapsed_words_per_minute", 0),
        "flags": verdict["flags"],
        **({"pauses_checked": verdict["pauses_checked"]} if verdict.get("pauses_checked") else {}),
        "review_windows": {
            key: flags
            for key, flags in verdict["sentence_flags"].items()
            if key.startswith("review:")
        },
        "flagged_sentences": [
            {
                "key": s["key"],
                "text": s["text"],
                "heard": s["heard"],
                "match": s["match"],
                "missing": s["missing"],
                "critical_edits": s["critical_edits"],
            }
            for s in aligned
            if s["key"] in verdict["sentence_flags"]
        ],
        "report": relative,
    }
    return summary, [evidence], aligned


def _file_sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def listen_audio(root: Path, stem: str, dispositions: tuple[str, ...] = ()) -> dict:
    from tum_mcp.course.media.audio import AudioManifest, publication_hash
    from tum_mcp.course.media.audio_project import read_verified_timeline
    from tum_mcp.course.media.video_project import _read

    manifest = _read(confined(root, "audio/manifest.json"), AudioManifest)
    receipt = next(
        (r for r in (manifest.categories.values() if manifest else ()) if r.stem == stem), None
    )
    if receipt is None:
        raise CampusError(Code.ACTION_REQUIRED, f"Publish audio track {stem} first.")
    item = f"audio/{receipt.key}"
    publication = publication_hash(receipt)
    relative = f"audio/{receipt.track.path}"
    artifact = file_hash(root, relative, receipt.track.sha256, receipt.track.size)
    allowed_versions = frozenset({METHOD_VERSION}) if receipt.rules >= 2 else LEGACY_METHOD_VERSIONS
    if dispositions:
        return _dispose(
            root,
            item,
            artifact,
            publication,
            receipt.duration,
            0.05,
            dispositions,
            allowed_versions=allowed_versions,
        )
    build = confined(root, f"audio/.build/{stem}")
    plan = read_verified_timeline(root, receipt)
    expected: list[ExpectedSentence] = []
    for s in plan["sentences"]:
        entry: ExpectedSentence = {
            "key": f"{s['chapter']}/{s['sentence']}",
            "text": s["text"],
            "start": s["start"],
            "end": s["end"],
        }
        if isinstance(s.get("pause_after"), dict):
            entry["pause_after"] = s["pause_after"]
        expected.append(entry)
    from tum_mcp.lecture_processing import runtime

    track = confined(root, relative)
    language = receipt.voice.language[:2]
    with _listen_session(build / "listen"), runtime.worker_session():
        words, duration = _recognize(build, track, language)
        summary, evidence, _ = _write(
            root,
            item,
            file_hash(root, relative, artifact),
            publication,
            expected,
            words,
            duration,
            lambda aligned: _recheck(build, track, language, aligned, words),
            language=language,
        )
    return {**summary, "evidence": evidence}


def listen_audio_batch(root: Path, stems: list[str]) -> dict:
    """Run machine listening across multiple stems while sharing one Whisper worker session."""
    from tum_mcp.lecture_processing import runtime

    if not stems:
        raise CampusError(Code.ACTION_REQUIRED, "Pass at least one stem to listen to.")
    results: list[dict] = []
    with runtime.worker_session():
        for stem in stems:
            results.append(listen_audio(root, stem))
    return {
        "results": results,
        "total_flags": sum(len(r.get("flags") or ()) for r in results),
    }


def listen_video(root: Path, stem: str, dispositions: tuple[str, ...] = ()) -> dict:
    from tum_mcp.course.media.video_project import load_manifest
    from tum_mcp.course.media.video_runtime import call_worker

    manifest = load_manifest(root)
    receipt = manifest.videos.get(stem) if manifest else None
    if receipt is None:
        raise CampusError(Code.ACTION_REQUIRED, f"Publish video {stem} first.")
    item = f"video/{stem}"
    publication = sha256(canonical(receipt.model_dump(mode="json")))
    media = receipt.files["track"]
    relative = f"videos/{media.path}"
    artifact = file_hash(root, relative, media.sha256, media.size)
    if dispositions:
        return _dispose(
            root,
            item,
            artifact,
            publication,
            receipt.duration,
            1 / 30,
            dispositions,
            allowed_versions=LEGACY_METHOD_VERSIONS,
        )
    expected: list[ExpectedSentence] = [
        {"key": f"{beat.key}/{index}", "text": cue.text, "start": cue.start, "end": cue.end}
        for beat in receipt.beats
        for index, cue in enumerate(beat.cues, 1)
    ]
    from tum_mcp.lecture_processing import runtime

    track = confined(root, relative)
    build = confined(root, f"videos/.build/{stem}")
    (build / "listen").mkdir(mode=0o700, parents=True, exist_ok=True)
    with _listen_session(build / "listen") as listen:
        with runtime.worker_session():
            words, duration = _recognize(build, track, receipt.language[:2])
            summary, evidence, aligned = _write(
                root,
                item,
                file_hash(root, relative, artifact),
                publication,
                expected,
                words,
                duration,
                lambda aligned: _recheck(build, track, receipt.language[:2], aligned, words),
                language=receipt.language[:2],
            )
        video_executable = listen.video_executable()
    spoken = [s for s in aligned if s["start"] < duration]
    spoken = spoken[:: -(-len(spoken) // 48) or 1]
    moments = [round(s["start"] + (s["offset"] or 0) + 0.6, 2) for s in spoken]
    sheet = build / "listen" / "speech-frames.png"
    result = call_worker(
        {
            "action": "frames",
            "file": str(track),
            "times": moments,
            "labels": [s["key"] for s in spoken],
            "output": str(sheet),
        },
        executable=video_executable,
        timeout=600,
    )
    if not result.get("ok"):
        raise CampusError(Code.INVALID_RESPONSE, f"Frame extraction failed: {result.get('error')}")
    relative = sheet.resolve().relative_to(root.resolve()).as_posix()
    evidence.append(
        {
            "kind": "playback",
            "path": relative,
            "sha256": _file_sha(sheet),
            "artifact_sha256": artifact,
            "intervals": [{"start": 0, "end": duration}],
        }
    )
    return {
        **summary,
        "speech_aligned_frames": relative,
        "frame_times": [
            {"key": s["key"], "at": m, "text": s["text"]}
            for s, m in zip(spoken, moments, strict=True)
        ],
        "evidence": evidence,
    }
