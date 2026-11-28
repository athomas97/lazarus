"""End-to-end tests through FastMCP's in-memory client, so the MCP layer is exercised too."""

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from parts.server import mcp

EXPECTED_TOOLS = {
    "list_delayed_orders",
    "get_parts_order",
    "get_part",
    "find_compatible_parts",
    "get_donor_vehicle",
    "compare_recovery_options",
}
NON_AVAILABLE_DONORS = {"V009", "V011"}  # on_hold, parted_out


@pytest.fixture
async def client():
    async with Client(mcp) as c:
        yield c


async def call(client: Client, tool: str, **args) -> dict | list:
    """Call a tool and return its JSON (structured content) as plain Python data."""
    result = await client.call_tool(tool, args)
    sc = result.structured_content
    return sc["result"] if set(sc) == {"result"} else sc


async def test_tool_list_is_exactly_the_contract(client):
    tools = await client.list_tools()
    assert {t.name for t in tools} == EXPECTED_TOOLS
    assert len(tools) == 6
    for t in tools:
        assert t.description, f"{t.name} needs a docstring"
        assert t.annotations.read_only_hint is True


async def test_s102_hero(client):
    cmp = await call(client, "compare_recovery_options", service_id="S102")
    best, second = cmp["options"][0], cmp["options"][1]
    assert cmp["best_option_id"] == best["option_id"]
    assert best["donor_vehicle_id"] == "V008"
    assert best["source_type"] == "donor_vehicle"
    assert best["days_saved"] == 7
    assert best["cost_savings"] == 630
    assert second["location"]["city"] == "Edmonton"
    assert second["source_type"] == "supplier_aftermarket"
    assert second["cost"] == 790 and second["eta_days"] == 4
    assert cmp["current"] == {"source": "Ricambi Torino OEM (IT)", "eta_days_remaining": 9, "cost": 850}
    assert "V008" in cmp["summary"] and "Calgary" in cmp["summary"] and "$630" in cmp["summary"]
    assert cmp["requires_human_review"] is True
    assert "Simulated" in cmp["data_disclaimer"]


async def test_s103_supplier_best(client):
    cmp = await call(client, "compare_recovery_options", service_id="S103")
    best = next(o for o in cmp["options"] if o["option_id"] == cmp["best_option_id"])
    assert best["source_type"].startswith("supplier_")
    assert best["supplier_id"] is not None and best["donor_vehicle_id"] is None
    assert all(o["source_type"] != "donor_vehicle" for o in cmp["options"])


async def test_s104_keep_current_order(client):
    cmp = await call(client, "compare_recovery_options", service_id="S104")
    assert cmp["best_option_id"] is None
    assert "Keep the current order" in cmp["summary"]


@pytest.mark.parametrize("part_number", ["P205", "P206", "P330", "P333", "P518", "P519"])
async def test_unavailable_donors_never_returned(client, part_number):
    options = await call(client, "find_compatible_parts", part_number=part_number)
    assert not {o["donor_vehicle_id"] for o in options} & NON_AVAILABLE_DONORS


async def test_unavailable_donors_never_in_comparisons(client):
    for order in await call(client, "list_delayed_orders", min_days_waiting=0):
        cmp = await call(client, "compare_recovery_options", service_id=order["service_id"])
        assert not {o["donor_vehicle_id"] for o in cmp["options"]} & NON_AVAILABLE_DONORS


async def test_list_delayed_orders_default(client):
    orders = await call(client, "list_delayed_orders")
    ids = [o["service_id"] for o in orders]
    assert "S105" not in ids
    assert {"S102", "S103", "S104", "S106", "S107"} <= set(ids)
    waits = [o["days_waiting"] for o in orders]
    assert waits == sorted(waits, reverse=True)


async def test_s106_do_not_contact_returned_normally(client):
    order = await call(client, "get_parts_order", service_id="S106")
    assert order["customer_contact_preference"] == "do_not_contact"
    cmp = await call(client, "compare_recovery_options", service_id="S106")
    assert cmp["best_option_id"] is not None


async def test_safety_flags_on_every_option(client):
    parts = ["P205", "P206", "P110", "P115", "P330", "P333", "P412", "P518", "P519", "P621"]
    seen = 0
    for pn in parts:
        for o in await call(client, "find_compatible_parts", part_number=pn):
            seen += 1
            assert o["compatibility"]["requires_technician_verification"] is True
            assert o["compatibility"]["status"] == "compatible_simulated"
            assert o["compatibility"]["basis"]
            if o["condition"] == "used" or o["source_type"] == "donor_vehicle":
                assert o["requires_customer_disclosure"] is True
            assert (o["supplier_id"] is None) != (o["donor_vehicle_id"] is None)
    assert seen > 0


async def test_lookup_tools(client):
    part = await call(client, "get_part", part_number="P205")
    assert part["name"] == "Turbocharger assembly" and part["fits"][0]["model"] == "500X"
    donor = await call(client, "get_donor_vehicle", vehicle_id="V008")
    assert donor["status"] == "available" and "P205" in donor["harvestable_parts"]
    order = await call(client, "get_parts_order", service_id="S102")
    assert order["customer_name"] == "Maria Alvarez"
    assert order["ordered_on"] == "2026-11-09"
    assert order["supplier_country"] == "IT"


@pytest.mark.parametrize(
    "tool,args,message",
    [
        ("get_parts_order", {"service_id": "S999"}, "Unknown service_id 'S999'"),
        ("compare_recovery_options", {"service_id": "S999"}, "Unknown service_id 'S999'"),
        ("get_part", {"part_number": "P999"}, "Unknown part_number 'P999'"),
        ("find_compatible_parts", {"part_number": "P999"}, "Unknown part_number 'P999'"),
        ("get_donor_vehicle", {"vehicle_id": "V999"}, "Unknown vehicle_id 'V999'"),
    ],
)
async def test_unknown_ids_raise_tool_error(client, tool, args, message):
    with pytest.raises(ToolError, match=message):
        await client.call_tool(tool, args)
