import asyncio

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.database.connection import Database
from app.services.scheduled import JobStatus, JobType


async def test_scheduled_delivery_migration_preserves_existing_notification_receipt(tmp_path):
    config = Config("alembic.ini")
    config.attributes["database_url"] = "sqlite+aiosqlite:///" + (tmp_path / "legacy.db").as_posix()
    await asyncio.to_thread(command.upgrade, config, "0003")
    database = Database(config.attributes["database_url"])
    try:
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO scheduled_jobs "
                    "(job_type, period_key, status, executed_at, notified_at) "
                    "VALUES ('monthly_closing', '2026-10', 'notified', "
                    "'2026-11-01 00:00:00', '2026-11-01 00:00:01')"
                )
            )
        await asyncio.to_thread(command.upgrade, config, "head")
        async with database.transaction() as repo:
            execution = await repo.execution(JobType.MONTHLY_CLOSING, "2026-10")
            assert execution.status == JobStatus.NOTIFIED
            assert execution.notified_at is not None
            assert execution.payload is None and execution.delivery_cursor == 0
    finally:
        await database.close()
