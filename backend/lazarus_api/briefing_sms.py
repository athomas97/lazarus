"""One-shot, plain-text demo briefing delivery."""

import base64
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi import HTTPException

from orchestrator.config import Settings
from orchestrator.context import Context
from orchestrator.workflows.morning_report import MorningReport

from .sms import normalize_sms, sms_size


def render_briefing_sms(ctx: Context, report: MorningReport) -> str:
    counts = f"Lazarus AM: {len(report.service_ids)} repairs waiting on parts; {len(report.pending_action_ids)} approvals."
    top = report.attention_items[0] if report.attention_items else None
    if top:
        repair = ctx.repos.services.get(top.record_id) if top.category == "Service" else None
        if repair:
            vehicle = f"{repair.vehicle.make} {repair.vehicle.model}"
            priority = f" First: check {vehicle} parts order ({repair.days_waiting} days waiting)."
        else:
            priority = f" First: {top.title.rstrip('.')}."
        full = normalize_sms(counts + priority)
        used, limit = sms_size(full)
        if used <= limit:
            return full
        return counts + f" First: review {top.category.lower()} item {top.record_id}."
    return counts + " No urgent follow-ups."


def send_sms(settings: Settings, recipient: str, body: str) -> None:
    sid = settings.twilio_account_sid.get_secret_value()
    token = settings.twilio_auth_token.get_secret_value()
    credentials = base64.b64encode(f"{sid}:{token}".encode()).decode()
    request = Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        data=urlencode({"From": settings.twilio_from_number, "To": recipient, "Body": body}).encode(),
        headers={"Authorization": f"Basic {credentials}"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=8) as response:
            result = json.load(response)
    except HTTPError as exc:
        try:
            code = json.load(exc).get("code")
        except (ValueError, OSError):
            code = None
        suffix = f" (Twilio code {code})" if isinstance(code, int) else ""
        raise HTTPException(502, f"Twilio rejected the text{suffix}.") from None
    except (URLError, TimeoutError, ValueError):
        raise HTTPException(502, "Twilio did not confirm the send. Check Messaging logs before retrying.") from None
    if not result.get("sid") or result.get("status") in {"failed", "undelivered", "canceled"}:
        raise HTTPException(502, "Twilio did not queue the text.")
