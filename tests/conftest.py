import os
from pathlib import Path

import pytest
from documents import content_file
from keyring.backend import KeyringBackend

from tum_mcp.moodle import auth, secret_files


@pytest.fixture(autouse=True)
def isolated_profile(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never read or write the developer's real TUM MCP or Moodle folders.

    Configuration stays under the data folder by default, so moving one moves both.
    """
    if request.node.get_closest_marker("live"):
        return
    root = tmp_path_factory.mktemp("profile")
    monkeypatch.delenv("TUM_MCP_CONFIG_DIR", raising=False)
    # A Codex session's ids change what `review record` accepts; tests start outside one.
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv("CODEX_SESSION_ID", raising=False)
    for name, folder in (
        ("TUM_MCP_DATA_DIR", "data"),
        ("TUM_MOODLE_DATA_DIR", "moodle"),
        ("TUM_MOODLE_DOWNLOAD_DIR", "downloads"),
    ):
        monkeypatch.setenv(name, str(root / folder))


@pytest.fixture(autouse=True)
def fast_windows_permissions(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One PowerShell process per private folder costs ~0.8s; ACL owners opt back in."""
    if os.name == "nt" and not request.node.get_closest_marker("native_acl"):
        monkeypatch.setattr(secret_files, "_secure_windows_path", lambda path: None)


@pytest.fixture(autouse=True)
def fast_client_transport(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid spawning a full stdio MCP server on every install_client call in tests.

    Tests marked ``live_mcp_transport`` (and installed consumer checks) exercise the
    real stdio transport; tests that monkeypatch ``verification.transport`` override this.
    """
    if request.node.get_closest_marker("live_mcp_transport"):
        return
    from tum_mcp.clients import verification

    async def _noop_transport(*args: object, **kwargs: object) -> None:
        pass

    monkeypatch.setattr(verification, "transport", _noop_transport)


@pytest.fixture(scope="session")
def transaction_skill_pack(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Small synthetic skill pack for ownership, hook and verification tests."""
    from tum_mcp.skills.catalog import CURRENT_SKILLS

    root = tmp_path_factory.mktemp("transaction-skills")
    for name in CURRENT_SKILLS:
        skill = root / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Synthetic transaction fixture.\n---\n",
            encoding="utf-8",
        )
        if name != "read-content":
            (skill / "assets").mkdir()
            (skill / "assets/payload.bin").write_bytes(b"\x00\xffsynthetic-owned-asset")
    teaching = root / "prepare-study/references/teaching.md"
    teaching.parent.mkdir(parents=True, exist_ok=True)
    teaching.write_text("# Synthetic teaching reference.\n", encoding="utf-8")
    return root


@pytest.fixture
def use_transaction_skill_pack(
    transaction_skill_pack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use the small synthetic skill pack where full bundled pack fidelity isn't tested."""
    from tum_mcp import skills

    monkeypatch.setattr(skills, "bundled", lambda: transaction_skill_pack)


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        del self.values[service, username]


@pytest.fixture
def memory_keyring(monkeypatch: pytest.MonkeyPatch) -> KeyringBackend:
    backend = MemoryKeyring()
    monkeypatch.setattr(auth, "system_keyring", lambda: backend)
    return backend


@pytest.fixture
def lecture_extension(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Opt in explicitly for lecture scenarios; ordinary fixtures keep the base surface."""
    from tum_mcp.extensions import LectureInstallation

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "lecture-data"))
    folder = tmp_path / "lecture-data/config"
    monkeypatch.setenv("TUM_MCP_CONFIG_DIR", str(folder))
    folder.mkdir(parents=True)
    selected = LectureInstallation(
        enabled=True,
        installed_at="2026-10-26T10:00:00Z",
        package_version="fixture",
        asr_requested=False,
    )
    (folder / "lecture-extension.json").write_text(selected.model_dump_json())
    return folder


@pytest.fixture
def media_audio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One source-bound AAC codec fixture; it makes no actual speech-quality claim."""
    import hashlib
    import json

    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.media.audio import (
        AudioFile,
        AudioManifest,
        AudioReceipt,
        AudioUnit,
        AudioValidation,
        MediaFile,
        TeachingReviewFile,
        category_hash,
    )
    from tum_mcp.course.media.video_content import Locator, locator_fingerprint, semantic_hash
    from tum_mcp.course.project.sync import sync
    from tum_mcp.course.review.media_projection import guidance_hash

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    fixtures = Path(__file__).parent / "fixtures"
    root = tmp_path / "media-course"
    snapshot = fixtures / "course_app/snapshot.json"
    sync(root, snapshot, course_input=json.loads(snapshot.read_bytes())["course"]["title"])
    (root / "app").mkdir(exist_ok=True)
    (content_file(root, "study")).write_bytes((fixtures / "course_app/content.json").read_bytes())
    content = read_content(root)
    unit = next(u for u in content.units if u.key == "bfs")
    stem = "01_graph-revision"

    def artifact(relative: str, data: bytes) -> AudioFile:
        path = root / "audio" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return AudioFile(path=relative, sha256=hashlib.sha256(data).hexdigest(), size=len(data))

    def proof(file: AudioFile) -> MediaFile:
        return MediaFile(path=file.path, sha256=file.sha256)

    script = artifact(f"scripts/{stem}.txt", b"The queue retains the discovery order.\n")
    track = artifact(f"tracks/{stem}.m4a", (fixtures / "video/audio.m4a").read_bytes())
    chapter = artifact(
        f"chapters/{stem}.json",
        json.dumps([{"key": "queue", "title": "Queue order", "start": 0, "end": 2}]).encode(),
    )
    raw_probe = artifact(
        f".build/{stem}/probe.json", (fixtures / "video/audio-probe.json").read_bytes()
    )
    raw_signal = artifact(
        f".build/{stem}/signal.txt", (fixtures / "video/audio-signal.txt").read_bytes()
    )
    probe = json.loads((fixtures / "video/audio-probe.json").read_bytes())
    signal = (fixtures / "video/audio-signal.txt").read_text(encoding="utf-8")
    start = signal.index("{\n")
    loudness = json.loads(signal[start : signal.index("\n}", start) + 2])
    version = next(
        line.split()[-1] for line in signal.splitlines() if "encoder" in line and "Lavf" in line
    )
    measurements = AudioValidation(
        artifact_sha256=track.sha256,
        tool={"name": "ffmpeg/ffprobe", "version": version},
        duration=float(probe["format"]["duration"]),
        codec=probe["streams"][0]["codec_name"],
        container=probe["format"]["format_name"],
        sample_rate=int(probe["streams"][0]["sample_rate"]),
        channels=probe["streams"][0]["channels"],
        decoded=True,
        loudness_lufs=float(loudness["input_i"]),
        true_peak_dbtp=float(loudness["input_tp"]),
        probe=proof(raw_probe),
        decode=proof(raw_signal),
        loudness=proof(raw_signal),
    )
    validation = artifact(f".build/{stem}/validation.json", measurements.model_dump_json().encode())
    review = artifact(
        f".build/{stem}/teaching.md",
        b"Synthetic codec fixture, not a listening or teaching-quality receipt.\n",
    )
    units = (AudioUnit(unit=unit.key, semantic_sha256=semantic_hash(unit)),)
    locator = Locator(kind="summary", ref="summary", fingerprint="0" * 64)
    locator = locator.model_copy(update={"fingerprint": locator_fingerprint(unit, locator)})
    receipt = AudioReceipt(
        key="graphs",
        stem=stem,
        title="Graph revision",
        units=units,
        category_sha256=category_hash("Graph revision", units),
        source_references=unit.sources,
        script=script,
        track=track,
        chapters=chapter,
        voice={"provider": "synthetic", "route": "fixture", "voice": "tone", "language": "en"},
        chunk_inputs=[{"key": "queue", "sha256": script.sha256}],
        duration=2,
        coverage=[
            {
                "unit": "bfs",
                "locator": locator,
                "section": "queue",
                "chapter": "queue",
                "mode": "spoken",
            }
        ],
        teaching_review=TeachingReviewFile(
            path=review.path, sha256=review.sha256, guidance_sha256=guidance_hash("audio")
        ),
        validation=proof(validation),
    )
    manifest = AudioManifest(course_key=content.course_key, categories={"graphs": receipt})
    (root / "audio/manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    return root
