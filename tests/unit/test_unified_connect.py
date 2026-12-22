import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import httpx2
import pytest

from tum_mcp import browser_profiles, connect
from tum_mcp.connect import ServiceChoice
from tum_mcp.credentials import Credential, Vault
from tum_mcp.errors import CampusError
from tum_mcp.moodle import auth
from tum_mcp.moodle.auth import SessionStore
from tum_mcp.moodle.browsers import BrowserChoice
from tum_mcp.moodle.config import BASE_URL, Paths
from tum_mcp.settings import ARTEMIS, TUM_LIVE, ZULIP, Account, Provider, preferences, save_account
from tum_mcp.transport import API


@pytest.mark.parametrize(
    "selected",
    [
        (ServiceChoice.MOODLE,),
        (ServiceChoice.ARTEMIS,),
        (ServiceChoice.ZULIP,),
        (ServiceChoice.TUMONLINE,),
        (ServiceChoice.TUM_LIVE,),
        (ServiceChoice.MOODLE, ServiceChoice.ZULIP),
        tuple(ServiceChoice),
    ],
)
def test_only_selected_tabs_open_and_all_sessions_use_local_files(
    selected: tuple[ServiceChoice, ...],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lecture_extension: Path,
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path / "moodle"))
    monkeypatch.setattr(auth, "system_keyring", lambda: pytest.fail("No native-store reads"))
    manager = MagicMock()
    engine = manager.return_value.__enter__.return_value.chromium
    context = engine.launch_persistent_context.return_value
    payloads = {
        BASE_URL + "/my/courses.php": b'<a href="logout.php">Logout</a>',
        ARTEMIS + "/api/core/public/account": b'{"id":7,"login":"fixture"}',
        ZULIP + "/json/users/me": b'{"user_id":8,"email":"fixture@example.invalid"}',
        TUM_LIVE + "/api/v2/users/me": b'{"user":{"id":9}}',
    }

    def browser_get(url: str, **kwargs: object) -> MagicMock:
        assert kwargs == {"max_redirects": 0, "timeout": 10000}
        response = MagicMock(status=200)
        response.body.return_value = payloads[url]
        return response

    context.request.get.side_effect = browser_get
    context.cookies.side_effect = lambda origin: [
        {"name": "session", "value": "synthetic-only", "domain": urlsplit(origin).hostname},
        {"name": "idp", "value": "never-retain", "domain": ".tum.de"},
    ]
    monkeypatch.setattr(connect, "sync_playwright", manager)

    def api(account: Account, credential: Credential) -> API:
        return API(
            account,
            credential,
            httpx2.MockTransport(
                lambda request: httpx2.Response(200, content=payloads[str(request.url)])
            ),
        )

    monkeypatch.setattr(connect, "API", api)
    from tum_mcp.tumonline import onboarding
    from tum_mcp.tumonline.identity import account_for_subject

    def connect_tumonline(context, attempt, *, settle_until):
        assert settle_until is None
        account = account_for_subject("synthetic")
        cookie = auth.Cookie(name="session", value="synthetic-only", domain="campus.tum.de")
        Vault().save(account, Credential(account_id=account.id, cookies=(cookie,)))
        return account

    monkeypatch.setattr(onboarding, "connect_context", connect_tumonline)
    completed = []
    results = connect.connect_services(
        selected, on_connected=completed.append, browser=BrowserChoice("Synthetic", "unused")
    )
    origins = {
        ServiceChoice.MOODLE: BASE_URL,
        ServiceChoice.ARTEMIS: ARTEMIS,
        ServiceChoice.ZULIP: ZULIP,
        ServiceChoice.TUMONLINE: "https://campus.tum.de/tumonline/ee/ui/ca2/app/desktop/",
        ServiceChoice.TUM_LIVE: TUM_LIVE,
    }
    assert context.new_page.call_count == len(selected)
    assert context.new_page.return_value.goto.call_args_list == [
        ((origins[service],), {"wait_until": "domcontentloaded"}) for service in selected
    ]
    assert tuple(result.service for result in results) == selected
    assert completed == list(results)
    context.close.assert_called_once()
    for result in results:
        if result.account:
            cookies = Vault().load(result.account).cookies
        else:
            cookies = SessionStore(Paths.default(), storage="file").load().cookies
        assert len(cookies) == 1 and cookies[0].value == "synthetic-only"


@pytest.mark.parametrize("selected", [(), (ServiceChoice.MOODLE, ServiceChoice.MOODLE)])
def test_invalid_selection_cannot_launch_a_browser(
    selected: tuple[ServiceChoice, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connect, "sync_playwright", lambda: pytest.fail("No browser"))
    with pytest.raises(CampusError, match="exactly once"):
        connect.connect_services(selected)


@pytest.mark.parametrize("browser_closed", [False, True])
def test_pending_sign_in_failure_names_the_service_and_preserves_completed_connections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser_closed: bool
) -> None:
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path))
    manager = MagicMock()
    engine = manager.return_value.__enter__.return_value.chromium
    context = engine.launch_persistent_context.return_value
    success = MagicMock(status=200)
    success.body.return_value = b"logout.php"
    context.request.get.side_effect = [success, MagicMock(status=401)]
    context.cookies.return_value = [
        {"name": "session", "value": "synthetic-only", "domain": "www.moodle.tum.de"}
    ]
    ticks = iter((0, 1, 601))
    monkeypatch.setattr(connect, "time", SimpleNamespace(monotonic=ticks.__next__, time=time.time))
    monkeypatch.setattr(connect, "sync_playwright", manager)
    if browser_closed:
        context.new_page.return_value.wait_for_timeout.side_effect = connect.BrowserError("closed")
    with pytest.raises(CampusError, match="Zulip") as failure:
        connect.connect_services(
            (ServiceChoice.MOODLE, ServiceChoice.ZULIP),
            browser=BrowserChoice("Synthetic", "unused"),
        )
    assert "Moodle" not in failure.value.message
    assert "completed connections were saved" in failure.value.message.lower()
    assert SessionStore(Paths.default(), storage="file").load().cookies[0].value == "synthetic-only"
    context.close.assert_called_once()


@pytest.mark.parametrize("saved", [False, True])
def test_browser_closing_during_cleanup_keeps_successful_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, saved: bool
) -> None:
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path))
    manager = MagicMock()
    engine = manager.return_value.__enter__.return_value.chromium
    context = engine.launch_persistent_context.return_value
    context.request.get.return_value = MagicMock(status=200, **{"body.return_value": b"logout.php"})
    context.cookies.return_value = [
        {"name": "session", "value": "synthetic-only", "domain": "www.moodle.tum.de"}
    ]
    context.close.side_effect = connect.BrowserError("closed")
    choice = BrowserChoice("Synthetic", "unused")
    if saved:
        choice = browser_profiles.create_profile(choice, "Study")
        context.browser.is_connected.return_value = True
    monkeypatch.setattr(connect, "sync_playwright", manager)

    (completed,) = connect.connect_services((ServiceChoice.MOODLE,), browser=choice)

    assert completed.service == ServiceChoice.MOODLE
    assert SessionStore(Paths.default(), storage="file").load().cookies[0].value == "synthetic-only"


@pytest.mark.parametrize("manual", [False, True])
def test_only_manual_saved_login_waits_for_the_user_to_close_the_window(
    monkeypatch: pytest.MonkeyPatch,
    manual: bool,
) -> None:
    from tum_mcp.profile_cookies import cookie_file

    choice = browser_profiles.create_profile(BrowserChoice("Synthetic", "unused"), "Study")
    manager = MagicMock()
    engine = manager.return_value.__enter__.return_value.chromium
    context = engine.launch_persistent_context.return_value
    page = MagicMock()
    context.pages = [page]
    success = MagicMock(status=200, **{"body.return_value": b"logout.php"})
    context.request.get.side_effect = [MagicMock(status=401), success] if manual else [success]
    context.cookies.return_value = [
        {"name": "session", "value": "synthetic-only", "domain": "www.moodle.tum.de"}
    ]
    monkeypatch.setattr(connect, "sync_playwright", manager)
    closed_by_user = []

    def finish_save(event: str, *, timeout: float) -> None:
        assert event == "close" and timeout == 0
        assert cookie_file(choice.profile).exists()
        context.close.assert_not_called()
        assert completed == [ServiceChoice.MOODLE]
        context.pages = []
        context.browser.is_connected.return_value = False
        closed_by_user.append(True)

    page.wait_for_event.side_effect = finish_save
    completed = []
    (result,) = connect.connect_services(
        (ServiceChoice.MOODLE,),
        browser=choice,
        on_connected=lambda connection: completed.append(connection.service),
    )
    assert result.service == ServiceChoice.MOODLE
    assert closed_by_user == ([True] if manual else [])
    context.close.assert_called_once()


def test_reconnect_preserves_settings_changed_during_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path))
    original = Account(
        provider=Provider.ARTEMIS, origin=ARTEMIS, principal="7", workspace_writes=True
    )
    save_account(original)
    stale = preferences().accounts[0]
    save_account(stale.model_copy(update={"workspace_writes": False}))
    revision = preferences().accounts[0].scope_revision
    save_account(stale, preserve_settings=True)
    current = preferences().accounts[0]
    assert not current.workspace_writes and current.scope_revision == revision
    assert "synthetic" not in json.dumps(current.model_dump(mode="json"))


@pytest.mark.parametrize("launch", [0.0, 28.0])
def test_slow_saved_profile_launch_keeps_the_full_settling_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launch: float
) -> None:
    from tum_mcp.tumonline import auth as tumonline_auth
    from tum_mcp.tumonline import onboarding

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    now = [1000.0]

    def advance(seconds: float) -> None:
        now[0] += seconds

    clock = SimpleNamespace(monotonic=lambda: now[0], time=time.time)
    monkeypatch.setattr(connect, "time", clock)
    monkeypatch.setattr(onboarding, "time", clock)
    manager = MagicMock()
    engine = manager.return_value.__enter__.return_value.chromium
    context = MagicMock()
    page = MagicMock()
    context.pages = [page]
    context.cookies.return_value = [
        {"name": "session", "value": "synthetic-only", "domain": "campus.tum.de", "secure": True}
    ]
    page.wait_for_event.side_effect = AssertionError("An automatic refresh must close on its own")
    page.goto.side_effect = lambda *args, **kwargs: advance(3)
    page.wait_for_timeout.side_effect = lambda milliseconds: advance(milliseconds / 1000)

    def launched(**kwargs: object) -> MagicMock:
        advance(launch)
        return context

    engine.launch_persistent_context.side_effect = launched
    monkeypatch.setattr(connect, "sync_playwright", manager)
    refreshes = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            refreshes.append(now[0])
            if len(refreshes) == 1:
                return httpx2.Response(400)
            return httpx2.Response(201, json={"accessToken": "synthetic-token"})
        return httpx2.Response(
            200,
            json={
                "resource": [{"content": {"desktopProfileLibDto": {"obfuscatedId": "synthetic"}}}]
            },
        )

    original = tumonline_auth.resume_session
    monkeypatch.setattr(
        tumonline_auth,
        "resume_session",
        lambda cookies, **kwargs: original(cookies, httpx2.MockTransport(handler), **kwargs),
    )
    saved = browser_profiles.create_profile(BrowserChoice("Synthetic", "unused"), "TUM")
    (result,) = connect.connect_services((ServiceChoice.TUMONLINE,), browser=saved)
    assert result.service == ServiceChoice.TUMONLINE and result.account is not None
    assert refreshes[0] == 1000 + launch + 3
    context.close.assert_called_once()


def test_tumonline_manual_login_during_settling_waits_for_window_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.tumonline import onboarding
    from tum_mcp.tumonline.identity import account_for_subject

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    saved = browser_profiles.create_profile(BrowserChoice("Synthetic", "unused"), "TUM")
    manager = MagicMock()
    engine = manager.return_value.__enter__.return_value.chromium
    context = engine.launch_persistent_context.return_value
    page = MagicMock()
    page.url = "https://login.tum.de/idp/profile/oidc/authorize"
    context.pages = [page]
    context.cookies.return_value = []
    monkeypatch.setattr(connect, "sync_playwright", manager)
    account = account_for_subject("synthetic")
    monkeypatch.setattr(
        onboarding,
        "connect_context",
        MagicMock(side_effect=["settling", account]),
    )
    waited = []

    def close_window(event: str, *, timeout: float) -> None:
        assert event == "close" and timeout == 0
        waited.append(True)
        context.pages = []

    page.wait_for_event.side_effect = close_window
    (result,) = connect.connect_services((ServiceChoice.TUMONLINE,), browser=saved)
    assert result.account == account
    assert waited == [True]
    context.close.assert_called_once()


def test_wait_for_windows_to_close_continues_after_a_raced_tab_close() -> None:
    from playwright._impl._errors import TargetClosedError

    from tum_mcp.profile_session import _wait_for_windows_to_close

    context = MagicMock()
    context.browser.is_connected.return_value = True
    first, second = MagicMock(), MagicMock()
    context.pages = [first, second]
    closed: list[str] = []

    def first_raced(event: str, *, timeout: float) -> None:
        context.pages = [second]
        raise TargetClosedError("Target page closed")

    def second_close(event: str, *, timeout: float) -> None:
        assert event == "close" and timeout == 0
        closed.append("second")
        context.pages = []

    first.wait_for_event.side_effect = first_raced
    second.wait_for_event.side_effect = second_close
    _wait_for_windows_to_close(context)
    assert closed == ["second"]


def test_closing_a_completed_service_tab_keeps_waiting_for_remaining_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright._impl._errors import TargetClosedError

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path / "moodle"))
    manager = MagicMock()
    engine = manager.return_value.__enter__.return_value.chromium
    context = engine.launch_persistent_context.return_value
    moodle_page, zulip_page, extra_page = MagicMock(), MagicMock(), MagicMock()
    for page in (moodle_page, zulip_page, extra_page):
        page.is_closed.return_value = False
    context.pages = [moodle_page, zulip_page]
    moodle_ok = MagicMock(status=200, **{"body.return_value": b"logout.php"})
    zulip_payload = b'{"user_id":8,"email":"fixture@example.invalid"}'
    zulip_ok = MagicMock(status=200, **{"body.return_value": zulip_payload})
    context.request.get.side_effect = [
        moodle_ok,
        MagicMock(status=401),
        MagicMock(status=401),
        zulip_ok,
    ]
    context.cookies.side_effect = lambda origin: [
        {"name": "session", "value": "synthetic-only", "domain": urlsplit(origin).hostname}
    ]
    monkeypatch.setattr(connect, "sync_playwright", manager)
    monkeypatch.setattr(
        connect,
        "API",
        lambda account, credential: API(
            account,
            credential,
            httpx2.MockTransport(lambda _request: httpx2.Response(200, content=zulip_payload)),
        ),
    )

    def on_connected(result: connect.ConnectionResult) -> None:
        if result.service == ServiceChoice.MOODLE:
            moodle_page.is_closed.return_value = True
            moodle_page.wait_for_timeout.side_effect = TargetClosedError("Target page closed")
            context.pages = [zulip_page, extra_page]

    def close_zulip_during_wait(_ms: float) -> None:
        zulip_page.is_closed.return_value = True
        context.pages = [extra_page]
        raise TargetClosedError("Target page closed")

    zulip_page.wait_for_timeout.side_effect = close_zulip_during_wait

    results = connect.connect_services(
        (ServiceChoice.MOODLE, ServiceChoice.ZULIP),
        on_connected=on_connected,
        browser=BrowserChoice("Synthetic", "unused"),
    )
    assert [result.service for result in results] == [ServiceChoice.MOODLE, ServiceChoice.ZULIP]
    moodle_page.wait_for_timeout.assert_not_called()
    zulip_page.wait_for_timeout.assert_called_once_with(1000)
    extra_page.wait_for_timeout.assert_called_once_with(1000)


def test_closing_all_tabs_reports_pending_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path / "moodle"))
    manager = MagicMock()
    engine = manager.return_value.__enter__.return_value.chromium
    context = engine.launch_persistent_context.return_value
    moodle_page, zulip_page = MagicMock(), MagicMock()
    moodle_page.is_closed.return_value = False
    zulip_page.is_closed.return_value = False
    context.pages = [moodle_page, zulip_page]
    moodle_ok = MagicMock(status=200, **{"body.return_value": b"logout.php"})
    context.request.get.side_effect = [moodle_ok, MagicMock(status=401)]
    context.cookies.return_value = [
        {"name": "session", "value": "synthetic-only", "domain": "www.moodle.tum.de"}
    ]
    monkeypatch.setattr(connect, "sync_playwright", manager)

    def close_everything(_result: connect.ConnectionResult) -> None:
        moodle_page.is_closed.return_value = True
        zulip_page.is_closed.return_value = True
        context.pages = []

    with pytest.raises(CampusError, match="Zulip"):
        connect.connect_services(
            (ServiceChoice.MOODLE, ServiceChoice.ZULIP),
            on_connected=close_everything,
            browser=BrowserChoice("Synthetic", "unused"),
        )
    assert SessionStore(Paths.default(), storage="file").load().cookies[0].value == "synthetic-only"
