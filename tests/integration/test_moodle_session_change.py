"""A Moodle tool call keeps the sign-in it started with for every request it makes."""

import httpx2
import pytest
from httpx2 import Client as RealClient
from moodle_semester_fixture import MoodleSite, moodle_site

from tum_mcp.moodle import auth
from tum_mcp.moodle.auth import Cookie, Session, SessionStore
from tum_mcp.moodle.config import Paths
from tum_mcp.moodle.errors import MoodleError
from tum_mcp.moodle.service import Service

__all__ = ["moodle_site"]


def test_refresh_sends_nothing_with_a_sign_in_that_replaced_its_own(
    moodle_site: MoodleSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Gate review: each request read the sign-in current at that moment, and refresh records a
    # failed item and moves on, so after a logout and new sign-in mid-call the remaining items
    # were fetched with the replacement session's cookies and stored in the library.
    service = Service()
    store = SessionStore(Paths.default())
    # The sign-in happens on the thread holding the request lock, so logout cannot take that
    # lock and invalidates the session anyway, like a logout whose wait for it ran out.
    monkeypatch.setattr(auth, "LOGOUT_REQUEST_WAIT", 0.05)
    sent: list[str] = []
    signed_in_again: list[bool] = []
    domain = "www.moodle.tum.de"

    def respond(request: httpx2.Request) -> httpx2.Response:
        sent.append(request.headers.get("cookie", ""))
        response = moodle_site.respond(request)
        if len(moodle_site.course_reads) == 2 and not signed_in_again:
            # The first refreshed item's access check is in flight: the user signs in again.
            store.logout()
            store.save(
                Session(
                    generation=store.begin_login(),
                    verified_at=0,
                    cookies=[Cookie(name="MoodleSession", value="replacement", domain=domain)],
                )
            )
            signed_in_again.append(True)
        return response

    # The fixture already replaced httpx2.Client, so wrap the real one with this transport.
    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: RealClient(transport=httpx2.MockTransport(respond), **kwargs),
    )
    with pytest.raises(MoodleError, match="SESSION_EXPIRED"):
        _ = service.refresh(1, "all", 0, 10)
    assert len(sent) == 2  # the course listing and the first item's access check only
    assert not [cookie for cookie in sent if "replacement" in cookie]
