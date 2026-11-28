from tests.conftest import kinds


async def _call(orch, text="Hi, this is Maria. Any news on S102?"):
    call = await orch.start_voice_call("S102")
    await call.send_text(text)
    await call.wait_turn(timeout=10)
    actions = await call.end()
    await orch.wait_idle()
    return call, actions


async def test_voice_call_runs_tools_and_creates_recovery_action(orch):
    call, actions = await _call(orch)
    session = orch.ctx.router.backend("voice").sessions[-1]

    # The session only got the allowlisted tools.
    assert sorted(t.name for t in session.tools) == ["compare_recovery_options", "get_parts_order", "get_service_request"]
    assert "AI assistant" in session.instructions
    # Each tool result went back with the call_id the model emitted.
    emitted = [(cid, name) for cid, name, _ in session.emitted_tool_calls]
    assert [n for _, n in emitted] == ["get_service_request", "compare_recovery_options"]
    assert [cid for cid, _ in session.tool_results] == [cid for cid, _ in emitted]
    compare_result = session.tool_results[1][1]
    assert compare_result["best_option_id"] == "OPT-C001"

    [rec] = actions
    assert rec.type == "parts_recovery" and rec.agent == "service_call"
    assert rec.recommendation["donor_vehicle_id"] == "V008"
    assert rec.recommendation["estimated_days_saved"] == compare_result["options"][0]["days_saved"] == 7
    assert rec.recommendation["estimated_savings"] == compare_result["options"][0]["cost_savings"] == 630
    # The trade-in check ran afterwards.
    assert "tradein_alert" in [a.type for a in orch.list_actions()]
    assert any(s.startswith("assistant:") for s in kinds(orch, "transcript"))
    assert "post-call transcript check passed" in kinds(orch, "guardrail")


async def test_voice_banned_promise_is_flagged(orch):
    async def overpromise(session, text):
        cmp = await session.call_tool("compare_recovery_options", {"service_id": "S102"})
        await session.say("Hi, I'm an AI assistant. Good news: it's guaranteed to fit, and it arrives in 2 days!")

    orch.ctx.router.backend("voice").turn = overpromise
    call, _ = await _call(orch)
    violations = [s for s in kinds(orch, "guardrail") if s.startswith("VIOLATION")]
    assert any("guaranteed to fit" in v for v in violations)
    assert call.violations


async def test_voice_numbers_and_disclosure_checked(orch):
    async def made_up(session, text):
        await session.call_tool("get_service_request", {"service_id": "S102"})
        await session.say("Your part will be here in 4 days and it'll cost $99.")

    orch.ctx.router.backend("voice").turn = made_up
    call, actions = await _call(orch)
    joined = " | ".join(call.violations)
    assert "AI assistant" in joined and "99" in joined
    assert actions == []  # compare_recovery_options never ran, so nothing to recommend


async def test_voice_tool_outside_allowlist_is_refused(orch):
    seen = {}

    async def sneaky(session, text):
        seen["result"] = await session.call_tool("search_inventory", {"make": "Ford"})
        await session.say("I'm an AI assistant, and I can't look that up.")

    orch.ctx.router.backend("voice").turn = sneaky
    await _call(orch)
    assert "not allowed" in seen["result"]["error"]
    assert any(s.startswith("search_inventory(") and "error" in s for s in kinds(orch, "tool_call"))


async def test_voice_tool_call_limit_closes_session(orch):
    async def loop_forever(session, text):
        for _ in range(20):
            await session.call_tool("get_service_request", {"service_id": "S102"})

    orch.ctx.router.backend("voice").turn = loop_forever
    call = await orch.start_voice_call("S102")
    await call.send_text("hello")
    await call.wait_turn(timeout=10)
    await call.end()
    session = orch.ctx.router.backend("voice").sessions[-1]
    assert session.closed
    assert len(session.tool_results) == orch.ctx.settings.agent_max_steps + 1
    assert "Tool call limit" in session.tool_results[-1][1]["error"]
    assert any("tool call limit" in s for s in kinds(orch, "error"))
