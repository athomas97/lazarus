"""Lead revival: a quiet lead gets a personal follow-up about real, in-stock vehicles, checked before a rep sees it."""

from __future__ import annotations

import json
from datetime import datetime

from pydantic import BaseModel, Field

from orchestrator.agent import FinalTool, load_prompt
from orchestrator.context import Context
from orchestrator.guardrails import check_contact, check_vehicle_message, draft_with_guardrails
from orchestrator.models import Action, Pulse, utcnow

AGENT = "lead_revival"
TOOLS = ["get_lead", "get_conversation_history", "search_inventory", "get_vehicle"]


def compute_pulse(last_contacted_at: datetime, ctx_settings, now: datetime | None = None) -> Pulse:
    """Days since last contact → pulse, using the .env thresholds. Plain code, never the AI."""
    days = ((now or utcnow()) - last_contacted_at).days
    if days >= ctx_settings.lead_dead_days:
        return "dead"
    if days >= ctx_settings.lead_flatline_days:
        return "flatlining"
    if days >= ctx_settings.lead_weak_days:
        return "weak"
    return "healthy"


class FollowupDraft(BaseModel):
    message: str = Field(min_length=1, description="The follow-up message to the customer.")
    vehicle_ids: list[str] = Field(default_factory=list, description="Ids of every vehicle the message mentions.")


SUBMIT = FinalTool("submit_followup", "Submit the final follow-up message and the ids of the vehicles it mentions.",
                   FollowupDraft)


async def run(ctx: Context, lead_id: str, pulse: str) -> Action | None:
    entity = {"lead_id": lead_id}
    lead = ctx.repos.leads.get(lead_id)
    if lead is None:
        ctx.activity.record(AGENT, "error", f"unknown lead {lead_id}", entity=entity)
        return None
    customer = ctx.repos.customers.get(lead.customer_id)
    # Plain-code gate, before any AI call.
    if customer is None or not customer.contactable:
        ctx.activity.record(AGENT, "guardrail", "customer has opted out or asked not to be contacted; no draft",
                            entity=entity)
        return None
    if ctx.pending_action("lead_followup", "lead_id", lead_id):
        ctx.activity.record(AGENT, "guardrail", "a follow-up is already awaiting approval; skipped", entity=entity)
        return None

    if not customer.accepts_written_messages:
        ctx.activity.record(AGENT, "guardrail", "customer prefers a phone call; no written draft", entity=entity)
        return None
    channel = customer.contact_preference
    user_context = json.dumps({
        "lead_id": lead_id,
        "pulse": pulse,
        "days_since_contact": (utcnow() - lead.last_contacted_at).days,
        "customer": {"name": customer.name},
        "channel": channel,
        "conversation_history": [m.model_dump(mode="json") for m in ctx.repos.leads.history(lead_id)],
    })

    def check(draft: FollowupDraft) -> list[str]:
        # Re-read the customer: an opt-out may have arrived while the agent was drafting.
        return (check_contact(ctx.repos.customers.get(lead.customer_id), channel)
                + check_vehicle_message(ctx, draft.message, draft.vehicle_ids))

    draft, report, _ = await draft_with_guardrails(
        ctx, agent=AGENT, route="LEAD_DRAFT", system_prompt=load_prompt("lead_revival", channel=channel),
        user_context=user_context, tools=TOOLS, final_tool=SUBMIT, entity=entity, check=check,
        tone=lambda d: d.message,
    )
    if draft is None:
        return None
    return ctx.create_action(Action(
        type="lead_followup",
        agent=AGENT,
        entity=entity,
        recommendation={"channel": channel, "vehicle_ids": draft.vehicle_ids, "pulse": pulse},
        draft_message=draft.message,
        guardrail_report=report,
        reasoning_summary=f"Lead is {pulse}; follow-up references only available inventory at exact prices.",
    ))
