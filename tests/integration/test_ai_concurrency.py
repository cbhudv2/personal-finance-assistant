import asyncio
import json

import pytest

from app.domain.models import Balances
from app.services.confirmations import ConfirmationService
from tests.fixtures.finance import create_batch, income
from tests.fixtures.nararouter import agent_for, calls, final, proposed, tool
from tests.fixtures.telegram import harness


async def test_commands_and_callbacks_continue_while_model_is_waiting(core):
    database, _, clock = core
    service = ConfirmationService(database.transaction, database.financial_lock, clock)
    client = harness(service)
    entered, release = asyncio.Event(), asyncio.Event()

    async def waiting(request):
        assert not database.financial_lock.locked()
        entered.set()
        await release.wait()
        return final("help", "I can help track your finances.")

    try:
        pending = await service.prepare(create_batch(income(1000)))
        pending = await client.controller.publish_pending(pending.id)
        async with agent_for(service, [waiting]) as (agent, _):
            client.controller.interpreter = agent
            task = asyncio.create_task(client.message("What can you do?", update_id=1))
            await asyncio.wait_for(entered.wait(), 2)
            try:
                await asyncio.wait_for(client.message("/balance", update_id=2), 2)
                await asyncio.wait_for(client.click(pending, update_id=3), 2)
                assert (await service.reconstruct()).balances == Balances(1000, 0)
            finally:
                release.set()
                await task
    finally:
        await client.bot.session.close()


async def test_permanent_ai_failure_is_not_retried_and_buttons_still_work(core):
    database, _, clock = core
    service = ConfirmationService(database.transaction, database.financial_lock, clock)
    client = harness(service)
    try:
        pending = await service.prepare(create_batch(income(1000)))
        pending = await client.controller.publish_pending(pending.id)
        async with agent_for(service, [401]) as (agent, script):
            client.controller.interpreter = agent
            await client.message("Groceries 30", update_id=1)
            assert len(script.requests) == 1
            sent = "\n".join(message.text or "" for message in client.session.messages.values())
            assert "HTTP 401" in sent
            assert "synthetic-api-key" not in sent and "Synthetic API error" not in sent
            await client.click(pending, update_id=2)
        assert (await service.reconstruct()).balances == Balances(1000, 0)
    finally:
        await client.bot.session.close()


async def test_cancelled_ai_request_leaves_no_partial_proposal_and_is_retryable(core):
    service = ConfirmationService(core[0].transaction, core[0].financial_lock, core[2])
    entered = asyncio.Event()

    async def blocked(request):
        entered.set()
        await asyncio.Event().wait()

    first = calls(tool("prepare_transactions", {"transactions": [proposed()]}))
    async with agent_for(service, [first, blocked]) as (agent, _):
        task = asyncio.create_task(agent.respond(1, 1001, "Salary 800"))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    async with service.unit_of_work() as repo:
        assert not await repo.operations()
        assert not await repo.update_processed(1)
    async with agent_for(service, [first, final()]) as (agent, _):
        result = await agent.respond(1, 1001, "Salary 800")
    assert result.operation_id


async def test_invalid_first_tool_arguments_can_be_corrected_within_round_budget(core):
    service = ConfirmationService(core[0].transaction, core[0].financial_lock, core[2])
    async with agent_for(
        service,
        [
            calls(tool("prepare_transactions", {"transactions": [proposed(True)]}, "invalid01")),
            calls(tool("prepare_transactions", {"transactions": [proposed()]}, "correct01")),
            final(),
        ],
    ) as (agent, script):
        result = await agent.respond(1, 1001, "Salary 800")
    invalid_result = json.loads(script.requests[1]["messages"][-1]["content"])
    assert invalid_result["code"] == "invalid_arguments"
    assert result.operation_id


async def test_record_changed_during_ai_request_cannot_be_overwritten(core):
    from app.domain.enums import OperationType
    from app.domain.exceptions import StaleTransactionError
    from app.services.contracts import Change, MutationBatch
    from tests.fixtures.finance import record

    service = ConfirmationService(core[0].transaction, core[0].financial_lock, core[2])
    await record(service, income(80000))
    entered, release = asyncio.Event(), asyncio.Event()

    async def waiting(request):
        entered.set()
        await release.wait()
        return calls(
            tool(
                "prepare_transaction_update",
                {"transaction_id": 1, "changes": {"amount_cents": 90000}},
                "update001",
            )
        )

    async with agent_for(
        service,
        [calls(tool("search_transactions", {"transaction_id": 1}, "search001")), waiting, final()],
    ) as (agent, _):
        task = asyncio.create_task(agent.respond(1, 1001, "Correct salary to 900"))
        await asyncio.wait_for(entered.wait(), 2)
        try:
            concurrent = await service.prepare(
                MutationBatch(
                    operation_type=OperationType.UPDATE,
                    changes=(Change(transaction_id=1, expected_version=1, draft=income(81000)),),
                )
            )
            await service.confirm(concurrent.id, 1)
        finally:
            release.set()
        with pytest.raises(StaleTransactionError):
            await task
    assert (await service.reconstruct()).balances == Balances(81000, 0)
