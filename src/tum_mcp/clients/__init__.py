"""Conflict-safe activation of rendered client files, backed by ownership receipts."""

import hashlib
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from filelock import FileLock
from pydantic import TypeAdapter, ValidationError

from tum_mcp import __version__
from tum_mcp.clients import hook_config
from tum_mcp.clients.config import CLIENTS as CLIENTS
from tum_mcp.clients.config import ClientConfiguration, Marketplace
from tum_mcp.clients.config import client_config_path as client_config_path
from tum_mcp.clients.config import read_client_config as read_client_config
from tum_mcp.clients.hosts import ClientHost, client_home, client_launch
from tum_mcp.clients.installs import (
    ClientName,
    Installation,
    Write,
    commit_writes,
    load_receipt,
    managed_writes,
    prune_removed_folders,
    read_owned_file,
    receipt_path,
    require_supported_version,
)
from tum_mcp.clients.rendering import rendered_client
from tum_mcp.clients.rendering import same_tree as same_tree
from tum_mcp.commands.ui import State, client_label
from tum_mcp.errors import CampusError, Code
from tum_mcp.extension_selection import ExtensionSelection
from tum_mcp.moodle.browsers import BrowserSetupError
from tum_mcp.settings import config_dir, data_path
from tum_mcp.skills import LEGACY_SKILLS, inspect_skills

type Installed = tuple[State, str] | CampusError | BrowserSetupError | OSError


def install_client(
    name: str,
    home: Path | None = None,
    *,
    host: ClientHost = ClientHost.LOCAL,
    announce: bool = True,
) -> tuple[State, str]:
    (result,) = install_clients(((name, home, host),), keep_going=False)
    if isinstance(result, Exception):
        raise result
    state, messages = result
    if announce:
        print(f"{client_label(name)}: {state.label}. {messages}")
    return state, messages


def install_clients(
    targets: Sequence[tuple[str, Path | None, ClientHost]], *, keep_going: bool
) -> list[Installed]:
    """Write and activate each client in order under the install lock, then verify them at once.

    A failed client is returned as its error; without keep_going it also ends the batch, so
    the result is shorter than the targets.
    """
    from tum_mcp.clients.verification import Activation, setup_activation, setup_check

    results: list[Installed] = []
    written: list[tuple[int, ClientName, Path, ClientHost, Activation]] = []
    with FileLock(str(config_dir() / "client-install.lock")):
        for name, home, host in targets:
            try:
                selected, base, messages = _write_client(name, home, host)
            except (CampusError, BrowserSetupError, OSError) as error:
                results.append(error)
                if not keep_going:
                    break
                continue
            if selected != "generic":
                activation = setup_activation(selected, base, host)
                written.append((len(results), selected, base, host, activation))
            results.append((State.CONFIGURED, messages))
        # Only read-only checks overlap: each reads its own client and starts its own processes.
        with ThreadPoolExecutor(max_workers=max(1, len(written))) as pool:
            checks = pool.map(lambda item: setup_check(*item[1:]), written)
            for (index, *_), check in zip(written, checks, strict=True):
                results[index] = check
    return results


def _write_client(name: str, home: Path | None, host: ClientHost) -> tuple[ClientName, Path, str]:
    try:
        selected = TypeAdapter(ClientName).validate_python(name)
    except ValidationError:
        raise CampusError(Code.CAPABILITY_UNSUPPORTED, "Choose a supported MCP client.") from None
    if (data_path() / "runtime-removal.pending").exists():
        raise CampusError(
            Code.ACTION_REQUIRED, "Runtime removal is pending; rerun npm setup to recover."
        )
    base = client_home(host, home).resolve()
    writes, removed, messages = prepare_client(selected, base, host=host, extensions=None)
    commit_writes(writes)
    prune_removed_folders(base, removed)
    return selected, base, messages


def prepare_client(
    selected: ClientName,
    base: Path,
    *,
    host: ClientHost,
    extensions: ExtensionSelection | None,
) -> tuple[tuple[Write, ...], tuple[str, ...], str]:
    """Plan client changes without locking or mutating the target profile."""
    base = base.resolve()
    launch = client_launch(host)
    if selected == "codex" and any(
        (base / ".agents/skills" / item["name"]).exists()
        for item in [
            *inspect_skills(extensions=extensions),
            *({"name": name} for name in LEGACY_SKILLS),
        ]
    ):
        raise CampusError(Code.WORKSPACE_CONFLICT, "Duplicate global campus skill; review it.")
    desired, server, catalog, messages = rendered_client(
        selected, launch, host, extensions=extensions
    )
    hook_files, hooks = hook_config.render(selected, base, launch, host=host)
    desired.update(hook_files)
    target = client_config_path(selected, base, host=host)
    target_root = base if target.is_relative_to(base) else config_dir().resolve()
    before = read_owned_file(target, target_root)
    config = read_client_config(target, for_update=True)
    existing = config.mcpServers.get("tum")
    previous = load_receipt(selected, host, base)
    if previous is not None:
        require_supported_version(previous, __version__)
    if previous is None and existing is not None:
        from tum_mcp.clients.legacy import legacy_installation

        previous = legacy_installation(selected, host, base, existing, server)
    if (
        existing is not None
        and existing != server
        and (previous is None or existing != previous.server)
    ):
        raise CampusError(Code.WORKSPACE_CONFLICT, "A customized MCP entry was preserved.")
    writes = list(managed_writes(base, desired, previous))
    writes.extend(hook_config.writes(selected, base, hooks, previous.hooks if previous else {}))
    config.mcpServers["tum"] = server
    if selected == "codex" and "$schema" not in config.model_extra:
        config = ClientConfiguration.model_validate(
            config.model_dump()
            | {"$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"}
        )
    writes.append(Write(target, before, config.model_dump_json(indent=2).encode()))
    if catalog is not None:
        path = base / ".agents/plugins/marketplace.json"
        old_catalog = read_owned_file(path, base)
        try:
            market = Marketplace.model_validate_json(old_catalog) if old_catalog else Marketplace()
        except ValidationError:
            raise CampusError(
                Code.WORKSPACE_CONFLICT, "Invalid plugin marketplace preserved."
            ) from None
        owned = [entry for entry in market.plugins if entry.get("name") == "tum-mcp"]
        if (
            len(owned) > 1
            or owned
            and owned[0] != catalog
            and (previous is None or owned[0] != previous.catalog)
        ):
            raise CampusError(Code.WORKSPACE_CONFLICT, "Customized plugin marketplace preserved.")
        market.plugins = [entry for entry in market.plugins if entry.get("name") != "tum-mcp"] + [
            catalog
        ]
        writes.append(Write(path, old_catalog, market.model_dump_json(indent=2).encode()))
    receipt = Installation(
        client=selected,
        host=host,
        home=base,
        version=__version__,
        server=server,
        files={name: hashlib.sha256(data).hexdigest() for name, data in desired.items()},
        catalog=catalog,
        hooks=hooks,
    )
    record = receipt_path(selected, host, base)
    record_before = read_owned_file(record, config_dir().resolve())
    writes.append(Write(record, record_before, receipt.model_dump_json(indent=2).encode()))
    removed = tuple(set(previous.files) - set(desired)) if previous else ()
    return tuple(writes), removed, messages
