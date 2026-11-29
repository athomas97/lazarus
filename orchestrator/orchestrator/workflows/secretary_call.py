"""Secretary call (voice): Lazarus phones an employee, briefs them, answers questions and acts on requests.

Built on VoiceCall (the same session pump, audio queue and post-call checks as the service call). What is
specific here: the per-call tool registry (write tools bound to the caller), the allowlist, the confirmation
turn counter, and the post-call transcript checks.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from orchestrator.agent import load_prompt
from orchestrator.backends.base import BackendError, BackendKindError
from orchestrator.context import Context
from orchestrator.guardrails import VOICE_BANNED_PHRASES, banned_phrases, numbers_not_from_tools
from orchestrator.models import Action, Employee
from orchestrator.timeutil import tz_of
from orchestrator.tools.registry import ToolRegistry
from orchestrator.tools.secretary import SECRETARY_TOOLS, CallState, bind_call_tools
from orchestrator.workflows.service_call import VoiceCall

AGENT = "secretary"
ROUTE = "SECRETARY_CALL"
MAX_TOOL_CALLS = 40
OPENING_NUDGE = "[The call has just connected. Greet the employee and begin.]"

# 7+ digits in a row, with the usual phone separators: a full phone number being read out.
_PHONE_RE = re.compile(r"(?:\+?\d[\s().-]?){7,}")
_CARD_RE = re.compile(r"\b(?:card|credit|payment|cvv|account number)\b", re.I)


class SecretaryCall(VoiceCall):
    def __init__(self, ctx: Context, employee: Employee, call_id: str, session, backend_name: str, state: CallState,
                 registry: ToolRegistry):
        super().__init__(ctx, "", session, backend_name, agent=AGENT, allowed_tools=SECRETARY_TOOLS, registry=registry,
                         entity={"call_id": call_id, "employee_id": employee.employee_id}, max_tool_calls=MAX_TOOL_CALLS)
        self.employee = employee
        self.call_id = call_id
        self.state = state
        self.tools_used: list[str] = []
        self.finished = asyncio.Event()  # the agent called end_call and has finished speaking (or the session died)

    # ---------------------------------------------------------- handle
    async def start_conversation(self) -> None:
        """Prompt the agent to speak first. Not a user turn, so it never counts toward a confirmation."""
        await self._session.send_text(OPENING_NUDGE)

    async def send_text(self, text: str) -> None:
        self.state.user_turns += 1
        await super().send_text(text)

    # ---------------------------------------------------------- hooks
    def _on_user_speech(self) -> None:
        self.state.user_turns += 1  # real audio: every time the caller starts speaking is a new user turn

    def _on_turn_end(self) -> None:
        if self.state.hangup:
            self.finished.set()

    def _on_tool_result(self, name: str, ok: bool, result: Any) -> None:
        self.tools_used.append(name)

    async def _pump(self) -> None:
        try:
            await super()._pump()
        finally:
            self.finished.set()  # a dead session ends the call too

    async def _after_call(self) -> list[Action]:
        return []

    def _check_transcript(self) -> None:
        """After the call: plain-code checks on what the assistant said. Findings go to the activity log."""
        said = [t for role, t in self.transcripts if role == "assistant"]
        caught = []
        if not said or "lazarus" not in said[0].lower() or not re.search(r"\bAI\b", said[0]):
            caught.append("did not introduce itself as Lazarus, the AI assistant, at the start of the call")
        for text in said:
            for phrase in banned_phrases(text, VOICE_BANNED_PHRASES):
                caught.append(f"banned promise '{phrase}' in: \"{text[:80]}\"")
            if _PHONE_RE.search(text):
                caught.append(f"read out something that looks like a phone number: \"{text[:80]}\"")
            if _CARD_RE.search(text):
                caught.append(f"mentioned payment details: \"{text[:80]}\"")
        stray = numbers_not_from_tools(" ".join(said), self.tool_results)
        if stray:
            caught.append(f"quoted numbers that did not come from a tool result: {', '.join(stray)}")
        self.violations = caught
        for c in caught:
            self.ctx.activity.record(AGENT, "guardrail", f"VIOLATION: {c}", entity=self.entity, backend=self.backend_name)
        if not caught:
            self.ctx.activity.record(AGENT, "guardrail", "post-call transcript check passed", entity=self.entity,
                                     backend=self.backend_name)


async def start_secretary_call(ctx: Context, employee: Employee, call_id: str, reason: str) -> SecretaryCall:
    entity = {"call_id": call_id, "employee_id": employee.employee_id}
    backend = ctx.router.voice(ROUTE)
    state = CallState(employee=employee, call_id=call_id)
    now = ctx.clock()
    instructions = load_prompt(
        "secretary_call", employee_name=employee.name, employee_id=employee.employee_id, department=employee.department,
        today=now.astimezone(tz_of(employee.timezone)).strftime("%A %B %d, %H:%M"), timezone=employee.timezone,
        reason=reason)
    call_registry = ctx.registry.child()  # shared read tools + write tools bound to this call
    bind_call_tools(call_registry, ctx, state)
    missing = call_registry.missing(SECRETARY_TOOLS)  # e.g. parts tools when the Parts MCP server is down
    if missing:
        ctx.activity.record(AGENT, "error", f"tools unavailable for this call: {', '.join(missing)}", entity=entity)
    try:
        session = await backend.open_session(instructions=instructions, tools=call_registry.specs(SECRETARY_TOOLS))
    except (BackendError, BackendKindError) as e:
        ctx.activity.record(AGENT, "error", f"could not start call: {e}", entity=entity, backend=backend.name)
        raise
    ctx.activity.record(AGENT, "voice_session", f"call started with {employee.first_name} ({reason})", entity=entity,
                        backend=backend.name)
    return SecretaryCall(ctx, employee, call_id, session, backend.name, state, call_registry)
