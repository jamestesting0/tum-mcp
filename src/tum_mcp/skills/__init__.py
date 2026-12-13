"""Versioned bundled skills and user-owned overrides, with conflict-safe export."""

import shutil
from difflib import unified_diff
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import TypedDict

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from tum_mcp.errors import CampusError, Code
from tum_mcp.extension_selection import ExtensionSelection
from tum_mcp.moodle.platforms import is_link
from tum_mcp.settings import Frozen, config_path
from tum_mcp.skills.catalog import LEGACY_SKILLS as LEGACY_SKILLS
from tum_mcp.skills.catalog import OPTIONAL_SKILLS, active_skills

_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _load_yaml(text: str) -> object:
    return yaml.load(text, Loader=_YAML_LOADER)  # noqa: S506


def legacy_overrides() -> tuple[Path, ...]:
    root = config_path() / "skills"
    return tuple(root / name for name in LEGACY_SKILLS if (root / name).exists())


class InvocationPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow")
    allow_implicit_invocation: StrictBool = True


class InvocationMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow")
    policy: InvocationPolicy = Field(default_factory=InvocationPolicy)


def implicit_invocation(path: Path) -> bool:
    policy_file = path / "agents/openai.yaml"
    if not policy_file.exists():
        return True
    try:
        return InvocationMetadata.model_validate(
            _load_yaml(policy_file.read_text(encoding="utf-8"))
        ).policy.allow_implicit_invocation
    except (OSError, yaml.YAMLError, ValidationError):
        raise CampusError(
            Code.INVALID_RESPONSE,
            "Invalid skill invocation metadata; review agents/openai.yaml locally.",
        ) from None


class SkillMetadata(Frozen):
    name: str
    description: str


class SkillInfo(TypedDict):
    name: str
    description: str
    customized: bool
    entry_lines: int


@lru_cache(maxsize=1)
def bundled() -> Path:
    return Path(str(files("tum_mcp") / "bundled" / "skills"))


@lru_cache(maxsize=4)
def _bundled_names(root: Path) -> frozenset[str]:
    return frozenset(path.name for path in root.iterdir() if path.is_dir())


def selected(name: str) -> Path:
    root = bundled()
    if name not in _bundled_names(root):
        raise CampusError(
            Code.CAPABILITY_UNSUPPORTED,
            f"This skill is retired; use {LEGACY_SKILLS[name]}."
            if name in LEGACY_SKILLS
            else "Unknown bundled skill name.",
        )
    override = config_path() / "skills" / name
    return override if override.is_dir() else root / name


def _read_skill_entry(path: Path) -> tuple[SkillMetadata, bool, str]:
    if is_link(path) or any(is_link(item) for item in path.rglob("*")):
        raise CampusError(Code.SCOPE_DENIED, "Skill exports cannot contain symbolic links.")
    content = (path / "SKILL.md").read_text(encoding="utf-8")
    if len(content.encode()) > 1024 * 1024:
        raise CampusError(Code.INVALID_RESPONSE, "Skill entry exceeds the portable size limit.")
    if not content.startswith("---\n") or "\n---\n" not in content[4:]:
        raise CampusError(Code.INVALID_RESPONSE, "Skill needs YAML frontmatter.")
    try:
        raw = _load_yaml(content.split("---", 2)[1])
        parsed = SkillMetadata.model_validate(raw)
    except (yaml.YAMLError, ValidationError):
        raise CampusError(Code.INVALID_RESPONSE, "Skill metadata is invalid.") from None
    allow_implicit = implicit_invocation(path)
    if parsed.name != path.name:
        raise CampusError(Code.INVALID_RESPONSE, "Skill name must match its directory.")
    return parsed, allow_implicit, content


def metadata(path: Path) -> SkillMetadata:
    return _read_skill_entry(path)[0]


def active_skill(name: str, extensions: ExtensionSelection | None = None) -> bool:
    return name not in OPTIONAL_SKILLS or name in active_skills(extensions=extensions)


def inspect_skills(*, extensions: ExtensionSelection | None = None) -> list[SkillInfo]:
    root = bundled()
    allowed = set(active_skills(extensions=extensions))
    result: list[SkillInfo] = []
    for source in sorted(root.iterdir()):
        if source.is_dir() and (source.name not in OPTIONAL_SKILLS or source.name in allowed):
            path = selected(source.name)
            info, _, content = _read_skill_entry(path)
            result.append(
                SkillInfo(
                    name=info.name,
                    description=info.description,
                    customized=path != source,
                    entry_lines=len(content.splitlines()),
                )
            )
    return result


def customize_skill(name: str) -> Path:
    source = selected(name)
    destination = config_path() / "skills" / name
    if not destination.exists():
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copytree(source, destination)
    return destination


def export_pack(destination: Path, *, extensions: ExtensionSelection | None = None) -> None:
    if destination.exists():
        raise CampusError(Code.WORKSPACE_CONFLICT, "Export destination already exists.")
    previous = legacy_overrides()
    if previous:
        targets = ", ".join(sorted({LEGACY_SKILLS[path.name] for path in previous}))
        raise CampusError(
            Code.WORKSPACE_CONFLICT,
            "Legacy skill customizations were preserved in the config skills directory. "
            f"Review and merge them into {targets} before export/update.",
        )
    root = bundled()
    allowed = set(active_skills(extensions=extensions))
    chosen_sources: list[Path] = []
    for source in sorted(root.iterdir()):
        if source.is_dir() and (source.name not in OPTIONAL_SKILLS or source.name in allowed):
            chosen = selected(source.name)
            metadata(chosen)
            chosen_sources.append(chosen)
    destination.mkdir(parents=True)
    for chosen in chosen_sources:
        shutil.copytree(chosen, destination / chosen.name)


def skill_diff(name: str) -> str:
    chosen = selected(name)
    _, _, chosen_text = _read_skill_entry(chosen)
    original = bundled() / name / "SKILL.md"
    return "".join(
        unified_diff(
            original.read_text(encoding="utf-8").splitlines(keepends=True),
            chosen_text.splitlines(keepends=True),
            fromfile=f"bundled/{name}/SKILL.md",
            tofile=f"selected/{name}/SKILL.md",
        )
    )
