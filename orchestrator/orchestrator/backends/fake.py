"""Scripted backends for tests and offline demos. No network, no keys.

FakeTextBackend.script can be:
  - None: the built-in demo brain (deterministic rules that drive the demo scenarios)
  - a list: responses popped in order (each a ChatResult, or a callable(messages, tools, tool_choice))
  - a callable(messages, tools, tool_choice) -> ChatResult

FakeVoiceBackend.turn is an async callable(session, user_text) run on every send_text(); it uses
session.call_tool(...) / session.say(...). None means the built-in demo turn.
"""

from __future__ import annotations

import asyncio
import copy
import itertools
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from orchestrator.backends.base import Backend, BackendError, ChatResult, ToolCall, ToolSpec, VoiceEvent, require_tools

_ids = itertools.count(1)


def say(text: str) -> ChatResult:
    return ChatResult(content=text)


def call(name: str, **arguments: Any) -> ChatResult:
    return calls((name, arguments))


def calls(*items: tuple[str, dict]) -> ChatResult:
    return ChatResult(
        content=None,
        tool_calls=[ToolCall(id=f"call_{next(_ids)}", name=n, arguments=a, raw_arguments=json.dumps(a)) for n, a in items],
    )


# ---------------------------------------------------------------- text


class FakeTextBackend(Backend):
    kind = "text"

    def __init__(self, name: str, script: Any = None, *, supports_tools: bool = True, fail: bool = False):
        self.name = name
        self.script = script
        self.supports_tools = supports_tools
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def chat(self, messages: list[dict], *, tools: list[ToolSpec], tool_choice: str = "auto") -> ChatResult:
        require_tools(self.name, tools)
        self.calls.append({"messages": copy.deepcopy(messages), "tools": [t.name for t in tools], "tool_choice": tool_choice})
        if self.fail:
            raise BackendError(f"Backend '{self.name}' request failed: simulated outage")
        if not self.supports_tools:
            result = say("I can only answer in plain text.")
        elif isinstance(self.script, list):
            if not self.script:
                raise BackendError(f"Backend '{self.name}': fake script exhausted")
            item = self.script.pop(0)
            result = item(messages, tools, tool_choice) if callable(item) else item
        elif callable(self.script):
            result = self.script(messages, tools, tool_choice)
        else:
            result = demo_brain(messages, tools, tool_choice)
        return ChatResult(content=result.content, tool_calls=list(result.tool_calls), backend=self.name)


def _tool_results(messages: list[dict]) -> list[tuple[str, Any, int]]:
    names: dict[str, str] = {}
    out = []
    for i, m in enumerate(messages):
        for tc in m.get("tool_calls") or []:
            names[tc["id"]] = tc["function"]["name"]
        if m.get("role") == "tool":
            try:
                content = json.loads(m["content"])
            except (TypeError, json.JSONDecodeError):
                content = m["content"]
            out.append((names.get(m["tool_call_id"], "?"), content, i))
    return out


def _context(messages: list[dict]) -> dict:
    for m in messages:
        if m.get("role") == "user":
            try:
                return json.loads(m["content"])
            except (TypeError, json.JSONDecodeError):
                return {}
    return {}


def demo_brain(messages: list[dict], tools: list[ToolSpec], tool_choice: str) -> ChatResult:
    """Deterministic stand-in for a model, enough to drive every demo scenario."""
    names = {t.name for t in tools}
    if tool_choice == "submit_tone_check":
        return call("submit_tone_check", pushy=False, reason="Friendly, specific and low-pressure.")
    if tool_choice == "submit_reply_tag":
        return call("submit_reply_tag", **_tag_reply(_context(messages).get("reply_text", "")))
    if tool_choice not in ("auto", "required", "none"):
        return call(tool_choice, ok=True)  # e.g. the config probe

    ctx, results = _context(messages), _tool_results(messages)
    if "compare_recovery_options" in names:
        return _parts_turn(ctx, results)
    if "submit_followup" in names:
        return _lead_turn(ctx, results, messages)
    if "submit_tradein_note" in names:
        return _tradein_turn(ctx, results)
    return say("Done.")


def _tag_reply(text: str) -> dict:
    t = text.lower()
    if any(w in t for w in ("stop", "unsubscribe", "opt out", "don't contact", "do not contact")):
        return {"tag": "opt_out", "reason": "Customer asked not to be contacted."}
    if any(w in t for w in ("not interested", "no thanks", "bought elsewhere")):
        return {"tag": "not_interested", "reason": "Customer declined."}
    days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "today", "tomorrow")
    if any(d in t for d in days) or "when" in t:
        return {"tag": "hot", "reason": "Customer is proposing a time to visit."}
    return {"tag": "warm", "reason": "Customer replied but has not committed."}


def _latest(results, name, after: int = -1):
    found = [r for n, r, i in results if n == name and i > after]
    return found[-1] if found else None


def _money(n: float) -> str:
    return f"${n:,.0f}"


def _lead_turn(ctx: dict, results, messages) -> ChatResult:
    lead_id = ctx.get("lead_id")
    first = (ctx.get("customer", {}).get("name") or "there").split()[0]
    feedback_at = max((i for i, m in enumerate(messages) if m.get("role") == "user"
                       and str(m.get("content", "")).startswith("Guardrail check failed")), default=-1)
    lead = _latest(results, "get_lead")
    if lead is None:
        return calls(("get_lead", {"lead_id": lead_id}), ("get_conversation_history", {"lead_id": lead_id}))
    wanted_id = lead.get("interested_vehicle_id")
    wanted = _latest(results, "get_vehicle")
    if wanted_id and wanted is None:
        return call("get_vehicle", vehicle_id=wanted_id)

    if feedback_at < 0:  # first attempt: naively pitch the vehicle they asked about, without checking stock
        v = wanted
        msg = (f"Hi {first}, the {v['year']} {v['make']} {v['model']} {v['trim']} you asked about is ready for a "
               f"test drive at {_money(v['price'])}. Want to come by this week?")
        return call("submit_followup", message=msg, vehicle_ids=[v["vehicle_id"]])

    found = _latest(results, "search_inventory", after=feedback_at)
    if found is None:
        return call("search_inventory", make=wanted["make"], model=wanted["model"])
    if not found:
        return call("submit_followup", message=f"Hi {first}, just checking in. Are you still looking for a vehicle?", vehicle_ids=[])
    v = found[0]
    msg = (f"Hi {first}, the {wanted['model']} you asked about has found a new home, but we just got a "
           f"{v['year']} {v['make']} {v['model']} {v['trim']} in stock at {_money(v['price'])}. "
           f"Would you like to see it this week?")
    return call("submit_followup", message=msg, vehicle_ids=[v["vehicle_id"]])


def _parts_turn(ctx: dict, results) -> ChatResult:
    sid = ctx.get("service_id")
    if _latest(results, "get_service_request") is None:
        return call("get_service_request", service_id=sid)
    cmp = _latest(results, "compare_recovery_options")
    if cmp is None:
        return call("compare_recovery_options", service_id=sid)
    if not isinstance(cmp, dict) or not cmp.get("best_option_id"):
        return say("No faster compatible option was found, so the current order should stay in place.")
    best = next(o for o in cmp["options"] if o["option_id"] == cmp["best_option_id"])
    where = best["location"]["city"]
    if best["source_type"] == "donor_vehicle":
        return say(f"A compatible part was found in donor inventory in {where}.")
    return say(f"A faster compatible part is available from a supplier in {where}.")


def _tradein_turn(ctx: dict, results) -> ChatResult:
    sid = ctx.get("service_id")
    svc = _latest(results, "get_service_request")
    if svc is None:
        return call("get_service_request", service_id=sid)
    found = _latest(results, "search_inventory")
    if found is None:
        return call("search_inventory", body_style="suv")
    picks = sorted(found, key=lambda v: v["price"])[:2]
    v = svc["vehicle"]
    options = " or ".join(f"{p['year']} {p['make']} {p['model']} {p['trim']} at {_money(p['price'])}" for p in picks)
    msg = (f"{svc['customer']['name']}'s {v['year']} {v['make']} {v['model']} has been in service for "
           f"{svc['days_waiting']} days with a {_money(svc['repair_quote_total'])} repair quote. "
           f"It may be a good moment to suggest a trade-in: {options}.")
    return call("submit_tradein_note", message=msg, vehicle_ids=[p["vehicle_id"] for p in picks])


# ---------------------------------------------------------------- voice

VoiceTurn = Callable[["FakeVoiceSession", str], Awaitable[None]]


class FakeVoiceBackend(Backend):
    kind = "voice"

    def __init__(self, name: str, turn: VoiceTurn | None = None, *, supports_tools: bool = True, fail: bool = False):
        self.name = name
        self.turn = turn
        self.supports_tools = supports_tools
        self.fail = fail
        self.sessions: list[FakeVoiceSession] = []

    async def open_session(self, *, instructions: str, tools: list[ToolSpec]) -> FakeVoiceSession:
        require_tools(self.name, tools)
        if self.fail:
            raise BackendError(f"Backend '{self.name}' could not open a voice session: simulated outage")
        session = FakeVoiceSession(self, instructions, tools)
        self.sessions.append(session)
        return session


class FakeVoiceSession:
    def __init__(self, backend: FakeVoiceBackend, instructions: str, tools: list[ToolSpec]):
        self.backend = backend
        self.instructions = instructions
        self.tools = tools
        self.user_inputs: list[str | bytes] = []
        self.emitted_tool_calls: list[tuple[str, str, dict]] = []
        self.tool_results: list[tuple[str, dict]] = []
        self.closed = False
        self._queue: asyncio.Queue[VoiceEvent | None] = asyncio.Queue()
        self._pending: dict[str, asyncio.Future] = {}
        self._task: asyncio.Task | None = None
        self._n = 0

    # -- VoiceSession interface
    async def send_audio(self, chunk: bytes) -> None:
        self.user_inputs.append(chunk)  # the fake only responds to send_text

    async def send_text(self, text: str) -> None:
        self.user_inputs.append(text)
        self._task = asyncio.create_task(self._run_turn(text))

    async def events(self) -> AsyncIterator[VoiceEvent]:
        while True:
            ev = await self._queue.get()
            if ev is None:
                return
            yield ev

    async def send_tool_result(self, call_id: str, output: dict) -> None:
        self.tool_results.append((call_id, output))
        fut = self._pending.pop(call_id, None)
        if fut is None:
            raise ValueError(f"Unknown call_id '{call_id}'")
        fut.set_result(output)

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self._task and not self._task.done():
            self._task.cancel()
        for fut in self._pending.values():
            fut.cancel()
        self._queue.put_nowait(None)

    # -- helpers for scripted turns
    async def call_tool(self, name: str, arguments: dict) -> dict:
        self._n += 1
        call_id = f"fcall_{self._n}"
        fut = asyncio.get_running_loop().create_future()
        self._pending[call_id] = fut
        self.emitted_tool_calls.append((call_id, name, arguments))
        await self._queue.put(VoiceEvent("tool_call", call_id=call_id, name=name, arguments=arguments))
        return await fut

    async def say(self, text: str) -> None:
        await self._queue.put(VoiceEvent("transcript", text=text, role="assistant"))
        await self._queue.put(VoiceEvent("audio", audio=b"FAKE-PCM16-AUDIO"))

    async def _run_turn(self, text: str) -> None:
        try:
            if not self.backend.supports_tools:
                await self.say("Sorry, I can't look that up.")
            else:
                await (self.backend.turn or demo_voice_turn)(self, text)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await self._queue.put(VoiceEvent("error", message=f"{type(e).__name__}: {e}"))
        if not self.closed:
            await self._queue.put(VoiceEvent("turn_end"))


async def demo_voice_turn(session: FakeVoiceSession, text: str) -> None:
    if any(t.name == "get_briefing" for t in session.tools):
        return await secretary_voice_turn(session, text)
    if any(t.name == "lazarus_probe" for t in session.tools):
        await session.call_tool("lazarus_probe", {"ok": True})
        await session.say("Probe complete.")
        return
    m = re.search(r"\bS\d{3}\b", text)
    sid = m.group(0) if m else "S102"
    svc = await session.call_tool("get_service_request", {"service_id": sid})
    if "error" in svc:
        await session.say("Hi, I'm the dealership's AI assistant. I couldn't find that service request. Could you check the number?")
        return
    cmp = await session.call_tool("compare_recovery_options", {"service_id": sid})
    first = svc["customer"]["name"].split()[0]
    intro = f"Hi {first}, I'm the dealership's AI assistant. "
    if cmp.get("best_option_id"):
        best = next(o for o in cmp["options"] if o["option_id"] == cmp["best_option_id"])
        text_out = (
            f"{intro}Your original part is still about {cmp['current']['eta_days_remaining']} days away, but we've found "
            f"a compatible part at our {best['location']['city']} location that could arrive in about {best['eta_days']} days. "
            f"A technician is confirming it fits your car before anything goes ahead, and the service team will message you to approve."
        )
    else:
        text_out = f"{intro}Your part is on its way, and the service team will update you as soon as it arrives."
    await session.say(text_out)


# ---------------------------------------------------------------- secretary brain

_YES = {"yes", "yeah", "yep", "yup", "correct", "right", "sure", "that's right", "please do", "go ahead", "confirm"}
_NO = {"no", "nope", "cancel", "don't", "never mind"}
_BYE = ("goodbye", "bye", "that's all", "that is all", "nothing else")
_DEPARTMENTS = ("management", "sales", "service", "parts")


async def secretary_voice_turn(session: FakeVoiceSession, text: str) -> None:
    """Deterministic secretary: briefing, team status, callbacks with read-back + confirmation, goodbye."""
    me = re.search(r"employee_id: (\w+)", session.instructions)
    me = me.group(1) if me else "priya"
    memo: dict = session.__dict__.setdefault("memo", {"pending": None, "done": []})
    t = text.lower().strip()
    bare = t.strip(" .!?,")

    async def propose(tool: str, args: dict) -> None:
        out = await session.call_tool(tool, args)
        if "error" in out:
            await session.say(out["error"])
        elif out.get("status") == "needs_confirmation":
            memo["pending"] = (tool, args)
            await session.say(f"{out['read_back']}, right?")
        else:
            await session.say(f"Done. {out.get('summary', '')}")

    if t.startswith("[the call has just connected"):
        b = await session.call_tool("get_briefing", {"employee_id": me})
        parts = [f"Good morning {b['employee']}. This is Lazarus, the dealership's AI assistant."]
        parts += [f"{x}." for x in b["top_attention"]]
        for label, n in b["counts"]["pending_by_type"].items():
            if "trade-in" in label:
                parts.append(f"There is also {n} {label} waiting for sales.")
        await session.say(" ".join(parts) + " Anything you'd like me to do?")
    elif memo["pending"] and bare in _YES:
        tool, args = memo["pending"]
        memo["pending"] = None
        out = await session.call_tool(tool, {**args, "confirmed": True})
        if "error" in out:
            await session.say(out["error"])
        else:
            memo["done"].append(out.get("summary", ""))
            await session.say(f"Done. {out.get('summary', '')}. Anything else?")
    elif memo["pending"] and bare in _NO:
        memo["pending"] = None
        await session.say("Okay, I won't change anything. Anything else?")
    elif "working on" in t or "team status" in t:
        dept = next((d for d in _DEPARTMENTS if d in t), None)
        out = await session.call_tool("get_team_status", {"department": dept} if dept else {})
        infos = {out["department"]: out} if dept else out
        lines = []
        for d, info in infos.items():
            for o in info["owners"]:
                work = "; ".join(i["title"] + (" (blocked)" if i["status"] == "blocked" else "") for i in o["items"] if i["status"] != "done")
                if work:
                    lines.append(f"In {d}, {o['owner']} is working on: {work}.")
            for p in info["pending_approvals"]:
                lines.append(f"Waiting for approval: {p['summary']}.")
        await session.say(" ".join(lines) or "Nothing open there right now.")
    elif m := re.search(r"have (\w+) call (.+?) ((?:tomorrow|today|on|at|in) .+?)[.!]?$", text.strip(), re.I):
        who, customer, when = m.groups()
        who = who.lower()
        found = await session.call_tool("find_customer", {"name": customer})
        if not isinstance(found, dict) or "error" in found or not found.get("result", found):
            await session.say(f"I couldn't find a customer called {customer}.")
            return
        rows = found.get("result", found)
        await propose("schedule_callback", {"kind": "customer_callback", "assigned_to": who, "customer_id": rows[0]["customer_id"],
                                            "scheduled_for": when, "reason": "a follow-up"})
    elif m := re.search(r"call me back (.+?) (?:to|about|for) (.+?)[.!]?$", text.strip(), re.I):
        await propose("schedule_callback", {"kind": "call_me_back", "assigned_to": me, "scheduled_for": m.group(1),
                                            "reason": m.group(2)})
    elif any(w in t for w in _BYE):
        await session.call_tool("end_call", {})
        done = memo["done"]
        recap = ("I've made these changes: " + "; ".join(done) + ".") if done else "I didn't change anything."
        await session.say(f"{recap} Goodbye.")
    else:
        await session.say("I can give you a briefing, say what each team is working on, or schedule callbacks.")
