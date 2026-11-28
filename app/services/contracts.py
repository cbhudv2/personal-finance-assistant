"""Validated persisted operation contracts, independent of transport adapters."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.enums import Category, OperationStatus, OperationType, TransactionType
from app.domain.models import Balances, MonthlyClosing, Transaction, TransactionDraft


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Change(StrictModel):
    operation_type: OperationType | None = None
    transaction_id: int | None = Field(default=None, gt=0)
    expected_version: int | None = Field(default=None, gt=0)
    draft: TransactionDraft | None = None


class MutationBatch(StrictModel):
    operation_type: OperationType
    changes: tuple[Change, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def valid_changes(self) -> Self:
        ids: list[int] = []
        for change in self.changes:
            kind = change.operation_type or self.operation_type
            creating = kind == OperationType.CREATE
            deleting = kind == OperationType.DELETE
            if creating != (change.transaction_id is None and change.expected_version is None):
                raise ValueError("Creates require drafts; update/delete require IDs and versions.")
            if not creating and (change.transaction_id is None or change.expected_version is None):
                raise ValueError("Both transaction ID and version are required.")
            if deleting != (change.draft is None):
                raise ValueError("Create/update require drafts; deletes must not contain drafts.")
            if change.transaction_id is not None:
                ids.append(change.transaction_id)
        if len(ids) != len(set(ids)):
            raise ValueError("A batch cannot change the same record twice.")
        return self


class FundingPreview(StrictModel):
    reference: str
    available_cents: int
    savings_cents: int


class AuthorizationPreview(StrictModel):
    reference: str
    previous_cents: int
    required_cents: int


class FinancialEffects(StrictModel):
    balances: Balances
    closings: tuple[MonthlyClosing, ...]
    funding: tuple[FundingPreview, ...]
    authorizations: tuple[AuthorizationPreview, ...]


class OperationPreview(StrictModel):
    financial_revision: int
    effects: FinancialEffects


@dataclass(frozen=True)
class PendingOperation:
    id: str
    payload: MutationBatch
    status: OperationStatus
    version: int
    preview: OperationPreview
    created_at: datetime
    expires_at: datetime
    source_update_id: int | None = None
    message_id: int | None = None
    confirmed_at: datetime | None = None
    presented_version: int | None = None


@dataclass(frozen=True)
class CommitOutcome:
    status: Literal["confirmed", "already_confirmed", "refreshed", "expired", "cancelled", "stale"]
    operation: PendingOperation


class DraftPatch(StrictModel):
    transaction_index: int = Field(ge=0)
    amount_cents: int | None = Field(default=None, gt=0)
    description: str | None = Field(default=None, min_length=1)
    category: Category | None = None
    transaction_date: date | None = None
    type: TransactionType | None = None

    @model_validator(mode="after")
    def valid_patch(self) -> Self:
        changed = self.model_fields_set - {"transaction_index"}
        if not changed or any(getattr(self, key) is None for key in changed - {"category"}):
            raise ValueError("Supply at least one non-null edit; only category may be null.")
        return self


@dataclass(frozen=True)
class LedgerSnapshot:
    today: date
    balances: Balances
    transactions: tuple[Transaction, ...]


@dataclass(frozen=True)
class ConfirmationView:
    operation: PendingOperation
    originals: tuple[Transaction, ...]
    affected_transactions: tuple[Transaction, ...] = ()


@dataclass(frozen=True)
class ChatEntry:
    id: int
    role: str
    content: str
    language: str | None
    telegram_message_id: int | None


@dataclass(frozen=True)
class IncomingContext:
    current: ChatEntry
    history: tuple[ChatEntry, ...]
    processed: bool
    operation_id: str | None
