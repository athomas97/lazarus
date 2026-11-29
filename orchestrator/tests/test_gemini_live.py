"""Gemini Live voice backend: audio resampling, event mapping and config rules (offline, fake SDK session)."""

from array import array

import pytest
from google.genai import types

from orchestrator.backends.base import BackendKindError, ToolSpec
from orchestrator.backends.gemini_live import Downsampler24to16, GeminiLiveSession
from orchestrator.backends.router import BackendRouter
from orchestrator.config import ConfigError, load_settings
from tests.conftest import KEYS, base_env


def pcm(*samples: int) -> bytes:
    return array("h", samples).tobytes()


def samples(data: bytes) -> list[int]:
    a = array("h")
    a.frombytes(data)
    return list(a)


def test_downsampler_two_samples_per_three():
    out = Downsampler24to16().process(pcm(0, 100, 200, 300, 400, 500))
    assert samples(out) == [0, 150, 300, 450]


def test_downsampler_is_chunk_boundary_independent():
    data = pcm(*range(0, 600, 7))
    whole = Downsampler24to16().process(data)
    d = Downsampler24to16()
    pieces = b"".join(d.process(data[i:i + 10]) for i in range(0, len(data), 10))  # odd sizes, odd bytes
    assert pieces == whole


def msg(**kw):
    return types.LiveServerMessage(**kw)


def content(**kw):
    return msg(server_content=types.LiveServerContent(**kw))


def audio_turn(data=b"\x01\x02"):
    return types.Content(parts=[types.Part(inline_data=types.Blob(data=data, mime_type="audio/pcm;rate=24000"))])


class FakeSdkSession:
    """receive() yields one scripted turn per call, like the real SDK (it stops at turn_complete)."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.sent = []

    async def receive(self):
        if self.turns:
            for m in self.turns.pop(0):
                yield m

    async def send_realtime_input(self, **kw):
        self.sent.append(("input", kw))

    async def send_tool_response(self, **kw):
        self.sent.append(("tool", kw))


class FakeManager:
    async def __aexit__(self, *a):
        self.exited = True


async def collect(session, stop_after=None):
    out = []
    async for ev in session.events():
        out.append(ev)
        if len(out) >= (stop_after or 99):
            break
    return out


def make(turns):
    sdk = FakeSdkSession(turns)
    return GeminiLiveSession("voice", FakeManager(), sdk), sdk


async def test_audio_transcript_and_turn_end_with_chunks_joined():
    session, _ = make([[
        content(input_transcription=types.Transcription(text="Any news")),
        content(input_transcription=types.Transcription(text=" on S102?")),
        content(model_turn=audio_turn(b"AAA")),
        content(output_transcription=types.Transcription(text="I'm an AI")),
        content(output_transcription=types.Transcription(text=" assistant.")),
        content(turn_complete=True),
    ]])
    evs = await collect(session, 4)
    kinds = [(e.type, e.role, e.text or e.audio) for e in evs]
    assert kinds == [
        ("transcript", "user", "Any news on S102?"),
        ("audio", None, b"AAA"),
        ("transcript", "assistant", "I'm an AI assistant."),
        ("turn_end", None, None),
    ]


async def test_tool_call_turn_is_not_a_turn_end_until_the_model_speaks():
    # Some models end the turn right after a tool call and answer in a new turn.
    call = types.FunctionCall(id="c1", name="get_part", args={"part_number": "P205"})
    session, sdk = make([
        [msg(tool_call=types.LiveServerToolCall(function_calls=[call])), content(turn_complete=True)],
        [content(model_turn=audio_turn()), content(output_transcription=types.Transcription(text="Nine days.")),
         content(turn_complete=True)],
    ])
    seen = []
    async for ev in session.events():
        seen.append(ev.type)
        if ev.type == "tool_call":
            assert (ev.call_id, ev.name, ev.arguments) == ("c1", "get_part", {"part_number": "P205"})
            await session.send_tool_result("c1", {"eta_days": 9})
        if ev.type == "turn_end":
            break
    assert seen == ["tool_call", "audio", "transcript", "turn_end"]
    kind, kw = sdk.sent[0]
    fr = kw["function_responses"][0]
    assert kind == "tool" and (fr.id, fr.name, fr.response) == ("c1", "get_part", {"eta_days": 9})


async def test_interruption_is_a_barge_in_event():
    session, _ = make([[content(output_transcription=types.Transcription(text="Your part is")),
                        content(interrupted=True), content(turn_complete=True)]])
    evs = await collect(session, 3)
    assert [e.type for e in evs][:3] == ["transcript", "speech_started", "turn_end"]
    assert evs[0].text == "Your part is"


async def test_send_audio_resamples_to_16k_and_text_goes_as_realtime_input():
    session, sdk = make([])
    await session.send_audio(pcm(0, 100, 200, 300, 400, 500))
    await session.send_text("hello")
    (_, audio_kw), (_, text_kw) = sdk.sent
    blob = audio_kw["audio"]
    assert blob.mime_type == "audio/pcm;rate=16000" and samples(blob.data) == [0, 150, 300, 450]
    assert text_kw == {"text": "hello"}


async def test_unknown_tool_call_id_is_rejected():
    session, _ = make([])
    with pytest.raises(ValueError):
        await session.send_tool_result("nope", {})


def gemini_env(**over):
    return base_env(LAZARUS_BACKEND_VOICE_PROVIDER="gemini", LAZARUS_BACKEND_VOICE_BASE_URL=None,
                    LAZARUS_BACKEND_VOICE_VOICE="Kore", **over)


def test_gemini_provider_needs_no_base_url_and_builds_its_own_client():
    router = BackendRouter.from_settings(load_settings(gemini_env()))
    voice = router.backend("voice")
    assert voice.kind == "voice" and voice.model == "voice-model" and voice.voice == "Kore"
    assert voice._client._api_client.api_key == KEYS["VOICE"]
    assert KEYS["VOICE"] not in repr(voice) and KEYS["VOICE"] not in repr(router.settings)


async def test_gemini_backend_refuses_chat():
    router = BackendRouter.from_settings(load_settings(gemini_env()))
    with pytest.raises(BackendKindError):
        await router.backend("voice").chat([], tools=[ToolSpec("t", "d", {"type": "object"})])


def test_gemini_config_rules():
    with pytest.raises(ConfigError) as e:
        load_settings(gemini_env(LAZARUS_BACKEND_VOICE_API_KEY=None))
    assert "LAZARUS_BACKEND_VOICE_API_KEY is missing" in str(e.value)
    with pytest.raises(ConfigError) as e:
        load_settings(gemini_env(LAZARUS_BACKEND_VOICE_AUDIO_FORMAT="g711_ulaw"))
    assert "LAZARUS_BACKEND_VOICE_AUDIO_FORMAT must be 'pcm16' for PROVIDER gemini" in str(e.value)
    with pytest.raises(ConfigError) as e:
        load_settings(base_env(LAZARUS_BACKEND_MAIN_PROVIDER="gemini"))
    assert "LAZARUS_BACKEND_MAIN_PROVIDER 'gemini' is voice-only" in str(e.value)
