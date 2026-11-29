"""Secretary: data, tools, rules, scheduler, calls. Fake backends and SimulatedTelephony: no keys, no phone."""

import asyncio
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from orchestrator.backends.base import VoiceEvent
from orchestrator.cli import SECRETARY_SCRIPT, prepare_secretary_demo
from orchestrator.config import ConfigError, load_settings
from orchestrator.loop import Orchestrator
from orchestrator.models import CallPreference
from orchestrator.repos.memory import load_memory_repos
from orchestrator.scheduler import Scheduler
from orchestrator.secretary import SecretaryError
from orchestrator.telephony.audio import PhoneAudioConverter, linear_to_ulaw, ulaw_to_linear
from orchestrator.telephony.simulated import SimulatedTelephony
from orchestrator.telephony.twilio import TwilioError, TwilioTelephony, twiml_for
from orchestrator.timeutil import TimeParseError, is_quiet, next_allowed, parse_when, preference_due
from orchestrator.tools.secretary import SECRETARY_TOOLS, CallState, bind_call_tools
from tests.conftest import base_env, kinds

VAN = ZoneInfo("America/Vancouver")
UTC = timezone.utc
# Monday 2026-03-02, 08:00 in Vancouver (PST, UTC-8)
MON_8AM = datetime(2026, 3, 2, 16, 0, tzinfo=UTC)
MON_9AM = MON_8AM + timedelta(hours=1)  # a normal daytime "now" for tool tests


@pytest.fixture
def tel():
    return SimulatedTelephony()


@pytest.fixture
async def sec(env, tel):
    from parts.server import mcp as parts_server

    # Fixture dates are relative to load time, so load them at the fake time too.
    o = await Orchestrator.from_env(env, mcp_transport=parts_server, telephony=tel,
                                    repos=load_memory_repos(env=env, now=MON_9AM))
    o.ctx.clock = lambda: MON_9AM
    yield o
    await o.shutdown()


def tools_for(orch, who="priya", now=MON_9AM):
    orch.ctx.clock = lambda: now
    state = CallState(employee=orch.ctx.repos.employees.get(who), call_id="call-test")
    reg = orch.ctx.registry.child()
    bind_call_tools(reg, orch.ctx, state)

    async def call(tool, /, **args):
        return await reg.call(tool, args, allowed=SECRETARY_TOOLS)

    return call, state


# ---------------------------------------------------------------- time parsing and quiet hours


def test_tomorrow_at_10_resolves_in_the_employees_timezone():
    got = parse_when("tomorrow at 10", MON_9AM, VAN)
    assert got == datetime(2026, 3, 3, 10, 0, tzinfo=VAN)
    assert got.utcoffset() == timedelta(hours=-8)
    assert parse_when("Tomorrow at 10 a.m.", MON_9AM, VAN) == got
    assert parse_when("today at 3 pm", MON_9AM, VAN) == datetime(2026, 3, 2, 15, 0, tzinfo=VAN)
    assert parse_when("at 3", MON_9AM, VAN).hour == 15  # a bare 3 means business hours
    assert parse_when("friday at 9:30", MON_9AM, VAN) == datetime(2026, 3, 6, 9, 30, tzinfo=VAN)
    assert parse_when("in 2 hours", MON_9AM, VAN) == datetime(2026, 3, 2, 11, 0, tzinfo=VAN)
    with pytest.raises(TimeParseError):
        parse_when("sometime soon", MON_9AM, VAN)


async def test_past_times_are_rejected(sec):
    call, _ = tools_for(sec)
    out = await call("schedule_callback", kind="call_me_back", scheduled_for="today at 8 am", reason="x")
    assert out[0] is False and "in the past" in out[1]["error"]


def test_quiet_hours_cross_midnight_and_suggest_the_next_allowed_time():
    start, end = "20:00", "07:30"
    assert is_quiet(datetime(2026, 3, 2, 22, 0, tzinfo=VAN), VAN, start, end)
    assert is_quiet(datetime(2026, 3, 3, 7, 0, tzinfo=VAN), VAN, start, end)
    assert not is_quiet(datetime(2026, 3, 3, 7, 30, tzinfo=VAN), VAN, start, end)
    assert not is_quiet(datetime(2026, 3, 2, 19, 59, tzinfo=VAN), VAN, start, end)
    assert next_allowed(datetime(2026, 3, 2, 22, 0, tzinfo=VAN), VAN, start, end) == datetime(2026, 3, 3, 7, 30, tzinfo=VAN)
    assert next_allowed(datetime(2026, 3, 3, 5, 0, tzinfo=VAN), VAN, start, end) == datetime(2026, 3, 3, 7, 30, tzinfo=VAN)


async def test_quiet_hours_block_a_22_00_callback_and_the_agent_offers_the_next_time(sec, tel):
    call, _ = tools_for(sec)
    out = await call("schedule_callback", kind="call_me_back", scheduled_for="today at 10 pm", reason="x")
    assert out[0] is False and "quiet hours" in out[1]["error"] and "7:30 a.m." in out[1]["error"]
    # ...and on a real call the agent relays it.
    tel.script = ["Call me back today at 10 pm to check the numbers."]
    await sec.trigger_call_now("priya", wait=True)
    said = " ".join(t for r, t in sec.list_call_logs("priya")[0].transcript if r == "assistant")
    assert "quiet hours" in said and "7:30 a.m." in said
    assert sec.list_callbacks() == []


# ---------------------------------------------------------------- daylight saving


def test_dst_does_not_shift_the_call_time():
    pref = CallPreference(employee_id="priya", enabled=True, time="08:00", days=["mon", "tue", "wed", "thu", "fri"])
    grace = timedelta(minutes=15)
    # Fri Mar 6: PST (UTC-8) -> 16:00Z. Mon Mar 9: after the Mar 8 change, PDT (UTC-7) -> 15:00Z.
    assert preference_due(pref, datetime(2026, 3, 6, 16, 0, tzinfo=UTC), grace) == datetime(2026, 3, 6, 16, 0, tzinfo=UTC)
    assert preference_due(pref, datetime(2026, 3, 9, 15, 0, tzinfo=UTC), grace) == datetime(2026, 3, 9, 15, 0, tzinfo=UTC)
    assert preference_due(pref, datetime(2026, 3, 9, 16, 0, tzinfo=UTC), grace) is None  # 09:00 PDT is not 08:00
    # Fall back, in a zone that still has it (tzdata 2026 puts BC on permanent daylight time): LA, Mon Nov 2 is PST.
    la = pref.model_copy(update={"timezone": "America/Los_Angeles"})
    assert preference_due(la, datetime(2026, 11, 2, 16, 0, tzinfo=UTC), grace) is not None
    assert preference_due(la, datetime(2026, 11, 2, 15, 0, tzinfo=UTC), grace) is None


# ---------------------------------------------------------------- scheduler (fake clock, no sleeps)


async def test_scheduler_calls_priya_on_a_weekday_not_saturday_and_not_twice_after_restart(sec, tel):
    sched = sec.scheduler
    assert await sched.tick(MON_8AM - timedelta(minutes=1)) == []  # not yet
    assert await sched.tick(MON_8AM) == ["priya"]
    await sched.wait_idle()
    assert tel.attempts == 1 and len(sec.list_call_logs("priya")) == 1

    # "Restart": a brand-new scheduler over the same repos. last_called_for lives on the preference.
    assert await Scheduler(sec).tick(MON_8AM + timedelta(minutes=1)) == []
    assert await sched.tick(MON_8AM + timedelta(seconds=30)) == []
    assert tel.attempts == 1

    saturday = datetime(2026, 3, 7, 16, 0, tzinfo=UTC)  # 08:00 Saturday in Vancouver
    assert await sched.tick(saturday) == []
    # Starting the server at noon never fires the morning call.
    assert await Scheduler(sec).tick(datetime(2026, 3, 3, 20, 0, tzinfo=UTC)) == []
    assert tel.attempts == 1


async def test_scheduler_never_calls_without_consent_or_when_disabled(sec, tel):
    sam = sec.ctx.repos.preferences.get("sam")
    sec.ctx.repos.preferences.save(sam.model_copy(update={"enabled": True}))  # enabled, but no consent
    assert await sec.scheduler.tick(MON_8AM) == ["priya"]  # only Priya
    await sec.scheduler.wait_idle()
    with pytest.raises(PermissionError):
        await sec.trigger_call_now("sam")


async def test_no_answer_retries_once_then_logs_no_answer_and_stops(sec):
    tel = sec.telephony = SimulatedTelephony(no_answer=True)
    s = sec.scheduler
    await s.tick(MON_8AM)
    await s.wait_idle()
    assert [l.outcome for l in sec.list_call_logs()] == ["no_answer"]
    await s.tick(MON_8AM + timedelta(minutes=5))  # retry not due yet
    await s.wait_idle()
    assert tel.attempts == 1
    sec.ctx.clock = lambda: MON_8AM + timedelta(minutes=10)
    await s.tick(MON_8AM + timedelta(minutes=10))
    await s.wait_idle()
    assert tel.attempts == 2
    for later in (11, 20, 40):
        await s.tick(MON_8AM + timedelta(minutes=later))
        await s.wait_idle()
    assert tel.attempts == 2  # one retry, then stop
    assert [l.outcome for l in sec.list_call_logs()] == ["no_answer", "no_answer"]


async def test_due_call_me_back_callback_places_a_call_once(sec, tel):
    call, state = tools_for(sec)
    args = dict(kind="call_me_back", scheduled_for="today at 3 pm", reason="check on Maria's part")
    await call("schedule_callback", **args)
    state.user_turns += 1
    ok, out = await call("schedule_callback", **args, confirmed=True)
    assert ok, out
    cb = sec.list_callbacks("priya")[0]
    assert cb.scheduled_for == datetime(2026, 3, 2, 23, 0, tzinfo=UTC) and cb.status == "scheduled"
    assert await sec.scheduler.tick(cb.scheduled_for - timedelta(minutes=1)) == []
    assert await sec.scheduler.tick(cb.scheduled_for) == ["priya"]
    await sec.scheduler.wait_idle()
    assert await sec.scheduler.tick(cb.scheduled_for + timedelta(minutes=1)) == []
    assert tel.attempts == 1 and sec.list_callbacks("priya")[0].status == "done"


# ---------------------------------------------------------------- confirmation and permission rules


async def test_write_tools_need_a_proposal_a_yes_and_a_later_turn(sec):
    call, state = tools_for(sec)
    args = dict(kind="call_me_back", scheduled_for="tomorrow at 10", reason="x")

    ok, out = await call("schedule_callback", **args, confirmed=True)  # never proposed
    assert not ok and "propose" in out["error"].lower()

    ok, out = await call("schedule_callback", **args)  # proposal
    assert ok and out["status"] == "needs_confirmation" and "tomorrow at 10 a.m." in out["read_back"]
    assert sec.list_callbacks() == []

    ok, out = await call("schedule_callback", **args, confirmed=True)  # same turn as the proposal
    assert not ok and "answered" in out["error"]
    assert sec.list_callbacks() == []

    state.user_turns += 1  # the employee said "yes"
    ok, out = await call("schedule_callback", **{**args, "scheduled_for": "tomorrow at 11"}, confirmed=True)  # different details
    assert not ok
    ok, out = await call("schedule_callback", **args, confirmed=True)
    assert ok and out["status"] == "done"
    assert [c.created_by for c in sec.list_callbacks()] == ["agent"]
    assert sec.list_callbacks()[0].source_call_id == "call-test"

    ok, _ = await call("schedule_callback", **args, confirmed=True)  # a proposal is used once
    assert not ok


async def test_reschedule_cancel_and_preference_also_need_confirmation(sec):
    call, state = tools_for(sec)
    base = dict(kind="call_me_back", scheduled_for="tomorrow at 10", reason="x")
    await call("schedule_callback", **base)
    state.user_turns += 1
    await call("schedule_callback", **base, confirmed=True)
    cb_id = sec.list_callbacks()[0].callback_id

    ok, out = await call("reschedule_callback", callback_id=cb_id, scheduled_for="tomorrow at 2 pm", confirmed=True)
    assert not ok
    await call("reschedule_callback", callback_id=cb_id, scheduled_for="tomorrow at 2 pm")
    state.user_turns += 1
    ok, _ = await call("reschedule_callback", callback_id=cb_id, scheduled_for="tomorrow at 2 pm", confirmed=True)
    assert ok and sec.list_callbacks()[0].scheduled_for.astimezone(VAN).hour == 14

    assert (await call("cancel_callback", callback_id=cb_id, confirmed=True))[0] is False
    await call("cancel_callback", callback_id=cb_id)
    state.user_turns += 1
    assert (await call("cancel_callback", callback_id=cb_id, confirmed=True))[0] is True
    assert sec.list_callbacks()[0].status == "cancelled"

    ok, out = await call("update_call_preference", time="1 p.m.", days=["mon", "wed"], confirmed=True)
    assert not ok
    ok, out = await call("update_call_preference", time="1 p.m.", days=["mon", "wed"])
    assert ok and "13:00" in out["read_back"]
    assert sec.get_call_preference("priya").time == "08:00"  # the proposal changed nothing
    state.user_turns += 1
    ok, _ = await call("update_call_preference", time="1 p.m.", days=["mon", "wed"], confirmed=True)
    pref = sec.get_call_preference("priya")
    assert ok and (pref.time, pref.slot, pref.days) == ("13:00", "afternoon", ["mon", "wed"])
    ok, out = await call("update_call_preference", time="22:00")  # inside quiet hours
    assert not ok and "quiet hours" in out["error"]


async def test_permissions_sam_cannot_assign_to_dana_but_priya_can(sec):
    args = dict(kind="call_me_back", assigned_to="dana", scheduled_for="tomorrow at 10", reason="x")
    sam, sam_state = tools_for(sec, "sam")
    ok, out = await sam("schedule_callback", **args)
    assert not ok and "only schedule callbacks for yourself" in out["error"]
    ok, _ = await sam("schedule_callback", **{**args, "assigned_to": "sam"})
    assert ok  # for himself is fine

    priya, state = tools_for(sec, "priya")
    ok, out = await priya("schedule_callback", **args)
    assert ok and out["status"] == "needs_confirmation"
    state.user_turns += 1
    assert (await priya("schedule_callback", **args, confirmed=True))[0]
    cb = sec.list_callbacks("dana")[0]

    ok, out = await sam("cancel_callback", callback_id=cb.callback_id)  # not Sam's callback
    assert not ok and "only change your own" in out["error"]
    # Everyone can see every team's status.
    ok, out = await sam("get_team_status")
    assert ok and set(out) == {"management", "sales", "service", "parts"}


async def test_customer_callbacks_are_tasks_and_need_a_customer(sec):
    call, _ = tools_for(sec)
    ok, out = await call("schedule_callback", kind="customer_callback", assigned_to="sam", scheduled_for="tomorrow at 10", reason="x")
    assert not ok and "customer_id" in out["error"]
    ok, out = await call("schedule_callback", kind="customer_callback", assigned_to="sam", customer_id="C002",
                         scheduled_for="tomorrow at 10", reason="her turbo")
    assert ok and out["read_back"] == "Sam calls Maria Alvarez tomorrow at 10 a.m., about her turbo"


# ---------------------------------------------------------------- briefing, summary, team status


async def test_briefing_and_team_status_match_the_fixtures(sec):
    await prepare_secretary_demo(sec)
    ok, b = await tools_for(sec)[0]("get_briefing", employee_id="priya")
    assert ok
    c = b["counts"]
    assert c["leads_by_pulse"] == {"flatlining": 1, "dead": 1, "weak": 1, "healthy": 4}
    assert c["hot_leads"] == 1 and c["parts_orders_delayed"] == 2 and c["blocked_work_items"] == 1
    assert c["actions_waiting_for_approval"] == 4
    assert c["pending_by_type"]["trade-in alert"] == 1
    assert len(b["top_attention"]) == 3
    assert "Jake Morrison" in b["top_attention"][0] and "Maria Alvarez" in b["top_attention"][1]
    assert b["blocked_items"] == ["Arrange transport for the V008 part from Calgary (parts)"]

    ok, svc = await tools_for(sec)[0]("get_team_status", department="service")
    assert ok and svc["owners"][0]["owner"] == "Dana Ortiz" and svc["blocked"] == []
    assert {p["type"] for p in svc["pending_approvals"]} == {"parts_recovery", "customer_update"}
    parts = sec.team_status("parts")
    assert [i["work_id"] for i in parts["blocked"]] == ["W005"]
    assert sec.team_status()["sales"]["pending_approvals"][0]["customer"] == "Jake Morrison"

    ok, summary = await tools_for(sec)[0]("get_system_summary")
    assert ok and "1 blocked" in summary["departments"]["parts"]
    ok, found = await tools_for(sec)[0]("find_customer", name="maria")
    assert found == [{"customer_id": "C002", "name": "Maria Alvarez"}]
    ok, ov = await tools_for(sec)[0]("get_customer_overview", customer_id="C002")
    assert ov["service_requests"][0]["days_waiting"] == 19 and "phone" not in json.dumps(ov)


async def test_secretary_tools_are_the_only_ones_the_call_can_use(sec):
    await sec.trigger_call_now("priya", wait=True)
    session = sec.ctx.router.backend("voice").sessions[-1]
    names = {t.name for t in session.tools}
    assert {"get_briefing", "schedule_callback", "update_call_preference", "end_call", "compare_recovery_options"} <= names
    assert "get_customer" not in names  # returns phone numbers and emails


# ---------------------------------------------------------------- full demo through SimulatedTelephony


async def test_full_demo_script_makes_two_callbacks_and_one_call_log(sec, tel):
    sec.ctx.clock = lambda: MON_9AM
    tel.script = list(SECRETARY_SCRIPT)
    await prepare_secretary_demo(sec)
    call_id = await sec.trigger_call_now("priya", wait=True)

    [log] = sec.list_call_logs()
    assert log.call_id == call_id and log.outcome == "simulated" and log.ended_at
    cbs = sec.list_callbacks()
    assert len(cbs) == 2 and sorted(log.callbacks_created) == sorted(c.callback_id for c in cbs)
    sam_cb, me_cb = sorted(cbs, key=lambda c: c.kind == "call_me_back")
    assert (sam_cb.kind, sam_cb.assigned_to, sam_cb.customer_id) == ("customer_callback", "sam", "C001")
    assert sam_cb.scheduled_for.astimezone(VAN) == datetime(2026, 3, 3, 10, 0, tzinfo=VAN)
    assert (me_cb.kind, me_cb.assigned_to) == ("call_me_back", "priya")
    assert me_cb.scheduled_for.astimezone(VAN) == datetime(2026, 3, 2, 15, 0, tzinfo=VAN)
    assert {c.source_call_id for c in cbs} == {call_id} and {c.created_by for c in cbs} == {"agent"}

    said = [t for r, t in log.transcript if r == "assistant"]
    assert "Lazarus" in said[0] and "AI assistant" in said[0] and "Jake Morrison" in said[0]
    assert "Maria Alvarez's faster part" in said[0] and "transport" in said[0] and "trade-in alert" in said[0]
    assert "Anything you'd like me to do?" in said[0]
    assert "right?" in said[2]  # read-back before the write
    assert log.tools_used[0] == "get_briefing" and log.tools_used[-1] == "end_call"
    # Every tool call is logged with the call_id; the post-call checks passed.
    assert any(e.entity.get("call_id") == call_id and e.summary.startswith("confirmed schedule_callback")
               for e in sec.activity_since(0))
    assert "post-call transcript check passed" in kinds(sec, "guardrail")


async def test_numbers_not_from_tools_and_phone_numbers_are_flagged(sec):
    async def sloppy(session, text):
        await session.call_tool("get_briefing", {"employee_id": "priya"})
        await session.say("Hi, this is Lazarus, the dealership's AI assistant. You have 47 hot leads. Call 604-555-0187.")

    sec.ctx.router.backend("voice").turn = sloppy
    await sec.trigger_call_now("priya", wait=True)
    violations = [s for s in kinds(sec, "guardrail") if s.startswith("VIOLATION")]
    assert any("47" in v and "did not come from a tool result" in v for v in violations)
    assert any("phone number" in v for v in violations)


async def test_the_call_does_not_open_a_session_when_nobody_answers(sec):
    sec.telephony = SimulatedTelephony(no_answer=True)
    await sec.trigger_call_now("priya", wait=True)
    assert sec.ctx.router.backend("voice").sessions == []
    assert sec.list_call_logs()[0].outcome == "no_answer"


async def test_one_call_at_a_time_per_employee(sec):
    gate = asyncio.Event()

    class Slow(SimulatedTelephony):
        async def run_call(self, employee, call_id, start):
            await gate.wait()
            return "simulated"

    sec.telephony = Slow()
    first = asyncio.create_task(sec.run_call("priya", "a"))
    await asyncio.sleep(0)
    assert await sec.run_call("priya", "b") is None  # refused: already on a call
    gate.set()
    assert (await first).outcome == "simulated" and len(sec.list_call_logs()) == 1


# ---------------------------------------------------------------- data and config


def test_demo_fixtures_phone_from_env_only_and_minimal_mode():
    repos = load_memory_repos(env={"DEMO_MANAGER_PHONE": "+16045550100"})
    assert {e.employee_id: e.phone for e in repos.employees.list()} == {"priya": "+16045550100", "sam": None, "dana": None}
    assert repos.preferences.get("priya").consent_recorded_at and not repos.preferences.get("sam").enabled
    assert "phone" not in open("orchestrator/fixtures/employees.json").read()
    assert [e.employee_id for e in load_memory_repos(env={"DEMO_MINIMAL": "1"}).employees.list()] == ["priya"]


async def test_preference_validation(sec):
    p = await sec.set_call_preference("sam", slot="evening")
    assert p.time == "17:30" and p.enabled is False
    with pytest.raises(SecretaryError, match="Consent"):
        await sec.set_call_preference("sam", enabled=True)
    p = await sec.set_call_preference("sam", enabled=True, consent=True, days=["Mon", "fri"])
    assert p.enabled and p.consent_recorded_at and p.days == ["mon", "fri"]
    with pytest.raises(SecretaryError, match="quiet hours"):
        await sec.set_call_preference("sam", time="21:00")


def test_twilio_mode_fails_at_startup_naming_the_missing_variable():
    with pytest.raises(ConfigError) as e:
        load_settings(base_env(LAZARUS_TELEPHONY="twilio"))
    msg = str(e.value)
    for var in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER", "LAZARUS_PUBLIC_BASE_URL"):
        assert var in msg
    ok = load_settings(base_env(LAZARUS_TELEPHONY="twilio", TWILIO_ACCOUNT_SID="AC1", TWILIO_AUTH_TOKEN="t0k",
                                TWILIO_FROM_NUMBER="+16045550100", LAZARUS_PUBLIC_BASE_URL="https://x.ngrok.app/"))
    assert ok.telephony == "twilio" and ok.public_base_url == "https://x.ngrok.app"
    assert load_settings(base_env()).telephony == "simulated"  # simulated needs no Twilio values


def test_secretary_route_defaults_to_the_service_call_backend_for_old_configs():
    env = base_env()
    del env["LAZARUS_ROUTE_SECRETARY_CALL"]
    assert load_settings(env).routes["SECRETARY_CALL"].backend == "voice"


async def test_twilio_and_ai_secrets_never_appear_in_logs_or_errors(env, monkeypatch):
    secrets = {"TWILIO_ACCOUNT_SID": "ACsecret0123456789", "TWILIO_AUTH_TOKEN": "tok-secret-9f8e7d"}
    o = await Orchestrator.from_env({**env, **secrets, "LAZARUS_PUBLIC_BASE_URL": "https://x.ngrok.app",
                                     "TWILIO_FROM_NUMBER": "+16045550100"}, mcp_transport=__import__("parts.server").server.mcp,
                                    telephony=SimulatedTelephony())
    try:
        await o.trigger_call_now("priya", wait=True)
        s = o.ctx.settings
        blob = " ".join(e.summary for e in o.activity_since(0)) + repr(s) + str(s) + s.model_dump_json()
        from tests.conftest import KEYS

        for secret in [*secrets.values(), *KEYS.values()]:
            assert secret not in blob

        # A failing Twilio request reports the HTTP status, never the credentials.
        tw = TwilioTelephony(s, o.ctx.activity, backend_audio_format="g711_ulaw")

        def boom(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

        monkeypatch.setattr("orchestrator.telephony.twilio.urllib.request.urlopen", boom)
        with pytest.raises(TwilioError) as err:
            tw._request("POST", "Calls", {})
        assert "401" in str(err.value) and "tok-secret" not in str(err.value) and "ACsecret" not in str(err.value)
    finally:
        await o.shutdown()


# ---------------------------------------------------------------- audio and Twilio bridge


def test_audio_conversion_ulaw_and_resampling():
    for sample in (0, 100, -100, 1000, -1000, 8000, -8000, 32000, -32000):
        back = ulaw_to_linear(linear_to_ulaw(sample))
        assert abs(back - sample) <= max(40, abs(sample) // 16)  # G.711 precision
    assert linear_to_ulaw(0) == 0xFF
    conv = PhoneAudioConverter()
    up = conv.to_backend(bytes([0xFF] * 160))  # 20 ms of silence at 8 kHz
    assert len(up) == 160 * 3 * 2 and set(up) == {0}
    import array
    tone = array.array("h", [int(8000 * (1 if (i // 12) % 2 else -1)) for i in range(480)]).tobytes()  # 20 ms at 24 kHz
    down = conv.to_phone(tone)
    assert len(down) == 160
    # chunks that aren't a multiple of 3 samples lose nothing across calls
    c2 = PhoneAudioConverter()
    assert len(c2.to_phone(tone[:10])) + len(c2.to_phone(tone[10:])) == 160


def test_twiml_connects_a_media_stream_with_the_call_id():
    x = twiml_for("wss://x.ngrok.app/twilio-media", "call-abc")
    assert "<Connect><Stream url=\"wss://x.ngrok.app/twilio-media\">" in x
    assert '<Parameter name="call_id" value="call-abc"/>' in x


async def test_twilio_bridge_passes_audio_both_ways_and_clears_on_barge_in():
    import base64

    from parts.server import mcp as parts_server
    from websockets.asyncio.client import connect

    env = base_env(LAZARUS_BACKEND_VOICE_AUDIO_FORMAT="g711_ulaw")
    o = await Orchestrator.from_env(env, mcp_transport=parts_server, telephony=SimulatedTelephony())
    try:
        o.ctx.repos.employees.get("priya").phone = "+16045550100"
        tw = TwilioTelephony(o.ctx.settings, o.ctx.activity, backend_audio_format="g711_ulaw", port=0)
        assert tw.passthrough
        hung_up = []

        async def fake_api(method, path, data=None):
            if method == "POST" and path == "Calls":
                return {"sid": "CA1"}
            if method == "POST":
                hung_up.append(path)
            return {"status": "in-progress"}

        tw._api = fake_api
        o.telephony = tw
        run = asyncio.create_task(o.run_call("priya", "test", call_id="call-xyz"))
        for _ in range(100):  # wait for the media stream server to listen
            await asyncio.sleep(0.02)
            if tw._server is not None:
                break
        port = tw._server.sockets[0].getsockname()[1]

        async with connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(json.dumps({"event": "connected"}))
            # An unknown call_id is dropped; the real one is bridged.
            await ws.send(json.dumps({"event": "start", "start": {"streamSid": "MZ1", "callSid": "CA1",
                                                                  "customParameters": {"call_id": "call-xyz"}}}))
            msgs = []
            while not any(m["event"] == "media" for m in msgs):  # the opening briefing arrives as audio
                msgs.append(json.loads(await asyncio.wait_for(ws.recv(), 5)))
            media = next(m for m in msgs if m["event"] == "media")
            assert media["streamSid"] == "MZ1" and base64.b64decode(media["media"]["payload"]) == b"FAKE-PCM16-AUDIO"

            await ws.send(json.dumps({"event": "media", "media": {"payload": base64.b64encode(b"\x7f\x7f").decode()}}))
            session = o.ctx.router.backend("voice").sessions[-1]
            session._queue.put_nowait(VoiceEvent("speech_started"))  # the employee starts talking over the agent
            clear = None
            while clear is None:
                m = json.loads(await asyncio.wait_for(ws.recv(), 5))
                clear = m if m["event"] == "clear" else None
            assert clear["streamSid"] == "MZ1"
            assert b"\x7f\x7f" in session.user_inputs

            await ws.send(json.dumps({"event": "stop"}))
        log = await asyncio.wait_for(run, 10)
        assert log.outcome == "completed" and hung_up == ["Calls/CA1"]
        assert log.transcript and log.transcript[0][0] == "assistant"
    finally:
        await o.shutdown()


async def test_twilio_bridge_rejects_unknown_call_ids():
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed

    from orchestrator.activity import ActivityLog
    from orchestrator.repos.memory import MemoryActivityRepo

    tw = TwilioTelephony(load_settings(base_env()), ActivityLog(MemoryActivityRepo()), backend_audio_format="g711_ulaw", port=0)
    await tw.ensure_server()
    try:
        port = tw._server.sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(json.dumps({"event": "start", "start": {"streamSid": "MZ1", "customParameters": {"call_id": "guess"}}}))
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(ws.recv(), 5)
    finally:
        await tw.aclose()


async def test_twiml_is_served_over_http_and_calls_use_only_trial_safe_parameters():
    """Twilio trial accounts reject inline Twiml ('limited parameter access'): the call is created with a Url that this
    server answers with GET, using only To/From/Url/Method."""
    import urllib.error
    import urllib.request

    from orchestrator.activity import ActivityLog
    from orchestrator.repos.memory import MemoryActivityRepo
    from orchestrator.telephony.twilio import _Pending

    s = load_settings(base_env(LAZARUS_PUBLIC_BASE_URL="https://abc.ngrok-free.dev/"))
    tw = TwilioTelephony(s, ActivityLog(MemoryActivityRepo()), backend_audio_format="g711_ulaw", port=0)
    sent = {}

    async def fake_api(method, path, data=None):
        if method == "POST" and path == "Calls":
            sent.update(data)
            return {"sid": "CA1"}
        return {"status": "failed"}  # stop run_call right after dialing

    tw._api = fake_api
    employee = type("E", (), {"phone": "+16045550100", "first_name": "Priya", "employee_id": "priya"})()
    await tw.run_call(employee, "call-xyz", start=lambda: None)

    assert set(sent) == {"To", "From", "Url"}  # trial accounts reject Twiml, Method, Timeout...
    assert sent["Url"] == "https://abc.ngrok-free.dev/twiml?call_id=call-xyz"

    await tw.ensure_server()
    try:
        tw._pending["call-ok"] = _Pending(start=lambda: None)
        port = tw._server.sockets[0].getsockname()[1]

        def get(call_id, post=False):
            try:
                data = b"CallSid=CA1&From=%2B16045550100" if post else None  # what Twilio sends
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/twiml?call_id={call_id}", data=data, timeout=5) as r:
                    return r.status, r.headers.get("Content-Type"), r.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, None, ""

        status, ctype, body = await asyncio.to_thread(get, "call-ok")
        assert status == 200 and ctype == "text/xml"
        assert "wss://abc.ngrok-free.dev/twilio-media" in body and "call-ok" in body
        assert (await asyncio.to_thread(get, "call-ok", True))[0] == 200  # Twilio POSTs by default
        assert (await asyncio.to_thread(get, "guess"))[0] == 404  # unknown call ids get nothing
        tw._pending["call-ok"].claimed = True
        assert (await asyncio.to_thread(get, "call-ok"))[0] == 404  # one use only
    finally:
        await tw.aclose()


async def test_call_that_ends_before_the_stream_connects_fails_fast_with_a_clear_reason():
    from orchestrator.activity import ActivityLog
    from orchestrator.repos.memory import MemoryActivityRepo

    repo = MemoryActivityRepo()
    tw = TwilioTelephony(load_settings(base_env()), ActivityLog(repo), backend_audio_format="g711_ulaw", port=0)

    async def fake_api(method, path, data=None):
        return {"sid": "CA1"} if (method, path) == ("POST", "Calls") else {"status": "completed"}

    tw._api = fake_api
    employee = type("E", (), {"phone": "+16045550100", "first_name": "Priya", "employee_id": "priya"})()
    try:
        outcome = await asyncio.wait_for(tw.run_call(employee, "call-1", start=lambda: None), 10)
    finally:
        await tw.aclose()
    assert outcome == "failed"  # not "no_answer" after a minute
    assert any("ended before the audio stream connected" in e.summary for e in repo.since(0))


async def test_demo_twilio_announcement_reads_briefing_and_never_opens_stream(monkeypatch):
    from orchestrator.activity import ActivityLog
    from orchestrator.models import Employee
    from orchestrator.repos.memory import MemoryActivityRepo

    settings = load_settings(base_env())
    twilio = TwilioTelephony(settings, ActivityLog(MemoryActivityRepo()), backend_audio_format="pcm16",
                             port=0, read_only=True)

    async def fake_api(method, path, data=None):
        if method == "POST" and path == "Calls":
            port = twilio._server.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"GET /twiml?call_id=call-read HTTP/1.1\r\nHost: localhost\r\n\r\n")
            await writer.drain()
            response = await reader.read()
            writer.close()
            assert b"<Say>Sales &amp; service.</Say><Hangup/>" in response
            assert b"<Stream" not in response
            return {"sid": "test-call"}
        assert method == "GET" and path == "Calls/test-call"
        return {"status": "completed"}

    monkeypatch.setattr(twilio, "_api", fake_api)
    employee = Employee(employee_id="demo", name="Demo Manager", role="manager", department="management",
                        phone="+16045550100")
    try:
        assert await twilio.run_announcement(employee, "call-read", "Sales & service.") == "completed"
        assert twilio._ws_server is None
    finally:
        await twilio.aclose()
