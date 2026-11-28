"""Explicit SQLite transactions, including transactional migration DDL."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import event
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.database.repositories import SqliteFinanceRepository
from app.services.repositories import FinanceRepository


def migration_heads() -> set[str]:
    return set(ScriptDirectory(str(Path(__file__).resolve().parents[2] / "migrations")).get_heads())


def create_engine(url: str) -> AsyncEngine:
    engine = create_async_engine(url, connect_args={"timeout": 5})

    @event.listens_for(engine.sync_engine, "connect")
    def configure_sqlite(connection: Any, record: Any) -> None:
        connection.isolation_level = None
        cursor = connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=FULL")
        cursor.close()

    @event.listens_for(engine.sync_engine, "begin")
    def begin(connection: Connection) -> None:
        connection.exec_driver_sql(
            "BEGIN IMMEDIATE"
            if connection.get_execution_options().get("financial_write")
            else "BEGIN"
        )

    return engine


class Database:
    def __init__(self, url: str) -> None:
        self.engine = create_engine(url)
        # Share this instance across confirmations, closing and reconstruction.
        self.financial_lock = asyncio.Lock()
        self._schema_verified = False

    async def verify_schema(self) -> None:
        expected = await asyncio.to_thread(migration_heads)
        async with self.engine.connect() as connection:
            actual = set(
                await connection.run_sync(
                    lambda conn: MigrationContext.configure(conn).get_current_heads()
                )
            )
        if actual != expected:
            raise RuntimeError(
                "Database migrations are required; run alembic upgrade head before startup."
            )
        self._schema_verified = True

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[FinanceRepository]:
        if not self._schema_verified:
            await self.verify_schema()
        async with self.engine.connect() as connection:
            await connection.execution_options(financial_write=True)
            async with connection.begin():
                async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                    yield SqliteFinanceRepository(session)
                    await session.flush()

    async def close(self) -> None:
        await self.engine.dispose()
