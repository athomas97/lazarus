"""Lazarus Parts MCP server.

Thin wrappers only: validate input, call matcher, return models.
Run:  uv run python -m parts.server                       (stdio)
      uv run python -m parts.server --http --port 8001    (HTTP, /mcp)
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import TypeVar

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from parts import matcher
from parts.models import (
    DonorVehicle,
    OrderSummary,
    Part,
    PartOption,
    PartsOrder,
    RecoveryComparison,
)

mcp = FastMCP(
    name="lazarus-parts",
    instructions=(
        "Read-only parts data for Lazarus (SIMULATED demo data). Use list_delayed_orders to find "
        "customers stuck waiting on parts, then compare_recovery_options to find a faster compatible "
        "source. Every option needs technician fitment verification and human review; used or donor "
        "parts must be disclosed to the customer. Respect customer_contact_preference."
    ),
)

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

T = TypeVar("T")


def _call(fn: Callable[..., T], *args) -> T:
    """Run a matcher function, turning unknown-id errors into MCP tool errors."""
    try:
        return fn(*args)
    except matcher.UnknownIdError as e:
        raise ToolError(str(e)) from e


def _require_id(kind: str, value: str) -> str:
    value = value.strip()
    if not value:
        raise ToolError(f"{kind} must be a non-empty string")
    return value


@mcp.tool(annotations=READ_ONLY)
def list_delayed_orders(min_days_waiting: int = 7) -> list[OrderSummary]:
    """List open parts orders where the customer has waited at least `min_days_waiting` days.

    Use this first to find customers whose repair is stuck waiting on a parts order.
    Results are sorted by days_waiting, longest wait first. Orders that have already
    arrived are excluded. Data is simulated.
    """
    if min_days_waiting < 0:
        raise ToolError("min_days_waiting must be >= 0")
    return matcher.list_delayed_orders(min_days_waiting)


@mcp.tool(annotations=READ_ONLY)
def get_parts_order(service_id: str) -> PartsOrder:
    """Get the full parts order for one service request (e.g. 'S102').

    Includes status, order date, part cost, repair quote and the customer's contact
    preference. Check customer_contact_preference before drafting any message: if it is
    'do_not_contact', do not contact the customer. Raises an error for an unknown service_id.
    """
    return _call(matcher.get_parts_order, _require_id("service_id", service_id))


@mcp.tool(annotations=READ_ONLY)
def get_part(part_number: str) -> Part:
    """Get catalogue details for a part number (e.g. 'P205'): name, category, OEM cost and fitment.

    `fits` lists the year/make/model ranges the part is catalogued for. This is reference
    data only; use find_compatible_parts for sourcing options. Raises an error for an
    unknown part_number.
    """
    return _call(matcher.get_part, _require_id("part_number", part_number))


@mcp.tool(annotations=READ_ONLY)
def find_compatible_parts(part_number: str, include_donor_vehicles: bool = True) -> list[PartOption]:
    """List every compatible source for a part: new OEM, aftermarket, or a donor vehicle the dealer group owns.

    Options come only from recorded (simulated) compatibility data; compatibility is never
    inferred. Donor vehicles appear only if they are available and the part is harvestable.
    Every option requires technician verification; used/donor parts require customer
    disclosure. Sorted by eta_days, then cost. Use compare_recovery_options instead when
    you want options ranked against a specific customer's current order.
    """
    return _call(matcher.find_compatible_parts, _require_id("part_number", part_number), include_donor_vehicles)


@mcp.tool(annotations=READ_ONLY)
def get_donor_vehicle(vehicle_id: str) -> DonorVehicle:
    """Get details of a dealer-group donor vehicle (e.g. 'V008'): why it is unsellable, where it is,
    its status (available / on_hold / parted_out) and which parts can be harvested from it.

    Use this to explain a donor-vehicle option to a human reviewer. Raises an error for an
    unknown vehicle_id.
    """
    return _call(matcher.get_donor_vehicle, _require_id("vehicle_id", vehicle_id))


@mcp.tool(annotations=READ_ONLY)
def compare_recovery_options(service_id: str) -> RecoveryComparison:
    """Main tool: rank faster or cheaper compatible part sources against a service request's current order.

    Loads the order, finds compatible options (including available donor vehicles) and keeps
    only those that are faster or cheaper than the current order, sorted by eta_days, cost,
    then option_id. Each option includes days_saved and cost_savings versus the current order.
    best_option_id is the top option that is strictly faster, or null if none is (keep the
    current order). `summary` is a ready-made one-line explanation. The result always requires
    human review and technician fitment verification. Raises an error for an unknown service_id.
    """
    return _call(matcher.compare_recovery_options, _require_id("service_id", service_id))


def main() -> None:
    parser = argparse.ArgumentParser(description="Lazarus Parts MCP server (read-only, simulated data)")
    parser.add_argument("--http", action="store_true", help="serve over HTTP instead of stdio")
    parser.add_argument("--host", default="0.0.0.0", help="HTTP bind address (default 0.0.0.0, reachable on the LAN)")
    parser.add_argument("--port", type=int, default=8001, help="HTTP port (default 8001)")
    args = parser.parse_args()

    if args.http:
        mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
