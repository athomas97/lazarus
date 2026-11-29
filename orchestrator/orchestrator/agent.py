"""The reusable agent loop, tool execution, and structured output via forced tool calls."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from orchestrator.backends.base import BackendError, BackendKindError, ChatResult, ToolSpec
from orchestrator.context import Context
from orchestrator.tools.registry import ToolRegistry

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

M = TypeVar("M", bound=BaseModel)


def load_prompt(name: str, **values: Any) -> str:
    """Prompts live in prompts/<name>.md; `{{key}}` placeholders are filled from `values`."""
    text = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


# ---------------------------------------------------------------- summaries for the activity panel


def _short(value: Any, limit: int = 60) -> str:
    s = value if isinstance(value, str) else json.dumps(value, default=str)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def summarize_args(args: dict | None) -> str:
    if args is None:
        return "<invalid JSON>"
    return _short(", ".join(f"{k}={v!r}" for k, v in args.items()), 80)


def summarize_result(name: str, ok: bool, result: Any) -> str:
    if not ok:
        return f"error: {_short(result.get('error', result) if isinstance(result, dict) else result, 90)}"
    if isinstance(result, list):
        return f"{len(result)} available" if name == "search_inventory" else f"{len(result)} results"
    if isinstance(result, dict):
        if "best_option_id" in result:
            return f"best_option_id={result['best_option_id']}, {len(result.get('options', []))} ranked options"
        if "status" in result and any(k.endswith("_id") for k in result):
            key = next(k for k in result if k.endswith("_id"))
            return f"{key}={result[key]} ({result['status']})"
        key = next((k for k in result if k.endswith("_id")), None)
        return f"{key}={result[key]}" if key else "ok"
    return _short(result)


async def execute_tool(ctx: Context, *, agent: str, name: str, args: dict | None, allowed: list[str],
                       entity: dict[str, str], backend: str | None = None,
                       registry: ToolRegistry | None = None) -> tuple[bool, Any]:
    t0 = time.perf_counter()
    ok, result = await (registry or ctx.registry).call(name, args, allowed=allowed)
    ctx.activity.record(agent, "tool_call", f"{name}({summarize_args(args)}) → {summarize_result(name, ok, result)}",
                        entity=entity, backend=backend, duration_ms=int((time.perf_counter() - t0) * 1000))
    return ok, result


# ---------------------------------------------------------------- agent loop


@dataclass
class ToolTrace:
    name: str
    arguments: dict | None
    ok: bool
    result: Any


@dataclass
class FinalTool(Generic[M]):
    """A tool the agent calls to submit its final structured answer."""

    name: str
    description: str
    model: type[M]

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.model.model_json_schema())


@dataclass
class AgentResult:
    ok: bool
    final_text: str | None = None
    final: BaseModel | None = None
    trace: list[ToolTrace] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)
    steps: int = 0
    error: str | None = None

    def last_result(self, tool: str) -> Any:
        found = [t.result for t in self.trace if t.name == tool and t.ok]
        return found[-1] if found else None


def _validation_message(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, err['loc'])) or 'arguments'}: {err['msg']}" for err in e.errors())


def _tool_message(call_id: str, content: Any) -> dict:
    return {"role": "tool", "tool_call_id": call_id, "content": json.dumps(content, default=str)}


async def run_agent(
    ctx: Context,
    *,
    agent: str,
    route: str,
    system_prompt: str,
    user_context: str,
    tools: list[str],
    max_steps: int,
    entity: dict[str, str],
    final_tool: FinalTool | None = None,
    messages: list[dict] | None = None,
) -> AgentResult:
    """AI call → tool calls → results → repeat. Stops on a final answer, or fails at max_steps.

    Pass `messages` from a previous AgentResult (plus feedback) to continue a conversation.
    """
    backend = ctx.router.text(route)
    specs = ctx.registry.specs(tools) + ([final_tool.spec()] if final_tool else [])
    messages = list(messages) if messages else [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_context},
    ]
    trace: list[ToolTrace] = []

    for step in range(1, max_steps + 1):
        t0 = time.perf_counter()
        try:
            result: ChatResult = await backend.chat(messages, tools=specs)
        except (BackendError, BackendKindError) as e:
            ctx.activity.record(agent, "error", f"step {step}: AI call failed: {e}", entity=entity, backend=backend.name)
            return AgentResult(ok=False, trace=trace, messages=messages, steps=step, error=str(e))
        ms = int((time.perf_counter() - t0) * 1000)
        called = ", ".join(tc.name for tc in result.tool_calls)
        ctx.activity.record(agent, "llm_call",
                            f"step {step}: " + (f"requested {called}" if called else "final answer"),
                            entity=entity, backend=result.backend or backend.name, duration_ms=ms)
        messages.append(result.assistant_message())

        if not result.tool_calls:
            if final_tool is None:
                return AgentResult(ok=True, final_text=result.content or "", trace=trace, messages=messages, steps=step)
            messages.append({"role": "user", "content": f"Submit your answer by calling the {final_tool.name} tool."})
            continue

        final: BaseModel | None = None
        for tc in result.tool_calls:
            if final_tool is not None and tc.name == final_tool.name:
                try:
                    final = final_tool.model.model_validate(tc.arguments if tc.arguments is not None else {})
                    messages.append(_tool_message(tc.id, {"status": "received"}))
                except ValidationError as e:
                    messages.append(_tool_message(tc.id, {"error": f"Invalid {tc.name} arguments: {_validation_message(e)}"}))
                continue
            ok, out = await execute_tool(ctx, agent=agent, name=tc.name, args=tc.arguments, allowed=tools,
                                         entity=entity, backend=result.backend or backend.name)
            trace.append(ToolTrace(tc.name, tc.arguments, ok, out))
            messages.append(_tool_message(tc.id, out))
        if final is not None:
            return AgentResult(ok=True, final=final, final_text=result.content, trace=trace, messages=messages, steps=step)

    error = f"stopped after max_steps={max_steps} without a final answer"
    ctx.activity.record(agent, "error", error, entity=entity, backend=backend.name)
    return AgentResult(ok=False, trace=trace, messages=messages, steps=max_steps, error=error)


# ---------------------------------------------------------------- structured output via forced tool call


class StructuredOutputError(Exception):
    pass


async def structured_call(ctx: Context, *, agent: str, route: str, messages: list[dict], tool: FinalTool[M],
                          entity: dict[str, str]) -> M:
    """Force one tool call, validate it with Pydantic, retry once with the validation error, then fail cleanly."""
    backend = ctx.router.text(route)
    messages = list(messages)
    error = "no tool call returned"
    for attempt in (1, 2):
        t0 = time.perf_counter()
        try:
            result = await backend.chat(messages, tools=[tool.spec()], tool_choice=tool.name)
        except (BackendError, BackendKindError) as e:
            raise StructuredOutputError(str(e)) from None
        ctx.activity.record(agent, "llm_call", f"{tool.name} attempt {attempt}", entity=entity,
                            backend=result.backend or backend.name, duration_ms=int((time.perf_counter() - t0) * 1000))
        tc = next((c for c in result.tool_calls if c.name == tool.name), None)
        if tc is None:
            error = f"no {tool.name} call returned"
            messages += [result.assistant_message(),
                         {"role": "user", "content": f"You must call the {tool.name} tool."}]
            continue
        try:
            return tool.model.model_validate(tc.arguments if tc.arguments is not None else {})
        except ValidationError as e:
            error = _validation_message(e)
            messages += [result.assistant_message(),
                         _tool_message(tc.id, {"error": f"Invalid arguments: {error}"}),
                         {"role": "user", "content": f"Your {tool.name} call failed validation: {error}. Call it again with valid arguments."}]
    raise StructuredOutputError(f"{tool.name} failed validation twice: {error}")
