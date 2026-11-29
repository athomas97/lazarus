import pytest

from orchestrator.backends.router import BackendRouter
from orchestrator.config import ConfigError, fake_env, load_settings
from tests.conftest import KEYS, base_env


def problems_for(env) -> str:
    with pytest.raises(ConfigError) as exc:
        load_settings(env)
    return str(exc.value)


def assert_no_values(message: str, env: dict) -> None:
    for var, value in env.items():
        if "API_KEY" in var or "BASE_URL" in var:
            assert value not in message, f"value of {var} leaked into the error"


def test_valid_env_loads(env):
    s = load_settings(env)
    assert set(s.backends) == {"main", "fast", "voice"}
    assert s.routes["SERVICE_CALL"].backend == "voice"
    assert s.backends["main"].api_key.get_secret_value() == KEYS["MAIN"]


def test_missing_key_names_the_variable():
    env = base_env(LAZARUS_BACKEND_MAIN_PROVIDER="openai", LAZARUS_BACKEND_MAIN_API_KEY=None)
    msg = problems_for(env)
    assert "LAZARUS_BACKEND_MAIN_API_KEY is missing" in msg
    assert_no_values(msg, env)


def test_bad_kind():
    env = base_env(LAZARUS_BACKEND_FAST_KIND="chat-only")
    msg = problems_for(env)
    assert "LAZARUS_BACKEND_FAST_KIND must be 'text' or 'voice'" in msg
    assert "chat-only" not in msg
    assert_no_values(msg, env)


def test_route_to_unknown_backend():
    env = base_env(LAZARUS_ROUTE_TONE_CHECK="mystery")
    msg = problems_for(env)
    assert "LAZARUS_ROUTE_TONE_CHECK points to a backend that is not listed" in msg
    assert "mystery" not in msg


def test_voice_route_on_text_backend():
    msg = problems_for(base_env(LAZARUS_ROUTE_SERVICE_CALL="main"))
    assert "LAZARUS_ROUTE_SERVICE_CALL needs a voice backend" in msg


def test_text_route_on_voice_backend():
    msg = problems_for(base_env(LAZARUS_ROUTE_LEAD_DRAFT="voice"))
    assert "LAZARUS_ROUTE_LEAD_DRAFT needs a text backend" in msg


def test_fallback_must_be_same_kind():
    msg = problems_for(base_env(LAZARUS_ROUTE_REPLY_TAG_FALLBACK="voice"))
    assert "LAZARUS_ROUTE_REPLY_TAG_FALLBACK needs a text backend" in msg


def test_many_problems_reported_at_once():
    env = base_env(LAZARUS_BACKEND_MAIN_PROVIDER="openai", LAZARUS_BACKEND_MAIN_BASE_URL=None,
                   LAZARUS_AGENT_MAX_STEPS=None, LAZARUS_ROUTE_BOGUS="main", PARTS_MCP_URL=None)
    msg = problems_for(env)
    for var in ("LAZARUS_BACKEND_MAIN_BASE_URL", "LAZARUS_AGENT_MAX_STEPS", "LAZARUS_ROUTE_BOGUS", "PARTS_MCP_URL"):
        assert var in msg
    assert_no_values(msg, env)


def test_repr_never_shows_keys(env):
    s = load_settings(env)
    text = repr(s) + str(s) + "".join(repr(b) for b in s.backends.values()) + str(s.model_dump())
    for key in KEYS.values():
        assert key not in text


def test_each_client_gets_only_its_own_key():
    env = base_env(LAZARUS_BACKEND_MAIN_PROVIDER="openai", LAZARUS_BACKEND_FAST_PROVIDER="openai",
                   LAZARUS_BACKEND_VOICE_PROVIDER="openai")
    router = BackendRouter.from_settings(load_settings(env))
    for name in ("main", "fast", "voice"):
        client = router.backend(name)._client
        assert client.api_key == KEYS[name.upper()]
        assert str(client.base_url).startswith(f"https://{name}.example.invalid")
        assert repr(router.backend(name)).find(KEYS[name.upper()]) == -1
    assert router.backend("voice")._client.websocket_base_url == "wss://voice.example.invalid/v1"


def test_fake_env_needs_no_keys():
    s = load_settings(fake_env({}))
    assert all(b.provider == "fake" and b.api_key is None for b in s.backends.values())
    assert s.parts_mcp_command


def test_demo_live_calls_keep_demo_models_and_enable_twilio():
    env = {
        "LAZARUS_TELEPHONY": "twilio",
        "TWILIO_ACCOUNT_SID": "test-account",
        "TWILIO_AUTH_TOKEN": "test-token",
        "TWILIO_FROM_NUMBER": "+16045550100",
        "LAZARUS_PUBLIC_BASE_URL": "https://example.com",
        "LAZARUS_BACKEND_VOICE_PROVIDER": "gemini",
        "LAZARUS_BACKEND_VOICE_MODEL": "test-voice",
        "LAZARUS_BACKEND_VOICE_API_KEY": "test-key",
        "LAZARUS_BACKEND_VOICE_VOICE": "Kore",
    }
    assert load_settings(fake_env(env)).telephony == "simulated"
    settings = load_settings(fake_env(env, live_calls=True))
    assert settings.telephony == "twilio"
    assert settings.backends["main"].provider == "fake"
    assert settings.backends["voice"].provider == "fake"
