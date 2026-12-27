"""Render managed client files directly in memory before activation."""

import hashlib
import json
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from pydantic import JsonValue

from tum_mcp import __version__
from tum_mcp import skills as skill_pack
from tum_mcp.clients.config import read_client_config
from tum_mcp.clients.hooks import launcher
from tum_mcp.clients.hosts import ClientHost, StdioLaunch, client_launch, storage_environment
from tum_mcp.clients.installs import MANAGED_ROOTS
from tum_mcp.errors import CampusError, Code
from tum_mcp.extension_selection import ExtensionSelection
from tum_mcp.moodle.config import private_write
from tum_mcp.skills.catalog import LEGACY_SKILLS, OPTIONAL_SKILLS, active_skills


@dataclass(frozen=True, slots=True)
class StagedPack:
    """Validated active skill pack rendered once in memory for a setup/update batch."""

    skill_count: int
    files: dict[str, bytes]
    no_implicit: frozenset[str]


def same_tree(left: Path, right: Path) -> bool:
    expected = {p.relative_to(left): p.read_bytes() for p in left.rglob("*") if p.is_file()}
    actual = {p.relative_to(right): p.read_bytes() for p in right.rglob("*") if p.is_file()}
    return expected == actual


def _plugin_version_from_files(files: Mapping[str, bytes]) -> str:
    digest = hashlib.sha256()
    for relative, data in sorted(
        ((name, body) for name, body in files.items() if name not in {"plugin.json", "mcp.json"}),
        key=lambda item: Path(item[0]),
    ):
        digest.update(relative.encode() + b"\0")
        digest.update(data + b"\0")
    return f"{__version__}+{digest.hexdigest()[:12]}"


def plugin_version(skills: Path) -> str:
    """Change the plugin cache identity when its skills, launchers or hooks change."""
    digest = hashlib.sha256()
    for path in sorted(
        item
        for item in skills.rglob("*")
        if item.is_file() and item not in {skills / "plugin.json", skills / "mcp.json"}
    ):
        digest.update(path.relative_to(skills).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return f"{__version__}+{digest.hexdigest()[:12]}"


def codex_cache_note(home: Path) -> str | None:
    """Name the refresh step when Codex still loads an older copy of the installed plugin."""
    try:
        local = json.loads(
            (home / ".codex/plugins/local/tum-mcp/plugin.json").read_text(encoding="utf-8")
        )["version"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    cached = {
        path.name for path in (home / ".codex/plugins/cache").glob("*/tum-mcp/*") if path.is_dir()
    }
    if not cached or local in cached:
        return None
    return (
        "Codex still loads an older TUM MCP plugin. Restart Codex; if skills stay missing, "
        "run codex plugin remove tum-mcp@personal-local, then codex plugin add "
        "tum-mcp@personal-local."
    )


def _entry_json(launch: StdioLaunch, *, typed: bool = False) -> dict[str, JsonValue]:
    return cast(dict[str, JsonValue], dict(launch.entry(typed=typed)))


def stage_skill_pack(
    *, extensions: ExtensionSelection | None = None, include_lecture: bool = False
) -> StagedPack:
    """Validate and load the active skills into memory once per batch."""
    previous = skill_pack.legacy_overrides()
    if previous:
        legacy: Mapping[str, str] = LEGACY_SKILLS
        targets = ", ".join(sorted({legacy.get(path.name, path.name) for path in previous}))
        raise CampusError(
            Code.WORKSPACE_CONFLICT,
            "Legacy skill customizations were preserved in the config skills directory. "
            f"Review and merge them into {targets} before export/update.",
        )
    root = skill_pack.bundled()
    allowed = set(active_skills(extensions=extensions))
    if include_lecture:
        allowed.add("prepare-lecture")
    files: dict[str, bytes] = {}
    no_implicit: set[str] = set()
    skill_count = 0
    for source in sorted(root.iterdir()):
        if not source.is_dir() or (source.name in OPTIONAL_SKILLS and source.name not in allowed):
            continue
        chosen = skill_pack.selected(source.name)
        _, allow_implicit, _ = skill_pack._read_skill_entry(chosen)  # noqa: SLF001
        skill_count += 1
        if not allow_implicit:
            no_implicit.add(source.name)
        for path in sorted(item for item in chosen.rglob("*") if item.is_file()):
            files[f"{source.name}/{path.relative_to(chosen).as_posix()}"] = path.read_bytes()
    return StagedPack(skill_count=skill_count, files=files, no_implicit=frozenset(no_implicit))


def _codex_serve_wrapper() -> bytes:
    # Portable Agent Plugins reject absolute stdio executable paths. Node is the
    # npm consumer prerequisite; this contained launcher pins the managed Python.
    return (
        "import { spawn } from 'node:child_process';\n"
        "const env = { ...process.env }; delete env.PYTHONPATH; delete env.PYTHONHOME;\n"
        f"Object.assign(env, {json.dumps(dict(storage_environment()))});\n"
        f"const backend = spawn({json.dumps(sys.executable)}, "
        "['-I', '-m', 'tum_mcp', 'serve'], { env, stdio: 'inherit', shell: false });\n"
        "for (const signal of ['SIGINT', 'SIGTERM']) "
        "process.on(signal, () => backend.kill(signal));\n"
        "backend.on('error', () => { "
        "console.error('TUM backend could not start; rerun setup.'); "
        "process.exitCode = 2; });\n"
        "backend.on('exit', code => { process.exitCode = code ?? 1; });\n"
    ).encode()


def rendered_client(
    name: str,
    launch: StdioLaunch,
    host: ClientHost,
    *,
    extensions: ExtensionSelection | None = None,
    pack: StagedPack | None = None,
) -> tuple[dict[str, bytes], dict[str, JsonValue], dict[str, JsonValue] | None, str]:
    """Render managed files, MCP entry and optional plugin catalog directly in memory."""
    if name not in MANAGED_ROOTS:
        return {}, _entry_json(launch), None, "Reload your client's MCP servers after setup."
    staged = pack if pack is not None else stage_skill_pack(extensions=extensions)
    if name in {"cursor", "antigravity"}:
        prefix = MANAGED_ROOTS[name]
        content = {f"{prefix}/{rel}": data for rel, data in staged.files.items()}
        return (
            content,
            _entry_json(launch),
            None,
            f"{staged.skill_count} skills installed. "
            "Restart your client to reload skills and MCP tools.",
        )
    if name == "claude":
        prefix = MANAGED_ROOTS["claude"]
        content: dict[str, bytes] = {}
        for rel, data in staged.files.items():
            skill_name = rel.split("/", 1)[0]
            if skill_name in staged.no_implicit and rel == f"{skill_name}/SKILL.md":
                data = (
                    data.decode("utf-8")
                    .replace("---\n", "---\ndisable-model-invocation: true\n", 1)
                    .encode()
                )
            content[f"{prefix}/{rel}"] = data
        return (
            content,
            _entry_json(launch, typed=True),
            None,
            "Claude configuration written. Restart; verify the study workflows and MCP tools.",
        )
    codex_launch = launch if host == ClientHost.WINDOWS else None
    plugin_files = {f"skills/{rel}": data for rel, data in staged.files.items()}
    if codex_launch is None:
        plugin_files["scripts/serve.mjs"] = _codex_serve_wrapper()
    plugin_files["scripts/course-task.mjs"] = launcher(
        codex_launch or client_launch(ClientHost.LOCAL), "codex"
    )
    manifest: dict[str, JsonValue] = {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
        "name": "tum-mcp",
        "version": _plugin_version_from_files(plugin_files),
        "description": "Local TUM campus tools and workflows.",
        "extensions": {
            "com.openai": {
                "interface": {
                    "displayName": "TUM MCP",
                    "shortDescription": "TUM courses and assignments",
                    "category": "Education",
                    "capabilities": ["Read", "Edit"],
                }
            }
        },
    }
    plugin_files["plugin.json"] = json.dumps(manifest, indent=2).encode()
    prefix = MANAGED_ROOTS["codex"]
    content = {f"{prefix}/{rel}": data for rel, data in plugin_files.items()}
    server: dict[str, JsonValue] = (
        _entry_json(codex_launch, typed=True)
        if codex_launch
        else {"type": "stdio", "command": "node", "args": ["${PLUGIN_ROOT}/scripts/serve.mjs"]}
    )
    catalog: dict[str, JsonValue] = {
        "name": "tum-mcp",
        "source": {"source": "local", "path": f"./{prefix}"},
        "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
        "category": "Education",
    }
    messages = "\n".join(
        (
            "Install/enable TUM MCP from your personal source in Codex Plugins and restart.",
            "Disable the legacy TUM Moodle plugin when switching, to avoid duplicate tools/skills.",
            "Client activation and skill routing still need a live verification.",
            "Setup registers the course guard in Codex user hooks and verifies its exact trust.",
        )
    )
    return content, server, catalog, messages


def install_codex(staged: Path, home: Path, *, launch: StdioLaunch | None = None) -> None:
    for skill in (staged / "skills").iterdir():
        if (home / ".agents/skills" / skill.name).exists():
            raise CampusError(
                Code.WORKSPACE_CONFLICT, "Duplicate global campus skill; resolve it locally first."
            )
    scripts = staged / "scripts"
    scripts.mkdir(exist_ok=True)
    if launch is None:
        (scripts / "serve.mjs").write_bytes(_codex_serve_wrapper())
    server = (
        launch.entry(typed=True)
        if launch
        else {"type": "stdio", "command": "node", "args": ["${PLUGIN_ROOT}/scripts/serve.mjs"]}
    )
    (staged / "mcp.json").write_text(
        json.dumps(
            {
                "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
                "mcpServers": {"tum": server},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    destination = home / ".codex/plugins/local/tum-mcp"
    (scripts / "course-task.mjs").write_bytes(
        launcher(launch or client_launch(ClientHost.LOCAL), "codex")
    )
    manifest = {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
        "name": "tum-mcp",
        "version": plugin_version(staged),
        "description": "Local TUM campus tools and workflows.",
        "extensions": {
            "com.openai": {
                "interface": {
                    "displayName": "TUM MCP",
                    "shortDescription": "TUM courses and assignments",
                    "category": "Education",
                    "capabilities": ["Read", "Edit"],
                }
            }
        },
    }
    (staged / "plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if destination.exists() and not same_tree(staged, destination):
        raise CampusError(
            Code.WORKSPACE_CONFLICT,
            "Installed plugin differs; export and review the new pack before replacing it.",
        )
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staged, destination)
    catalog = home / ".agents/plugins/marketplace.json"
    catalog.parent.mkdir(parents=True, exist_ok=True)
    existing = (
        json.loads(catalog.read_text(encoding="utf-8"))
        if catalog.exists()
        else {
            "name": "personal-local",
            "plugins": [],
        }
    )
    entry = {
        "name": "tum-mcp",
        "source": {"source": "local", "path": "./" + destination.relative_to(home).as_posix()},
        "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
        "category": "Education",
    }
    existing["plugins"] = [p for p in existing["plugins"] if p["name"] != "tum-mcp"] + [entry]
    private_write(catalog, json.dumps(existing, indent=2).encode())
    print("Install/enable TUM MCP from your personal source in Codex Plugins and restart.")
    print("Disable the legacy TUM Moodle plugin when switching, to avoid duplicate tools/skills.")
    print("Client activation and skill routing still need a live verification.")
    print("Setup registers the course guard in Codex user hooks and verifies its exact trust.")


def install_claude(staged: Path, home: Path, *, launch: StdioLaunch | None = None) -> None:
    skills = home / ".claude/skills"
    target = home / ".claude.json"
    existing = read_client_config(target, for_update=True).model_dump()
    server = (launch or client_launch(ClientHost.LOCAL)).entry(typed=True)
    registered = existing.get("mcpServers", {}).get("tum")
    if registered is not None and registered != server:
        raise CampusError(Code.WORKSPACE_CONFLICT, "A different Claude MCP entry already uses tum.")
    for source in (staged / "skills").iterdir():
        if not skill_pack.implicit_invocation(source):
            entry = source / "SKILL.md"
            entry.write_text(
                entry.read_text(encoding="utf-8").replace(
                    "---\n", "---\ndisable-model-invocation: true\n", 1
                ),
                encoding="utf-8",
            )
        destination = skills / source.name
        if destination.exists() and not same_tree(source, destination):
            raise CampusError(
                Code.WORKSPACE_CONFLICT,
                "A customized Claude skill already exists; review the diff locally.",
            )
    skills.mkdir(parents=True, exist_ok=True)
    for source in (staged / "skills").iterdir():
        if not (skills / source.name).exists():
            shutil.copytree(source, skills / source.name)
    existing.setdefault("mcpServers", {})["tum"] = server
    private_write(target, json.dumps(existing, indent=2).encode())
    print("Claude configuration written. Restart; verify the study workflows and MCP tools.")
