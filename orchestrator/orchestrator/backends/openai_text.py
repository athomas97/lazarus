"""Text backend: any OpenAI-compatible chat completions API with function calling."""

from __future__ import annotations

import openai
from openai import AsyncOpenAI

from orchestrator.backends.base import Backend, BackendError, ChatResult, ToolCall, ToolSpec, parse_arguments, require_tools
from orchestrator.config import BackendConfig

_SPECIAL_CHOICES = ("auto", "required", "none")


class OpenAICompatibleTextBackend(Backend):
    kind = "text"

    def __init__(self, cfg: BackendConfig):
        self.name = cfg.name
        self.model = cfg.model
        # One client per backend, built only from this backend's own block.
        self._client = AsyncOpenAI(
            api_key=cfg.api_key.get_secret_value() if cfg.api_key else None,
            base_url=cfg.base_url,
            timeout=cfg.timeout_s,
            max_retries=cfg.max_retries,
        )

    async def chat(self, messages: list[dict], *, tools: list[ToolSpec], tool_choice: str = "auto") -> ChatResult:
        require_tools(self.name, tools)
        choice = (
            tool_choice
            if tool_choice in _SPECIAL_CHOICES
            else {"type": "function", "function": {"name": tool_choice}}
        )
        try:
            resp = await self._client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=[
                    {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                    for t in tools
                ],
                tool_choice=choice,
            )
        except openai.OpenAIError as e:
            # Never propagate the provider's message: some echo (partial) keys or URLs.
            status = getattr(e, "status_code", None)
            raise BackendError(
                f"Backend '{self.name}' request failed: {type(e).__name__}{f' (HTTP {status})' if status else ''}"
            ) from None

        if not resp.choices:
            raise BackendError(f"Backend '{self.name}' returned no choices")
        msg = resp.choices[0].message
        calls = [
            ToolCall(
                id=tc.id,
                name=tc.function.name,
                arguments=parse_arguments(tc.function.arguments),
                raw_arguments=tc.function.arguments or "",
                extra_content=(tc.model_extra or {}).get("extra_content"),
            )
            for tc in (msg.tool_calls or [])
            if getattr(tc, "type", "function") == "function"
        ]
        return ChatResult(content=msg.content, tool_calls=calls, backend=self.name)

    async def aclose(self) -> None:
        await self._client.close()
