"""Shared optional workflow selection and transactional managed-client activation."""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError, model_validator

from tum_mcp.errors import CampusError, Code
from tum_mcp.settings import config_dir, config_path

if TYPE_CHECKING:
    from tum_mcp.clients.installs import Write

type MediaExtension = Literal["audio-notes", "video-notes"]

_FUTURE_KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")


class ExtensionSelection(BaseModel):
    """Known workflows stay strict; boolean flags written by newer releases are preserved."""

    model_config = ConfigDict(frozen=True, extra="allow")

    schema_version: Literal[1] = 1
    audio_notes: StrictBool = False
    video_notes: StrictBool = False

    @model_validator(mode="after")
    def future_flags(self) -> "ExtensionSelection":
        extra = self.model_extra or {}
        if len(extra) > 16 or any(
            _FUTURE_KEY.fullmatch(key) is None or type(value) is not bool
            for key, value in extra.items()
        ):
            raise ValueError("Unknown extension selections must be boolean flags.")
        return self

    def serialized(self) -> bytes:
        # Older runtimes reject unknown keys, so the newest flag is written only when enabled.
        exclude: set[str] = set() if self.video_notes else {"video_notes"}
        return self.model_dump_json(indent=2, exclude=exclude).encode()


def selection() -> ExtensionSelection:
    path = config_path() / "extensions.json"
    if not path.exists():
        return ExtensionSelection()
    try:
        if path.is_symlink() or path.stat().st_size > 4096:
            raise ValueError
        return ExtensionSelection.model_validate_json(path.read_bytes())
    except (OSError, ValueError, ValidationError):
        raise CampusError(
            Code.WORKSPACE_CONFLICT, f"Invalid workflow selection in {path}; fix or delete it."
        ) from None


def video_notes_enabled() -> bool:
    try:
        return selection().video_notes
    except CampusError:
        return False


def require_video_notes() -> None:
    if not video_notes_enabled():
        raise CampusError(
            Code.ACTION_REQUIRED,
            "Install the optional Video Notes extension with tum-mcp install video-notes.",
        )


FIELDS = {
    "audio-notes": "audio_notes",
    "video-notes": "video_notes",
}
SKILLS = {name: name for name in FIELDS}


def set_extensions(
    updates: Mapping[MediaExtension, bool],
    *,
    sync_clients: bool = True,
    lecture_write: "Write | None" = None,
) -> dict[MediaExtension, str]:
    """Enable only after all clients preflight; disable before trying to prune files."""
    if not updates:
        return {}
    from filelock import FileLock

    from tum_mcp.clients import prepare_client
    from tum_mcp.clients.config import client_config_path, read_client_config
    from tum_mcp.clients.installs import (
        MANAGED_ROOTS,
        Write,
        commit_writes,
        prune_removed_folders,
    )
    from tum_mcp.clients.rendering import StagedPack, stage_skill_pack
    from tum_mcp.skills import metadata, selected
    from tum_mcp.updates import installation_targets

    with FileLock(str(config_dir() / "client-install.lock")):
        previous = selection()
        path = config_path() / "extensions.json"
        before = path.read_bytes() if path.exists() else None
        desired = previous.model_copy(
            update={FIELDS[name]: enabled for name, enabled in updates.items()}
        )
        after = desired.serialized()
        enabling = [name for name, enabled in updates.items() if enabled]
        disabling = [name for name, enabled in updates.items() if not enabled]
        if lecture_write is not None:
            metadata(selected("prepare-lecture"))
        for name in enabling:
            metadata(selected(SKILLS[name]))
        if not sync_clients:
            if before != after:
                commit_writes((Write(path, before, after),))
            return {name: "enabled" if enabled else "disabled" for name, enabled in updates.items()}
        any_disabled_changed = any(getattr(previous, FIELDS[name]) for name in disabling)
        if disabling and not enabling and any_disabled_changed:
            commit_writes((Write(path, before, after),))
            before = after
        targets, issues = installation_targets()
        if issues:
            if not enabling:
                return dict.fromkeys(updates, "disabled_needs_review")
            raise CampusError(
                Code.WORKSPACE_CONFLICT, "Client installations need review before activation."
            )
        writes: list[Write] = []
        removed: list[tuple[Path, tuple[str, ...]]] = []
        staged_pack: StagedPack | None = None
        try:
            for client, host, home in targets:
                target = client_config_path(client, home, host=host)
                if read_client_config(target, for_update=True).mcpServers.get("tum") is None:
                    continue
                if client in MANAGED_ROOTS and staged_pack is None:
                    staged_pack = stage_skill_pack(
                        extensions=desired, include_lecture=lecture_write is not None
                    )
                planned, deleted, _ = prepare_client(
                    client, home, host=host, extensions=desired, pack=staged_pack
                )
                writes.extend(planned)
                removed.append((home, deleted))
            if lecture_write is not None:
                writes.append(lecture_write)
            if enabling:
                writes.append(Write(path, before, after))
            commit_writes(tuple(writes))
            for home, deleted in removed:
                prune_removed_folders(home, deleted)
        except (CampusError, OSError):
            if not enabling:
                return dict.fromkeys(updates, "disabled_needs_review")
            raise
        return {name: "enabled" if enabled else "disabled" for name, enabled in updates.items()}


def set_extension(name: MediaExtension, enabled: bool) -> str:
    """Enable only after all clients preflight; disable before trying to prune files."""
    return set_extensions({name: enabled})[name]


def audio_notes_enabled() -> bool:
    try:
        return selection().audio_notes
    except CampusError:
        return False


def set_audio_notes(enabled: bool) -> str:
    return set_extension("audio-notes", enabled)


def set_video_notes(enabled: bool) -> str:
    return set_extension("video-notes", enabled)
