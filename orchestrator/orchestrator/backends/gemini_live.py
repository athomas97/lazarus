"""Voice backend: Google Gemini Live API through the native `google-genai` SDK, with function calling.

Gemini Live is not OpenAI-Realtime compatible, so this maps its protocol onto the same VoiceSession interface:
  connect(model, LiveConnectConfig{AUDIO out, system_instruction, tools, voice, input/output transcription})
  send_realtime_input(audio=pcm16 16 kHz)   <- send_audio (the interface speaks pcm16 24 kHz; resampled here)
  send_realtime_input(text=...)             <- send_text
  server_content.model_turn inline_data     -> VoiceEvent(audio)     (pcm16 24 kHz, the interface format)
  server_content.output_transcription       -> VoiceEvent(transcript, assistant)   (chunks joined per turn)
  server_content.input_transcription        -> VoiceEvent(transcript, user)
  server_content.interrupted                -> VoiceEvent(speech_started)          (barge-in)
  tool_call.function_calls                  -> VoiceEvent(tool_call)
  send_tool_response(FunctionResponse)      <- send_tool_result
  server_content.turn_complete              -> VoiceEvent(turn_end), unless tool calls are still unanswered

`receive()` yields one turn and then stops, so the session loops over it. Some models end the turn right after a
tool call and answer in a new turn once the result arrives; others answer within the same turn.
Uses api_version v1alpha, which is what this API key accepts for Live (v1beta returns 404).
"""

from __future__ import annotations

import asyncio
from array import array
from collections.abc import AsyncIterator
from typing import Any

from google import genai
from google.genai import types

from orchestrator.backends.base import Backend, BackendError, ToolSpec, VoiceEvent, require_tools
from orchestrator.config import BackendConfig

API_VERSION = "v1alpha"
INPUT_RATE = 16000  # what Gemini Live expects
DEFAULT_VOICE = "Kore"


class Downsampler24to16:
    """pcm16 24 kHz -> 16 kHz (2 output samples per 3 input), stateful so chunk edges never click or drop samples."""

    def __init__(self) -> None:
        self._rest = array("h")

    def process(self, data: bytes) -> bytes:
        samples = array("h")
        samples.frombytes(data[: len(data) - len(data) % 2])  # little-endian pcm16 (x86/ARM)
        samples = self._rest + samples
        usable = len(samples) - len(samples) % 3
        out = array("h")
        for i in range(0, usable, 3):
            a, b, c = samples[i], samples[i + 1], samples[i + 2]
            out.append(a)
            out.append((b + c) // 2)  # the 16 kHz sample that falls between b and c
        self._rest = samples[usable:]
        return out.tobytes()


def _declaration(t: ToolSpec) -> types.FunctionDeclaration:
    return types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.parameters)


class GeminiLiveVoiceBackend(Backend):
    kind = "voice"

    def __init__(self, cfg: BackendConfig):
        self.name = cfg.name
        self.model = cfg.model
        self.voice = cfg.voice or DEFAULT_VOICE
        # One client per backend, built only from this backend's own key.
        self._client = genai.Client(
            api_key=cfg.api_key.get_secret_value() if cfg.api_key else None,
            http_options=types.HttpOptions(api_version=API_VERSION, timeout=int(cfg.timeout_s * 1000)),
        )

    async def open_session(self, *, instructions: str, tools: list[ToolSpec]) -> GeminiLiveSession:
        require_tools(self.name, tools)
        config = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            system_instruction=instructions,
            tools=[types.Tool(function_declarations=[_declaration(t) for t in tools])],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.voice))
            ),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
        )
        manager = self._client.aio.live.connect(model=self.model, config=config)
        try:
            session = await manager.__aenter__()
        except Exception as e:  # never propagate provider text: it can include request details
            raise BackendError(f"Backend '{self.name}' could not open a voice session: {type(e).__name__}") from None
        return GeminiLiveSession(self.name, manager, session)

    async def aclose(self) -> None:
        pass  # sessions own their connections


class GeminiLiveSession:
    def __init__(self, backend_name: str, manager: Any, session: Any):
        self.backend_name = backend_name
        self._manager = manager
        self._session = session
        self._resampler = Downsampler24to16()
        self._closed = False
        self._call_names: dict[str, str] = {}  # call_id -> function name, for the tool response
        self._awaiting_answer = False  # a tool call was made and the model has not spoken since
        self._assistant_text: list[str] = []
        self._user_text: list[str] = []

    # ---- caller -> model
    async def send_audio(self, chunk: bytes) -> None:
        pcm16k = self._resampler.process(chunk)
        if pcm16k:
            await self._session.send_realtime_input(audio=types.Blob(data=pcm16k, mime_type=f"audio/pcm;rate={INPUT_RATE}"))

    async def send_text(self, text: str) -> None:
        await self._session.send_realtime_input(text=text)

    async def send_tool_result(self, call_id: str, output: dict) -> None:
        name = self._call_names.pop(call_id, None)
        if name is None:
            raise ValueError(f"Unknown call_id '{call_id}'")
        await self._session.send_tool_response(
            function_responses=[types.FunctionResponse(id=call_id, name=name, response=output)]
        )

    # ---- model -> caller
    def _flush(self) -> list[VoiceEvent]:
        out = []
        if self._user_text:
            out.append(VoiceEvent("transcript", text="".join(self._user_text).strip(), role="user"))
            self._user_text = []
        if self._assistant_text:
            out.append(VoiceEvent("transcript", text="".join(self._assistant_text).strip(), role="assistant"))
            self._assistant_text = []
        return [e for e in out if e.text]

    async def events(self) -> AsyncIterator[VoiceEvent]:
        try:
            empty = 0
            while not self._closed:
                got_any = False
                async for msg in self._session.receive():
                    got_any = True
                    for ev in self._translate(msg):
                        yield ev
                # receive() blocks while the connection is idle, so returning with nothing means it has gone away.
                empty = 0 if got_any else empty + 1
                if empty >= 3 and not self._closed:
                    yield VoiceEvent("error", message=f"Backend '{self.backend_name}' connection closed")
                    return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if not self._closed:
                yield VoiceEvent("error", message=f"Backend '{self.backend_name}' connection error: {type(e).__name__}")

    def _translate(self, msg: Any) -> list[VoiceEvent]:
        events: list[VoiceEvent] = []
        sc = msg.server_content
        if sc is not None:
            if sc.input_transcription and sc.input_transcription.text:
                self._user_text.append(sc.input_transcription.text)
            if sc.interrupted:
                events += self._flush()
                events.append(VoiceEvent("speech_started"))  # the caller talked over the model: barge-in
            if sc.model_turn:
                for part in sc.model_turn.parts or []:
                    if part.inline_data and part.inline_data.data:
                        events += self._flush_user()  # the user's words precede the reply
                        self._awaiting_answer = False
                        events.append(VoiceEvent("audio", audio=part.inline_data.data))
            if sc.output_transcription and sc.output_transcription.text:
                events += self._flush_user()
                self._awaiting_answer = False
                self._assistant_text.append(sc.output_transcription.text)
            if sc.turn_complete:
                events += self._flush()
                # A turn that made a tool call but said nothing yet is not finished: the model answers in a new
                # turn once the result arrives. (Checking for unanswered calls instead would race with our reply.)
                if not self._awaiting_answer:
                    events.append(VoiceEvent("turn_end"))
        if msg.tool_call and msg.tool_call.function_calls:
            events += self._flush()
            for fc in msg.tool_call.function_calls:
                call_id = fc.id or f"{fc.name}-{len(self._call_names)}"
                self._call_names[call_id] = fc.name
                self._awaiting_answer = True
                events.append(VoiceEvent("tool_call", call_id=call_id, name=fc.name,
                                         arguments=dict(fc.args) if fc.args else {}))
        return events

    def _flush_user(self) -> list[VoiceEvent]:
        if not self._user_text:
            return []
        text = "".join(self._user_text).strip()
        self._user_text = []
        return [VoiceEvent("transcript", text=text, role="user")] if text else []

    async def close(self) -> None:
        self._closed = True
        try:
            await self._manager.__aexit__(None, None, None)
        except Exception:
            pass
