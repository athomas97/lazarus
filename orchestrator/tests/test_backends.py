import pytest

from orchestrator.backends.base import BackendKindError
from orchestrator.backends.fake import FakeTextBackend, FakeVoiceBackend, say
from orchestrator.backends.router import PROBE_TOOL, BackendRouter, probe_backend
from orchestrator.config import RouteConfig, load_settings
from tests.conftest import base_env

TOOLS = [PROBE_TOOL]


async def test_chat_on_voice_backend_raises():
    with pytest.raises(BackendKindError):
        await FakeVoiceBackend("v").chat([], tools=TOOLS)


async def test_open_session_on_text_backend_raises():
    with pytest.raises(BackendKindError):
        await FakeTextBackend("t").open_session(instructions="x", tools=TOOLS)


async def test_real_backend_classes_enforce_kind_too():
    env = base_env(LAZARUS_BACKEND_MAIN_PROVIDER="openai", LAZARUS_BACKEND_VOICE_PROVIDER="openai")
    router = BackendRouter.from_settings(load_settings(env))
    with pytest.raises(BackendKindError):
        await router.backend("main").open_session(instructions="x", tools=TOOLS)
    with pytest.raises(BackendKindError):
        await router.backend("voice").chat([], tools=TOOLS)


def test_router_kind_checks(env):
    router = BackendRouter.from_settings(load_settings(env))
    with pytest.raises(BackendKindError):
        router.text("SERVICE_CALL")
    with pytest.raises(BackendKindError):
        router.voice("LEAD_DRAFT")
    assert router.text("LEAD_DRAFT").name == "main"
    assert router.voice("SERVICE_CALL").name == "voice"


def test_router_kind_check_survives_bypassed_validation(env):
    settings = load_settings(env)
    settings.routes["LEAD_DRAFT"] = RouteConfig(route="LEAD_DRAFT", backend="voice")  # skip validation
    router = BackendRouter.from_settings(settings)
    with pytest.raises(BackendKindError):
        router.text("LEAD_DRAFT")


async def test_text_requests_always_send_tools():
    with pytest.raises(ValueError):
        await FakeTextBackend("t").chat([{"role": "user", "content": "hi"}], tools=[])


async def test_probe_reports_backend_without_tool_calls_as_unusable():
    ok, detail = await probe_backend(FakeTextBackend("t", supports_tools=False))
    assert not ok and "did not return a tool call" in detail
    ok, _ = await probe_backend(FakeTextBackend("t"))
    assert ok
    ok, _ = await probe_backend(FakeVoiceBackend("v"))
    assert ok
    ok, _ = await probe_backend(FakeVoiceBackend("v", supports_tools=False))
    assert not ok


async def test_fallback_only_when_configured():
    events = []
    hook = lambda *a: events.append(a)  # noqa: E731

    router = BackendRouter.from_settings(load_settings(base_env()), on_fallback=hook)
    router.backend("fast").fail = True
    with pytest.raises(Exception):
        await router.text("REPLY_TAG").chat([{"role": "user", "content": "x"}], tools=TOOLS)
    assert events == [] and router.backend("main").calls == []

    router = BackendRouter.from_settings(load_settings(base_env(LAZARUS_ROUTE_REPLY_TAG_FALLBACK="main")), on_fallback=hook)
    router.backend("fast").fail = True
    router.backend("main").script = [say("served by fallback")]
    result = await router.text("REPLY_TAG").chat([{"role": "user", "content": "x"}], tools=TOOLS)
    assert result.backend == "main" and result.content == "served by fallback"
    assert events and events[0][:3] == ("REPLY_TAG", "fast", "main")
