"""Trade-in alert: a big repair or a long wait → a short note for the sales rep with 1–2 replacement vehicles."""

from __future__ import annotations

import json

from pydantic import BaseModel, Field

from orchestrator.agent import FinalTool, load_prompt
from orchestrator.context import Context
from orchestrator.guardrails import check_vehicle_message, draft_with_guardrails
from orchestrator.models import Action, ServiceRequest

AGENT = "tradein"
TOOLS = ["get_service_request", "get_customer", "search_inventory", "get_vehicle"]


def tradein_reasons(service: ServiceRequest, settings) -> list[str]:
    """The threshold rule, in plain code."""
    reasons = []
    if service.repair_quote_total > settings.tradein_repair_threshold:
        reasons.append(f"repair quote ${service.repair_quote_total:,.0f} exceeds ${settings.tradein_repair_threshold:,.0f}")
    if service.days_waiting > settings.tradein_wait_days:
        reasons.append(f"waiting {service.days_waiting} days exceeds {settings.tradein_wait_days}")
    return reasons


class TradeinNote(BaseModel):
    message: str = Field(min_length=1, description="Short note for the sales rep.")
    vehicle_ids: list[str] = Field(min_length=1, max_length=2, description="1-2 replacement vehicles from inventory.")


SUBMIT = FinalTool("submit_tradein_note", "Submit the note for the sales rep and the 1-2 vehicles it suggests.", TradeinNote)


async def run(ctx: Context, service_id: str) -> Action | None:
    entity = {"service_id": service_id}
    service = ctx.repos.services.get(service_id)
    if service is None:
        ctx.activity.record(AGENT, "error", f"unknown service request {service_id}", entity=entity)
        return None
    reasons = tradein_reasons(service, ctx.settings)
    if not reasons:
        ctx.activity.record(AGENT, "guardrail", "trade-in rule not met; no alert", entity=entity)
        return None
    ctx.activity.record(AGENT, "guardrail", "trade-in rule fired: " + "; ".join(reasons), entity=entity)
    if ctx.pending_action("tradein_alert", "service_id", service_id):
        ctx.activity.record(AGENT, "guardrail", "a trade-in alert is already awaiting approval; skipped", entity=entity)
        return None

    def check(note: TradeinNote) -> list[str]:
        return check_vehicle_message(ctx, note.message, note.vehicle_ids,
                                     extra_amounts=[service.repair_quote_total])

    note, report, _ = await draft_with_guardrails(
        ctx, agent=AGENT, route="TRADEIN_DRAFT", system_prompt=load_prompt("tradein"),
        user_context=json.dumps({"service_id": service_id, "trigger_reasons": reasons}),
        tools=TOOLS, final_tool=SUBMIT, entity=entity, check=check,
    )
    if note is None:
        return None
    return ctx.create_action(Action(
        type="tradein_alert", agent=AGENT, entity={**entity, "customer_id": service.customer_id},
        recommendation={"vehicle_ids": note.vehicle_ids, "trigger_reasons": reasons},
        draft_message=note.message, guardrail_report=report,
        reasoning_summary="Trade-in rule fired: " + "; ".join(reasons) + ".",
    ))
