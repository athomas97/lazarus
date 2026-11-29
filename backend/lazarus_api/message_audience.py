"""Resolve staff-specified audiences against the demo records."""

import asyncio
import re
from typing import Literal

from fastapi import HTTPException
from openai import AsyncOpenAI, OpenAIError
from pydantic import BaseModel, Field

from orchestrator.context import Context
from orchestrator.models import utcnow
from orchestrator.workflows.lead_revival import compute_pulse

from .sms import normalize_sms, sms_size

GROUPS = {
    "dead": ("dead",), "cold": ("dead", "flatlining"), "weak": ("weak",),
    "flatlining": ("flatlining",), "healthy": ("healthy",),
    "active": ("healthy", "weak"), "all leads": ("healthy", "weak", "flatlining", "dead"),
    "pending": (), "hot": (),
}


class AudienceIn(BaseModel):
    audience: str = Field(min_length=1, max_length=300)
    topic: str = Field(min_length=1, max_length=500)


class Recipient(BaseModel):
    kind: Literal["customer", "employee"]
    id: str
    name: str
    channel: str


class CallContact(BaseModel):
    name: str
    customer_id: str
    service_id: str | None = None


class ResolvedAudience(BaseModel):
    recipients: list[Recipient]
    call_contacts: list[CallContact]
    opted_out_count: int


class AudienceDraftIn(BaseModel):
    call_contacts: list[CallContact] = Field(default_factory=list, max_length=30)
    recipients: list[Recipient] = Field(min_length=1, max_length=30)
    text: str = Field(min_length=1, max_length=1000)


def recipient_for(ctx: Context, kind: str, record_id: str) -> Recipient | None:
    if kind == "customer":
        record = ctx.repos.customers.get(record_id)
        if record and record.accepts_written_messages:
            return Recipient(kind="customer", id=record_id, name=record.name, channel=record.contact_preference)
    else:
        record = ctx.repos.employees.get(record_id)
        if record:
            return Recipient(kind="employee", id=record_id, name=record.name, channel="internal")
    return None


def resolve_audience(ctx: Context, audience: str) -> ResolvedAudience:
    """Use explicit names, lead groups, and days-since-contact filters."""
    now = utcnow()
    pending = {action.entity.get("lead_id") for action in ctx.repos.actions.list("pending_approval")}
    directory = [
        ("employee", employee.employee_id, employee.name) for employee in ctx.repos.employees.list()
    ] + [("customer", customer.customer_id, customer.name) for customer in ctx.repos.customers.list()]
    matches = {}

    for clause in re.split(r"[,;]|\b(?:and|or|plus)\b", audience.casefold()):
        clause = re.sub(r"[^\w\s'-]", " ", clause)
        clause = " ".join(clause.split())
        clause = re.sub(r"^(?:send to|write to|to|include) ", "", clause)
        if not clause:
            continue
        days = re.search(r"\b(over|more than|at least|under|less than|at most) (\d+) days?(?: since (?:last )?contact)?$", clause)
        if days:
            clause = re.sub(r" (?:with|inactive for|quiet for|for)$", "", clause[:days.start()].strip())

        group = re.fullmatch(r"(?:the |all )?(dead|cold|weak|flatlining|healthy|active|pending|hot)(?: leads?)?(?: (?:approval|approvals))?", clause)
        lead_group = group[1] if group else {
            "leads": "all leads", "all leads": "all leads", "leads with pending approval": "pending",
            "leads awaiting approval": "pending", "leads with hot replies": "hot",
        }.get(clause)
        matched = []
        if lead_group:
            limit = int(days[2]) if days else 0
            for lead in ctx.repos.leads.list():
                age = (now - lead.last_contacted_at).days
                if days and not {
                    "over": age > limit, "more than": age > limit, "at least": age >= limit,
                    "under": age < limit, "less than": age < limit, "at most": age <= limit,
                }[days[1]]:
                    continue
                pulse = compute_pulse(lead.last_contacted_at, ctx.settings, now)
                if (pulse in GROUPS[lead_group] or
                    lead_group == "pending" and lead.lead_id in pending or
                    lead_group == "hot" and lead.tag == "hot"):
                    matched.append(("customer", lead.customer_id))
        elif not days and (staff := re.fullmatch(r"(?:(?:all|the) )?(management|sales|service|parts)?\s*(?:team|staff|employees)|(?:all )?(managers)", clause)):
            department = staff[1] or ("management" if staff[2] else None)
            matched = [("employee", item.employee_id) for item in ctx.repos.employees.list()
                       if not department or item.department == department]
        elif not days:
            name = re.sub(r"^(?:employee|customer) ", "", clause)
            candidates = [(kind, record_id) for kind, record_id, full_name in directory
                          if name in (record_id.casefold(), full_name.casefold())]
            if not candidates:
                candidates = [(kind, record_id) for kind, record_id, full_name in directory
                              if name in full_name.casefold().split()]
            if len(candidates) != 1:
                detail = f"More than one person matches “{clause}”. Use a full name or ID." if candidates else (
                    f"I couldn’t match “{clause}”. Try a full name, a lead status, or a team.")
                raise HTTPException(422, detail)
            matched = candidates
        else:
            raise HTTPException(422, f"I couldn’t match the filter “{clause}”.")

        matches.update(dict.fromkeys(matched))

    recipients = []
    call_contacts = []
    opted_out_count = 0
    for kind, record_id in matches:
        recipient = recipient_for(ctx, kind, record_id)
        if recipient:
            recipients.append(recipient)
        elif kind == "customer" and (customer := ctx.repos.customers.get(record_id)):
            if not customer.contactable:
                opted_out_count += 1
            elif customer.contact_preference == "phone":
                repair = next((item for item in ctx.repos.services.list() if item.customer_id == record_id), None)
                call_contacts.append(CallContact(name=customer.name, customer_id=record_id,
                                                 service_id=repair.service_id if repair else None))

    if not recipients and not call_contacts:
        raise HTTPException(422, "No eligible recipients matched. Customers who opted out are excluded.")
    if len(recipients) + len(call_contacts) > 30:
        raise HTTPException(422, "Narrow the audience to 30 recipients or fewer.")
    return ResolvedAudience(recipients=recipients, call_contacts=call_contacts, opted_out_count=opted_out_count)


def confirm_call_contacts(ctx: Context, contacts: list[CallContact]) -> list[CallContact]:
    confirmed = {}
    for contact in contacts:
        customer = ctx.repos.customers.get(contact.customer_id)
        repair = ctx.repos.services.get(contact.service_id) if contact.service_id else None
        if (not customer or not customer.contactable or customer.contact_preference != "phone"
                or customer.name != contact.name or (contact.service_id and
                    (not repair or repair.customer_id != customer.customer_id))):
            raise HTTPException(409, "A call contact changed. Review the audience again.")
        confirmed[contact.customer_id] = contact
    return list(confirmed.values())


def confirm_recipients(ctx: Context, recipients: list[Recipient]) -> list[Recipient]:
    confirmed = {}
    for selected in recipients:
        current = recipient_for(ctx, selected.kind, selected.id)
        if current != selected:
            raise HTTPException(409, "A recipient or contact preference changed. Review the recipients again.")
        confirmed[selected.kind, selected.id] = current
    return list(confirmed.values())


async def write_message(topic: str, recipients: list[Recipient], api_key: str | None) -> str:
    topic = topic.strip()
    if not topic:
        raise HTTPException(422, "Describe what the message should say.")
    sms = any(recipient.channel == "sms" for recipient in recipients)
    if api_key:
        try:
            async with asyncio.timeout(8), AsyncOpenAI(
                base_url="https://openrouter.ai/api/v1", api_key=api_key, max_retries=0,
            ) as client:
                response = await client.chat.completions.create(
                    model="nvidia/nemotron-3.5-lightning:free",
                    messages=[
                        {"role": "system", "content": "Write one short dealership message. Return only the message. "
                         "Use only facts and commitments supplied by staff. Address everyone without names. "
                         "Never assume a date, vehicle, price, or offer." + (
                             " Fit one SMS of at most 160 GSM-7 characters. Keep all supplied offer terms." if sms else ""
                         )},
                        {"role": "user", "content": topic},
                    ],
                    max_completion_tokens=220,
                )
                content = response.choices[0].message.content if response.choices else None
                if content and 0 < len(content.strip()) <= 1000:
                    message = normalize_sms(content.strip()) if sms else content.strip()
                    used, limit = sms_size(message)
                    if not sms or used <= limit:
                        return message
        except (TimeoutError, OpenAIError):
            pass
    internal = all(recipient.kind == "employee" for recipient in recipients)
    intro = "Hi team," if internal else "Hello,"
    body = topic if topic.endswith((".", "!", "?")) else topic + "."
    if sms:
        body = normalize_sms(body)
        greeting = f"{intro} {body}"
        used, limit = sms_size(greeting)
        return greeting if used <= limit else body
    return f"{intro}\n\n{body}\n\nThank you."
