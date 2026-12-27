"""Refresh registered clients from their last known managed content, without campus reads."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypedDict

from pydantic import ValidationError

from tum_mcp.clients import CLIENTS, client_config_path, install_clients, read_client_config
from tum_mcp.clients.hosts import ClientHost, client_home
from tum_mcp.clients.installs import ClientName, Installation, receipt_path
from tum_mcp.commands.ui import State
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.browsers import BrowserSetupError, is_wsl
from tum_mcp.settings import config_path


@dataclass(frozen=True, slots=True)
class ClientUpdate:
    client: str
    host: str
    state: Literal["updated", "needs_review", "not_registered", "skipped"]
    detail: str
    activation: State | None = None


class ClientUpdateInfo(TypedDict):
    client: str
    host: str
    state: Literal["updated", "needs_review", "not_registered", "skipped"]
    detail: str
    activation: State | None


def _needs_review(
    name: str, host: ClientHost, error: CampusError | BrowserSetupError | OSError
) -> ClientUpdate:
    match error:
        case CampusError() | BrowserSetupError():
            return ClientUpdate(name, host.value, "needs_review", error.message)
        case OSError():
            return ClientUpdate(
                name,
                host.value,
                "needs_review",
                "Client files could not be accessed; they were preserved.",
            )


class UpdateSummary(TypedDict):
    updated: int
    needs_review: int
    clients: list[ClientUpdateInfo]


def installation_targets() -> tuple[
    tuple[tuple[ClientName, ClientHost, Path], ...], list[ClientUpdate]
]:
    targets: set[tuple[ClientName, ClientHost, Path]] = set()
    results: list[ClientUpdate] = []
    directory = config_path() / "clients"
    for path in sorted(directory.glob("*.json")):
        try:
            if path.is_symlink() or path.is_junction() or path.stat().st_size > 1024 * 1024:
                raise CampusError(Code.WORKSPACE_CONFLICT, "Invalid managed installation record.")
            record = Installation.model_validate_json(path.read_bytes())
            if path != receipt_path(record.client, record.host, record.home):
                raise CampusError(Code.WORKSPACE_CONFLICT, "Installation record name is invalid.")
            if record.home != record.home.resolve():
                raise CampusError(
                    Code.WORKSPACE_CONFLICT, "Installation record does not match client."
                )
            targets.add((record.client, record.host, record.home))
        except (OSError, ValidationError, CampusError):
            results.append(
                ClientUpdate(
                    "Installation record",
                    "local",
                    "needs_review",
                    "Invalid record preserved; inspect the local clients directory.",
                )
            )
    profiles = [(ClientHost.LOCAL, Path.home().resolve())]
    if is_wsl():
        try:
            profiles.append((ClientHost.WINDOWS, client_home(ClientHost.WINDOWS).resolve()))
        except BrowserSetupError as error:
            results.append(ClientUpdate("Windows discovery", "windows", "skipped", error.message))
    for host, home in profiles:
        for name in CLIENTS:
            target = client_config_path(name, home, host=host)
            if target.exists():
                targets.add((name, host, home))
    return tuple(sorted(targets)), results


def refresh_clients() -> UpdateSummary:
    targets, results = installation_targets()
    entries: list[ClientUpdate | tuple[ClientName, ClientHost, Path]] = []
    for name, host, home in targets:
        try:
            target = client_config_path(name, home, host=host)
            current = read_client_config(target, for_update=True)
        except (CampusError, BrowserSetupError, OSError) as error:
            entries.append(_needs_review(name, host, error))
            continue
        if current.mcpServers.get("tum") is None:
            entries.append(
                ClientUpdate(name, host.value, "not_registered", "Not set up; left unchanged.")
            )
            continue
        entries.append((name, host, home))
    # The adapter preflights every managed file before applying any change.
    pending = [entry for entry in entries if not isinstance(entry, ClientUpdate)]
    installed = iter(
        install_clients([(name, home, host) for name, host, home in pending], keep_going=True)
    )
    for entry in entries:
        if isinstance(entry, ClientUpdate):
            results.append(entry)
            continue
        name, host, _ = entry
        match next(installed):
            case (activation, detail):
                results.append(ClientUpdate(name, host.value, "updated", detail, activation))
            case error:
                results.append(_needs_review(name, host, error))
    return {
        "updated": sum(item.state == "updated" for item in results),
        "needs_review": sum(
            item.state == "needs_review" or item.activation in (State.ACTION, State.FAILED)
            for item in results
        ),
        "clients": [
            ClientUpdateInfo(
                client=item.client,
                host=item.host,
                state=item.state,
                detail=item.detail,
                activation=item.activation,
            )
            for item in results
        ],
    }
