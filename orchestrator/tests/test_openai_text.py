"""The real OpenAI-compatible text backend, against a mocked HTTP transport (no network, no real key)."""

import json

import httpx2
import pytest
from openai import AsyncOpenAI

from orchestrator.backends.base import BackendError, ToolSpec
from orchestrator.backends.router import BackendRouter
from orchestrator.config import load_settings
from tests.conftest import KEYS, base_env

TOOL = ToolSpec("get_vehicle", "Get a vehicle.", {"type": "object", "properties": {"vehicle_id": {"type": "string"}}})


def backend_with(handler):
    router = BackendRouter.from_settings(load_settings(base_env(LAZARUS_BACKEND_MAIN_PROVIDER="openai")))
    backend = router.backend("main")
    backend._client = AsyncOpenAI(api_key=KEYS["MAIN"], base_url="https://main.example.invalid/v1", max_retries=0,
                                  http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))
    return backend


def completion(message: dict) -> dict:
    return {"id": "c1", "object": "chat.completion", "created": 0, "model": "main-model",
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {"role": "assistant", **message}}]}


async def test_request_shape_and_tool_call_parsing():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, json=completion({"content": None, "tool_calls": [
            {"id": "call_9", "type": "function", "function": {"name": "get_vehicle", "arguments": '{"vehicle_id": "V103"}'}}]}))

    result = await backend_with(handler).chat([{"role": "user", "content": "hi"}], tools=[TOOL], tool_choice="get_vehicle")
    assert seen["auth"] == f"Bearer {KEYS['MAIN']}"
    assert seen["body"]["model"] == "main-model"
    assert seen["body"]["tools"][0]["function"]["name"] == "get_vehicle"
    assert seen["body"]["tool_choice"] == {"type": "function", "function": {"name": "get_vehicle"}}
    assert result.backend == "main"
    assert result.tool_calls[0].id == "call_9" and result.tool_calls[0].arguments == {"vehicle_id": "V103"}


async def test_provider_errors_name_the_backend_only():
    def handler(request):
        return httpx2.Response(401, json={"error": {"message": f"Incorrect API key provided: {KEYS['MAIN']}"}})

    with pytest.raises(BackendError) as exc:
        await backend_with(handler).chat([{"role": "user", "content": "hi"}], tools=[TOOL])
    assert "main" in str(exc.value) and "401" in str(exc.value)
    assert KEYS["MAIN"] not in str(exc.value)
    assert exc.value.__cause__ is None and exc.value.__suppress_context__


async def test_provider_extra_content_is_echoed_back():
    """Gemini 3 tool calls carry extra_content.google.thought_signature that must be sent back unchanged."""
    sig = {"google": {"thought_signature": "sig-abc"}}

    def handler(request):
        return httpx2.Response(200, json=completion({"content": None, "tool_calls": [
            {"id": "call_1", "type": "function", "extra_content": sig,
             "function": {"name": "get_vehicle", "arguments": "{}"}}]}))

    result = await backend_with(handler).chat([{"role": "user", "content": "hi"}], tools=[TOOL])
    assert result.tool_calls[0].extra_content == sig
    assert result.assistant_message()["tool_calls"][0]["extra_content"] == sig
