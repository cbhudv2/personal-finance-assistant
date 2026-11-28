import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest

from app.database.connection import Database
from app.domain.enums import OperationStatus, OperationType
from app.domain.exceptions import (
    InsufficientFundsError,
    SavingsAuthorizationRequired,
    StaleTransactionError,
)
from app.domain.models import Balances
from app.services.contracts import Change, MutationBatch
from app.services.transactions import FinancialService
from tests.fixtures.finance import create_batch, expense, income, record


async def test_zero_initialization_income_expense_and_restart(core, database_url):
    database, service, clock = core
    assert (await service.reconstruct()).balances == Balances()
    await record(service, income(80000))
    await record(service, expense(5000))
    assert (await service.reconstruct()).balances == Balances(75000, 0)
    another = Database(database_url)
    try:
        restarted = FinancialService(another.transaction, another.financial_lock, clock)
        assert (await restarted.reconstruct()).balances == Balances(75000, 0)
        async with database.transaction() as repo:
            started = await repo.setting("tracking_started_at")
        clock.value += timedelta(days=1)
        await restarted.reconstruct()
        async with another.transaction() as repo:
            assert await repo.setting("tracking_started_at") == started
    finally:
        await another.close()


async def test_pending_cancelled_and_expired_have_no_financial_effect(core):
    database, service, clock = core
    await record(service, income(80000))
    cancelled = await service.prepare(create_batch(expense(1000)))
    expired = await service.prepare(create_batch(expense(2000)))
    await service.cancel(cancelled.id, cancelled.version)
    clock.value += timedelta(hours=24)
    assert (await service.confirm(expired.id, 1)).status == "expired"
    assert (await service.reconstruct()).balances == Balances(80000, 0)
    async with database.transaction() as repo:
        assert (await repo.operation(expired.id)).status == OperationStatus.EXPIRED
        assert len(await repo.transactions()) == 1


async def test_batch_is_atomic_and_preserves_message_order(core):
    database, service, _ = core
    operation = await service.prepare(
        create_batch(income(80000), expense(1000), expense(2000), expense(3000))
    )
    assert (await service.reconstruct()).balances == Balances()
    await service.confirm(operation.id, 1)
    async with database.transaction() as repo:
        ledger = await repo.transactions()
    assert [item.draft.amount_cents for item in ledger] == [80000, 1000, 2000, 3000]
    assert (await service.reconstruct()).balances == Balances(74000, 0)
    with pytest.raises(InsufficientFundsError):
        await service.prepare(create_batch(income(10), expense(100000)))
    assert (await service.reconstruct()).balances == Balances(74000, 0)


async def test_unconfirmed_income_cannot_fund_an_independent_operation(core):
    _, service, _ = core
    await service.prepare(create_batch(income(10000)))
    with pytest.raises(InsufficientFundsError):
        await service.prepare(create_batch(expense(100)))


async def test_duplicate_source_updates_and_callbacks_are_idempotent(core):
    database, service, _ = core
    first, second = await asyncio.gather(
        service.prepare(create_batch(income(80000)), source_update_id=1),
        service.prepare(create_batch(income(80000)), source_update_id=1),
    )
    assert first.id == second.id
    outcomes = await asyncio.gather(service.confirm(first.id, 1), service.confirm(first.id, 1))
    assert {outcome.status for outcome in outcomes} == {"confirmed", "already_confirmed"}
    async with database.transaction() as repo:
        assert len(await repo.transactions()) == 1
        assert await repo.update_processed(1)


async def test_separately_sent_identical_income_is_not_deduplicated(core):
    _, service, _ = core
    for update_id in (1, 2):
        operation = await service.prepare(create_batch(income(100)), source_update_id=update_id)
        await service.confirm(operation.id, 1)
    assert (await service.reconstruct()).balances == Balances(200, 0)


async def test_stale_financial_effects_refresh_before_commit(core):
    _, service, _ = core
    await record(service, income(10000))
    first = await service.prepare(create_batch(expense(2000)))
    second = await service.prepare(create_batch(expense(3000)))
    await service.confirm(first.id, 1)
    refreshed = await service.confirm(second.id, 1)
    assert refreshed.status == "refreshed"
    assert refreshed.operation.version == 2
    assert refreshed.operation.expires_at == second.expires_at
    assert (await service.confirm(second.id, 1)).status == "stale"
    assert (await service.confirm(second.id, 2)).status == "confirmed"
    assert (await service.reconstruct()).balances == Balances(5000, 0)


async def test_savings_funding_requires_explicit_permission(core):
    database, service, clock = core
    await record(service, income(10000))
    clock.value = datetime(2026, 12, 1, 12, tzinfo=UTC)
    await record(service, income(2000, date(2026, 12, 1)))
    operation = await service.prepare(create_batch(expense(5000, date(2026, 12, 1))))
    funding = operation.preview.effects.funding[0]
    assert (funding.available_cents, funding.savings_cents) == (2000, 3000)
    with pytest.raises(SavingsAuthorizationRequired):
        await service.confirm(operation.id, 1)
    assert (await service.reconstruct()).balances == Balances(2000, 10000)
    assert (await service.confirm(operation.id, 1, authorize_savings=True)).status == "confirmed"
    assert (await service.reconstruct()).balances == Balances(0, 7000)
    async with database.transaction() as repo:
        assert (await repo.transactions())[-1].savings_authorized_cents == 3000


async def test_historical_delete_of_required_income_is_rejected(core):
    _, service, _ = core
    await record(service, income(10000), expense(5000))
    payload = MutationBatch(
        operation_type=OperationType.DELETE, changes=(Change(transaction_id=1, expected_version=1),)
    )
    with pytest.raises(InsufficientFundsError):
        await service.prepare(payload)
    assert (await service.reconstruct()).balances == Balances(5000, 0)


async def test_retroactive_edit_increases_existing_savings_authorization(core):
    database, service, clock = core
    clock.value = datetime(2026, 12, 1, 12, tzinfo=UTC)
    await record(service, income(10000, date(2026, 11, 28)))
    await record(
        service,
        income(10000, date(2026, 12, 1)),
        expense(15000, date(2026, 12, 1)),
        authorize_savings=True,
    )
    payload = MutationBatch(
        operation_type=OperationType.UPDATE,
        changes=(
            Change(transaction_id=2, expected_version=1, draft=income(7000, date(2026, 12, 1))),
        ),
    )
    operation = await service.prepare(payload)
    authorization = operation.preview.effects.authorizations[0]
    assert (
        authorization.reference,
        authorization.previous_cents,
        authorization.required_cents,
    ) == ("transaction:3", 5000, 8000)
    with pytest.raises(SavingsAuthorizationRequired):
        await service.confirm(operation.id, 1)
    await service.confirm(operation.id, 1, authorize_savings=True)
    async with database.transaction() as repo:
        ledger = await repo.transactions()
    assert ledger[2].savings_authorized_cents == 8000
    assert ledger[2].version == 2
    assert (await service.reconstruct()).balances == Balances(0, 2000)


async def test_monthly_closing_recovery_and_confirmation_are_serialized(core):
    database, service, clock = core
    await record(service, income(10000))
    operation = await service.prepare(create_batch(expense(1000)))
    clock.value = datetime(2026, 12, 1, 0, tzinfo=UTC)
    _, outcome = await asyncio.gather(service.reconstruct(), service.confirm(operation.id, 1))
    assert outcome.status == "expired"  # Original 24-hour expiry is preserved over restart.
    result = await service.reconstruct()
    assert result.balances == Balances(0, 10000)
    async with database.transaction() as repo:
        before = await repo.setting("financial_revision")
    await service.reconstruct()
    async with database.transaction() as repo:
        assert await repo.setting("financial_revision") == before
        assert len(await repo.closings()) == 1


async def test_confirm_cannot_overwrite_a_changed_transaction(core):
    _, service, _ = core
    await record(service, income(10000))

    def edit(amount):
        return MutationBatch(
            operation_type=OperationType.UPDATE,
            changes=(Change(transaction_id=1, expected_version=1, draft=income(amount)),),
        )

    first = await service.prepare(edit(20000))
    second = await service.prepare(edit(30000))
    await service.confirm(first.id, 1)
    with pytest.raises(StaleTransactionError):
        await service.confirm(second.id, 1)


async def test_transaction_failure_rolls_back_ledger_operation_and_revision(core, monkeypatch):
    database, service, _ = core
    from app.database.repositories import SqliteFinanceRepository

    operation = await service.prepare(create_batch(income(10000)), source_update_id=10)
    original = SqliteFinanceRepository.save_operation

    async def fail_when_confirmed(self, pending):
        if pending.status == OperationStatus.CONFIRMED:
            raise RuntimeError("Synthetic failure after ledger flush")
        await original(self, pending)

    monkeypatch.setattr(SqliteFinanceRepository, "save_operation", fail_when_confirmed)
    with pytest.raises(RuntimeError):
        await service.confirm(operation.id, 1)
    async with database.transaction() as repo:
        assert not await repo.transactions()
        assert (await repo.operation(operation.id)).status == OperationStatus.PENDING
        assert await repo.setting("financial_revision") == "0"


async def test_deletion_never_reuses_transaction_id(core):
    database, service, _ = core
    await record(service, income(10000))
    operation = await service.prepare(
        MutationBatch(
            operation_type=OperationType.DELETE,
            changes=(Change(transaction_id=1, expected_version=1),),
        )
    )
    await service.confirm(operation.id, 1)
    await record(service, income(5000))
    async with database.transaction() as repo:
        assert [item.id for item in await repo.transactions()] == [2]
