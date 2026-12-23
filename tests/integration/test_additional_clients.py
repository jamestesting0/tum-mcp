import json
import os
import sys
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from tum_mcp.clients import client_config_path, install_client
from tum_mcp.errors import CampusError
from tum_mcp.skills import bundled
from tum_mcp.skills.catalog import CURRENT_SKILLS
from tum_mcp.uninstall import uninstall_client


@pytest.mark.parametrize("name", ["cursor", "antigravity"])
def test_additional_client_setup_is_idempotent_and_preserves_other_entries(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "client profile"
    path = client_config_path(name, home)
    path.parent.mkdir(parents=True)
    original = {"customSetting": "München 漢字", "mcpServers": {"other": {"command": "keep"}}}
    path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
    install_client(name, home)
    install_client(name, home)
    configured = json.loads(path.read_text(encoding="utf-8"))
    assert configured["customSetting"] == original["customSetting"]
    assert configured["mcpServers"]["other"] == {"command": "keep"}
    entry = configured["mcpServers"]["tum"]
    assert entry["command"] == sys.executable
    assert entry["args"] == ["-I", "-m", "tum_mcp", "serve"]
    assert entry["env"]["TUM_MCP_DATA_DIR"] == str((tmp_path / "data").resolve())
    skills = home / {"cursor": ".cursor/skills", "antigravity": ".gemini/config/skills"}[name]
    assert {path.name for path in skills.iterdir()} == set(CURRENT_SKILLS)
    for skill in CURRENT_SKILLS:
        source = bundled() / skill
        expected = {p.relative_to(source): p.read_bytes() for p in source.rglob("*") if p.is_file()}
        actual = {
            p.relative_to(skills / skill): p.read_bytes()
            for p in (skills / skill).rglob("*")
            if p.is_file()
        }
        if skill == "prepare-study":
            bridge = actual.pop(Path("references/course-task.mjs"))
            assert f'--host", "{name}'.encode() in bridge
        assert actual == expected
    uninstall_client(name, home)
    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert not any((skills / skill).exists() for skill in CURRENT_SKILLS)


@pytest.mark.usefixtures("use_transaction_skill_pack")
@pytest.mark.parametrize("name", ["cursor", "antigravity"])
def test_additional_client_setup_preserves_a_conflicting_custom_entry(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    path = client_config_path(name, tmp_path)
    path.parent.mkdir(parents=True)
    before = json.dumps({"mcpServers": {"tum": {"command": "custom-private-launcher"}}})
    path.write_text(before, encoding="utf-8")
    with pytest.raises(CampusError, match="customized"):
        install_client(name, tmp_path)
    assert path.read_text(encoding="utf-8") == before


@pytest.mark.usefixtures("use_transaction_skill_pack")
def test_antigravity_reuses_existing_legacy_config_without_creating_a_competing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "data"))
    legacy = tmp_path / ".gemini/antigravity/mcp_config.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text('{"mcpServers": {}}', encoding="utf-8")
    install_client("antigravity", tmp_path)
    assert "tum" in json.loads(legacy.read_text(encoding="utf-8"))["mcpServers"]
    assert not (tmp_path / ".gemini/config/mcp_config.json").exists()


@pytest.mark.usefixtures("use_transaction_skill_pack")
@pytest.mark.parametrize(
    ("name", "blank"),
    [
        ("antigravity", b""),
        ("antigravity", b"  \n\t "),
        ("cursor", b""),
        ("claude", b""),
        ("generic", b""),
    ],
)
def test_empty_client_config_is_treated_as_unconfigured_and_installed_cleanly(
    name: str, blank: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp import diagnostics
    from tum_mcp.commands.ui import State

    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    path = client_config_path(name, tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blank)
    check = diagnostics.client_check(name, home=tmp_path)
    assert check.state == State.UNCONFIGURED
    install_client(name, tmp_path)
    assert "tum" in json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    uninstall_client(name, tmp_path)
    if name == "generic":
        assert not path.exists()
    else:
        assert "tum" not in json.loads(path.read_text(encoding="utf-8"))["mcpServers"]


@pytest.mark.usefixtures("use_transaction_skill_pack")
def test_codex_uninstall_handles_empty_marketplace_and_preserves_invalid_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    marketplace = tmp_path / ".agents/plugins/marketplace.json"

    install_client("codex", tmp_path)
    marketplace.write_bytes(b"  \n ")
    assert uninstall_client("codex", tmp_path)
    assert marketplace.read_bytes() == b"  \n "
    assert not client_config_path("codex", tmp_path).exists()

    install_client("codex", tmp_path)
    invalid = b'{"plugins": [broken'
    marketplace.write_bytes(invalid)
    with pytest.raises(CampusError, match="Invalid plugin marketplace"):
        uninstall_client("codex", tmp_path)
    assert marketplace.read_bytes() == invalid


@pytest.mark.usefixtures("use_transaction_skill_pack")
@pytest.mark.parametrize("name", ["generic", "claude", "cursor", "antigravity"])
def test_setup_and_uninstall_preserve_invalid_configuration_with_a_clear_error(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    path = client_config_path(name, tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    original = b'{"mcpServers": { invalid-json-to-preserve'
    path.write_bytes(original)
    with pytest.raises(CampusError, match="configuration is invalid"):
        install_client(name, tmp_path)
    with pytest.raises(CampusError, match="configuration is invalid"):
        uninstall_client(name, tmp_path)
    assert path.read_bytes() == original


def test_symbolic_client_configuration_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    path = client_config_path("cursor", tmp_path)
    path.parent.mkdir()
    original = tmp_path / "dotfiles.json"
    original.write_text('{"mcpServers":{}}', encoding="utf-8")
    try:
        path.symlink_to(original)
    except OSError:
        pytest.skip("This profile cannot create symlinks.")
    with pytest.raises(CampusError, match="symbolic link"):
        install_client("cursor", tmp_path)
    with pytest.raises(CampusError, match="symbolic link"):
        uninstall_client("cursor", tmp_path)
    assert path.is_symlink() and original.read_text(encoding="utf-8") == '{"mcpServers":{}}'


def test_symlinked_skills_directory_reports_the_path_and_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    shared = tmp_path / ".agents/skills"
    shared.mkdir(parents=True)
    skills = tmp_path / ".gemini/config/skills"
    skills.parent.mkdir(parents=True)
    try:
        skills.symlink_to(shared, target_is_directory=True)
    except OSError:
        pytest.skip("This profile cannot create symlinks.")
    with pytest.raises(
        CampusError, match=r"symbolic link at \.gemini/config/skills.*real directory"
    ):
        install_client("antigravity", tmp_path)
    assert skills.is_symlink() and list(shared.iterdir()) == []


@pytest.mark.usefixtures("use_transaction_skill_pack")
@pytest.mark.parametrize("name", ["cursor", "antigravity"])
def test_generated_client_command_starts_the_real_mcp_server(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path / "campus"))
    monkeypatch.setenv("TUM_MOODLE_DATA_DIR", str(tmp_path / "moodle"))
    install_client(name, tmp_path)
    config = json.loads(client_config_path(name, tmp_path).read_text(encoding="utf-8"))
    entry = config["mcpServers"]["tum"]

    async def check() -> None:
        parameters = StdioServerParameters(
            **(entry | {"env": {**os.environ, **entry.get("env", {})}})
        )
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                tools = await client.list_tools()
                assert {"moodle_list_courses", "zulip_search_messages", "tumonline_status"} <= {
                    tool.name for tool in tools.tools
                }
                status = await client.call_tool("tum_status")
                assert not status.is_error
                assert status.structured_content["accounts"] == []

    anyio.run(check)
