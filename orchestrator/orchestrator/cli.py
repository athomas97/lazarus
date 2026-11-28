"""CLI: `check-config [--probe]` and `demo jake|maria|maria-call`. `--fake` runs on FakeBackend (no keys)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Mapping

from orchestrator.backends.router import BackendRouter, probe_backend
from orchestrator.config import ConfigError, fake_env, load_env, load_settings
from orchestrator.loop import Orchestrator
from orchestrator.models import ActivityEvent, Event


async def check_config(env: Mapping[str, str], *, probe: bool = False, router: BackendRouter | None = None) -> int:
    try:
        settings = load_settings(env)
    except ConfigError as e:
        print(e)
        return 1
    router = router or BackendRouter.from_settings(settings)
    print("Backends:")
    for name, cfg in settings.backends.items():
        print(f"  {name:<10} kind={cfg.kind:<6} provider={cfg.provider:<7} routes={', '.join(router.routes_for(name)) or '-'}")
    print("Parts MCP:", "PARTS_MCP_URL" if settings.parts_mcp_url else "PARTS_MCP_COMMAND", "is set")
    print("Config OK.")
    if not probe:
        return 0
    print("Probing tool calling:")
    unusable = 0
    for name, backend in router.backends.items():
        ok, detail = await probe_backend(backend)
        unusable += not ok
        print(f"  {name:<10} {'OK' if ok else 'UNUSABLE':<9} {detail}")
    await router.aclose()
    return 1 if unusable else 0


def format_activity(ev: ActivityEvent) -> str:
    extra = ", ".join(x for x in (ev.backend and f"backend={ev.backend}", ev.duration_ms is not None and f"{ev.duration_ms}ms") if x)
    return f"[{ev.id:>3}] {ev.agent:<14} {ev.kind:<15} {ev.summary}" + (f"  ({extra})" if extra else "")


def print_results(orch: Orchestrator) -> None:
    print("\n=== Activity ===")
    for ev in orch.activity_since(0):
        print(format_activity(ev))
    print("\n=== Actions ===")
    for a in orch.list_actions():
        print(json.dumps(a.model_dump(mode="json"), indent=2))


async def demo(scenario: str, env: Mapping[str, str]) -> int:
    orch = await Orchestrator.from_env(env)
    try:
        if scenario == "jake":
            pulses = await orch.scan_leads()
            print("Lead pulses:", ", ".join(f"{k}={v}" for k, v in pulses.items()))
            await orch.wait_idle()
            await orch.submit(Event(type="lead.reply_received", payload={"lead_id": "L001", "text": "Saturday?"}))
            await orch.wait_idle()
            print("L001 tag:", orch.ctx.repos.leads.get("L001").tag)
        elif scenario == "maria":
            await orch.submit(Event(type="parts_order.delayed", payload={"service_id": "S102"}))
            await orch.wait_idle()
        elif scenario == "maria-call":
            call = await orch.start_voice_call("S102")
            audio_bytes = 0

            async def drain_audio():
                nonlocal audio_bytes
                async for chunk in call.audio_out():
                    audio_bytes += len(chunk)

            drain = asyncio.create_task(drain_audio())
            await call.send_text("Hi, this is Maria Alvarez. Is there any news on my Fiat 500X? My service number is S102.")
            await call.wait_turn(timeout=120)
            await call.end()
            await drain
            await orch.wait_idle()
            print("\n=== Call transcript ===")
            for role, text in call.transcripts:
                print(f"{role:>9}: {text}")
            print(f"(audio out: {audio_bytes} bytes)")
        print_results(orch)
    finally:
        await orch.shutdown()
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.WARNING)

    parser = argparse.ArgumentParser(prog="orchestrator.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    cc = sub.add_parser("check-config", help="validate .env and list backends and routes (never keys)")
    cc.add_argument("--probe", action="store_true", help="also verify each backend returns tool calls")
    cc.add_argument("--fake", action="store_true", help="use FakeBackend for every backend")
    dm = sub.add_parser("demo", help="run a demo scenario end to end")
    dm.add_argument("scenario", choices=["jake", "maria", "maria-call"])
    dm.add_argument("--fake", action="store_true", help="use FakeBackend for every backend (no keys, no network)")
    args = parser.parse_args(argv)

    env = load_env()
    if args.fake:
        env = fake_env(env)
    try:
        if args.command == "check-config":
            return asyncio.run(check_config(env, probe=args.probe))
        return asyncio.run(demo(args.scenario, env))
    except ConfigError as e:
        print(e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
