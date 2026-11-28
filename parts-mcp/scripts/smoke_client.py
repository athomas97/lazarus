"""Smoke test: connect to the Parts MCP server, list tools, call each one, pretty-print JSON.

    uv run python scripts/smoke_client.py                              # spawns the server over stdio
    uv run python scripts/smoke_client.py --url http://localhost:8001/mcp   # an already-running HTTP server
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

PROJECT_ROOT = Path(__file__).resolve().parent.parent

CALLS = [
    ("list_delayed_orders", {}),
    ("get_parts_order", {"service_id": "S102"}),
    ("get_part", {"part_number": "P205"}),
    ("find_compatible_parts", {"part_number": "P205"}),
    ("get_donor_vehicle", {"vehicle_id": "V008"}),
    ("compare_recovery_options", {"service_id": "S102"}),
]


async def main(url: str | None) -> None:
    transport = url or StdioTransport(command=sys.executable, args=["-m", "parts.server"], cwd=str(PROJECT_ROOT))
    async with Client(transport) as client:
        tools = await client.list_tools()
        print("== tools ==")
        for t in tools:
            print(f"  {t.name}")

        for name, args in CALLS:
            result = await client.call_tool(name, args)
            data = result.structured_content
            if set(data) == {"result"}:
                data = data["result"]
            print(f"\n== {name}({', '.join(f'{k}={v!r}' for k, v in args.items())}) ==")
            print(json.dumps(data, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", help="HTTP MCP endpoint, e.g. http://localhost:8001/mcp (default: spawn over stdio)")
    asyncio.run(main(parser.parse_args().url))
