"""Explicit synthetic live verification; never opens the configured financial database."""

import asyncio
import logging
import tempfile
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.ai.agent import FinanceAgent
from app.ai.client import CloudflareClient
from app.config import CloudflareSettings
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
    client: CloudflareClient | None = None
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
        client = CloudflareClient(CloudflareSettings())
        cases = (
            ("I spent $30 on groceries today.", 3000),
            ("1.5 eating out in bakery", 150),
            ("I spent 1.5 eur eating out in bakery", 150),
            ("I paid 1.5 eur eating out", 150),
            ("Potrošio sam 1,5 € u pekari.", 150),
        )
        agent = FinanceAgent(client, financial)
        for index, (content, expected_cents) in enumerate(cases, 1):
            result = await agent.respond(index, index, content)
            if result.operation_id is None:
                raise AIProtocolError("No pending proposal returned")
            operation = await financial.get_operation(result.operation_id)
            if len(operation.payload.changes) != 1:
                raise AIProtocolError("Unexpected proposal count")
            draft = operation.payload.changes[0].draft
            if (
                draft is None
                or draft.type != TransactionType.EXPENSE
                or draft.amount_cents != expected_cents
                or draft.transaction_date != today
            ):
                raise AIProtocolError("Unexpected synthetic expense interpretation")
            if (await financial.reconstruct()).balances.total_cents != 80000:
                raise AIProtocolError("An unconfirmed proposal affected balances")
            print(f"PASS: synthetic expense case {index}; proposal only.", flush=True)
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
