import asyncio
import json

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.database.connection import Database
from app.services.confirmations import ConfirmationService


async def test_phase_two_history_and_pending_payloads_survive_additive_ai_migration(
    tmp_path, monkeypatch
):
    url = "sqlite+aiosqlite:///" + (tmp_path / "legacy.db").as_posix()
    unrelated = tmp_path / "must-not-open.db"
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///" + unrelated.as_posix())
    config = Config("alembic.ini")
    config.attributes["database_url"] = url
    await asyncio.to_thread(command.upgrade, config, "0002")
    database = Database(url)
    payload = {
        "operation_type": "create",
        "changes": [
            {
                "transaction_id": None,
                "expected_version": None,
                "draft": {
                    "type": "income",
                    "amount_cents": 1000,
                    "description": "Legacy salary",
                    "category": None,
                    "transaction_date": "2026-11-28",
                    "exclude_from_forecast": False,
                },
            }
        ],
    }
    preview = {
        "financial_revision": 0,
        "effects": {
            "balances": {"available_cents": 1000, "savings_cents": 0},
            "closings": [],
            "funding": [],
            "authorizations": [],
        },
    }
    try:
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO chat_messages (role, content, language, created_at) "
                    "VALUES ('user', 'Legacy conversation', 'en', '2026-11-28 12:00:00')"
                )
            )
            await connection.execute(
                text(
                    "INSERT INTO pending_operations (id, operation_type, payload_json, status, "
                    "funding_preview_json, created_at, expires_at) "
                    "VALUES ('aaaaaaaaaaaaaaaaaaaa', 'create', :payload, "
                    "'pending', :preview, '2026-11-28 12:00:00', '2026-11-29 12:00:00')"
                ),
                {"payload": json.dumps(payload), "preview": json.dumps(preview)},
            )
        await asyncio.to_thread(command.upgrade, config, "head")
        await database.verify_schema()
        service = ConfirmationService(database.transaction, database.financial_lock)
        pending = await service.get_operation("a" * 20)
        assert pending.payload.changes[0].draft.amount_cents == 1000
        async with database.engine.connect() as connection:
            row = (
                await connection.execute(
                    text("SELECT content, source_update_id FROM chat_messages")
                )
            ).one()
            assert tuple(row) == ("Legacy conversation", None)
        assert not unrelated.exists()
    finally:
        await database.close()
