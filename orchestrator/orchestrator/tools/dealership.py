"""Local dealership tools, backed only by repository interfaces."""

from __future__ import annotations

from typing import Any

from orchestrator.repos.interfaces import Repos
from orchestrator.tools.registry import Tool, ToolInputError, ToolRegistry


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


_STR = {"type": "string"}


def register_dealership_tools(registry: ToolRegistry, repos: Repos) -> None:
    def customer_brief(customer_id: str) -> dict | None:
        c = repos.customers.get(customer_id)
        return None if c is None else {"customer_id": c.customer_id, "name": c.name,
                                       "contact_preference": c.contact_preference, "opted_out": c.opted_out}

    async def get_lead(args):
        lead = repos.leads.get(args["lead_id"])
        if lead is None:
            raise ToolInputError(f"Unknown lead_id '{args['lead_id']}'")
        return {**lead.model_dump(mode="json"), "customer": customer_brief(lead.customer_id)}

    async def get_conversation_history(args):
        if repos.leads.get(args["lead_id"]) is None:
            raise ToolInputError(f"Unknown lead_id '{args['lead_id']}'")
        return [m.model_dump(mode="json") for m in repos.leads.history(args["lead_id"])]

    async def search_inventory(args):
        vehicles = repos.inventory.search(
            make=args.get("make"), model=args.get("model"), body_style=args.get("body_style"), max_price=args.get("max_price")
        )
        return [v.model_dump(mode="json") for v in vehicles]

    async def get_vehicle(args):
        v = repos.inventory.get(args["vehicle_id"])
        if v is None:
            raise ToolInputError(f"Unknown vehicle_id '{args['vehicle_id']}'")
        return v.model_dump(mode="json")

    async def get_customer(args):
        c = repos.customers.get(args["customer_id"])
        if c is None:
            raise ToolInputError(f"Unknown customer_id '{args['customer_id']}'")
        return c.model_dump(mode="json")

    async def get_service_request(args):
        s = repos.services.get(args["service_id"])
        if s is None:
            raise ToolInputError(f"Unknown service_id '{args['service_id']}'")
        return {**s.model_dump(mode="json"), "customer": customer_brief(s.customer_id)}

    tools = [
        Tool("get_lead", "Get a sales lead, including the customer's name, contact preference and opt-out status.",
             _obj({"lead_id": _STR}, ["lead_id"]), get_lead),
        Tool("get_conversation_history", "Get the message history with a lead, oldest first.",
             _obj({"lead_id": _STR}, ["lead_id"]), get_conversation_history),
        Tool("search_inventory",
             "Search vehicles that are currently AVAILABLE (sold vehicles are never returned). All filters are optional.",
             _obj({"make": _STR, "model": _STR, "body_style": {"type": "string", "enum": ["suv", "truck", "sedan"]},
                   "max_price": {"type": "number"}}), search_inventory),
        Tool("get_vehicle", "Get one vehicle by id, including its status (available, sold or pending) and exact price.",
             _obj({"vehicle_id": _STR}, ["vehicle_id"]), get_vehicle),
        Tool("get_customer", "Get a customer's details and contact preference.",
             _obj({"customer_id": _STR}, ["customer_id"]), get_customer),
        Tool("get_service_request",
             "Get a service request: vehicle, part, days waiting, repair quote and the customer's name and contact preference.",
             _obj({"service_id": _STR}, ["service_id"]), get_service_request),
    ]
    for t in tools:
        registry.register(t)
