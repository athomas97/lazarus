"""Draft and review customer updates without a delivery provider."""

import re

from fastapi import HTTPException
from pydantic import BaseModel, Field

from orchestrator.context import Context
from orchestrator.models import Action, Customer, ServiceRequest, utcnow

from . import message_audience as audiences
from .sms import normalize_sms, sms_size

AGENT = "staff_message_draft"
REQUEST = re.compile(r"\b(draft|write|compose)\b.*\b(message|text|email|update)\b", re.I)
CUSTOMER_ID = re.compile(r"\bC\d{3,}\b", re.I)
SERVICE_ID = re.compile(r"\bS\d{3,}\b", re.I)
ETA = re.compile(r"\b(\d{1,3}|one|two|three|four|five|six|seven)\s*(?:business\s+)?days?\b", re.I)
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}


class DraftChange(BaseModel):
    revision: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=1000)


class ServiceDraftIn(BaseModel):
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


def draft_facts(ctx: Context, service_id: str) -> tuple[ServiceRequest, Customer]:
    service = ctx.repos.services.get(service_id)
    if service is None:
        raise HTTPException(404, "That service request wasn’t found.")
    customer = ctx.repos.customers.get(service.customer_id)
    if not customer or not customer.contactable:
        raise HTTPException(409, "This customer can’t be contacted.")
    if not customer.accepts_written_messages:
        raise HTTPException(409, "This customer prefers a phone call. Open their service record to start a call.")
    return service, customer


def render_update(name: str, vehicle: str, days: int, tone: str) -> str:
    eta = "later today" if days == 0 else f"in {days} {'day' if days == 1 else 'days'}"
    if tone == "short":
        return f"Hi {name}, the part for your {vehicle} is estimated to arrive {eta}. We’ll let you know when it arrives."
    if tone == "formal":
        return f"Hello {name}, we’re writing with an update on your {vehicle}. We expect the part to arrive {eta} and will contact you once it’s here."
    return f"Hi {name}, a quick update on your {vehicle}: we expect the part to arrive {eta}. Thanks for your patience. We’ll let you know once it’s here."


def service_update_text(
    ctx: Context, service: ServiceRequest, customer: Customer, tone: str = "friendly"
) -> str:
    vehicle = f"{service.vehicle.make} {service.vehicle.model}"
    greeting = "Hello" if tone == "formal" else "Hi"
    intro = f"{greeting} {customer.first_name}, an update on your {vehicle}:"
    if service.status != "waiting_on_parts":
        return f"{intro} we’ll be in touch with the next steps for your {service.description.lower()}."

    options = (
        action for action in ctx.repos.actions.list()
        if action.type == "parts_recovery" and action.entity.get("service_id") == service.service_id
        and action.status != "rejected" and action.recommendation
    )
    recovery = max(options, key=lambda action: (action.created_at, action.action_id), default=None)
    if recovery:
        recommendation = recovery.recommendation or {}
        used = recommendation.get("requires_customer_disclosure") or recommendation.get("donor_vehicle_id")
        part = "a used part" if used else "another part"
        fitment = (
            " A technician still needs to verify that it fits before we can proceed."
            if recommendation.get("requires_technician_verification") else ""
        )
        update = f"We found {part} that may arrive sooner for your {service.description.lower()}.{fitment}"
    else:
        update = f"We’re still waiting for a part for your {service.description.lower()}."
    if tone == "short":
        return f"{intro} {update}"
    return f"{intro} {update} We’ll let you know when we can confirm the next step."


def has_sms(recommendation: dict) -> bool:
    return recommendation.get("channel") == "sms" or any(
        recipient["channel"] == "sms" for recipient in recommendation.get("recipients", [])
    )


def require_sms_fit(text: str, recommendation: dict) -> None:
    if has_sms(recommendation):
        used, limit = sms_size(text)
        if used > limit:
            raise HTTPException(422, f"Shorten the message to one SMS ({used}/{limit} units used).")


def generated_service_message(
    ctx: Context, service: ServiceRequest, customer: Customer, days: int | None = None, tone: str = "friendly"
) -> str:
    vehicle = f"{service.vehicle.make} {service.vehicle.model}"
    if customer.contact_preference != "sms":
        if days is not None:
            return render_update(customer.first_name, vehicle, days, tone)
        return service_update_text(ctx, service, customer, tone)
    if days is not None:
        text = render_update(customer.first_name, vehicle, days, "short")
        if tone == "formal":
            text = "Hello" + text.removeprefix("Hi")
    else:
        text = service_update_text(ctx, service, customer, "short").replace(
            "A technician still needs to verify that it fits before we can proceed.",
            "A technician still needs to verify fit."
        )
    return normalize_sms(text)


def preview_service_draft(ctx: Context, service_id: str) -> dict[str, str]:
    service, customer = draft_facts(ctx, service_id)
    return {"text": generated_service_message(ctx, service, customer)}


def make_draft(ctx: Context, service_id: str, days: int | None = None, *, text: str | None = None) -> Action:
    service, customer = draft_facts(ctx, service_id)
    if text is not None:
        text = text.strip()
        if not text:
            raise HTTPException(422, "Enter a customer message.")
    recommendation = {"channel": customer.contact_preference}
    if days is not None:
        recommendation["eta_days"] = days
    message = text or generated_service_message(ctx, service, customer, days)
    require_sms_fit(message, recommendation)
    return ctx.create_action(Action(
        type="customer_update", agent=AGENT,
        entity={"service_id": service_id, "customer_id": customer.customer_id},
        recommendation=recommendation,
        reasoning_summary=(
            "Arrival estimate supplied by staff. Verify it before approving."
            if days is not None else "Prepared from the service record. Review the message before sending."
        ),
        draft_message=message,
        draft_revision=1,
    ))


def make_audience_draft(
    ctx: Context, recipients: list[audiences.Recipient], text: str, call_contacts: list[audiences.CallContact]
) -> Action:
    confirmed = audiences.confirm_recipients(ctx, recipients)
    if not text.strip():
        raise HTTPException(422, "Enter a message.")
    calls = audiences.confirm_call_contacts(ctx, call_contacts)
    recommendation = {
        "recipients": [recipient.model_dump() for recipient in confirmed],
        "call_contacts": [contact.model_dump() for contact in calls],
    }
    require_sms_fit(text.strip(), recommendation)
    return ctx.create_action(Action(
        type="customer_update", agent=AGENT,
        entity={},
        recommendation=recommendation,
        reasoning_summary="Review the message and each recipient before sending.",
        draft_message=text.strip(), draft_revision=1,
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
        if "recipients" in recommendation:
            raise HTTPException(422, "Edit this message directly to revise it.")
        service, customer = draft_facts(ctx, action.entity["service_id"])
        days = stated_eta(text)
        tone = next((tone for pattern, tone in (
            (r"formal|professional", "formal"), (r"short|concise|brief", "short"), (r"friendly|warm", "friendly"),
        ) if re.search(pattern, text, re.I)), None)
        if days is None and tone is None:
            raise HTTPException(422, "Try “make it shorter”, “more formal”, or “change ETA to 3 days”, or edit the text directly.")
        days = recommendation.get("eta_days") if days is None else days
        if days is not None:
            recommendation["eta_days"] = days
        text = generated_service_message(ctx, service, customer, days, tone or "friendly")
    require_sms_fit(text, recommendation)
    updated = action.model_copy(update={
        "draft_message": text, "draft_revision": action.draft_revision + 1, "recommendation": recommendation,
    })
    ctx.repos.actions.update(updated)
    return updated


def validate_delivery(ctx: Context, action: Action) -> None:
    recommendation = action.recommendation or {}
    require_sms_fit(action.draft_message or "", recommendation)
    if "recipients" in recommendation:
        audiences.confirm_recipients(ctx, [audiences.Recipient.model_validate(item) for item in recommendation["recipients"]])
        return
    _, customer = draft_facts(ctx, action.entity["service_id"])
    if customer.contact_preference != recommendation.get("channel"):
        raise HTTPException(409, "Contact preference changed. Create a new draft.")


def simulate_send(ctx: Context, action: Action) -> Action:
    if action.status != "approved":
        raise HTTPException(409, "Approve the draft before sending.")
    if action.sent_at:
        return action
    validate_delivery(ctx, action)
    sent = action.model_copy(update={"sent_at": utcnow()})
    ctx.repos.actions.update(sent)
    ctx.activity.record(AGENT, "event_received", f"Simulated sending {action.action_id}", entity=action.entity)
    return sent
