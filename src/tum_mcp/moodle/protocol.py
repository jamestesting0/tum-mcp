import functools
import inspect
from collections.abc import Callable
from typing import Any

from jsonschema import Draft202012Validator, ValidationError
from mcp.server import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, InputRequiredResult, Tool
from pydantic import JsonValue

from tum_mcp.errors import CampusError
from tum_mcp.moodle.errors import MoodleError


def _argument_problem(error: ValidationError, schema: dict, arguments: dict) -> str:
    """Name the offending fields without echoing any supplied value."""
    accepted = sorted(schema.get("properties", {}))
    if error.validator == "additionalProperties" and not error.absolute_path:
        unexpected = sorted(set(arguments) - set(accepted))
        return f"unexpected {', '.join(unexpected)}; accepted: {', '.join(accepted) or 'none'}"
    if error.validator == "required" and not error.absolute_path:
        missing = [key for key in schema.get("required", ()) if key not in arguments]
        return f"missing {', '.join(missing)}"
    field = ".".join(str(part) for part in error.absolute_path) or "arguments"
    if error.validator in {"minimum", "maximum"}:
        bound = error.validator_value
        if isinstance(bound, int | float):
            direction = "at least" if error.validator == "minimum" else "at most"
            return f"{field} must be {direction} {bound}"
    return f"{field} fails its {error.validator} rule"


def _reported(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Report campus errors as tool errors with their own text; the CLI never loads the SDK."""
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def run_async(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except (CampusError, MoodleError) as error:
                raise ToolError(str(error)) from error

        return run_async

    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (CampusError, MoodleError) as error:
            raise ToolError(str(error)) from error

    return run


def _untitled(schema: Any) -> Any:
    """Drop the titles Pydantic derives from an output schema's field names."""
    if isinstance(schema, dict):
        return {
            key: value if key in {"default", "const", "enum", "examples"} else _untitled(value)
            for key, value in schema.items()
            if not (key == "title" and isinstance(value, str))
        }
    if isinstance(schema, list):
        return [_untitled(value) for value in schema]
    return schema


class StrictMCPServer(MCPServer):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._cached_tools: list[Tool] | None = None
        self._validators: dict[str, tuple[Draft202012Validator, dict[str, Any]]] | None = None
        super().__init__(*args, **kwargs)

    def _invalidate_tool_cache(self) -> None:
        self._cached_tools = None
        self._validators = None

    def add_tool(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        self._invalidate_tool_cache()
        super().add_tool(_reported(fn), *args, **kwargs)

    def remove_tool(self, name: str) -> None:
        self._invalidate_tool_cache()
        super().remove_tool(name)

    async def list_tools(self) -> list[Tool]:
        if self._cached_tools is None:
            tools = [
                tool.model_copy(
                    update={
                        "input_schema": {
                            **tool.input_schema,
                            "additionalProperties": False,
                        },
                        "output_schema": tool.output_schema and _untitled(tool.output_schema),
                    }
                )
                for tool in await super().list_tools()
            ]
            self._cached_tools = tools
            self._validators = {
                tool.name: (Draft202012Validator(tool.input_schema), tool.input_schema)
                for tool in tools
            }
        return list(self._cached_tools)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, JsonValue],
        context: Context[None, None] | None = None,
    ) -> CallToolResult | InputRequiredResult:
        if self._validators is None:
            await self.list_tools()
        validators = self._validators or {}
        entry = validators.get(name)
        if entry is not None:
            validator, schema = entry
            try:
                validator.validate(arguments)
            except ValidationError as error:
                problem = _argument_problem(error, schema, arguments)
                if name in {"moodle_list_courses", "moodle_list_materials"} and (
                    tuple(error.absolute_path) == ("limit",)
                ):
                    problem += (
                        ". Omit limit to use the default, then pass each returned "
                        "next_cursor as cursor with the same filters until it is absent"
                    )
                raise ToolError(f"Invalid arguments for {name}: {problem}.") from None
        return await super().call_tool(name, arguments, context)
