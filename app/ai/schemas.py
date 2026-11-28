"""Strict native function schemas. No commit, SQL, savings-consent or exclusion inputs."""

from datetime import date
from typing import Literal, Self

from pydantic import Field, model_validator

from app.domain.enums import Category, TransactionType
from app.domain.models import TransactionDraft
from app.domain.money import MAX_CENTS
from app.services.contracts import DraftPatch, StrictModel
from app.services.intelligence_contracts import ComparePeriods, PurchaseForecast, SpendingInsights
from app.services.queries import SearchQuery, SummaryQuery


class EmptyArguments(StrictModel):
    pass


class ProposedTransaction(StrictModel):
    type: TransactionType
    amount_cents: int = Field(gt=0, le=MAX_CENTS)
    description: str = Field(min_length=1)
    category: Category | None = None
    transaction_date: date | None = None

    @model_validator(mode="after")
    def valid_category(self) -> Self:
        self.to_draft(self.transaction_date or date(2000, 1, 1))
        return self

    def to_draft(self, today: date) -> TransactionDraft:
        return TransactionDraft(
            self.type,
            self.amount_cents,
            self.description,
            self.category,
            self.transaction_date or today,
        )


class PrepareTransactions(StrictModel):
    transactions: tuple[ProposedTransaction, ...] = Field(min_length=1)


class TransactionEdits(StrictModel):
    type: TransactionType | None = None
    amount_cents: int | None = Field(default=None, gt=0, le=MAX_CENTS)
    description: str | None = Field(default=None, min_length=1)
    category: Category | None = None
    transaction_date: date | None = None

    @model_validator(mode="after")
    def valid_fields(self) -> Self:
        changed = self.model_fields_set
        if not changed or any(getattr(self, key) is None for key in changed - {"category"}):
            raise ValueError("Provide at least one non-null edit; only category may be null.")
        return self


class PrepareUpdate(StrictModel):
    transaction_id: int = Field(gt=0)
    changes: TransactionEdits


class PrepareDelete(StrictModel):
    transaction_ids: tuple[int, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def valid_ids(self) -> Self:
        if any(value <= 0 for value in self.transaction_ids) or len(
            set(self.transaction_ids)
        ) != len(self.transaction_ids):
            raise ValueError("Transaction IDs must be distinct positive integers.")
        return self


class RevisePending(StrictModel):
    operation_id: str = Field(pattern=r"^[a-f0-9]{20}$")
    changes: tuple[DraftPatch, ...] = Field(min_length=1)


class FinalReply(StrictModel):
    answer_kind: Literal["answer", "clarification", "help", "proposal"]
    reply: str = Field(min_length=1)
    language: str = Field(pattern=r"^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*$")
    evidence: tuple[str, ...] = ()


ARGUMENT_SCHEMAS: dict[str, type[StrictModel]] = {
    "prepare_transactions": PrepareTransactions,
    "search_transactions": SearchQuery,
    "prepare_transaction_update": PrepareUpdate,
    "prepare_transaction_delete": PrepareDelete,
    "revise_pending_operation": RevisePending,
    "get_balance": EmptyArguments,
    "get_financial_summary": SummaryQuery,
    "compare_periods": ComparePeriods,
    "estimate_purchase_affordability": PurchaseForecast,
    "get_spending_insights": SpendingInsights,
}
