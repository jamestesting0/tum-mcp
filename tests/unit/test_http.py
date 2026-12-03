import threading
import time as real_time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import filelock._api
import httpx2
import pytest
from filelock import FileLock
from keyring.backend import KeyringBackend

from tum_mcp.moodle import http_client
from tum_mcp.moodle.auth import Cookie, Session, SessionStore
from tum_mcp.moodle.config import Paths
from tum_mcp.moodle.errors import MoodleError


def make_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SessionStore:
    store = SessionStore(Paths(tmp_path))
    store.save(
        Session(
            generation=store.begin_login(),
            verified_at=0,
            cookies=[Cookie(name="MoodleSession", value="sensitive", domain="www.moodle.tum.de")],
        )
    )
    monkeypatch.setattr(http_client, "public_address", lambda: None)
    return store


def test_external_redirect_is_blocked_before_cookie_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    store = make_store(tmp_path, monkeypatch)
    requests: list[httpx2.Request] = []
    client_class = httpx2.Client

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(302, headers={"Location": "https://evil.example/steal"})

    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(transport=httpx2.MockTransport(handler), **kwargs),
    )
    with pytest.raises(MoodleError, match="UNSAFE_URL"):
        http_client.MoodleHTTP(store).get("/course/view.php?id=1")
    assert len(requests) == 1
    assert requests[0].url.host == "www.moodle.tum.de"


def test_login_html_is_not_returned_as_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    store = make_store(tmp_path, monkeypatch)
    client_class = httpx2.Client
    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    200, headers={"Content-Type": "text/html"}, content=b'<form id="login"></form>'
                )
            ),
            **kwargs,
        ),
    )
    with pytest.raises(MoodleError, match="SESSION_EXPIRED"):
        http_client.MoodleHTTP(store).get("/course/view.php?id=1")


def test_actual_response_bytes_enforce_download_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    memory_keyring: KeyringBackend,
) -> None:
    store = make_store(tmp_path, monkeypatch)
    client_class = httpx2.Client
    monkeypatch.setattr(http_client, "MAX_BYTES", 10)
    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(
            transport=httpx2.MockTransport(lambda request: httpx2.Response(200, content=b"x" * 11)),
            **kwargs,
        ),
    )
    with pytest.raises(MoodleError, match="TOO_LARGE"):
        http_client.MoodleHTTP(store).get("/pluginfile.php/1/document.pdf")


class FakeClock:
    """Shared simulated time, so a long request queue runs in milliseconds."""

    def __init__(self) -> None:
        self.now = 1_000.0
        self.guard = threading.Lock()

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        with self.guard:
            self.now += seconds


def test_queued_parallel_downloads_are_not_reported_offline_or_timed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # N1: of 17 parallel moodle_download_material calls, one hit the 60 s request deadline
    # ("Moodle request timed out.") because it counted time queued behind the request lock.
    store = make_store(tmp_path, monkeypatch)
    clock = FakeClock()
    monkeypatch.setattr(http_client, "time", clock)
    client_class = httpx2.Client

    def slow_healthy_server(request: httpx2.Request) -> httpx2.Response:
        clock.sleep(3)
        return httpx2.Response(200, headers={"Content-Type": "application/pdf"}, content=b"%PDF")

    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(
            transport=httpx2.MockTransport(slow_healthy_server), **kwargs
        ),
    )
    calls = 27
    started = threading.Barrier(calls)

    def download(index: int) -> bytes:
        started.wait()
        return http_client.MoodleHTTP(store).get(f"/pluginfile.php/{index}/sheet.pdf").body

    with ThreadPoolExecutor(calls) as pool:
        bodies = list(pool.map(download, range(calls)))
    assert bodies == [b"%PDF"] * calls


def download_after_queueing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, queued: float
) -> Future[http_client.Download]:
    """Hold the request lock while one download waits for `queued` simulated seconds."""
    store = make_store(tmp_path, monkeypatch)
    clock = FakeClock()
    monkeypatch.setattr(http_client, "time", clock)
    polled = threading.Event()

    def poll(_seconds: float) -> None:
        polled.set()
        real_time.sleep(0.001)

    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=clock.monotonic, sleep=poll, time=real_time.time),
    )
    client_class = httpx2.Client
    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    200, headers={"Content-Type": "application/pdf"}, content=b"%PDF"
                )
            ),
            **kwargs,
        ),
    )
    with ThreadPoolExecutor(1) as pool, FileLock(store.paths.file("requests.lock")):
        waiting = pool.submit(http_client.MoodleHTTP(store).get, "/pluginfile.php/1/a.pdf")
        assert polled.wait(5)
        clock.sleep(queued)
        polled.clear()
        waiting.add_done_callback(lambda _: polled.set())
        assert polled.wait(5)  # the waiter has checked its timeout against the queued time
    return waiting


def test_a_download_queued_past_a_minute_still_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # N1: 9 of 17 parallel downloads waited 60 s for the request lock and were reported as
    # "OFFLINE: Could not reach Moodle; retry when online." although Moodle was healthy.
    waiting = download_after_queueing(tmp_path, monkeypatch, queued=120)
    assert waiting.result(timeout=5).body == b"%PDF"


def test_a_download_queued_too_long_reports_the_queue_not_an_outage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # A stalled queue must fail in bounded time (each waiter holds a shared MCP worker thread)
    # and say so, rather than waiting forever or blaming the network.
    waiting = download_after_queueing(tmp_path, monkeypatch, queued=601)
    with pytest.raises(MoodleError, match="RATE_LIMITED: Other Moodle requests are still queued"):
        waiting.result(timeout=5)


def sign_in_again(store: SessionStore) -> None:
    store.logout()
    store.save(
        Session(
            generation=store.begin_login(),
            verified_at=0,
            cookies=[Cookie(name="MoodleSession", value="replacement", domain="www.moodle.tum.de")],
        )
    )


@pytest.mark.parametrize(
    ("change_session", "error"),
    [
        # Gate review: a call queued behind the request lock had already loaded the session, so
        # after logout it still sent the old cookies once and only then reported SESSION_EXPIRED.
        pytest.param(SessionStore.logout, "AUTH_REQUIRED", id="logout"),
        # Gate review: loading at the call's turn then picked up the replacement login, so a call
        # issued for the old sign-in ran with the new session's cookies.
        pytest.param(sign_in_again, "SESSION_EXPIRED", id="logout-and-sign-in"),
    ],
)
def test_a_session_change_while_a_call_is_queued_sends_no_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    memory_keyring: KeyringBackend,
    change_session: Callable[[SessionStore], None],
    error: str,
) -> None:
    store = make_store(tmp_path, monkeypatch)
    requests: list[httpx2.Request] = []
    client_class = httpx2.Client

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, headers={"Content-Type": "application/pdf"}, content=b"%PDF")

    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(transport=httpx2.MockTransport(handler), **kwargs),
    )
    polled = threading.Event()

    def poll(_seconds: float) -> None:
        polled.set()
        real_time.sleep(0.001)

    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=real_time.perf_counter, sleep=poll, time=real_time.time),
    )
    with ThreadPoolExecutor(1) as pool:
        with FileLock(store.paths.file("requests.lock")):
            waiting = pool.submit(http_client.MoodleHTTP(store).get, "/pluginfile.php/1/a.pdf")
            assert polled.wait(5)  # the call is queued behind the request lock
            change_session(store)
        with pytest.raises(MoodleError, match=error):
            _ = waiting.result(timeout=5)
    assert requests == []
