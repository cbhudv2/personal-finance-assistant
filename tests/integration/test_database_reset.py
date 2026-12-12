import asyncio
import sqlite3
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from sqlalchemy import text

from app.config import Settings
from app.entrypoint import database_path, prepare_database, runtime_lock
from app.services.scheduled import JobStatus, JobType, ScheduledExecution
from scripts.reset_database import reset_database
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


async def test_reset_clears_all_application_data_and_startup_recreates_zero_balances(
    core, database_url
):
    database, financial, clock = core
    await record(financial, income(80000))
    pending = await financial.prepare(create_batch(income(123)))
    async with database.transaction() as repo:
        await repo.add_chat_message("user", "Dummy history", "en", 10, clock())
        await repo.mark_update_processed(12345, clock())
        await repo.save_execution(
            ScheduledExecution(
                JobType.WEEKLY_REPORT, "2026-W48", JobStatus.NOTIFIED, clock(), clock()
            )
        )
    path = database_path(settings(database_url))
    await asyncio.to_thread(reset_database, path)
    assert path.is_file()  # The database file and Docker volume are not removed.
    await asyncio.to_thread(prepare_database, settings(database_url))
    clock.value = datetime(2026, 12, 1, 12, tzinfo=UTC)
    result = await financial.reconstruct()
    assert result.balances.total_cents == 0 and not result.closings
    async with database.transaction() as repo:
        assert not await repo.transactions()
        assert await repo.operation(pending.id) is None
        assert not await repo.chat_history(1000, 15)
        assert not await repo.update_processed(12345)
        assert not await repo.executions(JobType.WEEKLY_REPORT)
        assert (await repo.setting("tracking_started_at")).startswith("2026-12-01")


async def test_reset_is_transactional_if_dropping_a_table_fails(core, database_url):
    await record(core[1], income(80000))
    original = sqlite3.connect

    class FailingConnection(sqlite3.Connection):
        drops = 0

        def execute(self, statement, *args, **kwargs):
            if statement.startswith("DROP TABLE"):
                self.drops += 1
                if self.drops == 2:
                    raise sqlite3.OperationalError("Synthetic reset failure")
            return super().execute(statement, *args, **kwargs)

    def connect(*args, **kwargs):
        return original(*args, **kwargs, factory=FailingConnection)

    with patch("scripts.reset_database.sqlite3.connect", connect):
        with pytest.raises(sqlite3.OperationalError, match="Synthetic reset failure"):
            await asyncio.to_thread(reset_database, database_path(settings(database_url)))
    assert (await core[1].reconstruct()).balances.total_cents == 80000
    async with core[0].transaction() as repo:
        assert len(await repo.transactions()) == 1


async def test_reset_refuses_unknown_schema_without_dropping_known_tables(core, database_url):
    await record(core[1], income(80000))
    async with core[0].engine.begin() as connection:
        await connection.execute(text("CREATE TABLE unexpected_data (id INTEGER)"))
    with pytest.raises(ValueError, match="Unknown tables"):
        await asyncio.to_thread(reset_database, database_path(settings(database_url)))
    assert (await core[1].reconstruct()).balances.total_cents == 80000


async def test_reset_refuses_active_runtime_lock(core, database_url):
    path = database_path(settings(database_url))
    await record(core[1], income(80000))
    with runtime_lock(path):
        with pytest.raises(OSError):
            await asyncio.to_thread(reset_database, path)
    assert (await core[1].reconstruct()).balances.total_cents == 80000


def test_missing_database_is_not_silently_created(tmp_path):
    path = tmp_path / "missing.db"
    with pytest.raises(ValueError, match="Existing finance database"):
        reset_database(path)
    assert not path.exists()
