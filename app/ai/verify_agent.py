"""Explicit synthetic live verification; never opens the configured financial database."""

import asyncio
import logging
import tempfile
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.ai.agent import FinanceAgent
from app.ai.client import NaraRouterClient
from app.config import NaraRouterSettings
from app.database.connection import Database
from app.domain.enums import OperationType, TransactionType
from app.domain.models import TransactionDraft
from app.logging_config import configure_logging
from app.services.confirmations import ConfirmationService
from app.services.contracts import Change, MutationBatch
from app.services.interpretation import AIProtocolError
from app.services.transactions import LOCAL_TIMEZONE


async def verify(url: str) -> None:
    database = Database(url)
    client: NaraRouterClient | None = None
    try:
        financial = ConfirmationService(database.transaction, database.financial_lock)
        await financial.reconstruct()
        today = financial._now().astimezone(LOCAL_TIMEZONE).date()
        seed = await financial.prepare(
            MutationBatch(
                operation_type=OperationType.CREATE,
                changes=(
                    Change(
                        draft=TransactionDraft(
                            TransactionType.INCOME, 80000, "Synthetic income", None, today
                        )
                    ),
                ),
            )
        )
        await financial.confirm(seed.id, seed.version)
        client = NaraRouterClient(NaraRouterSettings())
        result = await FinanceAgent(client, financial).respond(
            1, 1, "I spent $30 on groceries today."
        )
        if result.operation_id is None:
            raise RuntimeError("No pending proposal returned")
        operation = await financial.get_operation(result.operation_id)
        if len(operation.payload.changes) != 1:
            raise RuntimeError("Unexpected proposal count")
        draft = operation.payload.changes[0].draft
        if (
            draft is None
            or draft.type != TransactionType.EXPENSE
            or draft.amount_cents != 3000
            or draft.transaction_date != today
        ):
            raise RuntimeError("Unexpected synthetic expense interpretation")
        if (await financial.reconstruct()).balances.total_cents != 80000:
            raise RuntimeError("An unconfirmed proposal affected balances")
    finally:
        try:
            if client is not None:
                await client.close()
        finally:
            await database.close()


def main() -> int:
    configure_logging()
    workspace = Path.cwd().resolve()
    cache = (workspace / ".cache").resolve()
    if not cache.is_relative_to(workspace):
        raise RuntimeError("Temporary cache must remain inside the workspace")
    cache.mkdir(exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="phase3-smoke-", dir=cache) as folder:
            target = Path(folder).resolve()
            if not target.is_relative_to(cache):
                raise RuntimeError("Unexpected temporary workspace")
            url = "sqlite+aiosqlite:///" + (target / "synthetic.db").as_posix()
            config = Config("alembic.ini")
            config.attributes["database_url"] = url
            command.upgrade(config, "head")
            asyncio.run(verify(url))
    except Exception as error:
        logging.getLogger(__name__).error(
            "ai_request_failed", extra={"error_class": type(error).__name__}
        )
        print("FAIL: synthetic Phase 3 agent verification.")
        if isinstance(error, AIProtocolError):
            # These messages are fixed backend diagnostics, never SDK payloads.
            print(str(error))
        return 1
    print("PASS: live natural-language expense staged in EUR; confirmed balances unaffected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
