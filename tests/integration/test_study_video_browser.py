import json
import os
import re
import shutil
from collections.abc import Iterator
from functools import partial
from hashlib import sha256
from pathlib import Path
from threading import Thread

import httpx2
import pytest
from documents import content_file
from study_publish_fixture import serve_export
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app.preview import Handler, PreviewServer
from tum_mcp.course.app.publish_site import export_site

STEM = "01_reusable-components"
SERIES_STEMS = (STEM, "02_composing-components", "03_testing-components")


def _serve_dir(directory: Path) -> Iterator[str]:
    handler = partial(Handler, directory=str(directory))
    with PreviewServer(("127.0.0.1", 0), handler) as running:
        thread = Thread(target=running.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{running.server_port}"
        finally:
            running.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


def _add_series_parts(root: Path) -> Path:
    from tum_mcp.course.media.video_content import Manifest

    media = root / "videos"
    manifest_path = media / "manifest.json"
    original = json.loads(manifest_path.read_bytes())
    base = original["videos"][STEM]
    for part, stem in enumerate(SERIES_STEMS[1:], 2):
        files = {}
        for kind, file in base["files"].items():
            path = file["path"].replace(STEM, stem)
            body = (media / file["path"]).read_bytes()
            if kind == "captions":
                body = f"WEBVTT\n\n00:00:00.000 --> 00:00:20.000\nPart {part} captions\n".encode()
            elif kind == "transcript":
                body = f"Transcript for part {part}\n".encode()
            (media / path).write_bytes(body)
            files[kind] = {"path": path, "sha256": sha256(body).hexdigest(), "size": len(body)}
        original["videos"][stem] = {
            **base,
            "stem": stem,
            "part": part,
            "title": ("Composing components", "Testing components")[part - 2],
            "made_for_revision": "0" * 64 if part == 2 else base["made_for_revision"],
            "chapters": [
                {**chapter, "title": f"Part {part} chapter {index}"}
                for index, chapter in enumerate(base["chapters"], 1)
            ],
            "files": files,
            "concepts": [
                {"term": f"Part {part} idea", "meaning": "A concept for this part.", "kind": "new"}
            ],
            "voice_profile": {
                "provider": "ElevenLabs" if part == 2 else "Kokoro",
                "route": "synthetic",
                "voice": "fixture",
                "language": "en",
            },
        }
    manifest_path.write_text(Manifest.model_validate(original).model_dump_json(), encoding="utf-8")
    return root


@pytest.fixture
def demo(tmp_path: Path, built_demo_videos: Path) -> Path:
    return Path(shutil.copytree(built_demo_videos, tmp_path / "demo course"))


@pytest.fixture
def series(demo: Path) -> Path:
    return _add_series_parts(demo)


@pytest.fixture(scope="module")
def demo_server(built_demo_videos: Path) -> Iterator[str]:
    yield from _serve_dir(built_demo_videos / "app")


@pytest.fixture(scope="module")
def readonly_series(tmp_path_factory: pytest.TempPathFactory, built_demo_videos: Path) -> Path:
    root = Path(
        shutil.copytree(built_demo_videos, tmp_path_factory.mktemp("video-series") / "demo course")
    )
    return _add_series_parts(root)


@pytest.fixture(scope="module")
def readonly_series_server(readonly_series: Path) -> Iterator[str]:
    yield from _serve_dir(readonly_series / "app")


@pytest.fixture
def server(demo: Path) -> Iterator[str]:
    yield from _serve_dir(demo / "app")


def test_preview_serves_videos_with_ranges_and_keeps_records_private(
    built_demo_videos: Path, demo_server: str
) -> None:
    track = built_demo_videos / f"videos/tracks/{STEM}.mp4"
    size = track.stat().st_size
    with httpx2.Client(trust_env=False, timeout=5) as client:
        index = client.get(demo_server + "/videos/index.json").json()["videos"]
        assert index["components"]["track"] == f"videos/tracks/{STEM}.mp4"
        assert not index["components"]["narrated"]
        url = f"{demo_server}/videos/tracks/{STEM}.mp4"
        whole = client.get(url)
        assert whole.status_code == 200 and whole.content == track.read_bytes()
        assert whole.headers["accept-ranges"] == "bytes"
        assert "media-src 'self'" in whole.headers["content-security-policy"]
        cases = {
            "bytes=0-9": (206, f"bytes 0-9/{size}", 10),
            "bytes=-4": (206, f"bytes {size - 4}-{size - 1}/{size}", 4),
            f"bytes={size - 2}-": (206, f"bytes {size - 2}-{size - 1}/{size}", 2),
            f"bytes=0-{size * 2}": (206, f"bytes 0-{size - 1}/{size}", size),
            f"bytes={size}-": (416, f"bytes */{size}", 0),
            "bytes=9-2": (200, None, size),
            "bytes=0-1,4-5": (200, None, size),
        }
        for header, (status, content_range, length) in cases.items():
            response = client.get(url, headers={"Range": header})
            assert response.status_code == status, header
            assert response.headers.get("content-range") == content_range, header
            assert len(response.content) == length, header
        head = client.head(url, headers={"Range": "bytes=0-9"})
        assert head.status_code == 206 and head.content == b""
        caption = client.get(f"{demo_server}/videos/captions/{STEM}.vtt")
        assert caption.headers["content-type"] == "text/vtt; charset=utf-8"
        for path in (
            "/videos/manifest.json",
            "/videos/.build/video.lock",
            "/videos/storyboards/x.json",
            f"/videos/tracks/{STEM.upper()}.mp4",
            "/videos/tracks/%2e%2e/manifest.json",
            "/videos/tracks/a/b.mp4",
            "/videos/scenes/x.py",
        ):
            assert client.get(demo_server + path).status_code == 404, path


def test_index_omits_missing_or_changed_files_and_survives_bad_manifests(
    demo: Path, server: str
) -> None:
    with httpx2.Client(trust_env=False, timeout=5) as client:
        poster = demo / f"videos/posters/{STEM}.jpg"
        poster.write_bytes(poster.read_bytes() + b"x")
        assert client.get(server + "/videos/index.json").json() == {
            "videos": {},
            "exercises": {},
            "patterns": {},
        }
        (demo / "videos/manifest.json").write_text("{not json", encoding="utf-8")
        response = client.get(server + "/videos/index.json")
        assert response.status_code == 200 and response.json() == {
            "videos": {},
            "exercises": {},
            "patterns": {},
        }
        (demo / "videos/manifest.json").unlink()
        assert client.get(server + "/videos/index.json").json() == {
            "videos": {},
            "exercises": {},
            "patterns": {},
        }


def test_export_carries_installed_videos_and_nothing_behind_them(demo: Path) -> None:
    site = export_site(demo)
    media = {name for name in site if name.startswith("videos/")}
    assert media == {
        "videos/index.json",
        f"videos/tracks/{STEM}.mp4",
        f"videos/captions/{STEM}.vtt",
        f"videos/posters/{STEM}.jpg",
        f"videos/narration/{STEM}.txt",
    }
    assert site[f"videos/tracks/{STEM}.mp4"] == (demo / f"videos/tracks/{STEM}.mp4").read_bytes()
    index = json.loads(site["videos/index.json"])
    assert index["videos"]["components"]["track"] == f"videos/tracks/{STEM}.mp4"
    assert "provider" not in index["videos"]["components"]
    # A track changed outside its receipt is no longer installed, so it stays local.
    poster = demo / f"videos/posters/{STEM}.jpg"
    poster.write_bytes(poster.read_bytes() + b"x")
    exported = export_site(demo)
    assert [name for name in exported if name.startswith("videos/")] == ["videos/index.json"]
    assert json.loads(exported["videos/index.json"])["videos"] == {}


@pytest.mark.parametrize("missing", [False, True])
def test_export_carries_every_playable_series_part(series: Path, missing: bool) -> None:
    if missing:
        (series / f"videos/posters/{SERIES_STEMS[1]}.jpg").unlink()
    site = export_site(series)
    entry = json.loads(site["videos/index.json"])["videos"]["components"]
    expected = [(1, SERIES_STEMS[0]), (3, SERIES_STEMS[2])]
    if not missing:
        expected.insert(1, (2, SERIES_STEMS[1]))
    assert [part["part"] for part in entry["series"]] == [part for part, _ in expected]
    assert "provider" not in entry
    assert {key: value for key, value in entry.items() if key != "series"} == entry["series"][0]
    expected_paths = {"videos/index.json"}
    for part, (ordinal, stem) in zip(entry["series"], expected, strict=True):
        assert "provider" not in part
        if ordinal == 2:
            assert part["title"] == "Composing components (elevenlabs.io)"
        for key, leaf in (
            ("track", f"tracks/{stem}.mp4"),
            ("poster", f"posters/{stem}.jpg"),
            ("captions", f"captions/{stem}.vtt"),
            ("transcript", f"narration/{stem}.txt"),
        ):
            path = f"videos/{leaf}"
            expected_paths.add(path)
            assert part[key] == path
            assert site[path] == (series / path).read_bytes()
    assert {path for path in site if path.startswith("videos/")} == expected_paths


def test_refreshing_a_study_series_keeps_installed_media_and_revisions(
    series: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = series / "app"
    receipt = site / ".managed.json"
    record = json.loads(receipt.read_bytes())
    revisions = (site / "data.mjs").read_bytes()
    media = {path: path.read_bytes() for path in (series / "videos").rglob("*") if path.is_file()}
    templates = {
        name: (site / name).read_bytes() for name in ("runtime/lecture/video.mjs", "styles.css")
    }
    old = b"/* previous managed template */\n"
    for name in templates:
        (site / name).write_bytes(old)
        record["files"][name] = sha256(old).hexdigest()
    receipt.write_text(json.dumps(record), encoding="utf-8")
    result = CliRunner().invoke(app, ["study", "build", str(series), "--local-only"])
    assert result.exit_code == 0, result.output or repr(result.exception)
    assert all((site / name).read_bytes() == current for name, current in templates.items())
    monkeypatch.chdir(series)
    result = CliRunner().invoke(app, ["study", "refresh"])
    assert result.exit_code == 0, result.output or repr(result.exception)
    assert all((site / name).read_bytes() == current for name, current in templates.items())
    assert (site / "data.mjs").read_bytes() == revisions
    assert all(path.read_bytes() == original for path, original in media.items())


@pytest.fixture(scope="module")
def browsers() -> Iterator[dict]:
    from playwright.sync_api import sync_playwright

    from tum_mcp.moodle.browser_runtime import browser_driver, launch_loopback_browser
    from tum_mcp.moodle.browsers import discover_browsers

    choices = discover_browsers()
    assert choices, "The requested browser QA requires an existing Chromium browser."
    with browser_driver(choices[0]), sync_playwright() as playwright:
        found = {"chromium": launch_loopback_browser(playwright.chromium, choices[0])}
        if Path(playwright.webkit.executable_path).exists():
            found["webkit"] = playwright.webkit.launch()
        try:
            yield found
        finally:
            for browser in found.values():
                browser.close()


browser_only = pytest.mark.skipif(
    os.environ.get("TUM_MCP_BROWSER_INTEGRATION") != "1",
    reason="Owned browser checks require TUM_MCP_BROWSER_INTEGRATION=1.",
)


def check_page(page, server: str) -> None:  # noqa: ANN001 - Playwright page
    from playwright.sync_api import expect

    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(server + "/#components")
    panel = page.locator("section.video-note")
    panel.get_by_role("heading", name="Video explainer").wait_for()
    # The outline follows the late panel on its next refresh.
    entry = page.locator(".page-outline a", has_text="Video explainer")
    entry.wait_for(state="attached")
    assert entry.count() == 1
    # Pre-training: the concepts to know are listed in an editorial glossary below the player.
    ideas = panel.locator(".video-ideas")
    expect(ideas.locator(".video-idea-row")).to_have_count(1)
    expect(ideas.locator(".video-idea-term")).to_contain_text("mean")
    assert ideas.evaluate("element => element.open")
    assert ideas.evaluate(
        "ideas => ideas.getBoundingClientRect().top >= "
        "ideas.closest('.video-note').querySelector('.player').getBoundingClientRect().bottom"
    )
    expect(panel.get_by_role("link", name="Transcript")).to_be_visible()
    page.evaluate("document.querySelector('.video-note video').muted = true")
    # The seek bar is split at the chapters; Page Up jumps to the next one.
    seek = panel.get_by_role("slider", name="Seek")
    assert seek.locator(".player-segment").count() == 2
    seek.focus()
    page.keyboard.press("PageUp")
    panel.get_by_role("button", name="Play").first.click()
    page.wait_for_function(
        "() => { const v = document.querySelector('.video-note video');"
        " return v.readyState >= 2 && v.currentTime >= 13 && !v.error; }",
        timeout=15000,
    )
    # The control row names the current chapter.
    expect(panel.locator(".player-chapter")).to_have_text("The mean")
    seek.focus()
    page.keyboard.press("Home")
    expect(panel.locator(".player-chapter")).to_have_text("A two-node trace")
    # Captions are drawn by the app, so turning them on must show the current cue.
    panel.get_by_role("button", name="Captions").click()
    panel.locator(".player-caption span").first.wait_for()
    page.wait_for_function(
        "() => { const track = document.querySelector('.video-note track');"
        " track.track.mode = 'hidden'; return track.readyState === 2 || track.readyState === 3; }",
        timeout=15000,
    )
    captions = page.evaluate(
        "() => { const track = document.querySelector('.video-note track');"
        " return {state: track.readyState, cues: track.track.cues?.length ?? 0}; }"
    )
    assert captions["state"] == 2, captions
    cues = captions["cues"]
    assert cues > 0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert errors == []


@browser_only
def test_chromium_plays_seeks_and_shows_captions(browsers: dict, demo_server: str) -> None:
    for width in (390, 1440):
        context = browsers["chromium"].new_context(viewport={"width": width, "height": 900})
        check_page(context.new_page(), demo_server)
        context.close()


@browser_only
def test_webkit_plays_through_range_requests(browsers: dict, demo_server: str) -> None:
    if "webkit" not in browsers:
        pytest.skip("Playwright WebKit is not installed on this host.")
    context = browsers["webkit"].new_context(viewport={"width": 390, "height": 844})
    check_page(context.new_page(), demo_server)
    context.close()


@browser_only
def test_webkit_resizes_study_drawings_without_resize_errors(
    browsers: dict, demo_server: str
) -> None:
    if "webkit" not in browsers:
        pytest.skip("Playwright WebKit is not installed on this host.")
    context = browsers["webkit"].new_context(viewport={"width": 390, "height": 844})
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/videos/index.json", lambda route: route.fulfill(json={"videos": {}}))
        page.goto(demo_server + "/#components")
        figure = page.locator(".figure svg").first
        figure.wait_for()
        page.wait_for_function(
            "() => { const svg = document.querySelector('.figure svg');"
            " return Math.abs(svg.viewBox.baseVal.width - svg.getBBox().width - 24) < 1; }"
        )
        phone_width = figure.evaluate("svg => svg.getBoundingClientRect().width")
        plot_fits = (
            "() => { const plot = document.querySelector('.plot-drawing svg');"
            " return Math.abs(plot.viewBox.baseVal.width - plot.parentElement.clientWidth) <= 2; }"
        )
        page.wait_for_function(plot_fits)
        page.set_viewport_size({"width": 1024, "height": 844})
        page.wait_for_function(
            "width => document.querySelector('.figure svg').getBoundingClientRect().width > width",
            arg=phone_width,
        )
        page.wait_for_function(plot_fits)
        assert page.locator("video").count() == 0
        assert errors == []
    finally:
        context.close()


@browser_only
@pytest.mark.parametrize("navigate", [False, True])
def test_a_slow_video_index_never_holds_back_the_page(
    browsers: dict, demo_server: str, navigate: bool
) -> None:
    context = browsers["chromium"].new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    held: list = []
    page.route("**/videos/index.json", lambda route: held.append(route))
    page.goto(demo_server + "/#components")
    page.get_by_role("heading", name="Reusable components").wait_for()
    # The page is readable while the index is still pending; the panel follows it.
    assert held and page.locator("section.video-note").count() == 0
    if navigate:
        page.get_by_role("tab", name="Flashcards", exact=False).click()
    held[0].continue_()
    if navigate:
        page.get_by_role("tab", name="Content", exact=True).click()
    page.locator("section.video-note").wait_for()
    assert page.locator("video").count() == 1
    context.close()


@browser_only
def test_a_published_site_plays_seeks_and_captions_its_videos(
    browsers: dict, built_demo_videos: Path, tmp_path: Path
) -> None:
    with serve_export(export_site(built_demo_videos), tmp_path / "pages") as hosted:
        for name, width in (("chromium", 390), ("chromium", 1440), ("webkit", 390)):
            if name not in browsers:
                continue
            context = browsers[name].new_context(viewport={"width": width, "height": 900})
            check_page(context.new_page(), hosted)
            context.close()


def check_series(page, url: str, *, hosted: bool = False) -> None:  # noqa: ANN001 - Playwright page
    from playwright.sync_api import expect

    errors: list[str] = []
    requests: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: requests.append(request.url))
    page.goto(url + "/#components")
    tab_list = page.get_by_role("tablist", name="Video parts")
    tabs = tab_list.get_by_role("tab")
    expect(tabs).to_have_count(3)
    series = page.get_by_role("region", name="Video explainers")
    panel = series.get_by_role("tabpanel")
    first, second, third = tabs.all()
    expect(first).to_have_attribute("aria-selected", "true")
    outline_entry = page.locator(".page-outline").get_by_text("Video explainers", exact=True)
    expect(outline_entry).to_have_count(1)
    expect(series.locator("video")).to_have_count(1)
    assert not any(stem in request for stem in SERIES_STEMS[1:] for request in requests)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    heights = tabs.evaluate_all("tabs => tabs.map(tab => tab.getBoundingClientRect().height)")
    assert min(heights) >= 44
    narrow = page.evaluate("innerWidth < 480")
    if not narrow:
        expect(tab_list).to_have_attribute("aria-orientation", "horizontal")
        page.locator(".reading").evaluate("el => { el.style.maxWidth = '400px' }")
    expect(tab_list).to_have_attribute("aria-orientation", "vertical")
    rows = [tab.bounding_box() for tab in tabs.all()]
    assert all(row is not None for row in rows)
    assert len({row["y"] for row in rows}) == 3
    right_edges = tab_list.locator(".video-tab-time").evaluate_all(
        "labels => labels.map(label => label.getBoundingClientRect().right)"
    )
    assert max(right_edges) - min(right_edges) < 1
    if not narrow:
        page.locator(".reading").evaluate("el => el.style.removeProperty('max-width')")
        expect(tab_list).to_have_attribute("aria-orientation", "horizontal")

    first_video = panel.locator("video").element_handle()
    assert first_video is not None
    first_video.evaluate("v => { v.muted = true }")
    panel.get_by_role("button", name="Captions").click()
    panel.get_by_role("button", name="Speed 1×", exact=True).click()
    panel.get_by_role("slider", name="Seek").press("PageUp")
    panel.get_by_role("button", name="Play", exact=True).first.click()
    page.wait_for_function(
        "() => { const video = document.querySelector('.video-series video');"
        " return video.readyState >= 2 && !video.seeking && video.currentTime > 13.2; }"
    )
    first.focus()
    page.keyboard.press("ArrowDown" if narrow else "ArrowRight")
    expect(second).to_be_focused()
    expect(first).to_have_attribute("aria-selected", "true")
    assert not first_video.evaluate("v => v.paused")
    expect(series.locator("video")).to_have_count(1)

    page.keyboard.press("Enter")
    expect(second).to_have_attribute("aria-selected", "true")
    assert first_video.evaluate("v => v.paused")
    first_position = first_video.evaluate("v => v.currentTime")
    expect(series.locator("video:visible")).to_have_count(1)
    expect(panel.get_by_text("made for an earlier version", exact=False)).to_be_visible()
    ideas = panel.locator(".video-ideas")
    preview_note = panel.get_by_text("Synthetic preview without narration", exact=True)
    expect(ideas.locator("summary")).to_be_visible()
    expect(preview_note).to_be_visible()
    expect(panel.get_by_text("Part 2 idea")).to_be_hidden()
    assert ideas.evaluate(
        "ideas => ideas.getBoundingClientRect().top >= "
        "ideas.closest('.video-note').querySelector('.player').getBoundingClientRect().bottom"
    )
    ideas.locator("summary").click()
    expect(panel.get_by_text("Part 2 idea")).to_be_visible()
    expect(panel.get_by_role("button", name="Captions")).to_have_attribute("aria-pressed", "true")
    expect(panel.get_by_role("button", name="Speed 1.25×")).to_be_visible()
    expect(panel.locator("video")).to_have_attribute(
        "poster",
        f"videos/posters/{SERIES_STEMS[1]}.jpg"
        if hosted
        else re.compile(rf"^videos/[a-f0-9]{{64}}/posters/{SERIES_STEMS[1]}\.jpg$"),
    )
    assert panel.locator("video").evaluate("v => v.paused")
    transcript = panel.get_by_role("link", name="Transcript")
    expect(transcript).to_be_visible()
    response = page.request.get(transcript.evaluate("link => link.href"))
    assert response.ok and response.text().strip() == "Transcript for part 2"

    panel.locator("video").evaluate("v => { v.muted = true }")
    panel.get_by_role("button", name="Play", exact=True).first.click()
    expect(panel.locator(".player-caption")).to_have_text("Part 2 captions")
    expect(panel.locator(".player-chapter")).to_have_text("Part 2 chapter 1")
    assert panel.locator("video").evaluate("v => v.currentSrc").endswith(f"{SERIES_STEMS[1]}.mp4")
    third.click()
    first.click()
    expect(first).to_have_attribute("aria-selected", "true")
    assert first_video.evaluate("v => v.paused")
    assert first_video.evaluate("v => v.currentTime") == pytest.approx(first_position, abs=0.1)

    panel.get_by_role("button", name="Play", exact=True).first.click()
    first.click()
    page.get_by_role("tab", name="Content", exact=True).click()
    assert not first_video.evaluate("v => v.paused")
    page.get_by_role("tab", name="Flashcards", exact=False).click()
    assert first_video.evaluate("v => v.paused && !v.hasChildNodes()")
    expect(series).to_have_count(0)
    assert errors == []


@browser_only
@pytest.mark.parametrize(
    "engine,width,theme,hosted",
    [
        ("chromium", 320, "light", False),
        ("chromium", 1440, "dark", False),
        ("chromium", 390, "dark", True),
        ("webkit", 390, "dark", True),
    ],
)
def test_study_series_switches_and_plays_each_part(
    browsers: dict,
    readonly_series: Path,
    readonly_series_server: str,
    tmp_path: Path,
    engine: str,
    width: int,
    theme: str,
    hosted: bool,
) -> None:
    if engine not in browsers:
        pytest.skip(f"{engine} is not installed on this host.")
    context = browsers[engine].new_context(
        viewport={"width": width, "height": 900}, color_scheme=theme, has_touch=width < 400
    )
    try:
        if hosted:
            site = {f"course/{name}": body for name, body in export_site(readonly_series).items()}
            with serve_export(site, tmp_path / "pages") as exported:
                check_series(context.new_page(), exported + "/course", hosted=True)
        else:
            check_series(context.new_page(), readonly_series_server)
    finally:
        context.close()


@browser_only
def test_study_series_recovers_from_a_failed_track(
    browsers: dict, readonly_series_server: str
) -> None:
    from playwright.sync_api import expect

    context = browsers["chromium"].new_context()
    try:
        page = context.new_page()
        track = f"**/videos/*/tracks/{SERIES_STEMS[1]}.mp4"
        page.route(track, lambda route: route.abort())
        page.goto(readonly_series_server + "/#components")
        tabs = page.get_by_role("tablist", name="Video parts").get_by_role("tab")
        tabs.nth(1).click()
        series_panel = page.get_by_role("region", name="Video explainers")
        panel = series_panel.get_by_role("tabpanel")
        panel.locator("video").evaluate("v => { v.muted = true }")
        panel.get_by_role("button", name="Play", exact=True).first.click()
        expect(panel.get_by_role("status")).to_contain_text("couldn’t load")
        expect(panel.get_by_role("link", name="Transcript")).to_be_visible()
        page.unroute(track)
        panel.get_by_role("button", name="Play", exact=True).first.click()
        page.wait_for_function(
            "() => document.querySelector('.video-series [role=tabpanel]:not([hidden]) video')"
            ".currentTime > 0"
        )
        expect(panel.get_by_role("status")).to_have_count(0)
        tabs.nth(2).click()
        expect(panel.locator("video")).to_have_attribute(
            "poster", re.compile(rf"^videos/[a-f0-9]{{64}}/posters/{SERIES_STEMS[2]}\.jpg$")
        )
    finally:
        context.close()


@browser_only
def test_study_series_keeps_part_numbers_when_a_clip_is_missing(
    browsers: dict, series: Path, server: str
) -> None:
    from playwright.sync_api import expect

    (series / f"videos/posters/{SERIES_STEMS[1]}.jpg").unlink()
    context = browsers["chromium"].new_context()
    try:
        page = context.new_page()
        page.goto(server + "/#components")
        series_panel = page.get_by_role("region", name="Video explainers")
        tabs = series_panel.get_by_role("tab")
        expect(tabs).to_have_count(2)
        expect(tabs.nth(1)).to_have_accessible_name("Part 3: Testing components, 0:25")
        expect(series_panel.get_by_text("2 videos", exact=False)).to_be_visible()
        tabs.nth(1).click()
        expect(series_panel.locator("video:visible")).to_have_attribute(
            "poster", re.compile(rf"^videos/[a-f0-9]{{64}}/posters/{SERIES_STEMS[2]}\.jpg$")
        )
    finally:
        context.close()


@browser_only
def test_stale_videos_warn(browsers: dict, demo: Path, server: str) -> None:
    course_browser = browsers["chromium"]
    manifest = json.loads((demo / "videos/manifest.json").read_text(encoding="utf-8"))
    manifest["videos"][STEM]["made_for_revision"] = "0" * 64
    (demo / "videos/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    context = course_browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    page.goto(server + "/#components")
    page.get_by_text("made for an earlier version").wait_for()
    context.close()


@pytest.fixture(scope="module")
def walkthrough_server(
    tmp_path_factory: pytest.TempPathFactory,
    built_demo_videos: Path,
    built_exercise_project: Path,
) -> Iterator[str]:
    from tum_mcp.course.app.build import build
    from tum_mcp.course.media import video_project
    from tum_mcp.course.media.video_content import Manifest
    from tum_mcp.course.project.paths import app_path
    from tum_mcp.course.project.store import load_state

    root = Path(
        shutil.copytree(
            built_exercise_project,
            tmp_path_factory.mktemp("video-walkthrough") / "Course space Ω",
        )
    )
    path = content_file(root, "exercises")
    content = json.loads(path.read_bytes())
    exercise = content["sets"][0]["exercises"][1]
    exercise["parts"] = ["(a)", "(b)"]
    exercise["part_blocks"] = {"(a)": "premise", "(b)": "conclusion"}
    original_statement = exercise["statement"][0]
    exercise["statement"] = [
        {**original_statement, "key": "premise", "title": "(a) Relaxation boundary"},
        {**original_statement, "key": "conclusion", "title": "(b) Minimum choice"},
    ]
    step = exercise["steps"][0]
    exercise["steps"] = [
        {**step, "key": "premise", "part": "(a)"},
        {**step, "key": "conclusion", "part": "(b)"},
    ]
    answer = exercise["solution"]["answers"][0]
    exercise["solution"]["answers"] = [
        {**answer, "label": "(a)"},
        {**answer, "label": "(b)"},
    ]
    path.write_text(json.dumps(content), encoding="utf-8")
    base = json.loads((built_demo_videos / "videos/manifest.json").read_bytes())["videos"][STEM]
    receipts = {}
    for i, exercise in enumerate(content["sets"][0]["exercises"], 2):
        identity = f"sheet-1/{exercise['key']}"
        info = video_project.exercise_locators(root, identity)
        stem = f"{i:02d}_{exercise['key']}"
        fields = {
            key: value
            for key, value in base.items()
            # Lesson-only receipt fields; an exercise video has none of them.
            if key
            not in {
                "unit",
                "unit_hash",
                "objectives",
                "part",
                "concepts",
                "lesson_revision",
                "question_keys",
            }
        }
        fields.update(
            stem=stem,
            exercise=info["exercise"],
            exercise_hash=info["exercise_hash"],
            made_for_revision=info["exercise_hash"],
            title=info["title"],
            answers=info["answers"],
            solution_origin=exercise["solution"]["origin"],
            source_references=exercise["sources"],
            prerequisites=[],
            chapters=[
                {**chapter, "answer": info["answers"][min(j, len(info["answers"]) - 1)]}
                for j, chapter in enumerate(base["chapters"])
            ],
        )
        fields["files"] = {}
        for kind, file in base["files"].items():
            relative = file["path"].replace(STEM, stem)
            target = root / "videos" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(built_demo_videos / "videos" / file["path"], target)
            fields["files"][kind] = {**file, "path": relative}
        receipts[stem] = fields
    manifest = Manifest.model_validate(
        {
            "course_key": load_state(root).course.key,
            "videos": receipts,
        }
    )
    (root / "videos/manifest.json").write_text(manifest.model_dump_json())
    build(root, publish=False)
    yield from _serve_dir(app_path(root, "index.html").parent)


@browser_only
@pytest.mark.parametrize("width,theme", [(390, "light"), (1440, "dark")])
def test_walkthrough_disclosure_never_autoplays_or_reveals_written_parts(
    browsers: dict,
    walkthrough_server: str,
    tmp_path: Path,
    width: int,
    theme: str,
) -> None:
    context = browsers["chromium"].new_context(viewport={"width": width, "height": 900})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    with page.expect_response("**/videos/index.json"):
        page.goto(walkthrough_server + "/#exercises/sheet-1/sample-minimum-proof")
    disclosure = (
        page.locator("details")
        .filter(has=page.locator("summary", has_text="Video solution (all parts)"))
        .last
    )
    disclosure.wait_for()
    page.evaluate("(theme) => { document.documentElement.dataset.theme = theme; }", theme)
    assert page.locator(".video-note video, .video-note source, .video-note a").count() == 0
    baseline = page.evaluate("JSON.stringify(localStorage)")
    disclosure.locator("summary").click()
    video = disclosure.locator("video")
    video.wait_for()
    assert video.evaluate("(v) => v.paused && v.currentTime === 0 && !v.autoplay")
    assert page.locator(".exercise-solution[open]").count() == 0
    assert page.evaluate("JSON.stringify(localStorage)") == baseline
    video.evaluate("(v) => { v.muted = true; }")
    page.evaluate("""() => {
      const v = document.querySelector('.video-note video');
      window.walkthroughSeek = new Promise(resolve =>
        v.addEventListener('seeked', resolve, {once:true}));
    }""")
    disclosure.get_by_role("slider", name="Seek").focus()
    page.keyboard.press("PageUp")
    disclosure.get_by_role("button", name="Play").first.click()
    page.evaluate("() => window.walkthroughSeek.then(() => true)")
    assert video.evaluate("(v) => v.currentTime >= 13 && !v.error")
    captions = page.evaluate("""() => new Promise(resolve => {
      const t = document.querySelector('.video-note track'); t.track.mode = 'hidden';
      const done = () => resolve(t.track.cues?.length || 0);
      if (t.readyState === 2) done(); else t.addEventListener('load', done, {once:true});
    })""")
    assert captions > 0
    screenshot = tmp_path / f"exercise-{width}-{theme}.png"
    video.scroll_into_view_if_needed()
    page.screenshot(path=str(screenshot))
    print(f"SCREENSHOT {screenshot}")
    paused = disclosure.evaluate("""d => new Promise(resolve => {
      const paused = () => queueMicrotask(() => resolve(d.querySelector('video').paused));
      d.addEventListener('toggle', paused, {once:true});
      d.open = false;
    })""")
    assert paused
    assert page.evaluate("JSON.stringify(localStorage)") == baseline
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert errors == []
    context.close()


@browser_only
def test_single_solution_mounts_lazily_and_unselected_problem_has_no_player(
    browsers: dict,
    walkthrough_server: str,
) -> None:
    context = browsers["chromium"].new_context()
    page = context.new_page()
    with page.expect_response("**/videos/index.json"):
        page.goto(walkthrough_server + "/#exercises/sheet-1/sample-relaxation")
    solution = page.locator(".pill-panel").last
    solution.wait_for()
    assert solution.locator("video, source").count() == 0
    solution.get_by_role("button", name="Solution", exact=True).click()
    solution.locator("video").wait_for()
    assert solution.locator("video").evaluate("(v) => v.paused && v.currentTime === 0")
    context.close()


@browser_only
def test_bare_exercise_keys_cannot_supply_another_targets_video(
    browsers: dict,
    walkthrough_server: str,
) -> None:
    context = browsers["chromium"].new_context()
    page = context.new_page()

    def wrong_target(route) -> None:
        response = route.fetch()
        data = response.json()
        entry = data["exercises"]["sheet-1/sample-relaxation"]
        route.fulfill(json={"videos": {}, "exercises": {"sample-relaxation": entry}})

    page.route("**/videos/index.json", wrong_target)
    with page.expect_response("**/videos/index.json"):
        page.goto(walkthrough_server + "/#exercises/sheet-1/sample-relaxation")
    solution = page.locator(".pill-panel").last
    solution.get_by_role("button", name="Solution", exact=True).click()
    assert solution.locator("video, source, .video-note").count() == 0
    context.close()


@browser_only
def test_exam_guided_solution_never_requests_video_index(
    browsers: dict,
    tmp_path: Path,
) -> None:
    from material_fixture import exam_document, exam_project, with_guided_paper

    from tum_mcp.course.app.build import build

    root = exam_project(tmp_path)
    (root / "app").mkdir()
    (content_file(root, "exam")).write_text(json.dumps(with_guided_paper(exam_document(root))))
    build(root, publish=False)
    handler = partial(Handler, directory=str(root / "app"))
    with PreviewServer(("127.0.0.1", 0), handler) as running:
        thread = Thread(target=running.serve_forever, daemon=True)
        thread.start()
        try:
            context = browsers["chromium"].new_context()
            page = context.new_page()
            requests = []
            page.on("request", lambda request: requests.append(request.url))
            page.goto(f"http://127.0.0.1:{running.server_port}/#exam/paper/ws23-a")
            page.locator(".exam-card").first.click()
            page.get_by_role("heading", name="Question 1", exact=True).first.wait_for()
            page.get_by_role("button", name="Solution", exact=True).last.click()
            assert page.locator(".video-note").count() == 0
            assert not any("/videos/" in url for url in requests)
            context.close()
        finally:
            running.shutdown()


@browser_only
def test_space_controls_playback_after_clicking_fullscreen(
    browsers: dict, demo_server: str
) -> None:
    from playwright.sync_api import expect

    with browsers["chromium"].new_context() as context:
        page = context.new_page()
        page.goto(demo_server + "/#components")
        player = page.locator(".video-note .player")
        video = player.locator("video")
        video.evaluate("v => { v.muted = true; }")
        # Enter paused, with the controls visible. A short playing clip can end
        # while a slow runner waits for the auto-hidden control bar to return.
        full = player.locator(".player-full")
        full.click()
        expect(full).to_have_accessible_name("Exit full screen")
        expect(player).to_be_focused()
        expect(video).to_have_js_property("paused", True)
        page.keyboard.press("Space")
        expect(player).to_have_attribute("data-playing", "")
        expect(video).to_have_js_property("paused", False)
        assert player.evaluate("el => document.fullscreenElement === el")
        page.keyboard.down("Space")
        page.keyboard.down("Space")  # Holding Space must not immediately resume.
        page.keyboard.up("Space")
        expect(video).to_have_js_property("paused", True)
        assert player.evaluate("el => document.fullscreenElement === el")
        player.locator(".player-captions").click()
        page.keyboard.press("Space")
        expect(video).to_have_js_property("paused", False)
        assert player.evaluate("el => document.fullscreenElement === el")
        expect(player.locator(".player-captions")).to_have_attribute("aria-pressed", "true")
        page.keyboard.press("Escape")
        expect(full).to_have_accessible_name("Full screen")
        expect(video).to_have_js_property("paused", False)
        captions = player.locator(".player-captions")
        captions.press("Space")
        expect(captions).to_have_attribute("aria-pressed", "false")
        expect(video).to_have_js_property("paused", False)

        # Also enter during playback, as a viewer moving from the picture to
        # the toolbar would. Move the pointer to wake the controls first.
        player.hover()
        full.click()
        expect(full).to_have_accessible_name("Exit full screen")
        expect(player).to_be_focused()
        expect(video).to_have_js_property("paused", False)
        page.keyboard.press("Space")
        expect(video).to_have_js_property("paused", True)
        assert player.evaluate("el => document.fullscreenElement === el")


def test_lesson_video_ignores_only_unreferenced_practice_edits(demo: Path) -> None:
    from tum_mcp.course.media.video_project import preview_index

    path = content_file(demo, "study")
    data = json.loads(path.read_bytes())
    lesson = data["units"][0]
    question = lesson["questions"][0]
    question["prompt"] += " Explain your choice."
    path.write_text(json.dumps(data), encoding="utf-8")
    assert preview_index(demo)["videos"]["components"]["compatibleRevision"]
    lesson["summary"] += " A different lesson."
    path.write_text(json.dumps(data), encoding="utf-8")
    assert "compatibleRevision" not in preview_index(demo)["videos"]["components"]
