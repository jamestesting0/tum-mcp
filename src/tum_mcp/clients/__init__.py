"""Conflict-safe activation of rendered client files, backed by ownership receipts."""

from __future__ import annotations

import contextvars
import hashlib
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tum_mcp import __version__
from tum_mcp.services import ClientHost

if TYPE_CHECKING:
    from tum_mcp.clients.config import CLIENTS as CLIENTS
    from tum_mcp.clients.config import client_config_path as client_config_path
    from tum_mcp.clients.config import read_client_config as read_client_config
    from tum_mcp.clients.hosts import StdioLaunch
    from tum_mcp.clients.hosts import client_home as client_home
    from tum_mcp.clients.hosts import client_launch as client_launch
    from tum_mcp.clients.installs import ClientName, Write
    from tum_mcp.clients.rendering import StagedPack
    from tum_mcp.clients.rendering import same_tree as same_tree
    from tum_mcp.commands.ui import State
    from tum_mcp.errors import CampusError
    from tum_mcp.extension_selection import ExtensionSelection
    from tum_mcp.moodle.browsers import BrowserSetupError

type Installed = tuple[State, str] | CampusError | BrowserSetupError | OSError

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "CLIENTS": ("tum_mcp.clients.config", "CLIENTS"),
    "client_config_path": ("tum_mcp.clients.config", "client_config_path"),
    "read_client_config": ("tum_mcp.clients.config", "read_client_config"),
    "same_tree": ("tum_mcp.clients.rendering", "same_tree"),
    "client_home": ("tum_mcp.clients.hosts", "client_home"),
    "client_launch": ("tum_mcp.clients.hosts", "client_launch"),
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_EXPORTS:
        module_name, attr_name = _LAZY_EXPORTS[name]
        value = getattr(import_module(module_name), attr_name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _resolve_client_home(host: ClientHost, home: Path | None = None) -> Path:
    fn = globals().get("client_home")
    if fn is None:
        fn = __getattr__("client_home")
    return fn(host, home)


def _resolve_client_launch(host: ClientHost) -> StdioLaunch:
    fn = globals().get("client_launch")
    if fn is None:
        fn = __getattr__("client_launch")
    return fn(host)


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
        from tum_mcp.commands.ui import client_label

        print(f"{client_label(name)}: {state.label}. {messages}")
    return state, messages


def install_clients(
    targets: Sequence[tuple[str, Path | None, ClientHost]], *, keep_going: bool
) -> list[Installed]:
    """Write and activate each client in order under the install lock, then verify them at once.

    A failed client is returned as its error; without keep_going it also ends the batch, so
    the result is shorter than the targets.
    """
    from filelock import FileLock

    from tum_mcp.clients.installs import MANAGED_ROOTS
    from tum_mcp.clients.rendering import stage_skill_pack
    from tum_mcp.commands.ui import State
    from tum_mcp.errors import CampusError
    from tum_mcp.moodle.browsers import BrowserSetupError
    from tum_mcp.settings import config_dir

    results: list[Installed] = []
    written: list[tuple[int, ClientName, Path, ClientHost, Any]] = []
    staged_pack: StagedPack | None = None
    with FileLock(str(config_dir() / "client-install.lock")):
        for name, home, host in targets:
            try:
                if name in MANAGED_ROOTS and staged_pack is None:
                    staged_pack = stage_skill_pack(extensions=None)
                selected, base, messages = _write_client(name, home, host, pack=staged_pack)
            except (CampusError, BrowserSetupError, OSError) as error:
                results.append(error)
                if not keep_going:
                    break
                continue
            if selected != "generic":
                from tum_mcp.clients.verification import setup_activation

                activation = setup_activation(selected, base, host)
                written.append((len(results), selected, base, host, activation))
            results.append((State.CONFIGURED, messages))
        # Only read-only checks overlap: each reads its own client and starts its own processes.
        if written:
            from tum_mcp.clients.verification import setup_check, transport_batch

            with transport_batch():
                tasks = [(contextvars.copy_context(), item[1:]) for item in written]
                with ThreadPoolExecutor(max_workers=len(written)) as pool:
                    checks = pool.map(lambda item: item[0].run(setup_check, *item[1]), tasks)
                    for (index, *_), check in zip(written, checks, strict=True):
                        results[index] = check
    return results


def _write_client(
    name: str,
    home: Path | None,
    host: ClientHost,
    *,
    pack: StagedPack | None = None,
) -> tuple[ClientName, Path, str]:
    from pydantic import TypeAdapter, ValidationError

    from tum_mcp.clients.installs import ClientName, commit_writes, prune_removed_folders
    from tum_mcp.errors import CampusError, Code
    from tum_mcp.settings import data_path

    try:
        selected = TypeAdapter(ClientName).validate_python(name)
    except ValidationError:
        raise CampusError(Code.CAPABILITY_UNSUPPORTED, "Choose a supported MCP client.") from None
    if (data_path() / "runtime-removal.pending").exists():
        raise CampusError(
            Code.ACTION_REQUIRED, "Runtime removal is pending; rerun npm setup to recover."
        )
    base = _resolve_client_home(host, home).resolve()
    writes, removed, messages = prepare_client(
        selected, base, host=host, extensions=None, pack=pack
    )
    commit_writes(writes)
    prune_removed_folders(base, removed)
    return selected, base, messages


def prepare_client(
    selected: ClientName,
    base: Path,
    *,
    host: ClientHost,
    extensions: ExtensionSelection | None,
    pack: StagedPack | None = None,
) -> tuple[tuple[Write, ...], tuple[str, ...], str]:
    """Plan client changes without locking or mutating the target profile."""
    from pydantic import ValidationError

    from tum_mcp.clients import hook_config
    from tum_mcp.clients.config import (
        ClientConfiguration,
        Marketplace,
        client_config_path,
        read_client_config,
    )
    from tum_mcp.clients.installs import (
        Installation,
        Write,
        load_receipt,
        managed_writes,
        read_owned_file,
        receipt_path,
        require_supported_version,
    )
    from tum_mcp.clients.rendering import rendered_client
    from tum_mcp.errors import CampusError, Code
    from tum_mcp.settings import config_dir
    from tum_mcp.skills import LEGACY_SKILLS, inspect_skills

    base = base.resolve()
    launch = _resolve_client_launch(host)
    if selected == "codex":
        names = (
            {name.partition("/")[0] for name in pack.files}
            if pack is not None
            else {item["name"] for item in inspect_skills(extensions=extensions)}
        )
        if any((base / ".agents/skills" / name).exists() for name in names.union(LEGACY_SKILLS)):
            raise CampusError(Code.WORKSPACE_CONFLICT, "Duplicate global campus skill; review it.")
    desired, server, catalog, messages = rendered_client(
        selected, launch, host, extensions=extensions, pack=pack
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
            market = (
                Marketplace.model_validate_json(old_catalog)
                if old_catalog and old_catalog.strip()
                else Marketplace()
            )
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
