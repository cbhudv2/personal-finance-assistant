import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest

from app.domain.enums import OperationStatus, OperationType
from app.domain.exceptions import (
    InsufficientFundsError,
    InvalidDateError,
    SavingsAuthorizationRequired,
)
from app.domain.models import Balances
from app.services.contracts import Change, MutationBatch
from tests.fixtures.finance import create_batch, expense, income, record


async def test_historical_create_update_delete_replay_persisted_closings(core):
    database, service, clock = core
    await record(service, income(100000), expense(75000))
    clock.value = datetime(2026, 12, 10, 12, tzinfo=UTC)
    await record(service, income(80000, date(2026, 12, 1)))
    await record(service, expense(5000, date(2026, 11, 29)))
    assert (await service.reconstruct()).balances == Balances(80000, 20000)
    updated = await service.prepare(
        MutationBatch(
            operation_type=OperationType.UPDATE,
            changes=(Change(transaction_id=2, expected_version=1, draft=expense(70000)),),
        )
    )
    await service.confirm(updated.id, 1)
    assert (await service.reconstruct()).balances == Balances(80000, 25000)
    deleted = await service.prepare(
        MutationBatch(
            operation_type=OperationType.DELETE,
            changes=(Change(transaction_id=4, expected_version=1),),
        )
    )
    await service.confirm(deleted.id, 1)
    assert (await service.reconstruct()).balances == Balances(80000, 30000)
    async with database.transaction() as repo:
        assert (await repo.closings())[0].transferred_cents == 30000


async def test_funding_change_requires_new_confirmation_and_exact_savings_disclosure(core):
    _, service, clock = core
    await record(service, income(10000))
    clock.value = datetime(2026, 12, 1, 12, tzinfo=UTC)
    await record(service, income(2000, date(2026, 12, 1)))
    pending = await service.prepare(create_batch(expense(5000, date(2026, 12, 1))))
    await record(service, expense(1000, date(2026, 12, 1)))
    outcome = await service.confirm(pending.id, 1, authorize_savings=True)
    assert outcome.status == "refreshed"
    assert outcome.operation.preview.effects.funding[0].savings_cents == 4000
    assert (await service.confirm(pending.id, 1, authorize_savings=True)).status == "stale"
    with pytest.raises(SavingsAuthorizationRequired):
        await service.confirm(pending.id, 2)
    assert (await service.confirm(pending.id, 2, authorize_savings=True)).status == "confirmed"
    assert (await service.reconstruct()).balances == Balances(0, 6000)


async def test_confirmation_and_closing_race_refreshes_live_operation(core):
    database, service, clock = core
    await record(service, income(10000))
    clock.value = datetime(2026, 11, 30, 22, tzinfo=UTC)
    pending = await service.prepare(create_batch(expense(1000, date(2026, 11, 30))))
    clock.value = datetime(2026, 12, 1, tzinfo=UTC)
    _, outcome = await asyncio.gather(service.reconstruct(), service.confirm(pending.id, 1))
    assert outcome.status == "refreshed"
    assert (await service.confirm(pending.id, 2)).status == "confirmed"
    assert (await service.reconstruct()).balances == Balances(0, 9000)
    async with database.transaction() as repo:
        assert len(await repo.closings()) == 1
        assert (await repo.closings())[0].transferred_cents == 9000


async def test_insufficient_funds_at_confirmation_leaves_entire_operation_pending(core):
    database, service, _ = core
    await record(service, income(10000))
    pending = await service.prepare(create_batch(expense(4000)))
    await record(service, expense(8000))
    with pytest.raises(InsufficientFundsError):
        await service.confirm(pending.id, 1)
    assert (await service.reconstruct()).balances == Balances(2000, 0)
    async with database.transaction() as repo:
        assert (await repo.operation(pending.id)).status == OperationStatus.PENDING
        assert len(await repo.transactions()) == 2


async def test_effective_today_is_podgorica_not_utc(core):
    _, service, clock = core
    future = income(1000, date(2026, 11, 29))
    with pytest.raises(InvalidDateError):
        await service.prepare(create_batch(future))
    clock.value = datetime(2026, 11, 28, 23, 30, tzinfo=UTC)
    await record(service, future)
    assert (await service.reconstruct()).balances == Balances(1000, 0)


async def test_expired_operation_and_edit_context_survive_restart(core):
    database, service, clock = core
    pending = await service.prepare(create_batch(income(1000)))
    async with database.transaction() as repo:
        await repo.set_setting("active_edit_operation", pending.id)
    clock.value += timedelta(hours=24)
    from app.services.transactions import FinancialService

    restarted = FinancialService(database.transaction, database.financial_lock, clock)
    assert (await restarted.confirm(pending.id, 1)).status == "expired"
    async with database.transaction() as repo:
        assert await repo.setting("active_edit_operation") == ""
        assert not await repo.transactions()
