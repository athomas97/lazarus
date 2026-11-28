"""Build an on-demand briefing from the dealership's current demo records."""

from typing import Literal

from pydantic import BaseModel

from orchestrator.context import Context
from orchestrator.models import utcnow
from orchestrator.workflows.lead_revival import compute_pulse


class MorningReport(BaseModel):
    employee_id: str
    role: Literal["manager"] = "manager"
    headline: str
    summary: str
    lead_ids: list[str]
    service_ids: list[str]
    pending_action_ids: list[str]


def generate_morning_report(ctx: Context, employee_id: str) -> MorningReport | None:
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
    lead_count, repair_count, action_count = len(leads), len(repairs), len(pending)
    summary = (
        f"Good morning. Leads to follow up on: {lead_count}. "
        f"Repairs waiting on parts: {repair_count}. Actions awaiting approval: {action_count}."
    )
    if repairs:
        longest_wait = repairs[0]
        summary += (
            f" The longest wait is {longest_wait.days_waiting} days for the "
            f"{longest_wait.vehicle.make} {longest_wait.vehicle.model}."
        )

    return MorningReport(
        employee_id=employee_id,
        headline="Your dealership this morning",
        summary=summary,
        lead_ids=[lead.lead_id for lead in leads],
        service_ids=[repair.service_id for repair in repairs],
        pending_action_ids=[action.action_id for action in pending],
    )
