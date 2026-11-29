from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from orchestrator.models import Action
from orchestrator.repos.memory import MemoryLeadRepo, MemoryServiceRepo, load_memory_repos
from orchestrator.workflows import morning_report


@pytest.fixture
def report_context(orch, monkeypatch):
    now = datetime(2026, 11, 28, 16, tzinfo=timezone.utc)
    monkeypatch.setattr(morning_report, "utcnow", lambda: now)
    orch.ctx.repos = load_memory_repos(now=now)
    return orch.ctx


async def test_report_counts_and_priorities(report_context):
    report = await morning_report.generate_morning_report(report_context, "E001")
    assert report.lead_ids == ["L001"]
    assert report.service_ids == ["S102", "S104"]
    assert report.pending_action_ids == []
    assert "19 days for the Fiat 500X" in report.summary
    assert [(item.category, item.record_id) for item in report.attention_items] == [
        ("Service", "S102"), ("Leads", "L001"),
    ]

    queued = report_context.create_action(Action(
        type="lead_followup", agent="lead_revival", entity={"lead_id": "L001"},
    ))
    updated = await morning_report.generate_morning_report(report_context, "E001")
    assert updated.pending_action_ids == [queued.action_id]
    assert [(item.category, item.record_id) for item in updated.attention_items] == [
        ("Approvals", queued.action_id), ("Service", "S102"),
    ]


async def test_empty_report_and_unknown_employee(report_context):
    report_context.repos.leads = MemoryLeadRepo([], {})
    report_context.repos.services = MemoryServiceRepo([])
    report = await morning_report.generate_morning_report(report_context, "E001")
    assert report.lead_ids == report.service_ids == report.pending_action_ids == report.attention_items == []
    assert "Leads to follow up on: 0." in report.summary
    assert "longest wait" not in report.summary
    assert await morning_report.generate_morning_report(report_context, "unknown") is None


@pytest.mark.parametrize("failure", ["timeout", "invalid_text"])
async def test_report_model_failure_uses_original_facts(report_context, monkeypatch, failure):
    provider = MagicMock()
    reply = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="You have 99 urgent repairs."))])
    create = AsyncMock(side_effect=TimeoutError) if failure == "timeout" else AsyncMock(return_value=reply)
    provider.__aenter__.return_value.chat.completions.create = create
    monkeypatch.setattr(morning_report, "AsyncOpenAI", lambda **kwargs: provider)

    original = await morning_report.generate_morning_report(report_context, "E001")
    fallback = await morning_report.generate_morning_report(report_context, "E001", openrouter_api_key="test")
    assert fallback == original
    create.assert_awaited_once()
