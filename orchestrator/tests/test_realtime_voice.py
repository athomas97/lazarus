"""The real Realtime voice backend against a local scripted WebSocket server (loopback only, no real key)."""

import asyncio
import base64
import json

from websockets.asyncio.server import serve

from orchestrator.backends.router import BackendRouter
from orchestrator.config import load_settings
from tests.conftest import KEYS, base_env


async def fake_realtime_server(received: list, headers: dict):
    async def handler(ws):
        headers.update(dict(ws.request.headers))
        headers["path"] = ws.request.path
        stage = 0
        async for raw in ws:
            msg = json.loads(raw)
            received.append(msg)
            if msg["type"] == "response.create" and stage == 0:
                stage = 1
                await ws.send(json.dumps({"type": "response.function_call_arguments.done", "event_id": "e1",
                                          "response_id": "r1", "item_id": "i1", "output_index": 0, "call_id": "call_A",
                                          "name": "compare_recovery_options", "arguments": '{"service_id": "S102"}'}))
                await ws.send(json.dumps({"type": "response.done", "event_id": "e2", "response": {"id": "r1"}}))
            elif msg["type"] == "response.create" and stage == 1:
                stage = 2
                await ws.send(json.dumps({"type": "response.output_audio.delta", "event_id": "e3", "response_id": "r2",
                                          "item_id": "i2", "output_index": 0, "content_index": 0,
                                          "delta": base64.b64encode(b"\x00\x01PCM").decode()}))
                await ws.send(json.dumps({"type": "response.output_audio_transcript.done", "event_id": "e4",
                                          "response_id": "r2", "item_id": "i2", "output_index": 0, "content_index": 0,
                                          "transcript": "I'm an AI assistant. A technician is confirming fitment."}))
                await ws.send(json.dumps({"type": "response.done", "event_id": "e5", "response": {"id": "r2"}}))

    return await serve(handler, "127.0.0.1", 0)


async def test_realtime_session_protocol():
    received, headers = [], {}
    server = await fake_realtime_server(received, headers)
    port = server.sockets[0].getsockname()[1]
    try:
        env = base_env(LAZARUS_BACKEND_VOICE_PROVIDER="openai", LAZARUS_BACKEND_VOICE_BASE_URL=f"ws://127.0.0.1:{port}/v1",
                       LAZARUS_BACKEND_VOICE_AUDIO_FORMAT="g711_ulaw")
        backend = BackendRouter.from_settings(load_settings(env)).backend("voice")
        from orchestrator.backends.router import PROBE_TOOL

        session = await backend.open_session(instructions="Be helpful.", tools=[PROBE_TOOL])
        await session.send_text("Any news on S102?")
        events = []
        async for ev in session.events():
            events.append(ev)
            if ev.type == "tool_call":
                await session.send_tool_result(ev.call_id, {"best_option_id": "OPT-C001"})
            if ev.type == "turn_end":
                break
        await session.send_audio(b"\x10\x20")
        await asyncio.sleep(0.1)
        await session.close()
    finally:
        server.close()
        await server.wait_closed()

    assert headers["authorization"] == f"Bearer {KEYS['VOICE']}"
    assert headers["path"].startswith("/v1/realtime?model=voice-model")
    update = received[0]
    assert update["type"] == "session.update"
    s = update["session"]
    assert s["type"] == "realtime" and s["instructions"] == "Be helpful."
    assert s["tools"][0]["name"] == "lazarus_probe" and s["tools"][0]["type"] == "function"
    assert s["audio"]["input"]["format"] == {"type": "audio/pcmu"}
    assert s["audio"]["output"]["voice"] == "test-voice"

    types = [m["type"] for m in received]
    out = next(m for m in received if m["type"] == "conversation.item.create" and m["item"]["type"] == "function_call_output")
    assert out["item"]["call_id"] == "call_A" and json.loads(out["item"]["output"]) == {"best_option_id": "OPT-C001"}
    # A second response.create follows the tool output so the model continues.
    assert types.count("response.create") == 2 and types.index("response.create", types.index("conversation.item.create") + 2) > 0
    assert "input_audio_buffer.append" in types

    assert [e.type for e in events] == ["tool_call", "audio", "transcript", "turn_end"]
    assert events[0].arguments == {"service_id": "S102"} and events[1].audio == b"\x00\x01PCM"
    assert events[2].role == "assistant" and "AI assistant" in events[2].text
