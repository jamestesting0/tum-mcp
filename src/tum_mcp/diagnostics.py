"""Read-only diagnostics with optional live authentication checks."""

import contextvars
import platform
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from tum_mcp import __version__
from tum_mcp.clients import CLIENTS, client_config_path, read_client_config
from tum_mcp.clients.hosts import ClientHost, client_home
from tum_mcp.clients.installs import ClientName
from tum_mcp.commands.ui import State, client_label, count
from tum_mcp.errors import CampusError
from tum_mcp.moodle.browsers import BrowserChoice, BrowserSetupError, discover_browsers, is_wsl
from tum_mcp.moodle.config import private_write
from tum_mcp.moodle.errors import MoodleError
from tum_mcp.moodle.platforms import data_root
from tum_mcp.services import ServiceChoice
from tum_mcp.settings import Account, Frozen, Preferences, Provider, config_path, data_path
from tum_mcp.skills import inspect_skills


class Check(Frozen):
    label: str
    state: State
    detail: str
    location: str | None = None


class LiveVerification(Frozen):
    checked_at: float = Field(ge=0, allow_inf_nan=False)
    succeeded: bool
    key_stamp: tuple[int, int, int, int]


def concurrently[T](calls: Sequence[Callable[[], T]]) -> list[T]:
    """Run independent checks at the same time; results keep the given order."""
    if len(calls) < 2:
        return [call() for call in calls]
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(lambda call: call(), calls))


def file_stamp(path: Path) -> tuple[int, int, int, int]:
    """Bind verification to local file identity without reading credential material."""
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def session_check(
    check: Check,
    *,
    session: Path,
    key: Path,
    live: bool | Literal["stale"],
    verify: Callable[[], None],
    verified_detail: str,
) -> Check:
    """Share timestamped live results across local status readers."""
    path = session.with_suffix(".verification.json")
    if live is not True:
        cached = None
        try:
            cached = LiveVerification.model_validate_json(path.read_bytes())
        except FileNotFoundError:
            if live is False:
                return check
        except ValidationError:
            check = check.model_copy(update={"detail": "Invalid check record; run tum-mcp doctor."})
        if cached is not None and cached.key_stamp == file_stamp(key):
            age = time.time() - cached.checked_at
            if 0 <= age < 8 * 60 * 60:
                timestamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(cached.checked_at))
                return check.model_copy(
                    update={
                        "state": State.READY if cached.succeeded else State.ACTION,
                        "detail": (
                            f"Signed in (checked {timestamp})."
                            if cached.succeeded
                            else f"Check failed at {timestamp}; run tum-mcp doctor to retry."
                        ),
                    }
                )
            check = check.model_copy(update={"detail": "Last check expired; run tum-mcp doctor."})
        if live is False:
            return check
    try:
        verify()
        result = check.model_copy(update={"state": State.READY, "detail": verified_detail})
    except (CampusError, MoodleError) as error:
        result = check.model_copy(update={"state": State.ACTION, "detail": error.message})
    cached = LiveVerification(
        checked_at=time.time(),
        succeeded=result.state == State.READY,
        key_stamp=file_stamp(key),
    )
    private_write(path, cached.model_dump_json().encode())
    return result


class DoctorReport(Frozen):
    schema_version: int = 1
    version: str = __version__
    platform: str
    services: tuple[Check, ...]
    clients: tuple[Check, ...]
    extensions: tuple[Check, ...]
    runtime: tuple[Check, ...]
    next_steps: tuple[str, ...]
    optional_steps: tuple[str, ...] = ()
    data_directory: str
    config_directory: str
    live_authentication: str
    remote_actions: str = "disabled"


def github_check(*, live: bool) -> Check:
    """Check the optional publishing prerequisite without reading credential files."""
    executable = shutil.which("gh")
    if executable is None:
        return Check(
            label="GitHub publishing",
            state=State.MISSING,
            detail="Needed only to publish a course website.",
        )
    if not live:
        return Check(
            label="GitHub publishing",
            state=State.CONFIGURED,
            location=executable,
            detail="GitHub CLI found; sign-in not checked.",
        )
    from tum_mcp.course.app.github import Account, GitHub

    try:
        account = GitHub(executable).require("user", Account)
        return Check(
            label="GitHub publishing",
            state=State.READY,
            location=executable,
            detail=f"Signed in as {account.login}; Pages access is checked when publishing.",
        )
    except CampusError as error:
        return Check(label="GitHub publishing", state=State.ACTION, detail=error.message)


class ServiceReport(Frozen):
    services: tuple[Check, ...]
    issues: tuple[Check, ...]
    needs_connection: bool


def collect_services(*, live: bool | Literal["stale"] = False) -> ServiceReport:
    """Inspect connections without runtime scans or local writes by default."""
    data = data_path()
    config = config_path()
    settings = config / "preferences.json"
    issues: list[Check] = []
    try:
        prefs = (
            Preferences.model_validate_json(settings.read_bytes())
            if settings.exists()
            else Preferences()
        )
    except (ValidationError, OSError):
        prefs = Preferences()
        issues.append(
            Check(
                label="Preferences",
                state=State.FAILED,
                detail="Invalid configuration; repair preferences.json locally.",
            )
        )
    pending: list[Callable[[], Check | tuple[Check, ...]]] = []
    moodle_root = data_root()
    moodle_session = moodle_root / "local-session/session.enc"
    moodle_key = moodle_root / "local-session/session.key"
    if moodle_session.is_file() and moodle_key.is_file():
        check = Check(
            label="Moodle",
            state=State.CONFIGURED,
            detail="Saved; not checked live.",
        )

        def verify_moodle() -> None:
            from tum_mcp.moodle.auth import SessionStore
            from tum_mcp.moodle.config import Paths
            from tum_mcp.moodle.http_client import MoodleHTTP

            MoodleHTTP(SessionStore(Paths(moodle_root), storage="file")).get("/my/courses.php")

        pending.append(
            partial(
                session_check,
                check,
                session=moodle_session,
                key=moodle_key,
                live=live,
                verify=verify_moodle,
                verified_detail="Signed in.",
            )
        )
    else:
        legacy = (moodle_root / "session.enc").is_file()
        detail = (
            "Session is in the system credential store; run tum-mcp login to move it."
            if legacy
            else "Run tum-mcp login."
        )
        check = Check(
            label="Moodle", state=State.ACTION if legacy else State.UNCONFIGURED, detail=detail
        )
        pending.append(lambda check=check: check)
    for provider in Provider:
        from tum_mcp.extensions import lecture_enabled

        if provider == Provider.TUM_LIVE and not lecture_enabled():
            continue
        accounts = [a for a in prefs.accounts if a.provider == provider]
        if not accounts:
            check = Check(
                label=ServiceChoice(provider.value).label,
                state=State.UNCONFIGURED,
                detail="Run tum-mcp login.",
            )
            pending.append(lambda check=check: check)
        for index, account in enumerate(accounts):
            label = ServiceChoice(provider.value).label + (
                f" {index + 1}" if len(accounts) > 1 else ""
            )
            path = data / "credentials/local" / f"{account.id}.enc"
            key = data / "credentials/local/session.key"
            saved = path.is_file() and key.is_file()
            state = State.CONFIGURED if saved else State.ACTION
            detail = (
                "Saved; not checked live."
                if saved
                else "Run tum-mcp login to reconnect; the old session is kept."
            )

            def verify_account(account: Account = account, provider: Provider = provider) -> None:
                from tum_mcp.artemis import Artemis
                from tum_mcp.transport import API
                from tum_mcp.tum_live import TumLive
                from tum_mcp.zulip import Zulip

                api = API(account)
                match provider:
                    case Provider.ARTEMIS:
                        Artemis(api).identity()
                    case Provider.ZULIP:
                        Zulip(api).identity()
                    case Provider.TUM_LIVE:
                        TumLive(api).identity()

            check = Check(label=label, state=state, detail=detail)
            pending.append(
                partial(
                    session_check,
                    check,
                    session=path,
                    key=key,
                    live=live,
                    verify=verify_account,
                    verified_detail="Signed in.",
                )
                if saved
                else lambda check=check: check
            )
    from tum_mcp.tumonline.diagnostics import connection_checks

    pending.append(partial(connection_checks, live=live))
    services = [
        check
        for result in concurrently(pending)
        for check in (result if isinstance(result, tuple) else (result,))
    ]
    order = {service.label: index for index, service in enumerate(ServiceChoice)}
    services.sort(key=lambda item: order.get(item.label.split(" ")[0], len(order)))
    # A missing, unsaved or failed connection asks for login; disabled or invalid ones do not.
    needs_connection = any(item.state in {State.ACTION, State.UNCONFIGURED} for item in services)
    return ServiceReport(
        services=tuple(services), issues=tuple(issues), needs_connection=needs_connection
    )


def client_check(
    name: str,
    *,
    home: Path,
    host: ClientHost = ClientHost.LOCAL,
    live: bool | None = None,
    refresh_clients: bool = False,
) -> Check:
    """Inspect one registration without creating config directories or loading secrets."""
    path = (
        config_path() / "mcp.json"
        if name == "generic" and host == ClientHost.LOCAL
        else client_config_path(name, home, host=host)
    )
    try:
        entry = read_client_config(path).mcpServers.get("tum")
        registered = isinstance(entry, dict) and (
            isinstance(entry.get("command"), str)
            and bool(entry.get("command"))
            or isinstance(entry.get("url"), str)
            and bool(entry.get("url"))
        )
        detail = (
            "Registration saved; not checked live."
            if registered
            else (
                f"Set up with tum-mcp setup --client {name}"
                + (" --host windows." if host == ClientHost.WINDOWS else ".")
            )
        )
        state = State.CONFIGURED if registered else State.UNCONFIGURED
        if registered and name == "codex":
            from tum_mcp.clients.rendering import codex_cache_note

            if note := codex_cache_note(home):
                state, detail = State.ACTION, note
        if entry is not None and not registered:
            state, detail = State.FAILED, f"Invalid tum server entry in {path}; review it."
        if registered and live is not None:
            from tum_mcp.clients.verification import inspect

            state, detail = inspect(name, home, host, live=live, refresh=refresh_clients)
    except CampusError as error:
        detail, state = error.message, State.FAILED
    except (OSError, ValueError, subprocess.TimeoutExpired):
        detail, state = (
            "Client verification could not finish; registration was not changed.",
            State.ACTION,
        )
    return Check(
        label=client_label(name, host.value),
        state=state,
        detail=detail,
        location=str(path),
    )


def available_client_checks(
    *,
    home: Path,
    host: ClientHost = ClientHost.LOCAL,
    include_generic: bool = False,
    live: bool | None = None,
    refresh_clients: bool = False,
) -> tuple[tuple[ClientName, Check], ...]:
    """Show installed clients and existing registrations; setup also offers Generic."""
    from tum_mcp.clients.discovery import client_installed

    checks = []
    if live:
        from tum_mcp.clients.verification import transport_batch

        def _run_in_context(context: contextvars.Context, client_name: ClientName) -> Check:
            return context.run(
                client_check,
                client_name,
                home=home,
                host=host,
                live=live,
                refresh_clients=refresh_clients,
            )

        with transport_batch():
            found = concurrently(
                [partial(_run_in_context, contextvars.copy_context(), name) for name in CLIENTS]
            )
    else:
        found = concurrently(
            [
                partial(
                    client_check,
                    name,
                    home=home,
                    host=host,
                    live=live,
                    refresh_clients=refresh_clients,
                )
                for name in CLIENTS
            ]
        )
    for name, check in zip(CLIENTS, found, strict=True):
        if (
            check.state != State.UNCONFIGURED
            or (include_generic and name == "generic")
            or client_installed(name, home, host)
        ):
            checks.append((name, check))
    return tuple(checks)


def _node_check() -> Check:
    node = shutil.which("node")
    node_state, node_detail = (
        State.MISSING,
        "Install Node.js 22.14 or newer.",
    )
    if node:
        try:
            result = subprocess.run(  # noqa: S603
                [node, "--version"],
                capture_output=True,
                timeout=3,
                check=False,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            version = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)\s*", result.stdout)
            if version and result.returncode == 0:
                supported = tuple(int(part) for part in version.groups()) >= (22, 14, 0)
                node_state = State.READY if supported else State.ACTION
                node_detail = (
                    version.group().strip() if supported else "Upgrade Node.js to 22.14 or newer."
                )
            else:
                node_state, node_detail = (
                    State.ACTION,
                    "Found Node.js, but its version could not be read.",
                )
        except (subprocess.SubprocessError, OSError, UnicodeError):
            node_state, node_detail = State.ACTION, "Found Node.js, but its version check failed."
    return Check(label="Node.js", state=node_state, detail=node_detail, location=node)


def _skills_check() -> Check:
    try:
        skills = inspect_skills()
        return Check(
            label="Workflow skills",
            state=State.READY,
            detail=count(len(skills), "skill"),
        )
    except CampusError as error:
        return Check(label="Workflow skills", state=State.FAILED, detail=error.message)
    except (OSError, UnicodeError):
        return Check(
            label="Workflow skills",
            state=State.FAILED,
            detail="Skill files are unreadable; review your customized skills, then rerun setup.",
        )


def _browsers_check() -> tuple[tuple[BrowserChoice, ...], BrowserSetupError | None]:
    try:
        return discover_browsers(), None
    except BrowserSetupError as error:
        return (), error


def _windows_clients_check(
    *, live: bool, refresh_clients: bool
) -> tuple[tuple[tuple[ClientName, Check], ...], Check | None]:
    try:
        profile = client_home(ClientHost.WINDOWS)
    except BrowserSetupError as error:
        return (), Check(label="Windows clients", state=State.ACTION, detail=error.message)
    return (
        available_client_checks(
            home=profile, host=ClientHost.WINDOWS, live=live, refresh_clients=refresh_clients
        ),
        None,
    )


def collect_diagnostics(
    *, live: bool = False, home: Path | None = None, refresh_clients: bool = False
) -> DoctorReport:
    from tum_mcp.extension_management import extension_rows

    base = home or Path.home()
    data = data_path()
    config = config_path()
    wsl = is_wsl()
    # Independent checks wait on network, subprocesses or filesystem scans, not on each other.
    with ThreadPoolExecutor(max_workers=8 if wsl else 7) as pool:
        services_job = pool.submit(collect_services, live=live)
        github_job = pool.submit(github_check, live=live)
        local_clients_job = pool.submit(
            available_client_checks,
            home=base,
            host=ClientHost.LOCAL,
            live=live,
            refresh_clients=refresh_clients,
        )
        windows_clients_job = (
            pool.submit(_windows_clients_check, live=live, refresh_clients=refresh_clients)
            if wsl
            else None
        )
        browsers_job = pool.submit(_browsers_check)
        node_job = pool.submit(_node_check)
        skills_job = pool.submit(_skills_check)
        extensions_job = pool.submit(extension_rows)

        connections = services_job.result()
        local_clients = local_clients_job.result()
        windows_clients, windows = (
            windows_clients_job.result() if windows_clients_job is not None else ((), None)
        )
        github = github_job.result()
        browsers, browsers_error = browsers_job.result()
        node_check = node_job.result()
        skills_check = skills_job.result()
        extensions = extensions_job.result()
    services = connections.services
    runtime = list(connections.issues)
    if windows is not None:
        runtime.append(windows)
    next_steps = []
    if connections.needs_connection:
        next_steps.append("Run tum-mcp login to sign in to the services that need it.")
    clients = [check for checks in (local_clients, windows_clients) for _, check in checks]
    if not any(item.state in {State.CONFIGURED, State.READY} for item in clients):
        next_steps.append("Run tum-mcp setup to connect a coding app.")

    runtime.append(
        Check(
            label="Python",
            state=State.READY,
            detail=platform.python_version(),
            location=sys.executable,
        )
    )
    if browsers_error is not None:
        runtime.append(Check(label="Browsers", state=State.ACTION, detail=browsers_error.message))
    else:
        runtime.append(
            Check(
                label="Browsers",
                state=State.READY if browsers else State.MISSING,
                detail=", ".join(browser.label for browser in browsers)
                if browsers
                else "Install Edge, Chrome, Brave or Chromium.",
            )
        )
        if not browsers:
            next_steps.append("Install Edge, Chrome, Brave or Chromium, then run tum-mcp login.")
        if wsl:
            runtime.append(
                Check(
                    label="WSL browser bridge",
                    state=State.INFO,
                    detail="Windows sign-in runs through private pipes; "
                    "its runtime is prepared on first use.",
                )
            )
    runtime.append(node_check)
    runtime.append(github)
    optional_steps = []
    if github.state in {State.MISSING, State.ACTION}:
        optional_steps.append(
            "To publish a course website: install GitHub CLI if needed, "
            "run gh auth login --hostname github.com, then tum-mcp doctor."
        )
    runtime.append(skills_check)
    runtime.append(
        Check(
            label="Credential storage",
            state=State.INFO,
            detail="encrypted files with an owner-only key "
            "(less protection than a system credential store).",
        )
    )

    return DoctorReport(
        platform=f"{platform.system()} {platform.machine()}",
        services=tuple(services),
        clients=tuple(clients),
        extensions=tuple(
            Check(label=label, state=state, detail=status)
            for _, label, state, _, status in extensions
        ),
        runtime=tuple(runtime),
        next_steps=tuple(dict.fromkeys(next_steps)),
        optional_steps=tuple(optional_steps),
        data_directory=str(data),
        config_directory=str(config),
        live_authentication="checked_saved_local_sessions" if live else "not_checked",
    )
