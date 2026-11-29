"""Draft and review customer updates without a delivery provider."""

import re

from fastapi import HTTPException
from pydantic import BaseModel, Field

from orchestrator.context import Context
from orchestrator.models import Action, utcnow

AGENT = "staff_message_draft"
REQUEST = re.compile(r"\b(draft|write|compose)\b.*\b(message|text|email|update)\b", re.I)
SERVICE_ID = re.compile(r"\bS\d{3,}\b", re.I)
ETA = re.compile(r"\b(\d{1,3}|one|two|three|four|five|six|seven)\s*(?:business\s+)?days?\b", re.I)
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}


class DraftChange(BaseModel):
    revision: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=1000)


class DraftDecision(BaseModel):
    revision: int = Field(ge=1)


def stated_eta(text: str) -> int | None:
    if re.search(r"\b(today|same.day)\b", text, re.I):
        return 0
    match = ETA.search(text)
    if not match:
        return None
    value = match[1].lower()
    days = int(value) if value.isdecimal() else NUMBERS[value]
    return days if days <= 90 else None


def draft_facts(ctx: Context, service_id: str):
    service = ctx.repos.services.get(service_id)
    if service is None:
        raise HTTPException(404, "That service request wasn’t found.")
    customer = ctx.repos.customers.get(service.customer_id)
    if not customer or not customer.contactable:
        raise HTTPException(409, "This customer can’t be contacted.")
    return service, customer


def render_update(name: str, vehicle: str, days: int, tone: str) -> str:
    eta = "later today" if days == 0 else f"in {days} {'day' if days == 1 else 'days'}"
    if tone == "short":
        return f"Hi {name}, the part for your {vehicle} is estimated to arrive {eta}. We’ll let you know when it arrives."
    if tone == "formal":
        return f"Hello {name}, we’re writing with an update on your {vehicle}. We expect the part to arrive {eta} and will contact you once it’s here."
    return f"Hi {name}, a quick update on your {vehicle}: we expect the part to arrive {eta}. Thanks for your patience. We’ll let you know once it’s here."


def make_draft(ctx: Context, service_id: str, days: int) -> Action:
    service, customer = draft_facts(ctx, service_id)
    vehicle = f"{service.vehicle.make} {service.vehicle.model}"
    return ctx.create_action(Action(
        type="customer_update", agent=AGENT,
        entity={"service_id": service_id, "customer_id": customer.customer_id},
        recommendation={"channel": customer.contact_preference, "eta_days": days},
        reasoning_summary="Arrival estimate supplied by staff. Verify it before approving.",
        draft_message=render_update(customer.first_name, vehicle, days, "friendly"),
        draft_revision=1,
    ))


def get_draft(ctx: Context, action_id: str, revision: int | None) -> Action:
    action = ctx.repos.actions.get(action_id)
    if action is None or action.agent != AGENT:
        raise HTTPException(404, "Customer draft not found.")
    if action.draft_revision != revision:
        raise HTTPException(409, "This draft changed. Refresh Approvals and review the latest version.")
    return action


def edit_draft(ctx: Context, action: Action, text: str, *, regenerate: bool) -> Action:
    if action.status != "pending_approval":
        raise HTTPException(409, "Only pending drafts can be edited.")
    text = text.strip()
    if not text:
        raise HTTPException(422, "Enter text or an edit request.")
    recommendation = dict(action.recommendation or {})
    if regenerate:
        service, customer = draft_facts(ctx, action.entity["service_id"])
        days = stated_eta(text)
        tone = next((tone for pattern, tone in (
            (r"formal|professional", "formal"), (r"short|concise|brief", "short"), (r"friendly|warm", "friendly"),
        ) if re.search(pattern, text, re.I)), None)
        if days is None and tone is None:
            raise HTTPException(422, "Try “make it shorter”, “more formal”, or “change ETA to 3 days”, or edit the text directly.")
        days = recommendation["eta_days"] if days is None else days
        recommendation["eta_days"] = days
        text = render_update(customer.first_name, f"{service.vehicle.make} {service.vehicle.model}", days, tone or "friendly")
    updated = action.model_copy(update={
        "draft_message": text, "draft_revision": action.draft_revision + 1, "recommendation": recommendation,
    })
    ctx.repos.actions.update(updated)
    return updated


def simulate_send(ctx: Context, action: Action) -> Action:
    if action.status != "approved":
        raise HTTPException(409, "Approve the draft before sending.")
    if action.sent_at:
        return action
    _, customer = draft_facts(ctx, action.entity["service_id"])
    if customer.contact_preference != (action.recommendation or {}).get("channel"):
        raise HTTPException(409, "Contact preference changed. Create a new draft.")
    sent = action.model_copy(update={"sent_at": utcnow()})
    ctx.repos.actions.update(sent)
    ctx.activity.record(AGENT, "event_received", f"Simulated sending {action.action_id}", entity=action.entity)
    return sent
