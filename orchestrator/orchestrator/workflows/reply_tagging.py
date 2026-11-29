"""Reply tagging: classify a customer's reply with a forced tool call. opt_out marks the customer opted out."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field

from orchestrator.agent import FinalTool, StructuredOutputError, load_prompt, structured_call
from orchestrator.context import Context
from orchestrator.models import Message, utcnow

AGENT = "reply_tagging"


class ReplyTag(BaseModel):
    tag: Literal["hot", "warm", "not_interested", "opt_out"]
    reason: str = Field(min_length=1)


SUBMIT = FinalTool("submit_reply_tag", "Classify the customer's reply.", ReplyTag)


async def run(ctx: Context, lead_id: str, text: str) -> ReplyTag | None:
    entity = {"lead_id": lead_id}
    lead = ctx.repos.leads.get(lead_id)
    if lead is None:
        ctx.activity.record(AGENT, "error", f"unknown lead {lead_id}", entity=entity)
        return None
    customer = ctx.repos.customers.get(lead.customer_id)
    ctx.repos.leads.add_message(lead_id, Message(ts=utcnow(), direction="inbound",
                                                 channel=customer.contact_preference if customer else "sms", text=text))
    history = [m.model_dump(mode="json") for m in ctx.repos.leads.history(lead_id)[-6:]]
    try:
        tag = await structured_call(
            ctx, agent=AGENT, route="REPLY_TAG", tool=SUBMIT, entity=entity,
            messages=[{"role": "system", "content": load_prompt("reply_tagging")},
                      {"role": "user", "content": json.dumps({"lead_id": lead_id, "reply_text": text, "recent_history": history})}],
        )
    except StructuredOutputError as e:
        ctx.activity.record(AGENT, "error", f"could not tag reply: {e}", entity=entity)
        return None
    ctx.repos.leads.set_tag(lead_id, tag.tag)
    ctx.activity.record(AGENT, "llm_call", f"reply {text!r} tagged {tag.tag}: {tag.reason}",
                        entity={**entity, "reply_tag": tag.tag})
    if tag.tag == "opt_out":
        ctx.repos.customers.set_opted_out(lead.customer_id)
        ctx.activity.record(AGENT, "guardrail", f"customer {lead.customer_id} marked as opted out", entity=entity)
    return tag
