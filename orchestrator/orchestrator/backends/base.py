"""Backend interfaces. Every backend is exactly one kind, and every backend supports tool calling."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


class BackendKindError(Exception):
    """A text operation was attempted on a voice backend, or the reverse."""


class BackendError(Exception):
    """A backend call failed. Messages name the backend only, never URLs or keys."""


@dataclass(frozen=True)
class ToolSpec:
    """Provider-neutral tool definition. Each backend converts it to its own wire format."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None  # None if the model sent invalid JSON
    raw_arguments: str = ""
    # Provider-specific data that must be echoed back with the tool call, e.g. Gemini 3's
    # `extra_content.google.thought_signature`, without which the next request is rejected.
    extra_content: dict[str, Any] | None = None


@dataclass
class ChatResult:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    backend: str = ""  # name of the backend that actually served the call (after any fallback)

    def assistant_message(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": tc.raw_arguments or json.dumps(tc.arguments or {}),
                    },
                    **({"extra_content": tc.extra_content} if tc.extra_content else {}),
                }
                for tc in self.tool_calls
            ]
        return msg


VoiceEventType = Literal["audio", "transcript", "tool_call", "turn_end", "speech_started", "error"]


@dataclass
class VoiceEvent:
    type: VoiceEventType
    audio: bytes | None = None
    text: str | None = None
    role: Literal["user", "assistant"] | None = None
    call_id: str | None = None
    name: str | None = None
    arguments: dict[str, Any] | None = None
    message: str | None = None


class VoiceSession(Protocol):
    async def send_audio(self, chunk: bytes) -> None: ...
    async def send_text(self, text: str) -> None: ...
    def events(self) -> AsyncIterator[VoiceEvent]: ...
    async def send_tool_result(self, call_id: str, output: dict) -> None: ...
    async def close(self) -> None: ...


class TextBackend(Protocol):
    name: str
    kind: Literal["text"]

    async def chat(self, messages: list[dict], *, tools: list[ToolSpec], tool_choice: str = "auto") -> ChatResult: ...


class VoiceBackend(Protocol):
    name: str
    kind: Literal["voice"]

    async def open_session(self, *, instructions: str, tools: list[ToolSpec]) -> VoiceSession: ...


class Backend:
    """Base class: the wrong-kind operation always raises BackendKindError, even if config validation was bypassed."""

    name: str
    kind: Literal["text", "voice"]

    async def chat(self, messages: list[dict], *, tools: list[ToolSpec], tool_choice: str = "auto") -> ChatResult:
        raise BackendKindError(f"Backend '{self.name}' is a {self.kind} backend; chat() needs a text backend")

    async def open_session(self, *, instructions: str, tools: list[ToolSpec]) -> VoiceSession:
        raise BackendKindError(f"Backend '{self.name}' is a {self.kind} backend; open_session() needs a voice backend")

    async def aclose(self) -> None:
        pass

    def __repr__(self) -> str:
        return f"<{type(self).__name__} name={self.name!r} kind={self.kind!r}>"


def require_tools(backend_name: str, tools: list[ToolSpec]) -> None:
    if not tools:
        raise ValueError(f"Backend '{backend_name}': every request must declare at least one tool")


def parse_arguments(raw: str | None) -> dict[str, Any] | None:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None
