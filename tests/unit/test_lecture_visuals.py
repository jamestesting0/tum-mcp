import hashlib
import io
import shutil
import subprocess
from pathlib import Path

import httpx2
import pytest
from PIL import Image, ImageDraw
from pydantic import SecretStr

from tum_mcp.course.lecture.evidence import Crop
from tum_mcp.errors import CampusError
from tum_mcp.lecture_processing.acquisition import Acquisition
from tum_mcp.lecture_processing.intervals import Interval, SilenceMarker
from tum_mcp.lecture_processing.media import MediaCache
from tum_mcp.lecture_processing.media_budget import TransferBudget
from tum_mcp.lecture_processing.media_http import MediaHTTP
from tum_mcp.lecture_processing.media_models import MediaGrant
from tum_mcp.lecture_processing.playlists import load_manifest
from tum_mcp.lecture_processing.prepare_visuals import capture_at
from tum_mcp.lecture_processing.validity import RecordingTiming, evaluate
from tum_mcp.lecture_processing.visuals import (
    NoFrameAtTime,
    app_frame,
    capture_frame,
    changed_fraction,
    raster,
    sprite_frame,
)


@pytest.mark.parametrize("columns", [14, 17])
def test_sprite_contract_reads_correct_cell_without_inventing_a_capture_time(columns: int) -> None:
    with Image.new("RGB", (columns * 160, 180), "white") as sheet:
        ImageDraw.Draw(sheet).rectangle((160, 90, 319, 179), fill="red")
        buffer = io.BytesIO()
        sheet.save(buffer, format="PNG")
    with sprite_frame(buffer.getvalue(), columns + 1) as cell:
        assert cell.size == (160, 90) and cell.getpixel((80, 45)) == (255, 0, 0)
    with pytest.raises(CampusError):
        sprite_frame(buffer.getvalue(), 100)


@pytest.mark.parametrize("payload", [b"<svg/>", b"not an image", b"\x89PNG\r\ntruncated"])
def test_malformed_or_active_raster_content_is_rejected(payload: bytes) -> None:
    with pytest.raises(CampusError):
        raster(payload)


def test_incremental_writing_is_compared_with_last_retained_board_state() -> None:
    with Image.new("RGB", (160, 90), "white") as original, original.copy() as current:
        previous = original.copy()
        try:
            for index in range(20):
                ImageDraw.Draw(current).rectangle((index * 2, 10, index * 2 + 1, 10), fill="black")
                assert changed_fraction(previous, current) < 0.0025
                previous.close()
                previous = current.copy()
            assert changed_fraction(original, current) > 0.0025
        finally:
            previous.close()


@pytest.fixture(params=("mpegts", "fmp4"))
def generated_vod(tmp_path: Path, request) -> Path:
    return vod(tmp_path, request.param)


def vod(
    tmp_path: Path,
    segments: str,
    rate: int = 16000,
    jitter: bool = False,
    duration: int = 6,
    jitter_every: int = 1,
) -> Path:
    """A synthetic HLS recording with AAC audio sampled at `rate`.

    `jitter` adds one clock tick every `jitter_every` audio packets, so timestamps
    run slightly ahead of the samples as in some lecture encoders.
    """
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("Local FFmpeg/ffprobe optional capability is absent.")
    root = tmp_path / "source"
    root.mkdir()
    argv = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
    for color in ("blue", "red", "green"):
        argv += ["-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=10:d={duration / 3}"]
    argv += [
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate={rate}:duration={duration}",
        "-filter_complex",
        "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
        "-map",
        "[v]",
        "-map",
        "3:a",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-g",
        "20",
        "-c:a",
        "aac",
        "-ar",
        str(rate),
        *(["-bsf:a", f"setts=pts=PTS+N/{jitter_every}:dts=DTS+N/{jitter_every}"] if jitter else []),
        "-f",
        "hls",
        "-hls_time",
        "2",
        "-hls_list_size",
        "0",
        "-hls_playlist_type",
        "vod",
    ]
    if segments == "fmp4":
        argv += [
            "-hls_segment_type",
            "fmp4",
            "-hls_fmp4_init_filename",
            "init.mp4",
            "-hls_segment_filename",
            str(root / "part%03d.m4s"),
        ]
    else:
        argv += ["-hls_segment_filename", str(root / "part%03d.ts")]
    argv += [str(root / "main.m3u8")]
    # Only fixed lavfi sources and owned paths are used; this generates synthetic input.
    subprocess.run(argv, check=True, capture_output=True, timeout=30)  # noqa: S603
    return root


def test_native_frame_uses_decoded_pts_not_requested_off_grid_time(
    generated_vod: Path, tmp_path: Path
) -> None:
    grant = MediaGrant(
        playlist=SecretStr("https://media.example.invalid/recording/main.m3u8?jwt=synthetic")
    )
    requests = []

    def respond(request):
        requests.append(request.url.path)
        body = (generated_vod / request.url.path.split("/")[-1]).read_bytes()
        return httpx2.Response(200, content=body)

    with MediaHTTP(grant, TransferBudget(), httpx2.MockTransport(respond)) as client:
        manifest = load_manifest(client)
        validity = evaluate(RecordingTiming(duration_s=manifest.duration_s))
        cache = MediaCache(tmp_path / "cache", client)
        acquisition = Acquisition(manifest, cache, validity)
        acquired = acquisition.span(Interval(start_s=0, end_s=manifest.duration_s))
        boundary = acquired[0].segment.span.end_s
        requested = boundary - 0.02
        with pytest.raises(NoFrameAtTime):
            capture_frame(acquired[0], requested, tmp_path / "before-boundary")
        next_frame = capture_at(acquisition, requested, tmp_path / "boundary-frames")
        assert next_frame.requested_at_s == requested
        assert boundary <= next_frame.captured_at_s <= boundary + 0.1
        with raster(next_frame.path.read_bytes()) as image:
            red, green, blue = image.getpixel((160, 90))
            assert red > 200 and green < 40 and blue < 40
        assert len(requests) == len(manifest.segments) + 1 + int(
            acquired[0].initialization is not None
        )
        cut = evaluate(
            RecordingTiming(
                duration_s=manifest.duration_s,
                silences=(SilenceMarker(start=boundary - 0.01, end=boundary),),
            )
        )
        with pytest.raises(NoFrameAtTime):
            capture_at(Acquisition(manifest, cache, cut), requested, tmp_path / "cut-frames")
    segment = next(
        item for item in acquired if item.segment.span.start_s <= 3.55 < item.segment.span.end_s
    )
    frame = capture_frame(segment, 3.55, tmp_path / "frames")
    assert frame.captured_at_s == pytest.approx(3.6, abs=0.00001)
    assert frame.captured_at_s != 3.55
    assert frame.sha256 == hashlib.sha256(frame.path.read_bytes()).hexdigest()
    derivative = app_frame(
        frame,
        tmp_path / "app-frames",
        Crop(
            x=0,
            y=0,
            width=160,
            height=180,
            original_width=320,
            original_height=180,
            original_sha256=frame.sha256,
        ),
    )
    assert derivative.captured_at_s == frame.captured_at_s
    assert derivative.original_sha256 == frame.sha256
    assert (derivative.width, derivative.height) == (160, 180)
    with raster(frame.path.read_bytes()) as image:
        red, green, blue = image.getpixel((160, 90))
        assert red > 200 and green < 40 and blue < 40
    with pytest.raises(CampusError, match="excluded"):
        capture_frame(
            segment.model_copy(update={"retained": (Interval(start_s=3.5, end_s=3.57),)}),
            3.55,
            tmp_path / "excluded-frames",
        )
    segment.path.write_bytes(segment.path.read_bytes()[:64])
    with pytest.raises(CampusError, match="changed"):
        capture_frame(segment, 3.55, tmp_path / "corrupt-frames")


def test_previews_decodes_sprite_sheet_once_and_matches_sprite_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.lecture_processing import prepare_visuals

    with Image.new("RGB", (320, 180), "white") as sheet:
        draw = ImageDraw.Draw(sheet)
        draw.rectangle((0, 0, 159, 89), fill="red")
        draw.rectangle((160, 0, 319, 89), fill="green")
        draw.rectangle((0, 90, 159, 179), fill="blue")
        draw.rectangle((160, 90, 319, 179), fill="yellow")
        buffer = io.BytesIO()
        sheet.save(buffer, format="PNG")
    payload = buffer.getvalue()
    validity = evaluate(RecordingTiming(duration_s=40))
    decodes = 0
    real_raster = prepare_visuals.raster

    def counting_raster(data: bytes):
        nonlocal decodes
        decodes += 1
        return real_raster(data)

    monkeypatch.setattr(prepare_visuals, "raster", counting_raster)
    items = prepare_visuals.previews(payload, 10, validity, tmp_path / "previews")
    assert decodes == 1 and len(items) == 4
    for item in items:
        with sprite_frame(payload, item.index) as expected:
            out = io.BytesIO()
            expected.save(out, format="PNG")
            assert item.path.read_bytes() == out.getvalue()


def test_capture_frame_single_ffmpeg_pass_and_same_segment_grouping(
    generated_vod: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.lecture_processing import prepare_visuals, visuals

    grant = MediaGrant(
        playlist=SecretStr("https://media.example.invalid/recording/main.m3u8?jwt=synthetic")
    )

    def respond(request):
        return httpx2.Response(
            200, content=(generated_vod / request.url.path.split("/")[-1]).read_bytes()
        )

    ffmpeg_calls: list[tuple[str, ...]] = []
    local_inputs = 0
    probes = 0
    real_run = visuals.run_decoder
    real_local = prepare_visuals.local_input
    real_probe = visuals.probe

    def spy_run(argv, timeout=180):
        if argv and argv[0] == "ffmpeg":
            ffmpeg_calls.append(argv)
        return real_run(argv, timeout=timeout)

    def spy_local(segment):
        nonlocal local_inputs
        local_inputs += 1
        return real_local(segment)

    def spy_probe(source):
        nonlocal probes
        probes += 1
        return real_probe(source)

    monkeypatch.setattr(visuals, "run_decoder", spy_run)
    monkeypatch.setattr(prepare_visuals, "local_input", spy_local)
    monkeypatch.setattr(visuals, "probe", spy_probe)

    with MediaHTTP(grant, TransferBudget(), httpx2.MockTransport(respond)) as client:
        manifest = load_manifest(client)
        validity = evaluate(RecordingTiming(duration_s=manifest.duration_s))
        cache = MediaCache(tmp_path / "cache", client)
        acquisition = Acquisition(manifest, cache, validity)
        # Two timestamps in the first segment -> 1 local_input, 1 probe, 1 full-verify + 1 fast.
        captured, issues = prepare_visuals.capture_frames(
            acquisition, (0.25, 0.75), tmp_path / "frames"
        )
        assert not issues and len(captured) == 2
        assert local_inputs == 1 and probes == 1
        assert len(ffmpeg_calls) == 2
        assert "-f" in ffmpeg_calls[0] and "null" in ffmpeg_calls[0]
        assert "null" not in ffmpeg_calls[1]
        # Single capture_frame invokes ffmpeg exactly once (multi-output null + png).
        ffmpeg_calls.clear()
        seg = acquisition.span(Interval(start_s=0.1, end_s=0.2))[0]
        frame = capture_frame(seg, 0.55, tmp_path / "single")
        assert len(ffmpeg_calls) == 1 and frame.captured_at_s == pytest.approx(0.6, abs=0.001)
        # Late video corruption AFTER target_pts is still caught by Output 0 (-f null -).
        import json

        raw = bytearray(seg.path.read_bytes())
        if seg.initialization is not None:
            with prepare_visuals.local_input(seg) as staged:
                probed = subprocess.run(  # noqa: S603 - fixed local ffprobe on synthetic fixture
                    [
                        str(shutil.which("ffprobe")),
                        "-v",
                        "error",
                        "-select_streams",
                        "v:0",
                        "-show_packets",
                        "-show_entries",
                        "packet=pos,size",
                        "-of",
                        "json",
                        str(staged.path),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
            last_pkt = json.loads(probed.stdout)["packets"][-1]
            start = int(last_pkt["pos"]) - seg.initialization.stat().st_size
            end = min(start + int(last_pkt["size"]), len(raw))
        else:
            start, end = (len(raw) * 3) // 4, len(raw)
        for idx in range(start, end):
            raw[idx] ^= 0xFF
        corrupt_path = tmp_path / "late-corrupt.bin"
        corrupt_bytes = bytes(raw)
        corrupt_path.write_bytes(corrupt_bytes)
        corrupt_seg = seg.model_copy(
            update={
                "path": corrupt_path,
                "sha256": hashlib.sha256(corrupt_bytes).hexdigest(),
            }
        )
        with pytest.raises(CampusError):
            capture_frame(corrupt_seg, 0.1, tmp_path / "late-corrupt-out")
