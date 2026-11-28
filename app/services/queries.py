"""Bounded query contracts and deterministic aggregates over confirmed records."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, model_validator

from app.domain.enums import Category, TransactionType
from app.domain.models import Transaction
from app.services.contracts import StrictModel
from app.services.transactions import LOCAL_TIMEZONE, FinancialService


class TransactionFilter(StrictModel):
    transaction_id: int | None = Field(default=None, gt=0)
    start_date: date | None = None
    end_date: date | None = None
    type: TransactionType | None = None
    category: Category | None = None
    description_query: str | None = Field(default=None, min_length=1, max_length=512)

    @model_validator(mode="after")
    def ordered_dates(self) -> Self:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("Start date must not follow end date.")
        return self


class SearchQuery(TransactionFilter):
    sort_by: Literal["transaction_date", "amount_cents", "created_at"] = "transaction_date"
    sort_order: Literal["asc", "desc"] = "desc"
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=10000)


class SummaryQuery(TransactionFilter):
    start_date: date
    end_date: date
    group_by: Literal["category", "date", "type"] | None = "category"


@dataclass(frozen=True)
class SearchResult:
    transactions: tuple[Transaction, ...]
    total_count: int


@dataclass(frozen=True)
class FinancialSummary:
    start_date: date
    end_date: date
    effective_end_date: date
    income_cents: int
    expenses_cents: int
    net_savings_cents: int
    count: int
    excluded_expenses_cents: int
    calendar_days: int
    average_daily_spending_cents: Decimal | None
    savings_rate: Decimal | None
    categories: dict[str, int]
    groups: dict[str, dict[str, int]]
    filtered: bool


class QueryService:
    def __init__(self, financial: FinancialService) -> None:
        self.financial = financial

    async def search(self, query: SearchQuery) -> SearchResult:
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            return await repo.search_transactions(query)

    async def summary(self, query: SummaryQuery) -> FinancialSummary:
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            transactions = await repo.filtered_transactions(query)
            today = self.financial._now().astimezone(LOCAL_TIMEZONE).date()
        drafts = [item.draft for item in transactions]
        income = sum(item.amount_cents for item in drafts if item.type == TransactionType.INCOME)
        expenses = sum(item.amount_cents for item in drafts if item.type == TransactionType.EXPENSE)
        effective_end = min(query.end_date, today)
        days = max(0, (effective_end - query.start_date).days + 1)
        groups: dict[str, dict[str, int]] = {}
        for item in drafts:
            key = item.type.value
            if query.group_by == "date":
                key = item.transaction_date.isoformat()
            elif query.group_by == "category":
                key = item.category.value if item.category else "income"
            group = groups.setdefault(
                key, {"income_cents": 0, "expenses_cents": 0, "net_savings_cents": 0, "count": 0}
            )
            group["income_cents" if item.type == TransactionType.INCOME else "expenses_cents"] += (
                item.amount_cents
            )
            group["net_savings_cents"] = group["income_cents"] - group["expenses_cents"]
            group["count"] += 1
        return FinancialSummary(
            query.start_date,
            query.end_date,
            effective_end,
            income,
            expenses,
            income - expenses,
            len(drafts),
            sum(item.amount_cents for item in drafts if item.exclude_from_forecast),
            days,
            Decimal(expenses) / Decimal(days) if days else None,
            Decimal(income - expenses) / Decimal(income) if income else None,
            {
                category.value: sum(
                    item.amount_cents for item in drafts if item.category == category
                )
                for category in Category
            },
            groups if query.group_by else {},
            any(
                value is not None
                for value in (
                    query.type,
                    query.category,
                    query.description_query,
                    query.transaction_id,
                )
            ),
        )
