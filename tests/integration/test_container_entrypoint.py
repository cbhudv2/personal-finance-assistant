import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from alembic import command
from alembic.config import Config
from alembic.util.exc import CommandError
from sqlalchemy import text

from app import entrypoint
from app.config import Settings
from app.database.connection import Database
from tests.fixtures.finance import create_batch, income, record


def settings(url):
    return Settings(
        _env_file=None,
        database_url=url,
        cloudflare_account_id="a" * 32,
        cloudflare_api_key="synthetic",
        telegram_bot_token="123456:synthetic",
        telegram_chat_id=12345,
    )


async def test_container_migrates_fresh_volume_before_starting_bot(tmp_path, monkeypatch):
    url = "sqlite+aiosqlite:///" + (tmp_path / "fresh.db").as_posix()
    started = AsyncMock()
    monkeypatch.setattr(entrypoint.application, "run", started)
    await entrypoint.run(settings(url))
    started.assert_awaited_once()
    database = Database(url)
    try:
        async with database.transaction() as repo:
            assert await repo.setting("deployment_data_contract") == entrypoint.DATA_CONTRACT
    finally:
        await database.close()


async def test_repeated_startup_preserves_confirmed_pending_and_history(
    core, database_url, monkeypatch
):
    database, financial, _ = core
    await record(financial, income(10000))
    pending = await financial.prepare(create_batch(income(123)))
    async with database.transaction() as repo:
        await repo.add_chat_message("user", "Retained history", "en", 1, financial._now())
    started = AsyncMock()
    monkeypatch.setattr(entrypoint.application, "run", started)
    for _ in range(2):
        await entrypoint.run(settings(database_url))
    assert started.await_count == 2
    async with database.transaction() as repo:
        assert len(await repo.transactions()) == 1
        assert await repo.operation(pending.id) == pending
        assert (await repo.chat_history(100, 15))[0].content == "Retained history"


async def test_newer_data_contract_refuses_rollback_before_migrations_or_bot(
    core, database_url, monkeypatch
):
    async with core[0].transaction() as repo:
        await repo.set_setting("deployment_data_contract", "finance-v999")
    started, upgrade = AsyncMock(), Mock()
    monkeypatch.setattr(entrypoint.application, "run", started)
    monkeypatch.setattr(entrypoint.command, "upgrade", upgrade)
    with pytest.raises(ValueError, match="compatible image"):
        await entrypoint.run(settings(database_url))
    started.assert_not_called()
    upgrade.assert_not_called()


async def test_unknown_newer_schema_does_not_start_bot(core, database_url, monkeypatch):
    async with core[0].engine.begin() as connection:
        await connection.execute(text("UPDATE alembic_version SET version_num='future_schema'"))
    started = AsyncMock()
    monkeypatch.setattr(entrypoint.application, "run", started)
    with pytest.raises(CommandError, match="future_schema"):
        await entrypoint.run(settings(database_url))
    started.assert_not_called()


async def test_container_upgrades_legacy_database_preserving_financial_records(
    tmp_path, monkeypatch
):
    url = "sqlite+aiosqlite:///" + (tmp_path / "legacy.db").as_posix()
    config = Config("alembic.ini")
    config.attributes["database_url"] = url
    await asyncio.to_thread(command.upgrade, config, "0001")
    database = Database(url)
    try:
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO transactions (id, type, amount_cents, description, "
                    "transaction_date, created_at, updated_at) VALUES "
                    "(7, 'income', 12345, 'Retained income', '2026-11-28', "
                    "'2026-11-28 12:00:00', '2026-11-28 12:00:00')"
                )
            )
        started = AsyncMock()
        monkeypatch.setattr(entrypoint.application, "run", started)
        await entrypoint.run(settings(url))
        async with database.transaction() as repo:
            records = await repo.transactions()
            assert len(records) == 1 and records[0].id == 7
            assert records[0].draft.amount_cents == 12345
        started.assert_awaited_once()
    finally:
        await database.close()


async def test_migration_failure_never_starts_bot_and_releases_lock(tmp_path, monkeypatch):
    configured = settings("sqlite+aiosqlite:///" + (tmp_path / "failed.db").as_posix())
    started = AsyncMock()
    monkeypatch.setattr(entrypoint.application, "run", started)
    monkeypatch.setattr(
        entrypoint.command, "upgrade", Mock(side_effect=RuntimeError("migration failed"))
    )
    with pytest.raises(RuntimeError, match="migration failed"):
        await entrypoint.run(configured)
    started.assert_not_called()
    with entrypoint.runtime_lock(entrypoint.database_path(configured)):
        pass


def test_one_runtime_owns_storage_lock_and_lock_releases_after_failure(tmp_path):
    path = tmp_path / "finance.db"
    with pytest.raises(RuntimeError, match="synthetic"):
        with entrypoint.runtime_lock(path):
            with pytest.raises(OSError):
                with entrypoint.runtime_lock(path):
                    pytest.fail("A second runtime must not acquire the same storage")
            raise RuntimeError("synthetic")
    with entrypoint.runtime_lock(path):
        pass
