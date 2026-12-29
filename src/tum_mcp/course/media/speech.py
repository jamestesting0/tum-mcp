"""Checks on sentences a voice reads aloud, shared by audio tracks and video narration."""

import re

from pydantic import JsonValue

# LaTeX, markup and symbols a voice reads as characters (or skips): say them in words.
UNSPEAKABLE = re.compile(r"\\[(\[a-zA-Z]|[_^{}$|]|[∑∏∫√≤≥≠≈→←↔⇒⇔∀∃¬∧∨⊨⊢∈∉⊂⊆∪∩×÷·∞]")
# Preparing a state or sample can be the subject of the lesson.
META = re.compile(
    r"\bprepared (?:course |lecture |study |worked )?"
    r"(?:materials?|content|examples?|lessons?|notes?|exercises?|solutions?|"
    r"handouts?|slides?|pages?|scripts?|videos?|walkthroughs?|worksheets?)\b"
    r"|\b(?:this|the) (?:track|audio(?: note)?s?|recording|episode|video)\b",
    re.I,
)
# Empirically observed audio-only defects in spoken transcripts.
LEAKED_INSTRUCTION = re.compile(
    r"\b(?:stream the table|mental canvas|survey first|hands-free predict|"
    r"predict-then-hear|working memory|cognitive reset|park the inner|park that chunk)\b",
    re.I,
)
PRINT_FONT = re.compile(r"\b(?:calligraphic|blackboard bold)\b", re.I)
VISUAL_REF = re.compile(
    r"\b(?:crossed[- ]out|shaded cell|highlighted (?:row|column|cell|box|node)|"
    r"(?:red|green|blue) (?:arrow|box|highlight|line)|dotted (?:arrow|line)|"
    r"table above|diagram below|shown on the right|shown on the left|"
    r"(?:right|left)[- ]hand side|slide caption|(?:c|code) listing)\b",
    re.I,
)
CASE_HOMOPHONE = re.compile(r"\b([A-Z])\s+equals\s+([a-z])\b")
CODE_OPERATOR = re.compile(r"!=|==|<=|>=|&&|\|\||:=|->|::|//|/\*|\*/")
CODE_INDEX = re.compile(r"\b[A-Za-z][A-Za-z0-9]*\[\s*[\w+-]+\s*\]")
CAMEL_CASE = re.compile(r"\b[a-z]{2,}[A-Z][a-zA-Z0-9]*\b")
_CAMEL_ALLOW = frozenset({"macos"})
BIG_O = re.compile(r"\bO\([^)]{1,16}\)")
AMBIGUOUS_BIG_O = re.compile(r"\border\s+(?:1|one|t|n|k)\s+(?:space|time|memory)\b", re.I)
FOUR_DECIMAL = re.compile(r"\b\d+\.\d{4,}\b")
_DIGIT_WORD = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)"
SPOKEN_FOUR_DECIMAL = re.compile(
    rf"\bpoint\s+{_DIGIT_WORD}\s+{_DIGIT_WORD}\s+{_DIGIT_WORD}\s+{_DIGIT_WORD}\b",
    re.I,
)
SUBSCRIPT_JARGON = re.compile(
    r"\b(?:"
    r"[efp]\s+from\s+(?:one|1)\s+(?:to|through)\s+"
    r"(?:zero|0|[a-z](?:\s+(?:plus|minus)\s+(?:one|1|\d+))?)|"
    r"(?:p|y|f|x|v|u|theta|beta|mu)[-\s]hat|"
    r"(?:step|at)\s+[a-z]\s+(?:plus|minus)\s+[a-z](?:\s+(?:plus|minus)\s+(?:one|1|\d+))?|"
    r"(?:U|pi)\s+(?:sub\s+)?(?:i|zero|one|t)\s+plus\s+(?:one|1)|"
    r"(?:U|pi)\s+(?:sub\s+)?i|"
    r"(?:theta|tau|alpha|beta|gamma|lambda)\s+[xyijkn]\b|"
    r"five[- ]tuple"
    r")\b",
    re.I,
)
SCREEN_LINE_REF = re.compile(
    r"\b(?:on\s+line\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)|"
    r"lines?\s+\d+\s*(?:to|through|-)\s*\d+)\b",
    re.I,
)
RAW_FILENAME = re.compile(
    r"\b[A-Za-z0-9_-]+\.(?:c|cc|cpp|h|hpp|py|java|js|mjs|ts|rs|go|txt|json|cmake|md)\b|"
    r"\bdot\s+(?:c|h|py|java|txt|json)\b",
    re.I,
)
MATRIX_DICTATION = re.compile(r"\btop\s+row\b.{0,80}\bbottom\s+row\b", re.I)
# Explaining how both rows produce outputs need not read any entries aloud.
_ROW_OUTPUT = (
    r"\s+(?:makes|gives|produces|determines)\s+the\s+(?:new\s+)?(?:top|bottom|first|second|other)\b"
    r"(?:\s+(?:coefficient|output|number|component|entry))?(?:\s+of\s+the\s+output\s+pair)?"
)
_MATRIX_ROLES = re.compile(
    rf"\btop\s+row{_ROW_OUTPUT}[.,]?\s+(?:and\s+)?(?:the\s+)?bottom\s+row{_ROW_OUTPUT}(?=[.!?]|$)",
    re.I,
)
_SYMBOL_MARKER_RE = re.compile(
    r"\b(?:"
    r"(?:of|given|in)\s+[a-zA-Z](?:\s+(?:prime|sub|super)\s+[a-zA-Z0-9]+)?|"
    r"[a-zA-Z]\s+prime|"
    r"(?:sub|super)\s+[a-zA-Z0-9]+|"
    r"(?:sum|maximum|minimum|product|argmax|argmin)\s+over|"
    r"to\s+the\s+power\s+[a-zA-Z0-9]+|"
    r"step\s+[a-z]\s+(?:plus|minus)\s+[a-z0-9]+|"
    r"[a-z]\s+(?:plus|minus)\s+[a-z]\s+(?:plus|minus)\s+\d+"
    r")\b",
    re.I,
)
PRONOUN_START = re.compile(r"^(?:this|that|these|those|it|they|he|she)\b", re.I)
LONG_WORDS = 40
# An outline marks every text the author still has to write; none may reach a student.
PLACEHOLDER = "Write:"


def unwritten(value: JsonValue, path: str = "") -> list[str]:
    if isinstance(value, str):
        return (
            [f"outline.unwritten {path}: replace the outline's placeholder"]
            if value.startswith(PLACEHOLDER)
            else []
        )
    if isinstance(value, dict):
        return [e for key, item in value.items() for e in unwritten(item, f"{path}.{key}")]
    if isinstance(value, list):
        return [e for i, item in enumerate(value) for e in unwritten(item, f"{path}[{i}]")]
    return []


def spoken(where: str, sentences: tuple[str, ...], *, opens: bool) -> tuple[list[str], list[str]]:
    """Errors and warnings for one chapter or beat; `opens` marks the first one a listener who
    skips there hears, which must name its subject."""
    errors: list[str] = []
    warnings: list[str] = []
    for index, sentence in enumerate(sentences, 1):
        if found := UNSPEAKABLE.search(sentence):
            errors.append(
                f"speech.symbols {where}/{index}: '{found[0]}' in '{sentence[:80]}'; "
                "say the mathematics in words"
            )
        if found := CODE_OPERATOR.search(sentence):
            errors.append(
                f"speech.code_syntax {where}/{index}: '{found[0]}' in '{sentence[:80]}'; "
                "rewrite raw code operators into natural English (TTS can drop negation on '!=')"
            )
        if found := CODE_INDEX.search(sentence):
            warnings.append(
                f"speech.code_syntax {where}/{index}: '{found[0]}' reads poorly in TTS; "
                "say the indexed element in words"
            )
        if found := BIG_O.search(sentence):
            warnings.append(
                f"speech.code_syntax {where}/{index}: '{found[0]}' reads poorly in TTS; "
                "say 'order ...' in words"
            )
        if (found := CAMEL_CASE.search(sentence)) and found[0].lower() not in _CAMEL_ALLOW:
            warnings.append(
                f"speech.code_syntax {where}/{index}: '{found[0]}' is a camelCase identifier; "
                "speak its conceptual name or split words cleanly for TTS"
            )
        if found := AMBIGUOUS_BIG_O.search(sentence):
            warnings.append(
                f"speech.ambiguous_big_o {where}/{index}: '{found[0]}' sounds like 'first order' "
                "by ear; explain in plain words first (e.g. 'constant memory, or big O of one' "
                "or 'linear time in the number of steps, big O of t')"
            )
        if found := FOUR_DECIMAL.search(sentence) or SPOKEN_FOUR_DECIMAL.search(sentence):
            warnings.append(
                f"speech.four_decimal_noise {where}/{index}: '{found[0]}' has 4+ decimal digits "
                "that turn into audio noise while walking; narrate friendly percentages or clean "
                "2-digit intuition and state only essential rounded checkpoints"
            )
        if found := SUBSCRIPT_JARGON.search(sentence):
            warnings.append(
                f"speech.subscript_jargon {where}/{index}: '{found[0]}' spells visual subscript "
                "notation aloud; speak the clear human role instead (e.g. 'tomorrow's belief', "
                "'k days ahead', 'predicted umbrella chance', 'next round's utilities', "
                "'five ingredients') and leave subscript typography to the page"
            )
        if len(_SYMBOL_MARKER_RE.findall(sentence)) >= 4:
            warnings.append(
                f"speech.symbol_soup {where}/{index}: too many math symbols stacked in one "
                "sentence; explain the meaning in plain everyday English first, then break any "
                "needed notation across shorter sentences"
            )
        if found := META.search(sentence):
            warnings.append(
                f"speech.meta {where}/{index}: '{found[0]}' talks about the material, "
                "not the subject"
            )
        if found := LEAKED_INSTRUCTION.search(sentence):
            warnings.append(
                f"speech.leaked_instruction {where}/{index}: '{found[0]}' echoes authoring "
                "guidance aloud; rewrite as natural teaching"
            )
        if found := PRINT_FONT.search(sentence):
            warnings.append(
                f"speech.print_font {where}/{index}: '{found[0]}' relies on visual font style; "
                "name the mathematical role in words"
            )
        if found := VISUAL_REF.search(sentence):
            warnings.append(
                f"speech.visual_ref {where}/{index}: '{found[0]}' refers to a visual mark a "
                "screen-free listener cannot see; state the conceptual status in words"
            )
        if found := SCREEN_LINE_REF.search(sentence):
            warnings.append(
                f"speech.screen_line_ref {where}/{index}: '{found[0]}' cites an editor line "
                "number a walking listener cannot see; name the function or step role instead"
            )
        if found := RAW_FILENAME.search(sentence):
            warnings.append(
                f"speech.raw_filename {where}/{index}: '{found[0]}' reads a raw filename aloud; "
                "refer to the file's role in plain English (e.g. 'the build file', 'the "
                "temperature source file')"
            )
        if MATRIX_DICTATION.search(_MATRIX_ROLES.sub(" ", sentence)):
            warnings.append(
                f"speech.matrix_dictation {where}/{index}: dictating a matrix row-by-row cannot "
                "be held by ear; state the geometric action or algebraic property instead"
            )
        if (found := CASE_HOMOPHONE.search(sentence)) and found[1].lower() == found[2]:
            warnings.append(
                f"speech.homophone {where}/{index}: '{found[0]}' sounds identical by ear; "
                "speak the quantity or role instead of upper/lowercase letters"
            )
        if len(sentence.split()) > LONG_WORDS:
            warnings.append(f"speech.long {where}/{index}: split sentences over {LONG_WORDS} words")
    if opens and sentences and PRONOUN_START.search(sentences[0]):
        warnings.append(
            f"reentry.pronoun {where}: a chapter opens by naming its subject, "
            "so a listener who skips to it knows what 'it' is"
        )
    return errors, warnings
