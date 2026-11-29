"""API tests: fake AI backends, the real Parts MCP server in-memory, no keys, no network."""

import pytest
from fastapi.testclient import TestClient
from parts.server import mcp as parts_server

from lazarus_api.app import create_app
from orchestrator.config import fake_env
from orchestrator.loop import Orchestrator


async def _factory():
    return await Orchestrator.from_env(fake_env({}), mcp_transport=parts_server)


@pytest.fixture
def client():
    with TestClient(create_app(_factory, fake=True)) as c:
        yield c


def test_health_and_config(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["fake"] and h["parts_mcp_connected"]
    assert "compare_recovery_options" in h["tools"]
    cfg = client.get("/api/config").json()
    assert {b["name"]: b["kind"] for b in cfg["backends"]} == {"main": "text", "fast": "text", "voice": "voice"}
    assert "api_key" not in str(cfg).lower()


def test_data_views(client):
    leads = {l["lead_id"]: l for l in client.get("/api/leads").json()}
    assert leads["L001"]["pulse"] == "flatlining" and leads["L001"]["customer"]["name"] == "Jake Morrison"
    assert leads["L002"]["customer"]["opted_out"] is True
    assert client.get("/api/leads/L001").json()["history"]
    assert client.get("/api/leads/NOPE").status_code == 404
    assert client.get("/api/service-requests").json()[0]["customer"]["name"] == "Maria Alvarez"
    assert any(v["status"] == "sold" for v in client.get("/api/inventory").json())


def test_jake_flow_and_approval(client):
    assert client.post("/api/leads/L001/revive?wait=true").status_code == 202
    [action] = client.get("/api/actions?status=pending_approval").json()
    assert action["type"] == "lead_followup"
    assert not action["guardrail_report"][0]["passed"] and action["guardrail_report"][-1]["passed"]

    approved = client.post(f"/api/actions/{action['action_id']}/approve").json()
    assert approved["status"] == "approved"
    assert client.post(f"/api/actions/{action['action_id']}/approve").status_code == 409
    assert client.post("/api/actions/A999/approve").status_code == 404

    client.post("/api/leads/L001/replies?wait=true", json={"text": "Saturday?"})
    assert client.get("/api/leads/L001").json()["tag"] == "hot"


def test_maria_parts_flow_and_reject(client):
    client.post("/api/service-requests/S102/delayed?wait=true")
    actions = {a["type"]: a for a in client.get("/api/actions").json()}
    assert set(actions) == {"parts_recovery", "customer_update", "tradein_alert"}
    rec = actions["parts_recovery"]["recommendation"]
    assert (rec["donor_vehicle_id"], rec["estimated_days_saved"], rec["estimated_savings"]) == ("V008", 7, 630)

    rejected = client.post(f"/api/actions/{actions['tradein_alert']['action_id']}/reject",
                           json={"reason": "customer loves the Fiat"}).json()
    assert rejected["status"] == "rejected" and rejected["decision_reason"] == "customer loves the Fiat"
    assert client.post("/api/actions/A001/reject", json={"reason": ""}).status_code == 422


def test_generic_event_and_activity_polling(client):
    assert client.post("/api/events", json={"type": "bogus", "payload": {}}).status_code == 422
    client.post("/api/events?wait=true", json={"type": "lead.pulse_changed", "payload": {"lead_id": "L002", "pulse": "dead"}})
    assert client.get("/api/actions").json() == []  # opted out
    events = client.get("/api/activity").json()
    last = events[-1]["id"]
    assert any("opted out" in e["summary"] for e in events)
    assert client.get(f"/api/activity?since={last}").json() == []


def test_scan_and_reset(client):
    pulses = client.post("/api/leads/scan?wait=true").json()["pulses"]
    assert pulses["L001"] == "flatlining"
    assert len(client.get("/api/actions").json()) == 1
    client.post("/api/reset")
    assert client.get("/api/actions").json() == []


def test_text_mode_voice_call(client):
    call = client.post("/api/calls", json={"service_id": "S102"}).json()
    cid = call["call_id"]
    view = client.post(f"/api/calls/{cid}/messages", json={"text": "Hi, any news on S102?"}).json()
    assert view["transcript"][0]["role"] == "user"
    assert "AI assistant" in view["transcript"][-1]["text"]
    assert view["audio_bytes"] > 0
    ended = client.post(f"/api/calls/{cid}/end").json()
    assert ended["ended"] and ended["violations"] == []
    assert ended["actions"][0]["recommendation"]["donor_vehicle_id"] == "V008"
    assert client.post(f"/api/calls/{cid}/messages", json={"text": "hello?"}).status_code == 409
    assert client.post("/api/calls", json={"service_id": "S999"}).status_code == 404


def test_voice_websocket(client):
    with client.websocket_connect("/api/calls/ws/S102") as ws:
        ws.send_json({"type": "text", "text": "Hi, this is Maria. Any news on S102?"})
        got_audio, transcripts = False, []
        while len(transcripts) < 2 or not got_audio:
            msg = ws.receive()
            if msg.get("bytes"):
                got_audio = True
            elif msg.get("text"):
                import json

                data = json.loads(msg["text"])
                if data["type"] == "transcript":
                    transcripts.append(data)
        ws.send_json({"type": "end"})
        ended = ws.receive_json()
        while ended["type"] != "ended":
            ended = ws.receive_json()
    assert transcripts[0]["role"] == "user" and transcripts[1]["role"] == "assistant"
    assert ended["actions"][0]["type"] == "parts_recovery"


def test_secretary_endpoints(client):
    emps = {e["employee_id"]: e for e in client.get("/api/employees").json()}
    assert set(emps) == {"priya", "sam", "dana"}
    assert "phone" not in emps["priya"] and emps["priya"]["preference"]["enabled"] is True
    assert client.get("/api/team-status?department=parts").json()["blocked"][0]["work_id"] == "W005"
    assert client.get("/api/employees/priya/briefing").json()["counts"]["blocked_work_items"] == 1
    assert client.get("/api/employees/nobody/briefing").status_code == 404
    assert client.get("/api/config").json()["telephony"]["mode"] == "simulated"

    # Preferences: validated; enabling needs recorded consent.
    assert client.put("/api/employees/sam/call-preference", json={"enabled": True}).status_code == 422
    ok = client.put("/api/employees/sam/call-preference", json={"slot": "evening", "enabled": True, "consent": True})
    assert ok.status_code == 200 and ok.json()["time"] == "17:30" and ok.json()["consent_recorded_at"]
    assert client.put("/api/employees/sam/call-preference", json={"time": "25:00"}).status_code == 422

    # A simulated briefing call is logged with its transcript.
    assert client.post("/api/employees/dana/call-now").status_code == 403  # Dana never opted in
    r = client.post("/api/employees/priya/call-now?wait=true")
    assert r.status_code == 202 and r.json()["telephony"] == "simulated"
    [log] = client.get("/api/call-logs?employee_id=priya").json()
    assert log["outcome"] == "simulated" and log["employee_name"] == "Priya Shah"
    assert "Lazarus" in log["transcript"][0]["text"]
    assert client.get("/api/callbacks").json() == []
