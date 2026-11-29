"""Read-only projections of dealership demo data for Ask Lazarus."""

import asyncio
import re
import sqlite3
from contextlib import closing
from collections.abc import Callable
from typing import Literal

from orchestrator.context import Context
from orchestrator.models import utcnow
from orchestrator.workflows.lead_revival import compute_pulse
from orchestrator.workflows.morning_report import generate_morning_report

DeskTopic = Literal["vehicles", "leads", "service", "approvals", "briefing", "overview", "dealerships", "suppliers", "parts_reuse"]
TOPICS = {"vehicles", "leads", "service", "approvals", "briefing", "overview", "dealerships", "suppliers", "parts_reuse"}
REUSE_TOPICS = {"dealerships", "suppliers", "parts_reuse"}
REFERENCE = re.compile(r"\b[VALS]\d{3,}\b", re.IGNORECASE)
PRIVATE_REQUEST = re.compile(
    r"\b(api[ -]?keys?|passwords?|credentials?|secret[ -]?keys?|access tokens?|"
    r"phone numbers?|e-?mail addresses?|home addresses?|private messages?|"
    r"customer contact details|conversation transcripts?)\b",
    re.IGNORECASE,
)


def safe_question(question: str) -> str:
    question = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[redacted]", question, flags=re.I)
    question = re.sub(r"(?<!\w)(?:\+?\d[ .()-]*){7,15}(?!\w)", "[redacted]", question)
    return re.sub(r"\b(?:sk-|ghp_|gho_)[a-zA-Z0-9_-]{12,}", "[redacted]", question)


def local_desk_topic(question: str) -> DeskTopic | None:
    reference = REFERENCE.search(question)
    if reference:
        return {"V": "vehicles", "L": "leads", "S": "service", "A": "approvals"}[reference[0][0].upper()]
    text = question.casefold()
    if re.search(r"\b(dealerships?|partners?)\b", text) and re.search(r"\b(which|what|list|work(?:ing)? with)\b", text):
        return "dealerships"
    if re.search(r"\b(suppliers?|vendors?)\b", text):
        return "suppliers"
    if re.search(r"\b(salvage|trade-ins?|reused|recovery savings|partner deals?)\b", text):
        return "parts_reuse"
    if re.search(r"\b(briefing|morning report|what needs attention|what should i do first)\b", text):
        return "briefing"
    if re.search(r"\b(approvals?|approve|approved|rejected|pending actions?)\b", text):
        return "approvals"
    if re.search(r"\b(leads?|sales follow-ups?|flatlining)\b", text):
        return "leads"
    if re.search(r"\b(repairs?|service requests?|repair queue)\b", text):
        return "service"
    if not re.search(r"\b(parts?|fit|fitment)\b", text) and re.search(
        r"\b(vehicles?|cars?|trucks?|suvs?|sedans?|f-?150|inventory for sale)\b", text
    ):
        return "vehicles"
    if re.search(r"\b(dashboard|overview|dealership status)\b", text):
        return "overview"
    return None


def desk_rows(ctx: Context, topic: DeskTopic) -> list[dict]:
    repos = ctx.repos
    if topic == "vehicles":
        return [
            dict(id=v.vehicle_id, vehicle=v.display_name, body_style=v.body_style,
                 status=v.status, price_cad=v.price, mileage_km=v.mileage_km, location=v.location)
            for v in repos.inventory.list()
        ]
    if topic == "leads":
        now = utcnow()
        return [
            dict(id=lead.lead_id, source=lead.source, vehicle_id=lead.interested_vehicle_id,
                 pulse=compute_pulse(lead.last_contacted_at, ctx.settings, now),
                 days_since_contact=max(0, (now - lead.last_contacted_at).days))
            for lead in repos.leads.list()
        ]
    if topic == "service":
        return [
            dict(id=s.service_id, vehicle=f"{s.vehicle.year} {s.vehicle.make} {s.vehicle.model}",
                 status=s.status, part_number=s.part_number, days_waiting=s.days_waiting,
                 quote_cad=s.repair_quote_total)
            for s in sorted(repos.services.list(), key=lambda s: (-s.days_waiting, s.service_id))
        ]
    if topic == "approvals":
        return [
            dict(id=a.action_id, type=a.type, status=a.status,
                 lead_id=a.entity.get("lead_id"), service_id=a.entity.get("service_id"))
            for a in repos.actions.list()
        ]
    return []


def reuse_rows(topic: DeskTopic, connect: Callable[[], sqlite3.Connection]) -> list[dict]:
    """Project public business fields from the parts-reuse module’s shared tables."""
    with closing(connect()) as db:
        if topic == "dealerships":
            return [dict(row) for row in db.execute("SELECT id, name, city FROM pr_dealerships ORDER BY id")]
        if topic == "suppliers":
            return [dict(row) for row in db.execute(
                "SELECT id, name, country, kind, delivery_days FROM pr_suppliers ORDER BY id"
            )]
        return [dict(row) for row in db.execute(
            "SELECT 'parts-reuse' AS id, "
            "(SELECT count(*) FROM pr_parts WHERE status = 'available' AND (dealership_id = 1 OR shared = 1)) AS visible_stock, "
            "(SELECT count(*) FROM pr_approvals WHERE status = 'approved') AS reused_parts, "
            "(SELECT coalesce(sum(savings), 0) FROM pr_approvals WHERE status = 'approved') AS savings_cad, "
            "(SELECT count(*) FROM pr_trade_requests WHERE status = 'accepted') AS accepted_partner_deals"
        )]


def select_rows(topic: DeskTopic, question: str, rows: list[dict]) -> list[dict]:
    references = {match.upper() for match in REFERENCE.findall(question)}
    if references:
        return [row for row in rows if any(
            row.get(field) in references for field in ("id", "lead_id", "service_id", "vehicle_id")
        )]
    text = question.casefold()
    if topic == "approvals" and re.search(r"\b(pending|waiting|awaiting|needs approval)\b", text):
        return [row for row in rows if row["status"] == "pending_approval"]
    if topic == "service" and re.search(r"\b(delayed|waiting|backlogged|longest)\b", text):
        return [row for row in rows if row["status"] == "waiting_on_parts"]
    if topic == "vehicles" and re.search(r"\b(available|in stock|for sale)\b", text):
        return [row for row in rows if row["status"] == "available"]
    return rows


def format_rows(topic: DeskTopic, rows: list[dict]) -> str:
    if not rows:
        return f"I found no matching {topic} records in this demo."
    details = [
        str(row["id"]) + " · " + " · ".join(
            f"{key.replace('_', ' ')}: {value.replace('_', ' ') if isinstance(value, str) else value}"
            for key, value in row.items() if key != "id" and value is not None
        )
        for row in rows[:4]
    ]
    return f"{len(rows)} {topic} record{'s' if len(rows) != 1 else ''}.\n" + "\n".join(details)


async def answer_desk_question(
    ctx: Context, topic: DeskTopic, question: str, *, connect: Callable[[], sqlite3.Connection],
) -> str:
    if topic == "briefing":
        report = await generate_morning_report(ctx, "E001")
        if not report:
            return "There’s no morning briefing available."
        first = report.attention_items[0] if report.attention_items else None
        return f"{report.summary}\nFirst priority: {first.title.rstrip('.')}. {first.detail}" if first else report.summary
    if topic in REUSE_TOPICS:
        try:
            rows = await asyncio.to_thread(reuse_rows, topic, connect)
        except sqlite3.Error:
            return "The Parts Reuse records aren’t available to this dashboard right now."
        if topic == "dealerships":
            return (
                "The Parts Reuse directory lists:\n" + "\n".join(f"{row['name']} · {row['city']}" for row in rows)
                if rows else "The Parts Reuse dealership directory is empty."
            )
        if topic == "suppliers":
            return "The supplier directory lists:\n" + "\n".join(
                f"{row['name']} · {row['country']} · typical delivery {row['delivery_days']} days"
                for row in rows
            ) if rows else "The supplier directory is empty."
        totals = rows[0]
        return (
            f"{totals['visible_stock']} parts are available from our stock or shared by partner dealers. "
            f"The network has approved {totals['reused_parts']} reuses, recording CAD "
            f"${totals['savings_cad']:,.2f} in savings, and accepted {totals['accepted_partner_deals']} partner deals."
        )
    if topic == "overview":
        available = sum(row["status"] == "available" for row in desk_rows(ctx, "vehicles"))
        leads = len(desk_rows(ctx, "leads"))
        repairs = len(desk_rows(ctx, "service"))
        pending = sum(row["status"] == "pending_approval" for row in desk_rows(ctx, "approvals"))
        return f"{available} vehicles available, {leads} leads, {repairs} repairs, and {pending} pending approvals."
    rows = select_rows(topic, question, desk_rows(ctx, topic))
    if re.search(r"\b(how many|count)\b", question, re.IGNORECASE):
        return f"I found {len(rows)} matching {topic} records."
    return format_rows(topic, rows)
