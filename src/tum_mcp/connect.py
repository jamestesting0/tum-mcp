"""Explicit local onboarding; credential values never pass through MCP arguments."""

import time
from collections.abc import Callable
from typing import Final, assert_never
from urllib.parse import urlsplit

from playwright._impl._errors import TargetClosedError
from playwright.sync_api import Error as BrowserError
from playwright.sync_api import Page, sync_playwright
from pydantic import SecretStr

from tum_mcp.artemis.models import Identity as ArtemisIdentity
from tum_mcp.credentials import Credential, Vault
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.auth import Cookie, LoginProgress, Session, SessionStore
from tum_mcp.moodle.browser_runtime import browser_driver
from tum_mcp.moodle.browsers import BrowserChoice, BrowserSetupError, discover_browsers
from tum_mcp.moodle.config import BASE_URL, Paths
from tum_mcp.parsing import decode
from tum_mcp.profile_session import login_context
from tum_mcp.services import SIGN_IN_MINUTES as SIGN_IN_MINUTES
from tum_mcp.services import ConnectionResult as ConnectionResult
from tum_mcp.services import ServiceChoice
from tum_mcp.settings import ARTEMIS, TUM_LIVE, ZULIP, Account, Provider, preferences, save_account
from tum_mcp.transport import API, MAX_RESPONSE
from tum_mcp.tum_live.wire import Identity as LiveIdentity
from tum_mcp.zulip.models import Identity as ZulipIdentity


def connect_zulip(email: str, key: SecretStr) -> Account:
    pending = Account(provider=Provider.ZULIP, origin=ZULIP, principal="pending")
    credential = Credential(account_id=pending.id, username=SecretStr(email), api_key=key)
    identity = decode(ZulipIdentity, API(pending, credential).get("/api/v1/users/me"))
    account = existing_account(pending.model_copy(update={"principal": str(identity.user_id)}))
    Vault().replace_login(account, credential.model_copy(update={"account_id": account.id}))
    save_account(account, preserve_settings=True)
    return account


def connect_artemis() -> Account:
    return connect_browser((Provider.ARTEMIS,))[0]


# Seconds after a saved profile has launched during which its restored TUMonline session
# may answer the first refresh unexpectedly.
SETTLE_SECONDS: Final = 30


SERVICE_ORIGINS: Final = {
    ServiceChoice.MOODLE: BASE_URL,
    ServiceChoice.ARTEMIS: ARTEMIS,
    ServiceChoice.ZULIP: ZULIP,
    ServiceChoice.TUMONLINE: "https://campus.tum.de/tumonline/ee/ui/ca2/app/desktop/",
    ServiceChoice.TUM_LIVE: TUM_LIVE,
}


def connect_browser(providers: tuple[Provider, ...]) -> tuple[Account, ...]:
    results = connect_services(tuple(ServiceChoice(provider.value) for provider in providers))
    return tuple(result.account for result in results if result.account is not None)


def connect_services(
    services: tuple[ServiceChoice, ...],
    on_connected: Callable[[ConnectionResult], None] | None = None,
    *,
    browser: BrowserChoice | None = None,
) -> tuple[ConnectionResult, ...]:
    return _connect_campus_services(services, on_connected, browser=browser)


def _connect_campus_services(
    services: tuple[ServiceChoice, ...],
    on_connected: Callable[[ConnectionResult], None] | None = None,
    *,
    browser: BrowserChoice | None = None,
) -> tuple[ConnectionResult, ...]:
    if not services or len(set(services)) != len(services):
        raise CampusError(Code.SCOPE_DENIED, "Select each service exactly once.")
    if ServiceChoice.TUM_LIVE in services:
        from tum_mcp.extensions import require_lecture

        require_lecture()
    available = (browser,) if browser is not None else discover_browsers()
    if not available:
        raise BrowserSetupError("Install Edge, Chrome, Brave or Chromium, then run tum-mcp login.")
    selected_browser = available[0]
    connected: dict[ServiceChoice, ConnectionResult] = {}
    attempt: str | None = None
    if ServiceChoice.TUMONLINE in services:
        from tum_mcp.tumonline.onboarding import begin_login

        attempt = begin_login()
    try:
        with browser_driver(selected_browser), sync_playwright() as playwright:
            launched: list[float] = []
            waited_for_login = False
            with login_context(
                playwright.chromium,
                selected_browser,
                on_launch=lambda: launched.append(time.monotonic()),
                manual_sign_in=lambda: waited_for_login,
            ) as context:
                settle_until = launched[0] + SETTLE_SECONDS if launched else None
                pages: dict[ServiceChoice, Page] = {}
                startup_pages = iter(context.pages)
                for service in services:
                    page = next(startup_pages, None) or context.new_page()
                    page.goto(SERVICE_ORIGINS[service], wait_until="domcontentloaded")
                    pages[service] = page
                for page in startup_pages:
                    page.close()
                deadline = time.monotonic() + SIGN_IN_MINUTES * 60
                while time.monotonic() < deadline:
                    for service in services:
                        if service in connected:
                            continue
                        if service == ServiceChoice.TUMONLINE:
                            from tum_mcp.tumonline.onboarding import connect_context

                            if attempt is None:
                                raise CampusError(
                                    Code.STALE_RESULT, "TUMonline login attempt missing."
                                )
                            account = connect_context(context, attempt, settle_until=settle_until)
                            if account == "settling":
                                for page in context.pages:
                                    url: object = page.url
                                    if isinstance(url, str) and urlsplit(url).hostname in {
                                        "login.tum.de",
                                        "idp.tum.de",
                                    }:
                                        waited_for_login = True
                                        break
                                continue
                            if account is None:
                                waited_for_login = True
                                continue
                            result = ConnectionResult(service, account)
                            connected[service] = result
                            if on_connected:
                                on_connected(result)
                            continue
                        origin = SERVICE_ORIGINS[service]
                        identity_path = {
                            ServiceChoice.MOODLE: "/my/courses.php",
                            ServiceChoice.ARTEMIS: "/api/core/public/account",
                            ServiceChoice.ZULIP: "/json/users/me",
                            ServiceChoice.TUM_LIVE: "/api/v2/users/me",
                        }[service]
                        response = context.request.get(
                            origin + identity_path, max_redirects=0, timeout=10000
                        )
                        if response.status != 200:
                            waited_for_login = True
                            continue
                        payload = response.body()
                        if len(payload) > MAX_RESPONSE:
                            raise CampusError(
                                Code.INVALID_RESPONSE, "Identity response exceeded budget."
                            )
                        if service == ServiceChoice.MOODLE and b"logout.php" not in payload:
                            waited_for_login = True
                            continue
                        if (
                            service == ServiceChoice.TUM_LIVE
                            and decode(LiveIdentity, payload).user is None
                        ):
                            waited_for_login = True
                            continue
                        allowed_hosts = {urlsplit(origin).hostname}
                        if service == ServiceChoice.MOODLE:
                            allowed_hosts.add("moodle.tum.de")
                        cookies = tuple(
                            Cookie.model_validate(item)
                            for item in context.cookies(origin)
                            if item["domain"].lstrip(".") in allowed_hosts
                        )
                        if not cookies:
                            raise CampusError(
                                Code.AUTH_REQUIRED,
                                "No service-owned session cookie was established.",
                            )
                        result = _save_connection(service, payload, cookies)
                        connected[service] = result
                        if on_connected:
                            on_connected(result)
                    if len(connected) == len(services):
                        break
                    wait_page = next(
                        (
                            pages[service]
                            for service in services
                            if service not in connected and pages[service].is_closed() is not True
                        ),
                        None,
                    ) or next(
                        (page for page in context.pages if page.is_closed() is not True),
                        None,
                    )
                    if wait_page is None:
                        raise BrowserError("The login browser closed.")
                    try:
                        wait_page.wait_for_timeout(1000)
                    except TargetClosedError:
                        if any(page.is_closed() is not True for page in context.pages):
                            continue
                        raise
                else:
                    pending = ", ".join(
                        service.label for service in services if service not in connected
                    )
                    raise CampusError(
                        Code.AUTH_REQUIRED,
                        f"Sign-in for {pending} timed out after {SIGN_IN_MINUTES} minutes. "
                        "Completed connections were saved; run tum-mcp login to retry.",
                    )
    except BrowserError:
        pending = ", ".join(service.label for service in services if service not in connected)
        if pending:
            raise CampusError(
                Code.AUTH_REQUIRED,
                f"The browser closed or could not complete sign-in for {pending}. "
                "Completed connections were saved. Run tum-mcp login to retry.",
            ) from None
    except BrowserSetupError:
        if len(connected) != len(services):
            raise
    return tuple(connected[service] for service in services)


def _save_connection(
    service: ServiceChoice, payload: bytes, cookies: tuple[Cookie, ...]
) -> ConnectionResult:
    if service == ServiceChoice.MOODLE:
        store = SessionStore(Paths.default(), storage="file")
        generation = store.begin_login()
        store.save(Session(generation=generation, cookies=list(cookies), verified_at=time.time()))
        store.set_progress(
            LoginProgress(operation_id=generation, state="connected", started_at=time.time())
        )
        return ConnectionResult(service)
    provider = Provider(service.value)
    origin = {Provider.ARTEMIS: ARTEMIS, Provider.ZULIP: ZULIP, Provider.TUM_LIVE: TUM_LIVE}[
        provider
    ]
    principal = _principal(provider, payload)
    account = existing_account(Account(provider=provider, origin=origin, principal=principal))
    credential = Credential(
        account_id=account.id, authentication="browser_session", cookies=cookies
    )
    path = {
        Provider.ARTEMIS: "/api/core/public/account",
        Provider.ZULIP: "/api/v1/users/me",
        Provider.TUM_LIVE: "/api/v2/users/me",
    }[provider]
    verification = API(account, credential).get(path)
    verified = _principal(provider, verification)
    if verified != principal:
        raise CampusError(Code.SCOPE_DENIED, "Identity changed during connection.")
    Vault().replace_login(account, credential)
    save_account(account, preserve_settings=True)
    return ConnectionResult(service, account)


def _principal(provider: Provider, payload: bytes) -> str:
    match provider:
        case Provider.ARTEMIS:
            return str(decode(ArtemisIdentity, payload).id)
        case Provider.ZULIP:
            return str(decode(ZulipIdentity, payload).user_id)
        case Provider.TUM_LIVE:
            identity = decode(LiveIdentity, payload)
            if identity.user is None:
                raise CampusError(Code.AUTH_REQUIRED, "Complete TUM-Live sign-in.")
            return str(identity.user.id)
        case unreachable:
            assert_never(unreachable)


def existing_account(candidate: Account) -> Account:
    """Keep saved preferences only when provider, instance and principal match exactly."""
    return next(
        (account for account in preferences().accounts if account.id == candidate.id), candidate
    )
