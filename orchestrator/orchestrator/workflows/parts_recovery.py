"""Parts recovery: find a faster compatible part via the Parts MCP server and queue it for a technician.

Numbers in the action are copied from the compare_recovery_options tool result, never from AI text.
"""

from __future__ import annotations

import json
from typing import Any

from orchestrator.agent import load_prompt, run_agent
from orchestrator.context import Context
from orchestrator.guardrails import numbers_not_from_tools
from orchestrator.models import Action, Event, GuardrailAttempt

AGENT = "parts_recovery"
MCP_TOOLS = ["get_parts_order", "get_part", "find_compatible_parts", "get_donor_vehicle", "compare_recovery_options"]
TOOLS = ["get_service_request", *MCP_TOOLS]


def _num(x: float) -> float | int:
    return int(x) if float(x).is_integer() else x


def recommendation_from(cmp: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(best option, recommendation) copied straight from a compare_recovery_options result, or None."""
    best_id = cmp.get("best_option_id")
    best = next((o for o in cmp.get("options", []) if o.get("option_id") == best_id), None) if best_id else None
    if best is None:
        return None
    rec = {
        "option_id": best["option_id"],
        "source_type": best["source_type"],
        **({"donor_vehicle_id": best["donor_vehicle_id"]} if best.get("donor_vehicle_id") else {}),
        **({"supplier_id": best["supplier_id"]} if best.get("supplier_id") else {}),
        "part_id": best["part_number"],
        "estimated_savings": _num(best["cost_savings"]),
        "estimated_days_saved": _num(best["days_saved"]),
        "eta_days": _num(best["eta_days"]),
        "cost": _num(best["cost"]),
        "location": best["location"],
        "condition": best["condition"],
        "requires_technician_verification": best["compatibility"]["requires_technician_verification"],
        "requires_customer_disclosure": best["requires_customer_disclosure"],
        "compatibility_basis": best["compatibility"]["basis"],
    }
    return best, rec


def customer_update_text(first_name: str, vehicle: dict, best: dict) -> str:
    used = (" The part is a used original part from a vehicle in our dealer group, and we'll explain the details before anything is installed."
            if best["requires_customer_disclosure"] else "")
    return (f"Hi {first_name}, an update on your {vehicle['year']} {vehicle['make']} {vehicle['model']}: we've located a "
            f"compatible part that could get your repair done about {_num(best['days_saved'])} days sooner. A technician "
            f"is confirming it fits before any work goes ahead, and we'll check with you first.{used}")


def create_recovery_actions(ctx: Context, *, agent: str, service_id: str, cmp: dict[str, Any],
                            ai_summary: str | None, tool_results: list[Any],
                            customer_update: bool = True) -> list[Action]:
    """Shared by the text and voice workflows."""
    entity = {"service_id": service_id}
    picked = recommendation_from(cmp)
    if picked is None:
        ctx.activity.record(agent, "guardrail", f"no faster compatible option: {cmp.get('summary', 'keep the current order')}",
                            entity=entity)
        return []
    if ctx.pending_action("parts_recovery", "service_id", service_id):
        ctx.activity.record(agent, "guardrail", "a parts recommendation is already awaiting approval; skipped", entity=entity)
        return []
    best, rec = picked

    caught: list[str] = []
    summary = cmp["summary"]
    if ai_summary:
        stray = numbers_not_from_tools(ai_summary, tool_results)
        if stray:
            caught.append(f"AI summary quoted numbers not in any tool result ({', '.join(stray)}); used the tool's summary")
        else:
            summary = ai_summary
    ctx.activity.record(agent, "guardrail", "numbers copied from compare_recovery_options" + (f"; {caught[0]}" if caught else ""),
                        entity=entity)
    actions = [ctx.create_action(Action(
        type="parts_recovery", agent=agent, entity=entity, recommendation=rec,
        guardrail_report=[GuardrailAttempt(attempt=1, passed=not caught, caught=caught)],
        reasoning_summary=summary, requires_human_review=True,
    ))]

    if not customer_update:
        return actions
    service = ctx.repos.services.get(service_id)
    customer = ctx.repos.customers.get(service.customer_id) if service else None
    if customer is None or not customer.accepts_written_messages:
        ctx.activity.record(agent, "guardrail", "customer cannot be contacted; no customer update drafted", entity=entity)
    else:
        actions.append(ctx.create_action(Action(
            type="customer_update", agent=agent,
            entity={**entity, "customer_id": customer.customer_id},
            recommendation={"channel": customer.contact_preference, "related_action_id": actions[0].action_id},
            draft_message=customer_update_text(customer.first_name, service.vehicle.model_dump(), best),
            guardrail_report=[GuardrailAttempt(attempt=1, passed=True, caught=[])],
            reasoning_summary="Customer update drafted from the tool result; sent only after approval.",
            requires_human_review=True,
        )))
    return actions


async def run(ctx: Context, service_id: str) -> list[Action]:
    entity = {"service_id": service_id}
    missing = ctx.registry.missing(MCP_TOOLS)
    if missing:
        ctx.activity.record(AGENT, "error", f"Parts MCP tools unavailable ({', '.join(missing)}); cannot evaluate {service_id}",
                            entity=entity)
        return []
    service = ctx.repos.services.get(service_id)
    if service is None:
        ctx.activity.record(AGENT, "error", f"unknown service request {service_id}", entity=entity)
        return []

    result = await run_agent(
        ctx, agent=AGENT, route="PARTS_AGENT", system_prompt=load_prompt("parts_recovery"),
        user_context=json.dumps({"service_id": service_id}), tools=TOOLS,
        max_steps=ctx.settings.agent_max_steps, entity=entity,
    )
    if not result.ok:
        return []
    cmp = next((t.result for t in reversed(result.trace)
                if t.name == "compare_recovery_options" and t.ok and t.result.get("service_id") == service_id), None)
    if cmp is None:
        ctx.activity.record(AGENT, "error", "agent finished without calling compare_recovery_options; no action created",
                            entity=entity)
        return []
    actions = create_recovery_actions(ctx, agent=AGENT, service_id=service_id, cmp=cmp, ai_summary=result.final_text,
                                      tool_results=[t.result for t in result.trace if t.ok])
    await ctx.emit(Event(type="service.recovery_evaluated", payload={"service_id": service_id}))
    return actions
