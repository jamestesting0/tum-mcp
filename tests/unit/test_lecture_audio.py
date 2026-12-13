import wave
from pathlib import Path

import httpx2
import pytest
from pydantic import SecretStr
from test_lecture_visuals import generated_vod as generated_vod
from test_lecture_visuals import vod

from tum_mcp.errors import CampusError
from tum_mcp.lecture_processing import audio as audio_module
from tum_mcp.lecture_processing.audio import render_audio
from tum_mcp.lecture_processing.decoding import DecoderOutput
from tum_mcp.lecture_processing.intervals import Interval
from tum_mcp.lecture_processing.media import MediaCache, acquire
from tum_mcp.lecture_processing.media_budget import TransferBudget
from tum_mcp.lecture_processing.media_http import MediaHTTP
from tum_mcp.lecture_processing.media_models import MediaGrant
from tum_mcp.lecture_processing.playlists import load_manifest
from tum_mcp.lecture_processing.validity import RecordingTiming, evaluate


def render(source: Path, tmp_path: Path, span: Interval) -> Path:
    def respond(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=(source / request.url.path.lstrip("/")).read_bytes())

    grant = MediaGrant(playlist=SecretStr("https://media.example/main.m3u8"))
    with MediaHTTP(
        grant,
        TransferBudget(),
        transport=httpx2.MockTransport(respond),
    ) as client:
        manifest = load_manifest(client)
        validity = evaluate(RecordingTiming(duration_s=manifest.duration_s))
        acquired = acquire(manifest, MediaCache(tmp_path / "cache", client), validity)
        return render_audio(acquired, span, tmp_path / "working")


def test_pcm_matches_off_grid_original_time_across_segments(
    generated_vod: Path, tmp_path: Path
) -> None:
    output = render(generated_vod, tmp_path, Interval(start_s=2.33, end_s=4.77))
    with wave.open(str(output)) as audio:
        assert audio.getnframes() == round(2.44 * 16000)
        assert audio.getframerate() == 16000


@pytest.mark.parametrize("segments", ["mpegts", "fmp4"])
@pytest.mark.parametrize("rate", [44100, 48000])
def test_lecture_sample_rates_resample_to_the_exact_off_grid_length(
    tmp_path: Path, segments: str, rate: int
) -> None:
    # Lecture AAC at 44.1 or 48 kHz whose packet timestamps drift slightly ahead of their
    # samples (TUM-Live: about 0.25 ms per 30 s) leaves a timestamp-trimmed window a few
    # samples short. That jitter must be padded, not reported as uncovered audio.
    source = vod(tmp_path, segments, rate, jitter=True)
    for start, end in [(0.37, 3.41), (2.0731, 5.1093)]:
        output = render(source, tmp_path / f"{start}", Interval(start_s=start, end_s=end))
        with wave.open(str(output)) as audio:
            assert audio.getnframes() == round(end * 16000) - round(start * 16000)


def test_full_recognition_window_preserves_small_accumulated_clock_jitter(tmp_path: Path) -> None:
    # A real ten-minute window had 193 missing samples from sub-millisecond packet
    # gaps, although no audio packet was missing. A short sample did not expose it.
    source = vod(tmp_path, "mpegts", 48000, jitter=True, duration=600, jitter_every=48)
    output = render(source, tmp_path / "decoded", Interval(start_s=0.37, end_s=599.37))
    with wave.open(str(output)) as audio:
        assert audio.getnframes() == 599 * 16000


def test_missing_aac_frame_is_not_padded_as_timestamp_jitter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = vod(tmp_path, "mpegts", 48000)
    decode = audio_module.run_decoder

    def missing_frame(argv: tuple[str, ...]) -> DecoderOutput:
        result = decode(argv)
        with wave.open(argv[-1], "rb") as audio:
            parameters = audio.getparams()
            payload = audio.readframes(audio.getnframes() - 342)
        with wave.open(argv[-1], "wb") as audio:
            audio.setparams(parameters)
            audio.writeframes(payload)
        return result

    monkeypatch.setattr(audio_module, "run_decoder", missing_frame)
    with pytest.raises(CampusError, match="does not cover"):
        render(source, tmp_path / "decoded", Interval(start_s=0.37, end_s=3.41))


def test_joined_input_verifies_init_once_and_cleans_up_on_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    from pydantic import SecretStr

    from tum_mcp.lecture_processing import audio_input
    from tum_mcp.lecture_processing.media import AcquiredSegment
    from tum_mcp.lecture_processing.media_models import MediaRef, Segment

    init = tmp_path / "init.mp4"
    init.write_bytes(b"INIT")
    init_sha = hashlib.sha256(b"INIT").hexdigest()
    segs = []
    for index in range(3):
        body = f"SEG{index}".encode()
        seg_path = tmp_path / f"part{index}.m4s"
        seg_path.write_bytes(body)
        segs.append(
            AcquiredSegment(
                segment=Segment(
                    sequence=index,
                    span=Interval(start_s=index * 2, end_s=(index + 1) * 2),
                    media=MediaRef(url=SecretStr(f"https://media.example/part{index}.m4s")),
                ),
                path=seg_path,
                sha256=hashlib.sha256(body).hexdigest(),
                initialization=init,
                initialization_sha256=init_sha,
                retained=(Interval(start_s=index * 2, end_s=(index + 1) * 2),),
            )
        )

    copied: list[Path] = []
    real_copy = audio_input.copy_verified

    def spy_copy(source: Path, expected: str | None, output) -> None:
        copied.append(source)
        real_copy(source, expected, output)

    monkeypatch.setattr(audio_input, "copy_verified", spy_copy)
    work = tmp_path / "work"
    work.mkdir()
    with audio_input.joined_input(tuple(segs), work) as joined:
        assert joined.format == "mov"
        assert joined.path.read_bytes() == b"INITSEG0SEG1SEG2"
    # Init verified/copied once, not 3 times.
    assert copied.count(init) == 1 and len(copied) == 4

    # Corrupt segment fails and leaves no stray temporary directories/files.
    segs[1].path.write_bytes(b"TAMPERED")
    with pytest.raises(CampusError, match="changed"):
        with audio_input.joined_input(tuple(segs), work):
            pass
    assert list(work.iterdir()) == []


def test_render_audio_error_before_channels_is_not_masked_by_wave_error(tmp_path: Path) -> None:
    work = tmp_path / "working"
    with pytest.raises(CampusError, match="incomplete"):
        render_audio((), Interval(start_s=0.0, end_s=2.0), work)
    assert not (work / "audio.wav").exists()
