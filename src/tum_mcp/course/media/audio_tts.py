"""Built-in local Kokoro TTS synthesis with amortized worker startup and course-local chunk cache.

Resolves the host's shared Kokoro ONNX runtime and verified model cache (`references/kokoro.md`),
reuses unchanged speech chunks across sentence insertions or chapter regroupings via a course-local
text+voice cache (`audio/.build/.chunk-cache/`), and synthesizes all missing chunks across one or
more stems inside a single FP32 CPU worker session.
"""

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from tum_mcp.course.media.audio_project import _chunks, _voice, audio, load_script
from tum_mcp.course.media.video_content import VoiceProfile, canonical, sha256, voice_tag
from tum_mcp.errors import CampusError, Code

# Verified espeak-ng en-us mispronunciations of common university CS/math/physics/EE terms.
# Each patch is word-gated so homophone collisions (e.g. Poisson vs poison) never trigger falsely.
KOKORO_PRONUNCIATION_VERSION = "kp4"
KOKORO_PRONUNCIATION_PATCHES: tuple[tuple[str, str, str], ...] = (
    (r"\bstochastic", "stətʃˈæstɪk", "stəkˈæstɪk"),
    (r"\bbayesian\b", "beɪˈiːʒən", "bˈeɪziən"),
    (r"\bviterbi\b", "vˈaɪɾɚbˌaɪ", "vɪtˈɜːbi"),
    (r"\bpoisson\b", "pˈɔɪsən", "pwɑːsˈɔn"),
    (r"\bbernoulli\b", "bˈɜːnaʊli", "bɚnˈuːli"),
    (r"\bdirichlet\b", "dˈɪɹɪtʃlɪt", "dɪɹɪklˈeɪ"),
    (r"\beigen", "ˈaɪdʒən", "ˈaɪɡən"),
    (r"\bfourier\b", "fˈɔːɹiɚ", "fˈʊɹieɪ"),
    (r"\blaplace\b", "lˈæpleɪs", "ləplˈɑːs"),
    (r"\blagrange\b", "lˈæɡɹeɪndʒ", "ləɡɹˈɑːnʒ"),
    (r"\blagrangian\b", "læɡɹˈæŋɡiən", "ləɡɹˈɑːndʒiən"),
    (r"\baperiodic\b", "eɪpˈɪɹiˈɑːdɪk", "ˌeɪpɪɹiˈɑːdɪk"),
    (r"\bcauchy\b", "kˈɔːtʃi", "koʊʃˈiː"),
    (r"\bkronecker\b", "kɹˈoʊŋkɚ", "kɹˈoʊnɛkɚ"),
    (r"\bdirac\b", "dˈɜːɹæk", "dɪɹˈæk"),
    (r"\bdijkstra", "dˈeɪkstɹə", "dˈaɪkstɹə"),
    (r"\bisr\b", "ˈɪsɚ", "ˌaɪˌɛsˈɑːɹ"),
    (r"\birq\b", "ˈɜːk", "ˌaɪˌɑːɹkjˈuː"),
    (r"\bmmio\b", "ˈɛmmˈiːoʊ", "ˌɛmˌɛmˌaɪˈoʊ"),
    (r"\bgpio\b", "dʒˈiːpˈiːoʊ", "dʒˌiːpˌiːˌaɪˈoʊ"),
    (r"\bspi\b", "spˈaɪ", "ˌɛspˌiːˈaɪ"),
    (r"\bcnot\b", "sˈiːnˈɑːt", "sˈiː nˈɑːt"),
    (r"\ba-star\b", "ˈeɪstˈɑːɹ", "ˈeɪ stˈɑːɹ"),
    (r"\bram\b", "ˌɑːɹɹˌeɪˈɛm", "ɹˈæm"),
    (r"\bpauli\b", "pˈɔːli", "pˈaʊli"),
    (r"\bepr\b", "ˈɛpɚ", "ˌiːpˌiːˈɑːɹ"),
    (r"\badc\b", "ˈædk", "ˌeɪdˌiːsˈiː"),
    (r"\balu\b", "ɐlˈuː", "ˌeɪˌɛljˈuː"),
    (r"\bprintf\b", "pɹˈɪntf", "pɹˈɪnt ˈɛf"),
    (r"\bscanf\b", "skˈænf", "skˈæn ˈɛf"),
    (r"\bmodulo\b", "mədʒˈuːloʊ", "mˈɑːdʒʊloʊ"),
    (r"\bpreprocess", "pɹɪpɹˈɑːsɛs", "pɹˌiːpɹˈɑːsɛs"),
)
_SIGNED_HYPHEN_RE = re.compile(
    r"\b(plus|minus)-(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)\b",
    re.I,
)
_COMPOUND_HYPHEN_RE = re.compile(
    r"\b(single|double|multi|zero|one|two|three|four|five)-"
    r"(step|state|node|value|way|pass|line|layer|level|path|stage)\b",
    re.I,
)


def normalize_kokoro_text(text: str) -> str:
    """TTS-only cleanup for hyphenated compounds espeak-ng smashes together ('plus-ten')."""
    cleaned = _SIGNED_HYPHEN_RE.sub(r"\1 \2", text)
    cleaned = _COMPOUND_HYPHEN_RE.sub(r"\1 \2", cleaned)
    return cleaned


def _kokoro_lang(profile: VoiceProfile) -> str:
    """Map generic 'en' to a Kokoro espeak-ng dialect ('en-gb' for b* voices, else 'en-us')."""
    raw = profile.language.strip().lower()
    if raw == "en":
        return "en-gb" if profile.voice.strip().lower().startswith("b") else "en-us"
    return profile.language


def chunk_tts_revision(text: str, profile: VoiceProfile | None) -> str | None:
    """Return a cache-busting tag ONLY when Kokoro pronunciation/hyphen patches affect `text`."""
    if profile is None or profile.provider.lower() != "kokoro":
        return None
    if not profile.language.lower().startswith("en"):
        return None
    if normalize_kokoro_text(text) != text:
        return KOKORO_PRONUNCIATION_VERSION
    for pattern, _, _ in KOKORO_PRONUNCIATION_PATCHES:
        if re.search(pattern, text, re.I):
            return KOKORO_PRONUNCIATION_VERSION
    return None


_WORKER_SCRIPT = r"""
import json, os, re, sys, time, wave
from pathlib import Path
import numpy as np

job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
t0 = time.perf_counter()
import espeakng_loader
from kokoro_onnx import Kokoro
from kokoro_onnx.config import EspeakConfig

espeak_data = job.get("espeak_data") or espeakng_loader.get_data_path()
espeak_lib = espeakng_loader.get_library_path()
kokoro = Kokoro(
    job["model_path"],
    job["voices_path"],
    espeak_config=EspeakConfig(lib_path=espeak_lib, data_path=espeak_data),
)
patches = job.get("pronunciation_patches") or []
vocab = kokoro.tokenizer.vocab
load_s = round(time.perf_counter() - t0, 3)

t1 = time.perf_counter()
done = 0
for item in job["items"]:
    text = item["text"]
    lang = item["lang"]
    speed = float(item["speed"])
    use_phonemes = False
    payload = text
    if patches and lang.lower().startswith("en"):
        matched = [
            (wrong, right)
            for pattern, wrong, right in patches
            if re.search(pattern, text, re.I) and all(ch in vocab for ch in right)
        ]
        if matched:
            ph = kokoro.tokenizer.phonemize(text, lang=lang)
            patched = ph
            for wrong, right in matched:
                patched = patched.replace(wrong, right)
            if patched != ph:
                payload = patched
                use_phonemes = True
    samples, sr = kokoro.create(
        payload,
        voice=item["voice"],
        speed=speed,
        lang=lang,
        is_phonemes=use_phonemes,
    )
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    out_path = Path(item["cache_path"])
    out_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = out_path.with_suffix(f".tmp-{os.getpid()}.wav")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm)
    os.replace(tmp, out_path)
    done += 1
synth_s = round(time.perf_counter() - t1, 3)
print(
    json.dumps(
        {
            "ok": True,
            "synthesized": done,
            "model_load_seconds": load_s,
            "synthesis_seconds": synth_s,
        }
    )
)
"""


def _shared_tts_cache() -> Path:
    if override := os.environ.get("TUM_MCP_TTS_CACHE"):
        return Path(override).expanduser()
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library/Caches/tum-mcp/tts"
    if system == "Windows":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
        return Path(base) / "tum-mcp/Cache/tts"
    xdg = os.environ.get("XDG_CACHE_HOME")
    base_dir = Path(xdg) if xdg and Path(xdg).is_absolute() else (Path.home() / ".cache")
    return base_dir / "tum-mcp/tts"


def _shared_tts_runtimes() -> Path:
    if override := os.environ.get("TUM_MCP_TTS_RUNTIME"):
        return Path(override).expanduser()
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library/Application Support/tum-mcp/tts/runtimes"
    if system == "Windows":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
        return Path(base) / "tum-mcp/tts/runtimes"
    xdg = os.environ.get("XDG_DATA_HOME")
    base_dir = Path(xdg) if xdg and Path(xdg).is_absolute() else (Path.home() / ".local/share")
    return base_dir / "tum-mcp/tts/runtimes"


def _find_kokoro_python() -> Path:
    if override := os.environ.get("TUM_MCP_TTS_PYTHON"):
        py = Path(override).expanduser()
        if py.is_file():
            return py
    runtimes_dir = _shared_tts_runtimes()
    if runtimes_dir.is_file():
        return runtimes_dir
    rel_py = "Scripts/python.exe" if platform.system() == "Windows" else "bin/python"
    if runtimes_dir.is_dir():
        for entry in sorted(runtimes_dir.iterdir(), reverse=True):
            if entry.is_dir() and entry.name.startswith("kokoro-onnx"):
                candidate = entry / rel_py
                if candidate.is_file():
                    return candidate
    raise CampusError(
        Code.ACTION_REQUIRED,
        f"No shared Kokoro ONNX runtime found under {runtimes_dir}. "
        "Follow references/kokoro.md to set up the shared runtime once.",
    )


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_kokoro_assets(profile: VoiceProfile) -> tuple[Path, Path, Path | None]:
    cache_root = _shared_tts_cache()
    variant = profile.model if profile.model and profile.model != "unknown" else "kokoro-v1.0-fp32"
    kokoro_dir = cache_root / "kokoro"
    model_dir = kokoro_dir / variant
    if not model_dir.is_dir():
        # Fall back to kokoro-v1.0-fp32 when profile.model names e.g. 'kokoro-v1.0'
        fallback = kokoro_dir / "kokoro-v1.0-fp32"
        if fallback.is_dir():
            model_dir = fallback
        else:
            raise CampusError(
                Code.ACTION_REQUIRED,
                f"Shared Kokoro model assets not found under {model_dir}. "
                "Follow references/kokoro.md to populate the shared cache.",
            )
    receipt_path = model_dir / "receipt.json"
    if receipt_path.is_file():
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        model_info = receipt.get("model") or {}
        voices_info = receipt.get("voices") or {}
        model_path = model_dir / str(model_info.get("file", "kokoro-v1.0.onnx"))
        voices_path = model_dir / str(voices_info.get("file", "voices-v1.0.bin"))
        if not model_path.is_file() or not voices_path.is_file():
            raise CampusError(
                Code.ACTION_REQUIRED,
                f"Kokoro model files are missing in {model_dir}.",
            )
        for info, fpath in ((model_info, model_path), (voices_info, voices_path)):
            want_sha = info.get("sha256")
            if want_sha and _file_sha256(fpath) != want_sha:
                raise CampusError(
                    Code.INVALID_RESPONSE,
                    f"Shared Kokoro asset '{fpath.name}' failed SHA-256 verification.",
                )
    else:
        model_path = model_dir / "kokoro-v1.0.onnx"
        voices_path = model_dir / "voices-v1.0.bin"
        if not model_path.is_file() or not voices_path.is_file():
            raise CampusError(
                Code.ACTION_REQUIRED, f"Kokoro model files are missing in {model_dir}."
            )
    espeak_short = cache_root / "espeak-ng-data"
    return model_path, voices_path, espeak_short if espeak_short.is_dir() else None


def _valid_wav(path: Path) -> bool:
    if not path.is_file() or path.is_symlink() or path.is_junction():
        return False
    try:
        with wave.open(str(path), "rb") as wf:
            return wf.getnchannels() >= 1 and wf.getframerate() > 0 and wf.getnframes() > 0
    except (OSError, wave.Error):
        return False


def _cache_key(text: str, tag: str, *, speed: float | None = None, rev: str | None = None) -> str:
    payload: dict[str, object] = {"text": text, "voice_tag": tag}
    if speed is not None:
        payload["speed"] = round(speed, 2)
    if rev is not None:
        payload["rev"] = rev
    return sha256(canonical(payload))[:32]


def _materialize(cache_file: Path, target_file: Path) -> None:
    target_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = target_file.with_suffix(f".tmp-{os.getpid()}.wav")
    shutil.copyfile(cache_file, tmp)
    os.replace(tmp, target_file)


def _run_kokoro_worker(python_exe: Path, job: dict) -> dict:
    with tempfile.TemporaryDirectory(prefix="kokoro-job-") as tmpdir:
        job_file = Path(tmpdir) / "job.json"
        script_file = Path(tmpdir) / "worker.py"
        job_file.write_text(json.dumps(job), encoding="utf-8")
        script_file.write_text(_WORKER_SCRIPT, encoding="utf-8")
        proc = subprocess.run(  # noqa: S603
            [str(python_exe), str(script_file), str(job_file)],
            capture_output=True,
            text=True,
            timeout=1800,
            check=False,
        )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise CampusError(Code.CAPABILITY_UNSUPPORTED, f"Local Kokoro synthesis failed: {detail}")
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise CampusError(Code.INVALID_RESPONSE, "Local Kokoro worker produced no output.")
    return json.loads(lines[-1])


def synthesize(root: Path, stems: list[str]) -> dict:
    """Synthesize all missing chunks for one or more stems using local Kokoro FP32 CPU,
    reusing exact chunks and a course-local text-keyed chunk cache across edits."""
    if not stems:
        raise CampusError(Code.ACTION_REQUIRED, "Pass at least one stem to synthesize.")
    t_start = time.perf_counter()
    cache_dir = audio(root, ".build/.chunk-cache")
    cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    # Plan work across all requested stems before launching any TTS worker.
    stem_stats: dict[str, dict[str, int]] = {}
    pending_by_model: dict[tuple[Path, Path, Path | None], dict[str, dict]] = {}
    materialize_after: list[tuple[Path, Path, str]] = []

    for stem in stems:
        script = load_script(root, stem)
        profile = _voice(root, script.voice)
        if profile.provider.lower() != "kokoro" or not profile.route.startswith("local"):
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED,
                f"Built-in `audio-notes synthesize` supports local Kokoro profiles; "
                f"'{stem}' uses {profile.provider} ({profile.route}).",
            )
        tag = voice_tag(script.voice, profile)
        chunks = _chunks(root, script, profile=profile)
        stats = {"total": len(chunks), "reused_exact": 0, "reused_cache": 0, "synthesized": 0}
        stem_stats[stem] = stats
        speed = float(profile.settings.get("speed", 1.0)) if profile.settings else 1.0

        assets_key: tuple[Path, Path, Path | None] | None = None
        for item in chunks:
            target_path = audio(root, item["file"].removeprefix("audio/"))
            if item["present"] and item["path"] is not None and _valid_wav(item["path"]):
                stats["reused_exact"] += 1
                continue
            item_speed = float(item.get("speed", speed))
            rev = chunk_tts_revision(item["text"], profile)
            tts_text = (
                normalize_kokoro_text(item["text"])
                if profile.language.lower().startswith("en")
                else item["text"]
            )
            ckey = _cache_key(
                tts_text,
                tag,
                speed=item_speed if round(item_speed, 2) != round(speed, 2) else None,
                rev=rev,
            )
            cached_path = cache_dir / f"{ckey}.wav"
            if _valid_wav(cached_path):
                _materialize(cached_path, target_path)
                stats["reused_cache"] += 1
                continue
            if assets_key is None:
                assets_key = _resolve_kokoro_assets(profile)
            bucket = pending_by_model.setdefault(assets_key, {})
            if ckey not in bucket:
                bucket[ckey] = {
                    "text": tts_text,
                    "voice": profile.voice,
                    "speed": item_speed,
                    "lang": _kokoro_lang(profile),
                    "cache_path": str(cached_path),
                }
            materialize_after.append((cached_path, target_path, stem))

    total_load_s = 0.0
    total_synth_s = 0.0
    if pending_by_model:
        python_exe = _find_kokoro_python()
        for (model_path, voices_path, espeak_data), items_map in pending_by_model.items():
            worker_out = _run_kokoro_worker(
                python_exe,
                {
                    "model_path": str(model_path),
                    "voices_path": str(voices_path),
                    "espeak_data": str(espeak_data) if espeak_data is not None else None,
                    "pronunciation_patches": [list(p) for p in KOKORO_PRONUNCIATION_PATCHES],
                    "items": list(items_map.values()),
                },
            )
            total_load_s += float(worker_out.get("model_load_seconds", 0.0))
            total_synth_s += float(worker_out.get("synthesis_seconds", 0.0))

        for cached_path, target_path, stem in materialize_after:
            if not _valid_wav(cached_path):
                raise CampusError(
                    Code.INVALID_RESPONSE,
                    f"Synthesized chunk failed WAV validation for '{stem}': {cached_path.name}",
                )
            _materialize(cached_path, target_path)
            stem_stats[stem]["synthesized"] += 1

    return {
        "stems": [{"stem": stem, **stem_stats[stem]} for stem in stems],
        "elapsed_seconds": round(time.perf_counter() - t_start, 2),
        "model_load_seconds": round(total_load_s, 2),
        "synthesis_seconds": round(total_synth_s, 2),
        "chunk_cache": "audio/.build/.chunk-cache",
    }


def synthesize_video(root: Path, stem: str, key: str, profile: VoiceProfile) -> None:
    """Use the same local speaker and model for missing storyboard sentences."""
    from tum_mcp.course.media.video_project import narration
    from tum_mcp.course.project.store import confined

    pending = []
    for line in narration(root, stem, key):
        if line["present"]:
            continue
        target = confined(root, line["file"])
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        pending.append(
            {
                "text": normalize_kokoro_text(line["text"])
                if profile.language.lower().startswith("en")
                else line["text"],
                "voice": profile.voice,
                "speed": float(line.get("speed", profile.settings.get("speed", 1))),
                "lang": _kokoro_lang(profile),
                "cache_path": str(target),
            }
        )
    if not pending:
        return
    if profile.provider.lower() not in (
        "kokoro",
        "kokoro-onnx",
        "kokoro onnx",
    ) or not profile.route.startswith("local"):
        raise CampusError(
            Code.CAPABILITY_UNSUPPORTED, "This video needs its original speech provider."
        )
    model, voices, espeak = _resolve_kokoro_assets(profile)
    _run_kokoro_worker(
        _find_kokoro_python(),
        {
            "model_path": str(model),
            "voices_path": str(voices),
            "espeak_data": str(espeak) if espeak else None,
            "pronunciation_patches": [list(p) for p in KOKORO_PRONUNCIATION_PATCHES],
            "items": pending,
        },
    )
    if not all(_valid_wav(Path(str(item["cache_path"]))) for item in pending):
        raise CampusError(
            Code.INVALID_RESPONSE, "The revised narration did not produce valid speech."
        )
