import asyncio
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.database.connection import Database
from app.database.models import Base
from tests.fixtures.finance import income, record


async def test_schema_pragmas_and_model_migration_agreement(database_url):
    database = Database(database_url)
    try:
        async with database.engine.connect() as connection:
            assert await connection.scalar(text("PRAGMA journal_mode")) == "wal"
            assert await connection.scalar(text("PRAGMA foreign_keys")) == 1
            assert await connection.scalar(text("PRAGMA busy_timeout")) == 5000
            assert await connection.scalar(text("PRAGMA synchronous")) == 2  # FULL
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == "0004"
            )
            tables = await connection.run_sync(lambda conn: inspect(conn).get_table_names())
            assert set(Base.metadata.tables) <= set(tables)
            differences = await connection.run_sync(
                lambda conn: compare_metadata(MigrationContext.configure(conn), Base.metadata)
            )
            assert differences == []
    finally:
        await database.close()


@pytest.mark.parametrize(
    "overrides",
    [
        {"amount": 0},
        {"amount": -1},
        {"amount": 1.5},
        {"type": "transfer"},
        {"category": None},
        {"category": "food"},
        {"description": "  "},
        {"authorization": 1001},
        {"authorization": -1},
        {"authorization": 0.5},
        {"excluded": 1},
        {"version": 0},
        {"version": 1.5},
        {"type": "income", "category": "fixed_bills"},
        {"type": "income", "category": None, "authorization": 1},
    ],
)
async def test_database_rejects_invalid_financial_rows(database_url, overrides):
    values = {
        "type": "expense",
        "amount": 1000,
        "description": "Synthetic",
        "category": "fixed_bills",
        "authorization": 0,
        "excluded": 0,
        "version": 1,
    }
    values.update(overrides)
    database = Database(database_url)
    try:
        with pytest.raises(IntegrityError):
            async with database.engine.begin() as connection:
                await connection.execute(
                    text(
                        "INSERT INTO transactions (type, amount_cents, description, category, "
                        "transaction_date, savings_authorized_cents, "
                        "exclude_from_forecast, version, "
                        "created_at, updated_at) VALUES (:type, :amount, :description, :category, "
                        "'2026-11-28', :authorization, :excluded, :version, "
                        "'2026-11-28 12:00:00', '2026-11-28 12:00:00')"
                    ),
                    values,
                )
        async with database.engine.connect() as connection:
            assert await connection.scalar(text("SELECT count(*) FROM transactions")) == 0
    finally:
        await database.close()


async def test_upgrade_head_preserves_existing_ledger_and_pending_operations(core, database_url):
    database, service, _ = core
    await record(service, income(12345))
    async with database.transaction() as repo:
        before = await repo.transactions()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    await asyncio.to_thread(command.upgrade, config, "head")
    async with database.transaction() as repo:
        assert await repo.transactions() == before


async def test_destructive_initial_downgrade_is_refused(core, database_url):
    database, service, _ = core
    await record(service, income(12345))
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    with pytest.raises(RuntimeError, match="preserve"):
        await asyncio.to_thread(command.downgrade, config, "base")
    async with database.transaction() as repo:
        assert (await repo.transactions())[0].draft.amount_cents == 12345


async def test_month_boundary_timestamp_uses_financial_timezone_across_dst(core):
    database, service, clock = core
    clock.value = datetime(2027, 4, 1, tzinfo=UTC)
    await service.reconstruct()
    clock.value = datetime(2027, 11, 1, tzinfo=UTC)
    await service.reconstruct()
    async with database.engine.connect() as connection:
        rows = (
            await connection.execute(
                text(
                    "SELECT month, closed_at FROM monthly_closings "
                    "WHERE month IN ('2027-03', '2027-10') "
                    "ORDER BY month"
                )
            )
        ).all()
    assert str(rows[0][1]).startswith("2027-03-31 22:00:00")
    assert str(rows[1][1]).startswith("2027-10-31 23:00:00")


async def test_unmigrated_database_is_rejected_before_metadata_initialization(tmp_path):
    database = Database("sqlite+aiosqlite:///" + (tmp_path / "unmigrated.db").as_posix())
    try:
        with pytest.raises(RuntimeError, match="migrations are required"):
            async with database.transaction():
                pytest.fail("An unmigrated database must not be usable")
    finally:
        await database.close()


async def test_job_period_and_pending_source_uniqueness(database_url):
    database = Database(database_url)
    try:
        with pytest.raises(IntegrityError):
            async with database.engine.begin() as connection:
                for _ in range(2):
                    await connection.execute(
                        text(
                            "INSERT INTO scheduled_jobs (job_type, period_key, status) "
                            "VALUES ('weekly_report', '2026-W48', 'pending')"
                        )
                    )
        with pytest.raises(IntegrityError):
            async with database.engine.begin() as connection:
                for key in ("first", "second"):
                    await connection.execute(
                        text(
                            "INSERT INTO pending_operations "
                            "(id, operation_type, payload_json, status, "
                            "funding_preview_json, source_update_id, created_at, expires_at) "
                            "VALUES (:key, 'create', '{}', 'pending', '{}', 100, "
                            "'2026-11-28 12:00:00', '2026-11-29 12:00:00')"
                        ),
                        {"key": key},
                    )
    finally:
        await database.close()
