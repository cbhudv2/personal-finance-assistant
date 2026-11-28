from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.config import Config

from app.database.connection import Database
from app.services.transactions import FinancialService


@dataclass
class Clock:
    value: datetime = datetime(2026, 11, 28, 12, tzinfo=UTC)

    def __call__(self):
        return self.value


@pytest.fixture
def database_url(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    url = "sqlite+aiosqlite:///" + (tmp_path / "finance.db").as_posix()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    return url


@pytest.fixture
async def core(database_url):
    database = Database(database_url)
    clock = Clock()
    service = FinancialService(database.transaction, database.financial_lock, clock)
    await service.reconstruct()
    try:
        yield database, service, clock
    finally:
        await database.close()
