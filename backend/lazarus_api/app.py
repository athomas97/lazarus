"""REST + WebSocket API over the Lazarus orchestrator's public interface.

The orchestrator owns all workflow logic; this layer only translates HTTP to orchestrator calls.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import re
import secrets
import time
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from orchestrator.config import load_env
from orchestrator.loop import Orchestrator
from orchestrator.secretary import SecretaryError
from orchestrator.models import Action, ActivityEvent, Event, EventType, utcnow
from orchestrator.workflows.lead_revival import compute_pulse
from orchestrator.workflows.morning_report import MorningReport, generate_morning_report
from orchestrator.workflows.service_call import VoiceCall
from .parts_chat import ChatContext, PartsAnswer, PartsChatAnswer, PartsSearch, answer_parts_question, search_parts
from . import briefing_sms
from .sms import sms_size
from . import customer_drafts as drafts
from . import message_audience as audiences

OrchestratorFactory = Callable[[], Awaitable[Orchestrator]]

CALL_TURN_TIMEOUT_S = 90


def default_factory(fake: bool) -> OrchestratorFactory:
    async def build() -> Orchestrator:
        live_calls = fake and env_flag("LAZARUS_DEMO_LIVE_CALLS")
        return await Orchestrator.from_env(
            load_env(os.environ.get("LAZARUS_ENV_FILE", ".env")),
            fake=fake,
            demo_live_calls=live_calls,
            start_scheduler=False if live_calls else None,
        )

    return build


# ---------------------------------------------------------------- request bodies


class EventIn(BaseModel):
    type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)


class ReplyIn(BaseModel):
    text: str = Field(min_length=1)


class RejectIn(BaseModel):
    reason: str = Field(min_length=1)


class CallIn(BaseModel):
    service_id: str


class CallMessageIn(BaseModel):
    text: str = Field(min_length=1)

class CallPreferenceIn(BaseModel):
    """Any subset of these changes the employee's briefing-call preference. `consent` records their opt-in."""

    slot: Literal["morning", "afternoon", "evening", "custom"] | None = None
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[str] | None = None
    enabled: bool | None = None
    topics: list[str] | None = None
    consent: bool | None = None


class BriefingSmsIn(BaseModel):
    token: str = Field(min_length=32, max_length=80)


class PartsQuestionIn(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    context: ChatContext | None = None


# ---------------------------------------------------------------- live state


class State:
    def __init__(self, factory: OrchestratorFactory, fake: bool):
        self.factory = factory
        self.fake = fake
        self.orch: Orchestrator | None = None
        self.calls: dict[str, ActiveCall] = {}
        self.call_ids = itertools.count(1)
        self.sms_preview: tuple[str, str, float] | None = None
        self.sms_last_attempt: float | None = None

    async def start(self) -> None:
        self.orch = await self.factory()

    async def stop(self) -> None:
        for active in list(self.calls.values()):
            await active.end()
        self.calls.clear()
        self.sms_preview = None
        if self.orch:
            await self.orch.shutdown()
            self.orch = None


class ActiveCall:
    """A VoiceCall plus a task that drains its audio (REST calls are text mode)."""

    def __init__(self, call_id: str, call: VoiceCall):
        self.call_id = call_id
        self.call = call
        self.audio_bytes = 0
        self.started_at = utcnow()
        self.ended = False
        self.actions: list[Action] = []
        self._drain = asyncio.create_task(self._drain_audio())

    async def _drain_audio(self) -> None:
        async for chunk in self.call.audio_out():
            self.audio_bytes += len(chunk)

    async def end(self) -> list[Action]:
        if not self.ended:
            self.ended = True
            self.actions = await self.call.end()
            await asyncio.wait([self._drain], timeout=2)
        return self.actions

    def view(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "service_id": self.call.service_id,
            "started_at": self.started_at,
            "ended": self.ended,
            "transcript": [{"role": r, "text": t} for r, t in self.call.transcripts],
            "audio_bytes": self.audio_bytes,
            "violations": self.call.violations,
            "actions": [a.model_dump(mode="json") for a in self.actions],
        }


# ---------------------------------------------------------------- app


def create_app(factory: OrchestratorFactory | None = None, *, fake: bool = False,
               frontend_dist: str | None = None) -> FastAPI:
    state = State(factory or default_factory(fake), fake)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await state.start()
        yield
        await state.stop()

    app = FastAPI(title="Lazarus API", version="0.1.0", lifespan=lifespan)
    app.state.lazarus = state

    def orch() -> Orchestrator:
        if state.orch is None:
            raise HTTPException(503, "Orchestrator is restarting")
        return state.orch

    async def submit(event: Event, wait: bool) -> dict[str, Any]:
        """`wait=true` returns only after the workflow (and any follow-up events) finished."""
        o = orch()
        await o.submit(event)
        if wait:
            await o.wait_idle()
        return {"accepted": True, "event": event.model_dump(mode="json")}

    # ------------------------------------------------------------ status
    @app.get("/api/health")
    async def health():
        o = orch()
        return {"status": "ok", "fake": state.fake, "parts_mcp_connected": o.parts_mcp_connected,
                "message_audience": state.fake, "briefing_sms": env_flag("LAZARUS_DEMO_BRIEFING_SMS"), "tools": sorted(o.ctx.registry.names())}

    def briefing_sms_recipient(request: Request):
        if not env_flag("LAZARUS_DEMO_BRIEFING_SMS"):
            raise HTTPException(404, "Briefing SMS is disabled.")
        if request.url.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise HTTPException(403, "Briefing SMS is available in the local demo.")
        if request.method == "POST" and request.headers.get("origin") != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Open the local Console to send the briefing.")
        current = orch()
        employee = current.ctx.repos.employees.get("priya")
        settings = current.ctx.settings
        if not (employee and employee.phone and
                current.get_call_preference(employee.employee_id).consent_recorded_at and
                settings.twilio_account_sid and settings.twilio_auth_token and settings.twilio_from_number):
            raise HTTPException(409, "Configure the demo recipient and Twilio sender first.")
        return current.ctx, employee.phone

    @app.get("/api/briefing-sms")
    async def preview_briefing_sms(request: Request):
        ctx, recipient = briefing_sms_recipient(request)
        report = await generate_morning_report(ctx, "E001")
        text = briefing_sms.render_briefing_sms(ctx, report)
        token = secrets.token_urlsafe(32)
        state.sms_preview = token, text, time.monotonic() + 300
        return {"text": text, "recipient_last4": recipient[-4:], "token": token}

    @app.post("/api/briefing-sms", status_code=202)
    async def send_briefing_sms(request: Request, body: BriefingSmsIn):
        ctx, recipient = briefing_sms_recipient(request)
        preview = state.sms_preview
        now = time.monotonic()
        if not preview or not secrets.compare_digest(body.token, preview[0]) or now > preview[2]:
            raise HTTPException(409, "Preview the briefing again before sending.")
        if state.sms_last_attempt is not None and now - state.sms_last_attempt < 60:
            raise HTTPException(429, "Wait one minute before sending another briefing text.")
        used, limit = sms_size(preview[1])
        if used > limit:
            raise HTTPException(422, "The briefing is too long for one SMS.")
        state.sms_preview = None
        state.sms_last_attempt = now
        await asyncio.to_thread(briefing_sms.send_sms, ctx.settings, recipient, preview[1])
        return {"status": "queued"}

    @app.get("/api/config")
    async def config():
        o = orch()
        s, router = o.ctx.settings, o.ctx.router
        return {
            "backends": [{"name": n, "kind": c.kind, "provider": c.provider, "routes": router.routes_for(n)}
                         for n, c in s.backends.items()],
            "limits": {"agent_max_steps": s.agent_max_steps, "guardrail_max_retries": s.guardrail_max_retries,
                       "tradein_repair_threshold": s.tradein_repair_threshold, "tradein_wait_days": s.tradein_wait_days,
                       "lead_weak_days": s.lead_weak_days, "lead_flatline_days": s.lead_flatline_days,
                       "lead_dead_days": s.lead_dead_days},
            "telephony": {"mode": s.telephony, "quiet_hours": [s.quiet_hours_start, s.quiet_hours_end],
                          "slots": s.slot_times, "retry_minutes": s.call_retry_minutes, "max_minutes": s.call_max_minutes},
        }

    @app.post("/api/reset")
    async def reset():
        """Rebuild the orchestrator from config: fresh fixtures, no actions, empty activity log."""
        await state.stop()
        await state.start()
        return {"reset": True}

    # ------------------------------------------------------------ dealership data
    @app.get("/api/leads")
    async def leads():
        o = orch()
        out = []
        for lead in o.ctx.repos.leads.list():
            c = o.ctx.repos.customers.get(lead.customer_id)
            out.append({
                **lead.model_dump(mode="json"),
                "last_reply_text": next((m.text for m in reversed(o.ctx.repos.leads.history(lead.lead_id)) if m.direction == "inbound"), None),
                "pulse": compute_pulse(lead.last_contacted_at, o.ctx.settings),
                "days_since_contact": (utcnow() - lead.last_contacted_at).days,
                "customer": c.model_dump(mode="json") if c else None,
            })
        return out

    @app.get("/api/leads/{lead_id}")
    async def lead(lead_id: str):
        o = orch()
        lead = o.ctx.repos.leads.get(lead_id)
        if lead is None:
            raise HTTPException(404, f"Unknown lead_id '{lead_id}'")
        c = o.ctx.repos.customers.get(lead.customer_id)
        return {**lead.model_dump(mode="json"), "pulse": compute_pulse(lead.last_contacted_at, o.ctx.settings),
                "customer": c.model_dump(mode="json") if c else None,
                "history": [m.model_dump(mode="json") for m in o.ctx.repos.leads.history(lead_id)]}

    @app.get("/api/service-requests")
    async def service_requests():
        o = orch()
        return [{**s.model_dump(mode="json"),
                 "customer": (c.model_dump(mode="json") if (c := o.ctx.repos.customers.get(s.customer_id)) else None)}
                for s in o.ctx.repos.services.list()]

    @app.get("/api/service-requests/{service_id}/customer-draft")
    def preview_customer_draft(service_id: str):
        if not state.fake:
            raise HTTPException(404, "Demo customer drafts unavailable.")
        return drafts.preview_service_draft(orch().ctx, service_id)

    @app.post("/api/service-requests/{service_id}/customer-draft", status_code=201)
    async def save_customer_draft(service_id: str, body: drafts.ServiceDraftIn) -> Action:
        if not state.fake:
            raise HTTPException(404, "Demo customer drafts unavailable.")
        return drafts.make_draft(orch().ctx, service_id, text=body.text)

    @app.post("/api/message-audience/preview")
    async def preview_message_audience(body: audiences.AudienceIn):
        if not state.fake:
            raise HTTPException(404, "Demo message drafting unavailable.")
        audience = audiences.resolve_audience(orch().ctx, body.audience)
        key = os.environ.get("OPENROUTER_API_KEY") if env_flag("LAZARUS_PARTS_LIVE_AI") else None
        text = await audiences.write_message(body.topic, audience.recipients, key) if audience.recipients else ""
        return {**audience.model_dump(), "text": text}

    @app.post("/api/message-audience/draft", status_code=201)
    async def save_message_audience(body: audiences.AudienceDraftIn) -> Action:
        if not state.fake:
            raise HTTPException(404, "Demo message drafting unavailable.")
        return drafts.make_audience_draft(orch().ctx, body.recipients, body.text, body.call_contacts)

    @app.get("/api/customer-directory")
    def customer_directory(q: str = Query(default="", max_length=80)):
        if not state.fake:
            raise HTTPException(404, "Demo customer directory unavailable")
        ctx = orch().ctx
        query = q.strip().casefold()
        digits = re.sub(r"\D", "", query)
        results = []
        for customer in sorted(ctx.repos.customers.list(), key=lambda item: (item.name.casefold(), item.customer_id)):
            phone = re.sub(r"\D", "", customer.phone or "")
            name_matches = all(
                any(word.startswith(token) for word in customer.name.casefold().split())
                for token in query.split()
            )
            phone_matches = bool(digits and re.fullmatch(r"[\d+().\s-]+", query) and digits in phone)
            if not (name_matches or customer.customer_id.casefold().startswith(query) or phone_matches):
                continue
            results.append({
                "customer_id": customer.customer_id,
                "name": customer.name,
                "masked_phone": f"••• {phone[-4:]}" if len(phone) > 4 else None,
                "repairs": [
                    {"service_id": repair.service_id, "vehicle": f"{repair.vehicle.year} {repair.vehicle.make} {repair.vehicle.model}"}
                    for repair in ctx.repos.services.list()
                    if customer.accepts_written_messages and repair.customer_id == customer.customer_id
                ],
            })
            if len(results) == 20:
                break
        return results

    @app.get("/api/inventory")
    async def inventory():
        return [v.model_dump(mode="json") for v in orch().ctx.repos.inventory.list()]

    @app.get("/api/parts")
    def parts_lookup(filters: PartsSearch = Query()) -> PartsAnswer:
        if not state.fake:
            raise HTTPException(404, "Demo parts lookup unavailable")
        try:
            return search_parts(filters)
        except sqlite3.Error:
            raise HTTPException(503, "Parts inventory is unavailable") from None

    @app.post("/api/parts/ask")
    async def ask_parts(body: PartsQuestionIn) -> PartsChatAnswer:
        if not state.fake:
            raise HTTPException(404, "Demo parts chat unavailable")
        question = body.question.strip()
        context = body.context or ChatContext()
        reference = drafts.SERVICE_ID.search(question)
        service_id = reference[0].upper() if reference else context.service_id
        customer_ref = drafts.CUSTOMER_ID.search(question)
        days = drafts.stated_eta(question)
        if drafts.REQUEST.search(question) or (
            context.drafting_update and (reference or customer_ref or days is not None)
        ):
            days = days if days is not None else context.draft_eta_days
            if customer_ref:
                customer_id = customer_ref[0].upper()
                customer = orch().ctx.repos.customers.get(customer_id)
                repairs = [
                    repair for repair in orch().ctx.repos.services.list()
                    if customer and customer.accepts_written_messages and repair.customer_id == customer_id
                ]
                repair_ids = [repair.service_id for repair in repairs]
                if reference and reference[0].upper() in repair_ids:
                    service_id = reference[0].upper()
                elif not reference and len(repair_ids) == 1:
                    service_id = repair_ids[0]
                else:
                    if not repair_ids:
                        answer = "No contactable service request was found for that customer."
                    else:
                        answer = "Choose a service request for that customer: " + ", ".join(
                            f"{repair.service_id} ({repair.vehicle.make} {repair.vehicle.model})" for repair in repairs
                        ) + "."
                    next_context = context.model_copy(update={
                        "service_id": None, "draft_customer_id": customer_id,
                        "drafting_update": True, "draft_eta_days": days,
                    })
                    return PartsChatAnswer(status="clarify", answer=answer, context=next_context, interpreted_by="catalog")
            elif reference and context.draft_customer_id:
                repair = orch().ctx.repos.services.get(service_id)
                if not repair or repair.customer_id != context.draft_customer_id:
                    return PartsChatAnswer(status="clarify", answer="Choose a repair belonging to the selected customer.",
                                           context=context, interpreted_by="catalog")
            next_context = context.model_copy(update={
                "service_id": service_id, "drafting_update": True, "draft_eta_days": days,
                "draft_customer_id": customer_ref[0].upper() if customer_ref else context.draft_customer_id,
            })
            if service_id is None or days is None:
                question_needed = (
                    "What’s the service request ID (for example, S102)?" if service_id is None
                    else "What arrival estimate should I include?"
                )
                return PartsChatAnswer(status="clarify", answer=question_needed, context=next_context, interpreted_by="catalog")
            try:
                action = drafts.make_draft(orch().ctx, service_id, days)
            except HTTPException as exc:
                return PartsChatAnswer(status="clarify", answer=exc.detail, context=next_context, interpreted_by="catalog")
            return PartsChatAnswer(
                status="available", answer=f"{action.draft_message}\n\nDraft {action.action_id} is ready for review.",
                action_id=action.action_id, interpreted_by="catalog",
                context=next_context.model_copy(update={"drafting_update": False, "draft_eta_days": None, "draft_customer_id": None}),
            )
        key = os.environ.get("OPENROUTER_API_KEY") if env_flag("LAZARUS_PARTS_LIVE_AI") else None
        try:
            answer = await answer_parts_question(question, context, key=key, desk=orch().ctx)
            if reference and orch().ctx.repos.services.get(service_id):
                answer.context.service_id = service_id
            return answer
        except sqlite3.Error:
            raise HTTPException(503, "Parts inventory is unavailable") from None

    @app.get("/api/employees/{employee_id}/morning-report")
    async def morning_report(employee_id: str) -> MorningReport:
        # The seeded employee ID is for the demo, not an authentication credential.
        if not state.fake:
            raise HTTPException(404, "Demo report unavailable")
        report = await generate_morning_report(
            orch().ctx,
            employee_id,
            openrouter_api_key=os.environ.get("OPENROUTER_API_KEY") if env_flag("LAZARUS_REPORT_LIVE_AI") else None,
        )
        if report is None:
            raise HTTPException(404, "Unknown demo employee")
        return report

    # ------------------------------------------------------------ secretary (scheduled calls)
    def employee_view(e) -> dict[str, Any]:
        o = orch()
        pref = o.get_call_preference(e.employee_id)
        # The phone number itself is never returned, only whether one is on file.
        return {**e.model_dump(mode="json", exclude={"phone"}), "has_phone": bool(e.phone),
                "preference": pref.model_dump(mode="json")}

    def employee_or_404(employee_id: str):
        e = orch().ctx.repos.employees.get(employee_id)
        if e is None:
            raise HTTPException(404, f"Unknown employee_id '{employee_id}'")
        return e

    @app.get("/api/employees")
    async def employees():
        return [employee_view(e) for e in orch().ctx.repos.employees.list()]

    @app.get("/api/employees/{employee_id}/briefing")
    async def employee_briefing(employee_id: str):
        employee_or_404(employee_id)
        return orch().secretary.briefing(employee_id)

    @app.get("/api/employees/{employee_id}/call-preference")
    async def get_call_preference(employee_id: str):
        employee_or_404(employee_id)
        return orch().get_call_preference(employee_id).model_dump(mode="json")

    @app.put("/api/employees/{employee_id}/call-preference")
    async def set_call_preference(employee_id: str, body: CallPreferenceIn):
        employee_or_404(employee_id)
        try:
            pref = await orch().set_call_preference(employee_id, **body.model_dump(exclude_none=True))
        except SecretaryError as e:
            raise HTTPException(422, str(e)) from None
        return pref.model_dump(mode="json")

    @app.post("/api/employees/{employee_id}/call-now", status_code=202)
    async def call_now(employee_id: str, wait: bool = False):
        """Place a briefing call now (a real phone call with LAZARUS_TELEPHONY=twilio, otherwise simulated)."""
        employee_or_404(employee_id)
        try:
            call_id = await orch().trigger_call_now(employee_id, wait=wait)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from None
        return {"call_id": call_id, "telephony": orch().telephony.name}

    @app.get("/api/callbacks")
    async def callbacks(employee_id: str | None = None, status: Literal["scheduled", "done", "cancelled"] | None = None):
        o = orch()
        out = []
        for cb in o.list_callbacks(employee_id, status):
            c = o.ctx.repos.customers.get(cb.customer_id) if cb.customer_id else None
            who = o.ctx.repos.employees.get(cb.assigned_to)
            out.append({**cb.model_dump(mode="json"), "customer_name": c.name if c else None,
                        "assigned_to_name": who.name if who else cb.assigned_to})
        return out

    @app.get("/api/call-logs")
    async def call_logs(employee_id: str | None = None):
        o = orch()
        return [{**l.model_dump(mode="json"), "transcript": [{"role": r, "text": t} for r, t in l.transcript],
                 "employee_name": (e.name if (e := o.ctx.repos.employees.get(l.employee_id)) else l.employee_id)}
                for l in reversed(o.list_call_logs(employee_id))]

    @app.get("/api/team-status")
    async def team_status(department: Literal["management", "sales", "service", "parts"] | None = None):
        return orch().team_status(department)

    # ------------------------------------------------------------ events (triggers)
    @app.post("/api/events", status_code=202)
    async def post_event(body: EventIn, wait: bool = False):
        return await submit(Event(type=body.type, payload=body.payload), wait)

    @app.post("/api/leads/scan", status_code=202)
    async def scan_leads(wait: bool = False):
        o = orch()
        pulses = await o.scan_leads()
        if wait:
            await o.wait_idle()
        return {"pulses": pulses}

    @app.post("/api/leads/{lead_id}/revive", status_code=202)
    async def revive(lead_id: str, wait: bool = False):
        o = orch()
        lead = o.ctx.repos.leads.get(lead_id)
        if lead is None:
            raise HTTPException(404, f"Unknown lead_id '{lead_id}'")
        pulse = compute_pulse(lead.last_contacted_at, o.ctx.settings)
        return await submit(Event(type="lead.pulse_changed", payload={"lead_id": lead_id, "pulse": pulse}), wait)

    @app.post("/api/leads/{lead_id}/replies", status_code=202)
    async def reply(lead_id: str, body: ReplyIn, wait: bool = False):
        if orch().ctx.repos.leads.get(lead_id) is None:
            raise HTTPException(404, f"Unknown lead_id '{lead_id}'")
        return await submit(Event(type="lead.reply_received", payload={"lead_id": lead_id, "text": body.text}), wait)

    @app.post("/api/service-requests/{service_id}/delayed", status_code=202)
    async def parts_delayed(service_id: str, wait: bool = False):
        if orch().ctx.repos.services.get(service_id) is None:
            raise HTTPException(404, f"Unknown service_id '{service_id}'")
        return await submit(Event(type="parts_order.delayed", payload={"service_id": service_id}), wait)

    # ------------------------------------------------------------ actions
    @app.get("/api/actions")
    async def actions(status: Literal["pending_approval", "approved", "rejected"] | None = None):
        return [a.model_dump(mode="json") for a in orch().list_actions(status)]

    async def decide(fn, *args) -> dict:
        try:
            return (await fn(*args)).model_dump(mode="json")
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None

    @app.post("/api/actions/{action_id}/approve")
    async def approve(action_id: str, body: drafts.DraftDecision | None = None):
        action = orch().ctx.repos.actions.get(action_id)
        if action and action.agent == drafts.AGENT:
            if not state.fake:
                raise HTTPException(404, "Demo customer drafts unavailable.")
            drafts.get_draft(orch().ctx, action_id, body.revision if body else None)
            drafts.validate_delivery(orch().ctx, action)
        return await decide(orch().approve, action_id)

    @app.patch("/api/actions/{action_id}/draft")
    async def edit_customer_draft(action_id: str, body: drafts.DraftChange, regenerate: bool = False) -> Action:
        if not state.fake:
            raise HTTPException(404, "Demo customer drafts unavailable.")
        ctx = orch().ctx
        return drafts.edit_draft(ctx, drafts.get_draft(ctx, action_id, body.revision), body.text, regenerate=regenerate)

    @app.post("/api/actions/{action_id}/send")
    async def send_customer_draft(action_id: str, body: drafts.DraftDecision) -> Action:
        if not state.fake:
            raise HTTPException(404, "Demo customer drafts unavailable.")
        ctx = orch().ctx
        return drafts.simulate_send(ctx, drafts.get_draft(ctx, action_id, body.revision))

    @app.post("/api/actions/{action_id}/reject")
    async def reject(action_id: str, body: RejectIn):
        return await decide(orch().reject, action_id, body.reason)

    # ------------------------------------------------------------ activity
    @app.get("/api/activity")
    async def activity(since: int = Query(0, ge=0)) -> list[ActivityEvent]:
        return orch().activity_since(since)

    # ------------------------------------------------------------ voice calls (text mode over REST)
    def get_call(call_id: str) -> ActiveCall:
        active = state.calls.get(call_id)
        if active is None:
            raise HTTPException(404, f"Unknown call_id '{call_id}'")
        return active

    @app.post("/api/calls", status_code=201)
    async def start_call(body: CallIn):
        o = orch()
        if o.ctx.repos.services.get(body.service_id) is None:
            raise HTTPException(404, f"Unknown service_id '{body.service_id}'")
        try:
            call = await o.start_voice_call(body.service_id)
        except Exception as e:
            raise HTTPException(502, f"Could not start call: {e}") from None
        call_id = f"CALL{next(state.call_ids):03d}"
        state.calls[call_id] = ActiveCall(call_id, call)
        return state.calls[call_id].view()

    @app.get("/api/calls/{call_id}")
    async def call_view(call_id: str):
        return get_call(call_id).view()

    @app.post("/api/calls/{call_id}/messages")
    async def call_message(call_id: str, body: CallMessageIn):
        active = get_call(call_id)
        if active.ended:
            raise HTTPException(409, "Call has ended")
        await active.call.send_text(body.text)
        try:
            await active.call.wait_turn(CALL_TURN_TIMEOUT_S)
        except asyncio.TimeoutError:
            raise HTTPException(504, "The voice agent did not finish its turn in time") from None
        return active.view()

    @app.post("/api/calls/{call_id}/end")
    async def call_end(call_id: str):
        active = get_call(call_id)
        await active.end()
        await orch().wait_idle()
        return active.view()

    # ------------------------------------------------------------ voice calls (audio over WebSocket)
    @app.websocket("/api/calls/ws/{service_id}")
    async def call_socket(ws: WebSocket, service_id: str):
        """Binary frames in: caller audio (backend's AUDIO_FORMAT). Binary frames out: agent audio.

        Text frames in: {"type": "text", "text": "..."} or {"type": "end"}.
        Text frames out: {"type": "transcript", "role", "text"} and finally {"type": "ended", "actions": [...]}.
        """
        await ws.accept()
        o = orch()
        if o.ctx.repos.services.get(service_id) is None:
            await ws.send_json({"type": "error", "message": f"Unknown service_id '{service_id}'"})
            await ws.close()
            return
        call = await o.start_voice_call(service_id)
        sent = 0

        async def flush_transcripts():
            nonlocal sent
            while sent < len(call.transcripts):
                role, text = call.transcripts[sent]
                sent += 1
                await ws.send_json({"type": "transcript", "role": role, "text": text})

        async def forward_audio():
            async for chunk in call.audio_out():
                await ws.send_bytes(chunk)

        async def forward_transcripts():
            while True:
                await flush_transcripts()
                await asyncio.sleep(0.1)

        out_tasks = [asyncio.create_task(forward_audio()), asyncio.create_task(forward_transcripts())]
        connected = True
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    connected = False
                    break
                if msg.get("bytes"):
                    await call.send_audio(msg["bytes"])
                elif msg.get("text"):
                    data = json.loads(msg["text"])
                    if data.get("type") == "text" and data.get("text"):
                        await call.send_text(data["text"])
                    elif data.get("type") == "end":
                        break
        except WebSocketDisconnect:
            connected = False
        finally:
            actions = await call.end()
            for t in out_tasks:
                t.cancel()
            await asyncio.gather(*out_tasks, return_exceptions=True)
            if connected:
                await flush_transcripts()
                await ws.send_json({"type": "ended", "actions": [a.model_dump(mode="json") for a in actions],
                                    "violations": call.violations})
                await ws.close()

    # ------------------------------------------------------------ optional: serve the built frontend
    dist = frontend_dist or os.environ.get("LAZARUS_FRONTEND_DIST")
    if dist and Path(dist).is_dir():
        index = Path(dist) / "index.html"
        if index.is_file():
            def console_page():
                return FileResponse(index)

            for page in ("today", "leads", "service", "approvals", "calls"):
                app.add_api_route(f"/{page}", console_page, methods=["GET"], include_in_schema=False)
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")

    return app


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def app_from_env() -> FastAPI:
    """Factory for `uvicorn --factory` (used by Docker): LAZARUS_FAKE, LAZARUS_FRONTEND_DIST, LAZARUS_ENV_FILE."""
    return create_app(fake=env_flag("LAZARUS_FAKE"))
