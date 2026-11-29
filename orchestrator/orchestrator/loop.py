"""The orchestrator: an event queue, one workflow per trigger, one workflow at a time per entity."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import uuid
from datetime import datetime
from typing import Any

from orchestrator.activity import ActivityLog
from orchestrator.backends.router import BackendRouter
from orchestrator.config import fake_env, load_env, load_settings
from orchestrator.context import Context
from orchestrator.models import (
    Action, ActivityEvent, Callback, CallLog, CallPreference, Event, Pulse, utcnow,
)
from orchestrator.repos.interfaces import Repos
from orchestrator.repos.memory import load_memory_repos
from orchestrator.scheduler import Scheduler
from orchestrator.secretary import Secretary
from orchestrator.telephony.base import Telephony
from orchestrator.timeutil import is_quiet, tz_of
from orchestrator.tools.secretary import register_secretary_reads
from orchestrator.tools.dealership import register_dealership_tools
from orchestrator.tools.mcp_adapter import PartsMCP
from orchestrator.tools.registry import ToolRegistry
from orchestrator.workflows import lead_revival, parts_recovery, reply_tagging, secretary_call, service_call, tradein
from orchestrator.workflows.morning_report import generate_morning_report

REVIVE_PULSES: tuple[Pulse, ...] = ("flatlining", "dead")


class Orchestrator:
    def __init__(self) -> None:
        self.ctx: Context
        self._mcp: PartsMCP
        self._queue: asyncio.Queue[Event] = asyncio.Queue()
        self._tasks: set[asyncio.Task] = set()
        self._worker: asyncio.Task | None = None
        self._last_pulse: dict[str, Pulse] = {}
        self.telephony: Telephony
        self.secretary: Secretary
        self.scheduler: Scheduler

    @classmethod
    async def from_env(cls, env: Mapping[str, str] | None = None, *, fake: bool = False,
                       mcp_transport: Any = None, repos: Repos | None = None, telephony: Telephony | None = None,
                       start_scheduler: bool | None = None, demo_live_calls: bool = False) -> Orchestrator:
        """Validate config (fail fast), build backends, connect the Parts MCP server, start the worker.

        `env` defaults to `.env` plus the process environment. `fake=True` runs on FakeBackend.
        `mcp_transport` overrides PARTS_MCP_URL/COMMAND (tests pass the server object for an in-memory link).
        `telephony` overrides LAZARUS_TELEPHONY. The scheduler starts by default only with real telephony; pass
        `start_scheduler=True` to force it.
        """
        env = dict(env) if env is not None else load_env()
        if fake:
            env = fake_env(env, live_calls=demo_live_calls)
        settings = load_settings(env)
        repos = repos or load_memory_repos(env=env)
        activity = ActivityLog(repos.activity)

        def on_fallback(route: str, frm: str, to: str, reason: str) -> None:
            activity.record("orchestrator", "fallback", f"route {route}: {reason}; falling back to backend '{to}'", backend=to)

        registry = ToolRegistry()
        register_dealership_tools(registry, repos)
        self = cls()
        self.ctx = Context(settings=settings, router=BackendRouter.from_settings(settings, on_fallback),
                           registry=registry, repos=repos, activity=activity, emit=self.submit)
        self._mcp = PartsMCP(settings, activity, transport=mcp_transport)
        await self._mcp.connect(registry)
        register_secretary_reads(registry, self.ctx)
        self.secretary = Secretary(self.ctx)
        self.telephony = telephony or self._build_telephony(settings, read_only=demo_live_calls)
        self.scheduler = Scheduler(self)
        if start_scheduler if start_scheduler is not None else settings.telephony == "twilio":
            self.scheduler.start()
        self._worker = asyncio.create_task(self._work())
        return self

    # ---------------------------------------------------------- public interface
    async def submit(self, event: Event) -> None:
        await self._queue.put(event)

    async def wait_idle(self) -> None:
        """Wait until every submitted event, including follow-up events, has been handled."""
        await self._queue.join()

    async def approve(self, action_id: str) -> Action:
        return self._decide(action_id, "approved", None)

    async def reject(self, action_id: str, reason: str) -> Action:
        return self._decide(action_id, "rejected", reason)

    @property
    def parts_mcp_connected(self) -> bool:
        return self._mcp.connected

    def list_actions(self, status: str | None = None) -> list[Action]:
        return self.ctx.repos.actions.list(status)

    def activity_since(self, event_id: int = 0) -> list[ActivityEvent]:
        return self.ctx.activity.since(event_id)

    async def start_voice_call(self, service_id: str) -> service_call.VoiceCall:
        return await service_call.start_voice_call(self.ctx, service_id)

    async def scan_leads(self, now: datetime | None = None) -> dict[str, Pulse]:
        """Compute every lead's pulse in plain code and submit lead.pulse_changed for each change."""
        pulses = {}
        for lead in self.ctx.repos.leads.list():
            pulse = lead_revival.compute_pulse(lead.last_contacted_at, self.ctx.settings, now or self.ctx.clock())
            pulses[lead.lead_id] = pulse
            if self._last_pulse.get(lead.lead_id) != pulse:
                self._last_pulse[lead.lead_id] = pulse
                await self.submit(Event(type="lead.pulse_changed", payload={"lead_id": lead.lead_id, "pulse": pulse}))
        return pulses

    async def shutdown(self) -> None:
        await self.scheduler.stop()
        await self.telephony.aclose()
        if self._worker:
            self._worker.cancel()
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*([self._worker] if self._worker else []), *self._tasks, return_exceptions=True)
        await self._mcp.close()
        await self.ctx.router.aclose()

    # ---------------------------------------------------------- secretary: preferences, callbacks, calls
    def get_call_preference(self, employee_id: str) -> CallPreference:
        return self.secretary.get_preference(employee_id)

    async def set_call_preference(self, employee_id: str, **changes: Any) -> CallPreference:
        """slot, time, days, enabled, topics, consent=True (records consent). Raises SecretaryError on invalid input."""
        return self.secretary.update_preference(employee_id, **changes)

    def list_callbacks(self, employee_id: str | None = None, status: str | None = None) -> list[Callback]:
        return self.ctx.repos.callbacks.list(employee_id, status)

    def list_call_logs(self, employee_id: str | None = None) -> list[CallLog]:
        return self.ctx.repos.call_logs.list(employee_id)

    def team_status(self, department: str | None = None) -> dict[str, Any]:
        """The same data the secretary reads aloud, for the dashboard."""
        return self.secretary.work_status(department)

    async def trigger_call_now(self, employee_id: str, *, wait: bool = False) -> str:
        """Place a briefing call right now and return its call_id. `wait=True` also waits for the call to finish."""
        self._check_callable(employee_id, check_quiet=self.telephony.name != "simulated")
        call_id = f"call-{uuid.uuid4().hex[:16]}"
        task = asyncio.create_task(self.run_call(employee_id, "briefing call you asked for", call_id=call_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        if wait:
            await task
        return call_id

    def _check_callable(self, employee_id: str, *, check_quiet: bool) -> None:
        """Rules that hold for every call: the person exists, has opted in, and it is not quiet hours."""
        emp = self.ctx.repos.employees.get(employee_id)
        if emp is None:
            raise KeyError(f"Unknown employee_id '{employee_id}'")
        pref = self.ctx.repos.preferences.get(employee_id)
        if pref is None or pref.consent_recorded_at is None:
            raise PermissionError(f"{emp.first_name} has not opted in to calls (no recorded consent)")
        s = self.ctx.settings
        if check_quiet and is_quiet(self.ctx.clock(), tz_of(emp.timezone), s.quiet_hours_start, s.quiet_hours_end):
            raise PermissionError(f"Quiet hours ({s.quiet_hours_start} to {s.quiet_hours_end}): not calling {emp.first_name}")

    async def run_call(self, employee_id: str, reason: str, *, call_id: str | None = None) -> CallLog | None:
        """One call, start to finish, always ending in a CallLog. None if this employee is already on a call."""
        self._check_callable(employee_id, check_quiet=False)  # quiet hours are the scheduler's and trigger's job
        emp = self.ctx.repos.employees.get(employee_id)
        lock = self.ctx.lock(f"employee:{employee_id}")
        if lock.locked():
            self.ctx.activity.record("scheduler", "guardrail", f"{employee_id} is already on a call; not calling again",
                                     entity={"employee_id": employee_id})
            return None
        async with lock:
            call_id = call_id or f"call-{uuid.uuid4().hex[:16]}"
            holder: dict[str, secretary_call.SecretaryCall] = {}

            async def start() -> secretary_call.SecretaryCall:
                holder["call"] = await secretary_call.start_secretary_call(self.ctx, emp, call_id, reason)
                return holder["call"]

            started = self.ctx.clock()
            spoken = None
            try:
                announce = getattr(self.telephony, "run_announcement", None)
                if announce and getattr(self.telephony, "read_only", False):
                    report = await generate_morning_report(self.ctx, "E001") if emp.is_manager else None
                    if report:
                        summary = report.summary
                    else:
                        briefing = self.secretary.briefing(employee_id)
                        summary = ". ".join(briefing["top_attention"]) or "No urgent updates."
                    spoken = f"Hello {emp.first_name}, this is the Lazarus morning briefing. {summary} Goodbye."
                    outcome = await announce(emp, call_id, spoken)
                else:
                    outcome = await self.telephony.run_call(emp, call_id, start)
            except Exception as e:
                self.ctx.activity.record("secretary", "error", f"call {call_id} failed: {type(e).__name__}: {e}",
                                         entity={"call_id": call_id, "employee_id": employee_id})
                outcome = "failed"
            call = holder.get("call")
            if call is not None:
                await call.end()  # idempotent; runs the post-call transcript checks
            log = CallLog(call_id=call_id, employee_id=employee_id, started_at=started, ended_at=self.ctx.clock(),
                          outcome=outcome, transcript=list(call.transcripts) if call else ([("assistant", spoken)] if spoken and outcome == "completed" else []),
                          tools_used=list(call.tools_used) if call else [],
                          callbacks_created=list(call.state.callbacks_created) if call else [])
            self.ctx.repos.call_logs.add(log)
            self.ctx.activity.record("secretary", "voice_session",
                                     f"call {call_id} to {emp.first_name} {outcome}; {len(log.callbacks_created)} callbacks created",
                                     entity={"call_id": call_id, "employee_id": employee_id})
            return log

    def _build_telephony(self, settings, *, read_only: bool = False) -> Telephony:
        if settings.telephony == "twilio":
            from orchestrator.telephony.twilio import TwilioTelephony

            backend = settings.backends[settings.routes["SECRETARY_CALL"].backend]
            return TwilioTelephony(settings, self.ctx.activity, backend_audio_format=backend.audio_format, read_only=read_only)
        from orchestrator.telephony.simulated import SimulatedTelephony

        return SimulatedTelephony()

    # ---------------------------------------------------------- internals
    def _decide(self, action_id: str, status: str, reason: str | None) -> Action:
        action = self.ctx.repos.actions.get(action_id)
        if action is None:
            raise KeyError(f"Unknown action_id '{action_id}'")
        if action.status != "pending_approval":
            raise ValueError(f"Action {action_id} is already {action.status}")
        decided_at = utcnow()
        changes = {"status": status, "decided_at": decided_at, "decision_reason": reason}
        if status == "approved" and action.draft_message and action.agent != "staff_message_draft":
            changes["sent_at"] = decided_at
        action = action.model_copy(update=changes)
        self.ctx.repos.actions.update(action)
        self.ctx.activity.record("orchestrator", "event_received",
                                 f"{action.type} {action_id} {status}" + (f": {reason}" if reason else " (sending is simulated)"),
                                 entity=action.entity)
        return action

    async def _work(self) -> None:
        while True:
            event = await self._queue.get()
            self.ctx.activity.record("orchestrator", "event_received", f"{event.type} {event.payload}",
                                     entity={k: str(v) for k, v in event.payload.items() if k.endswith("_id")})
            task = asyncio.create_task(self._run(event))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _run(self, event: Event) -> None:
        try:
            p = event.payload
            key = f"lead:{p['lead_id']}" if "lead_id" in p else f"service:{p['service_id']}"
            async with self.ctx.lock(key):
                await self._dispatch(event)
        except KeyError as e:
            self.ctx.activity.record("orchestrator", "error", f"{event.type}: missing payload field {e}")
        except Exception as e:
            self.ctx.activity.record("orchestrator", "error", f"{event.type} failed: {type(e).__name__}: {e}")
        finally:
            self._queue.task_done()

    async def _dispatch(self, event: Event) -> None:
        p, ctx = event.payload, self.ctx
        if event.type == "lead.pulse_changed":
            if p["pulse"] in REVIVE_PULSES:
                await lead_revival.run(ctx, p["lead_id"], p["pulse"])
            else:
                ctx.activity.record("orchestrator", "event_received", f"lead {p['lead_id']} is {p['pulse']}; no workflow",
                                    entity={"lead_id": p["lead_id"]})
        elif event.type == "lead.reply_received":
            await reply_tagging.run(ctx, p["lead_id"], p["text"])
        elif event.type == "parts_order.delayed":
            await parts_recovery.run(ctx, p["service_id"])
        elif event.type == "service.recovery_evaluated":
            await tradein.run(ctx, p["service_id"])
