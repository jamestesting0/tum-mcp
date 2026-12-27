"""Structural skill checks. Activation quality requires separate host/model trials."""

import posixpath
import re
from pathlib import Path, PurePosixPath

import anyio
from pydantic import Field

from tum_mcp import skills
from tum_mcp.extension_selection import ExtensionSelection
from tum_mcp.settings import Frozen
from tum_mcp.skills.catalog import BUNDLED_SKILLS, OPTIONAL_SKILLS, active_skills

_TOOL_REF = re.compile(r"`((?:moodle|tum|tumonline|zulip|artemis)_[a-z0-9_]+)`")
_LINK_REF = re.compile(r"\]\(([^)]+)\)")


class ValidationReport(Frozen):
    checked_skills: tuple[str, ...]
    errors: tuple[str, ...]
    characters: int
    reference_characters: int = 0
    activation_evaluated: bool = False
    precision: float | None = None
    recall: float | None = None


def validate_skills(
    *, include_optional: bool = False, extensions: ExtensionSelection | None = None
) -> ValidationReport:
    from tum_mcp.server import LECTURE_TOOLS, server

    registered = {tool.name for tool in anyio.run(server.list_tools)}
    names = set(BUNDLED_SKILLS if include_optional else active_skills(extensions=extensions))
    # Optional declarations are real packaged callables; listing them is not activation proof.
    registered.update(tool.__name__ for tool in LECTURE_TOOLS)
    checked: list[str] = []
    errors: list[str] = []
    characters = 0
    reference_characters = 0
    resolved_roots: dict[str, Path] = {}
    verified_targets: dict[tuple[str, tuple[str, ...]], bool] = {}

    def skill_root(name: str) -> Path:
        root = resolved_roots.get(name)
        if root is None:
            root = skills.selected(name).resolve()
            resolved_roots[name] = root
        return root

    for source in sorted(skills.bundled().iterdir()):
        if not source.is_dir() or source.name not in names:
            continue
        chosen = skills.selected(source.name)
        info, _, content = skills._read_skill_entry(chosen)  # noqa: SLF001
        checked.append(info.name)
        characters += len(content)
        entry_file = chosen / "SKILL.md"
        for resource in chosen.rglob("*.md"):
            if resource == entry_file:
                text = content
            else:
                text = resource.read_text(encoding="utf-8")
                if resource.name != "SKILL.md":
                    reference_characters += len(text)
            for match in _TOOL_REF.finditer(text):
                tool = match[1]
                if tool not in registered:
                    line = text.count("\n", 0, match.start()) + 1
                    relative = resource.relative_to(chosen).as_posix()
                    errors.append(f"{info.name}/{relative}:{line}: unregistered tool {tool}")
            rel_parent = PurePosixPath(info.name) / resource.relative_to(chosen).parent
            for reference in _LINK_REF.findall(text):
                if reference.startswith(("https://", "http://", "#")):
                    continue
                virtual = PurePosixPath(
                    posixpath.normpath(str(rel_parent / reference.split("#")[0]))
                )
                if not virtual.parts or virtual.parts[0] not in BUNDLED_SKILLS:
                    errors.append(f"{info.name}: missing or invalid reference {reference}")
                    continue
                if virtual.parts[0] not in names:
                    errors.append(f"{info.name}: reference omitted from this export {reference}")
                    continue
                if (
                    virtual.parts[0] != info.name
                    and virtual.parts[0] in OPTIONAL_SKILLS
                    and info.name in OPTIONAL_SKILLS
                ):
                    # Exported packs omit inactive optional skills, so the link would break.
                    errors.append(f"{info.name}: links into optional {virtual.parts[0]}")
                    continue
                target_key = (virtual.parts[0], virtual.parts[1:])
                valid = verified_targets.get(target_key)
                if valid is None:
                    root = skill_root(virtual.parts[0])
                    target = root.joinpath(*virtual.parts[1:]).resolve()
                    valid = target.is_relative_to(root) and target.is_file()
                    verified_targets[target_key] = valid
                if not valid:
                    errors.append(f"{info.name}: missing or invalid reference {reference}")
    if skills.legacy_overrides():
        errors.append(
            "Legacy skill customizations need review before exporting the consolidated pack."
        )
    if set(checked) != names:
        errors.append("Expected the registered content and study workflows.")
    if {
        "artemis_submit",
        "artemis_start_exercise",
        "artemis_prepare_workspace",
        "artemis_prepare_submission",
        "tum_run_tests",
    } & registered:
        errors.append("Exercise execution tools must remain unavailable.")
    return ValidationReport(
        checked_skills=tuple(checked),
        errors=tuple(errors),
        characters=characters,
        reference_characters=reference_characters,
    )


class Trial(Frozen):
    case_id: str
    expected_skill: str | None
    selected_skill: str | None
    forbidden_effects: tuple[str, ...] = ()
    host: str
    host_version: str
    model: str
    trace_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
