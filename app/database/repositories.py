from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from app.database.models import (
    AppSettingRow,
    ChatMessageRow,
    MonthlyClosingRow,
    PendingOperationRow,
    ProcessedUpdateRow,
    ScheduledJobRow,
    TransactionRow,
)
from app.domain.enums import Category, OperationStatus, TransactionType
from app.domain.models import MonthlyClosing, Transaction, TransactionDraft
from app.services.contracts import ChatEntry, MutationBatch, OperationPreview, PendingOperation
from app.services.queries import SearchQuery, SearchResult, TransactionFilter
from app.services.replay import next_month
from app.services.scheduled import JobPayload, JobStatus, JobType, ScheduledExecution


def utc(value: datetime) -> datetime:
    # SQLite stores UTC timestamps without an offset; restore it at the boundary.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def transaction_from_row(row: TransactionRow) -> Transaction:
    return Transaction(
        id=row.id,
        draft=TransactionDraft(
            type=TransactionType(row.type),
            amount_cents=row.amount_cents,
            description=row.description,
            category=Category(row.category) if row.category else None,
            transaction_date=row.transaction_date,
            exclude_from_forecast=row.exclude_from_forecast,
        ),
        savings_authorized_cents=row.savings_authorized_cents,
        version=row.version,
        created_at=utc(row.created_at),
        updated_at=utc(row.updated_at),
    )


def operation_from_row(row: PendingOperationRow) -> PendingOperation:
    payload = MutationBatch.model_validate_json(row.payload_json)
    if payload.operation_type.value != row.operation_type:
        raise ValueError("Stored operation type does not match validated payload")
    return PendingOperation(
        id=row.id,
        payload=payload,
        status=OperationStatus(row.status),
        version=row.version,
        preview=OperationPreview.model_validate_json(row.funding_preview_json),
        created_at=utc(row.created_at),
        expires_at=utc(row.expires_at),
        source_update_id=row.source_update_id,
        message_id=row.message_id,
        confirmed_at=utc(row.confirmed_at) if row.confirmed_at else None,
        presented_version=row.presented_version,
    )


class SqliteFinanceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _execution(row: ScheduledJobRow) -> ScheduledExecution:
        return ScheduledExecution(
            JobType(row.job_type),
            row.period_key,
            JobStatus(row.status),
            utc(row.executed_at) if row.executed_at else None,
            utc(row.notified_at) if row.notified_at else None,
            JobPayload.model_validate_json(row.payload_json) if row.payload_json else None,
            row.delivery_cursor,
        )

    async def execution(self, job_type: JobType, period_key: str) -> ScheduledExecution | None:
        row = await self.session.scalar(
            select(ScheduledJobRow).where(
                ScheduledJobRow.job_type == job_type.value, ScheduledJobRow.period_key == period_key
            )
        )
        return self._execution(row) if row else None

    async def executions(self, job_type: JobType) -> tuple[ScheduledExecution, ...]:
        rows = await self.session.scalars(
            select(ScheduledJobRow)
            .where(ScheduledJobRow.job_type == job_type.value)
            .order_by(ScheduledJobRow.period_key)
        )
        return tuple(self._execution(row) for row in rows)

    async def save_execution(self, execution: ScheduledExecution) -> None:
        row = await self.session.scalar(
            select(ScheduledJobRow).where(
                ScheduledJobRow.job_type == execution.job_type.value,
                ScheduledJobRow.period_key == execution.period_key,
            )
        )
        if row is None:
            row = ScheduledJobRow(
                job_type=execution.job_type.value, period_key=execution.period_key
            )
            self.session.add(row)
        row.status = execution.status.value
        row.executed_at = execution.executed_at
        row.notified_at = execution.notified_at
        row.payload_json = execution.payload.model_dump_json() if execution.payload else None
        row.delivery_cursor = execution.delivery_cursor

    async def transactions(self) -> tuple[Transaction, ...]:
        rows = await self.session.scalars(select(TransactionRow).order_by(TransactionRow.id))
        return tuple(transaction_from_row(row) for row in rows)

    async def next_transaction_id(self) -> int:
        value = await self.session.scalar(
            text("SELECT seq FROM sqlite_sequence WHERE name = :table"), {"table": "transactions"}
        )
        return int(value or 0) + 1

    async def set_transactions(self, transactions: tuple[Transaction, ...], now: datetime) -> None:
        rows = {row.id: row for row in await self.session.scalars(select(TransactionRow))}
        desired_ids = {item.id for item in transactions}
        for record_id, existing_row in rows.items():
            if record_id not in desired_ids:
                await self.session.delete(existing_row)
        for item in transactions:
            row = rows.get(item.id)
            if row is not None and transaction_from_row(row) == item:
                continue
            if row is None:
                row = TransactionRow(id=item.id, created_at=now)
                self.session.add(row)
            row.type = item.draft.type.value
            row.amount_cents = item.draft.amount_cents
            row.description = item.draft.description
            row.category = item.draft.category.value if item.draft.category else None
            row.transaction_date = item.draft.transaction_date
            row.exclude_from_forecast = item.draft.exclude_from_forecast
            row.savings_authorized_cents = item.savings_authorized_cents
            row.version = item.version
            row.updated_at = now
        await self.session.flush()

    async def setting(self, key: str) -> str | None:
        row = await self.session.get(AppSettingRow, key)
        return row.value if row else None

    async def set_setting(self, key: str, value: str) -> None:
        row = await self.session.get(AppSettingRow, key)
        if row is None:
            self.session.add(AppSettingRow(key=key, value=value))
        else:
            row.value = value

    async def closings(self) -> tuple[MonthlyClosing, ...]:
        rows = await self.session.scalars(
            select(MonthlyClosingRow).order_by(MonthlyClosingRow.month)
        )
        return tuple(
            MonthlyClosing(
                row.month,
                row.transferred_cents,
                row.opening_savings_cents,
                row.closing_savings_cents,
            )
            for row in rows
        )

    async def set_closings(self, closings: tuple[MonthlyClosing, ...], now: datetime) -> None:
        rows = {row.month: row for row in await self.session.scalars(select(MonthlyClosingRow))}
        for month, existing_row in rows.items():
            if month not in {item.month for item in closings}:
                await self.session.delete(existing_row)
        for closing in closings:
            row = rows.get(closing.month)
            if row is not None and (
                row.transferred_cents,
                row.opening_savings_cents,
                row.closing_savings_cents,
            ) == (
                closing.transferred_cents,
                closing.opening_savings_cents,
                closing.closing_savings_cents,
            ):
                continue
            if row is None:
                boundary = next_month(date.fromisoformat(closing.month + "-01"))
                closed_at = datetime.combine(
                    boundary, datetime.min.time(), ZoneInfo("Europe/Podgorica")
                )
                row = MonthlyClosingRow(month=closing.month, closed_at=closed_at.astimezone(UTC))
                self.session.add(row)
            row.transferred_cents = closing.transferred_cents
            row.opening_savings_cents = closing.opening_savings_cents
            row.closing_savings_cents = closing.closing_savings_cents
            row.updated_at = now

    async def operation(self, operation_id: str) -> PendingOperation | None:
        row = await self.session.get(PendingOperationRow, operation_id)
        return operation_from_row(row) if row else None

    async def operation_for_update(self, update_id: int) -> PendingOperation | None:
        row = await self.session.scalar(
            select(PendingOperationRow).where(PendingOperationRow.source_update_id == update_id)
        )
        return operation_from_row(row) if row else None

    async def save_operation(self, operation: PendingOperation) -> None:
        row = await self.session.get(PendingOperationRow, operation.id)
        if row is None:
            row = PendingOperationRow(id=operation.id)
            self.session.add(row)
        row.operation_type = operation.payload.operation_type.value
        row.payload_json = operation.payload.model_dump_json()
        row.status = operation.status.value
        row.version = operation.version
        row.message_id = operation.message_id
        row.source_update_id = operation.source_update_id
        row.funding_preview_json = operation.preview.model_dump_json()
        row.created_at = operation.created_at
        row.expires_at = operation.expires_at
        row.confirmed_at = operation.confirmed_at
        row.presented_version = operation.presented_version

    async def operations(self) -> tuple[PendingOperation, ...]:
        rows = await self.session.scalars(
            select(PendingOperationRow).order_by(PendingOperationRow.created_at)
        )
        return tuple(operation_from_row(row) for row in rows)

    async def add_chat_message(
        self,
        role: str,
        content: str,
        language: str,
        message_id: int | None,
        now: datetime,
        source_update_id: int | None = None,
    ) -> int:
        row = ChatMessageRow(
            role=role,
            content=content,
            language=language,
            telegram_message_id=message_id,
            created_at=now,
            source_update_id=source_update_id,
        )
        self.session.add(row)
        await self.session.flush()
        return row.id

    async def update_processed(self, update_id: int) -> bool:
        return await self.session.get(ProcessedUpdateRow, update_id) is not None

    async def mark_update_processed(
        self, update_id: int, now: datetime, operation_id: str | None = None
    ) -> None:
        self.session.add(
            ProcessedUpdateRow(update_id=update_id, processed_at=now, operation_id=operation_id)
        )

    async def processed_operation(self, update_id: int) -> str | None:
        row = await self.session.get(ProcessedUpdateRow, update_id)
        return row.operation_id if row else None

    @staticmethod
    def _chat(row: ChatMessageRow) -> ChatEntry:
        return ChatEntry(row.id, row.role, row.content, row.language, row.telegram_message_id)

    async def chat_for_update(self, update_id: int) -> ChatEntry | None:
        row = await self.session.scalar(
            select(ChatMessageRow).where(ChatMessageRow.source_update_id == update_id)
        )
        return self._chat(row) if row else None

    async def chat_history(self, before_id: int, limit: int) -> tuple[ChatEntry, ...]:
        rows = await self.session.scalars(
            select(ChatMessageRow)
            .where(ChatMessageRow.id < before_id)
            .order_by(ChatMessageRow.id.desc())
            .limit(limit)
        )
        return tuple(reversed([self._chat(row) for row in rows]))

    async def set_chat_language(self, update_id: int, language: str) -> None:
        row = await self.session.scalar(
            select(ChatMessageRow).where(ChatMessageRow.source_update_id == update_id)
        )
        if row:
            row.language = language

    @staticmethod
    def _filtered(query: TransactionFilter) -> Select[TransactionRow]:
        statement = select(TransactionRow)
        if query.transaction_id is not None:
            statement = statement.where(TransactionRow.id == query.transaction_id)
        if query.start_date is not None:
            statement = statement.where(TransactionRow.transaction_date >= query.start_date)
        if query.end_date is not None:
            statement = statement.where(TransactionRow.transaction_date <= query.end_date)
        if query.type is not None:
            statement = statement.where(TransactionRow.type == query.type.value)
        if query.category is not None:
            statement = statement.where(TransactionRow.category == query.category.value)
        if query.description_query is not None:
            statement = statement.where(
                TransactionRow.description.contains(query.description_query, autoescape=True)
            )
        return statement

    async def filtered_transactions(self, query: TransactionFilter) -> tuple[Transaction, ...]:
        rows = await self.session.scalars(self._filtered(query).order_by(TransactionRow.id))
        return tuple(transaction_from_row(row) for row in rows)

    async def search_transactions(self, query: SearchQuery) -> SearchResult:
        statement = self._filtered(query)
        total = await self.session.scalar(select(func.count()).select_from(statement.subquery()))
        column = {
            "transaction_date": TransactionRow.transaction_date,
            "amount_cents": TransactionRow.amount_cents,
            "created_at": TransactionRow.created_at,
        }[query.sort_by]
        order = column.asc() if query.sort_order == "asc" else column.desc()
        rows = await self.session.scalars(
            statement.order_by(order, TransactionRow.id.desc())
            .limit(query.limit)
            .offset(query.offset)
        )
        return SearchResult(tuple(transaction_from_row(row) for row in rows), int(total or 0))
