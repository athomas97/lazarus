"""Secretary data layer, in plain code: briefings, summaries, team status, callbacks and call preferences.

The voice agent only reads these through tools; every number it may say comes from here.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any

from orchestrator.context import Context
from orchestrator.models import WEEKDAYS, Action, Callback, CallPreference, Employee, WorkItem
from orchestrator.timeutil import is_quiet, next_allowed, parse_hhmm, say_time, tz_of
from orchestrator.workflows.lead_revival import compute_pulse

DEPARTMENTS = ("management", "sales", "service", "parts")
# Which department owns each kind of pending action.
ACTION_DEPARTMENT = {"lead_followup": "sales", "tradein_alert": "sales", "parts_recovery": "service",
                     "customer_update": "service"}
ACTION_LABEL = {"lead_followup": "follow-up draft", "tradein_alert": "trade-in alert",
                "parts_recovery": "faster-part recommendation", "customer_update": "customer update"}


class SecretaryError(Exception):
    """A rule was broken (permissions, quiet hours, bad input). The message goes back to the AI."""


class Secretary:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.repos = ctx.repos

    # ------------------------------------------------------------ lookups
    def employee(self, employee_id: str) -> Employee:
        e = self.repos.employees.get(employee_id)
        if e is None:
            raise SecretaryError(f"Unknown employee_id '{employee_id}'")
        return e

    def now(self) -> datetime:
        return self.ctx.clock()

    def _customer_name(self, customer_id: str | None) -> str | None:
        c = self.repos.customers.get(customer_id) if customer_id else None
        return c.name if c else None

    def _action_subject(self, a: Action) -> tuple[str, str | None]:
        """(customer name, customer_id) for an action, from its lead or service request."""
        cid = None
        if "lead_id" in a.entity and (lead := self.repos.leads.get(a.entity["lead_id"])):
            cid = lead.customer_id
        elif "service_id" in a.entity and (svc := self.repos.services.get(a.entity["service_id"])):
            cid = svc.customer_id
        return self._customer_name(cid) or "a customer", cid

    def describe_action(self, a: Action) -> dict[str, Any]:
        name, cid = self._action_subject(a)
        out: dict[str, Any] = {"action_id": a.action_id, "type": a.type, "department": ACTION_DEPARTMENT[a.type],
                               "customer": name, "customer_id": cid,
                               "summary": f"{ACTION_LABEL[a.type]} for {name}, waiting for approval"}
        rec = a.recommendation or {}
        if a.type == "parts_recovery":
            out["summary"] = f"{name}'s faster part is waiting for technician approval"
            for k in ("estimated_days_saved", "estimated_savings", "donor_vehicle_id"):
                if k in rec:
                    out[k] = rec[k]
        return out

    # ------------------------------------------------------------ work
    def work_status(self, department: str | None = None) -> dict[str, Any]:
        """Work items and pending approvals for one department or all of them, grouped by owner."""
        if department is not None and department not in DEPARTMENTS:
            raise SecretaryError(f"Unknown department '{department}'. Use one of: {', '.join(DEPARTMENTS)}")
        pending = [self.describe_action(a) for a in self.repos.actions.list("pending_approval")]
        depts = [department] if department else list(DEPARTMENTS)
        out: dict[str, Any] = {}
        for d in depts:
            owners: dict[str, list[dict]] = {}
            for w in self.repos.work_items.list(d):
                owners.setdefault(w.owner, []).append(
                    {"work_id": w.work_id, "title": w.title, "status": w.status, "related": w.related})
            out[d] = {
                "owners": [{"owner_id": o, "owner": (e.name if (e := self.repos.employees.get(o)) else o), "items": items}
                           for o, items in owners.items()],
                "blocked": [i for items in owners.values() for i in items if i["status"] == "blocked"],
                "pending_approvals": [p for p in pending if p["department"] == d],
                "open_items": sum(1 for items in owners.values() for i in items if i["status"] != "done"),
            }
        return out if department is None else {"department": department, **out[department]}

    def blocked_items(self) -> list[WorkItem]:
        return [w for w in self.repos.work_items.list() if w.status == "blocked"]

    # ------------------------------------------------------------ counts
    def lead_pulses(self) -> dict[str, str]:
        return {l.lead_id: compute_pulse(l.last_contacted_at, self.ctx.settings, self.now()) for l in self.repos.leads.list()}

    def _counts(self) -> dict[str, Any]:
        s, now = self.ctx.settings, self.now()
        pulses = self.lead_pulses()
        pending = self.repos.actions.list("pending_approval")
        delayed = [r for r in self.repos.services.list() if r.days_waiting >= s.tradein_wait_days]
        return {
            "leads_by_pulse": dict(Counter(pulses.values())),
            "hot_leads": sum(1 for l in self.repos.leads.list() if l.tag == "hot"),
            "parts_orders_delayed": len(delayed),
            "actions_waiting_for_approval": len(pending),
            "pending_by_type": dict(Counter(ACTION_LABEL[a.type] for a in pending)),
            "blocked_work_items": len(self.blocked_items()),
            "callbacks_scheduled": len(self.repos.callbacks.list(status="scheduled")),
            "as_of": now.isoformat(),
        }

    # ------------------------------------------------------------ briefing and summaries
    def briefing(self, employee_id: str) -> dict[str, Any]:
        emp = self.employee(employee_id)
        tz, now = tz_of(emp.timezone), self.now()
        counts = self._counts()
        today = now.astimezone(tz).date()
        todays = [c for c in self.repos.callbacks.list(employee_id, "scheduled") if c.scheduled_for.astimezone(tz).date() == today]
        counts["todays_callbacks"] = len(todays)

        attention: list[tuple[int, str]] = []
        for l in self.repos.leads.list():
            if l.tag == "hot" and (name := self._customer_name(l.customer_id)):
                attention.append((0, f"{name} replied and is a hot lead (revived from {self.lead_pulses()[l.lead_id]})"))
        for a in self.repos.actions.list("pending_approval"):
            d = self.describe_action(a)
            attention.append((1 if a.type == "parts_recovery" else 2, d["summary"]))
        for w in self.blocked_items():
            attention.append((1, f"Blocked in {w.department}: {w.title}"))
        top = [text for _, text in sorted(attention, key=lambda x: x[0])[:3]]

        logs = [l for l in self.repos.call_logs.list(employee_id) if l.outcome in ("completed", "simulated")]
        since = logs[-1].started_at if logs else now - timedelta(days=1)
        new_actions = [self.describe_action(a)["summary"] for a in self.repos.actions.list() if a.created_at > since]
        return {
            "employee": emp.first_name,
            "counts": counts,
            "top_attention": top,
            "blocked_items": [f"{w.title} ({w.department})" for w in self.blocked_items()],
            "todays_callbacks": [self._callback_line(c, tz) for c in todays],
            "since_last_call": {"since": since.isoformat(), "new_pending_actions": new_actions},
            "topics": (self.repos.preferences.get(employee_id).topics if self.repos.preferences.get(employee_id) else []),
        }

    def system_summary(self) -> dict[str, Any]:
        counts = self._counts()
        work = self.work_status()
        depts = {}
        for d, info in work.items():
            blocked = len(info["blocked"])
            depts[d] = (f"{d}: {info['open_items']} open work items, {len(info['pending_approvals'])} waiting for approval"
                        + (f", {blocked} blocked" if blocked else ""))
        return {**counts, "departments": depts}

    # ------------------------------------------------------------ customers
    def find_customers(self, name: str) -> list[dict[str, str]]:
        needle = name.strip().lower()
        if not needle:
            raise SecretaryError("Give at least part of the customer's name.")
        return [{"customer_id": c.customer_id, "name": c.name} for c in self._all_customers()
                if needle in c.name.lower()]

    def _all_customers(self):
        ids = {l.customer_id for l in self.repos.leads.list()} | {s.customer_id for s in self.repos.services.list()}
        return [c for cid in sorted(ids) if (c := self.repos.customers.get(cid))]

    def customer_overview(self, customer_id: str) -> dict[str, Any]:
        c = self.repos.customers.get(customer_id)
        if c is None:
            raise SecretaryError(f"Unknown customer_id '{customer_id}'")
        pulses = self.lead_pulses()
        leads = [{"lead_id": l.lead_id, "pulse": pulses[l.lead_id], "tag": l.tag, "notes": l.notes,
                  "days_since_contact": (self.now() - l.last_contacted_at).days}
                 for l in self.repos.leads.list() if l.customer_id == customer_id]
        services = [{"service_id": s.service_id, "vehicle": f"{s.vehicle.year} {s.vehicle.make} {s.vehicle.model}",
                     "description": s.description, "days_waiting": s.days_waiting, "status": s.status}
                    for s in self.repos.services.list() if s.customer_id == customer_id]
        ids = {x["lead_id"] for x in leads} | {x["service_id"] for x in services}
        actions = [self.describe_action(a) for a in self.repos.actions.list("pending_approval")
                   if ids & set(a.entity.values())]
        callbacks = [{"callback_id": cb.callback_id, "assigned_to": cb.assigned_to, "reason": cb.reason,
                      "when": say_time(cb.scheduled_for, tz_of(self.ctx.settings.default_timezone), self.now())}
                     for cb in self.repos.callbacks.list(status="scheduled") if cb.customer_id == customer_id]
        # No phone number or email: those are never read aloud.
        return {"customer_id": c.customer_id, "name": c.name, "leads": leads, "service_requests": services,
                "pending_actions": actions, "scheduled_callbacks": callbacks}

    # ------------------------------------------------------------ schedule
    def _callback_line(self, c: Callback, tz) -> dict[str, Any]:
        return {"callback_id": c.callback_id, "kind": c.kind, "assigned_to": c.assigned_to, "reason": c.reason,
                "customer": self._customer_name(c.customer_id), "when": say_time(c.scheduled_for, tz, self.now()),
                "status": c.status}

    def employee_schedule(self, employee_id: str, day: date) -> dict[str, Any]:
        emp = self.employee(employee_id)
        tz = tz_of(emp.timezone)
        on_day = lambda dt: dt.astimezone(tz).date() == day  # noqa: E731
        callbacks = [self._callback_line(c, tz) for c in self.repos.callbacks.list(employee_id) if on_day(c.scheduled_for)]
        calls = [{"call_id": l.call_id, "outcome": l.outcome} for l in self.repos.call_logs.list(employee_id) if on_day(l.started_at)]
        pref = self.repos.preferences.get(employee_id)
        briefing = None
        if pref and pref.enabled and WEEKDAYS[day.weekday()] in pref.days:
            briefing = f"daily call at {pref.time}"
        return {"employee": emp.first_name, "date": day.isoformat(), "callbacks": callbacks, "calls": calls,
                "scheduled_briefing_call": briefing}

    # ------------------------------------------------------------ rules shared by every write
    def check_time(self, when: datetime, employee: Employee) -> None:
        """Reject past times and times inside the assignee's quiet hours (with the next allowed time)."""
        s = self.ctx.settings
        tz = tz_of(employee.timezone)
        if when <= self.now():
            raise SecretaryError(f"That time ({say_time(when, tz, self.now())}) is in the past. Ask for a future time.")
        if is_quiet(when, tz, s.quiet_hours_start, s.quiet_hours_end):
            nxt = next_allowed(when, tz, s.quiet_hours_start, s.quiet_hours_end)
            raise SecretaryError(
                f"{say_time(when, tz, self.now())} is inside quiet hours ({s.quiet_hours_start} to {s.quiet_hours_end}), "
                f"so no call can be placed then. The next allowed time is {say_time(nxt, tz, self.now())}. "
                "Tell the user this and suggest that time.")

    def check_assign(self, caller: Employee, assignee: str) -> Employee:
        target = self.employee(assignee)
        if target.employee_id != caller.employee_id and not caller.is_manager:
            raise SecretaryError(f"You can only schedule callbacks for yourself. Only a manager can assign them to {target.first_name}.")
        return target

    def check_manage(self, caller: Employee, cb: Callback) -> None:
        if not (caller.is_manager or cb.assigned_to == caller.employee_id or cb.created_by == caller.employee_id):
            raise SecretaryError("You can only change your own callbacks. Only a manager can change anyone's.")

    # ------------------------------------------------------------ callbacks
    def add_callback(self, *, kind: str, assigned_to: str, when: datetime, reason: str, customer_id: str | None,
                     created_by: str, source_call_id: str | None) -> Callback:
        if when.tzinfo is None:
            raise ValueError("callback times must be timezone-aware")
        cb = self.repos.callbacks.add(Callback(kind=kind, assigned_to=assigned_to, customer_id=customer_id,
                                               scheduled_for=when.astimezone(timezone.utc), reason=reason,
                                               created_by=created_by, source_call_id=source_call_id))
        self.ctx.activity.record("secretary", "action_created", f"callback {cb.callback_id} ({kind}) for {assigned_to}: {reason}",
                                 entity={"callback_id": cb.callback_id, "employee_id": assigned_to})
        return cb

    def move_callback(self, callback_id: str, when: datetime) -> Callback:
        cb = self._open_callback(callback_id)
        cb = cb.model_copy(update={"scheduled_for": when.astimezone(timezone.utc)})
        self.repos.callbacks.update(cb)
        return cb

    def cancel_callback(self, callback_id: str) -> Callback:
        cb = self._open_callback(callback_id).model_copy(update={"status": "cancelled"})
        self.repos.callbacks.update(cb)
        return cb

    def _open_callback(self, callback_id: str) -> Callback:
        cb = self.repos.callbacks.get(callback_id)
        if cb is None:
            raise SecretaryError(f"Unknown callback_id '{callback_id}'")
        if cb.status != "scheduled":
            raise SecretaryError(f"Callback {callback_id} is already {cb.status}")
        return cb

    # ------------------------------------------------------------ call preferences
    def default_preference(self, employee_id: str) -> CallPreference:
        return CallPreference(employee_id=employee_id, timezone=self.employee(employee_id).timezone,
                              time=self.ctx.settings.slot_times["morning"])

    def get_preference(self, employee_id: str) -> CallPreference:
        self.employee(employee_id)
        return self.repos.preferences.get(employee_id) or self.default_preference(employee_id)

    def update_preference(self, employee_id: str, *, slot: str | None = None, time: str | None = None,
                          days: list[str] | None = None, enabled: bool | None = None, topics: list[str] | None = None,
                          consent: bool | None = None, save: bool = True) -> CallPreference:
        """Validated change. A slot picks its default time from .env; a custom time makes the slot 'custom'."""
        s = self.ctx.settings
        pref = self.get_preference(employee_id)
        changes: dict[str, Any] = {}
        if slot is not None:
            if slot not in ("morning", "afternoon", "evening", "custom"):
                raise SecretaryError("slot must be morning, afternoon, evening or custom")
            changes["slot"] = slot
            if slot != "custom" and time is None:
                changes["time"] = s.slot_times[slot]
        if time is not None:
            try:
                parse_hhmm(time)
            except ValueError:
                raise SecretaryError("time must be a 24-hour clock time like 13:00") from None
            changes["time"] = time
            if slot is None:
                changes["slot"] = next((k for k, v in s.slot_times.items() if v == time), "custom")
        if days is not None:
            days = [d.lower()[:3] for d in days]
            if not days or any(d not in WEEKDAYS for d in days):
                raise SecretaryError(f"days must be a non-empty list from: {', '.join(WEEKDAYS)}")
            changes["days"] = [d for d in WEEKDAYS if d in days]
        if topics is not None:
            changes["topics"] = topics
        if consent:
            changes["consent_recorded_at"] = self.now()
        new = pref.model_copy(update=changes)
        if enabled is not None:
            if enabled and new.consent_recorded_at is None:
                raise SecretaryError("Consent for calls has not been recorded for this employee, so calls cannot be turned on.")
            new = new.model_copy(update={"enabled": enabled})
        tz = tz_of(new.timezone)
        probe = datetime.combine(self.now().astimezone(tz).date(), parse_hhmm(new.time), tzinfo=tz)
        if new.enabled and is_quiet(probe, tz, s.quiet_hours_start, s.quiet_hours_end):
            raise SecretaryError(f"{new.time} is inside quiet hours ({s.quiet_hours_start} to {s.quiet_hours_end}). Pick another time.")
        if save:
            self.repos.preferences.save(new)
        return new
