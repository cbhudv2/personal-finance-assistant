"""Executed inside the built image by CI, with networking explicitly disabled."""

import asyncio
import os
import sys
from datetime import datetime

from aiogram.methods import GetUpdates
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app import entrypoint, main
from app.config import Settings
from app.database.connection import Database
from app.database.models import ChatMessageRow
from app.domain.enums import OperationStatus
from app.services.confirmations import ConfirmationService
from app.services.transactions import LOCAL_TIMEZONE
from tests.fixtures.finance import create_batch, expense, income, record
from tests.fixtures.telegram import OWNER, TelegramSession, harness


async def execute(mode):
    assert os.getuid() == 10001
    assert os.environ["DATABASE_URL"] == "sqlite+aiosqlite:////data/smoke.db"
    if mode == "seed":
        await asyncio.to_thread(command.upgrade, Config("alembic.ini"), "head")
    database = Database(os.environ["DATABASE_URL"])
    financial = ConfirmationService(database.transaction, database.financial_lock)
    try:
        if mode == "seed":
            today = datetime.now(LOCAL_TIMEZONE).date()
            await record(financial, income(100000, today), expense(20000, today))
            await financial.prepare(create_batch(income(123, today)))
            async with database.transaction() as repo:
                await repo.add_chat_message(
                    "user", "Synthetic retained history", "en", 1, financial._now()
                )
        elif mode == "verify":
            assert (await financial.reconstruct()).balances.total_cents == 80000
            async with database.transaction() as repo:
                assert len(await repo.transactions()) == 2
                assert any(
                    item.status == OperationStatus.PENDING for item in await repo.operations()
                )
            async with database.engine.connect() as connection:
                assert await connection.scalar(
                    select(ChatMessageRow.content).where(
                        ChatMessageRow.content == "Synthetic retained history"
                    )
                )
        elif mode == "run":
            client = harness(financial)
            original = TelegramSession.make_request

            async def mocked_request(self, bot, method, timeout=None):  # noqa: ASYNC109 -- aiogram API
                if isinstance(method, GetUpdates):
                    await asyncio.sleep(0.05)
                    return []
                return await original(self, bot, method, timeout)

            TelegramSession.make_request = mocked_request
            main.Bot = lambda *args, **kwargs: client.bot
            main.AiohttpSession = lambda **kwargs: client.session
            await entrypoint.run(
                Settings(
                    _env_file=None,
                    cloudflare_account_id="a" * 32,
                    cloudflare_api_key="synthetic",
                    telegram_bot_token="123456:synthetic-token",
                    telegram_chat_id=OWNER,
                )
            )
        else:
            raise ValueError("Unknown smoke mode")
    finally:
        await database.close()


if __name__ == "__main__":
    asyncio.run(execute(sys.argv[1]))
