"""Service call (voice): a customer calls about their repair; the voice agent answers with the same tools.

The VoiceCall handle exposes audio in / audio out. Connecting it to a microphone or phone line is out of scope.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from typing import Any

from orchestrator.agent import execute_tool, load_prompt
from orchestrator.backends.base import BackendError, BackendKindError, VoiceEvent, VoiceSession
from orchestrator.context import Context
from orchestrator.guardrails import VOICE_BANNED_PHRASES, banned_phrases, numbers_not_from_tools
from orchestrator.models import Action, Event
from orchestrator.workflows.parts_recovery import create_recovery_actions, recommendation_from

AGENT = "service_call"
ALLOWED_TOOLS = ["get_service_request", "get_parts_order", "compare_recovery_options"]


class VoiceCall:
    def __init__(self, ctx: Context, service_id: str, session: VoiceSession, backend_name: str):
        self.ctx = ctx
        self.service_id = service_id
        self.entity = {"service_id": service_id}
        self.backend_name = backend_name
        self.transcripts: list[tuple[str, str]] = []
        self.tool_results: list[Any] = []
        self.compare: dict | None = None
        self.actions: list[Action] = []
        self.violations: list[str] = []
        self._session = session
        self._audio: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._turn_done = asyncio.Event()
        self._tool_calls = 0
        self._ended = False
        self._pump_task = asyncio.create_task(self._pump())

    # ---------------------------------------------------------- public handle
    async def send_audio(self, chunk: bytes) -> None:
        await self._session.send_audio(chunk)

    async def send_text(self, text: str) -> None:
        """Text input to the voice session (demos and tests; no microphone needed)."""
        self._turn_done.clear()
        self._transcript("user", text)
        await self._session.send_text(text)

    async def audio_out(self) -> AsyncIterator[bytes]:
        while True:
            chunk = await self._audio.get()
            if chunk is None:
                return
            yield chunk

    async def wait_turn(self, timeout: float | None = None) -> None:
        """Wait until the assistant finishes its current turn (or the session stops)."""
        await asyncio.wait_for(self._turn_done.wait(), timeout)

    async def end(self) -> list[Action]:
        if self._ended:
            return self.actions
        self._ended = True
        await self._session.close()
        self._pump_task.cancel()
        try:
            await self._pump_task
        except (asyncio.CancelledError, Exception):
            pass
        self.ctx.activity.record(AGENT, "voice_session", f"call ended after {self._tool_calls} tool calls",
                                 entity=self.entity, backend=self.backend_name)
        self._check_transcript()
        if self.compare is not None and recommendation_from(self.compare) is not None:
            async with self.ctx.lock(f"service:{self.service_id}"):
                self.actions = create_recovery_actions(
                    self.ctx, agent=AGENT, service_id=self.service_id, cmp=self.compare, ai_summary=None,
                    tool_results=self.tool_results, customer_update=False,
                )
            await self.ctx.emit(Event(type="service.recovery_evaluated", payload={"service_id": self.service_id}))
        return self.actions

    # ---------------------------------------------------------- internals
    def _transcript(self, role: str, text: str) -> None:
        self.transcripts.append((role, text))
        self.ctx.activity.record(AGENT, "transcript", f"{role}: {text}", entity=self.entity, backend=self.backend_name)

    async def _pump(self) -> None:
        try:
            async for ev in self._session.events():
                if ev.type == "audio" and ev.audio:
                    await self._audio.put(ev.audio)
                elif ev.type == "transcript" and ev.text:
                    self._transcript(ev.role or "assistant", ev.text)
                elif ev.type == "tool_call":
                    if not await self._handle_tool_call(ev):
                        break
                elif ev.type == "turn_end":
                    self._turn_done.set()
                elif ev.type == "error":
                    self.ctx.activity.record(AGENT, "error", f"voice session error: {ev.message}", entity=self.entity,
                                             backend=self.backend_name)
                    break
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.ctx.activity.record(AGENT, "error", f"voice session failed: {type(e).__name__}", entity=self.entity,
                                     backend=self.backend_name)
        finally:
            self._turn_done.set()
            await self._audio.put(None)
        # Stopped on an error or the tool-call limit: close the session.
        await self._session.close()

    async def _handle_tool_call(self, ev: VoiceEvent) -> bool:
        """Run one tool call through the shared registry. False means stop the session."""
        self._tool_calls += 1
        if self._tool_calls > self.ctx.settings.agent_max_steps:
            await self._session.send_tool_result(ev.call_id, {"error": "Tool call limit reached for this call"})
            self.ctx.activity.record(AGENT, "error", f"tool call limit ({self.ctx.settings.agent_max_steps}) reached; closing session",
                                     entity=self.entity, backend=self.backend_name)
            return False
        ok, result = await execute_tool(self.ctx, agent=AGENT, name=ev.name or "?", args=ev.arguments,
                                        allowed=ALLOWED_TOOLS, entity=self.entity, backend=self.backend_name)
        if ok:
            self.tool_results.append(result)
            if ev.name == "compare_recovery_options" and isinstance(result, dict) and result.get("service_id") == self.service_id:
                self.compare = result
        await self._session.send_tool_result(ev.call_id, result if isinstance(result, dict) else {"result": result})
        return True

    def _check_transcript(self) -> None:
        """After the call: plain-code checks on what the assistant actually said."""
        said = [t for role, t in self.transcripts if role == "assistant"]
        caught = []
        if not said or not re.search(r"\bAI\b", said[0]):
            caught.append("did not say it is an AI assistant at the start of the call")
        for text in said:
            for phrase in banned_phrases(text, VOICE_BANNED_PHRASES):
                caught.append(f"banned promise '{phrase}' in: \"{text[:80]}\"")
        stray = numbers_not_from_tools(" ".join(said), self.tool_results)
        if stray:
            caught.append(f"quoted numbers that did not come from a tool result: {', '.join(stray)}")
        self.violations = caught
        if caught:
            for c in caught:
                self.ctx.activity.record(AGENT, "guardrail", f"VIOLATION: {c}", entity=self.entity, backend=self.backend_name)
        else:
            self.ctx.activity.record(AGENT, "guardrail", "post-call transcript check passed", entity=self.entity,
                                     backend=self.backend_name)


async def start_voice_call(ctx: Context, service_id: str) -> VoiceCall:
    entity = {"service_id": service_id}
    backend = ctx.router.voice("SERVICE_CALL")
    missing = ctx.registry.missing(ALLOWED_TOOLS)
    if missing:
        ctx.activity.record(AGENT, "error", f"tools unavailable for this call: {', '.join(missing)}", entity=entity)
    try:
        session = await backend.open_session(instructions=load_prompt("service_call", service_id=service_id),
                                             tools=ctx.registry.specs(ALLOWED_TOOLS))
    except (BackendError, BackendKindError) as e:
        ctx.activity.record(AGENT, "error", f"could not start call: {e}", entity=entity, backend=backend.name)
        raise
    tool_names = ", ".join(s.name for s in ctx.registry.specs(ALLOWED_TOOLS))
    ctx.activity.record(AGENT, "voice_session", f"call started (tools: {tool_names})", entity=entity, backend=backend.name)
    return VoiceCall(ctx, service_id, session, backend.name)
