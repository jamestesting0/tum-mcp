"""Installation, recovery and local worker boundaries for optional Ask dictation."""

import hashlib
import threading
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import httpx2
import pytest

from tum_mcp.course.app import ask_dictation as speech
from tum_mcp.errors import CampusError


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> speech.Dictation:
    monkeypatch.setattr(speech, "_root", lambda: tmp_path)
    monkeypatch.setattr(speech, "FILES", {"model": (6, hashlib.sha256(b"abcdef").hexdigest())})
    monkeypatch.setattr(speech, "TOTAL", 6)
    return speech.Dictation()


@pytest.mark.parametrize("partial", [False, True])
def test_interrupted_download_handles_both_range_and_full_responses(engine, partial):
    (engine.root / "model.part").write_bytes(b"abc")

    def get(request):
        assert request.headers["range"] == "bytes=3-"
        if partial:
            return httpx2.Response(206, content=b"def")
        return httpx2.Response(200, content=b"abcdef")

    with httpx2.Client(transport=httpx2.MockTransport(get)) as client:
        engine._download(client, engine.root / "model", 0)
    assert speech._valid(engine.root / "model")
    assert not (engine.root / "model.part").exists()


def test_model_digest_failure_never_commits_the_download(engine):
    transport = httpx2.MockTransport(lambda request: httpx2.Response(200, content=b"abcdeg"))
    with httpx2.Client(transport=transport) as client, pytest.raises(OSError):
        engine._download(client, engine.root / "model", 0)
    assert not (engine.root / "model").exists()
    assert not (engine.root / "model.part").exists()


def test_setup_coalesces_retries_and_can_restart_offline(engine, monkeypatch):
    (engine.root / "model").write_bytes(b"abcdef")
    started, release = Event(), Event()
    attempts = []
    workers = []

    def install(root):
        attempts.append(root)
        started.set()
        if not release.wait(5):
            raise OSError
        (root / "packages").mkdir(exist_ok=True)

    def start():
        if len(attempts) == 1:
            raise OSError

    def launch(**kwargs):
        worker = Thread(**kwargs)
        workers.append(worker)
        return worker

    monkeypatch.setattr(speech, "_dependencies", install)
    monkeypatch.setattr(engine, "_start", start)
    # Capture only the setup thread so completion can be asserted without polling.
    monkeypatch.setattr(speech, "threading", SimpleNamespace(Thread=launch))
    assert engine.status()["state"] == "new"
    assert engine.setup()["state"] == "installing"
    assert started.wait(5)
    assert engine.setup()["state"] == "installing"
    release.set()
    assert len(workers) == 1
    workers[0].join(timeout=5)
    assert engine.status()["state"] == "error"
    assert not (engine.root / "ready").exists()
    engine.setup()
    workers[1].join(timeout=5)
    assert engine.status()["state"] == "ready"
    assert engine.setup()["state"] == "ready"
    assert len(attempts) == 2
    monkeypatch.setattr(speech, "threading", threading)
    assert speech.Dictation().status()["state"] == "ready"


def test_invalid_model_and_unavailable_worker_leave_a_recovery_path(engine, monkeypatch):
    (engine.root / "packages").mkdir()
    (engine.root / "ready").touch()
    (engine.root / "model").write_bytes(b"broken")
    with pytest.raises(CampusError):
        engine.recognize(None)
    assert engine.status()["state"] == "new"
    (engine.root / "ready").touch()
    with engine._worker_lock, pytest.raises(CampusError, match="busy"):
        engine.recognize(None)
    monkeypatch.setattr(engine, "_start", lambda: None)
    monkeypatch.setattr(engine, "_exchange", lambda audio: b'"..."')
    assert engine.recognize(b"\x01\x00") == {"text": ""}
    monkeypatch.setattr(engine, "_exchange", lambda audio: b"bad response")
    with pytest.raises(CampusError, match="transcribe"):
        engine.recognize(b"\x01\x00")
