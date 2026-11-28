"""Internal preparation/commit seam for the future authenticated callback adapter.

No AI or user-message handler may call confirm. Phase 2 will expose it exclusively
through authenticated Telegram inline callbacks using the disclosed operation version.
"""

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.domain.enums import OperationStatus, OperationType, TransactionType
from app.domain.exceptions import (
    OperationNotFoundError,
    SavingsAuthorizationRequired,
    StaleTransactionError,
)
from app.domain.models import ReplayResult, Transaction
from app.services.contracts import (
    AuthorizationPreview,
    CommitOutcome,
    FinancialEffects,
    FundingPreview,
    LedgerSnapshot,
    MutationBatch,
    OperationPreview,
    PendingOperation,
)
from app.services.replay import replay
from app.services.repositories import FinanceRepository
from app.services.scheduled import AnalyticsSnapshot

LOCAL_TIMEZONE = ZoneInfo("Europe/Podgorica")


class FinancialService:
    def __init__(
        self,
        unit_of_work: Callable[[], AbstractAsyncContextManager[FinanceRepository]],
        write_lock: asyncio.Lock,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        *,
        default_language: str = "en",
    ) -> None:
        self.unit_of_work = unit_of_work
        self.write_lock = write_lock
        self.clock = clock
        self.default_language = default_language

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("The service clock must return an aware UTC timestamp")
        return value.astimezone(UTC)

    async def _tracking_date(self, repo: FinanceRepository, now: datetime) -> date:
        started = await repo.setting("tracking_started_at")
        if started is None:
            started = now.isoformat()
            for key, value in {
                "tracking_started_at": started,
                "financial_revision": "0",
                "preferred_language": self.default_language,
                "active_edit_operation": "",
                "last_startup_at": now.isoformat(),
            }.items():
                await repo.set_setting(key, value)
        return datetime.fromisoformat(started).astimezone(LOCAL_TIMEZONE).date()

    async def _revision(self, repo: FinanceRepository) -> int:
        return int(await repo.setting("financial_revision") or "0")

    async def _reconstruct(self, repo: FinanceRepository, now: datetime) -> ReplayResult:
        tracking_date = await self._tracking_date(repo, now)
        result = replay(
            await repo.transactions(),
            tracking_date=tracking_date,
            as_of=now.astimezone(LOCAL_TIMEZONE).date(),
        )
        if result.authorization_increases:
            raise SavingsAuthorizationRequired(
                "The confirmed ledger contains unauthorized savings use."
            )
        if await repo.closings() != result.closings:
            await repo.set_closings(result.closings, now)
            await repo.set_setting("financial_revision", str(await self._revision(repo) + 1))
        return result

    async def reconstruct(self) -> ReplayResult:
        """Initialize/recover all boundaries; safe to repeat and sends no notifications."""
        async with self.write_lock, self.unit_of_work() as repo:
            return await self._reconstruct(repo, self._now())

    async def snapshot(self) -> LedgerSnapshot:
        async with self.write_lock, self.unit_of_work() as repo:
            now = self._now()
            result = await self._reconstruct(repo, now)
            return LedgerSnapshot(
                now.astimezone(LOCAL_TIMEZONE).date(), result.balances, await repo.transactions()
            )

    async def _analytics_in(self, repo: FinanceRepository, now: datetime) -> AnalyticsSnapshot:
        result = await self._reconstruct(repo, now)
        started = await repo.setting("tracking_started_at")
        assert started is not None
        return AnalyticsSnapshot(
            now,
            datetime.fromisoformat(started),
            await repo.setting("preferred_language") or self.default_language,
            result.balances,
            await repo.transactions(),
            result.closings,
        )

    async def analytics_snapshot(self) -> AnalyticsSnapshot:
        async with self.write_lock, self.unit_of_work() as repo:
            return await self._analytics_in(repo, self._now())

    @staticmethod
    def _check_message(operation: PendingOperation, message_id: int | None) -> None:
        if message_id is not None and operation.message_id != message_id:
            raise StaleTransactionError("This button does not belong to the saved confirmation.")

    async def _candidate(
        self, repo: FinanceRepository, payload: MutationBatch, now: datetime
    ) -> tuple[tuple[Transaction, ...], ReplayResult, OperationPreview]:
        ledger = {item.id: item for item in await repo.transactions()}
        next_id = await repo.next_transaction_id()
        new_references: dict[int, str] = {}
        affected: set[int] = set()
        for index, change in enumerate(payload.changes):
            kind = change.operation_type or payload.operation_type
            if kind == OperationType.CREATE:
                assert change.draft is not None
                ledger[next_id] = Transaction(next_id, change.draft)
                new_references[next_id] = f"new:{index}"
                affected.add(next_id)
                next_id += 1
            else:
                assert change.transaction_id is not None
                item = ledger.get(change.transaction_id)
                if item is None or item.version != change.expected_version:
                    raise StaleTransactionError("A target record changed; prepare a new operation.")
                affected.add(item.id)
                if kind == OperationType.DELETE:
                    del ledger[item.id]
                else:
                    assert change.draft is not None
                    authorization = (
                        min(item.savings_authorized_cents, change.draft.amount_cents)
                        if change.draft.type == TransactionType.EXPENSE
                        else 0
                    )
                    ledger[item.id] = Transaction(
                        item.id, change.draft, authorization, item.version + 1
                    )
        transactions = tuple(sorted(ledger.values(), key=lambda item: item.id))
        result = replay(
            transactions,
            tracking_date=await self._tracking_date(repo, now),
            as_of=now.astimezone(LOCAL_TIMEZONE).date(),
        )
        increases = {item.transaction_id for item in result.authorization_increases}

        def reference(record_id: int) -> str:
            return new_references.get(record_id, f"transaction:{record_id}")

        effects = FinancialEffects(
            balances=result.balances,
            closings=result.closings,
            funding=tuple(
                FundingPreview(
                    reference=reference(item.transaction_id),
                    available_cents=item.available_cents,
                    savings_cents=item.savings_cents,
                )
                for item in result.funding
                if item.transaction_id in affected | increases
            ),
            authorizations=tuple(
                AuthorizationPreview(
                    reference=reference(item.transaction_id),
                    previous_cents=item.previous_cents,
                    required_cents=item.required_cents,
                )
                for item in result.authorization_increases
            ),
        )
        return (
            transactions,
            result,
            OperationPreview(financial_revision=await self._revision(repo), effects=effects),
        )

    async def prepare(
        self, payload: MutationBatch, *, source_update_id: int | None = None
    ) -> PendingOperation:
        async with self.write_lock, self.unit_of_work() as repo:
            now = self._now()
            if source_update_id is not None:
                previous = await repo.operation_for_update(source_update_id)
                if previous is not None:
                    return previous
                if await repo.update_processed(source_update_id):
                    raise StaleTransactionError("This Telegram update has already been processed.")
            await self._reconstruct(repo, now)
            _, _, preview = await self._candidate(repo, payload, now)
            operation = PendingOperation(
                id=uuid4().hex[:20],
                payload=payload,
                status=OperationStatus.PENDING,
                version=1,
                preview=preview,
                created_at=now,
                expires_at=now + timedelta(hours=24),
                source_update_id=source_update_id,
            )
            await repo.save_operation(operation)
            if source_update_id is not None:
                await repo.mark_update_processed(source_update_id, now, operation.id)
            return operation

    async def _clear_edit(self, repo: FinanceRepository, operation_id: str) -> None:
        if await repo.setting("active_edit_operation") == operation_id:
            await repo.set_setting("active_edit_operation", "")

    async def confirm(
        self,
        operation_id: str,
        version: int,
        *,
        authorize_savings: bool = False,
        message_id: int | None = None,
    ) -> CommitOutcome:
        """Internal seam only; caller must authenticate a Telegram inline callback."""
        if type(version) is not int or version < 1:
            raise StaleTransactionError("Invalid operation version.")
        async with self.write_lock, self.unit_of_work() as repo:
            now = self._now()
            await self._reconstruct(repo, now)
            operation = await repo.operation(operation_id)
            if operation is None:
                raise OperationNotFoundError("Pending operation not found.")
            self._check_message(operation, message_id)
            if operation.status == OperationStatus.CONFIRMED:
                return CommitOutcome("already_confirmed", operation)
            if operation.status == OperationStatus.CANCELLED:
                return CommitOutcome("cancelled", operation)
            if operation.status == OperationStatus.EXPIRED or now >= operation.expires_at:
                operation = replace(
                    operation, status=OperationStatus.EXPIRED, presented_version=None
                )
                await repo.save_operation(operation)
                await self._clear_edit(repo, operation.id)
                return CommitOutcome("expired", operation)
            if version != operation.version:
                return CommitOutcome("stale", operation)
            if message_id is not None and operation.presented_version != version:
                raise StaleTransactionError("Review the displayed confirmation before committing.")
            transactions, result, preview = await self._candidate(repo, operation.payload, now)
            if preview.effects != operation.preview.effects:
                operation = replace(operation, version=operation.version + 1, preview=preview)
                await repo.save_operation(operation)
                return CommitOutcome("refreshed", operation)
            if result.authorization_increases and authorize_savings is not True:
                raise SavingsAuthorizationRequired(
                    "Explicit permission for disclosed savings use is required."
                )
            authorizations = {
                item.transaction_id: item.required_cents for item in result.authorization_increases
            }
            # Authorization updates invalidate any other pending edit of that record.
            original = {item.id: item for item in await repo.transactions()}
            authorized = tuple(
                replace(
                    item,
                    savings_authorized_cents=authorizations[item.id],
                    version=max(item.version, original[item.id].version + 1)
                    if item.id in original
                    else item.version,
                )
                if item.id in authorizations
                else item
                for item in transactions
            )
            await repo.set_transactions(authorized, now)
            await repo.set_closings(result.closings, now)
            await repo.set_setting("financial_revision", str(await self._revision(repo) + 1))
            operation = replace(
                operation,
                status=OperationStatus.CONFIRMED,
                confirmed_at=now,
                preview=preview,
                presented_version=None,
            )
            await repo.save_operation(operation)
            await self._clear_edit(repo, operation.id)
            return CommitOutcome("confirmed", operation)

    async def cancel(
        self, operation_id: str, version: int, *, message_id: int | None = None
    ) -> PendingOperation:
        async with self.write_lock, self.unit_of_work() as repo:
            operation = await repo.operation(operation_id)
            if operation is None:
                raise OperationNotFoundError("Pending operation not found.")
            self._check_message(operation, message_id)
            if operation.status == OperationStatus.PENDING and operation.version == version:
                status = (
                    OperationStatus.EXPIRED
                    if self._now() >= operation.expires_at
                    else OperationStatus.CANCELLED
                )
                operation = replace(operation, status=status, presented_version=None)
                await repo.save_operation(operation)
                await self._clear_edit(repo, operation.id)
            return operation
