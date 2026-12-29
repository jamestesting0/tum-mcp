"""Plan one local voice around the decisions in a video, before naming any audio."""

import re
from dataclasses import dataclass

from tum_mcp.course.media.audio_pacing import (
    MODE_TIER_GAP,
    plan_chapter_pacing,
)
from tum_mcp.course.media.video_content import (
    CURRENT_RULES,
    PACE,
    ExerciseStoryboard,
    PatternStoryboard,
    Storyboard,
    VoiceProfile,
    chunk_name,
    gaps,
    reads_math,
    voice_tag,
)
from tum_mcp.errors import CampusError, Code

# Numbers are usually spelled out for TTS. Even a very short line can be a calculation.
_QUANTITY = re.compile(
    r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"\w+teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred|thousand|half|quarter|minus|plus|equals|times|percent)\b",
    re.I,
)


@dataclass(frozen=True)
class Delivery:
    tier: str
    speed: float
    gap: float


def local_kokoro(profile: VoiceProfile) -> bool:
    return profile.route.casefold() == "local" and profile.provider.casefold().startswith("kokoro")


def delivery_plan(
    storyboard: Storyboard | ExerciseStoryboard | PatternStoryboard, profile: VoiceProfile
) -> dict[str, Delivery]:
    base = profile.settings.get("speed")
    if (
        profile.settings.get("adaptive_pacing") is not True
        or storyboard.rules != CURRENT_RULES
        or not local_kokoro(profile)
        or any(
            lang.lower().split("-")[0] != "en" for lang in (profile.language, storyboard.language)
        )
        or isinstance(base, bool)
        or not isinstance(base, (int, float))
        or not 0.80 <= base <= 1.0
    ):
        if any(beat.speech_speed is not None for beat in storyboard.beats()):
            raise CampusError(
                Code.ACTION_REQUIRED,
                "A beat with speech_speed requires adaptive pacing on a current English "
                "video with local Kokoro. Remove the override or select a compatible profile.",
            )
        return {}

    mode = "walkthrough" if isinstance(storyboard, ExerciseStoryboard) else "study"
    plan = {}
    for chapter in storyboard.chapters:
        lines = [(b, i, s) for b in chapter.beats for i, s in enumerate(b.narration, 1)]
        speech = plan_chapter_pacing(
            chapter.key, tuple(s for _, _, s in lines), (), (), mode=mode, base_speed=base
        )
        tiers = []
        for (beat, index, text), item in zip(lines, speech, strict=True):
            last = index == len(beat.narration)
            math = reads_math(beat)
            reveal = any(x.reveal and x.cue == index for x in beat.on_screen)
            tier = item.tier
            if (beat.predict and last) or reveal or len(_QUANTITY.findall(text)) >= 2:
                tier = "measured"
            elif tier == "brisk" and (
                math
                or text.endswith("?")
                or _QUANTITY.search(text)
                or beat.kind in {"instance", "work", "verify", "answer", "step", "case", "pitfall"}
            ):
                tier = "steady"
            tiers.append(tier)
        for pos, ((beat, index, text), item) in enumerate(zip(lines, speech, strict=True)):
            math = reads_math(beat)
            last = index == len(beat.narration)
            tier = tiers[pos]
            # Video profiles already run slower than hands-free audio. Bound the
            # excursion so a quick pointer and a dense line still sound connected.
            speed = {
                "steady": base,
                "brisk": min(item.speed, round(base + 0.04, 2)),
                "measured": max(0.80, round(base - (0.02 if math else 0.04), 2)),
            }[tier]
            if beat.speech_speed is not None:
                speed = beat.speech_speed
            between, tail = gaps(beat, storyboard.rules)
            gap = MODE_TIER_GAP[mode][tier]
            if pos + 1 < len(tiers) and tiers[pos + 1] == "measured":
                gap = max(gap, 0.40)
            if last:
                # The next beat supplies its own lead. Keep explicit holds intact.
                if beat.pause_s or math:
                    gap = tail
                else:
                    gap = max(
                        tail,
                        (0.70 if pos == len(lines) - 1 else gap) - PACE[storyboard.rules].lead_in,
                    )
            elif math:
                gap = between
            # Even a quick question needs time to try. The following lead-in
            # counts toward it and an explicit pause already owns that space.
            if text.endswith("?") and not (last and beat.pause_s):
                lead = PACE[storyboard.rules].lead_in if last else 0
                gap = max(gap, 1.25 - lead)
            plan[f"{beat.key}/{index}"] = Delivery(tier, speed, round(gap, 3))
    return plan


def recording_name(
    beat: str, index: int, text: str, key: str, profile: VoiceProfile, delivery: Delivery | None
) -> str:
    """Only an effective speech change should invalidate a cached recording."""
    if delivery:
        settings = dict(profile.settings)
        del settings["adaptive_pacing"]
        settings["speed"] = delivery.speed
        profile = profile.model_copy(update={"settings": settings})
    return chunk_name(beat, index, text, voice_tag(key, profile))
