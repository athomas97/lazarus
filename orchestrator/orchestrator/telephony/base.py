"""Telephony interface: how an employee's phone gets connected to a SecretaryCall."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Protocol

from orchestrator.models import CallOutcome, Employee

if TYPE_CHECKING:
    from orchestrator.workflows.secretary_call import SecretaryCall

StartCall = Callable[[], Awaitable["SecretaryCall"]]


class Telephony(Protocol):
    name: str

    async def run_call(self, employee: Employee, call_id: str, start: StartCall) -> CallOutcome:
        """Reach the employee and run the conversation until it ends.

        `start()` opens the voice session. Call it only once the person has actually answered, so an unanswered
        ring never costs a voice session. Return "no_answer" if nobody picked up, "failed" on error, otherwise
        "completed" (or "simulated" when no phone was involved). Must call `await call.end()` on any call it started.
        """
        ...

    async def aclose(self) -> None: ...
