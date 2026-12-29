# Narration and voice

## Writing for video

The narrator explains while the picture shows. Speak to the viewer in a natural,
conversational tone. Use short sentences with one idea each. Refer to what is on
screen by name plus a non-color cue ("the circled frontier node c"), never "this"
alone. Quote a displayed phrase exactly when its wording or pronunciation
is the lesson. Otherwise, explain what the viewer can learn from the text.
Leave production directions out of the narration. Write symbols and
acronyms the way they should be spoken. Keep a
pronunciation map in `videos/voice.json` and apply it when writing sentences.
Match each cue to a single change of attention. If the voice moves from an
arrow to a deadline, give the deadline its own cue. When several events happen
together, hold that instant while you explain which choices it allows. Trade a
repeated conclusion for the reason the tempting alternative fails. Narration over
formulas runs at about 145 words per minute, the pace chosen by watching sped-up copies:
for a new Kokoro `af_heart` profile start at `speed` 0.87. Check the actual setting
before synthesis. The first profile in the file may be faster. Short words in a
calculation can push even this voice over the limit. After synthesis, check the timing command's
`next_action` for `pace.formula` outside 125 to 165. Fix the phrasing of an
outlier, regenerate only changed recordings and measure again before rendering.
The render checks the same range. Timing holds the screen still for at least 0.87 s after each sentence in a beat
that shows mathematics. Each storyboard sentence becomes one audio
file. Aim for roughly 25 words or fewer per sentence. Listen to the
longest recording in the difficult passage. A good average can hide a
clause that asks the student to follow three operations without a break.
Caption breaks alone give them no extra thinking time.

## Keep good takes through a split

For local Kokoro, run `narration PROJECT NEW --profile KEY --reuse-from OLD`
for each part **before** replacing the old timing with `timing`. OLD can be the
same stem when you have moved a sentence. This copies unique timed WAVs for
the same source, words, voice profile and effective speed. Existing recordings
stay in place. Check `reused_from` and synthesize the missing files. If moving
a phrase changes its emphasis or pronunciation, record it again. Always
measure the new sequence and listen across the joins. Omit the option for
a read-only list.

## Direct the pace

Read the line over the intended action. If a newcomer has to locate a symbol,
learn its name and compare two values in one breath, split the cue before
adjusting speed. Let the student see the alternatives while hearing the question.
Give the decision room, then show what rules one option out. After a seek, name
the object and the pending question before continuing.

Read a calculation aloud without its punctuation. Can a listener sketch the
input, pair the right entries and explain the choice? Say what belongs
inside a group before applying an operation to the whole group. For a column, say
“one at the top, zero below.” Save “one over two” for a fraction. If a
factor applies to the whole column, say so. Leave the arithmetic visible.
Split the lesson before cutting the verbs to fit a time limit.

| Moment | Speech and picture |
| --- | --- |
| Familiar setup or return | Move briskly over the known ground. Reuse the same object and position. |
| New term | Give its everyday job first. Attach the precise name as the object acts. |
| Expression | Say what the terms count. For a conditional probability, name what was observed and what is unknown. Point to the corresponding terms in that order. |
| Choice or sign change | Slow down. Make the operands readable before the change. Leave the picture still while the viewer decides. |
| Check | Return to the opening question and use the worked state to rule out one plausible mistake. |

An optional local setting, `"adaptive_pacing": true` inside the profile's
`settings`, uses Audio Notes' English pacing for current-rules videos with local
Kokoro and a numeric base `speed` of 0.80–1.00. Preserve established profiles
unless a pacing change is requested. With a 0.87 base, expect up to 0.91 on
simple framing, 0.87 on ordinary explanations and 0.83–0.85 on difficult cues.
A dense chapter may need no brisk cues. For other voices and older rules keep
the existing delivery. Check the actual `narration` output.

If measured speech still rushes a necessary calculation, fix the wording
first. With this adaptive profile you can set `"speech_speed": 0.80` on
the affected storyboard beat alone (absolute Kokoro speed, 0.76–1.00).
Use the measured rate to estimate a correction. For example, 170 words per
minute at 0.87 suggests about 0.79 for 155. This keeps the automatic gaps
and prediction hold. Regenerate changed files and remeasure. Listen through
both joins at normal playback speed. If the voice drags, split the thought
and remove the override. An unclear operation still needs a demonstration.

Use each returned `speed` in the voice call. `pace` describes the intended
delivery. `gap_after` is silence the timeline supplies after the file, separate
from the beat's explicit hold and the next beat's lead. Never bake extra silence
into the recording. A cue ending in a question mark gets at least 1.25 seconds
to think, including the next lead-in. An explicit beat hold takes precedence.
Keep the longer prediction for the decisive step. Play the
joins at normal speed. If a term sounds like an article or a string of letters,
rephrase it by role, then check the recording against the math.

Adaptive narration marks likely ambiguous uses of the letter A with
`pronunciation_review`. For US English, inspect the flagged sentence with
`k.tokenizer.phonemize(text, "en-us")` on your Kokoro instance before
synthesis. Listen for “for A” merging into one word. Check lowercase
variables too. In “a plus b” the first letter
names a value. In “a plus sign” it is an article. Correct just the affected sound to
`ˈeɪ` in the tokenized sentence and synthesize it with `is_phonemes=True`.
Keep articles unchanged, even in a sentence that also names a matrix or job.
Remeasure updated recordings. Listen to flagged words in the finished clip,
including reused takes.

## Voice provider

Honor the user's provider preference and any existing course voice first. Otherwise
prefer the free ElevenLabs text-to-speech website when it really generates the
supplied text and lets you download it; check one short sentence first and confirm
the download speaks that text. Use local Kokoro (kokoro-onnx in a uv environment
outside the course) when ElevenLabs is unavailable, exhausted or blocked, unless the
user restricts the provider. Never create accounts, pay, spend existing credits,
solve CAPTCHAs or rotate identities to get around a limit. Send only reviewed
narration text to a cloud service.

Kokoro has no German voice. For a language no authorized voice supports, keep
narration pending with the precise reason, render a silent draft
(`timing --silent`) for visual review only, and do not translate. Silent drafts are
never published.

Shared Kokoro model files and runtimes belong in host user storage, never in the
course. Model files: macOS `~/Library/Caches/tum-mcp/tts/kokoro/`, Windows
`%LOCALAPPDATA%\tum-mcp\Cache\tts\kokoro\`, Linux `$XDG_CACHE_HOME/tum-mcp/tts/kokoro/`
(default `~/.cache/...`). The runtime, a virtual environment with kokoro-onnx named by
version, Python ABI and platform: macOS `~/Library/Application Support/tum-mcp/tts/runtimes/`,
Windows `%LOCALAPPDATA%\tum-mcp\tts\runtimes\`, Linux `$XDG_DATA_HOME/tum-mcp/tts/runtimes/`
(default `~/.local/share/...`). Look there first and reuse a compatible runtime
(`runtimes/kokoro-onnx-0.6.1-cp313-darwin-arm64/bin/python`); build one only when none
fits. Upstream publishes no digest for the Kokoro release files, so
record their SHA-256 in a receipt at the first download, verify against it and reuse
them; never per course. eSpeak NG ignores a data path longer than about 160
characters and falls back to a build path (`Error processing file
'/Users/runner/.../phontab'`); the macOS runtime path exceeds that, so copy
`espeak-ng-data` once into the shared cache (for example
`~/Library/Caches/tum-mcp/tts/espeak-ng-data`) and pass it as kokoro-onnx's
`EspeakConfig(data_path=...)`.

## Profiles and files

Add the actual voice to `videos/voice.json` under `profiles` before synthesis: key,
`provider`, `route` (for example "anonymous website" or "local"), `voice`,
`language`, `model` (or "unknown") and `settings`. One profile per video. The
effective voice settings, including the resolved speed, determine each chunk's
name. A gap change alone can reuse the recording.

`tum-mcp video-notes narration PROJECT STEM --profile KEY` lists each sentence with
the exact file to write under `videos/.build/STEM/audio/` (any of wav, mp3, m4a,
flac, ogg; exactly one per sentence). Files that already exist are reused. Then
`timing PROJECT STEM --profile KEY` measures them, rejects missing files and flags
implausible speech rates (likely truncated or garbled audio), and writes the beat
timing the scenes use. Changing any sentence means writing its new file and running
timing again; reuse a sentence only when its listed filename stays the same.
