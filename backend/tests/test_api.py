"""API tests: fake AI backends, the real Parts MCP server in-memory, no network."""

import sqlite3
from contextlib import closing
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


def test_public_diagnostics_do_not_return_key_values(monkeypatch, caplog):
    sentinels = {
        "OPENROUTER_API_KEY": "dummy-openrouter-value-for-tests",
        "TWILIO_AUTH_TOKEN": "dummy-twilio-value-for-tests",
        "LAZARUS_BACKEND_MAIN_API_KEY": "dummy-main-provider-key-for-tests",
    }
    for key, value in sentinels.items():
        monkeypatch.setenv(key, value)

    async def factory():
        return await Orchestrator.from_env(fake_env(sentinels), mcp_transport=parts_server)

    with TestClient(create_app(factory, fake=True)) as client:
        for endpoint in ("/api/config", "/api/health", "/api/activity", "/openapi.json"):
            response = client.get(endpoint)
            assert response.status_code == 200
            assert all(value not in response.text for value in sentinels.values())
    assert all(value not in caplog.text for value in sentinels.values())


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
    [jake] = [lead for lead in client.get("/api/leads").json() if lead["lead_id"] == "L001"]
    assert jake["tag"] == "hot" and jake["last_reply_text"] == "Saturday?"


def test_maria_parts_flow_and_reject(client):
    client.post("/api/service-requests/S102/delayed?wait=true")
    actions = {a["type"]: a for a in client.get("/api/actions").json()}
    assert set(actions) == {"parts_recovery", "customer_update", "tradein_alert"}
    rec = actions["parts_recovery"]["recommendation"]
    assert (rec["donor_vehicle_id"], rec["estimated_days_saved"], rec["estimated_savings"]) == ("V008", 7, 630)
    brief = client.get("/api/employees/E001/morning-report").json()
    assert brief["attention_items"][0]["record_id"] == "S102"
    assert "7 days sooner" in brief["summary"] and "$630" in brief["summary"]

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


def test_morning_report_reflects_approval_changes(client, inventory_db):
    endpoint = "/api/employees/E001/morning-report"
    initial = client.get(endpoint).json()
    assert initial["pending_action_ids"] == []
    assert client.get("/api/employees/unknown/morning-report").status_code == 404
    assert client.post("/api/leads/L001/revive?wait=true").status_code == 202
    [action] = client.get("/api/actions?status=pending_approval").json()
    action_id = action["action_id"]

    queued = client.get(endpoint).json()
    assert queued["pending_action_ids"] == [action_id]
    assert ("Approvals", action_id) in {(item["category"], item["record_id"]) for item in queued["attention_items"]}
    assert all(item["record_id"] != "L001" for item in queued["attention_items"])

    assert client.post(f"/api/actions/{action_id}/approve").status_code == 200
    updated = client.get(endpoint).json()
    assert updated["pending_action_ids"] == []
    assert all(item["record_id"] != action_id for item in updated["attention_items"])


def test_parts_chat_uses_current_fitment_and_follows_year_changes(client, inventory_db):
    endpoint = "/api/parts/ask"
    response = client.post(endpoint, json={"question": "Need a driver-side window regulator for a 2018 Giulia."})
    assert response.status_code == 200
    fit = response.json()
    assert fit["status"] == "available"
    assert [(item["part_number"], item["location"]) for item in fit["matches"]] == [
        ("WR-GIULIA-DRV", "Test lot"),
    ]
    later = client.post(endpoint, json={"question": "What about 2005?", "context": fit["context"]}).json()
    assert later["status"] == "no_match" and later["matches"] == []
    assert later["context"]["year"] == 2005 and later["context"]["model"] == "Giulia"


def test_parts_chat_observes_shared_stock_changes(client, inventory_db):
    question = {"question": "Do we have an alternator for a 2018 Subaru Outback?"}
    before = client.post("/api/parts/ask", json=question)
    assert before.status_code == 200
    assert [match["part_number"] for match in before.json()["matches"]] == ["ALT-OUTBACK"]

    with closing(sqlite3.connect(inventory_db)) as db, db:
        db.execute("UPDATE pr_parts SET status = 'reserved' WHERE part_number = ?", ("ALT-OUTBACK",))

    after = client.post("/api/parts/ask", json=question)
    assert after.status_code == 200
    assert after.json()["status"] == "no_match"
    assert after.json()["matches"] == []


def test_staff_draft_from_chat_through_simulated_send(client):
    endpoint = "/api/parts/ask"
    question = client.post(endpoint, json={"question": "Draft a parts update for S102."}).json()
    assert question["status"] == "clarify" and not question["action_id"]
    answer = client.post(endpoint, json={"question": "It should arrive in 2 days.", "context": question["context"]}).json()
    assert answer["status"] == "available" and not answer["context"]["drafting_update"]
    action_id = answer["action_id"]
    [draft] = client.get("/api/actions?status=pending_approval").json()
    assert draft["action_id"] == action_id and draft["entity"]["service_id"] == "S102"
    action = f"/api/actions/{action_id}"

    assert client.post(f"{action}/send", json={"revision": 1}).status_code == 409
    edit = client.patch(f"{action}/draft", json={"revision": 1, "text": "Hi Maria, the ETA is two days."})
    assert edit.status_code == 200 and edit.json()["draft_revision"] == 2
    assert client.post(f"{action}/approve", json={"revision": 1}).status_code == 409
    approved = client.post(f"{action}/approve", json={"revision": 2})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    sent = client.post(f"{action}/send", json={"revision": 2})
    assert sent.status_code == 200 and sent.json()["sent_at"]
    repeated = client.post(f"{action}/send", json={"revision": 2})
    assert repeated.json()["sent_at"] == sent.json()["sent_at"]
    history = [item for item in client.get("/api/actions").json() if item["sent_at"]]
    assert [(item["entity"]["service_id"], item["draft_message"]) for item in history] == [
        ("S102", "Hi Maria, the ETA is two days."),
    ]


def test_rejected_staff_draft_cannot_be_sent(client):
    answer = client.post("/api/parts/ask", json={"question": "Draft a message for S102 with an ETA of 2 days."}).json()
    action = f"/api/actions/{answer['action_id']}"
    rejected = client.post(f"{action}/reject", json={"reason": "Verify the ETA first."})
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert client.post(f"{action}/send", json={"revision": 1}).status_code == 409


def test_customer_directory_and_draft_targeting(client):
    for query in ("mar al", "c002", "(555) 0102"):
        response = client.get("/api/customer-directory", params={"q": query})
        assert response.status_code == 200
        [customer] = response.json()
        assert customer["customer_id"] == "C002"
        assert customer["name"] == "Maria Alvarez"
        assert customer["masked_phone"].endswith("0102")
        assert set(customer) == {"customer_id", "name", "masked_phone", "repairs"}
        assert "S102" in {repair["service_id"] for repair in customer["repairs"]}

    endpoint = "/api/parts/ask"
    invalid = client.post(endpoint, json={"question": "Draft a message for C002 S104 in two days."}).json()
    assert invalid["status"] == "clarify" and not invalid["action_id"]
    draft = client.post(endpoint, json={
        "question": "Use S102", "context": invalid["context"],
    }).json()
    assert draft["status"] == "available" and "Hi Maria" in draft["answer"]


def test_customer_draft_needs_repair_choice_for_multiple_matches(client):
    from orchestrator.repos.memory import MemoryServiceRepo

    repos = client.app.state.lazarus.orch.ctx.repos
    another = repos.services.get("S102").model_copy(update={"service_id": "S199"})
    repos.services = MemoryServiceRepo([*repos.services.list(), another])

    endpoint = "/api/parts/ask"
    initial = client.post(endpoint, json={"question": "Draft a message for C002 in 2 days."}).json()
    assert initial["status"] == "clarify" and not initial["action_id"]
    assert "S102" in initial["answer"] and "S199" in initial["answer"]
    mismatched = client.post(endpoint, json={"question": "S104", "context": initial["context"]}).json()
    assert mismatched["status"] == "clarify" and not mismatched["action_id"]
    selected = client.post(endpoint, json={"question": "S199", "context": initial["context"]}).json()
    assert selected["status"] == "available"
    assert client.get("/api/actions").json()[0]["entity"]["service_id"] == "S199"


def test_service_message_composer_uses_record_and_only_queues_on_save(client):
    endpoint = "/api/service-requests/S102/customer-draft"
    basic = client.get(endpoint)
    assert basic.status_code == 200
    assert "still waiting" in basic.json()["text"]
    assert "turbocharger replacement" in basic.json()["text"]
    assert client.get("/api/actions").json() == []

    assert client.post("/api/service-requests/S102/delayed?wait=true").status_code == 202
    before = client.get("/api/actions").json()
    message = client.get(endpoint).json()["text"]
    assert message.startswith("Hi Maria") and "Fiat 500X" in message
    assert "used part" in message and "technician still needs to verify" in message
    assert "2 days" not in message and "$630" not in message
    assert client.get("/api/actions").json() == before
    assert client.post(endpoint, json={"text": "   "}).status_code == 422

    edited = message.replace("Hi Maria", "Hello Maria")
    response = client.post(endpoint, json={"text": edited})
    assert response.status_code == 201
    saved = response.json()
    assert saved["draft_message"] == edited
    assert saved["entity"] == {"customer_id": "C002", "service_id": "S102"}
    assert saved["status"] == "pending_approval" and saved["sent_at"] is None
    action_url = f"/api/actions/{saved['action_id']}"
    assert client.post(f"{action_url}/send", json={"revision": 1}).status_code == 409

    shorter = client.patch(f"{action_url}/draft?regenerate=true", json={"revision": 1, "text": "Make it shorter."})
    assert shorter.status_code == 200
    assert "technician still needs to verify" in shorter.json()["draft_message"]


def test_service_message_composer_rechecks_contact_permission_on_save(client):
    endpoint = "/api/service-requests/S102/customer-draft"
    preview = client.get(endpoint).json()["text"]
    ctx = client.app.state.lazarus.orch.ctx
    ctx.repos.customers.set_opted_out("C002")

    assert client.get(endpoint).status_code == 409
    assert client.post(endpoint, json={"text": preview}).status_code == 409
    assert client.get("/api/actions").json() == []


def test_console_page_paths_serve_frontend_without_catching_unknown_api(tmp_path):
    (tmp_path / "index.html").write_text("<title>Lazarus</title>", encoding="utf-8")
    with TestClient(create_app(_factory, fake=True, frontend_dist=str(tmp_path))) as client:
        for page in ("today", "leads", "service", "approvals", "calls", "parts"):
            response = client.get(f"/{page}", follow_redirects=False)
            assert response.status_code == 200 and response.text == "<title>Lazarus</title>"
        assert client.get("/api/unknown").status_code == 404


def test_free_text_message_audience_and_approval(client):
    endpoint = "/api/message-audience"
    assert client.post("/api/leads/L001/revive?wait=true").status_code == 202
    before = client.get("/api/actions").json()
    result = client.post(f"{endpoint}/preview", json={
        "audience": "pending leads and Priya Shah", "topic": "Saturday hours start at 10 a.m.",
    })
    assert result.status_code == 200
    preview = result.json()
    assert [(item["kind"], item["name"]) for item in preview["recipients"]] == [
        ("customer", "Jake Morrison"), ("employee", "Priya Shah"),
    ]
    assert "Saturday hours start at 10 a.m." in preview["text"]
    assert client.get("/api/actions").json() == before

    saved = client.post(f"{endpoint}/draft", json=preview)
    assert saved.status_code == 201
    action = saved.json()
    url = f"/api/actions/{action['action_id']}"
    assert client.post(f"{url}/send", json={"revision": 1}).status_code == 409
    assert client.post(f"{url}/approve", json={"revision": 1}).status_code == 200
    first_send = client.post(f"{url}/send", json={"revision": 1}).json()
    assert first_send["sent_at"]
    assert client.post(f"{url}/send", json={"revision": 1}).json()["sent_at"] == first_send["sent_at"]


def test_audience_filters_exclude_opt_out_and_recheck_delivery(client):
    endpoint = "/api/message-audience"
    topic = "Our showroom opens at 10."
    result = client.post(f"{endpoint}/preview", json={"audience": "dead leads", "topic": topic})
    assert result.status_code == 422
    result = client.post(f"{endpoint}/preview", json={
        "audience": "leads with at least 8 days since contact", "topic": topic,
    })
    assert result.status_code == 200
    preview = result.json()
    assert [person["name"] for person in preview["recipients"]] == ["Jake Morrison"]
    ctx = client.app.state.lazarus.orch.ctx
    ctx.repos.customers.set_opted_out("C001")
    assert client.post(f"{endpoint}/draft", json=preview).status_code == 409


def test_audience_sms_enforces_single_segment(client):
    endpoint = "/api/message-audience"
    preview = client.post(f"{endpoint}/preview", json={
        "audience": "Noah Fischer", "topic": "Saturday hours start at 10.",
    }).json()
    for body in ("a" * 161, "^" * 81, "🛠" * 36):
        assert client.post(f"{endpoint}/draft", json={**preview, "text": body}).status_code == 422

    saved = client.post(f"{endpoint}/draft", json={**preview, "text": "^" * 80})
    assert saved.status_code == 201
    draft_url = f"/api/actions/{saved.json()['action_id']}/draft"
    assert client.patch(draft_url, json={"text": "a" * 161, "revision": 1}).status_code == 422

    email = client.post(f"{endpoint}/preview", json={
        "audience": "Emily Tran", "topic": "Saturday hours start at 10.",
    }).json()
    assert client.post(f"{endpoint}/draft", json={**email, "text": "a" * 161}).status_code == 201


def test_phone_preference_does_not_fall_back_to_written_messages(client):
    service = next(item for item in client.get("/api/service-requests").json() if item["service_id"] == "S107")
    assert service["customer"]["contact_preference"] == "phone"
    assert client.get("/api/service-requests/S107/customer-draft").status_code == 409
    assert client.post("/api/service-requests/S107/customer-draft", json={"text": "Update"}).status_code == 409
    preview = client.post("/api/message-audience/preview", json={
        "audience": "Liam Chen", "topic": "Parts update",
    }).json()
    assert preview["recipients"] == [] and preview["text"] == ""
    assert preview["call_contacts"] == [{"name": "Liam Chen", "customer_id": "C012", "service_id": "S107"}]
    all_leads = client.post("/api/message-audience/preview", json={
        "audience": "all leads", "topic": "Saturday hours",
    }).json()
    assert len(all_leads["recipients"]) == 5 and all_leads["opted_out_count"] == 1
    assert all_leads["call_contacts"] == preview["call_contacts"]
    assert client.get("/api/actions").json() == []

    payload = {**all_leads, "call_contacts": [{**all_leads["call_contacts"][0], "service_id": "S102"}]}
    assert client.post("/api/message-audience/draft", json=payload).status_code == 409

    saved = client.post("/api/message-audience/draft", json=all_leads)
    assert saved.status_code == 201
    action = saved.json()
    assert action["recommendation"]["call_contacts"] == preview["call_contacts"]
    assert len(action["recommendation"]["recipients"]) == 5


def test_briefing_sms_preview_does_not_send_and_confirmation_is_one_time(monkeypatch):
    from lazarus_api import briefing_sms
    from lazarus_api.sms import sms_size

    monkeypatch.setenv("LAZARUS_DEMO_BRIEFING_SMS", "1")
    sent = []
    monkeypatch.setattr(briefing_sms, "send_sms", lambda settings, number, body: sent.append((number, body)))

    async def factory():
        return await Orchestrator.from_env(fake_env({
            "DEMO_MANAGER_PHONE": "+16045550123",
            "TWILIO_ACCOUNT_SID": "test-account",
            "TWILIO_AUTH_TOKEN": "test-token",
            "TWILIO_FROM_NUMBER": "+16045550100",
        }), mcp_transport=parts_server)

    with TestClient(create_app(factory, fake=True), base_url="http://localhost:8080") as client:
        preview = client.get("/api/briefing-sms").json()
        assert sent == [] and preview["recipient_last4"] == "0123"
        assert "19 days" in preview["text"]
        used, limit = sms_size(preview["text"])
        assert used <= limit == 160
        payload = {"token": preview["token"]}
        assert client.post("/api/briefing-sms", json=payload).status_code == 403
        headers = {"Origin": "http://localhost:8080"}
        assert client.post("/api/briefing-sms", json=payload, headers=headers).status_code == 202
        assert client.post("/api/briefing-sms", json=payload, headers=headers).status_code == 409
        assert sent == [("+16045550123", preview["text"])]


def test_briefing_and_chat_also_work_with_live_backends(inventory_db):
    """Live mode (LAZARUS_FAKE=0) only swaps the AI backends; the briefing, parts lookup and chat stay on."""
    with TestClient(create_app(_factory, fake=False)) as live:
        assert live.get("/api/health").json()["fake"] is False
        assert live.get("/api/employees/E001/morning-report").status_code == 200
        lookup = live.get("/api/parts", params={"part": "window regulator", "year": 2018, "make": "Alfa Romeo", "model": "Giulia"})
        assert lookup.status_code == 200 and lookup.json()["status"] == "available"
        chat = live.post("/api/parts/ask", json={"question": "Hi whats good"})
        assert chat.status_code == 200 and chat.json()["answer"]
