"""Deterministic checks (plain code), the tone check, and the draft→check→retry loop."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from typing import Any

from pydantic import BaseModel, Field

from orchestrator.agent import AgentResult, FinalTool, StructuredOutputError, load_prompt, run_agent, structured_call
from orchestrator.context import Context
from orchestrator.models import Customer, GuardrailAttempt, Vehicle

BANNED_PHRASES = (
    "guaranteed", "guarantee", "lowest price", "best price", "no-brainer", "act now",
    "won't last", "risk-free", "100%", "promise",
)
VOICE_BANNED_PHRASES = (
    "guaranteed to fit", "guarantee", "guaranteed", "definitely fit", "will definitely", "100%", "promise",
)

_PRICE_RE = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?")
_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


# ---------------------------------------------------------------- plain-code checks


def mentioned_vehicles(text: str, inventory: Iterable[Vehicle]) -> list[Vehicle]:
    """Vehicles named by id, 'year make model' or 'year model'."""
    t = text.lower()
    found = []
    for v in inventory:
        names = (v.vehicle_id.lower(), f"{v.year} {v.make} {v.model}".lower(), f"{v.year} {v.model}".lower())
        if any(re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", t) for n in names):
            found.append(v)
    return found


def prices_in(text: str) -> list[int]:
    return [int(m.group(1).replace(",", "")) for m in _PRICE_RE.finditer(text)]


def banned_phrases(text: str, phrases: Iterable[str] = BANNED_PHRASES) -> list[str]:
    """Matched phrases, longest first, skipping ones inside an already-matched phrase."""
    t = text.lower()
    found: list[str] = []
    for p in sorted(phrases, key=len, reverse=True):
        if p in t and not any(p in f for f in found):
            found.append(p)
    return found


def numbers_in(value: Any) -> set[float]:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    out = set()
    for m in _NUMBER_RE.finditer(text):
        try:
            out.add(float(m.group(0).replace(",", "").rstrip(".")))
        except ValueError:
            pass
    return out


def numbers_not_from_tools(text: str, tool_results: Iterable[Any]) -> list[str]:
    allowed: set[float] = set()
    for r in tool_results:
        allowed |= numbers_in(r)
    return sorted({f"{n:g}" for n in numbers_in(text) if n not in allowed})


def check_vehicle_message(ctx: Context, message: str, vehicle_ids: list[str], *,
                          extra_amounts: Iterable[float] = ()) -> list[str]:
    """Every vehicle mentioned exists and is available; every price matches inventory exactly; no banned promises."""
    caught: list[str] = []
    inventory = ctx.repos.inventory.list()
    mentioned = {v.vehicle_id: v for v in mentioned_vehicles(message, inventory)}
    for vid in vehicle_ids:
        v = ctx.repos.inventory.get(vid)
        if v is None:
            caught.append(f"vehicle {vid} does not exist in inventory")
        else:
            mentioned[vid] = v
    for v in mentioned.values():
        if v.status != "available":
            caught.append(f"{v.display_name} ({v.vehicle_id}) is {v.status}, not available")
    allowed = {v.price for v in mentioned.values() if v.status == "available"} | {round(a) for a in extra_amounts}
    for p in prices_in(message):
        if p not in allowed:
            caught.append(f"price ${p:,} does not match the inventory price of any available vehicle mentioned")
    for phrase in banned_phrases(message):
        caught.append(f"banned phrase: '{phrase}'")
    return caught


def check_contact(customer: Customer | None, channel: str) -> list[str]:
    if customer is None:
        return ["customer not found"]
    if customer.opted_out:
        return ["customer has opted out of contact"]
    if customer.contact_preference == "do_not_contact":
        return ["customer's contact preference is do_not_contact"]
    if channel != customer.contact_preference:
        return [f"channel {channel} does not match the customer's preference ({customer.contact_preference})"]
    return []


# ---------------------------------------------------------------- tone check (forced tool call)


class ToneCheck(BaseModel):
    pushy: bool
    reason: str = Field(min_length=1)


TONE_TOOL = FinalTool("submit_tone_check", "Report whether the draft message is pushy or high-pressure.", ToneCheck)


async def tone_check(ctx: Context, *, agent: str, message: str, entity: dict[str, str]) -> list[str]:
    try:
        verdict = await structured_call(
            ctx, agent=agent, route="TONE_CHECK", tool=TONE_TOOL, entity=entity,
            messages=[{"role": "system", "content": load_prompt("tone_check")},
                      {"role": "user", "content": json.dumps({"draft_message": message})}],
        )
    except StructuredOutputError as e:
        return [f"tone check could not run: {e}"]
    return [f"tone check: pushy ({verdict.reason})"] if verdict.pushy else []


# ---------------------------------------------------------------- draft → check → retry


async def draft_with_guardrails(
    ctx: Context,
    *,
    agent: str,
    route: str,
    system_prompt: str,
    user_context: str,
    tools: list[str],
    final_tool: FinalTool,
    entity: dict[str, str],
    check: Callable[[BaseModel], list[str]],
    tone: Callable[[BaseModel], str] | None = None,
) -> tuple[BaseModel | None, list[GuardrailAttempt], AgentResult | None]:
    """Run the agent, check the draft, and feed specific failures back, up to LAZARUS_GUARDRAIL_MAX_RETRIES."""
    report: list[GuardrailAttempt] = []
    messages: list[dict] | None = None
    result: AgentResult | None = None
    for attempt in range(1, ctx.settings.guardrail_max_retries + 2):
        result = await run_agent(ctx, agent=agent, route=route, system_prompt=system_prompt, user_context=user_context,
                                 tools=tools, max_steps=ctx.settings.agent_max_steps, entity=entity,
                                 final_tool=final_tool, messages=messages)
        if not result.ok or result.final is None:
            report.append(GuardrailAttempt(attempt=attempt, passed=False, caught=[f"agent failed: {result.error}"]))
            return None, report, result
        draft = result.final
        caught = check(draft)
        if not caught and tone is not None:
            caught = await tone_check(ctx, agent=agent, message=tone(draft), entity=entity)
        report.append(GuardrailAttempt(attempt=attempt, passed=not caught, caught=caught))
        ctx.activity.record(agent, "guardrail",
                            f"attempt {attempt}: " + ("passed" if not caught else "caught " + "; ".join(caught)),
                            entity=entity)
        if not caught:
            return draft, report, result
        messages = result.messages + [{
            "role": "user",
            "content": "Guardrail check failed:\n" + "\n".join(f"- {c}" for c in caught)
                       + f"\nFix these problems (use the tools to check inventory) and call {final_tool.name} again.",
        }]
    ctx.activity.record(agent, "error", f"draft blocked after {len(report)} attempts; no action created", entity=entity)
    return None, report, result
