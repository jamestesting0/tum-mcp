from pathlib import Path

import pytest
from pydantic import SecretStr

from tum_mcp.credentials import Vault
from tum_mcp.errors import CampusError
from tum_mcp.moodle.auth import Cookie
from tum_mcp.tumonline.auth import ResumedSession
from tum_mcp.tumonline.identity import account_for_subject
from tum_mcp.tumonline.onboarding import begin_login, save_connection
from tum_mcp.tumonline.policy import PolicyStore, Scope

ACCOUNT = account_for_subject("synthetic-student")
COOKIE = Cookie(name="session", value="synthetic-cookie", domain="campus.tum.de")
SESSION = ResumedSession(account=ACCOUNT, token=SecretStr("synthetic-token"), cookies=(COOKIE,))


def test_onboarding_saves_only_service_cookie_and_default_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path))
    account = save_connection(SESSION, attempt=begin_login())
    assert account == ACCOUNT
    assert PolicyStore().read(account.id).allowed == frozenset({Scope.STUDIES_COURSES})
    saved = Vault().load(account)
    assert saved.cookies == (COOKIE,)
    assert b"synthetic-token" not in Vault().record_path(account).read_bytes()
    assert "synthetic-token" not in saved.model_dump_json()


def test_reconnect_preserves_revoked_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path))
    save_connection(SESSION, attempt=begin_login())
    PolicyStore().set_scope(ACCOUNT.id, Scope.STUDIES_COURSES, False)
    save_connection(SESSION, attempt=begin_login())
    assert not PolicyStore().read(ACCOUNT.id).allows(Scope.STUDIES_COURSES)


def test_missing_policy_with_existing_credential_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path))
    save_connection(SESSION, attempt=begin_login())
    (PolicyStore().root / f"{ACCOUNT.id}.json").unlink()
    with pytest.raises(CampusError, match="policy"):
        save_connection(SESSION, attempt=begin_login())


def test_connect_context_verifies_same_identity_twice_and_discards_idp_cookies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    from tum_mcp.tumonline import auth
    from tum_mcp.tumonline.onboarding import connect_context

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path))
    context = MagicMock()
    context.cookies.return_value = [
        {"name": "session", "value": "synthetic-cookie", "domain": "campus.tum.de", "secure": True},
        {"name": "identity", "value": "synthetic-idp", "domain": "login.tum.de", "secure": True},
    ]
    calls = []

    def refresh(cookies, transport=None, *, expected=None):
        calls.append((cookies, expected))
        return SESSION, None

    monkeypatch.setattr(auth, "resume_session", refresh)
    assert connect_context(context, begin_login(), settle_until=None) == ACCOUNT
    assert len(calls) == 2
    assert calls[0][0] == (COOKIE,)
    assert calls[1][1] == ACCOUNT
    assert Vault().load(ACCOUNT).cookies == (COOKIE,)


def test_connect_context_waits_for_login_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    from tum_mcp.tumonline.onboarding import connect_context

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path))
    context = MagicMock()
    context.cookies.return_value = []
    assert connect_context(context, begin_login(), settle_until=None) is None
    assert not (tmp_path / "credentials").exists()


@pytest.mark.parametrize("pending_status", [200, 204, 400])
def test_anonymous_refresh_waits_then_connects_after_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pending_status: int
) -> None:
    from unittest.mock import MagicMock

    import httpx2

    from tum_mcp.tumonline import auth
    from tum_mcp.tumonline.onboarding import connect_context

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TUM_MCP_CONFIG_DIR", str(tmp_path / "config"))
    signed_in = False
    calls = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        if request.method == "POST":
            if not signed_in:
                return httpx2.Response(pending_status)
            return httpx2.Response(201, json={"accessToken": "synthetic-token"})
        assert signed_in
        assert request.url.path == auth.PROFILE
        return httpx2.Response(
            200,
            json={
                "resource": [
                    {"content": {"desktopProfileLibDto": {"obfuscatedId": "synthetic-student"}}}
                ]
            },
        )

    original = auth.resume_session
    monkeypatch.setattr(
        auth,
        "resume_session",
        lambda cookies, **kwargs: original(cookies, httpx2.MockTransport(handler), **kwargs),
    )
    context = MagicMock()
    context.cookies.return_value = [COOKIE.model_dump()]
    attempt = begin_login()
    settle_until = float("inf") if pending_status == 400 else None
    if pending_status == 400:
        with pytest.raises(CampusError, match="unexpected response"):
            connect_context(context, attempt, settle_until=None)
        calls.clear()
    expected = "settling" if pending_status == 400 else None
    assert connect_context(context, attempt, settle_until=settle_until) == expected
    assert calls == [auth.REFRESH]
    assert PolicyStore.snapshot() == ()
    assert not Vault().record_path(ACCOUNT).exists()

    signed_in = True
    assert connect_context(context, attempt, settle_until=settle_until) == ACCOUNT
    assert calls == [auth.REFRESH, auth.REFRESH, auth.PROFILE, auth.REFRESH, auth.PROFILE]
    assert Vault().load(ACCOUNT).cookies == (COOKIE,)


def test_disconnect_invalidates_an_inflight_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.tumonline.onboarding import begin_login, disconnect

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path))
    pending = begin_login()
    disconnect(ACCOUNT)
    with pytest.raises(CampusError, match="STALE_RESULT"):
        save_connection(SESSION, attempt=pending)
    with pytest.raises(CampusError, match="AUTH_REQUIRED"):
        Vault().load(ACCOUNT)


def test_forgetting_credentials_invalidates_an_inflight_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.removal import _forget_local_credentials

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TUM_MCP_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path / "moodle"))
    pending = begin_login()
    _forget_local_credentials()
    with pytest.raises(CampusError, match="STALE_RESULT"):
        save_connection(SESSION, attempt=pending)


def test_reconnect_does_not_fetch_studies_when_scope_revoked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    import httpx2

    from tum_mcp.tumonline import auth
    from tum_mcp.tumonline.onboarding import connect_context

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TUM_MCP_CONFIG_DIR", str(tmp_path / "config"))
    save_connection(SESSION, attempt=begin_login())
    PolicyStore().set_scope(ACCOUNT.id, Scope.STUDIES_COURSES, False)
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.method == "POST":
            return httpx2.Response(201, json={"accessToken": "synthetic-token"})
        if request.url.path.endswith("/desktop/profile"):
            return httpx2.Response(
                200,
                json={
                    "resource": [
                        {"content": {"desktopProfileLibDto": {"obfuscatedId": "synthetic-student"}}}
                    ]
                },
            )
        pytest.fail("A revoked studies scope must not fetch the study chooser")

    original = auth.resume_session

    def resume(cookies, **kwargs):
        return original(cookies, httpx2.MockTransport(handler), **kwargs)

    monkeypatch.setattr(auth, "resume_session", resume)
    context = MagicMock()
    context.cookies.return_value = [
        {"name": "session", "value": "synthetic-cookie", "domain": "campus.tum.de", "secure": True}
    ]
    assert connect_context(context, begin_login(), settle_until=None) == ACCOUNT
    assert calls and not any(path.endswith("/myStudies/chooser") for path in calls)
    assert not PolicyStore().read(ACCOUNT.id).allows(Scope.STUDIES_COURSES)


def test_connect_reports_server_outage_instead_of_waiting_for_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    import httpx2

    from tum_mcp.tumonline import auth
    from tum_mcp.tumonline.onboarding import connect_context

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TUM_MCP_CONFIG_DIR", str(tmp_path / "config"))
    calls = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        return httpx2.Response(503)

    original = auth.resume_session
    monkeypatch.setattr(
        auth,
        "resume_session",
        lambda cookies, **kwargs: original(cookies, httpx2.MockTransport(handler), **kwargs),
    )
    context = MagicMock()
    context.cookies.return_value = [
        {"name": "session", "value": "synthetic-cookie", "domain": "campus.tum.de", "secure": True}
    ]
    with pytest.raises(CampusError, match="OFFLINE"):
        connect_context(context, begin_login(), settle_until=None)
    assert len(calls) == 1


def test_settling_saved_profile_still_reports_identity_errors_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    import httpx2

    from tum_mcp.tumonline import auth
    from tum_mcp.tumonline.onboarding import connect_context

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TUM_MCP_CONFIG_DIR", str(tmp_path / "config"))

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            return httpx2.Response(201, json={"accessToken": "synthetic-token"})
        return httpx2.Response(200, json={"resource": []})

    original = auth.resume_session
    monkeypatch.setattr(
        auth,
        "resume_session",
        lambda cookies, **kwargs: original(cookies, httpx2.MockTransport(handler), **kwargs),
    )
    context = MagicMock()
    context.cookies.return_value = [COOKIE.model_dump()]
    with pytest.raises(CampusError, match="identity format"):
        connect_context(context, begin_login(), settle_until=float("inf"))


def test_settling_retries_only_the_first_refresh_and_never_saves_after_a_failed_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    import httpx2

    from tum_mcp.tumonline import auth
    from tum_mcp.tumonline.onboarding import connect_context

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TUM_MCP_CONFIG_DIR", str(tmp_path / "config"))
    calls = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        if request.method == "POST":
            if calls.count(auth.REFRESH) == 2:
                return httpx2.Response(400)
            return httpx2.Response(201, json={"accessToken": "synthetic-token"})
        return httpx2.Response(
            200,
            json={
                "resource": [
                    {"content": {"desktopProfileLibDto": {"obfuscatedId": "synthetic-student"}}}
                ]
            },
        )

    original = auth.resume_session
    monkeypatch.setattr(
        auth,
        "resume_session",
        lambda cookies, **kwargs: original(cookies, httpx2.MockTransport(handler), **kwargs),
    )
    context = MagicMock()
    context.cookies.return_value = [COOKIE.model_dump()]
    with pytest.raises(CampusError, match="unexpected response"):
        connect_context(context, begin_login(), settle_until=float("inf"))
    assert calls == [auth.REFRESH, auth.PROFILE, auth.REFRESH]
    assert PolicyStore.snapshot() == ()
    assert not Vault().record_path(ACCOUNT).exists()


@pytest.mark.parametrize(("sent_at", "settles"), [(1000.0, True), (1029.0, False)])
def test_settling_deadline_is_checked_when_the_refresh_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sent_at: float, settles: bool
) -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import httpx2

    from tum_mcp.tumonline import auth, onboarding
    from tum_mcp.tumonline.onboarding import connect_context

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    now = [sent_at]
    monkeypatch.setattr(onboarding, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def handler(request: httpx2.Request) -> httpx2.Response:
        now[0] += 2
        return httpx2.Response(400)

    original = auth.resume_session
    monkeypatch.setattr(
        auth,
        "resume_session",
        lambda cookies, **kwargs: original(cookies, httpx2.MockTransport(handler), **kwargs),
    )
    context = MagicMock()
    context.cookies.return_value = [COOKIE.model_dump()]
    if settles:
        assert connect_context(context, begin_login(), settle_until=1030.0) == "settling"
    else:
        with pytest.raises(CampusError, match="unexpected response"):
            connect_context(context, begin_login(), settle_until=1030.0)
