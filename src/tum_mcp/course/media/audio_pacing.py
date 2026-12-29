"""Smart adaptive prosodic pacing for Audio Notes (`rules >= 2`).

Real educators move briskly ONLY through true context, hooks, analogies, framing, chapter
bridges, and recaps (~0.99-1.02x), hold a clear steady teaching cadence for core concepts,
code execution, circuits, and definitions (~0.91-0.94x), and deliberately ease down
(~0.84-0.86x) when the listener must actively compute, parse a formula/derivation, trace a
concurrency/hardware hazard, or absorb an exam-trap rule.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from tum_mcp.course.media.audio import AudioMode, PaceTier, SpeechPace, SpeechPause
from tum_mcp.course.media.video_content import VoiceProfile

if TYPE_CHECKING:
    from tum_mcp.course.media.audio_project import CategoryScript

# Recommended Kokoro base speeds per mode (`voice.json` `settings.speed`).
# Short, plain-language previews can run faster by ear than technical explanations.
RECOMMENDED_BASE_SPEED: dict[AudioMode, float] = {
    "preview": 0.82,
    "study": 0.91,
    "revision": 0.94,
    "walkthrough": 0.92,
}

# Relative speed multipliers applied around the voice profile's base speed.
PACE_SPEED_MULT: dict[PaceTier, float] = {
    "brisk": 1.09,
    "steady": 1.00,
    "measured": 0.92,
}
# Keep measured speech at 0.80 or above at the recommended preview speed.
PREVIEW_SPEED_MULT: dict[PaceTier, float] = {"brisk": 1.05, "steady": 1.00, "measured": 0.98}

# Added inter-sentence silence (seconds) on top of TTS chunk padding (~0.13 s in Kokoro).
MODE_TIER_GAP: dict[AudioMode, dict[PaceTier, float]] = {
    "preview": {"brisk": 0.24, "steady": 0.36, "measured": 0.54},
    "study": {"brisk": 0.24, "steady": 0.36, "measured": 0.54},
    "revision": {"brisk": 0.22, "steady": 0.32, "measured": 0.48},
    "walkthrough": {"brisk": 0.24, "steady": 0.34, "measured": 0.50},
}

# Natural intake breath inserted right before entering a `measured` beat from a `brisk` line.
PRE_MEASURED_BREATH: dict[AudioMode, float] = {
    "preview": 0.42,
    "study": 0.42,
    "revision": 0.38,
    "walkthrough": 0.40,
}

MODE_CHAPTER_GAP: dict[AudioMode, float] = {
    "preview": 1.8,
    "study": 1.8,
    "revision": 1.6,
    "walkthrough": 1.6,
}

# Baseline steady-tier words-per-second calibrated against Kokoro `af_heart` at recommended speed.
MODE_WORDS_PER_SECOND: dict[AudioMode, float] = {
    "preview": 2.60,
    "study": 2.60,
    "revision": 2.72,
    "walkthrough": 2.65,
}

_TIER_WPS_SCALE: dict[PaceTier, float] = {
    "brisk": 1.06,
    "steady": 1.00,
    "measured": 0.93,
}

# --- Deterministic cognitive-load cues (domain-general across math, AI, quantum, and systems) ---

# Real quantitative values (digits, decimals, percents, signed quantities, fractions, tens/teens).
# Deliberately excludes casual discourse counts ("two ideas", "three steps", "two-by-two").
_QUANT_VALUE_RE = re.compile(
    r"\b(?:\d+(?:\.\d+)?%?|"
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten)\s+point\s+"
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine)|"
    r"(?:plus|minus)[-\s]+(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)|"
    r"(?:one\s+(?:over|half|quarter|third|eighth)|root\s+two|square\s+root)|"
    r"(?:ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[-\s]+(?:one|two|three|four|"
    r"five|six|seven|eight|nine))?\s*(?:percent|points|out of|bits?|bytes?|microseconds?|"
    r"milliseconds?|thousand)|"
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine)\s*(?:percent|out of|thousand))\b",
    re.I,
)

# Explicit algebraic, arithmetic, formal-equation, or quantum-operator expressions.
_FORMULA_OP_RE = re.compile(
    r"\b(?:equals|equal to|times|divided by|dividing by|multiplied by|multiplying|multiply|"
    r"subtracting|subtract|adds up to|sum over|sums over|summing over|to the power|"
    r"maximum over|minimum over|argmax|argmin|probability-weighted|weighted average|"
    r"strictly less|strictly greater|strictly smaller|strictly larger|"
    r"at least|at most|if and only if|big o of|n squared|n cubed|squared|logarithm|"
    r"product rule|bayes(?:'s|')? rule|bellman (?:equation|rule|update)|"
    r"gives\s+(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|\d)|"
    r"denominator|numerator|rescaling multiplier|normalize|normalizing|"
    r"bit flip|sign flip|peels them off in reverse|reverse order|tensor product)\b",
    re.I,
)

# Critical exam-trap, negation, race-condition, or boundary-condition warnings.
_TRAP_OR_BOUNDARY_RE = re.compile(
    r"\b(?:never agree|never take|never mix|classic trap|common trap|classic pitfall|"
    r"common pitfall|biggest .* trap|wrong move is|right move is|do not confuse|"
    r"fails when|breaks when|cannot guarantee|does not guarantee|strictly requires|"
    r"flips the sign|swaps .* bound|must be atomic|race condition|torn read|"
    r"does not save it|vanishes completely|destroys the hidden)\b",
    re.I,
)

# Formal derivation, quantum algebra, or low-level concurrency/circuit reasoning steps.
_DERIVATION_RE = re.compile(
    r"\b(?:given today's|given your|given past|conditional probability|marginalize|"
    r"posterior|likelihood|contraction|eigenvalue|eigenvector|eigenstate|transpose|"
    r"column-stochastic|row-stochastic|matrix times|diagonal matrix|recursive prediction rule|"
    r"orthonormal|perpendicular|unit length|hadamard|cnot|pauli [xyz]|bell state|"
    r"alpha and beta|alpha on|beta on|three-qubit|two-qubit|"
    r"multi-byte|machine instructions?|processor register|interrupt mask|masking|"
    r"pull-up resistor|pull-down resistor|floating input|active-low|logic threshold|"
    r"rising edge|falling edge|overpowers the resistor)\b",
    re.I,
)

# Domain-technical nouns/verbs that indicate substantive teaching (NEVER rush at `brisk` 0.99x!).
_CORE_TECH_RE = re.compile(
    r"\b(?:volatile|atomic|register|registers|interrupt|isr|dma|gpio|pull-up|pull-down|"
    r"resistor|voltage|ground|supply|threshold|debounce|debouncing|oscilloscope|"
    r"compiler|memory access|mask|masked|masking|branch|loop|flag|counter|mutex|semaphore|"
    r"qubit|qubits|superposition|entangled|entanglement|amplitude|amplitudes|basis|"
    r"hadamard|cnot|pauli|bell state|wire|wires|bucket|buckets|ket|bra|unitary|collapse|"
    r"matrix|matrices|vector|column|columns|row|rows|diagonal|gamma|alpha|beta|"
    r"bellman|markov|bayes|probability|probabilities|distribution|prior|posterior|"
    r"likelihood|utility|utilities|policy|heuristic|admissible|consistent|preempt|"
    r"deadline|cache|dirty bit|write-back|write-through|stratum|offset|drift)\b",
    re.I,
)

_PREDICT_PROMPT_RE = re.compile(
    r"\b(?:pause and (?:try|check|think|work)|take a (?:moment|second) to|"
    r"try (?:this|working it out) in your head|quick check:|test your intuition:|"
    r"does .* still matter\?|does .* protect .*\?|"
    r"should your .* go up or down\?|what happens (?:if|when) .*\?|"
    r"how does multiplying .*\?|which (?:way|action|door|job|state) .*\?|"
    r"what does software read .*\?)\b",
    re.I,
)

_DEFINITION_CUE_RE = re.compile(
    r"\b(?:is called|are called|called (?:a|an|the)|call (?:this|that) (?:a|an|the)?|"
    r"means that|defined as|known as|stands for|simply means|in plain words|"
    r"maps every|guides sequential)\b",
    re.I,
)

# True macro framing, Zoom-Lens openings, chapter bridges, stories, recaps, and exam tips.
_BRISK_FRAME_RE = re.compile(
    r"^(?:picture|imagine|welcome|now (?:switch|turn|let us|let's|look|step|move|compare|zoom)|"
    r"let us|let's|next,|in part|back in|remember our|remember that|notice how|notice that|"
    r"to wrap up|to summarize|that wraps up|so far|before we|here is (?:the big|why|how)|"
    r"think of|think about|you cannot|you never|your only|start with|doing that|"
    r"how (?:can|does|do)|why (?:does|do)|that (?:is the core|puzzle)|"
    r"we will (?:zoom|walk|build|explore)|to (?:watch|see|put|feel)|"
    r"with .* (?:in place|clear|complete)|having (?:covered|built|seen)|staying in|"
    r"zooming back out|stepping back|putting both|"
    r"our (?:first|second|third|next) (?:exam )?pattern|spot this|with that picture|"
    r"official marking|to lock in full marks|follow those|first,\s+(?:imagine|picture)|"
    r"each extra day|exams use|policy iteration splits|value iteration wins|"
    r"policy iteration wins|forgetting that|when asked for|when a policy is fixed|"
    r"one option is|the downside hits fast|you now have all)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class SentencePacePlan:
    """Resolved delivery tier, TTS speed, and default gap for one sentence."""

    chapter: str
    sentence: int
    tier: PaceTier
    speed: float
    gap: float
    locked: bool = False


def adaptive_enabled(profile: VoiceProfile | None) -> bool:
    """Return False only when a voice profile explicitly disables adaptive_pacing."""
    if profile is None or not profile.settings:
        return True
    raw = profile.settings.get("adaptive_pacing", True)
    return bool(raw)


def base_speed_for(mode: AudioMode | None, profile: VoiceProfile | None) -> float:
    """Resolve the voice profile's base TTS speed (or mode recommendation when omitted)."""
    if profile is not None and profile.settings and "speed" in profile.settings:
        raw = profile.settings["speed"]
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return float(raw)
    if mode is not None and mode in RECOMMENDED_BASE_SPEED:
        return RECOMMENDED_BASE_SPEED[mode]
    return 1.0


def speed_for_tier(
    tier: PaceTier, base_speed: float, *, mode: AudioMode | None = None, adaptive: bool = True
) -> float:
    if not adaptive:
        return round(max(0.60, min(1.80, base_speed)), 2)
    multipliers = PREVIEW_SPEED_MULT if mode == "preview" else PACE_SPEED_MULT
    raw = base_speed * multipliers[tier]
    return round(max(0.60, min(1.80, raw)), 2)


def _sentence_signals(text: str) -> tuple[int, bool, bool, bool, bool, bool, bool, int]:
    stripped = text.strip()
    quant_n = len(_QUANT_VALUE_RE.findall(stripped))
    has_formula = bool(_FORMULA_OP_RE.search(stripped))
    has_trap = bool(_TRAP_OR_BOUNDARY_RE.search(stripped))
    has_deriv = bool(_DERIVATION_RE.search(stripped))
    has_predict = bool(_PREDICT_PROMPT_RE.search(stripped))
    has_def = bool(_DEFINITION_CUE_RE.search(stripped))
    has_brisk_frame = bool(_BRISK_FRAME_RE.search(stripped))
    tech_n = len({m.lower() for m in _CORE_TECH_RE.findall(stripped)})
    return quant_n, has_formula, has_trap, has_deriv, has_predict, has_def, has_brisk_frame, tech_n


def classify_sentence(text: str) -> tuple[PaceTier, bool]:
    """Classify one sentence into `(tier, is_hard_measured)` from its spoken content alone.

    Keeping TTS speed independent of explicit `pauses` ensures pause-only edits reuse
    synthesized WAV chunks cleanly without re-running TTS.
    """
    (
        quant_n,
        has_formula,
        has_trap,
        has_deriv,
        has_predict,
        has_def,
        has_brisk_frame,
        tech_n,
    ) = _sentence_signals(text)
    words = text.split()

    # Measured: active calculation, spoken formula/operator, formal derivation, hazard/trap, prompt.
    if has_predict or has_trap:
        return "measured", True
    if has_formula and (quant_n >= 1 or len(words) >= 12 or has_deriv):
        return "measured", True
    if quant_n >= 2:
        return "measured", True
    if has_deriv and (len(words) >= 15 or quant_n >= 1 or tech_n >= 2):
        return "measured", True
    if has_formula:
        return "measured", False

    # Brisk: ONLY true framing, Zoom-Lens hook/roadmap, chapter bridges, analogies, recaps,
    # or pure everyday narrative with zero dense mechanism cues (no blind <=18w brisk fallback).
    if has_brisk_frame and not has_def and quant_n == 0 and not has_deriv and tech_n <= 2:
        return "brisk", False
    if (
        re.search(r"\b(?:first|second|third),\s+(?:how|what|why|[a-z]{3,}ing)\b", text, re.I)
        and quant_n == 0
        and not has_deriv
        and not has_def
        and tech_n <= 2
    ):
        return "brisk", False
    if len(words) <= 16 and not has_def and quant_n == 0 and not has_deriv and tech_n == 0:
        return "brisk", False

    return "steady", False


def plan_chapter_pacing(
    chapter_key: str,
    sentences: tuple[str, ...],
    pauses: tuple[SpeechPause, ...],
    overrides: tuple[SpeechPace, ...],
    *,
    mode: AudioMode,
    base_speed: float,
    adaptive: bool = True,
) -> list[SentencePacePlan]:
    """Plan smooth per-sentence tiers, speeds, and default inter-sentence gaps for one chapter."""
    count = len(sentences)
    if count == 0:
        return []
    pause_map = {p.after: p for p in pauses}
    override_map = {item.sentence: item.pace for item in overrides}

    tiers: list[PaceTier] = []
    locked: list[bool] = []
    hard_measured: list[bool] = []
    is_brisk_frame: list[bool] = []
    has_substantive_tech: list[bool] = []

    for idx, text in enumerate(sentences, 1):
        quant_n, has_formula, has_trap, has_deriv, _, has_def, brisk_frame, tech_n = (
            _sentence_signals(text)
        )
        is_brisk_frame.append(brisk_frame and not has_def and not has_formula and quant_n == 0)
        has_substantive_tech.append(
            has_def or has_formula or has_trap or has_deriv or quant_n >= 1 or tech_n >= 1
        )
        if idx in override_map:
            tiers.append(override_map[idx])
            locked.append(True)
            hard_measured.append(override_map[idx] == "measured")
        else:
            tier, is_hard = classify_sentence(text)
            tiers.append(tier)
            locked.append(False)
            hard_measured.append(is_hard)

    if adaptive and count >= 3:
        # Pass 1: Run cohesion — smooth out twitchy single-sentence oscillations while preserving
        # explicit brisk signposts and never accelerating substantive technical lines into brisk.
        for i in range(1, count - 1):
            if locked[i]:
                continue
            if (
                tiers[i - 1] == "measured"
                and tiers[i + 1] == "measured"
                and tiers[i] == "steady"
                and not is_brisk_frame[i]
                and len(sentences[i].split()) <= 18
            ):
                tiers[i] = "measured"
            elif (
                tiers[i - 1] == "brisk"
                and tiers[i + 1] == "brisk"
                and tiers[i] == "steady"
                and not has_substantive_tech[i]
            ):
                tiers[i] = "brisk"
            elif (
                tiers[i - 1] == "brisk"
                and tiers[i + 1] == "brisk"
                and tiers[i] == "measured"
                and not hard_measured[i]
            ):
                tiers[i] = "steady"

        # Pass 2: Smooth gear-shifts — eliminate isolated brisk spikes adjacent to measured beats
        # and ramp brisk <-> measured runs through steady so adjacent speed steps stay <= ~0.08.
        for i in range(count):
            if tiers[i] != "brisk" or locked[i]:
                continue
            prev_tier = tiers[i - 1] if i > 0 else None
            next_tier = tiers[i + 1] if i + 1 < count else None
            if (
                prev_tier != "brisk"
                and next_tier != "brisk"
                and (prev_tier == "measured" or next_tier == "measured")
            ):
                tiers[i] = "steady"

        for i in range(count - 1):
            if (
                tiers[i] == "brisk"
                and tiers[i + 1] == "measured"
                and not locked[i]
                and i > 0
                and tiers[i - 1] == "brisk"
            ):
                tiers[i] = "steady"
            elif (
                tiers[i] == "measured"
                and tiers[i + 1] == "brisk"
                and not locked[i + 1]
                and i + 2 < count
                and tiers[i + 2] == "brisk"
            ):
                tiers[i + 1] = "steady"

    gap_table = MODE_TIER_GAP[mode]
    pre_breath = PRE_MEASURED_BREATH[mode]
    plans: list[SentencePacePlan] = []
    for i in range(count):
        tier = tiers[i] if adaptive else "steady"
        gap = gap_table[tier]
        if (
            adaptive
            and i + 1 < count
            and tier == "brisk"
            and tiers[i + 1] == "measured"
            and (i + 1) not in pause_map
        ):
            gap = max(gap, pre_breath)
        plans.append(
            SentencePacePlan(
                chapter=chapter_key,
                sentence=i + 1,
                tier=tier,
                speed=speed_for_tier(tier, base_speed, mode=mode, adaptive=adaptive),
                gap=gap,
                locked=locked[i],
            )
        )
    return plans


def plan_script_pacing(
    script: CategoryScript,
    profile: VoiceProfile | None = None,
) -> dict[tuple[str, int], SentencePacePlan]:
    """Compute the full `(chapter_key, 1-based sentence_index) -> SentencePacePlan` map."""
    if script.rules < 2 or script.mode is None:
        speed = round(max(0.60, min(1.80, base_speed_for(None, profile))), 2)
        return {
            (ch.key, idx): SentencePacePlan(
                chapter=ch.key,
                sentence=idx,
                tier="steady",
                speed=speed,
                gap=0.35,
            )
            for ch in script.chapters
            for idx in range(1, len(ch.sentences) + 1)
        }
    use_adaptive = adaptive_enabled(profile)
    base = base_speed_for(script.mode, profile)
    out: dict[tuple[str, int], SentencePacePlan] = {}
    for ch in script.chapters:
        for item in plan_chapter_pacing(
            ch.key,
            ch.sentences,
            ch.pauses,
            ch.pacing,
            mode=script.mode,
            base_speed=base,
            adaptive=use_adaptive,
        ):
            out[(ch.key, item.sentence)] = item
    return out


def estimate_sentence_seconds(
    sentence: str,
    plan: SentencePacePlan,
    mode: AudioMode | None,
    base_speed: float,
) -> float:
    """Estimate spoken articulation duration (seconds) for one sentence under its planned tier."""
    words = len(sentence.split())
    ref_mode: AudioMode = mode if mode in MODE_WORDS_PER_SECOND else "study"
    ref_base = RECOMMENDED_BASE_SPEED[ref_mode]
    speed_scale = max(0.65, min(1.5, base_speed / ref_base))
    wps = MODE_WORDS_PER_SECOND[ref_mode] * _TIER_WPS_SCALE[plan.tier] * speed_scale
    return words / max(1.0, wps)


def pacing_summary(plans: dict[tuple[str, int], SentencePacePlan]) -> dict[str, object]:
    """Summarize tier distribution and resolved speed range for `check` / `compile` diagnostics."""
    counts: dict[PaceTier, int] = {"brisk": 0, "steady": 0, "measured": 0}
    speeds: list[float] = []
    for item in plans.values():
        counts[item.tier] += 1
        speeds.append(item.speed)
    return {
        "brisk": counts["brisk"],
        "steady": counts["steady"],
        "measured": counts["measured"],
        "speed_range": [min(speeds), max(speeds)] if speeds else [],
    }
