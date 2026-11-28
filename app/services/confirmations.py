"""Durable pending workflow; no Telegram or AI imports."""

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from app.domain.enums import OperationStatus, TransactionType
from app.domain.exceptions import FinanceError, OperationNotFoundError, StaleTransactionError
from app.services.contracts import (
    ConfirmationView,
    DraftPatch,
    MutationBatch,
    OperationPreview,
    PendingOperation,
)
from app.services.repositories import FinanceRepository
from app.services.revisions import patch_payload
from app.services.transactions import FinancialService


class ConfirmationService(FinancialService):
    async def preview(self, payload: MutationBatch) -> OperationPreview:
        async with self.write_lock, self.unit_of_work() as repo:
            now = self._now()
            await self._reconstruct(repo, now)
            _, _, preview = await self._candidate(repo, payload, now)
            return preview

    async def finalize_ai(
        self,
        payload: MutationBatch,
        update_id: int,
        language: str,
        revision: tuple[str, int] | None = None,
    ) -> PendingOperation:
        """Persist one completed request, its operation receipt and language atomically."""
        async with self.write_lock, self.unit_of_work() as repo:
            if await repo.update_processed(update_id):
                operation_id = await repo.processed_operation(update_id)
                existing = await repo.operation(operation_id) if operation_id else None
                if existing is None:
                    raise StaleTransactionError("This request has already been processed.")
                return existing
            now = self._now()
            await self._reconstruct(repo, now)
            if revision is None:
                operation = PendingOperation(
                    id=uuid4().hex[:20],
                    payload=payload,
                    status=OperationStatus.PENDING,
                    version=1,
                    preview=await self._preview_in(repo, payload),
                    created_at=now,
                    expires_at=now + timedelta(hours=24),
                    source_update_id=update_id,
                )
            else:
                operation = await self._pending(repo, revision[0], revision[1])
                if await repo.setting("active_edit_operation") != operation.id:
                    raise StaleTransactionError("Select this operation for editing first.")
                original_keys = [
                    (c.operation_type, c.transaction_id, c.expected_version)
                    for c in operation.payload.changes
                ]
                revised_keys = [
                    (c.operation_type, c.transaction_id, c.expected_version)
                    for c in payload.changes
                ]
                if (
                    original_keys != revised_keys
                    or payload.operation_type != operation.payload.operation_type
                ):
                    raise StaleTransactionError("Revision must retain the original batch targets.")
                operation = replace(
                    operation,
                    payload=payload,
                    version=operation.version + 1,
                    preview=await self._preview_in(repo, payload),
                )
            await repo.save_operation(operation)
            await repo.mark_update_processed(update_id, now, operation.id)
            await repo.set_setting("preferred_language", language)
            await repo.set_chat_language(update_id, language)
            return operation

    async def _preview_in(
        self, repo: FinanceRepository, payload: MutationBatch
    ) -> OperationPreview:
        _, _, preview = await self._candidate(repo, payload, self._now())
        return preview

    async def _pending(
        self,
        repo: FinanceRepository,
        operation_id: str,
        version: int | None = None,
        message_id: int | None = None,
    ) -> PendingOperation:
        operation = await repo.operation(operation_id)
        if operation is None:
            raise OperationNotFoundError("Pending operation not found.")
        self._check_message(operation, message_id)
        if operation.status != OperationStatus.PENDING or self._now() >= operation.expires_at:
            raise StaleTransactionError("This operation is no longer pending.")
        if version is not None and (type(version) is not int or version != operation.version):
            raise StaleTransactionError("This confirmation version is stale.")
        if message_id is not None and operation.presented_version != version:
            raise StaleTransactionError("This confirmation has not been presented.")
        return operation

    async def get_operation(self, operation_id: str) -> PendingOperation:
        async with self.write_lock, self.unit_of_work() as repo:
            operation = await repo.operation(operation_id)
            if operation is None:
                raise OperationNotFoundError("Pending operation not found.")
            return operation

    async def view(self, operation_id: str) -> ConfirmationView:
        async with self.write_lock, self.unit_of_work() as repo:
            operation = await repo.operation(operation_id)
            if operation is None:
                raise OperationNotFoundError("Pending operation not found.")
            if operation.status != OperationStatus.PENDING:
                return ConfirmationView(operation, ())
            ledger = {item.id: item for item in await repo.transactions()}
            originals = []
            for change in operation.payload.changes:
                if change.transaction_id is not None:
                    item = ledger.get(change.transaction_id)
                    if item is None or item.version != change.expected_version:
                        raise StaleTransactionError(
                            "A target record changed; prepare a new operation."
                        )
                    originals.append(item)
            affected = []
            for authorization in operation.preview.effects.authorizations:
                if authorization.reference.startswith("transaction:"):
                    item = ledger.get(int(authorization.reference.split(":")[1]))
                    if item is None:
                        raise StaleTransactionError("An affected record changed; prepare again.")
                    affected.append(item)
            return ConfirmationView(operation, tuple(originals), tuple(affected))

    async def attach_message(
        self, operation_id: str, version: int, message_id: int
    ) -> PendingOperation:
        async with self.write_lock, self.unit_of_work() as repo:
            operation = await self._pending(repo, operation_id, version)
            if operation.message_id is not None and operation.message_id != message_id:
                raise StaleTransactionError("A confirmation message is already attached.")
            operation = replace(operation, message_id=message_id)
            await repo.save_operation(operation)
            return operation

    async def begin_edit(
        self, operation_id: str, version: int, message_id: int
    ) -> PendingOperation:
        async with self.write_lock, self.unit_of_work() as repo:
            operation = await self._pending(repo, operation_id, version, message_id)
            await repo.set_setting("active_edit_operation", operation.id)
            return operation

    async def mark_presented(self, operation_id: str, version: int, message_id: int) -> None:
        async with self.write_lock, self.unit_of_work() as repo:
            operation = await self._pending(repo, operation_id, version)
            self._check_message(operation, message_id)
            await repo.save_operation(replace(operation, presented_version=version))

    async def active_edit(self) -> PendingOperation | None:
        await self.expire_pending()
        async with self.write_lock, self.unit_of_work() as repo:
            operation_id = await repo.setting("active_edit_operation")
            operation = await repo.operation(operation_id) if operation_id else None
            if operation is None or operation.status != OperationStatus.PENDING:
                await repo.set_setting("active_edit_operation", "")
                return None
            return operation

    async def revise(
        self, operation_id: str, version: int, patches: tuple[DraftPatch, ...]
    ) -> PendingOperation:
        async with self.write_lock, self.unit_of_work() as repo:
            operation = await self._pending(repo, operation_id, version)
            if await repo.setting("active_edit_operation") != operation.id:
                raise StaleTransactionError("Select this operation for editing first.")
            payload = patch_payload(operation.payload, patches)
            _, _, preview = await self._candidate(repo, payload, self._now())
            operation = replace(
                operation, payload=payload, preview=preview, version=operation.version + 1
            )
            await repo.save_operation(operation)
            return operation

    async def toggle_forecast(
        self, operation_id: str, version: int, index: int, message_id: int
    ) -> PendingOperation:
        async with self.write_lock, self.unit_of_work() as repo:
            operation = await self._pending(repo, operation_id, version, message_id)
            changes = list(operation.payload.changes)
            if not 0 <= index < len(changes):
                raise FinanceError("Invalid transaction index.")
            draft = changes[index].draft
            if (
                draft is None
                or draft.type != TransactionType.EXPENSE
                or draft.amount_cents <= 15000
            ):
                raise FinanceError("Only expenses above EUR 150 are eligible.")
            changes[index] = changes[index].model_copy(
                update={
                    "draft": replace(draft, exclude_from_forecast=not draft.exclude_from_forecast)
                }
            )
            payload = operation.payload.model_copy(update={"changes": tuple(changes)})
            _, _, preview = await self._candidate(repo, payload, self._now())
            operation = replace(
                operation, payload=payload, preview=preview, version=operation.version + 1
            )
            await repo.save_operation(operation)
            return operation

    async def expire_pending(self) -> tuple[PendingOperation, ...]:
        async with self.write_lock, self.unit_of_work() as repo:
            result = []
            for operation in await repo.operations():
                if (
                    operation.status == OperationStatus.PENDING
                    and self._now() >= operation.expires_at
                ):
                    operation = replace(
                        operation, status=OperationStatus.EXPIRED, presented_version=None
                    )
                    await repo.save_operation(operation)
                    await self._clear_edit(repo, operation.id)
                    result.append(operation)
            return tuple(result)

    async def terminal_messages(self) -> tuple[PendingOperation, ...]:
        async with self.write_lock, self.unit_of_work() as repo:
            return tuple(
                op
                for op in await repo.operations()
                if op.status != OperationStatus.PENDING
                and op.message_id is not None
                and op.presented_version != op.version
            )

    async def pending_messages(self) -> tuple[PendingOperation, ...]:
        async with self.write_lock, self.unit_of_work() as repo:
            return tuple(
                op
                for op in await repo.operations()
                if op.status == OperationStatus.PENDING
                and op.message_id is not None
                and op.presented_version != op.version
            )

    async def mark_terminal_presented(self, operation_id: str, message_id: int) -> None:
        async with self.write_lock, self.unit_of_work() as repo:
            operation = await repo.operation(operation_id)
            if operation is None or operation.status == OperationStatus.PENDING:
                raise StaleTransactionError("Operation is not complete.")
            self._check_message(operation, message_id)
            await repo.save_operation(replace(operation, presented_version=operation.version))
