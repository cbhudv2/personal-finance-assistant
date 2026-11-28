"""Deterministic command aggregates; scheduled reporting arrives in Phase 4."""

from dataclasses import dataclass
from datetime import date

from app.domain.enums import Category, TransactionType
from app.domain.models import Transaction


@dataclass(frozen=True)
class Summary:
    start_date: date
    end_date: date
    income_cents: int
    expense_cents: int
    categories: tuple[tuple[Category, int], ...]

    @property
    def net_cents(self) -> int:
        return self.income_cents - self.expense_cents


def summarize(transactions: tuple[Transaction, ...], start: date, end: date) -> Summary:
    selected = [item.draft for item in transactions if start <= item.draft.transaction_date <= end]
    return Summary(
        start,
        end,
        sum(item.amount_cents for item in selected if item.type == TransactionType.INCOME),
        sum(item.amount_cents for item in selected if item.type == TransactionType.EXPENSE),
        tuple(
            (category, sum(item.amount_cents for item in selected if item.category == category))
            for category in Category
        ),
    )
