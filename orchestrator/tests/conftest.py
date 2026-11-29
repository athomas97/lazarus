"""Shared test setup. No real keys or network: every backend uses the fake provider unless a test says otherwise."""

import pytest

# Dummy key values. Tests assert these never appear in logs, errors or activity.
KEYS = {
    "MAIN": "sk-test-main-7f3a9c0e1d",
    "FAST": "sk-test-fast-2b8e4d6f0a",
    "VOICE": "sk-test-voice-5c1a7e9b3f",
}


def base_env(**overrides: str) -> dict[str, str]:
    env = {
        "LAZARUS_BACKENDS": "main,fast,voice",
        "LAZARUS_BACKEND_MAIN_KIND": "text",
        "LAZARUS_BACKEND_MAIN_PROVIDER": "fake",
        "LAZARUS_BACKEND_MAIN_BASE_URL": "https://main.example.invalid/v1",
        "LAZARUS_BACKEND_MAIN_API_KEY": KEYS["MAIN"],
        "LAZARUS_BACKEND_MAIN_MODEL": "main-model",
        "LAZARUS_BACKEND_FAST_KIND": "text",
        "LAZARUS_BACKEND_FAST_PROVIDER": "fake",
        "LAZARUS_BACKEND_FAST_BASE_URL": "https://fast.example.invalid/v1",
        "LAZARUS_BACKEND_FAST_API_KEY": KEYS["FAST"],
        "LAZARUS_BACKEND_FAST_MODEL": "fast-model",
        "LAZARUS_BACKEND_VOICE_KIND": "voice",
        "LAZARUS_BACKEND_VOICE_PROVIDER": "fake",
        "LAZARUS_BACKEND_VOICE_BASE_URL": "wss://voice.example.invalid/v1",
        "LAZARUS_BACKEND_VOICE_API_KEY": KEYS["VOICE"],
        "LAZARUS_BACKEND_VOICE_MODEL": "voice-model",
        "LAZARUS_BACKEND_VOICE_VOICE": "test-voice",
        "LAZARUS_BACKEND_VOICE_AUDIO_FORMAT": "pcm16",
        "LAZARUS_ROUTE_LEAD_DRAFT": "main",
        "LAZARUS_ROUTE_PARTS_AGENT": "main",
        "LAZARUS_ROUTE_TRADEIN_DRAFT": "main",
        "LAZARUS_ROUTE_TONE_CHECK": "fast",
        "LAZARUS_ROUTE_REPLY_TAG": "fast",
        "LAZARUS_ROUTE_SERVICE_CALL": "voice",
        "LAZARUS_ROUTE_SECRETARY_CALL": "voice",
        # Nothing listens here; tests that need the Parts server pass it in-memory instead.
        "PARTS_MCP_URL": "http://127.0.0.1:9/mcp",
        "LAZARUS_AGENT_MAX_STEPS": "6",
        "LAZARUS_GUARDRAIL_MAX_RETRIES": "2",
        "LAZARUS_TRADEIN_REPAIR_THRESHOLD": "3000",
        "LAZARUS_TRADEIN_WAIT_DAYS": "14",
        "LAZARUS_LEAD_WEAK_DAYS": "3",
        "LAZARUS_LEAD_FLATLINE_DAYS": "7",
        "LAZARUS_LEAD_DEAD_DAYS": "21",
    }
    env.update(overrides)
    return {k: v for k, v in env.items() if v is not None}


@pytest.fixture
def env() -> dict[str, str]:
    return base_env()


@pytest.fixture
async def orch(env):
    """Orchestrator on fake backends, connected in-memory to the real Parts MCP server (as an MCP client)."""
    from parts.server import mcp as parts_server

    from orchestrator.loop import Orchestrator

    o = await Orchestrator.from_env(env, mcp_transport=parts_server)
    yield o
    await o.shutdown()


def kinds(orch, kind: str) -> list[str]:
    return [e.summary for e in orch.activity_since(0) if e.kind == kind]
