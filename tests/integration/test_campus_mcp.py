import os
import sys
from pathlib import Path

import anyio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def test_campus_stdio_has_real_tools_and_rejects_fabricated_approval(tmp_path: Path) -> None:
    # Given a fresh campus server with no account grants.
    async def check() -> None:
        params = StdioServerParameters(
            command=os.environ.get("TUM_MCP_TEST_PYTHON", sys.executable),
            args=["-I", "-m", "tum_mcp", "serve"],
            env={
                **os.environ,
                "TUM_MCP_DATA_DIR": str(tmp_path / "data"),
                "TUM_MCP_CONFIG_DIR": str(tmp_path / "config"),
                "TUM_MOODLE_DATA_DIR": str(tmp_path / "moodle"),
            },
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            await client.initialize()
            # When the actual MCP protocol lists tools and receives an attempted bypass.
            listing = await client.list_tools()
            status = await client.call_tool("tum_status")
            rejected = await client.call_tool(
                "artemis_prepare_submission", {"workspace": str(tmp_path), "approved": True}
            )
            denied = await client.call_tool(
                "zulip_search_messages", {"account_id": "missing", "search": {"channel_id": 42}}
            )
            signed_out = await client.call_tool("moodle_list_courses", {})
            # Then legacy compatibility and backend policy hold without any skill being loaded.
            names = {tool.name for tool in listing.tools}
            assert {
                "moodle_read_material",
                "moodle_list_courses",
                "zulip_search_messages",
                "artemis_get_feedback",
                "artemis_list_courses",
                "moodle_list_forums",
                "moodle_read_discussion",
                "tumonline_status",
                "tumonline_list_courses",
                "tumonline_list_studies",
                "tumonline_course_curriculum",
            } <= names
            assert "artemis_submit" not in names
            assert "artemis_start_exercise" not in names
            assert (
                not {
                    "artemis_prepare_workspace",
                    "artemis_prepare_submission",
                    "tum_run_tests",
                    "tum_get_workflow_status",
                }
                & names
            )
            assert not status.is_error
            assert status.structured_content["accounts"] == []
            assert rejected.is_error
            # Campus and Moodle errors reach the agent exactly as before the SDK left the CLI.
            expected = {
                "zulip_search_messages": (
                    "AUTH_REQUIRED: Connect the zulip account with the local CLI."
                ),
                "moodle_list_courses": (
                    "AUTH_REQUIRED: Run tum-mcp login in a terminal and select Moodle."
                ),
            }
            for result, name in (
                (denied, "zulip_search_messages"),
                (signed_out, "moodle_list_courses"),
            ):
                assert result.is_error
                assert [(block.type, block.text) for block in result.content] == [
                    ("text", f"Error executing tool {name}: {expected[name]}")
                ]

    anyio.run(check)
