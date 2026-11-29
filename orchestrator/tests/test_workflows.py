import asyncio
import json
import logging

from orchestrator.backends.fake import call
from orchestrator.backends.router import BackendRouter
from orchestrator.cli import check_config
from orchestrator.config import ConfigError, load_settings
from orchestrator.loop import Orchestrator
from orchestrator.models import Event
from tests.conftest import KEYS, base_env, kinds


def pulse(lead_id, p):
    return Event(type="lead.pulse_changed", payload={"lead_id": lead_id, "pulse": p})


async def test_jake_sold_truck_is_caught_then_fixed(orch):
    await orch.submit(pulse("L001", "flatlining"))
    await orch.wait_idle()
    [action] = orch.list_actions()
    assert action.type == "lead_followup" and action.status == "pending_approval"
    first, second = action.guardrail_report
    assert not first.passed and any("V102" in c and "sold" in c for c in first.caught)
    assert any("$38,900" in c for c in first.caught)
    assert second.passed and second.caught == []
    assert "2022 Ford F-150" in action.draft_message and "$41,500" in action.draft_message
    assert "2021" not in action.draft_message
    assert action.recommendation["vehicle_ids"] == ["V103"]
    assert action.recommendation["channel"] == "sms"
    assert any("caught" in s and "sold" in s for s in kinds(orch, "guardrail"))


async def test_pulse_is_plain_code(orch):
    pulses = await orch.scan_leads()
    assert pulses == {"L001": "flatlining", "L002": "dead", "L003": "healthy", "L004": "weak", "L005": "healthy", "L006": "healthy", "L007": "healthy"}


async def test_opted_out_lead_gets_no_draft_and_no_ai_call(orch):
    await orch.submit(pulse("L002", "dead"))
    await orch.wait_idle()
    assert orch.list_actions() == []
    assert orch.ctx.router.backend("main").calls == []
    assert kinds(orch, "llm_call") == []
    assert any("opted out" in s for s in kinds(orch, "guardrail"))


async def test_saturday_reply_is_hot(orch):
    await orch.submit(Event(type="lead.reply_received", payload={"lead_id": "L001", "text": "Saturday?"}))
    await orch.wait_idle()
    assert orch.ctx.repos.leads.get("L001").tag == "hot"
    fast = orch.ctx.router.backend("fast")
    assert fast.calls[0]["tool_choice"] == "submit_reply_tag" and fast.calls[0]["tools"] == ["submit_reply_tag"]


async def test_opt_out_reply_marks_customer(orch):
    await orch.submit(Event(type="lead.reply_received", payload={"lead_id": "L004", "text": "Please stop texting me"}))
    await orch.submit(pulse("L004", "dead"))
    await orch.wait_idle()
    assert orch.ctx.repos.customers.get("C005").opted_out
    assert orch.list_actions() == []


async def test_malformed_reply_tag_is_retried_once_then_fails_cleanly(orch):
    fast = orch.ctx.router.backend("fast")
    fast.script = [call("submit_reply_tag", tag="scorching", reason="x"), call("submit_reply_tag", tag="lukewarm")]
    await orch.submit(Event(type="lead.reply_received", payload={"lead_id": "L001", "text": "Saturday?"}))
    await orch.wait_idle()
    assert len(fast.calls) == 2
    retry_msgs = json.dumps(fast.calls[1]["messages"])
    assert "failed validation" in retry_msgs and "tag" in retry_msgs
    assert orch.ctx.repos.leads.get("L001").tag is None
    assert any("could not tag reply" in s for s in kinds(orch, "error"))


async def test_fallback_is_used_only_when_configured_and_logged():
    from parts.server import mcp as parts_server

    orch = await Orchestrator.from_env(base_env(LAZARUS_ROUTE_REPLY_TAG_FALLBACK="main"), mcp_transport=parts_server)
    try:
        orch.ctx.router.backend("fast").fail = True
        await orch.submit(Event(type="lead.reply_received", payload={"lead_id": "L001", "text": "Saturday?"}))
        await orch.wait_idle()
        assert orch.ctx.repos.leads.get("L001").tag == "hot"
        [fb] = [e for e in orch.activity_since(0) if e.kind == "fallback"]
        assert "REPLY_TAG" in fb.summary and fb.backend == "main"
    finally:
        await orch.shutdown()


async def test_no_fallback_without_config(orch):
    orch.ctx.router.backend("fast").fail = True
    await orch.submit(Event(type="lead.reply_received", payload={"lead_id": "L001", "text": "Saturday?"}))
    await orch.wait_idle()
    assert kinds(orch, "fallback") == [] and orch.ctx.router.backend("main").calls == []
    assert orch.ctx.repos.leads.get("L001").tag is None


async def test_maria_parts_recovery_then_tradein(orch):
    await orch.submit(Event(type="parts_order.delayed", payload={"service_id": "S102"}))
    await orch.wait_idle()
    by_type = {a.type: a for a in orch.list_actions()}
    assert set(by_type) == {"parts_recovery", "customer_update", "tradein_alert"}

    rec = by_type["parts_recovery"]
    # Numbers must be copied from the tool result, so compare with the server's own answer.
    compare = await orch.ctx.registry.call("compare_recovery_options", {"service_id": "S102"},
                                           allowed=["compare_recovery_options"])
    best = compare[1]["options"][0]
    assert rec.recommendation["donor_vehicle_id"] == "V008" == best["donor_vehicle_id"]
    assert rec.recommendation["estimated_savings"] == 630 == best["cost_savings"]
    assert rec.recommendation["estimated_days_saved"] == 7 == best["days_saved"]
    assert rec.recommendation["part_id"] == "P205"
    assert rec.requires_human_review and rec.status == "pending_approval"

    update = by_type["customer_update"]
    assert update.status == "pending_approval" and update.recommendation["channel"] == "sms"
    assert "7 days sooner" in update.draft_message and "technician" in update.draft_message

    tradein = by_type["tradein_alert"]
    assert "$3,400" in tradein.recommendation["trigger_reasons"][0]
    assert 1 <= len(tradein.recommendation["vehicle_ids"]) <= 2
    assert any("service.recovery_evaluated" in s for s in kinds(orch, "event_received"))


async def test_no_faster_option_creates_no_recovery_action(orch):
    await orch.submit(Event(type="parts_order.delayed", payload={"service_id": "S104"}))
    await orch.wait_idle()
    assert orch.list_actions() == []  # S104: no faster option, and the trade-in rule is not met
    assert any("no faster compatible option" in s for s in kinds(orch, "guardrail"))
    assert any("trade-in rule not met" in s for s in kinds(orch, "guardrail"))


async def test_parts_mcp_down_lead_works_parts_fails_cleanly(env):
    orch = await Orchestrator.from_env(env)  # PARTS_MCP_URL points at a closed port
    try:
        assert any("Parts MCP server unavailable" in s for s in kinds(orch, "error"))
        await orch.submit(pulse("L001", "flatlining"))
        await orch.submit(Event(type="parts_order.delayed", payload={"service_id": "S102"}))
        await orch.wait_idle()
        assert [a.type for a in orch.list_actions()] == ["lead_followup"]
        assert any("Parts MCP tools unavailable" in s for s in kinds(orch, "error"))
    finally:
        await orch.shutdown()


async def test_one_workflow_per_entity(orch):
    await asyncio.gather(orch.submit(pulse("L001", "flatlining")), orch.submit(pulse("L001", "dead")))
    await orch.wait_idle()
    assert [a.type for a in orch.list_actions()] == ["lead_followup"]
    assert any("already awaiting approval" in s for s in kinds(orch, "guardrail"))


async def test_approve_and_reject_only_change_status(orch):
    await orch.submit(Event(type="parts_order.delayed", payload={"service_id": "S102"}))
    await orch.wait_idle()
    a1, a2 = orch.list_actions()[:2]
    assert (await orch.approve(a1.action_id)).status == "approved"
    rejected = await orch.reject(a2.action_id, "customer already called in")
    assert rejected.status == "rejected" and rejected.decision_reason == "customer already called in"
    assert [a.action_id for a in orch.list_actions("pending_approval")] == [orch.list_actions()[2].action_id]
    assert orch.activity_since(orch.activity_since(0)[-1].id) == []


async def test_check_config_probe_reports_non_tool_backend_unusable(env, capsys):
    router = BackendRouter.from_settings(load_settings(env))
    router.backend("fast").supports_tools = False
    code = await check_config(env, probe=True, router=router)
    out = capsys.readouterr().out
    assert code == 1
    assert "fast" in out and "UNUSABLE" in out
    assert out.count("OK ") >= 2
    for key in KEYS.values():
        assert key not in out


async def test_secrets_never_leak(caplog):
    from parts.server import mcp as parts_server

    caplog.set_level(logging.DEBUG)
    env = base_env()
    orch = await Orchestrator.from_env(env, mcp_transport=parts_server)
    try:
        orch.ctx.router.backend("fast").fail = True  # errors are logged too
        await orch.scan_leads()
        await orch.submit(Event(type="parts_order.delayed", payload={"service_id": "S102"}))
        await orch.submit(Event(type="lead.reply_received", payload={"lead_id": "L001", "text": "Saturday?"}))
        await orch.wait_idle()
        call_ = await orch.start_voice_call("S102")
        await call_.send_text("Any news on S102?")
        await call_.wait_turn(5)
        await call_.end()
        await orch.wait_idle()
        everything = caplog.text + json.dumps([e.model_dump(mode="json") for e in orch.activity_since(0)])
        everything += json.dumps([a.model_dump(mode="json") for a in orch.list_actions()])
        everything += repr(orch.ctx.settings) + "".join(repr(b) for b in orch.ctx.router.backends.values())
        try:
            load_settings(base_env(LAZARUS_BACKEND_MAIN_KIND="bogus"))
        except ConfigError as e:
            everything += str(e)
        assert "error" in [e.kind for e in orch.activity_since(0)]
        for key in KEYS.values():
            assert key not in everything
    finally:
        await orch.shutdown()
