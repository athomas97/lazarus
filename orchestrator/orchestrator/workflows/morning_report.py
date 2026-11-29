"""Build an on-demand briefing from the dealership's current demo records."""

import asyncio
import json
import re
from typing import Literal

from openai import AsyncOpenAI, OpenAIError
from pydantic import BaseModel

from orchestrator.context import Context
from orchestrator.models import Action, Lead, ServiceRequest, utcnow
from orchestrator.workflows.lead_revival import compute_pulse

REPORT_MODEL = "google/gemma-4-26b-a4b-it:free"
TOKEN_PATTERN = re.compile(r"\{[^{}]+\}")
APPROVAL_LABELS = {
    "lead_followup": "follow-up draft",
    "parts_recovery": "parts recovery recommendation",
    "customer_update": "customer update",
    "tradein_alert": "trade-in recommendation",
}


class AttentionItem(BaseModel):
    category: Literal["Approvals", "Service", "Leads"]
    record_id: str
    title: str
    detail: str


class MorningReport(BaseModel):
    employee_id: str
    role: Literal["manager"] = "manager"
    headline: str
    summary: str
    lead_ids: list[str]
    service_ids: list[str]
    pending_action_ids: list[str]
    attention_items: list[AttentionItem]


def needs_attention(
    ctx: Context, leads: list[Lead], repairs: list[ServiceRequest], pending: list[Action]
) -> list[AttentionItem]:
    """Surface the oldest approval, longest repair wait, and stalest unqueued lead."""
    items = []
    if pending:
        action = min(pending, key=lambda item: (item.created_at, item.action_id))
        subject = action.entity.get("lead_id") or action.entity.get("service_id") or action.action_id
        lead = ctx.repos.leads.get(subject) if action.type == "lead_followup" else None
        customer = ctx.repos.customers.get(lead.customer_id) if lead else None
        name = customer.name if customer else subject
        items.append(AttentionItem(
            category="Approvals", record_id=action.action_id,
            title=f"Review the {APPROVAL_LABELS[action.type]} for {name}",
            detail=f"{action.action_id} is awaiting approval.",
        ))

    if repairs:
        repair = repairs[0]
        customer = ctx.repos.customers.get(repair.customer_id)
        vehicle = f"{repair.vehicle.make} {repair.vehicle.model}"
        subject = f"{customer.name}’s {vehicle}" if customer else f"the {vehicle}"
        items.append(AttentionItem(
            category="Service", record_id=repair.service_id,
            title=f"Check the repair for {subject}",
            detail=f"Waiting on parts for {repair.days_waiting} days.",
        ))

    queued_leads = {item.entity.get("lead_id") for item in pending if item.type == "lead_followup"}
    lead = min(
        (item for item in leads if item.lead_id not in queued_leads),
        key=lambda item: (item.last_contacted_at, item.lead_id),
        default=None,
    )
    if lead:
        customer = ctx.repos.customers.get(lead.customer_id)
        items.append(AttentionItem(
            category="Leads", record_id=lead.lead_id,
            title=f"Follow up with {customer.name if customer else lead.lead_id}",
            detail="This lead has gone quiet and has no draft awaiting approval.",
        ))
    return items


async def generate_morning_report(
    ctx: Context, employee_id: str, *, openrouter_api_key: str | None = None
) -> MorningReport | None:
    """Return the report for the seeded manager, E001."""
    if employee_id != "E001":
        return None

    now = utcnow()
    leads = []
    for lead in ctx.repos.leads.list():
        if compute_pulse(lead.last_contacted_at, ctx.settings, now) in ("flatlining", "dead"):
            customer = ctx.repos.customers.get(lead.customer_id)
            if customer is not None and customer.contactable:
                leads.append(lead)

    repairs = sorted(
        (service for service in ctx.repos.services.list() if service.status == "waiting_on_parts"),
        key=lambda service: (-service.days_waiting, service.service_id),
    )
    pending = ctx.repos.actions.list("pending_approval")
    attention_items = needs_attention(ctx, leads, repairs, pending)
    facts = {
        "{leads}": f"Leads to follow up on: {len(leads)}.",
        "{repairs}": f"Repairs waiting on parts: {len(repairs)}.",
        "{approvals}": f"Actions awaiting approval: {len(pending)}.",
    }
    if repairs:
        longest_wait = repairs[0]
        facts["{longest_wait}"] = (
            f"The longest wait is {longest_wait.days_waiting} days for the "
            f"{longest_wait.vehicle.make} {longest_wait.vehicle.model}."
        )

    summary = "Good morning. " + " ".join(facts.values())
    if openrouter_api_key:
        summary = await write_spoken_summary(facts, openrouter_api_key) or summary

    return MorningReport(
        employee_id=employee_id,
        headline="Your dealership this morning",
        summary=summary,
        lead_ids=[lead.lead_id for lead in leads],
        service_ids=[repair.service_id for repair in repairs],
        pending_action_ids=[action.action_id for action in pending],
        attention_items=attention_items,
    )


async def write_spoken_summary(facts: dict[str, str], api_key: str) -> str | None:
    """Let the model arrange the briefing while rendering every fact in Python."""
    try:
        async with asyncio.timeout(8):
            async with AsyncOpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=api_key,
                max_retries=0,
            ) as client:
                response = await client.chat.completions.create(
                    model=REPORT_MODEL,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Write a short spoken morning briefing for a dealership manager. "
                                "Use a natural greeting and short transitions as needed. Include each "
                                "provided brace-delimited token exactly once. Each token will be replaced "
                                "with its complete sentence, including punctuation, so put tokens on "
                                "their own or between complete sentences. Use plain text. "
                                "Do not add numbers, facts, or promises."
                            ),
                        },
                        {"role": "user", "content": json.dumps(facts)},
                    ],
                    max_completion_tokens=160,
                )
    except (OpenAIError, TimeoutError):
        return None

    content = response.choices[0].message.content if response.choices else None
    if not content:
        return None
    tokens = TOKEN_PATTERN.findall(content)
    prose = TOKEN_PATTERN.sub("", content)
    if (
        len(content) > 400
        or sorted(tokens) != sorted(facts)
        or any(char.isnumeric() or char in "{}" for char in prose)
    ):
        return None
    return TOKEN_PATTERN.sub(lambda match: facts[match[0]], " ".join(content.split()))
