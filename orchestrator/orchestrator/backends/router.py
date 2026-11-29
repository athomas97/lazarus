"""Routes jobs to backends, enforces kinds, applies configured same-kind fallbacks, and probes tool calling."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from orchestrator.backends.base import (
    Backend,
    BackendError,
    BackendKindError,
    ChatResult,
    ToolSpec,
    VoiceSession,
)
from orchestrator.config import BackendConfig, Settings

FallbackHook = Callable[[str, str, str, str], None]  # (route, from_backend, to_backend, reason)


def build_backend(cfg: BackendConfig) -> Backend:
    if cfg.provider == "fake":
        from orchestrator.backends.fake import FakeTextBackend, FakeVoiceBackend

        return FakeTextBackend(cfg.name) if cfg.kind == "text" else FakeVoiceBackend(cfg.name)
    if cfg.kind == "text":
        from orchestrator.backends.openai_text import OpenAICompatibleTextBackend

        return OpenAICompatibleTextBackend(cfg)
    if cfg.provider == "gemini":
        from orchestrator.backends.gemini_live import GeminiLiveVoiceBackend

        return GeminiLiveVoiceBackend(cfg)
    from orchestrator.backends.realtime_voice import RealtimeVoiceBackend

    return RealtimeVoiceBackend(cfg)


class _FallbackText(Backend):
    kind = "text"

    def __init__(self, route: str, primary: Backend, fallback: Backend, hook: FallbackHook | None):
        self.name, self.route, self.primary, self.fallback, self.hook = primary.name, route, primary, fallback, hook

    async def chat(self, messages, *, tools, tool_choice="auto") -> ChatResult:
        try:
            return await self.primary.chat(messages, tools=tools, tool_choice=tool_choice)
        except BackendError as e:
            if self.hook:
                self.hook(self.route, self.primary.name, self.fallback.name, str(e))
            return await self.fallback.chat(messages, tools=tools, tool_choice=tool_choice)


class _FallbackVoice(Backend):
    kind = "voice"

    def __init__(self, route: str, primary: Backend, fallback: Backend, hook: FallbackHook | None):
        self.name, self.route, self.primary, self.fallback, self.hook = primary.name, route, primary, fallback, hook

    async def open_session(self, *, instructions, tools) -> VoiceSession:
        try:
            return await self.primary.open_session(instructions=instructions, tools=tools)
        except BackendError as e:
            if self.hook:
                self.hook(self.route, self.primary.name, self.fallback.name, str(e))
            return await self.fallback.open_session(instructions=instructions, tools=tools)


class BackendRouter:
    def __init__(self, settings: Settings, backends: dict[str, Backend], on_fallback: FallbackHook | None = None):
        self.settings = settings
        self.backends = backends
        self.on_fallback = on_fallback

    @classmethod
    def from_settings(cls, settings: Settings, on_fallback: FallbackHook | None = None) -> BackendRouter:
        return cls(settings, {name: build_backend(cfg) for name, cfg in settings.backends.items()}, on_fallback)

    def backend(self, name: str) -> Backend:
        return self.backends[name]

    def _resolve(self, route: str, need: str) -> tuple[Backend, Backend | None]:
        route = route.upper()
        rc = self.settings.routes.get(route)
        if rc is None:
            raise KeyError(f"Unknown route '{route}'")
        primary = self.backends[rc.backend]
        if primary.kind != need:
            raise BackendKindError(f"Route {route} needs a {need} backend, but backend '{primary.name}' is {primary.kind}")
        fallback = self.backends[rc.fallback] if rc.fallback else None
        if fallback is not None and fallback.kind != need:
            raise BackendKindError(f"Fallback for route {route} must be a {need} backend, but '{fallback.name}' is {fallback.kind}")
        return primary, fallback

    def text(self, route: str) -> Backend:
        primary, fallback = self._resolve(route, "text")
        return _FallbackText(route.upper(), primary, fallback, self.on_fallback) if fallback else primary

    def voice(self, route: str) -> Backend:
        primary, fallback = self._resolve(route, "voice")
        return _FallbackVoice(route.upper(), primary, fallback, self.on_fallback) if fallback else primary

    def routes_for(self, backend_name: str) -> list[str]:
        return [r for r, c in self.settings.routes.items() if c.backend == backend_name] + [
            f"{r} (fallback)" for r, c in self.settings.routes.items() if c.fallback == backend_name
        ]

    async def aclose(self) -> None:
        for b in self.backends.values():
            await b.aclose()


# ---------------------------------------------------------------- tool-calling probe

PROBE_TOOL = ToolSpec(
    name="lazarus_probe",
    description="Connectivity check. Call this tool with ok=true.",
    parameters={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
)


async def probe_backend(backend: Backend, timeout_s: float = 30) -> tuple[bool, str]:
    """Send one tiny request with a single test tool; usable only if a tool call comes back."""
    try:
        if backend.kind == "text":
            result = await asyncio.wait_for(
                backend.chat(
                    [{"role": "user", "content": "Connectivity check: call the lazarus_probe tool with ok=true."}],
                    tools=[PROBE_TOOL],
                    tool_choice=PROBE_TOOL.name,
                ),
                timeout_s,
            )
            ok = any(tc.name == PROBE_TOOL.name for tc in result.tool_calls)
            return ok, "returned a tool call" if ok else "did not return a tool call"
        return await asyncio.wait_for(_probe_voice(backend), timeout_s)
    except asyncio.TimeoutError:
        return False, "timed out"
    except (BackendError, BackendKindError) as e:
        return False, str(e)
    except Exception as e:  # report, never crash check-config
        return False, f"{type(e).__name__}"


async def _probe_voice(backend: Backend) -> tuple[bool, str]:
    session = await backend.open_session(
        instructions="Connectivity check. When asked, call the lazarus_probe tool with ok=true.", tools=[PROBE_TOOL]
    )
    try:
        await session.send_text("Connectivity check: call the lazarus_probe tool with ok=true.")
        async for ev in session.events():
            if ev.type == "tool_call":
                if ev.name == PROBE_TOOL.name and ev.call_id:
                    await session.send_tool_result(ev.call_id, {"ok": True})
                    return True, "returned a tool call"
            elif ev.type == "turn_end":
                return False, "finished its turn without a tool call"
            elif ev.type == "error":
                return False, ev.message or "error"
        return False, "session ended without a tool call"
    finally:
        await session.close()
