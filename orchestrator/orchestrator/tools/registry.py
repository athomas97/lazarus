"""One registry for local dealership tools and tools discovered from the Parts MCP server."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from typing import Any

from orchestrator.backends.base import ToolSpec


class ToolInputError(Exception):
    """A tool was called with bad or unknown input. The message goes back to the AI."""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], Awaitable[Any]]
    source: str = "local"  # "local" | "mcp"

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.parameters)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def child(self) -> ToolRegistry:
        """A copy with the same tools, so a call can add tools bound to itself without touching the shared registry."""
        c = ToolRegistry()
        c._tools = dict(self._tools)
        return c

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return list(self._tools)

    def missing(self, names: Collection[str]) -> list[str]:
        return [n for n in names if n not in self._tools]

    def specs(self, names: Collection[str]) -> list[ToolSpec]:
        return [self._tools[n].spec() for n in names if n in self._tools]

    async def call(self, name: str, args: dict[str, Any] | None, *, allowed: Collection[str]) -> tuple[bool, Any]:
        """Run a tool. Never raises: failures come back as (False, {"error": ...}) for the AI to handle."""
        if name not in allowed:
            return False, {"error": f"Tool '{name}' is not allowed in this workflow"}
        tool = self._tools.get(name)
        if tool is None:
            return False, {"error": f"Tool '{name}' is currently unavailable"}
        if args is None:
            return False, {"error": "Tool arguments were not valid JSON"}
        try:
            result = await tool.handler(args)
        except ToolInputError as e:
            return False, {"error": str(e)}
        except Exception as e:
            return False, {"error": f"{name} failed: {type(e).__name__}: {e}"}
        if isinstance(result, dict) and set(result) == {"error"}:
            return False, result
        return True, result
