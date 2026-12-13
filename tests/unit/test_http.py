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


def test_logout_runs_while_queued_calls_hold_every_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: Moodle calls queued for the request lock wait up to 600 s on the server's
    # worker threads; with all of them taken, moodle_logout could not run until the queue
    # drained. Logout runs on the event loop instead.
    import anyio
    import anyio.to_thread

    from tum_mcp.moodle import server

    store = make_store(tmp_path, monkeypatch)
    monkeypatch.setattr(Paths, "default", classmethod(lambda cls: Paths(tmp_path)))

    async def scenario() -> None:
        limiter = anyio.to_thread.current_default_thread_limiter()
        held = [object() for _ in range(int(limiter.total_tokens))]
        for borrower in held:
            await limiter.acquire_on_behalf_of(borrower)
        try:
            with anyio.fail_after(5):
                await server.server.call_tool("moodle_logout", {})
        finally:
            for borrower in held:
                limiter.release_on_behalf_of(borrower)

    anyio.run(scenario)
    assert not store.file("session.enc").exists()


def test_a_logout_waiting_for_the_session_lock_leaves_the_server_responsive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: run on the event loop, logout's wait for the session lock froze the whole
    # MCP server, so tools/list hung until the lock was released.
    import anyio

    from tum_mcp.moodle import server

    store = make_store(tmp_path, monkeypatch)
    monkeypatch.setattr(Paths, "default", classmethod(lambda cls: Paths(tmp_path)))
    holding = threading.Event()
    release = threading.Event()

    def hold() -> None:
        with store.lock:
            holding.set()
            assert release.wait(10)

    async def scenario() -> None:
        async with anyio.create_task_group() as group:
            group.start_soon(server.server.call_tool, "moodle_logout", {})
            await anyio.sleep(0.05)
            with anyio.fail_after(5):
                assert await server.server.list_tools()
            release.set()

    with ThreadPoolExecutor(1) as pool:
        holder = pool.submit(hold)
        assert holding.wait(5)
        try:
            anyio.run(scenario)
        finally:
            release.set()
        holder.result(timeout=5)
    assert not store.file("session.enc").exists()


def test_logout_opens_its_store_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    # Gate review: the tool opened its SessionStore on the event loop, and on Windows securing
    # the folder can wait seconds for PowerShell, so tools/list waited too.
    import anyio

    from tum_mcp.moodle import server

    store = make_store(tmp_path, monkeypatch)
    monkeypatch.setattr(Paths, "default", classmethod(lambda cls: Paths(tmp_path)))
    opening = threading.Event()
    release = threading.Event()
    real_store = server.SessionStore

    def slow_store(paths: Paths) -> SessionStore:
        opening.set()
        assert release.wait(10)
        return real_store(paths)

    monkeypatch.setattr(server, "SessionStore", slow_store)

    async def scenario() -> None:
        async with anyio.create_task_group() as group:
            group.start_soon(server.server.call_tool, "moodle_logout", {})
            await anyio.to_thread.run_sync(opening.wait, 5)
            with anyio.fail_after(5):
                assert await server.server.list_tools()
            release.set()

    try:
        anyio.run(scenario)
    finally:
        release.set()
    assert not store.file("session.enc").exists()


def test_concurrent_logouts_run_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    # Gate review: each call made its own one-thread limiter, so two logouts opened their
    # stores at once on two threads.
    import anyio

    from tum_mcp.moodle import server

    running = []
    overlap = []

    def logout() -> None:
        running.append(1)
        overlap.append(len(running))
        real_time.sleep(0.05)
        running.pop()

    monkeypatch.setattr(server, "_logout", logout)

    async def scenario() -> None:
        async with anyio.create_task_group() as group:
            for _ in range(3):
                group.start_soon(server.server.call_tool, "moodle_logout", {})

    anyio.run(scenario)
    assert overlap == [1, 1, 1]


def test_unchanged_cookies_skip_session_save_but_still_check_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    store = make_store(tmp_path, monkeypatch)
    saves = 0
    real_save = store.save

    def count_save(session: Session) -> None:
        nonlocal saves
        saves += 1
        real_save(session)

    monkeypatch.setattr(store, "save", count_save)
    monkeypatch.setattr(http_client.MoodleHTTP, "_rate_limit", lambda self: None)
    logout_on_response = False

    def handler(request: httpx2.Request) -> httpx2.Response:
        if logout_on_response:
            store.logout()
        return pdf(request)

    serve(monkeypatch, handler)
    http = http_client.MoodleHTTP(store)
    assert http.get("/pluginfile.php/1/a.pdf").body == b"%PDF"
    assert saves == 0

    logout_on_response = True
    with pytest.raises(MoodleError, match="SESSION_EXPIRED"):
        http.get("/pluginfile.php/1/a.pdf")


def test_sesskey_cache_reuses_key_and_retries_once_on_stale_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    store = make_store(tmp_path, monkeypatch)
    monkeypatch.setattr(http_client.MoodleHTTP, "_rate_limit", lambda self: None)
    courses_fetches = 0
    active_key = "first-key"

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal courses_fetches
        if request.url.path == "/my/courses.php":
            courses_fetches += 1
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=f'<script>{{"sesskey":"{active_key}"}}</script>',
            )
        if request.url.params.get("sesskey") != active_key:
            return httpx2.Response(200, json=[{"error": True}])
        return httpx2.Response(200, json=[{"data": {"courses": [], "nextoffset": 0}}])

    serve(monkeypatch, handler)
    args = {"classification": "allincludinghidden", "limit": 10, "offset": 0, "sort": "fullname"}
    method = "core_course_get_enrolled_courses_by_timeline_classification"
    assert http_client.MoodleHTTP(store).read_api(method, args) == {"courses": [], "nextoffset": 0}
    assert courses_fetches == 1
    # A second MoodleHTTP instance reuses the cached sesskey without fetching /my/courses.php.
    assert http_client.MoodleHTTP(store).read_api(method, args) == {"courses": [], "nextoffset": 0}
    assert courses_fetches == 1
    # Rotating the server sesskey evicts the cached entry and succeeds on single retry.
    active_key = "rotated-key"
    assert http_client.MoodleHTTP(store).read_api(method, args) == {"courses": [], "nextoffset": 0}
    assert courses_fetches == 2


def test_conditional_get_returns_not_modified_and_rejects_unsolicited_304(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    store = make_store(tmp_path, monkeypatch)
    monkeypatch.setattr(http_client.MoodleHTTP, "_rate_limit", lambda self: None)
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_headers.append(dict(request.headers))
        return httpx2.Response(304, headers={"ETag": '"v1"', "Last-Modified": "Mon, 01 Jan 2026"})

    serve(monkeypatch, handler)
    http = http_client.MoodleHTTP(store)
    result = http.get("/pluginfile.php/1/a.pdf", etag='"v1"', modified="Mon, 01 Jan 2026")
    assert result.not_modified is True
    assert result.body == b""
    assert seen_headers[0]["if-none-match"] == '"v1"'
    assert seen_headers[0]["if-modified-since"] == "Mon, 01 Jan 2026"
    with pytest.raises(MoodleError, match="OFFLINE"):
        http.get("/pluginfile.php/1/a.pdf")


def test_corrupt_rate_limit_file_and_invalid_api_json_are_handled_gracefully(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: KeyringBackend
) -> None:
    store = make_store(tmp_path, monkeypatch)
    store.paths.file("last-request").write_text("corrupt-timestamp", encoding="utf-8")

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/my/courses.php":
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/html"},
                text='<script>{"sesskey":"k1"}</script>',
            )
        return httpx2.Response(
            200, headers={"Content-Type": "application/json"}, content=b"not-json"
        )

    serve(monkeypatch, handler)
    http = http_client.MoodleHTTP(store)
    http._rate_limit()
    with pytest.raises(MoodleError, match="RESOURCE_UNSUPPORTED"):
        http.read_api(
            "core_course_get_enrolled_courses_by_timeline_classification",
            {"classification": "allincludinghidden", "limit": 10, "offset": 0, "sort": "fullname"},
        )
