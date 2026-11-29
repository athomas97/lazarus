"""Scheduler: places each employee's briefing call at their preferred local time, and due `call_me_back` callbacks.

Rules, all in plain code:
  * times are computed in each employee's timezone (daylight saving handled by zoneinfo), compared as aware UTC;
  * never double-call: one lock per employee (in Orchestrator._run_call) and `last_called_for` stored on the
    preference, so a restart or a slow tick can't call twice for the same slot;
  * a slot is only called within GRACE of its time, so starting the server at noon never fires the morning call;
  * quiet hours: never call inside them, whatever was asked;
  * no answer: retry once after LAZARUS_CALL_RETRY_MINUTES, then stop (every attempt is logged).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from orchestrator.timeutil import is_quiet, preference_due, tz_of

if TYPE_CHECKING:
    from orchestrator.loop import Orchestrator

TICK_SECONDS = 30
GRACE = timedelta(minutes=15)


@dataclass
class _Retry:
    due: datetime
    employee_id: str
    reason: str


class Scheduler:
    def __init__(self, orch: Orchestrator, *, interval: float = TICK_SECONDS, grace: timedelta = GRACE):
        self.orch = orch
        self.interval = interval
        self.grace = grace
        self._retries: list[_Retry] = []
        self._tasks: set[asyncio.Task] = set()
        self._loop_task: asyncio.Task | None = None

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._loop_task is None:
            self._loop_task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*([self._loop_task] if self._loop_task else []), *self._tasks, return_exceptions=True)
        self._loop_task = None

    async def wait_idle(self) -> None:
        """Wait for every call the scheduler started (tests, with a fake clock)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception as e:  # never let one bad tick kill the scheduler
                self.orch.ctx.activity.record("scheduler", "error", f"tick failed: {type(e).__name__}: {e}")
            await asyncio.sleep(self.interval)

    # ------------------------------------------------------------ one tick
    async def tick(self, now: datetime | None = None) -> list[str]:
        """Start every call that is due at `now`. Returns the employee ids being called."""
        ctx = self.orch.ctx
        now = now or ctx.clock()
        started: list[str] = []

        for pref in ctx.repos.preferences.list():
            if not (pref.enabled and pref.consent_recorded_at):
                continue
            slot = preference_due(pref, now, self.grace)
            if slot is None or pref.last_called_for == slot.isoformat():
                continue
            emp = ctx.repos.employees.get(pref.employee_id)
            if emp is None or self._blocked_by_quiet(now, emp.timezone):
                continue
            ctx.repos.preferences.save(pref.model_copy(update={"last_called_for": slot.isoformat()}))  # before calling
            self._spawn(emp.employee_id, f"scheduled {pref.slot} briefing", attempt=1, now=now)
            started.append(emp.employee_id)

        for cb in ctx.repos.callbacks.list(status="scheduled"):
            if cb.kind != "call_me_back" or cb.scheduled_for > now:
                continue
            if now >= cb.scheduled_for + self.grace:
                ctx.repos.callbacks.update(cb.model_copy(update={"status": "cancelled"}))
                ctx.activity.record("scheduler", "error", f"callback {cb.callback_id} was missed (more than "
                                    f"{int(self.grace.total_seconds() // 60)} minutes late) and was cancelled",
                                    entity={"callback_id": cb.callback_id})
                continue
            emp = ctx.repos.employees.get(cb.assigned_to)
            if emp is None or self._blocked_by_quiet(now, emp.timezone):
                continue
            ctx.repos.callbacks.update(cb.model_copy(update={"status": "done"}))
            self._spawn(emp.employee_id, f"callback you asked for: {cb.reason}", attempt=1, now=now)
            started.append(emp.employee_id)

        due, self._retries = [r for r in self._retries if r.due <= now], [r for r in self._retries if r.due > now]
        for r in due:
            if not self._blocked_by_quiet(now, ctx.repos.employees.get(r.employee_id).timezone):
                self._spawn(r.employee_id, r.reason, attempt=2, now=now)
                started.append(r.employee_id)
        return started

    def _blocked_by_quiet(self, now: datetime, timezone: str) -> bool:
        s = self.orch.ctx.settings
        return is_quiet(now, tz_of(timezone), s.quiet_hours_start, s.quiet_hours_end)

    # ------------------------------------------------------------ placing a call
    def _spawn(self, employee_id: str, reason: str, *, attempt: int, now: datetime) -> None:
        task = asyncio.create_task(self._call(employee_id, reason, attempt, now))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _call(self, employee_id: str, reason: str, attempt: int, now: datetime) -> None:
        ctx = self.orch.ctx
        try:
            log = await self.orch.run_call(employee_id, reason)
        except Exception as e:
            ctx.activity.record("scheduler", "error", f"call to {employee_id} failed: {type(e).__name__}: {e}")
            return
        if log is not None and log.outcome == "no_answer":
            if attempt == 1:
                due = now + timedelta(minutes=ctx.settings.call_retry_minutes)
                self._retries.append(_Retry(due, employee_id, reason))
                ctx.activity.record("scheduler", "event_received",
                                    f"{employee_id} did not answer; will retry once in {ctx.settings.call_retry_minutes} minutes",
                                    entity={"employee_id": employee_id})
            else:
                ctx.activity.record("scheduler", "error", f"{employee_id} did not answer the retry; giving up",
                                    entity={"employee_id": employee_id})
