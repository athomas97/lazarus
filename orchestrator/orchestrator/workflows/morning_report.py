"""Build an on-demand briefing from the dealership's current demo records."""

import asyncio
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Literal

from openai import AsyncOpenAI, OpenAIError
from pydantic import BaseModel, Field

from orchestrator.context import Context
from orchestrator.models import Action, Lead, ServiceRequest, utcnow
from orchestrator.workflows.lead_revival import compute_pulse

REPORT_MODEL = "google/gemma-4-26b-a4b-it:free"
TOKEN_PATTERN = re.compile(r"\{[^{}]+\}")
TRANSITION_PATTERN = re.compile(
    r"(?:\s|[.!,:]|good morning|start here|next|also|finally|after that)*", re.I
)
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


class RevivalDay(BaseModel):
    date: str
    revived: int
    positive_replies: int


class MorningReport(BaseModel):
    employee_id: str
    role: Literal["manager"] = "manager"
    headline: str
    summary: str
    lead_ids: list[str]
    service_ids: list[str]
    pending_action_ids: list[str]
    attention_items: list[AttentionItem]
    revival_trend: list[RevivalDay] = Field(default_factory=list)
    recent_drafts: int = 0
    recent_donor_matches: int = 0


def needs_attention(
    ctx: Context, leads: list[Lead], repairs: list[ServiceRequest], pending: list[Action]
) -> list[AttentionItem]:
    """Rank repair opportunities, actionable sales leads, and remaining approvals."""
    items = []
    used_actions = set()
    recovery = {
        action.entity.get("service_id"): action
        for action in ctx.repos.actions.list()
        if action.type == "parts_recovery" and action.status != "rejected" and action.recommendation
    }
    repair = next((item for item in repairs if item.service_id in recovery), repairs[0] if repairs else None)
    if repair:
        customer = ctx.repos.customers.get(repair.customer_id)
        vehicle = f"{repair.vehicle.make} {repair.vehicle.model}"
        subject = f"{customer.name}’s {vehicle}" if customer else vehicle
        action = recovery.get(repair.service_id)
        details = f"{repair.days_waiting} days for the {vehicle}."
        if action:
            recommendation = action.recommendation or {}
            days = recommendation.get("estimated_days_saved")
            savings = recommendation.get("estimated_savings")
            opportunity = ["A donor part is available for technician review."]
            if isinstance(days, (int, float)) and days > 0:
                opportunity.append(f"It could arrive {days:g} days sooner.")
            if isinstance(savings, (int, float)) and savings > 0:
                opportunity.append(f"Estimated savings are ${savings:,.0f}.")
            details += " " + " ".join(opportunity)
            used_actions.add(action.action_id)
        items.append(AttentionItem(
            category="Service", record_id=repair.service_id,
            title=f"Review the donor option for {subject}" if action else f"Check the parts delay for {subject}",
            detail=(f"{customer.name} has been waiting {details}" if customer else f"Parts wait is {details}"),
        ))

    queued = {action.entity.get("lead_id"): action for action in pending if action.type == "lead_followup"}
    for lead in sorted(leads, key=lambda item: (item.tag != "hot", item.lead_id not in queued, item.last_contacted_at)):
        customer = ctx.repos.customers.get(lead.customer_id)
        name = customer.name if customer else lead.lead_id
        draft = queued.get(lead.lead_id)
        if draft:
            used_actions.add(draft.action_id)
        if lead.tag == "hot":
            items.append(AttentionItem(category="Leads", record_id=lead.lead_id,
                                       title=f"Follow up with {name}", detail="The customer sent a positive reply."))
        elif draft:
            details = []
            original = ctx.repos.inventory.get(lead.interested_vehicle_id) if lead.interested_vehicle_id else None
            if original and original.status == "sold":
                details.append(f"The original {original.make} {original.model} sold.")
            for vehicle_id in (draft.recommendation or {}).get("vehicle_ids", []):
                vehicle = ctx.repos.inventory.get(vehicle_id)
                if vehicle and vehicle.status == "available" and vehicle_id != lead.interested_vehicle_id:
                    details.append(f"An available alternative is the {vehicle.display_name}.")
                    break
            details.append("A follow-up draft is ready for approval.")
            items.append(AttentionItem(category="Approvals", record_id=draft.action_id,
                                       title=f"Review the draft for {name}", detail=" ".join(details)))
        else:
            items.append(AttentionItem(category="Leads", record_id=lead.lead_id,
                                       title=f"Follow up with {name}", detail="This lead has gone quiet."))
        break

    for action in sorted(pending, key=lambda item: (item.created_at, item.action_id)):
        if action.action_id in used_actions or action.type == "lead_followup":
            continue
        service_id = action.entity.get("service_id")
        service = ctx.repos.services.get(service_id) if service_id else None
        customer = ctx.repos.customers.get(service.customer_id) if service else None
        name = f" for {customer.name}" if customer else ""
        items.append(AttentionItem(category="Approvals", record_id=action.action_id,
                                   title=f"Review the {APPROVAL_LABELS[action.type]}{name}",
                                   detail="Ready for staff review."))
    return items[:3]


def revival_trend(ctx: Context, actions: list[Action], now: datetime) -> list[RevivalDay]:
    cutoff = now.date() - timedelta(days=6)
    revived = defaultdict(set)
    replies = defaultdict(set)
    for action in actions:
        if action.type == "lead_followup" and action.status == "approved" and action.decided_at and action.entity.get("lead_id"):
            revived[action.decided_at.date()].add(action.entity["lead_id"])
    for event in ctx.activity.since(0):
        if event.agent == "reply_tagging" and event.entity.get("reply_tag") == "hot" and event.entity.get("lead_id"):
            replies[event.ts.date()].add(event.entity["lead_id"])
    observed = sorted(day for day in revived.keys() | replies.keys() if cutoff <= day <= now.date())
    if len(observed) < 2:
        return []
    return [
        RevivalDay(date=day.isoformat(), revived=len(revived[day]), positive_replies=len(replies[day]))
        for day in (observed[0] + timedelta(days=offset) for offset in range((observed[-1] - observed[0]).days + 1))
    ]


async def generate_morning_report(
    ctx: Context, employee_id: str, *, openrouter_api_key: str | None = None
) -> MorningReport | None:
    """Return the report for the seeded manager, E001."""
    if employee_id != "E001":
        return None

    now = utcnow()
    leads = []
    for lead in ctx.repos.leads.list():
        customer = ctx.repos.customers.get(lead.customer_id)
        if customer and customer.contactable and (
            lead.tag == "hot" or compute_pulse(lead.last_contacted_at, ctx.settings, now) in ("flatlining", "dead")
        ):
            leads.append(lead)

    repairs = sorted(
        (service for service in ctx.repos.services.list() if service.status == "waiting_on_parts"),
        key=lambda service: (-service.days_waiting, service.service_id),
    )
    actions = ctx.repos.actions.list()
    pending = [action for action in actions if action.status == "pending_approval"]
    attention_items = needs_attention(ctx, leads, repairs, pending)
    facts = {
        f"{{priority_{index}}}": f"{item.title}. {item.detail}"
        for index, item in enumerate(attention_items, start=1)
    }
    summary = "Start here. " + " ".join(facts.values()) if facts else "You’re caught up. No priorities need your attention."
    recent = [action for action in actions if now.date() - timedelta(days=1) <= action.created_at.date() <= now.date()]

    if openrouter_api_key and facts:
        summary = await write_spoken_summary(facts, openrouter_api_key) or summary

    return MorningReport(
        employee_id=employee_id,
        headline="Your dealership this morning",
        summary=summary,
        lead_ids=[lead.lead_id for lead in leads],
        service_ids=[repair.service_id for repair in repairs],
        pending_action_ids=[action.action_id for action in pending],
        attention_items=attention_items,
        revival_trend=revival_trend(ctx, actions, now),
        recent_drafts=sum(bool(action.draft_message) for action in recent),
        recent_donor_matches=sum(action.type == "parts_recovery" and bool(action.recommendation) for action in recent),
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
                                "Start with {priority_1}. You may use only these transitions: Good morning, Start here, Next, Also, Finally, After that. Include each "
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
        or tokens[0] != "{priority_1}"
        or not TRANSITION_PATTERN.fullmatch(prose)
    ):
        return None
    return TOKEN_PATTERN.sub(lambda match: facts[match[0]], " ".join(content.split()))
