"""Private CPython 3.13 worker. No campus access; JSON over stdin/stdout only."""

import gc
import hashlib
import importlib
import json
import math
import os
import sys
import wave
from contextlib import redirect_stdout
from pathlib import Path

# Backends that run faster-whisper (CTranslate2) models: same files, different device.
CTRANSLATE2 = frozenset({"cpu", "cuda"})
MAX_SESSION_REQUEST_BYTES = 65536


class _ModelCache:
    """1-slot verified model cache for persistent --session mode."""

    def __init__(self) -> None:
        self.key: tuple[str, str, str, str, tuple[tuple[str, str], ...]] | None = None
        self.model: object = None

    def evict(self) -> None:
        if self.key is None and self.model is None:
            return
        previous_backend = self.key[0] if self.key is not None else None
        self.key = None
        self.model = None
        if previous_backend is not None and previous_backend not in CTRANSLATE2:
            holder = _mlx_model_holder()
            if holder is not None:
                holder.model = None
                holder.model_path = None
        gc.collect()
        mx = sys.modules.get("mlx.core")
        if mx is not None:
            metal = getattr(mx, "metal", None)
            clear_metal = getattr(metal, "clear_cache", None)
            if callable(clear_metal):
                clear_metal()
            else:
                clear_mx = getattr(mx, "clear_cache", None)
                if callable(clear_mx):
                    clear_mx()


def _mlx_model_holder():
    transcribe_mod = sys.modules.get("mlx_whisper.transcribe")
    if transcribe_mod is None:
        try:
            transcribe_mod = importlib.import_module("mlx_whisper.transcribe")
        except ImportError:
            transcribe_mod = None
    holder = getattr(transcribe_mod, "ModelHolder", None)
    if holder is not None:
        return holder
    mlx_mod = sys.modules.get("mlx_whisper")
    return getattr(getattr(mlx_mod, "transcribe", None), "ModelHolder", None)


def decoding_options(backend: str = "mlx") -> dict[str, float | bool]:
    """Shared inference identity; importing this module loads no model libraries."""
    return ({"beam_size": 1, "vad_filter": False} if backend in CTRANSLATE2 else {}) | {
        "word_timestamps": True,
        "temperature": 0.0,
        "condition_on_previous_text": False,
        "hallucination_silence_threshold": 2.0,
    }


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def samples(path: Path):
    import numpy as np

    if (
        not path.is_absolute()
        or path.is_symlink()
        or path.is_junction()
        or path.stat().st_size > 320 * 1024**2
    ):
        raise ValueError("Unusable private PCM path")
    with wave.open(str(path), "rb") as source:
        if (
            source.getframerate() != 16000
            or source.getsampwidth() != 2
            or not 1 <= source.getnchannels() <= 8
            or source.getnframes() > 610 * 16000
        ):
            raise ValueError("Expected bounded 16 kHz signed PCM")
        channels = source.getnchannels()
        data = source.readframes(source.getnframes())
    return np.frombuffer(data, dtype="<i2").reshape(-1, channels)


def analyze(path: Path) -> dict:
    import numpy as np
    import webrtcvad

    pcm = samples(path)
    result = []
    for channel in range(pcm.shape[1]):
        values = pcm[:, channel].copy()
        vad = webrtcvad.Vad(2)
        windows = []
        for start in range(0, len(values), 30 * 16000):
            block = values[start : start + 30 * 16000]
            voiced = sum(
                vad.is_speech(block[i : i + 480].tobytes(), 16000)
                for i in range(0, len(block) - 479, 480)
            )
            windows.append(
                {
                    "start_s": start / 16000,
                    "end_s": (start + len(block)) / 16000,
                    "speech_s": voiced * 0.03,
                }
            )
        floats = values.astype(np.float32) / 32768
        result.append(
            {
                "channel": channel,
                "rms": float(np.sqrt(np.mean(floats * floats))) if len(values) else 0,
                "clipped_fraction": float(np.mean(np.abs(values.astype(np.int32)) >= 32760))
                if len(values)
                else 0,
                "windows": windows,
            }
        )
    return {"duration_s": len(pcm) / 16000, "channels": result}


def pinned_model(repo: str, revision: str, backend: str) -> dict:
    from huggingface_hub import snapshot_download

    weights = "model.bin" if backend in CTRANSLATE2 else "weights.npz"
    supporting = ("tokenizer.json", "vocabulary.txt") if backend in CTRANSLATE2 else ()
    path = Path(
        snapshot_download(
            repo_id=repo,
            revision=revision,
            allow_patterns=["config.json", weights, *supporting],
            token=False,
        )
    )
    if path.name != revision:
        raise ValueError("Unverified model snapshot")
    return {
        "path": str(path),
        "revision": revision,
        "config_sha256": sha256(path / "config.json"),
        "weights_sha256": sha256(path / weights),
        "supporting_sha256": {name: sha256(path / name) for name in supporting},
    }


def _verify_pinned_model(
    model: Path,
    weights: str,
    config_sha256: str,
    weights_sha256: str,
    supporting: dict[str, str],
    required: set[str],
) -> None:
    if (
        sha256(model / "config.json") != config_sha256
        or sha256(model / weights) != weights_sha256
        or any(sha256(model / name) != supporting[name] for name in required)
    ):
        raise ValueError("Pinned model content changed")


def _load_ctranslate2(model: Path, backend: str):
    from faster_whisper import WhisperModel

    device = (
        {"device": "cuda", "device_index": 0, "compute_type": "float16"}
        if backend == "cuda"
        else {"device": "cpu", "compute_type": "int8", "cpu_threads": min(4, os.cpu_count() or 1)}
    )
    return WhisperModel(str(model), local_files_only=True, num_workers=1, **device)


def _finite(
    value: object, fallback: float, *, low: float | None = None, high: float | None = None
) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(number):
        return fallback
    if low is not None and number < low:
        return low
    if high is not None and number > high:
        return high
    return number


def _sanitize_segment(segment: dict) -> dict:
    # Upstream mlx-whisper can emit float("nan") on avg_logprob/probability; keep JSON finite
    # while falling back conservatively (-2.0 flags low_recognition_confidence downstream).
    words = [
        {
            "start": _finite(w.get("start"), 0.0, low=0.0),
            "end": _finite(w.get("end"), 0.0, low=0.0),
            "word": str(w.get("word", "")),
            "probability": _finite(w.get("probability"), 0.0, low=0.0, high=1.0),
        }
        for w in (segment.get("words") or ())
    ]
    return {
        "start": _finite(segment.get("start"), 0.0, low=0.0),
        "end": _finite(segment.get("end"), 0.0, low=0.0),
        "text": str(segment.get("text", "")),
        "avg_logprob": _finite(segment.get("avg_logprob"), -2.0),
        "no_speech_prob": _finite(segment.get("no_speech_prob"), 0.0, low=0.0, high=1.0),
        "compression_ratio": _finite(segment.get("compression_ratio"), 0.0, low=0.0),
        "words": words,
    }


def recognize(request: dict, *, cache: _ModelCache | None = None) -> dict:
    import numpy as np

    model = Path(request["model"])
    backend = request.get("backend", "mlx")
    weights = "model.bin" if backend in CTRANSLATE2 else "weights.npz"
    supporting = json.loads(request.get("supporting_sha256", "{}"))
    required = {"tokenizer.json", "vocabulary.txt"} if backend in CTRANSLATE2 else set()
    if set(supporting) != required:
        raise ValueError("Missing or unexpected pinned supporting assets")
    cache_key = (
        backend,
        str(model),
        request["config_sha256"],
        request["weights_sha256"],
        tuple(sorted(supporting.items())),
    )
    if backend in CTRANSLATE2:
        ct2_hit = cache is not None and cache.key == cache_key and cache.model is not None
        if not ct2_hit:
            _verify_pinned_model(
                model,
                weights,
                request["config_sha256"],
                request["weights_sha256"],
                supporting,
                required,
            )
        pcm = samples(Path(request["audio"]))
        channel = request["channel"]
        if not 0 <= channel < pcm.shape[1]:
            raise ValueError("Audio channel outside input")
        audio = pcm[:, channel].astype(np.float32) / 32768
        options = {"language": request["language"]} if request.get("language") else {}
        if ct2_hit and cache is not None:
            decoder = cache.model
        else:
            if cache is not None:
                cache.evict()
            decoder = _load_ctranslate2(model, backend)
            if cache is not None:
                cache.key = cache_key
                cache.model = decoder
        return recognize_ctranslate2(model, audio, options, backend, decoder=decoder)

    import mlx_whisper

    holder = _mlx_model_holder()
    mlx_hit = (
        cache is not None
        and cache.key == cache_key
        and holder is not None
        and getattr(holder, "model", None) is not None
        and getattr(holder, "model_path", None) == str(model)
    )
    if not mlx_hit:
        _verify_pinned_model(
            model,
            weights,
            request["config_sha256"],
            request["weights_sha256"],
            supporting,
            required,
        )
    pcm = samples(Path(request["audio"]))
    channel = request["channel"]
    if not 0 <= channel < pcm.shape[1]:
        raise ValueError("Audio channel outside input")
    audio = pcm[:, channel].astype(np.float32) / 32768
    options = {"language": request["language"]} if request.get("language") else {}
    if not mlx_hit and cache is not None:
        cache.evict()
    result = mlx_whisper.transcribe(
        audio,
        path_or_hf_repo=str(model),
        verbose=None,
        **decoding_options(),
        **options,
    )
    if cache is not None:
        holder = _mlx_model_holder()
        if (
            holder is not None
            and getattr(holder, "model", None) is not None
            and getattr(holder, "model_path", None) == str(model)
        ):
            cache.key = cache_key
            cache.model = None
    return {
        "language": result["language"],
        "segments": [_sanitize_segment(segment) for segment in result["segments"]],
    }


def recognize_ctranslate2(model: Path, audio, options: dict, backend: str, *, decoder=None) -> dict:
    active = decoder if decoder is not None else _load_ctranslate2(model, backend)
    segments, info = active.transcribe(audio, **decoding_options(backend), **options)
    return {
        "language": info.language,
        "segments": [
            {
                "start": s.start,
                "end": s.end,
                "text": s.text,
                "avg_logprob": s.avg_logprob,
                "no_speech_prob": s.no_speech_prob,
                "compression_ratio": s.compression_ratio,
                "words": [
                    {"start": w.start, "end": w.end, "word": w.word, "probability": w.probability}
                    for w in (s.words or ())
                ],
            }
            for s in segments
        ],
    }


def health(backend: str) -> dict:
    import webrtcvad

    webrtcvad.Vad(2)
    if backend == "cpu":
        import ctranslate2

        importlib.import_module("faster_whisper")
        if "int8" not in ctranslate2.get_supported_compute_types("cpu"):
            raise ValueError("CPU int8 inference unavailable")
    elif backend == "cuda":
        import ctranslate2

        importlib.import_module("faster_whisper")
        if ctranslate2.get_cuda_device_count() < 1:
            raise ValueError("No CUDA 12 capable GPU visible to CTranslate2")
        if "float16" not in ctranslate2.get_supported_compute_types("cuda"):
            raise ValueError("GPU lacks float16 inference")
        cublas_ready()
    else:
        import mlx.core as mx

        importlib.import_module("mlx_whisper")
        if not mx.metal.is_available():
            raise ValueError("Metal unavailable")
    return {"ready": True}


def load_cublas():
    """Load cuBLAS exactly as CTranslate2 4.8 does; needs no GPU."""
    import ctypes

    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.SetDllDirectoryW.argtypes = (ctypes.c_wchar_p,)
        kernel32.LoadLibraryW.argtypes = (ctypes.c_wchar_p,)
        kernel32.LoadLibraryW.restype = ctypes.c_void_p
        kernel32.SetDllDirectoryW(os.path.join(os.environ["CUDA_PATH"], "bin"))
        handle = kernel32.LoadLibraryW("cublas64_12.dll")
        if not handle:
            raise ValueError("cublas64_12.dll could not be loaded")
        return ctypes.WinDLL("cublas64_12.dll", handle=handle)
    return ctypes.CDLL("libcublas.so.12")


def cublas_ready() -> None:
    """Create and release a cuBLAS handle, which needs a working GPU and driver."""
    import ctypes

    library = load_cublas()
    blas = ctypes.c_void_p()
    if library.cublasCreate_v2(ctypes.byref(blas)) != 0:
        raise ValueError("cuBLAS could not initialize on the GPU")
    library.cublasDestroy_v2(blas)


def _dispatch(request: dict, *, cache: _ModelCache | None = None) -> dict:
    match request["action"]:
        case "health":
            return health(request["backend"])
        case "model":
            return pinned_model(request["repo"], request["revision"], request["backend"])
        case "analyze":
            return analyze(Path(request["audio"]))
        case "transcribe":
            return recognize(request, cache=cache)
        case _:
            raise ValueError("Unsupported worker action")


def _run_session() -> None:
    cache = _ModelCache()
    output = sys.stdout.buffer
    try:
        while True:
            raw = sys.stdin.buffer.readline(MAX_SESSION_REQUEST_BYTES)
            if not raw:
                break
            oversized = len(raw) >= MAX_SESSION_REQUEST_BYTES and not raw.endswith(b"\n")
            try:
                if oversized:
                    raise ValueError("Worker request exceeds line bound")
                request = json.loads(raw)
                if not isinstance(request, dict):
                    raise ValueError("Worker request must be a JSON object")
                with redirect_stdout(sys.stderr):
                    result = _dispatch(request, cache=cache)
                line = (json.dumps({"ok": True, "result": result}, allow_nan=False) + "\n").encode(
                    "utf-8"
                )
            except Exception:  # noqa: BLE001 - private diagnostics stay out of stdout
                line = b'{"ok":false}\n'
            try:
                output.write(line)
                output.flush()
            except BrokenPipeError:
                break
            if oversized:
                break
    finally:
        cache.evict()


def main() -> None:
    if "--session" in sys.argv[1:]:
        _run_session()
        return
    request = json.loads(sys.stdin.buffer.read(16385))
    with redirect_stdout(sys.stderr):
        result = _dispatch(request)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
