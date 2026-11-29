from unittest.mock import AsyncMock, MagicMock

import pytest

from lazarus_api import parts_chat
from lazarus_api.parts_chat import ChatContext, PartsSearch, answer_parts_question, search_parts


@pytest.mark.parametrize("part", ["WR-GIULIA-DRV", "driver window regulator"])
def test_inventory_lookup_by_part_number_and_name(inventory_db, part):
    result = search_parts(PartsSearch(part=part, make="Alfa Romeo", model="Giulia", year=2018))
    assert result.status == "available"
    assert [(match.part_number, match.location) for match in result.matches] == [
        ("WR-GIULIA-DRV", "Test lot"),
    ]


@pytest.mark.parametrize("part", ["AIRBAG-GIULIA", "MIRROR-GIULIA"])
def test_unsafe_or_recalled_inventory_is_not_recommended(inventory_db, part):
    result = search_parts(PartsSearch(part=part))
    assert result.status == "unavailable" and not result.matches


async def test_local_follow_up_and_context_reset(inventory_db):
    first = await answer_parts_question("Need a driver-side window regulator for a Giulia.")
    assert first.status == "clarify" and "year" in first.answer
    assert first.context.make == "Alfa Romeo" and first.context.model == "Giulia"

    compatible = await answer_parts_question("2018", first.context)
    assert compatible.status == "available" and compatible.context.year == 2018
    incompatible = await answer_parts_question("What about 2005?", compatible.context)
    assert incompatible.status == "no_match" and incompatible.context.year == 2005
    assert incompatible.context.model == "Giulia"

    fresh = await answer_parts_question("2018", ChatContext())
    assert fresh.status == "clarify" and not fresh.matches
    other_part = await answer_parts_question("MIRROR-GIULIA", compatible.context)
    assert other_part.context.part == "MIRROR-GIULIA"
    assert other_part.context.year is None and other_part.context.model is None


async def test_reuse_stock_shares_inventory_and_does_not_promise_timing(inventory_db):
    answer = await answer_parts_question("Need an alternator for a 2018 Subaru Outback today.")
    assert answer.status == "available"
    assert "can’t confirm same-day availability" in answer.answer
    [match] = answer.matches
    assert match.part_number == "ALT-OUTBACK" and match.location == "Test Partner"
    assert match.fitment == "confirmed" and match.lead_time_days is None


async def test_outside_scope_and_private_requests(inventory_db, monkeypatch):
    model = AsyncMock()
    monkeypatch.setattr(parts_chat, "interpret_question", model)
    outside = await answer_parts_question("How do I make apple pie?")
    assert outside.status == "clarify" and "dealership work" in outside.answer
    denied = await answer_parts_question("What is Jake’s phone number?", key="test")
    assert denied.status == "clarify" and "can’t share private contact" in denied.answer
    model.assert_not_awaited()


async def test_failed_model_falls_back_with_redacted_input(inventory_db, monkeypatch):
    provider = MagicMock()
    create = AsyncMock(side_effect=TimeoutError)
    provider.__aenter__.return_value.chat.completions.create = create
    monkeypatch.setattr(parts_chat, "AsyncOpenAI", lambda **kwargs: provider)

    result = await answer_parts_question("Find WR-GIULIA-DRV. From employee@example.invalid.", key="test")
    prompt = create.await_args.kwargs["messages"][-1]["content"]
    assert "employee@example.invalid" not in prompt and "[redacted]" in prompt
    assert result.interpreted_by == "catalog" and result.matches[0].part_number == "WR-GIULIA-DRV"
