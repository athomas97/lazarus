"""Configuration, read strictly from the environment / `.env`, validated at startup.

Error messages name variables, never their values.
"""

from __future__ import annotations

import os
import re
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr

TEXT_ROUTES = ("LEAD_DRAFT", "PARTS_AGENT", "TRADEIN_DRAFT", "TONE_CHECK", "REPLY_TAG")
VOICE_ROUTES = ("SERVICE_CALL", "SECRETARY_CALL")
ROUTE_KINDS: dict[str, str] = {**{r: "text" for r in TEXT_ROUTES}, **{r: "voice" for r in VOICE_ROUTES}}
KINDS = ("text", "voice")
PROVIDERS = ("openai", "gemini", "fake")  # gemini = Google's native Live API (voice only)
AUDIO_FORMATS = ("pcm16", "g711_ulaw")

# variable -> (Settings field, type, minimum)
LIMIT_VARS: dict[str, tuple[str, type, float]] = {
    "LAZARUS_AGENT_MAX_STEPS": ("agent_max_steps", int, 1),
    "LAZARUS_GUARDRAIL_MAX_RETRIES": ("guardrail_max_retries", int, 0),
    "LAZARUS_TRADEIN_REPAIR_THRESHOLD": ("tradein_repair_threshold", float, 0),
    "LAZARUS_TRADEIN_WAIT_DAYS": ("tradein_wait_days", int, 0),
    "LAZARUS_LEAD_WEAK_DAYS": ("lead_weak_days", int, 0),
    "LAZARUS_LEAD_FLATLINE_DAYS": ("lead_flatline_days", int, 0),
    "LAZARUS_LEAD_DEAD_DAYS": ("lead_dead_days", int, 0),
}

TELEPHONY_MODES = ("simulated", "twilio")
SLOT_DEFAULTS = {"morning": "08:00", "afternoon": "13:00", "evening": "17:30"}
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_E164_RE = re.compile(r"^\+[1-9]\d{6,14}$")

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class ConfigError(Exception):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("Invalid configuration:\n" + "\n".join(f"  - {p}" for p in problems))


class BackendConfig(BaseModel):
    name: str
    kind: Literal["text", "voice"]
    provider: Literal["openai", "gemini", "fake"]
    base_url: str | None
    api_key: SecretStr | None
    model: str
    timeout_s: float
    max_retries: int
    voice: str | None
    audio_format: Literal["pcm16", "g711_ulaw"]

    @property
    def env_prefix(self) -> str:
        return backend_prefix(self.name)

    def __repr__(self) -> str:  # name and kind only, never URL or key
        return f"BackendConfig(name={self.name!r}, kind={self.kind!r})"

    __str__ = __repr__


class RouteConfig(BaseModel):
    route: str
    backend: str
    fallback: str | None = None


class Settings(BaseModel):
    backends: dict[str, BackendConfig]
    routes: dict[str, RouteConfig]
    parts_mcp_url: str | None
    parts_mcp_command: str | None
    agent_max_steps: int
    guardrail_max_retries: int
    tradein_repair_threshold: float
    tradein_wait_days: int
    lead_weak_days: int
    lead_flatline_days: int
    lead_dead_days: int
    telephony: Literal["simulated", "twilio"] = "simulated"
    twilio_account_sid: SecretStr | None = None
    twilio_auth_token: SecretStr | None = None
    twilio_from_number: str | None = None
    public_base_url: str | None = None
    slot_times: dict[str, str] = Field(default_factory=lambda: dict(SLOT_DEFAULTS))
    quiet_hours_start: str = "20:00"
    quiet_hours_end: str = "07:30"
    call_retry_minutes: int = 10
    call_max_minutes: int = 10
    default_timezone: str = "America/Vancouver"

    def __repr__(self) -> str:
        return f"Settings(backends={list(self.backends)}, routes={ {r: c.backend for r, c in self.routes.items()} })"

    __str__ = __repr__


def backend_prefix(name: str) -> str:
    return f"LAZARUS_BACKEND_{name.upper()}_"


def load_env(path: str | Path = ".env") -> dict[str, str]:
    """`.env` values, overridden by real environment variables."""
    file_values = {k: v for k, v in dotenv_values(path).items() if v is not None} if Path(path).exists() else {}
    return {**file_values, **os.environ}


def load_settings(env: Mapping[str, str]) -> Settings:
    problems: list[str] = []

    def get(var: str) -> str | None:
        value = env.get(var)
        return value.strip() if value and value.strip() else None

    # ---- backends
    names: list[str] = []
    raw = get("LAZARUS_BACKENDS")
    if raw is None:
        problems.append("LAZARUS_BACKENDS is missing")
    else:
        names = [n.strip().lower() for n in raw.split(",") if n.strip()]
        if not names:
            problems.append("LAZARUS_BACKENDS lists no backends")
        if any(not _NAME_RE.match(n) for n in names):
            problems.append("LAZARUS_BACKENDS contains an invalid name (use letters, digits and underscores)")
            names = [n for n in names if _NAME_RE.match(n)]
        if len(set(names)) != len(names):
            problems.append("LAZARUS_BACKENDS lists a backend more than once")
            names = list(dict.fromkeys(names))

    backends: dict[str, BackendConfig] = {}
    for name in names:
        p = backend_prefix(name)
        before = len(problems)
        kind = get(p + "KIND")
        if kind is None:
            problems.append(f"{p}KIND is missing")
        elif kind not in KINDS:
            problems.append(f"{p}KIND must be 'text' or 'voice'")
        provider = (get(p + "PROVIDER") or "openai").lower()
        if provider not in PROVIDERS:
            problems.append(f"{p}PROVIDER must be 'openai', 'gemini' or 'fake'")
        if provider == "gemini" and kind == "text":
            problems.append(f"{p}PROVIDER 'gemini' is voice-only; for Gemini text use PROVIDER=openai with Google's OpenAI-compatible BASE_URL")
        model = get(p + "MODEL")
        if model is None:
            problems.append(f"{p}MODEL is missing")
        base_url, api_key = get(p + "BASE_URL"), get(p + "API_KEY")
        if provider != "fake":
            if base_url is None and provider != "gemini":  # the native SDK needs no URL
                problems.append(f"{p}BASE_URL is missing")
            if api_key is None:
                problems.append(f"{p}API_KEY is missing")
        timeout_s = _number(get(p + "TIMEOUT_S") or "30", float, 0.001, f"{p}TIMEOUT_S", problems)
        max_retries = _number(get(p + "MAX_RETRIES") or "2", int, 0, f"{p}MAX_RETRIES", problems)
        voice = get(p + "VOICE")
        if kind == "voice" and provider != "fake" and voice is None:
            problems.append(f"{p}VOICE is missing")
        audio_format = get(p + "AUDIO_FORMAT") or "pcm16"
        if audio_format not in AUDIO_FORMATS:
            problems.append(f"{p}AUDIO_FORMAT must be 'pcm16' or 'g711_ulaw'")
        elif provider == "gemini" and audio_format != "pcm16":
            problems.append(f"{p}AUDIO_FORMAT must be 'pcm16' for PROVIDER gemini (phone audio is converted for it)")
        if len(problems) == before:
            backends[name] = BackendConfig(
                name=name,
                kind=kind,
                provider=provider,
                base_url=base_url,
                api_key=SecretStr(api_key) if api_key else None,
                model=model,
                timeout_s=timeout_s,
                max_retries=max_retries,
                voice=voice,
                audio_format=audio_format,
            )

    # ---- routes
    routes: dict[str, RouteConfig] = {}

    def check_target(var: str, need: str) -> str | None:
        target = get(var)
        if target is None:
            return None
        target = target.lower()
        if target not in names:
            problems.append(f"{var} points to a backend that is not listed in LAZARUS_BACKENDS")
            return None
        b = backends.get(target)
        if b is not None and b.kind != need:
            problems.append(f"{var} needs a {need} backend, but {backend_prefix(target)}KIND is {b.kind}")
            return None
        return target

    for route, need in ROUTE_KINDS.items():
        var = f"LAZARUS_ROUTE_{route}"
        if get(var) is None and route == "SECRETARY_CALL" and get("LAZARUS_ROUTE_SERVICE_CALL"):
            # Older configs: the secretary shares the service-call voice backend until a route is set.
            env = {**env, var: get("LAZARUS_ROUTE_SERVICE_CALL")}
        if get(var) is None:
            problems.append(f"{var} is missing")
            continue
        primary = check_target(var, need)
        fallback = check_target(var + "_FALLBACK", need)
        if primary and fallback == primary:
            problems.append(f"{var}_FALLBACK must name a different backend than {var}")
            fallback = None
        if primary:
            routes[route] = RouteConfig(route=route, backend=primary, fallback=fallback)

    for key in env:
        if key.startswith("LAZARUS_ROUTE_"):
            route = key.removeprefix("LAZARUS_ROUTE_").removesuffix("_FALLBACK")
            if route not in ROUTE_KINDS:
                problems.append(f"{key} is not a known route")

    # ---- parts MCP
    mcp_url, mcp_cmd = get("PARTS_MCP_URL"), get("PARTS_MCP_COMMAND")
    if not mcp_url and not mcp_cmd:
        problems.append("PARTS_MCP_URL or PARTS_MCP_COMMAND is missing")
    elif mcp_url and mcp_cmd:
        problems.append("Set only one of PARTS_MCP_URL and PARTS_MCP_COMMAND")

    # ---- limits
    limits: dict[str, float] = {}
    for var, (field, typ, minimum) in LIMIT_VARS.items():
        raw_value = get(var)
        if raw_value is None:
            problems.append(f"{var} is missing")
        else:
            value = _number(raw_value, typ, minimum, var, problems)
            if value is not None:
                limits[field] = value
    if {"lead_weak_days", "lead_flatline_days", "lead_dead_days"} <= limits.keys() and not (
        limits["lead_weak_days"] < limits["lead_flatline_days"] < limits["lead_dead_days"]
    ):
        problems.append("LAZARUS_LEAD_WEAK_DAYS < LAZARUS_LEAD_FLATLINE_DAYS < LAZARUS_LEAD_DEAD_DAYS must hold")

    extra = _load_secretary_settings(get, problems)

    if problems:
        raise ConfigError(problems)
    return Settings(backends=backends, routes=routes, parts_mcp_url=mcp_url, parts_mcp_command=mcp_cmd, **limits, **extra)


def _load_secretary_settings(get, problems: list[str]) -> dict:
    """Telephony, call slots, quiet hours. Twilio values are only required when LAZARUS_TELEPHONY=twilio."""
    out: dict = {}
    mode = (get("LAZARUS_TELEPHONY") or "simulated").lower()
    if mode not in TELEPHONY_MODES:
        problems.append("LAZARUS_TELEPHONY must be 'simulated' or 'twilio'")
        mode = "simulated"
    out["telephony"] = mode
    sid, token, from_number = get("TWILIO_ACCOUNT_SID"), get("TWILIO_AUTH_TOKEN"), get("TWILIO_FROM_NUMBER")
    public = get("LAZARUS_PUBLIC_BASE_URL")
    if mode == "twilio":
        for var, value in (("TWILIO_ACCOUNT_SID", sid), ("TWILIO_AUTH_TOKEN", token),
                           ("TWILIO_FROM_NUMBER", from_number), ("LAZARUS_PUBLIC_BASE_URL", public)):
            if value is None:
                problems.append(f"{var} is missing (required when LAZARUS_TELEPHONY=twilio)")
        if from_number and not _E164_RE.match(from_number):
            problems.append("TWILIO_FROM_NUMBER must be in E.164 format, like +16045550100")
        if public and not public.startswith(("https://", "http://")):
            problems.append("LAZARUS_PUBLIC_BASE_URL must start with https:// (use your ngrok URL)")
    out.update(twilio_account_sid=SecretStr(sid) if sid else None, twilio_auth_token=SecretStr(token) if token else None,
               twilio_from_number=from_number, public_base_url=public.rstrip("/") if public else None)

    slots = dict(SLOT_DEFAULTS)
    for slot in SLOT_DEFAULTS:
        var = f"LAZARUS_SLOT_{slot.upper()}"
        value = get(var)
        if value is not None:
            if _HHMM_RE.match(value):
                slots[slot] = value
            else:
                problems.append(f"{var} must be a time like 08:00")
    out["slot_times"] = slots
    for var, field, default in (("LAZARUS_QUIET_HOURS_START", "quiet_hours_start", "20:00"),
                                ("LAZARUS_QUIET_HOURS_END", "quiet_hours_end", "07:30")):
        value = get(var) or default
        if _HHMM_RE.match(value):
            out[field] = value
        else:
            problems.append(f"{var} must be a time like 20:00")
    for var, field, default in (("LAZARUS_CALL_RETRY_MINUTES", "call_retry_minutes", "10"),
                                ("LAZARUS_CALL_MAX_MINUTES", "call_max_minutes", "10")):
        value = _number(get(var) or default, int, 1, var, problems)
        if value is not None:
            out[field] = value
    tz = get("LAZARUS_DEFAULT_TIMEZONE") or "America/Vancouver"
    try:
        ZoneInfo(tz)
        out["default_timezone"] = tz
    except (ZoneInfoNotFoundError, ValueError, OSError):
        problems.append("LAZARUS_DEFAULT_TIMEZONE is not a known IANA timezone (on Windows, install the tzdata package)")
    return out


def _number(raw: str, typ: type, minimum: float, var: str, problems: list[str]):
    try:
        value = typ(raw)
    except ValueError:
        problems.append(f"{var} must be a {'whole number' if typ is int else 'number'}")
        return None
    if value < minimum:
        problems.append(f"{var} must be at least {minimum:g}")
        return None
    return value


# ---------------------------------------------------------------- --fake mode

FAKE_DEFAULTS: dict[str, str] = {
    "LAZARUS_BACKENDS": "main,fast,voice",
    "LAZARUS_BACKEND_MAIN_KIND": "text",
    "LAZARUS_BACKEND_MAIN_MODEL": "fake-text",
    "LAZARUS_BACKEND_FAST_KIND": "text",
    "LAZARUS_BACKEND_FAST_MODEL": "fake-text",
    "LAZARUS_BACKEND_VOICE_KIND": "voice",
    "LAZARUS_BACKEND_VOICE_MODEL": "fake-voice",
    "LAZARUS_ROUTE_LEAD_DRAFT": "main",
    "LAZARUS_ROUTE_PARTS_AGENT": "main",
    "LAZARUS_ROUTE_TRADEIN_DRAFT": "main",
    "LAZARUS_ROUTE_TONE_CHECK": "fast",
    "LAZARUS_ROUTE_REPLY_TAG": "fast",
    "LAZARUS_ROUTE_SERVICE_CALL": "voice",
    "LAZARUS_ROUTE_SECRETARY_CALL": "voice",
    "LAZARUS_AGENT_MAX_STEPS": "6",
    "LAZARUS_GUARDRAIL_MAX_RETRIES": "2",
    "LAZARUS_TRADEIN_REPAIR_THRESHOLD": "3000",
    "LAZARUS_TRADEIN_WAIT_DAYS": "14",
    "LAZARUS_LEAD_WEAK_DAYS": "3",
    "LAZARUS_LEAD_FLATLINE_DAYS": "7",
    "LAZARUS_LEAD_DEAD_DAYS": "21",
}


def fake_env(env: Mapping[str, str], *, live_calls: bool = False) -> dict[str, str]:
    """`--fake`: fill gaps with demo defaults. Live announcements use Twilio text to speech.

    If no Parts MCP location is configured, spawn the local `parts` package over stdio.
    """
    merged = {**FAKE_DEFAULTS, **env}
    if not live_calls:
        merged["LAZARUS_TELEPHONY"] = "simulated"
    elif merged.get("LAZARUS_TELEPHONY", "").strip().lower() != "twilio":
        raise ConfigError(["Demo live calls require LAZARUS_TELEPHONY=twilio."])
    for name in merged["LAZARUS_BACKENDS"].split(","):
        if not name.strip():
            continue
        prefix = backend_prefix(name.strip())
        merged[prefix + "PROVIDER"] = "fake"
    if not merged.get("PARTS_MCP_URL") and not merged.get("PARTS_MCP_COMMAND"):
        merged["PARTS_MCP_COMMAND"] = f'"{sys.executable}" -m parts.server'
    return merged
