"""Video Notes runtime worker: one JSON request on stdin, one JSON result on stdout."""

import importlib.util
import json
import os
import shutil
import sys
import traceback
from fractions import Fraction
from pathlib import Path

FONTS = Path(__file__).with_name("fonts")
SAMPLE_RATE = 48000
TARGET_LUFS = -16.0
CEILING_DBTP = -1.5
QUALITY = {
    "draft": {"width": 854, "height": 480, "fps": 15, "crf": "28", "preset": "veryfast"},
    "final": {"width": 1920, "height": 1080, "fps": 30, "crf": "20", "preset": "medium"},
}


def health(_: dict) -> dict:
    import tempfile

    import av
    import manim
    import typst

    with tempfile.TemporaryDirectory(prefix="vnotes-health-") as folder:
        source = Path(folder) / "health.typ"
        source.write_text(
            '#set text(font: "Atkinson Hyperlegible Next")\nVideo $x^2$\n', encoding="utf-8"
        )
        svg = typst.compile(str(source), format="svg", font_paths=[str(FONTS)])
    encoders = {name: name in av.codecs_available for name in ("libx264", "aac")}
    return {
        "manim": manim.__version__,
        "av": av.__version__,
        "typst_svg_bytes": len(svg),
        "encoders": encoders,
    }


def measure(request: dict) -> dict:
    import av

    results = {}
    for name in request["files"]:
        samples, rate = 0, None
        with av.open(name) as container:
            stream = container.streams.audio[0]
            for frame in container.decode(stream):
                samples += frame.samples
                rate = frame.sample_rate
        results[name] = round(samples / rate, 4) if rate else 0.0
    return {"durations": results}


def _scene_error(error: BaseException) -> str:
    frames = [
        f"line {frame.lineno}: {frame.line}"
        for frame in traceback.extract_tb(error.__traceback__)
        if frame.filename.endswith("chapters.py")
    ]
    message = f"{type(error).__name__}: {error}"
    return message + ("\n" + "\n".join(frames[-3:]) if frames else "")


def render(request: dict) -> dict:
    run = Path(request["run"])
    chapter = request["chapter"]
    quality = QUALITY[request["quality"]]
    sys.path.insert(0, str(Path(__file__).parent))
    import vnotes
    from manim import config, tempconfig

    context = vnotes.configure(run, FONTS)
    media = Path(request["media"])
    options = {
        "media_dir": str(media),
        "video_dir": "{media_dir}/v",
        "partial_movie_dir": "{media_dir}/p/{scene_name}",
        "images_dir": "{media_dir}/i",
        "text_dir": "{media_dir}/t",
        "tex_dir": "{media_dir}/x",
        "log_dir": "{media_dir}/l",
        "pixel_width": quality["width"],
        "pixel_height": quality["height"],
        "frame_rate": quality["fps"],
        "format": "mp4",
        "video_codec": "libx264",
        "pixel_format": "yuv420p",
        "video_encoder_options": {
            "crf": quality["crf"],
            "preset": quality["preset"],
            "profile": "high",
            "bf": "0",
            "x264-params": "sps-id=0:pps-id=0",
        },
        "verbosity": "ERROR",
        "progress_bar": "none",
        # Manim's per-animation cache advances the clock by duration, not frames;
        # the chapter cache already reuses unchanged chapters.
        "disable_caching": True,
        "write_to_movie": None,
    }
    options = {key: value for key, value in options.items() if value is not None}
    try:
        with tempconfig(options):
            spec = importlib.util.spec_from_file_location("chapters", run / "chapters.py")
            if spec is None or spec.loader is None:
                raise vnotes.VideoNotesError("chapters.py could not be loaded.")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            scene_class = getattr(module, chapter.upper(), None)
            if scene_class is None or not issubclass(scene_class, vnotes.NotesScene):
                raise vnotes.VideoNotesError(
                    f"chapters.py needs class {chapter.upper()}(NotesScene)."
                )
            scene = scene_class()
            scene.render()
            produced = Path(scene.renderer.file_writer.final_file_path)
            frames = round(scene.time * config.frame_rate)
    except Exception as error:  # noqa: BLE001 - report every scene failure to the author
        return {"chapter": chapter, "ok": False, "error": _scene_error(error)}
    import av

    with av.open(str(produced)) as container:
        written = container.streams.video[0].frames
    if written and written != frames:
        return {
            "chapter": chapter,
            "ok": False,
            "error": f"frame accounting mismatch: file has {written}, scene clock {frames}",
        }
    target = run / "chapters" / f"{chapter}.mp4"
    target.parent.mkdir(exist_ok=True)
    try:
        os.replace(produced, target)
    except OSError:
        target.unlink(missing_ok=True)
        shutil.move(str(produced), str(target))
    return {
        "chapter": chapter,
        "ok": True,
        "frames": frames,
        "duration": round(frames / quality["fps"], 4),
        "layout": context.issues,
        "trace": context.trace,
        "screen_reads": sorted(scene.screen_reads) if scene.screen_reads is not None else None,
    }


def _k_weighted(samples):
    import numpy as np
    from scipy.signal import lfilter

    # ITU-R BS.1770-4 K-weighting coefficients for 48 kHz.
    shelf_b = [1.53512485958697, -2.69169618940638, 1.19839281085285]
    shelf_a = [1.0, -1.69065929318241, 0.73248077421585]
    high_b = [1.0, -2.0, 1.0]
    high_a = [1.0, -1.99004745483398, 0.99007225036621]
    return lfilter(high_b, high_a, lfilter(shelf_b, shelf_a, np.asarray(samples, dtype=float)))


def loudness(samples) -> float | None:
    """Integrated loudness (LUFS) with BS.1770 400 ms blocks and two-stage gating."""
    import numpy as np

    weighted = np.asarray(_k_weighted(samples), dtype=float)
    block, step = int(0.4 * SAMPLE_RATE), int(0.1 * SAMPLE_RATE)
    if len(weighted) < block:
        return None
    sq = weighted * weighted
    rows = len(sq) // step
    sub = sq[: rows * step].reshape(rows, step).sum(axis=1)
    powers = (sub[:-3] + sub[1:-2] + sub[2:-1] + sub[3:]) / block
    with np.errstate(divide="ignore"):
        levels = -0.691 + 10 * np.log10(powers)
    gated = powers[levels > -70]
    if not len(gated):
        return None
    relative = -0.691 + 10 * np.log10(np.mean(gated)) - 10
    final = powers[(levels > -70) & (levels > relative)]
    return float(-0.691 + 10 * np.log10(np.mean(final))) if len(final) else None


def true_peak(samples) -> float:
    import numpy as np
    from scipy.signal import resample_poly

    data = np.asarray(samples, dtype=float)
    total = len(data)
    if not total:
        return -120.0
    chunk, pad = 480_000, 64
    if total <= chunk:
        peak = float(np.max(np.abs(resample_poly(data, 4, 1))))
    else:
        peak = 0.0
        for start in range(0, total, chunk):
            end = min(total, start + chunk)
            lo = max(0, start - pad)
            hi = min(total, end + pad)
            upsampled = resample_poly(data[lo:hi], 4, 1)
            valid = upsampled[(start - lo) * 4 : (end - lo) * 4]
            chunk_peak = float(np.max(np.abs(valid)))
            if chunk_peak > peak:
                peak = chunk_peak
    return -120.0 if peak <= 0 else 20 * float(np.log10(peak))


def _limit(samples, ceiling_db: float):
    import numpy as np
    from scipy.ndimage import minimum_filter1d, uniform_filter1d

    ceiling = 10 ** (ceiling_db / 20)
    window = int(0.005 * SAMPLE_RATE)
    gain = np.minimum(1.0, ceiling / np.maximum(np.abs(samples), 1e-9))
    # A minimum over +-window, averaged over a shorter window, never exceeds the needed gain.
    held = minimum_filter1d(gain, size=2 * window + 1, mode="nearest")
    return samples * uniform_filter1d(held, size=window + 1, mode="nearest")


def _narration(plan: list[dict], total: float):
    import av
    import numpy as np

    buffer = np.zeros(int(round(total * SAMPLE_RATE)) + SAMPLE_RATE, dtype=np.float64)
    for item in plan:
        resampler = av.AudioResampler(format="dbl", layout="mono", rate=SAMPLE_RATE)
        pieces = []
        with av.open(item["file"]) as container:
            for frame in container.decode(container.streams.audio[0]):
                for converted in resampler.resample(frame):
                    pieces.append(converted.to_ndarray().reshape(-1))
            for converted in resampler.resample(None):
                pieces.append(converted.to_ndarray().reshape(-1))
        audio = np.concatenate(pieces) if pieces else np.zeros(0)
        start = int(round(item["start"] * SAMPLE_RATE))
        limit = int(round(item["end"] * SAMPLE_RATE))
        audio = audio[: max(0, limit - start)]
        buffer[start : start + len(audio)] += audio
    buffer = buffer[: int(round(total * SAMPLE_RATE))]
    measured = loudness(buffer)
    if measured is None:
        raise ValueError("Narration is silent or too short to measure.")
    buffer = buffer * 10 ** ((TARGET_LUFS - measured) / 20)
    # Reserve 2 dB for reconstruction peaks observed on transient-rich speech.
    buffer = _limit(buffer, CEILING_DBTP - 2.0)
    return np.clip(buffer, -1.0, 1.0)


def _can_stream_copy(chapters: list[dict], quality: dict) -> tuple[bool, Fraction | None]:
    import av

    if not chapters:
        return False, None
    expected_w, expected_h = int(quality["width"]), int(quality["height"])
    expected_fps = int(quality["fps"])
    expected_rate = Fraction(expected_fps, 1)
    common_extradata: bytes | None = None
    out_time_base: Fraction | None = None
    for item in chapters:
        expected_frames = int(item["frames"])
        if expected_frames <= 0:
            return False, None
        with av.open(item["file"], "r") as chapter:
            if not chapter.streams.video:
                return False, None
            stream = chapter.streams.video[0]
            codec = stream.codec_context
            extradata = codec.extradata
            stream_tb = None if stream.time_base is None else Fraction(stream.time_base)
            if (
                codec.name != "h264"
                or codec.pix_fmt != "yuv420p"
                or codec.width != expected_w
                or codec.height != expected_h
                or stream.average_rate != expected_rate
                or stream_tb is None
                or not extradata
                or codec.has_b_frames
                or stream.frames != expected_frames
            ):
                return False, None
            extra_bytes = bytes(extradata)
            if common_extradata is None:
                common_extradata = extra_bytes
                out_time_base = stream_tb
            elif extra_bytes != common_extradata:
                return False, None
    return True, out_time_base


def _extract_poster(chapters: list[dict], poster_frame: int, fps: int, poster_path: str) -> bool:
    import av

    offset = 0
    for item in chapters:
        count = int(item["frames"])
        if offset <= poster_frame < offset + count:
            local_target = poster_frame - offset
            with av.open(item["file"], "r") as chapter:
                stream = chapter.streams.video[0]
                base_pts = stream.start_time or 0
                stream_tb = None if stream.time_base is None else Fraction(stream.time_base)
                if local_target > 0 and stream_tb is not None:
                    target_pts = base_pts + int(Fraction(local_target, fps) / stream_tb)
                    chapter.seek(max(0, target_pts), stream=stream, backward=True)
                    first_checked = False
                    for frame in chapter.decode(stream):
                        if frame.pts is None:
                            continue
                        index = round((frame.pts - base_pts) * stream_tb * fps)
                        if not first_checked and index > local_target:
                            break
                        first_checked = True
                        if index >= local_target:
                            frame.to_image().save(poster_path, "JPEG", quality=88)
                            return True
                    chapter.seek(0, stream=stream, backward=True)
                for index, frame in enumerate(chapter.decode(stream)):
                    if index == local_target:
                        frame.to_image().save(poster_path, "JPEG", quality=88)
                        return True
            return False
        offset += count
    return False


def _assemble_stream_copy(
    chapters: list[dict],
    audio_f32: object | None,
    fps: int,
    temporary: Path,
    out_tb: Fraction,
) -> int | None:
    import av
    import numpy as np

    audio_samples = None if audio_f32 is None else np.asarray(audio_f32, dtype=np.float32)
    audio_frame_cls = av.AudioFrame
    try:
        with av.open(str(temporary), "w", options={"movflags": "+faststart"}) as container:
            with av.open(chapters[0]["file"], "r") as first_chapter:
                video = container.add_stream_from_template(first_chapter.streams.video[0])
                video.time_base = out_tb
            sound = None
            if audio_samples is not None:
                sound = container.add_stream("aac", rate=SAMPLE_RATE)
                sound.layout = "mono"
                sound.bit_rate = 128000
                # Both noise tools produced decoded overshoots on synthetic speech.
                sound.options = {"aac_pns": "0", "aac_tns": "0"}
            written, sample_cursor = 0, 0
            last_dts: int | None = None
            last_pts: int | None = None
            default_duration = round(Fraction(1, fps) / out_tb)
            for item in chapters:
                expected = int(item["frames"])
                chapter_offset = round(Fraction(written, fps) / out_tb)
                with av.open(item["file"], "r") as chapter:
                    stream = chapter.streams.video[0]
                    in_tb = None if stream.time_base is None else Fraction(stream.time_base)
                    if in_tb is None:
                        return None
                    same_tb = in_tb == out_tb
                    count = 0
                    first_dts: int | None = None
                    for packet in chapter.demux(stream):
                        if packet.dts is None:
                            continue
                        if packet.pts is None or (count == 0 and not packet.is_keyframe):
                            return None
                        if first_dts is None:
                            first_dts = packet.dts
                        rel_dts = packet.dts - first_dts
                        rel_pts = packet.pts - first_dts
                        if same_tb:
                            new_dts = chapter_offset + rel_dts
                            new_pts = chapter_offset + rel_pts
                            new_duration = (
                                packet.duration
                                if packet.duration and packet.duration > 0
                                else default_duration
                            )
                        else:
                            new_dts = chapter_offset + round(Fraction(rel_dts) * in_tb / out_tb)
                            new_pts = chapter_offset + round(Fraction(rel_pts) * in_tb / out_tb)
                            new_duration = (
                                round(Fraction(packet.duration) * in_tb / out_tb)
                                if packet.duration and packet.duration > 0
                                else default_duration
                            )
                        if new_pts < new_dts:
                            return None
                        if last_dts is not None and new_dts <= last_dts:
                            return None
                        if last_pts is not None and new_pts <= last_pts:
                            return None
                        last_dts, last_pts = new_dts, new_pts
                        packet.dts = new_dts
                        packet.pts = new_pts
                        packet.duration = new_duration
                        packet.time_base = out_tb
                        packet.stream = video
                        container.mux(packet)
                        written += 1
                        count += 1
                        if sound is not None and audio_samples is not None:
                            until = min(len(audio_samples), int(round(written / fps * SAMPLE_RATE)))
                            while sample_cursor + 1024 <= until:
                                block = audio_samples[sample_cursor : sample_cursor + 1024]
                                sample_cursor = _encode_audio(
                                    container,
                                    sound,
                                    block,
                                    sample_cursor,
                                    audio_frame_cls=audio_frame_cls,
                                )
                    if count != expected:
                        return None
            if sound is not None and audio_samples is not None:
                while sample_cursor < len(audio_samples):
                    block = audio_samples[sample_cursor : sample_cursor + 1024]
                    if len(block) < 1024:
                        block = np.pad(block, (0, 1024 - len(block)))
                    sample_cursor = _encode_audio(
                        container,
                        sound,
                        block,
                        sample_cursor,
                        audio_frame_cls=audio_frame_cls,
                    )
                for packet in sound.encode():
                    container.mux(packet)
    except Exception:  # noqa: BLE001 - fall back to transcode if remux fails
        temporary.unlink(missing_ok=True)
        return None
    return written


def _assemble_transcode(
    chapters: list[dict],
    audio_f32: object | None,
    quality: dict,
    temporary: Path,
    poster_frame: int,
    poster_path: str,
) -> tuple[int, bool]:
    import av
    import numpy as np

    audio_samples = None if audio_f32 is None else np.asarray(audio_f32, dtype=np.float32)
    fps = int(quality["fps"])
    width, height = int(quality["width"]), int(quality["height"])
    audio_frame_cls = av.AudioFrame
    poster_written = False
    try:
        with av.open(str(temporary), "w", options={"movflags": "+faststart"}) as container:
            video = container.add_stream("libx264", rate=fps)
            video.width, video.height, video.pix_fmt = width, height, "yuv420p"
            video.options = {"crf": quality["crf"], "preset": quality["preset"], "profile": "high"}
            video.codec_context.time_base = Fraction(1, fps)
            sound = None
            if audio_samples is not None:
                sound = container.add_stream("aac", rate=SAMPLE_RATE)
                sound.layout = "mono"
                sound.bit_rate = 128000
                # Both noise tools produced decoded overshoots on synthetic speech.
                sound.options = {"aac_pns": "0", "aac_tns": "0"}
            written, sample_cursor = 0, 0
            for item in chapters:
                with av.open(item["file"], "r") as chapter:
                    stream = chapter.streams.video[0]
                    count = 0
                    for frame in chapter.decode(stream):
                        if count >= int(item["frames"]):
                            break
                        if written == poster_frame:
                            frame.to_image().save(poster_path, "JPEG", quality=88)
                            poster_written = True
                        if (
                            frame.width != width
                            or frame.height != height
                            or frame.format.name != "yuv420p"
                        ):
                            image = frame.reformat(width=width, height=height, format="yuv420p")
                        else:
                            image = frame
                        image.pts = written
                        image.time_base = Fraction(1, fps)
                        for packet in video.encode(image):
                            container.mux(packet)
                        written += 1
                        count += 1
                        if sound is not None and audio_samples is not None:
                            until = min(len(audio_samples), int(round(written / fps * SAMPLE_RATE)))
                            while sample_cursor + 1024 <= until:
                                block = audio_samples[sample_cursor : sample_cursor + 1024]
                                sample_cursor = _encode_audio(
                                    container,
                                    sound,
                                    block,
                                    sample_cursor,
                                    audio_frame_cls=audio_frame_cls,
                                )
                    if count < int(item["frames"]):
                        raise ValueError(f"{item['file']} has {count} of {item['frames']} frames.")
            for packet in video.encode():
                container.mux(packet)
            if sound is not None and audio_samples is not None:
                while sample_cursor < len(audio_samples):
                    block = audio_samples[sample_cursor : sample_cursor + 1024]
                    if len(block) < 1024:
                        block = np.pad(block, (0, 1024 - len(block)))
                    sample_cursor = _encode_audio(
                        container,
                        sound,
                        block,
                        sample_cursor,
                        audio_frame_cls=audio_frame_cls,
                    )
                for packet in sound.encode():
                    container.mux(packet)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return written, poster_written


def assemble(request: dict) -> dict:
    import numpy as np
    from PIL import Image

    quality = QUALITY[request["quality"]]
    fps = int(quality["fps"])
    width, height = int(quality["width"]), int(quality["height"])
    output = Path(request["output"])
    chapters = request["chapters"]
    frames_total = sum(int(item["frames"]) for item in chapters)
    total = frames_total / fps
    audio = _narration(request["audio"], total) if request["audio"] else None
    audio_f32 = None if audio is None else audio.astype(np.float32, copy=False)
    temporary = output.with_suffix(".partial.mp4")
    poster_frame = int(round(request["poster_at"] * fps))
    written: int | None = None
    poster_written = False
    compatible, out_tb = _can_stream_copy(chapters, quality)
    if compatible and out_tb is not None:
        written = _assemble_stream_copy(chapters, audio_f32, fps, temporary, out_tb)
        if written is not None:
            poster_written = _extract_poster(chapters, poster_frame, fps, request["poster"])
        else:
            temporary.unlink(missing_ok=True)
    if written is None:
        written, poster_written = _assemble_transcode(
            chapters, audio_f32, quality, temporary, poster_frame, request["poster"]
        )
    if not poster_written:
        Image.new("RGB", (width, height)).save(request["poster"], "JPEG")
    temporary.replace(output)
    return {"probe": probe({"file": str(output)})["probe"], "frames": written}


def _encode_audio(container, stream, block, cursor: int, *, audio_frame_cls=None) -> int:
    if audio_frame_cls is None:
        import av

        audio_frame_cls = av.AudioFrame
    frame = audio_frame_cls.from_ndarray(
        block.astype("float32", copy=False).reshape(1, -1), format="flt", layout="mono"
    )
    frame.sample_rate = SAMPLE_RATE
    frame.pts = cursor
    frame.time_base = Fraction(1, SAMPLE_RATE)
    for packet in stream.encode(frame):
        container.mux(packet)
    return cursor + len(block)


def track(request: dict) -> dict:
    """An audio-only M4A: narration chunks mixed to the loudness target, with chapters and tags."""
    import av
    import numpy as np

    audio = _narration(request["audio"], float(request["total"]))
    audio_f32 = audio.astype(np.float32, copy=False)
    output = Path(request["output"])
    temporary = output.with_suffix(".partial.m4a")
    audio_frame_cls = av.AudioFrame
    try:
        with av.open(str(temporary), "w", format="ipod", options={"movflags": "+faststart"}) as box:
            for name, value in request.get("tags", {}).items():
                box.metadata[name] = str(value)
            sound = box.add_stream("aac", rate=SAMPLE_RATE)
            sound.layout = "mono"
            sound.bit_rate = 128000
            sound.options = {"aac_pns": "0", "aac_tns": "0"}
            box.set_chapters(
                [
                    {
                        "id": index,
                        "start": int(round(item["start"] * SAMPLE_RATE)),
                        "end": int(round(item["end"] * SAMPLE_RATE)),
                        "time_base": Fraction(1, SAMPLE_RATE),
                        "metadata": {"title": item["title"]},
                    }
                    for index, item in enumerate(request["chapters"], 1)
                ]
            )
            cursor = 0
            while cursor < len(audio_f32):
                block = audio_f32[cursor : cursor + 1024]
                if len(block) < 1024:
                    block = np.pad(block, (0, 1024 - len(block)))
                cursor = _encode_audio(box, sound, block, cursor, audio_frame_cls=audio_frame_cls)
            for packet in sound.encode():
                box.mux(packet)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    temporary.replace(output)
    return {"probe": audio_probe(output)}


def pcm16k(request: dict) -> dict:
    """Mono 16 kHz WAV windows of a track's audio for speech recognition."""
    import wave

    import av
    import numpy as np

    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    pieces = []
    with av.open(request["file"]) as container:
        for frame in container.decode(container.streams.audio[0]):
            for converted in resampler.resample(frame):
                pieces.append(converted.to_ndarray().reshape(-1))
        for converted in resampler.resample(None):
            pieces.append(converted.to_ndarray().reshape(-1))
    samples = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.int16)
    begin = int(request.get("start", 0) * 16000)
    finish = int(request["end"] * 16000) if request.get("end") is not None else len(samples)
    samples = samples[begin:finish]
    window, step = int(request["window"] * 16000), int(request["step"] * 16000)
    folder = Path(request["output"])
    folder.mkdir(parents=True, exist_ok=True)
    windows = []
    for index, start in enumerate(range(0, max(1, len(samples)), step)):
        path = folder / f"window-{index:03d}.wav"
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(16000)
            stream.writeframes(samples[start : start + window].astype("<i2").tobytes())
        windows.append({"file": str(path), "offset": start / 16000})
        if start + window >= len(samples):
            break
    return {"windows": windows, "duration": round(len(samples) / 16000, 4)}


def audio_probe(path: Path) -> dict:
    import av
    import numpy as np

    with av.open(str(path)) as container:
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="dbl", layout="mono", rate=SAMPLE_RATE)
        pieces = []
        for frame in container.decode(stream):
            for converted in resampler.resample(frame):
                pieces.append(converted.to_ndarray().reshape(-1))
        samples = np.concatenate(pieces) if pieces else np.zeros(0)
        marks = [
            {
                "title": item["metadata"].get("title", ""),
                "start": round(float(item["start"] * item["time_base"]), 4),
                "end": round(float(item["end"] * item["time_base"]), 4),
            }
            for item in container.chapters()
        ]
        return {
            "container": container.format.name,
            "audio_codec": stream.codec_context.name,
            "sample_rate": stream.codec_context.sample_rate,
            "channels": stream.codec_context.channels,
            "decoded_samples": int(len(samples)),
            "audio_duration": round(len(samples) / SAMPLE_RATE, 4),
            "loudness_lufs": None if (lufs := loudness(samples)) is None else round(lufs, 2),
            "true_peak_dbtp": round(true_peak(samples), 2),
            "chapters": marks,
            "tags": dict(container.metadata),
        }


def probe(request: dict) -> dict:
    import av
    import numpy as np

    path = request["file"]
    with av.open(path, "r") as container:
        video = container.streams.video[0]
        pix_fmt = video.codec_context.pix_fmt
        frames = video.frames
        moved = False
        if pix_fmt is None:
            for frame in container.decode(video):
                pix_fmt = video.codec_context.pix_fmt or frame.format.name
                break
            moved = True
        if frames == 0:
            if moved:
                container.seek(0)
            frames = sum(1 for packet in container.demux(video) if packet.dts is not None)
            moved = True
        fps = float(video.average_rate) if video.average_rate else 0.0
        result = {
            "container": container.format.name,
            "video_codec": video.codec_context.name,
            "profile": video.codec_context.profile,
            "pix_fmt": pix_fmt,
            "width": video.codec_context.width,
            "height": video.codec_context.height,
            "fps": round(fps, 4),
            "video_duration": round(frames / fps, 4) if fps else 0.0,
        }
        if container.streams.audio:
            if moved:
                container.seek(0)
            stream = container.streams.audio[0]
            resampler = av.AudioResampler(format="dbl", layout="mono", rate=SAMPLE_RATE)
            pieces = []
            for frame in container.decode(stream):
                for converted in resampler.resample(frame):
                    pieces.append(converted.to_ndarray().reshape(-1))
            samples = np.concatenate(pieces) if pieces else np.zeros(0)
            result.update(
                audio_codec=stream.codec_context.name,
                sample_rate=stream.codec_context.sample_rate,
                channels=stream.codec_context.channels,
                audio_duration=round(len(samples) / SAMPLE_RATE, 4),
                loudness_lufs=None if (lufs := loudness(samples)) is None else round(lufs, 2),
                true_peak_dbtp=round(true_peak(samples), 2),
            )
    return {"probe": result}


def _compose_sheet(thumbs: list, labels: list[str], output: str) -> dict:
    from PIL import Image, ImageDraw

    if not thumbs:
        return {"sheet": None}
    width, height = thumbs[0].width, thumbs[0].height
    columns = min(4, len(thumbs))
    rows = (len(thumbs) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * width, rows * (height + 28)), "#000000")
    draw = ImageDraw.Draw(sheet)
    for index, image in enumerate(thumbs):
        x, y = (index % columns) * width, (index // columns) * (height + 28)
        sheet.paste(image, (x, y + 28))
        draw.text((x + 8, y + 6), labels[index], fill="#FFFFFF")
    sheet.save(output, "PNG")
    return {"sheet": output, "count": len(thumbs)}


def _extract_sheets(file_path: str, specs: list[dict]) -> list[dict]:
    from concurrent.futures import Future, ThreadPoolExecutor

    import av

    if not specs:
        return []
    unique_times = sorted({float(moment) for spec in specs for moment in spec["times"]})
    if not unique_times:
        return [{"sheet": None} for _ in specs]
    width = 480
    captured: dict[float, Future] = {}
    last = None
    with av.open(file_path, "r") as container, ThreadPoolExecutor(max_workers=1) as pool:
        stream = container.streams.video[0]
        # Decode successive frames while the selected frame is resized.
        # Bound both decoder threads and outstanding full-resolution images.
        stream.thread_count = 3
        stream.thread_type = "FRAME"
        # Start at the keyframe before the earliest sample instead of decoding the track
        # from its start for every sheet; the frames shown are the same.
        container.seek(
            max(0, int(unique_times[0] / stream.time_base)), stream=stream, backward=True
        )
        position = 0
        previous = None
        cached_frame = None
        cached_thumb = None

        def resize(source_frame):
            image = source_frame.to_image()
            height = int(image.height * width / image.width)
            return image.resize((width, height))

        def thumb(source_frame):
            nonlocal cached_frame, cached_thumb
            if source_frame is not cached_frame:
                if cached_thumb is not None:
                    cached_thumb.result()
                cached_frame = source_frame
                cached_thumb = pool.submit(resize, source_frame)
            return cached_thumb

        for frame in container.decode(stream):
            if frame.pts is None:
                continue
            moment = float(frame.pts * stream.time_base)
            while position < len(unique_times) and moment > unique_times[position] + 1e-6:
                # Converting every decoded frame to RGB cost most of a sheet's time; only
                # the shown frames are converted and immediately resized to bound RAM.
                captured[unique_times[position]] = thumb(frame if previous is None else previous)
                position += 1
            if position >= len(unique_times):
                break
            previous = frame
        if position < len(unique_times) and previous is not None:
            last = thumb(previous)
    results = []
    for spec in specs:
        thumbs = []
        for target in spec["times"]:
            image = captured.get(float(target), last)
            if image is not None:
                thumbs.append(image.result())
        results.append(_compose_sheet(thumbs, spec["labels"], spec["output"]))
    return results


def frames(request: dict) -> dict:
    return _extract_sheets(
        request["file"],
        [
            {
                "times": request["times"],
                "labels": request["labels"],
                "output": request["output"],
            }
        ],
    )[0]


def frames_batch(request: dict) -> dict:
    return {"sheets": _extract_sheets(request["file"], request["sheets"])}


ACTIONS = {
    "health": health,
    "measure": measure,
    "render": render,
    "assemble": assemble,
    "track": track,
    "pcm16k": pcm16k,
    "probe": probe,
    "frames": frames,
    "frames_batch": frames_batch,
}


def main() -> None:
    request = json.loads(sys.stdin.buffer.read(4 * 1024 * 1024))
    channel = sys.stdout
    # Scene code and libraries may print; only the result may reach the parent's JSON channel.
    sys.stdout = sys.stderr
    try:
        result = {"ok": True, **ACTIONS[request["action"]](request)}
    except Exception as error:  # noqa: BLE001 - the parent reports a typed failure
        result = {"ok": False, "error": f"{type(error).__name__}: {error}"}
    finally:
        sys.stdout = channel
    channel.write(json.dumps(result))


if __name__ == "__main__":
    main()
