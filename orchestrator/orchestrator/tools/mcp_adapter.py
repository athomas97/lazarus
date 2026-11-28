"""Connects to the Parts MCP server as an MCP client and exposes its tools in the registry."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
from pathlib import Path
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from orchestrator.activity import ActivityLog
from orchestrator.config import Settings
from orchestrator.tools.registry import Tool, ToolRegistry

CONNECT_TIMEOUT_S = 15


def _split_command(command: str) -> list[str]:
    if os.name == "nt":  # keep Windows backslashes; strip surrounding quotes
        return [part.strip('"') for part in shlex.split(command, posix=False)]
    return shlex.split(command)


class PartsMCP:
    """`transport` overrides the configured URL/command (tests pass the server object for an in-memory link)."""

    def __init__(self, settings: Settings, activity: ActivityLog, transport: Any = None):
        self._settings = settings
        self._activity = activity
        self._transport = transport
        self._client: Client | None = None
        self.connected = False

    def _make_transport(self) -> Any:
        if self._transport is not None:
            return self._transport
        if self._settings.parts_mcp_url:
            return self._settings.parts_mcp_url
        cmd, *args = _split_command(self._settings.parts_mcp_command or "")
        return StdioTransport(command=cmd, args=args, log_file=Path(os.devnull))

    async def connect(self, registry: ToolRegistry) -> bool:
        """Discover tools. If the server is down, log it and carry on without parts tools."""
        try:
            client = Client(self._make_transport())
            await asyncio.wait_for(client.__aenter__(), CONNECT_TIMEOUT_S)
            tools = await client.list_tools()
        except Exception as e:
            self._activity.record("orchestrator", "error",
                                  f"Parts MCP server unavailable ({type(e).__name__}); parts tools disabled")
            return False
        self._client = client
        for t in tools:
            registry.register(Tool(
                name=t.name,
                description=t.description or "",
                parameters=t.input_schema or {"type": "object", "properties": {}},
                handler=self._handler(t.name),
                source="mcp",
            ))
        self.connected = True
        self._activity.record("orchestrator", "tool_call", f"Parts MCP connected: {len(tools)} tools ({', '.join(t.name for t in tools)})")
        return True

    def _handler(self, name: str):
        async def handle(args: dict[str, Any]) -> Any:
            assert self._client is not None
            result = await self._client.call_tool(name, args, raise_on_error=False)
            text = " ".join(getattr(c, "text", "") for c in (result.content or [])).strip()
            if result.is_error:
                return {"error": text or f"{name} failed"}
            sc = result.structured_content
            if sc is not None:
                return sc["result"] if set(sc) == {"result"} else sc
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"text": text}

        return handle

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.__aexit__(None, None, None)
            except Exception:
                pass
            self._client = None
