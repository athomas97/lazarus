"""Repository interfaces. Workflows depend only on these; swap in a real database by implementing them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from orchestrator.models import Action, ActivityEvent, Customer, Lead, Message, ServiceRequest, Vehicle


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


@dataclass
class Repos:
    leads: LeadRepo
    customers: CustomerRepo
    inventory: InventoryRepo
    services: ServiceRepo
    actions: ActionRepo
    activity: ActivityRepo
