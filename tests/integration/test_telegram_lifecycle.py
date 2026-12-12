import asyncio
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app import main
from app.bot.controller import TelegramController
from app.config import Settings
from app.database.connection import Database
from app.domain.enums import OperationStatus
from app.domain.exceptions import InsufficientFundsError, StaleTransactionError
from app.runtime_health import healthy
from app.services.confirmations import ConfirmationService
from app.services.contracts import DraftPatch
from tests.fixtures.finance import create_batch, expense, income, record
from tests.fixtures.telegram import OWNER, harness


async def test_existing_bound_pending_confirmation_is_represented_after_restart(core):
    database, _, clock = core
    service = ConfirmationService(database.transaction, database.financial_lock, clock)
    first = harness(service)
    try:
        pending = await service.prepare(create_batch(income(1000)))
        pending = await first.controller.publish_pending(pending.id)
        await first.click(pending, "edit")
        revised = await service.revise(
            pending.id, 1, (DraftPatch(transaction_index=0, amount_cents=2000),)
        )
        restarted = TelegramController(first.bot, OWNER, service)
        await restarted.recover()
        latest = await service.get_operation(revised.id)
        assert latest.presented_version == latest.version == 2
        assert "€20.00" in first.session.messages[latest.message_id].text
    finally:
        await first.bot.session.close()


async def test_failed_pending_edit_is_retried_by_cleanup(core):
    database, _, clock = core
    service = ConfirmationService(database.transaction, database.financial_lock, clock)
    client = harness(service)
    try:
        operation = await service.prepare(create_batch(income(1000)))
        client.session.fail_edits = 3
        operation = await client.controller.publish_pending(operation.id)
        assert operation.presented_version is None
        await client.controller.sweep()
        assert (await service.get_operation(operation.id)).presented_version == 1
    finally:
        await client.bot.session.close()


async def test_expiry_of_one_pending_operation_leaves_other_context_valid(core):
    database, _, clock = core
    service = ConfirmationService(database.transaction, database.financial_lock, clock)
    old = await service.prepare(create_batch(income(1000)))
    clock.value += timedelta(hours=1)
    new = await service.prepare(create_batch(income(2000)))
    await service.attach_message(new.id, 1, 100)
    await service.mark_presented(new.id, 1, 100)
    await service.begin_edit(new.id, 1, 100)
    clock.value += timedelta(hours=23)
    assert [op.id for op in await service.expire_pending()] == [old.id]
    assert (await service.active_edit()).id == new.id


async def test_invalid_revision_rolls_back_version_and_keeps_original_proposal(core):
    database, _, clock = core
    service = ConfirmationService(database.transaction, database.financial_lock, clock)
    await record(service, income(1000))
    pending = await service.prepare(create_batch(expense(500)))
    await service.attach_message(pending.id, 1, 100)
    await service.mark_presented(pending.id, 1, 100)
    await service.begin_edit(pending.id, 1, 100)
    with pytest.raises(InsufficientFundsError):
        await service.revise(pending.id, 1, (DraftPatch(transaction_index=0, amount_cents=2000),))
    current = await service.get_operation(pending.id)
    assert current.version == 1
    assert current.payload == pending.payload
    assert (await service.confirm(current.id, 1, message_id=100)).status == "confirmed"


async def test_message_binding_is_revalidated_inside_financial_commit(core):
    database, _, clock = core
    service = ConfirmationService(database.transaction, database.financial_lock, clock)
    pending = await service.prepare(create_batch(income(1000)))
    await service.attach_message(pending.id, 1, 100)
    await service.mark_presented(pending.id, 1, 100)
    with pytest.raises(StaleTransactionError):
        await service.confirm(pending.id, 1, message_id=101)
    with pytest.raises(StaleTransactionError):
        await service.cancel(pending.id, 1, message_id=101)
    assert (await service.get_operation(pending.id)).status == OperationStatus.PENDING


@pytest.mark.parametrize("failing", [False, True])
async def test_runtime_registers_commands_and_closes_resources_on_exit(
    core, database_url, monkeypatch, failing
):
    database, _, _ = core
    client = harness(ConfirmationService(database.transaction, database.financial_lock))
    settings = Settings(
        _env_file=None,
        cloudflare_account_id="a" * 32,
        cloudflare_api_key="synthetic",
        telegram_bot_token="123456:synthetic-token",
        telegram_chat_id=OWNER,
        database_url=database_url,
        health_state_path=Path(database_url.removeprefix("sqlite+aiosqlite:///")).parent
        / "health.json",
    )
    dispatcher = AsyncMock()
    dispatcher.startup = SimpleNamespace(register=Mock())

    async def poll(*args, **kwargs):
        assert not healthy(settings.health_state_path)
        await dispatcher.startup.register.call_args.args[0]()
        assert healthy(settings.health_state_path)
        if failing:
            raise RuntimeError("Synthetic polling failure")

    dispatcher.start_polling.side_effect = poll
    monkeypatch.setattr(main, "Database", lambda url: database)
    monkeypatch.setattr(
        main,
        "ConfirmationService",
        lambda uow, lock, **kwargs: ConfirmationService(uow, lock, core[2], **kwargs),
    )
    monkeypatch.setattr(main, "Bot", lambda *args, **kwargs: client.bot)
    monkeypatch.setattr(main, "AiohttpSession", lambda **kwargs: client.session)
    monkeypatch.setattr(main, "create_dispatcher", lambda controller: dispatcher)
    close = AsyncMock(wraps=database.close)
    monkeypatch.setattr(database, "close", close)
    if failing:
        with pytest.raises(RuntimeError, match="polling failure"):
            await main.run(settings)
    else:
        await main.run(settings)
    assert client.session.closed
    assert not healthy(settings.health_state_path)
    close.assert_awaited_once()
    assert dispatcher.start_polling.await_args.kwargs["tasks_shutdown_timeout"] == 20
    assert {item.command for item in main.COMMANDS} == {
        "start",
        "balance",
        "today",
        "week",
        "month",
        "help",
    }


async def test_additive_migration_preserves_phase_one_records(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    url = "sqlite+aiosqlite:///" + (tmp_path / "legacy.db").as_posix()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    await asyncio.to_thread(command.upgrade, config, "0001")
    database = Database(url)
    try:
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO transactions (id, type, amount_cents, description, "
                    "transaction_date, created_at, updated_at) "
                    "VALUES (7, 'income', 12345, 'Legacy income', '2026-11-28', "
                    "'2026-11-28 12:00:00', '2026-11-28 12:00:00')"
                )
            )
            await connection.execute(
                text(
                    "INSERT INTO pending_operations (id, operation_type, payload_json, status, "
                    "funding_preview_json, created_at, expires_at, message_id) "
                    "VALUES ('legacy', 'create', '{}', 'pending', '{}', "
                    "'2026-11-28', '2026-11-29', 100)"
                )
            )
        await asyncio.to_thread(command.upgrade, config, "head")
        await database.verify_schema()
        async with database.engine.connect() as connection:
            row = (
                await connection.execute(text("SELECT id, amount_cents FROM transactions"))
            ).one()
            assert tuple(row) == (7, 12345)
            row = (
                await connection.execute(
                    text("SELECT id, message_id, presented_version FROM pending_operations")
                )
            ).one()
            assert tuple(row) == ("legacy", 100, None)
    finally:
        await database.close()
