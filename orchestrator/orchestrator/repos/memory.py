"""In-memory repositories seeded from orchestrator/fixtures/*.json (TEMPORARY until the real database lands)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from collections.abc import Mapping

from orchestrator.models import (
    Action, ActivityEvent, Callback, CallLog, CallPreference, Customer, Employee, Lead, Message, ServiceRequest,
    Vehicle, WorkItem, utcnow,
)
from orchestrator.repos.interfaces import Repos

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


class MemoryLeadRepo:
    def __init__(self, leads: list[Lead], history: dict[str, list[Message]]):
        self._leads = {l.lead_id: l for l in leads}
        self._history = history

    def get(self, lead_id):
        return self._leads.get(lead_id)

    def list(self):
        return list(self._leads.values())

    def history(self, lead_id):
        return list(self._history.get(lead_id, []))

    def add_message(self, lead_id, message):
        self._history.setdefault(lead_id, []).append(message)

    def set_tag(self, lead_id, tag):
        self._leads[lead_id] = self._leads[lead_id].model_copy(update={"tag": tag})


class MemoryCustomerRepo:
    def __init__(self, customers: list[Customer]):
        self._customers = {c.customer_id: c for c in customers}

    def list(self):
        return list(self._customers.values())

    def get(self, customer_id):
        return self._customers.get(customer_id)

    def set_opted_out(self, customer_id):
        self._customers[customer_id] = self._customers[customer_id].model_copy(update={"opted_out": True})


class MemoryInventoryRepo:
    def __init__(self, vehicles: list[Vehicle]):
        self._vehicles = {v.vehicle_id: v for v in vehicles}

    def get(self, vehicle_id):
        return self._vehicles.get(vehicle_id)

    def list(self):
        return list(self._vehicles.values())

    def search(self, *, make=None, model=None, body_style=None, max_price=None):
        def match(v: Vehicle) -> bool:
            return (
                v.status == "available"
                and (make is None or v.make.lower() == make.lower())
                and (model is None or v.model.lower() == model.lower())
                and (body_style is None or v.body_style.lower() == body_style.lower())
                and (max_price is None or v.price <= max_price)
            )

        return sorted((v for v in self._vehicles.values() if match(v)), key=lambda v: (v.price, v.vehicle_id))


class MemoryServiceRepo:
    def __init__(self, services: list[ServiceRequest]):
        self._services = {s.service_id: s for s in services}

    def get(self, service_id):
        return self._services.get(service_id)

    def list(self):
        return list(self._services.values())


class MemoryActionRepo:
    def __init__(self):
        self._actions: dict[str, Action] = {}

    def add(self, action):
        action = action.model_copy(update={"action_id": f"A{len(self._actions) + 1:03d}"})
        self._actions[action.action_id] = action
        return action

    def get(self, action_id):
        return self._actions.get(action_id)

    def list(self, status=None):
        return [a for a in self._actions.values() if status is None or a.status == status]

    def update(self, action):
        self._actions[action.action_id] = action


class MemoryActivityRepo:
    def __init__(self):
        self._events: list[ActivityEvent] = []

    def add(self, event):
        event = event.model_copy(update={"id": len(self._events) + 1})
        self._events.append(event)
        return event

    def since(self, event_id):
        return [e for e in self._events if e.id > event_id]


class MemoryEmployeeRepo:
    def __init__(self, employees: list[Employee]):
        self._employees = {e.employee_id: e for e in employees}

    def get(self, employee_id):
        return self._employees.get(employee_id)

    def list(self):
        return list(self._employees.values())


class MemoryPreferenceRepo:
    def __init__(self, prefs: list[CallPreference]):
        self._prefs = {p.employee_id: p for p in prefs}

    def get(self, employee_id):
        return self._prefs.get(employee_id)

    def list(self):
        return list(self._prefs.values())

    def save(self, pref):
        self._prefs[pref.employee_id] = pref


class MemoryCallbackRepo:
    def __init__(self):
        self._items: dict[str, Callback] = {}

    def add(self, callback):
        callback = callback.model_copy(update={"callback_id": f"CB{len(self._items) + 1:03d}"})
        self._items[callback.callback_id] = callback
        return callback

    def get(self, callback_id):
        return self._items.get(callback_id)

    def list(self, employee_id=None, status=None):
        return sorted((c for c in self._items.values()
                       if (employee_id is None or c.assigned_to == employee_id) and (status is None or c.status == status)),
                      key=lambda c: c.scheduled_for)

    def update(self, callback):
        self._items[callback.callback_id] = callback


class MemoryWorkItemRepo:
    def __init__(self, items: list[WorkItem]):
        self._items = items

    def list(self, department=None):
        return [w for w in self._items if department is None or w.department == department]


class MemoryCallLogRepo:
    def __init__(self):
        self._logs: list[CallLog] = []

    def add(self, log):
        self._logs.append(log)

    def list(self, employee_id=None):
        return [l for l in self._logs if employee_id is None or l.employee_id == employee_id]


def _load(name: str, fixtures_dir: Path) -> list[dict]:
    with open(fixtures_dir / name, encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("temporary") is not True:
        raise ValueError(f"fixture {name} must be marked \"temporary\": true")
    return doc["records"]


def load_memory_repos(fixtures_dir: Path = FIXTURES_DIR, now: datetime | None = None,
                      env: Mapping[str, str] | None = None) -> Repos:
    """Fixtures use relative dates (`*_days_ago`) so pulses stay the same whenever the demo runs."""
    now = now or utcnow()
    ago = lambda days: now - timedelta(days=days)  # noqa: E731

    leads = [Lead(**{k: v for k, v in r.items() if k != "last_contacted_days_ago"},
                  last_contacted_at=ago(r["last_contacted_days_ago"])) for r in _load("leads.json", fixtures_dir)]
    history: dict[str, list[Message]] = {}
    for r in _load("conversations.json", fixtures_dir):
        history.setdefault(r["lead_id"], []).append(
            Message(ts=ago(r["days_ago"]), direction=r["direction"], channel=r["channel"], text=r["text"])
        )
    # Phone numbers never live in fixtures: demo numbers come from the environment.
    env = env or {}
    phone_vars = {"priya": "DEMO_MANAGER_PHONE", "sam": "DEMO_SALES_PHONE", "dana": "DEMO_SERVICE_PHONE"}
    employees = [Employee(**r, phone=env.get(phone_vars.get(r["employee_id"], "")) or None)
                 for r in _load("employees.json", fixtures_dir)]
    if env.get("DEMO_MINIMAL") == "1":
        employees = [e for e in employees if e.is_manager]
    keep = {e.employee_id for e in employees}
    prefs = []
    for r in _load("call_preferences.json", fixtures_dir):
        consent = r.pop("consent", False)
        if r["employee_id"] in keep:
            prefs.append(CallPreference(**r, consent_recorded_at=now if consent else None))
    work = [WorkItem(**{k: v for k, v in r.items() if k != "updated_days_ago"},
                     updated_at=ago(r.get("updated_days_ago", 1)))
            for r in _load("work_items.json", fixtures_dir) if r["owner"] in keep]
    return Repos(
        leads=MemoryLeadRepo(leads, history),
        customers=MemoryCustomerRepo([Customer(**r) for r in _load("customers.json", fixtures_dir)]),
        inventory=MemoryInventoryRepo([Vehicle(**r) for r in _load("inventory.json", fixtures_dir)]),
        services=MemoryServiceRepo([ServiceRequest(**r) for r in _load("service_requests.json", fixtures_dir)]),
        actions=MemoryActionRepo(),
        activity=MemoryActivityRepo(),
        employees=MemoryEmployeeRepo(employees),
        preferences=MemoryPreferenceRepo(prefs),
        callbacks=MemoryCallbackRepo(),
        work_items=MemoryWorkItemRepo(work),
        call_logs=MemoryCallLogRepo(),
    )
