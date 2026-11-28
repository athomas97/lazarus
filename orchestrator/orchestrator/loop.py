"""The orchestrator: an event queue, one workflow per trigger, one workflow at a time per entity."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from orchestrator.activity import ActivityLog
from orchestrator.backends.router import BackendRouter
from orchestrator.config import fake_env, load_env, load_settings
from orchestrator.context import Context
from orchestrator.models import Action, ActivityEvent, Event, Pulse, utcnow
from orchestrator.repos.interfaces import Repos
from orchestrator.repos.memory import load_memory_repos
from orchestrator.tools.dealership import register_dealership_tools
from orchestrator.tools.mcp_adapter import PartsMCP
from orchestrator.tools.registry import ToolRegistry
from orchestrator.workflows import lead_revival, parts_recovery, reply_tagging, service_call, tradein

REVIVE_PULSES: tuple[Pulse, ...] = ("flatlining", "dead")


class Orchestrator:
    def __init__(self) -> None:
        self.ctx: Context
        self._mcp: PartsMCP
        self._queue: asyncio.Queue[Event] = asyncio.Queue()
        self._tasks: set[asyncio.Task] = set()
        self._worker: asyncio.Task | None = None
        self._last_pulse: dict[str, Pulse] = {}

    @classmethod
    async def from_env(cls, env: Mapping[str, str] | None = None, *, fake: bool = False,
                       mcp_transport: Any = None, repos: Repos | None = None) -> Orchestrator:
        """Validate config (fail fast), build backends, connect the Parts MCP server, start the worker.

        `env` defaults to `.env` plus the process environment. `fake=True` runs on FakeBackend.
        `mcp_transport` overrides PARTS_MCP_URL/COMMAND (tests pass the server object for an in-memory link).
        """
        env = dict(env) if env is not None else load_env()
        if fake:
            env = fake_env(env)
        settings = load_settings(env)
        repos = repos or load_memory_repos()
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
            pulse = lead_revival.compute_pulse(lead.last_contacted_at, self.ctx.settings, now or utcnow())
            pulses[lead.lead_id] = pulse
            if self._last_pulse.get(lead.lead_id) != pulse:
                self._last_pulse[lead.lead_id] = pulse
                await self.submit(Event(type="lead.pulse_changed", payload={"lead_id": lead.lead_id, "pulse": pulse}))
        return pulses

    async def shutdown(self) -> None:
        if self._worker:
            self._worker.cancel()
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*([self._worker] if self._worker else []), *self._tasks, return_exceptions=True)
        await self._mcp.close()
        await self.ctx.router.aclose()

    # ---------------------------------------------------------- internals
    def _decide(self, action_id: str, status: str, reason: str | None) -> Action:
        action = self.ctx.repos.actions.get(action_id)
        if action is None:
            raise KeyError(f"Unknown action_id '{action_id}'")
        if action.status != "pending_approval":
            raise ValueError(f"Action {action_id} is already {action.status}")
        action = action.model_copy(update={"status": status, "decided_at": utcnow(), "decision_reason": reason})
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
