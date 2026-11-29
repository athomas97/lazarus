"""CLI: `check-config [--probe]`, `demo jake|maria|maria-call|secretary` and `call-now <employee>`.

`--fake` runs on FakeBackend (no keys); the secretary demo then uses simulated telephony (no phone)."""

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
    print_telephony(settings)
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


def print_telephony(settings) -> None:
    """Telephony mode, public URL and the Twilio trial caveats. Never prints credentials."""
    print(f"Telephony: {settings.telephony}")
    print(f"  Quiet hours {settings.quiet_hours_start}-{settings.quiet_hours_end}; slots "
          + ", ".join(f"{k} {v}" for k, v in settings.slot_times.items()))
    if settings.telephony != "twilio":
        print("  No phone calls are placed (simulated). Set LAZARUS_TELEPHONY=twilio for real calls.")
        return
    print(f"  Public URL: {settings.public_base_url}  (Twilio must reach this; run `ngrok http 8765`)")
    print(f"  From number: {settings.twilio_from_number}")
    backend = settings.backends[settings.routes["SECRETARY_CALL"].backend]
    if backend.audio_format != "g711_ulaw":
        print(f"  Note: voice backend '{backend.name}' uses {backend.audio_format}; phone audio will be converted. "
              f"Set {backend.env_prefix}AUDIO_FORMAT=g711_ulaw to avoid that.")
    print("  Twilio trial accounts can only call verified numbers and play a short trial message before connecting.")
    print("  Verify the number in DEMO_MANAGER_PHONE in the Twilio console if you are on a trial.")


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


SECRETARY_SCRIPT = [
    "What's service working on?",
    "Have Sam call Jake tomorrow at 10.",
    "Yes.",
    "Call me back at 3 to check on Maria's part.",
    "Yes.",
    "That's all, thanks. Goodbye.",
]


async def prepare_secretary_demo(orch: Orchestrator) -> None:
    """Get the system into the state the briefing talks about: Jake revived and hot, Maria's faster part waiting."""
    await orch.scan_leads()
    await orch.wait_idle()
    await orch.submit(Event(type="lead.reply_received", payload={"lead_id": "L001", "text": "Saturday?"}))
    await orch.submit(Event(type="parts_order.delayed", payload={"service_id": "S102"}))
    await orch.wait_idle()


def print_secretary_results(orch: Orchestrator, call_id: str) -> None:
    print("\n=== Tool calls ===")
    for ev in orch.activity_since(0):
        if ev.entity.get("call_id") == call_id and ev.kind in ("tool_call", "guardrail", "error"):
            print(format_activity(ev))
    print("\n=== Callbacks ===")
    for cb in orch.list_callbacks():
        print(f"  {cb.callback_id} {cb.kind} -> {cb.assigned_to} at {cb.scheduled_for.isoformat()} "
              f"({cb.status}): {cb.reason}" + (f" [customer {cb.customer_id}]" if cb.customer_id else ""))
    print("\n=== Call log ===")
    for log in orch.list_call_logs():
        print(f"  {log.call_id} {log.employee_id} outcome={log.outcome} tools={log.tools_used} callbacks={log.callbacks_created}")


async def demo_secretary(env: Mapping[str, str], *, interactive: bool) -> int:
    from orchestrator.telephony.simulated import SimulatedTelephony

    tel = SimulatedTelephony(ask=input if interactive else None, script=None if interactive else SECRETARY_SCRIPT,
                             echo=print)
    orch = await Orchestrator.from_env(env, telephony=tel)
    try:
        await prepare_secretary_demo(orch)
        print("\n=== Call to Priya (simulated: no phone rings) ===")
        call_id = await orch.trigger_call_now("priya", wait=True)
        print_secretary_results(orch, call_id)
    finally:
        await orch.shutdown()
    return 0


async def call_now(env: Mapping[str, str], employee_id: str) -> int:
    """Place a briefing call now. With LAZARUS_TELEPHONY=twilio the phone rings."""
    orch = await Orchestrator.from_env(env)
    try:
        print(f"Calling {employee_id} ({orch.telephony.name})...")
        call_id = await orch.trigger_call_now(employee_id, wait=True)
        log = next(l for l in orch.list_call_logs() if l.call_id == call_id)
        print(f"Call {call_id}: {log.outcome}")
        for role, text in log.transcript:
            print(f"{role:>9}: {text}")
        print_secretary_results(orch, call_id)
        return 0 if log.outcome in ("completed", "simulated") else 1
    except (PermissionError, KeyError) as e:
        print(e)
        return 1
    finally:
        await orch.shutdown()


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
    dm.add_argument("scenario", choices=["jake", "maria", "maria-call", "secretary"])
    dm.add_argument("--interactive", action="store_true", help="secretary: simulated phone, you type the employee's lines")
    cn = sub.add_parser("call-now", help="place a briefing call to an employee now (real phone with LAZARUS_TELEPHONY=twilio)")
    cn.add_argument("employee", help="employee id, like priya")
    dm.add_argument("--fake", action="store_true", help="use FakeBackend for every backend (no keys, no network)")
    args = parser.parse_args(argv)

    env = load_env()
    if args.fake:
        env = fake_env(env)
    try:
        if args.command == "check-config":
            return asyncio.run(check_config(env, probe=args.probe))
        if args.command == "call-now":
            return asyncio.run(call_now(env, args.employee))
        if args.scenario == "secretary":
            return asyncio.run(demo_secretary(env, interactive=args.interactive))
        return asyncio.run(demo(args.scenario, env))
    except ConfigError as e:
        print(e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
