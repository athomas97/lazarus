"""Secretary tools. Reads are shared; writes are bound to one call (who is calling, which turn we are on).

Write rules live here, in code, not in the prompt:
  * a write needs `confirmed: true`;
  * `confirmed: true` is refused unless the same write was proposed earlier (called without `confirmed`) AND the
    user has spoken since that proposal, so a proposal and its confirmation can never happen in the same turn;
  * permissions come from the caller's identity, never from tool arguments.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from orchestrator.context import Context
from orchestrator.models import Callback, Employee
from orchestrator.secretary import Secretary, SecretaryError
from orchestrator.timeutil import TimeParseError, parse_when, say_time, tz_of
from orchestrator.tools.registry import Tool, ToolInputError, ToolRegistry

READ_TOOLS = ["get_briefing", "get_system_summary", "get_team_status", "get_employee_schedule", "find_customer",
              "get_customer_overview"]
WRITE_TOOLS = ["schedule_callback", "reschedule_callback", "cancel_callback", "update_call_preference"]
# The existing read tools for leads, service requests and parts. get_customer is left out on purpose:
# it returns phone numbers and emails, which are never read aloud.
EXISTING_READ_TOOLS = ["get_lead", "get_conversation_history", "search_inventory", "get_vehicle", "get_service_request",
                       "get_parts_order", "compare_recovery_options"]
END_TOOL = "end_call"
SECRETARY_TOOLS = READ_TOOLS + WRITE_TOOLS + [END_TOOL] + EXISTING_READ_TOOLS


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


_STR = {"type": "string"}
_CONFIRMED = {"type": "boolean", "description": "Leave false or omit when proposing. Set true ONLY after the user "
                                                "said yes to your read-back, in a later turn."}


# ---------------------------------------------------------------- per-call state


@dataclass
class Proposal:
    key: str
    turn: int
    payload: dict[str, Any]


@dataclass
class CallState:
    """What the write tools need to know about the live call."""

    employee: Employee
    call_id: str
    user_turns: int = 0  # incremented every time the employee speaks (or types)
    proposals: dict[str, Proposal] = field(default_factory=dict)  # tool name -> latest open proposal
    callbacks_created: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    hangup: bool = False


def _parse_day(text: str | None, today: date) -> date:
    t = (text or "today").strip().lower()
    if t in ("today", ""):
        return today
    if t == "tomorrow":
        return today + timedelta(days=1)
    try:
        return date.fromisoformat(t)
    except ValueError:
        raise ToolInputError("date must be 'today', 'tomorrow' or YYYY-MM-DD") from None


# ---------------------------------------------------------------- shared read tools


def register_secretary_reads(registry: ToolRegistry, ctx: Context) -> Secretary:
    sec = Secretary(ctx)

    def guard(fn):
        async def handler(args):
            try:
                return fn(args)
            except SecretaryError as e:
                raise ToolInputError(str(e)) from None
        return handler

    def schedule(args):
        emp = sec.employee(args["employee_id"])
        return sec.employee_schedule(emp.employee_id, _parse_day(args.get("date"), sec.now().astimezone(tz_of(emp.timezone)).date()))

    tools = [
        Tool("get_briefing", "Everything relevant for one employee, computed from live data: counts, the top things needing "
             "attention, blocked items, today's callbacks and what changed since their last call.",
             _obj({"employee_id": _STR}, ["employee_id"]), guard(lambda a: sec.briefing(a["employee_id"]))),
        Tool("get_system_summary", "Dealership-wide numbers plus one line per department.", _obj({}),
             guard(lambda a: sec.system_summary())),
        Tool("get_team_status", "What each team is working on: work items grouped by owner, blocked items and pending "
             "approvals. Give a department (management, sales, service, parts) or omit it for all of them.",
             _obj({"department": {"type": "string", "enum": ["management", "sales", "service", "parts"]}}),
             guard(lambda a: sec.work_status(a.get("department")))),
        Tool("get_employee_schedule", "An employee's callbacks and calls on one day.",
             _obj({"employee_id": _STR, "date": {"type": "string", "description": "today, tomorrow or YYYY-MM-DD"}},
                  ["employee_id"]), guard(schedule)),
        Tool("find_customer", "Find customers by (part of) their name.", _obj({"name": _STR}, ["name"]),
             guard(lambda a: sec.find_customers(a["name"]))),
        Tool("get_customer_overview", "Leads, service requests, pending actions and callbacks for one customer. "
             "Contains no phone numbers.", _obj({"customer_id": _STR}, ["customer_id"]),
             guard(lambda a: sec.customer_overview(a["customer_id"]))),
    ]
    for t in tools:
        registry.register(t)
    return sec


# ---------------------------------------------------------------- per-call write tools


def bind_call_tools(registry: ToolRegistry, ctx: Context, state: CallState) -> None:
    """Register the write tools (and end_call) on a per-call registry copy, bound to `state`."""
    sec = Secretary(ctx)
    me = state.employee
    log = lambda text: ctx.activity.record(  # noqa: E731
        "secretary", "tool_call", text, entity={"call_id": state.call_id, "employee_id": me.employee_id})

    def gate(tool: str, args: dict, key_fields: dict, readback: str, payload: dict, apply: Callable[[dict], dict]) -> dict:
        """Propose → (user answers) → confirm. Enforces both confirmation rules."""
        key = json.dumps({"tool": tool, **key_fields}, sort_keys=True, default=str)
        if not args.get("confirmed"):
            state.proposals[tool] = Proposal(key, state.user_turns, payload)
            log(f"proposed {tool}: {readback}")
            return {"status": "needs_confirmation", "read_back": readback,
                    "instruction": "Read this back to the user and ask if it is right. Only after they answer yes, "
                                   f"call {tool} again with the same details and confirmed=true."}
        prop = state.proposals.get(tool)
        if prop is None or prop.key != key:
            log(f"refused {tool}: no matching proposal")
            raise ToolInputError("Not confirmed: propose this exact change first (confirmed=false), read it back to the "
                                 "user, and wait for their yes.")
        if state.user_turns <= prop.turn:
            log(f"refused {tool}: confirmation came in the same turn as the proposal")
            raise ToolInputError("Not confirmed: the user has not answered since you read this back. Ask them, wait for "
                                 "their reply, then call again with confirmed=true.")
        del state.proposals[tool]
        result = apply(prop.payload)
        state.writes.append(tool)
        log(f"confirmed {tool}: {readback}")
        return {"status": "done", **result}

    def wrap(fn):
        async def handler(args):
            try:
                return fn(args)
            except SecretaryError as e:
                log(f"refused: {e}")
                raise ToolInputError(str(e)) from None
        return handler

    def when_from(text: str):
        try:
            return parse_when(text, sec.now(), tz_of(me.timezone))
        except TimeParseError as e:
            raise ToolInputError(str(e)) from None

    def line(cb_kind: str, target: Employee, customer: str | None, when) -> str:
        spoken = say_time(when, tz_of(me.timezone), sec.now())
        if cb_kind == "call_me_back":
            who = "I call you back" if target.employee_id == me.employee_id else f"I call {target.first_name} back"
            return f"{who} {spoken}"
        return f"{target.first_name} calls {customer or 'the customer'} {spoken}"

    def schedule_callback(args):
        kind = args.get("kind")
        if kind not in ("call_me_back", "customer_callback"):
            raise ToolInputError("kind must be call_me_back or customer_callback")
        target = sec.check_assign(me, args.get("assigned_to") or me.employee_id)
        customer_id = args.get("customer_id")
        customer = None
        if customer_id:
            c = ctx.repos.customers.get(customer_id)
            if c is None:
                raise ToolInputError(f"Unknown customer_id '{customer_id}'")
            customer = c.name
        elif kind == "customer_callback":
            raise ToolInputError("A customer callback needs a customer_id. Use find_customer first.")
        reason = (args.get("reason") or "").strip()
        if not reason:
            raise ToolInputError("reason is required")
        when = when_from(str(args.get("scheduled_for", "")))
        sec.check_time(when, target)
        readback = line(kind, target, customer, when) + f", about {reason}"

        def apply(p):
            cb = sec.add_callback(kind=kind, assigned_to=target.employee_id, when=when, reason=reason,
                                  customer_id=customer_id, created_by="agent", source_call_id=state.call_id)
            state.callbacks_created.append(cb.callback_id)
            return {"callback_id": cb.callback_id, "summary": readback}

        return gate("schedule_callback", args, {"kind": kind, "to": target.employee_id, "customer": customer_id,
                                                "when": when.isoformat()}, readback, {}, apply)

    def reschedule_callback(args):
        cb = ctx.repos.callbacks.get(args.get("callback_id", ""))
        if cb is None:
            raise ToolInputError(f"Unknown callback_id '{args.get('callback_id')}'")
        sec.check_manage(me, cb)
        target = sec.employee(cb.assigned_to)
        when = when_from(str(args.get("scheduled_for", "")))
        sec.check_time(when, target)
        readback = f"Move callback {cb.callback_id} ({cb.reason}) to {say_time(when, tz_of(me.timezone), sec.now())}"

        def apply(p):
            sec.move_callback(cb.callback_id, when)
            return {"callback_id": cb.callback_id, "summary": readback}

        return gate("reschedule_callback", args, {"id": cb.callback_id, "when": when.isoformat()}, readback, {}, apply)

    def cancel_callback(args):
        cb = ctx.repos.callbacks.get(args.get("callback_id", ""))
        if cb is None:
            raise ToolInputError(f"Unknown callback_id '{args.get('callback_id')}'")
        sec.check_manage(me, cb)
        readback = f"Cancel callback {cb.callback_id} ({cb.reason})"

        def apply(p):
            sec.cancel_callback(cb.callback_id)
            return {"callback_id": cb.callback_id, "summary": readback}

        return gate("cancel_callback", args, {"id": cb.callback_id}, readback, {}, apply)

    def update_call_preference(args):
        target = sec.employee(args.get("employee_id") or me.employee_id)
        if target.employee_id != me.employee_id and not me.is_manager:
            raise SecretaryError("You can only change your own call preference.")
        changes = {k: args[k] for k in ("slot", "time", "days", "enabled") if args.get(k) is not None}
        if not changes:
            raise ToolInputError("Give at least one of slot, time, days, enabled.")
        if "time" in changes:  # accept "1 p.m." as well as "13:00"
            t = str(changes["time"])
            if not (len(t) == 5 and t[2] == ":" and t.replace(":", "").isdigit()):
                try:
                    local = parse_when(f"today at {t}" if "at" not in t else t, sec.now(), tz_of(target.timezone))
                except TimeParseError as e:
                    raise ToolInputError(str(e)) from None
                changes["time"] = local.astimezone(tz_of(target.timezone)).strftime("%H:%M")
        if isinstance(changes.get("days"), str):
            word = changes["days"].lower()
            changes["days"] = {"weekdays": ["mon", "tue", "wed", "thu", "fri"], "weekends": ["sat", "sun"],
                               "daily": list("mon tue wed thu fri sat sun".split())}.get(word, [word])
        # Validate now (nothing saved) so the read-back only describes a change that would work.
        sec.update_preference(target.employee_id, save=False, **changes)
        bits = []
        if "enabled" in changes:
            bits.append("turn calls on" if changes["enabled"] else "turn calls off")
        if "slot" in changes or "time" in changes:
            bits.append(f"call at {changes.get('time') or ctx.settings.slot_times.get(changes.get('slot'), '')}".strip())
        if "days" in changes:
            bits.append("on " + ", ".join(changes["days"]))
        who = "your" if target.employee_id == me.employee_id else f"{target.first_name}'s"
        readback = f"Change {who} call preference: " + ", ".join(bits)

        def apply(p):
            new = sec.update_preference(target.employee_id, **changes)
            return {"summary": readback, "time": new.time, "days": new.days, "enabled": new.enabled}

        return gate("update_call_preference", args, {"to": target.employee_id, **changes}, readback, {}, apply)

    async def end_call(args):
        state.hangup = True
        return {"status": "ending", "instruction": "Say a brief goodbye now. The call ends after you finish speaking."}

    cb_props = {"kind": {"type": "string", "enum": ["call_me_back", "customer_callback"]},
                "assigned_to": {"type": "string", "description": "employee_id who does the callback (default: the caller)"},
                "scheduled_for": {"type": "string", "description": "Natural language, like 'tomorrow at 10' or 'today at 3 pm'. "
                                  "Code resolves it; read back the resolved time from the result."},
                "reason": _STR, "customer_id": _STR, "confirmed": _CONFIRMED}
    for t in [
        Tool("schedule_callback", "Schedule a callback. call_me_back: Lazarus phones the employee again. customer_callback: "
             "a task for an employee to call a customer (the AI never calls customers). Needs read-back and a yes.",
             _obj(cb_props, ["kind", "scheduled_for", "reason"]), wrap(schedule_callback)),
        Tool("reschedule_callback", "Move a scheduled callback. Needs read-back and a yes.",
             _obj({"callback_id": _STR, "scheduled_for": _STR, "confirmed": _CONFIRMED}, ["callback_id", "scheduled_for"]),
             wrap(reschedule_callback)),
        Tool("cancel_callback", "Cancel a scheduled callback. Needs read-back and a yes.",
             _obj({"callback_id": _STR, "confirmed": _CONFIRMED}, ["callback_id"]), wrap(cancel_callback)),
        Tool("update_call_preference", "Change when (or whether) Lazarus phones an employee for the daily briefing. "
             "Needs read-back and a yes.",
             _obj({"employee_id": _STR, "slot": {"type": "string", "enum": ["morning", "afternoon", "evening", "custom"]},
                   "time": {"type": "string", "description": "24-hour HH:MM, like 13:00"},
                   "days": {"type": "array", "items": _STR, "description": "mon tue wed thu fri sat sun"},
                   "enabled": {"type": "boolean"}, "confirmed": _CONFIRMED}), wrap(update_call_preference)),
        Tool(END_TOOL, "Hang up. Call this after your closing summary and goodbye.", _obj({}), end_call),
    ]:
        registry.register(t)
