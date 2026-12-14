import asyncio
import json
import logging

import pytest

from app.ai.normalization import EnglishRequest
from app.domain.models import Balances
from app.logging_config import MetadataFormatter
from app.services.confirmations import ConfirmationService
from app.services.interpretation import AIProtocolError, AIUnavailableError
from tests.fixtures.cloudflare import agent_for, calls, final, proposed, tool
from tests.fixtures.finance import income, record


def normalized(text, language="en"):
    return {
        "role": "assistant",
        "content": json.dumps({"english_text": text, "language": language}),
    }


@pytest.fixture
def financial(core):
    return ConfirmationService(core[0].transaction, core[0].financial_lock, core[2])


@pytest.mark.parametrize(
    ("original", "english", "valid"),
    [
        ("1,5 € u pekari", "1,5 € at the bakery", True),
        ("€1.5 on 2026-12-14", "Bakery €1.5 on 2026-12-14", True),
        ("1.5", "15", False),
        ("-1.5", "1.5", False),
        ("1,5", "1.5", False),
        ("$30", "€30", False),
        ("yesterday", "on 2026-12-14", False),
        ("€1.5 and €2", "€1.5", False),
    ],
)
def test_translation_cannot_change_numeric_and_currency_literals(original, english, valid):
    assert EnglishRequest(english_text=english, language="en").preserves_literals(original) is valid


async def test_translates_before_tools_but_preserves_original_language_history_and_confirmation(
    financial,
):
    await record(financial, income(1000))
    original = "Potrošio sam 1,5 € u pekari."
    english = "I spent 1,5 € at the bakery."
    async with agent_for(
        financial,
        [
            calls(tool("prepare_transactions", {"transactions": [proposed(150, "expense")]})),
            final(language="sr"),
        ],
        normalizations=[normalized(english, "sr")],
    ) as (agent, script):
        result = await agent.respond(1, 1001, original)
        duplicate = await agent.respond(1, 1001, original)
    assert duplicate.duplicate and duplicate.operation_id == result.operation_id
    assert len(script.normalization_requests) == 1
    translation = script.normalization_requests[0]
    assert "tools" not in translation and translation["tool_choice"] == "none"
    assert translation["parallel_tool_calls"] is False
    assert translation["chat_template_kwargs"]["enable_thinking"] is False
    assert translation["max_completion_tokens"] == 2048
    assert json.loads(translation["messages"][-1]["content"])["original_request"] == original
    messages = script.requests[0]["messages"]
    request = json.loads(messages[-1]["content"])["current_request"]
    assert request["original"] == original
    context = json.loads(messages[0]["content"].split("Request context:\n")[1])
    assert request["english_interpretation_aid"] == english
    assert context["original_message_language"] == "sr"
    assert (await financial.reconstruct()).balances == Balances(1000, 0)
    operation = await financial.get_operation(result.operation_id)
    assert operation.payload.changes[0].draft.amount_cents == 150
    async with financial.unit_of_work() as repo:
        assert (await repo.chat_for_update(1)).content == original
        assert await repo.setting("preferred_language") == "sr"
    await financial.confirm(operation.id, operation.version)
    assert (await financial.reconstruct()).balances == Balances(850, 0)


@pytest.mark.parametrize(
    "translation", [normalized("15 euros"), {"role": "assistant", "content": "bad JSON"}]
)
async def test_bad_normalization_falls_back_to_original_without_logging_text(
    financial, caplog, translation
):
    async with agent_for(
        financial, [final("help", "I can help.")], normalizations=[translation]
    ) as (agent, script):
        with caplog.at_level(logging.WARNING, logger="app.ai.agent"):
            await agent.respond(1, 1001, "Private 1.5 euros")
    context = json.loads(script.requests[0]["messages"][-1]["content"])["current_request"]
    assert context["english_interpretation_aid"] is None
    assert context["original"] == "Private 1.5 euros"
    failure = next(record for record in caplog.records if record.msg == "ai_normalization_rejected")
    assert "Private" not in MetadataFormatter().format(failure)


async def test_normalization_tools_never_execute(financial):
    async with agent_for(
        financial,
        [],
        normalizations=[calls(tool("prepare_transactions", {"transactions": [proposed()]}))],
    ) as (agent, script):
        with pytest.raises(AIProtocolError):
            await agent.respond(1, 1001, "Salary 800")
    assert not script.requests
    async with financial.unit_of_work() as repo:
        assert not await repo.operations() and not await repo.update_processed(1)


async def test_normalization_and_interpretation_share_retry_budget(financial):
    async with agent_for(financial, [503], normalizations=[503, 503, normalized("Hello")]) as (
        agent,
        script,
    ):
        with pytest.raises(AIUnavailableError):
            await agent.respond(1, 1001, "Hello")
    assert len(script.normalization_requests) == 3 and len(script.requests) == 1


async def test_normalization_uses_overall_deadline(financial):
    async def slow(request):
        await asyncio.sleep(0.1)
        return normalized("Hello")

    async with agent_for(financial, [], normalizations=[slow], ai_request_timeout_seconds=0.02) as (
        agent,
        script,
    ):
        with pytest.raises(AIUnavailableError):
            await agent.respond(1, 1001, "Hello")
    assert not script.requests


async def test_fenced_valid_final_needs_no_extra_model_turn(financial):
    await record(financial, income(1000))
    fenced = final()
    fenced["content"] = "```json\n" + fenced["content"] + "\n```"
    async with agent_for(
        financial,
        [calls(tool("prepare_transactions", {"transactions": [proposed(150, "expense")]})), fenced],
    ) as (agent, script):
        result = await agent.respond(1, 1001, "1.5 eating out in bakery")
    assert result.operation_id and len(script.requests) == 2
    assert (await financial.reconstruct()).balances == Balances(1000, 0)


async def test_repair_knows_staged_proposal_needs_no_read_evidence(financial):
    await record(financial, income(1000))
    async with agent_for(
        financial,
        [
            calls(tool("prepare_transactions", {"transactions": [proposed(150, "expense")]})),
            {"role": "assistant", "content": "Please confirm your bakery expense."},
            final(),
        ],
    ) as (agent, script):
        result = await agent.respond(1, 1001, "I spent 1.5 eur eating out in bakery")
    assert result.operation_id
    repair = script.requests[-1]
    assert repair["tool_choice"] == "none" and repair["parallel_tool_calls"] is False
    assert repair["chat_template_kwargs"]["enable_thinking"] is False
    assert "Valid staged mutation available: true" in repair["messages"][-1]["content"]
    schema = repair["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) == {"answer_kind", "reply", "language", "evidence"}
    assert schema["properties"]["answer_kind"]["enum"] == [
        "answer",
        "clarification",
        "help",
        "proposal",
    ]
    assert (await financial.reconstruct()).balances == Balances(1000, 0)
