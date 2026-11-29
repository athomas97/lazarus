"""Domain models, events and outputs (Action, ActivityEvent)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


Pulse = Literal["healthy", "weak", "flatlining", "dead"]
ContactPreference = Literal["sms", "email", "phone", "do_not_contact"]

# ---------------------------------------------------------------- events

EventType = Literal["lead.pulse_changed", "lead.reply_received", "parts_order.delayed", "service.recovery_evaluated"]


class Event(BaseModel):
    type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)
    ts: datetime = Field(default_factory=utcnow)


# ---------------------------------------------------------------- dealership data


class Customer(BaseModel):
    customer_id: str
    name: str
    phone: str | None = None
    email: str | None = None
    contact_preference: ContactPreference
    opted_out: bool = False

    @property
    def first_name(self) -> str:
        return self.name.split()[0]

    @property
    def contactable(self) -> bool:
        return not self.opted_out and self.contact_preference != "do_not_contact"

    @property
    def accepts_written_messages(self) -> bool:
        return self.contactable and self.contact_preference in ("sms", "email")


class Lead(BaseModel):
    lead_id: str
    customer_id: str
    source: str
    interested_vehicle_id: str | None = None
    last_contacted_at: datetime
    tag: str | None = None
    notes: str = ""


class Message(BaseModel):
    ts: datetime
    direction: Literal["inbound", "outbound"]
    channel: str
    text: str


class Vehicle(BaseModel):
    vehicle_id: str
    year: int
    make: str
    model: str
    trim: str
    body_style: str
    price: int
    mileage_km: int
    status: Literal["available", "sold", "pending"]
    location: str

    @property
    def display_name(self) -> str:
        return f"{self.year} {self.make} {self.model} {self.trim}"


class ServiceVehicle(BaseModel):
    year: int
    make: str
    model: str


class ServiceRequest(BaseModel):
    service_id: str
    customer_id: str
    vehicle: ServiceVehicle
    part_number: str
    description: str
    days_waiting: int
    repair_quote_total: float
    status: str


# ---------------------------------------------------------------- outputs

ActionType = Literal["lead_followup", "parts_recovery", "customer_update", "tradein_alert"]
ActionStatus = Literal["pending_approval", "approved", "rejected"]


class GuardrailAttempt(BaseModel):
    attempt: int
    passed: bool
    caught: list[str] = Field(default_factory=list)


class Action(BaseModel):
    action_id: str = ""
    type: ActionType
    agent: str
    entity: dict[str, str]
    status: ActionStatus = "pending_approval"
    recommendation: dict[str, Any] | None = None
    draft_message: str | None = None
    draft_revision: int = 0
    sent_at: datetime | None = None
    guardrail_report: list[GuardrailAttempt] = Field(default_factory=list)
    reasoning_summary: str = ""
    requires_human_review: bool = True
    created_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = None
    decision_reason: str | None = None


ActivityKind = Literal[
    "event_received", "llm_call", "tool_call", "guardrail", "fallback",
    "action_created", "voice_session", "transcript", "error",
]


class ActivityEvent(BaseModel):
    id: int = 0
    ts: datetime = Field(default_factory=utcnow)
    agent: str
    kind: ActivityKind
    summary: str
    entity: dict[str, str] = Field(default_factory=dict)
    backend: str | None = None
    duration_ms: int | None = None


# ---------------------------------------------------------------- secretary: employees, calls, callbacks

Department = Literal["management", "sales", "service", "parts"]
Slot = Literal["morning", "afternoon", "evening", "custom"]
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class Employee(BaseModel):
    employee_id: str
    name: str
    role: str
    department: Department
    phone: str | None = None  # E.164. Demo numbers come from .env, never from fixtures.
    timezone: str = "America/Vancouver"

    @property
    def first_name(self) -> str:
        return self.name.split()[0]

    @property
    def is_manager(self) -> bool:
        return self.department == "management"


class CallPreference(BaseModel):
    employee_id: str
    enabled: bool = False
    slot: Slot = "morning"
    time: str = "08:00"  # local HH:MM
    days: list[str] = Field(default_factory=lambda: ["mon", "tue", "wed", "thu", "fri"])
    timezone: str = "America/Vancouver"
    topics: list[str] = Field(default_factory=list)
    consent_recorded_at: datetime | None = None  # the call is never placed without it
    last_called_for: str | None = None  # slot (UTC ISO) already called, so a restart never double-calls


CallbackKind = Literal["call_me_back", "customer_callback"]
CallbackStatus = Literal["scheduled", "done", "cancelled"]


class Callback(BaseModel):
    callback_id: str = ""
    kind: CallbackKind
    assigned_to: str
    customer_id: str | None = None
    scheduled_for: datetime  # timezone-aware
    reason: str
    status: CallbackStatus = "scheduled"
    created_by: str  # "agent" or an employee_id
    source_call_id: str | None = None


WorkStatus = Literal["todo", "in_progress", "blocked", "done"]


class WorkItem(BaseModel):
    work_id: str
    department: Department
    owner: str  # employee_id
    title: str
    status: WorkStatus
    related: str | None = None  # lead, service or customer id
    updated_at: datetime = Field(default_factory=utcnow)


CallOutcome = Literal["completed", "no_answer", "failed", "simulated"]


class CallLog(BaseModel):
    call_id: str
    employee_id: str
    started_at: datetime
    ended_at: datetime | None = None
    outcome: CallOutcome = "failed"
    transcript: list[tuple[str, str]] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)
    callbacks_created: list[str] = Field(default_factory=list)
