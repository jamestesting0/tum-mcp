import threading
import time as real_time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import filelock._api
import httpx2
import pytest
from filelock import FileLock, Timeout
from keyring.backend import KeyringBackend

from tum_mcp.moodle import auth, http_client
from tum_mcp.moodle.auth import Cookie, LoginProgress, Session, SessionStore
from tum_mcp.moodle.config import Paths, private_write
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
    # The change runs on the thread holding the request lock, so logout cannot take that lock
    # and invalidates the session anyway, like a logout whose wait for the lock ran out.
    monkeypatch.setattr(auth, "LOGOUT_REQUEST_WAIT", 0.05)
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


def pdf(_request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(200, headers={"Content-Type": "application/pdf"}, content=b"%PDF")


def serve(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx2.Request], httpx2.Response]
) -> None:
    client_class = httpx2.Client
    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(transport=httpx2.MockTransport(handler), **kwargs),
    )


@pytest.mark.parametrize("stage", ["address-check", "rate-limit-wait", "redirect"])
def test_a_logout_during_a_request_stops_its_next_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend, stage: str
) -> None:
    # Gate review: the sign-in was checked once, before the address check and the rate-limit
    # wait, so a logout during that wait still sent the request with the old cookie.
    store = make_store(tmp_path, monkeypatch)
    # Logout runs on the thread holding the request lock, so it cannot take that lock and
    # invalidates the session anyway, like a logout whose wait for an in-flight request ran out.
    monkeypatch.setattr(auth, "LOGOUT_REQUEST_WAIT", 0.05)
    cookies: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        cookies.append(request.headers.get("cookie", ""))
        if stage == "redirect" and request.url.path == "/pluginfile.php/1/a.pdf":
            store.logout()
            return httpx2.Response(302, headers={"Location": "/pluginfile.php/2/b.pdf"})
        return pdf(request)

    serve(monkeypatch, handler)
    if stage == "address-check":
        monkeypatch.setattr(http_client, "public_address", store.logout)
    if stage == "rate-limit-wait":

        def log_out_while_waiting(_seconds: float) -> None:
            store.logout()

        private_write(store.paths.file("last-request"), str(real_time.time()).encode())
        monkeypatch.setattr(
            http_client,
            "time",
            SimpleNamespace(
                monotonic=real_time.monotonic, time=real_time.time, sleep=log_out_while_waiting
            ),
        )
    with pytest.raises(MoodleError, match="SESSION_EXPIRED"):
        _ = http_client.MoodleHTTP(store).get("/pluginfile.php/1/a.pdf")
    # Only a redirect's first hop, sent before the logout, carried the old cookie.
    assert cookies == (["MoodleSession=sensitive"] if stage == "redirect" else [])


def test_logout_waits_for_the_request_in_flight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: logout did not coordinate with request start, so it could remove the session
    # while a request carrying the session's cookie was starting or being sent.
    store = make_store(tmp_path, monkeypatch)
    in_flight = threading.Event()
    release = threading.Event()
    logout_queued = threading.Event()

    def handler(request: httpx2.Request) -> httpx2.Response:
        in_flight.set()
        assert release.wait(5)
        return pdf(request)

    def poll(_seconds: float) -> None:
        logout_queued.set()
        real_time.sleep(0.001)

    serve(monkeypatch, handler)
    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=real_time.perf_counter, sleep=poll, time=real_time.time),
    )
    generation = store.generation()
    with ThreadPoolExecutor(2) as pool:
        download = pool.submit(http_client.MoodleHTTP(store).get, "/pluginfile.php/1/a.pdf")
        try:
            assert in_flight.wait(5)
            logging_out = pool.submit(store.logout)
            assert logout_queued.wait(5)  # logout waits behind the request lock
            assert store.generation() == generation
        finally:
            release.set()
        assert download.result(timeout=5).body == b"%PDF"  # it saved its cookie update too
        logging_out.result(timeout=5)
    assert store.generation() != generation
    with pytest.raises(MoodleError, match="AUTH_REQUIRED"):
        _ = store.load()


@pytest.mark.parametrize("saved", [True, False], ids=["sign-in-saved", "sign-in-begun"])
def test_a_logout_waiting_for_a_request_keeps_a_newer_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend, saved: bool
) -> None:
    # Gate review: logout removed whatever session existed when its wait for the request lock
    # ended, so a sign-in completed during that wait was erased and status became AUTH_REQUIRED.
    # Review: a sign-in only begun during the wait must not keep the logged-out cookies on disk.
    store = make_store(tmp_path, monkeypatch)
    logout_queued = threading.Event()

    def poll(_seconds: float) -> None:
        logout_queued.set()
        real_time.sleep(0.001)

    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=real_time.perf_counter, sleep=poll, time=real_time.time),
    )
    with ThreadPoolExecutor(1) as pool:
        with FileLock(store.paths.file("requests.lock")):
            logging_out = pool.submit(store.logout)
            assert logout_queued.wait(5)  # the marker is written; logout waits for the lock
            generation = store.begin_login()
            progress = LoginProgress(
                operation_id=generation, state="authenticating", started_at=real_time.time()
            )
            store.set_progress(progress)
            replacement = Session(
                generation=generation,
                verified_at=1,
                cookies=[
                    Cookie(name="MoodleSession", value="replacement", domain="www.moodle.tum.de")
                ],
            )
            if saved:
                store.save(replacement)
        logging_out.result(timeout=5)
    assert store.generation() == generation
    assert store.progress() == progress
    assert not store.file("logout-pending").exists()
    if saved:
        assert store.load() == replacement
    else:
        assert not store.file("session.enc").exists()


def test_a_logout_from_elsewhere_during_the_rate_limit_wait_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: a logout from another thread or process while a request sat in its rate-limit
    # wait queued behind the request lock, so the request still went out with the old cookie.
    store = make_store(tmp_path, monkeypatch)
    cookies: list[str] = []
    waiting = threading.Event()
    logout_queued = threading.Event()

    def handler(request: httpx2.Request) -> httpx2.Response:
        cookies.append(request.headers.get("cookie", ""))
        return pdf(request)

    def rate_limit_wait(_seconds: float) -> None:
        waiting.set()
        assert logout_queued.wait(5)

    def poll(_seconds: float) -> None:
        logout_queued.set()
        real_time.sleep(0.001)

    serve(monkeypatch, handler)
    private_write(store.paths.file("last-request"), str(real_time.time()).encode())
    monkeypatch.setattr(
        http_client,
        "time",
        SimpleNamespace(monotonic=real_time.monotonic, time=real_time.time, sleep=rate_limit_wait),
    )
    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=real_time.perf_counter, sleep=poll, time=real_time.time),
    )
    with ThreadPoolExecutor(2) as pool:
        download = pool.submit(http_client.MoodleHTTP(store).get, "/pluginfile.php/1/a.pdf")
        assert waiting.wait(5)
        logging_out = pool.submit(store.logout)
        with pytest.raises(MoodleError, match="SESSION_EXPIRED"):
            _ = download.result(timeout=5)
        logging_out.result(timeout=5)
    assert cookies == []
    with pytest.raises(MoodleError, match="AUTH_REQUIRED"):
        _ = store.load()


def test_a_waiting_logout_stops_queued_calls_and_waits_only_for_the_one_in_flight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: logout competed with queued and back-to-back calls for the request lock, so
    # they kept sending the old cookie after the logout was requested and delayed it up to 90 s.
    store = make_store(tmp_path, monkeypatch)
    cookies: list[str] = []
    in_flight = threading.Event()
    release = threading.Event()
    lock_waiters: set[str] = set()
    guard = threading.Lock()
    queued = 3

    def handler(request: httpx2.Request) -> httpx2.Response:
        cookies.append(request.headers.get("cookie", ""))
        in_flight.set()
        assert release.wait(5)
        return pdf(request)

    def poll(_seconds: float) -> None:
        name = threading.current_thread().name
        with guard:
            lock_waiters.add(name)
        # Queued calls retry the lock sooner than logout, as a back-to-back caller takes it
        # back at once: without priority, logout would always lose to them.
        real_time.sleep(0.05 if name == "logout" else 0.001)

    rate_limit_waits: list[float] = []
    serve(monkeypatch, handler)
    monkeypatch.setattr(
        http_client,
        "time",
        SimpleNamespace(
            monotonic=real_time.monotonic, time=real_time.time, sleep=rate_limit_waits.append
        ),
    )
    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=real_time.perf_counter, sleep=poll, time=real_time.time),
    )

    def queued_waiters() -> int:
        with guard:
            return len(lock_waiters - {"logout"})

    with ThreadPoolExecutor(queued + 1) as pool:
        first = pool.submit(http_client.MoodleHTTP(store).get, "/pluginfile.php/0/a.pdf")
        try:
            assert in_flight.wait(5)
            calls = [
                pool.submit(http_client.MoodleHTTP(store).get, f"/pluginfile.php/{i}/a.pdf")
                for i in range(1, queued + 1)
            ]
            deadline = real_time.monotonic() + 5
            while queued_waiters() < queued and real_time.monotonic() < deadline:
                real_time.sleep(0.001)
            assert queued_waiters() == queued
            logging_out = threading.Thread(target=store.logout, name="logout")
            logging_out.start()
            while "logout" not in lock_waiters and real_time.monotonic() < deadline:
                real_time.sleep(0.001)
            assert "logout" in lock_waiters
        finally:
            release.set()
        assert first.result(timeout=5).body == b"%PDF"
        for call in calls:
            with pytest.raises(MoodleError, match="SESSION_EXPIRED|AUTH_REQUIRED"):
                _ = call.result(timeout=5)
        logging_out.join(timeout=5)
        assert not logging_out.is_alive()
    assert cookies == ["MoodleSession=sensitive"]  # only the request already in flight
    # Queued calls stopped as soon as they got the lock, without first holding it through a
    # rate-limit wait (up to 1 s each) while logout waited.
    assert rate_limit_waits == []
    with pytest.raises(MoodleError, match="AUTH_REQUIRED"):
        _ = store.load()


class TimedOutRequestWait:
    """The request lock as a logout sees it when a request stays in flight past its wait."""

    def __init__(self) -> None:
        self.waiting: threading.Event = threading.Event()
        self.runs_out: threading.Event = threading.Event()

    def __call__(self, _timeout: float) -> "TimedOutRequestWait":
        return self

    def acquire(self) -> None:
        self.waiting.set()
        assert self.runs_out.wait(5)
        raise Timeout("requests.lock")

    def release(self) -> None:
        pass


@pytest.mark.parametrize("replaced", [True, False], ids=["replacement-sign-in", "same-sign-in"])
def test_a_timed_out_logout_cannot_change_the_session_during_a_send_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend, replaced: bool
) -> None:
    # Gate review: a send checked the generation and then the logout-pending marker outside the
    # session lock. A logout whose request wait ran out could finish in between: removing an
    # older sign-in's marker after the check found it raised FileNotFoundError for a request
    # using the replacement sign-in, and removing the current session let a send go ahead.
    store = make_store(tmp_path, monkeypatch)
    request_wait = TimedOutRequestWait()
    monkeypatch.setattr(store, "requests_lock", request_wait)
    blocked = threading.Event()
    proceed = threading.Event()

    def poll(_seconds: float) -> None:
        blocked.set()  # only the logout waits for a lock here: the session lock
        assert proceed.wait(5)

    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=real_time.perf_counter, sleep=poll, time=real_time.time),
    )
    with ThreadPoolExecutor(1) as pool:
        logging_out: Future[None] | None = None
        if replaced:
            # The logout wrote its marker and waits for the request; a new sign-in replaces it.
            logging_out = pool.submit(store.logout)
            assert request_wait.waiting.wait(5)
            generation = store.begin_login()
            store.save(Session(generation=generation, verified_at=1, cookies=[]))
            between = "logout-pending"  # the logout ends after the marker was found
        else:
            generation = store.generation()
            request_wait.runs_out.set()
            between = "generation"  # the logout runs after the generation was read
        read_text = Path.read_text
        armed = [True]

        def let_the_logout_run() -> None:
            nonlocal logging_out
            armed[0] = False
            if logging_out is None:
                logging_out = pool.submit(store.logout)
            request_wait.runs_out.set()
            deadline = real_time.monotonic() + 5
            while not (blocked.is_set() or logging_out.done()):
                assert real_time.monotonic() < deadline
                real_time.sleep(0.001)

        def interleave(path: Path, encoding: str | None = None, errors: str | None = None) -> str:
            hooked = path.name == between and armed[0] and threading.current_thread() is main
            if hooked and replaced:  # before the marker it already found is read
                let_the_logout_run()
            text = read_text(path, encoding=encoding, errors=errors)
            if hooked and not replaced:  # after the generation is read
                let_the_logout_run()
            return text

        main = threading.current_thread()
        monkeypatch.setattr(Path, "read_text", interleave)
        try:
            current = store.current(generation)
            removed_during_check = logging_out is not None and logging_out.done()
        finally:
            proceed.set()
        assert logging_out is not None
        logging_out.result(timeout=5)
        assert not armed[0]
    # A check may allow a send only for a session that still existed when it answered.
    assert current is replaced or not removed_during_check
    assert not store.file("logout-pending").exists()
    assert store.current(generation) is replaced


def test_a_logout_during_a_begun_reconnect_cancels_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: beginning a reconnect removed the saved record, which logout looks for to
    # find the connection; logout then found none and the reconnect saved its session. As in
    # 0.29.1, the record stays until it is replaced, logout succeeds and ends the reconnect.
    store = make_store(tmp_path, monkeypatch)
    old = store.begin_login()
    store.save(Session(generation=old, verified_at=1, cookies=[]))
    generation = store.begin_login()
    assert store.file("session.enc").exists()
    store.logout()
    assert not store.file("session.enc").exists()
    with pytest.raises(MoodleError, match="SESSION_EXPIRED"):
        store.save(Session(generation=generation, verified_at=2, cookies=[]))


def test_a_logout_interrupted_by_a_second_reconnect_removes_the_old_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: with session A saved and reconnect B begun, a logout waiting for the request
    # lock while reconnect C began compared A's record with B's generation and left A's
    # cookies on disk, so Moodle still showed as saved after "Removed Moodle".
    store = make_store(tmp_path, monkeypatch)
    first = store.begin_login()
    store.save(Session(generation=first, verified_at=1, cookies=[]))
    store.begin_login()
    logout_queued = threading.Event()

    def poll(_seconds: float) -> None:
        logout_queued.set()
        real_time.sleep(0.001)

    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=real_time.perf_counter, sleep=poll, time=real_time.time),
    )
    with ThreadPoolExecutor(1) as pool:
        with FileLock(store.paths.file("requests.lock")):
            logging_out = pool.submit(store.logout)
            assert logout_queued.wait(5)
            latest = store.begin_login()
        logging_out.result(timeout=5)
    assert store.generation() == latest
    assert not store.file("session.enc").exists()


def test_a_reconnect_saved_while_logout_waits_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: with a request in flight, logout waited while a reconnect begun before it
    # saved and reported success; logout then deleted that session. As in 0.29.1, where
    # logout ended the reconnect at once, the reconnect's save is refused.
    store = make_store(tmp_path, monkeypatch)
    first = store.begin_login()
    store.save(Session(generation=first, verified_at=1, cookies=[]))
    logout_queued = threading.Event()

    def poll(_seconds: float) -> None:
        logout_queued.set()
        real_time.sleep(0.001)

    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=real_time.perf_counter, sleep=poll, time=real_time.time),
    )
    with ThreadPoolExecutor(1) as pool:
        with FileLock(store.paths.file("requests.lock")):
            reconnect = store.begin_login()
            logging_out = pool.submit(store.logout)
            assert logout_queued.wait(5)
            with pytest.raises(MoodleError, match="SESSION_EXPIRED"):
                # Any sign-in path's save, the CLI's included: only a request's cookie update
                # is let through.
                store.save(Session(generation=reconnect, verified_at=2, cookies=[]))
        logging_out.result(timeout=5)
    assert not store.file("session.enc").exists()


def test_a_logout_removes_an_old_session_it_cannot_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: with the keyring locked, a logout interrupted by a newer sign-in could not
    # read the saved record's generation and left the logged-out cookies on disk. A record
    # older than the newest sign-in is not that sign-in's.
    store = make_store(tmp_path, monkeypatch)
    first = store.begin_login()
    store.save(Session(generation=first, verified_at=1, cookies=[]))
    monkeypatch.setattr(store, "_saved_generation", lambda: None)
    logout_queued = threading.Event()

    def poll(_seconds: float) -> None:
        logout_queued.set()
        real_time.sleep(0.001)

    monkeypatch.setattr(
        filelock._api,
        "time",
        SimpleNamespace(perf_counter=real_time.perf_counter, sleep=poll, time=real_time.time),
    )
    with ThreadPoolExecutor(1) as pool:
        with FileLock(store.paths.file("requests.lock")):
            logging_out = pool.submit(store.logout)
            assert logout_queued.wait(5)
            real_time.sleep(0.01)
            store.begin_login()
        logging_out.result(timeout=5)
    assert not store.file("session.enc").exists()
