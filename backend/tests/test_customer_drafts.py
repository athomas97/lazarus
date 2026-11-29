import pytest
from fastapi import HTTPException

from lazarus_api import customer_drafts as drafts
from orchestrator.activity import ActivityLog
from orchestrator.context import Context
from orchestrator.repos.memory import load_memory_repos


@pytest.fixture
def context():
    repos = load_memory_repos()
    return Context(settings=None, router=None, registry=None, repos=repos,
                   activity=ActivityLog(repos.activity), emit=None)


@pytest.mark.parametrize(("text", "expected"), [
    ("later today", 0), ("in one day", 1), ("in 2 business days", 2), ("in seven days", 7),
    ("in 90 days", 90), ("in 91 days", None), ("no ETA yet", None),
])
def test_parse_staff_estimate(text, expected):
    assert drafts.stated_eta(text) == expected


def test_drafting_requires_a_known_contactable_customer(context):
    with pytest.raises(HTTPException) as unknown:
        drafts.make_draft(context, "S999", 2)
    assert unknown.value.status_code == 404

    customer_id = context.repos.services.get("S102").customer_id
    context.repos.customers.set_opted_out(customer_id)
    with pytest.raises(HTTPException) as blocked:
        drafts.make_draft(context, "S102", 2)
    assert blocked.value.status_code == 409
    assert context.repos.actions.list() == []


def test_direct_edit_and_regeneration_advance_revision(context):
    original = drafts.make_draft(context, "S102", 2)
    edited = drafts.edit_draft(context, original, " A staff edit. ", regenerate=False)
    assert edited.draft_message == "A staff edit." and edited.draft_revision == 2
    assert original.draft_revision == 1

    with pytest.raises(HTTPException) as stale:
        drafts.get_draft(context, original.action_id, 1)
    assert stale.value.status_code == 409

    revised = drafts.edit_draft(context, edited, "Make it more formal and change ETA to 3 days", regenerate=True)
    assert revised.draft_message.startswith("Hello Maria")
    assert "in 3 days" in revised.draft_message
    assert revised.draft_revision == 3 and revised.recommendation["eta_days"] == 3


def test_send_requires_approval_and_is_idempotent(context):
    draft = drafts.make_draft(context, "S102", 2)
    with pytest.raises(HTTPException) as unapproved:
        drafts.simulate_send(context, draft)
    assert unapproved.value.status_code == 409

    approved = draft.model_copy(update={"status": "approved"})
    sent = drafts.simulate_send(context, approved)
    repeated = drafts.simulate_send(context, drafts.get_draft(context, draft.action_id, 1))
    assert sent.sent_at is not None and repeated.sent_at == sent.sent_at
    assert sum(event.summary == f"Simulated sending {draft.action_id}" for event in context.activity.since(0)) == 1
