"""Voice backend: OpenAI Realtime-compatible speech-to-speech over WebSocket, with function calling.

Protocol (openai SDK 3.x, GA Realtime events):
  client -> session.update {type: realtime, instructions, tools, audio.{input,output}.format, audio.output.voice}
  client -> input_audio_buffer.append {audio: base64}       (server VAD ends the turn)
  client -> conversation.item.create {message/input_text} + response.create   (text input, probes, demos)
  server -> response.output_audio.delta                      -> VoiceEvent(audio)
  server -> response.output_audio_transcript.done / response.output_text.done -> VoiceEvent(transcript, assistant)
  server -> conversation.item.input_audio_transcription.completed            -> VoiceEvent(transcript, user)
  server -> response.function_call_arguments.done            -> VoiceEvent(tool_call)
  client -> conversation.item.create {function_call_output} ... then response.create once all calls are answered
  server -> response.done (no function calls)                 -> VoiceEvent(turn_end)
  server -> input_audio_buffer.speech_started                 -> VoiceEvent(speech_started)
  server -> error                                              -> VoiceEvent(error)
"""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator
from typing import Any

import openai
from openai import AsyncOpenAI

from orchestrator.backends.base import Backend, BackendError, ToolSpec, VoiceEvent, parse_arguments, require_tools
from orchestrator.config import BackendConfig

AUDIO_FORMATS: dict[str, dict[str, Any]] = {
    "pcm16": {"type": "audio/pcm", "rate": 24000},
    "g711_ulaw": {"type": "audio/pcmu"},
}


def _http_url(ws_url: str | None) -> str | None:
    if ws_url is None:
        return None
    return "https://" + ws_url.split("://", 1)[1] if ws_url.startswith("wss://") else (
        "http://" + ws_url.split("://", 1)[1] if ws_url.startswith("ws://") else ws_url
    )


class RealtimeVoiceBackend(Backend):
    kind = "voice"

    def __init__(self, cfg: BackendConfig):
        self.name = cfg.name
        self.model = cfg.model
        self.voice = cfg.voice
        self.audio_format = AUDIO_FORMATS[cfg.audio_format]
        # base_url is set explicitly so the SDK never falls back to OPENAI_BASE_URL.
        self._client = AsyncOpenAI(
            api_key=cfg.api_key.get_secret_value() if cfg.api_key else None,
            base_url=_http_url(cfg.base_url),
            websocket_base_url=cfg.base_url,
            timeout=cfg.timeout_s,
            max_retries=cfg.max_retries,
        )

    async def open_session(self, *, instructions: str, tools: list[ToolSpec]) -> RealtimeVoiceSession:
        require_tools(self.name, tools)
        manager = self._client.realtime.connect(model=self.model)
        try:
            conn = await manager.enter()
            await conn.session.update(
                session={
                    "type": "realtime",
                    "instructions": instructions,
                    "output_modalities": ["audio"],
                    "audio": {
                        "input": {"format": self.audio_format},
                        "output": {"format": self.audio_format, "voice": self.voice},
                    },
                    "tools": [
                        {"type": "function", "name": t.name, "description": t.description, "parameters": t.parameters}
                        for t in tools
                    ],
                    "tool_choice": "auto",
                }
            )
        except (openai.OpenAIError, OSError) as e:
            raise BackendError(f"Backend '{self.name}' could not open a voice session: {type(e).__name__}") from None
        return RealtimeVoiceSession(self.name, manager, conn)

    async def aclose(self) -> None:
        await self._client.close()


class RealtimeVoiceSession:
    def __init__(self, backend_name: str, manager: Any, conn: Any):
        self.backend_name = backend_name
        self._manager = manager
        self._conn = conn
        self._pending_calls: set[str] = set()
        self._response_had_calls = False
        self._response_done = False

    async def send_audio(self, chunk: bytes) -> None:
        await self._conn.input_audio_buffer.append(audio=base64.b64encode(chunk).decode("ascii"))

    async def send_text(self, text: str) -> None:
        await self._conn.conversation.item.create(
            item={"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}
        )
        await self._conn.response.create()

    async def send_tool_result(self, call_id: str, output: dict) -> None:
        await self._conn.conversation.item.create(
            item={"type": "function_call_output", "call_id": call_id, "output": json.dumps(output, default=str)}
        )
        self._pending_calls.discard(call_id)
        await self._maybe_continue()

    async def _maybe_continue(self) -> None:
        # Ask the model to continue once the response has finished and every call has an output.
        if self._response_done and self._response_had_calls and not self._pending_calls:
            self._response_done = self._response_had_calls = False
            await self._conn.response.create()

    async def events(self) -> AsyncIterator[VoiceEvent]:
        try:
            async for ev in self._conn:
                etype = getattr(ev, "type", None)
                if etype == "response.output_audio.delta":
                    yield VoiceEvent("audio", audio=base64.b64decode(ev.delta))
                elif etype == "response.output_audio_transcript.done":
                    yield VoiceEvent("transcript", text=ev.transcript, role="assistant")
                elif etype == "response.output_text.done":
                    yield VoiceEvent("transcript", text=ev.text, role="assistant")
                elif etype == "conversation.item.input_audio_transcription.completed":
                    yield VoiceEvent("transcript", text=ev.transcript, role="user")
                elif etype == "response.function_call_arguments.done":
                    self._pending_calls.add(ev.call_id)
                    self._response_had_calls = True
                    yield VoiceEvent("tool_call", call_id=ev.call_id, name=ev.name, arguments=parse_arguments(ev.arguments))
                elif etype == "input_audio_buffer.speech_started":
                    yield VoiceEvent("speech_started")  # the caller started talking: used for barge-in
                elif etype == "response.done":
                    if self._response_had_calls:
                        self._response_done = True
                        await self._maybe_continue()
                    else:
                        yield VoiceEvent("turn_end")
                elif etype == "error":
                    err = getattr(ev, "error", None)
                    yield VoiceEvent("error", message=getattr(err, "message", None) or "realtime error")
        except (openai.OpenAIError, OSError) as e:
            yield VoiceEvent("error", message=f"Backend '{self.backend_name}' connection error: {type(e).__name__}")

    async def close(self) -> None:
        try:
            await self._manager.__aexit__(None, None, None)
        except Exception:
            pass
