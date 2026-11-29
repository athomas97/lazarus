"""Repository interfaces. Workflows depend only on these; swap in a real database by implementing them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from orchestrator.models import (
    Action, ActivityEvent, Callback, CallLog, CallPreference, Customer, Employee, Lead, Message, ServiceRequest,
    Vehicle, WorkItem,
)


class LeadRepo(Protocol):
    def get(self, lead_id: str) -> Lead | None: ...
    def list(self) -> list[Lead]: ...
    def history(self, lead_id: str) -> list[Message]: ...
    def add_message(self, lead_id: str, message: Message) -> None: ...
    def set_tag(self, lead_id: str, tag: str) -> None: ...


class CustomerRepo(Protocol):
    def get(self, customer_id: str) -> Customer | None: ...
    def set_opted_out(self, customer_id: str) -> None: ...


class InventoryRepo(Protocol):
    def get(self, vehicle_id: str) -> Vehicle | None: ...
    def list(self) -> list[Vehicle]: ...
    def search(self, *, make: str | None = None, model: str | None = None, body_style: str | None = None,
               max_price: float | None = None) -> list[Vehicle]:
        """Available vehicles only."""
        ...


class ServiceRepo(Protocol):
    def get(self, service_id: str) -> ServiceRequest | None: ...
    def list(self) -> list[ServiceRequest]: ...


class ActionRepo(Protocol):
    def add(self, action: Action) -> Action:
        """Store a new action and assign its action_id."""
        ...
    def get(self, action_id: str) -> Action | None: ...
    def list(self, status: str | None = None) -> list[Action]: ...
    def update(self, action: Action) -> None: ...


class ActivityRepo(Protocol):
    def add(self, event: ActivityEvent) -> ActivityEvent:
        """Store an event and assign its increasing integer id."""
        ...
    def since(self, event_id: int) -> list[ActivityEvent]:
        """Events with id > event_id, oldest first."""
        ...


class EmployeeRepo(Protocol):
    def get(self, employee_id: str) -> Employee | None: ...
    def list(self) -> list[Employee]: ...


class PreferenceRepo(Protocol):
    def get(self, employee_id: str) -> CallPreference | None: ...
    def list(self) -> list[CallPreference]: ...
    def save(self, pref: CallPreference) -> None: ...


class CallbackRepo(Protocol):
    def add(self, callback: Callback) -> Callback:
        """Store a new callback and assign its callback_id."""
        ...
    def get(self, callback_id: str) -> Callback | None: ...
    def list(self, employee_id: str | None = None, status: str | None = None) -> list[Callback]: ...
    def update(self, callback: Callback) -> None: ...


class WorkItemRepo(Protocol):
    def list(self, department: str | None = None) -> list[WorkItem]: ...


class CallLogRepo(Protocol):
    def add(self, log: CallLog) -> None: ...
    def list(self, employee_id: str | None = None) -> list[CallLog]: ...


@dataclass
class Repos:
    leads: LeadRepo
    customers: CustomerRepo
    inventory: InventoryRepo
    services: ServiceRepo
    actions: ActionRepo
    activity: ActivityRepo
    employees: EmployeeRepo
    preferences: PreferenceRepo
    callbacks: CallbackRepo
    work_items: WorkItemRepo
    call_logs: CallLogRepo
