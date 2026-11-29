"""Simulated telephony: no phone. Drives the voice session with scripted or typed lines.

Used by tests, `--fake`, and as the stage backup when the venue's network or phone signal fails.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence

from orchestrator.models import CallOutcome, Employee
from orchestrator.telephony.base import StartCall

CLOSING_LINE = "That's all for now, thanks. Goodbye."


class SimulatedTelephony:
    name = "simulated"

    def __init__(self, script: Sequence[str] | None = None, *, ask: Callable[[str], str] | None = None,
                 echo: Callable[[str], None] | None = None, no_answer: bool = False, turn_timeout: float = 30):
        """script: the employee's lines, in order. ask: read the next line from the keyboard (interactive).
        echo: print each line as it is spoken. no_answer: pretend nobody picks up."""
        self.script = list(script or [])
        self.ask = ask
        self.echo = echo
        self.no_answer = no_answer
        self.turn_timeout = turn_timeout
        self.attempts = 0

    async def run_call(self, employee: Employee, call_id: str, start: StartCall) -> CallOutcome:
        self.attempts += 1
        if self.no_answer:
            return "no_answer"
        call = await start()
        drain = asyncio.create_task(self._drain(call))
        shown = 0
        try:
            await call.start_conversation()
            lines = iter(self.script)
            while True:
                await call.wait_turn(self.turn_timeout)
                shown = self._show(call, shown)
                if call.finished.is_set():
                    break
                line = await self._next_line(employee, lines)
                if line is None:
                    break
                if self.echo and self.ask is None:
                    self.echo(f"  {employee.first_name} > {line}")
                await call.send_text(line)
            if not call.finished.is_set():  # script ran out: hang up politely
                await call.send_text(CLOSING_LINE)
                await call.wait_turn(self.turn_timeout)
                shown = self._show(call, shown)
        finally:
            await call.end()
            await drain
        return "simulated"

    async def _next_line(self, employee: Employee, lines) -> str | None:
        if self.ask is not None:
            text = await asyncio.to_thread(self.ask, f"{employee.first_name} > ")
            return text.strip() or None
        return next(lines, None)

    def _show(self, call, shown: int) -> int:
        if self.echo:
            for role, text in call.transcripts[shown:]:
                if role == "assistant":
                    self.echo(f"  Lazarus: {text}")
        return len(call.transcripts)

    @staticmethod
    async def _drain(call) -> None:
        async for _ in call.audio_out():  # nobody is listening; keep the queue from growing
            pass

    async def aclose(self) -> None:
        pass
