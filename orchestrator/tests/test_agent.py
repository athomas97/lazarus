import json

from orchestrator.agent import run_agent
from orchestrator.backends.fake import call, say
from orchestrator.tools.registry import Tool
from tests.conftest import kinds

ENTITY = {"lead_id": "T1"}


async def _run(orch, tools, max_steps=6):
    return await run_agent(orch.ctx, agent="test", route="LEAD_DRAFT", system_prompt="sys", user_context="{}",
                           tools=tools, max_steps=max_steps, entity=ENTITY)


async def test_tool_calls_run_and_feed_back(orch):
    main = orch.ctx.router.backend("main")
    main.script = [call("get_vehicle", vehicle_id="V103"), say("The 2022 F-150 is available.")]
    result = await _run(orch, ["get_vehicle"])
    assert result.ok and result.final_text == "The 2022 F-150 is available."
    assert result.trace[0].name == "get_vehicle" and result.trace[0].result["vehicle_id"] == "V103"
    second_request = main.calls[1]["messages"]
    assert second_request[-1]["role"] == "tool"
    assert json.loads(second_request[-1]["content"])["status"] == "available"
    assert any(s.startswith("get_vehicle(vehicle_id='V103')") for s in kinds(orch, "tool_call"))
    assert len(kinds(orch, "llm_call")) == 2


async def test_max_steps_stops_a_runaway_loop(orch):
    main = orch.ctx.router.backend("main")
    main.script = lambda messages, tools, choice: call("get_vehicle", vehicle_id="V103")
    result = await _run(orch, ["get_vehicle"], max_steps=3)
    assert not result.ok and "max_steps=3" in result.error
    assert len(main.calls) == 3
    assert result.final is None and result.final_text is None


async def test_tool_error_goes_back_to_the_ai(orch):
    async def boom(args):
        raise RuntimeError("inventory service timed out")

    orch.ctx.registry.register(Tool("boom", "always fails", {"type": "object", "properties": {}}, boom))
    main = orch.ctx.router.backend("main")
    main.script = [call("boom"), call("get_vehicle", vehicle_id="NOPE"), say("Recovered.")]
    result = await _run(orch, ["boom", "get_vehicle"])
    assert result.ok and result.final_text == "Recovered."
    assert [t.ok for t in result.trace] == [False, False]
    tool_msgs = [m for m in main.calls[2]["messages"] if m["role"] == "tool"]
    assert "inventory service timed out" in tool_msgs[0]["content"]
    assert "Unknown vehicle_id 'NOPE'" in tool_msgs[1]["content"]


async def test_tools_outside_the_allowlist_are_refused(orch):
    main = orch.ctx.router.backend("main")
    main.script = [call("get_customer", customer_id="C001"), say("ok")]
    result = await _run(orch, ["get_vehicle"])
    assert result.trace[0].ok is False and "not allowed" in result.trace[0].result["error"]
    assert main.calls[0]["tools"] == ["get_vehicle"]  # only allowlisted tools are offered
