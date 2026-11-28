import anyio
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from tum_mcp.moodle.protocol import StrictMCPServer


def test_invalid_arguments_name_fields_without_echoing_values() -> None:
    # A trial agent sent `limit` to a tool without that field and had to guess the fix.
    server = StrictMCPServer("Synthetic")

    @server.tool()
    def list_courses(course_id: int) -> str:
        return str(course_id)

    async def exercise() -> None:
        with pytest.raises(ToolError) as unexpected:
            await server.call_tool("list_courses", {"course_id": 1, "limit": 100})
        assert "limit" in str(unexpected.value) and "course_id" in str(unexpected.value)
        with pytest.raises(ToolError) as missing:
            await server.call_tool("list_courses", {})
        assert "course_id" in str(missing.value)
        with pytest.raises(ToolError) as wrong:
            await server.call_tool("list_courses", {"course_id": "private-value"})
        assert "course_id" in str(wrong.value)
        assert "private-value" not in str(wrong.value)

    anyio.run(exercise)


def test_campus_errors_reach_the_agent_as_tool_errors_with_their_own_text() -> None:
    from tum_mcp.errors import CampusError, Code
    from tum_mcp.moodle.errors import ErrorCode, MoodleError

    server = StrictMCPServer("Synthetic")

    @server.tool()
    def campus() -> str:
        raise CampusError(Code.SCOPE_DENIED, "Studies are off for this account.")

    @server.tool()
    async def moodle() -> str:
        raise MoodleError(ErrorCode.AUTH_REQUIRED, "Run tum-mcp login.")

    async def exercise() -> None:
        with pytest.raises(ToolError) as denied:
            await server.call_tool("campus", {})
        assert str(denied.value) == (
            "Error executing tool campus: SCOPE_DENIED: Studies are off for this account."
        )
        with pytest.raises(ToolError) as signed_out:
            await server.call_tool("moodle", {})
        assert (
            str(signed_out.value)
            == "Error executing tool moodle: AUTH_REQUIRED: Run tum-mcp login."
        )

    anyio.run(exercise)


def test_listed_schemas_drop_generated_titles_but_keep_fields_named_title() -> None:
    from pydantic import BaseModel

    class Page(BaseModel):
        title: str

    server = StrictMCPServer("Synthetic")

    @server.tool()
    def read_page(title: str) -> Page:
        return Page(title=title)

    (tool,) = anyio.run(server.list_tools)
    assert "title" not in tool.input_schema and "title" in tool.input_schema["properties"]
    assert "title" not in tool.input_schema["properties"]["title"]
    assert tool.output_schema is not None and "title" in tool.output_schema["properties"]
    assert "title" not in tool.output_schema["properties"]["title"]
