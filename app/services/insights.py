"""Typed, numerical observations; no anomaly thresholds or invented patterns."""

from calendar import monthrange
from datetime import timedelta
from decimal import Decimal

from app.domain.enums import Category, TransactionType
from app.services.intelligence_contracts import (
    CategoryChange,
    CategoryLeaders,
    ChangeMetric,
    ComparePeriods,
    HighestSpendingMonth,
    InsightsResult,
    LargestExpense,
    Observation,
    Period,
    PeriodComparison,
    PeriodTotals,
    SavingsChange,
    SpendingInsights,
)
from app.services.replay import next_month
from app.services.scheduled import AnalyticsSnapshot
from app.services.transactions import LOCAL_TIMEZONE


def metric(previous: int, current: int) -> ChangeMetric:
    difference = current - previous
    return ChangeMetric(
        difference, Decimal(difference) / Decimal(previous) * 100 if previous else None
    )


def totals(snapshot: AnalyticsSnapshot, period: Period) -> PeriodTotals:
    rows = [
        item.draft
        for item in snapshot.transactions
        if period.start_date <= item.draft.transaction_date <= period.end_date
    ]
    income = sum(item.amount_cents for item in rows if item.type == TransactionType.INCOME)
    expenses = sum(item.amount_cents for item in rows if item.type == TransactionType.EXPENSE)
    return PeriodTotals(
        period,
        income,
        expenses,
        income - expenses,
        len(rows),
        {
            category.value: sum(item.amount_cents for item in rows if item.category == category)
            for category in Category
        },
        snapshot.tracking_started_at.astimezone(LOCAL_TIMEZONE).date() <= period.start_date
        and period.end_date <= snapshot.as_of.astimezone(LOCAL_TIMEZONE).date(),
    )


def compare(snapshot: AnalyticsSnapshot, query: ComparePeriods) -> PeriodComparison:
    first, second = totals(snapshot, query.first_period), totals(snapshot, query.second_period)
    return PeriodComparison(
        first,
        second,
        metric(first.income_cents, second.income_cents),
        metric(first.expenses_cents, second.expenses_cents),
        metric(first.net_savings_cents, second.net_savings_cents),
        {
            category.value: metric(
                first.category_cents[category.value], second.category_cents[category.value]
            )
            for category in Category
        },
        (query.first_period.end_date - query.first_period.start_date)
        == (query.second_period.end_date - query.second_period.start_date),
    )


def _whole_month_count(period: Period) -> int | None:
    if (
        period.start_date.day != 1
        or period.end_date.day != monthrange(period.end_date.year, period.end_date.month)[1]
    ):
        return None
    return (
        (period.end_date.year - period.start_date.year) * 12
        + period.end_date.month
        - period.start_date.month
        + 1
    )


def build_insights(snapshot: AnalyticsSnapshot, query: SpendingInsights) -> InsightsResult:
    period = Period(start_date=query.start_date, end_date=query.end_date)
    current = totals(snapshot, period)
    observations: list[Observation] = []
    expenses = [
        item
        for item in snapshot.transactions
        if item.draft.type == TransactionType.EXPENSE
        and period.start_date <= item.draft.transaction_date <= period.end_date
    ]
    if expenses:
        largest = max(expenses, key=lambda item: (item.draft.amount_cents, -item.id))
        amount = largest.draft.amount_cents
        observations.append(
            LargestExpense(
                period,
                largest.id,
                amount,
                largest.draft.transaction_date,
                largest.draft.description,
                largest.draft.category,
                sum(item.draft.amount_cents == amount for item in expenses),
            )
        )
        category_max = max(current.category_cents.values())
        leaders = tuple(
            category
            for category in Category
            if current.category_cents[category.value] == category_max
        )
        observations.append(
            CategoryLeaders(
                period,
                leaders,
                category_max,
                current.expenses_cents,
                Decimal(category_max) / Decimal(current.expenses_cents) * 100,
            )
        )
    supported = False
    if query.comparison_period:
        previous = totals(snapshot, query.comparison_period)
        same_days = (period.end_date - period.start_date) == (
            query.comparison_period.end_date - query.comparison_period.start_date
        )
        same_months = _whole_month_count(period) is not None and _whole_month_count(
            period
        ) == _whole_month_count(query.comparison_period)
        supported = current.fully_tracked and previous.fully_tracked and (same_days or same_months)
        if supported:
            for category in Category:
                before, after = (
                    previous.category_cents[category.value],
                    current.category_cents[category.value],
                )
                if before != after:
                    observations.append(
                        CategoryChange(
                            period,
                            query.comparison_period,
                            category,
                            after,
                            before,
                            metric(before, after),
                        )
                    )
            if previous.net_savings_cents != current.net_savings_cents:
                observations.append(
                    SavingsChange(
                        period,
                        query.comparison_period,
                        current.net_savings_cents,
                        previous.net_savings_cents,
                        metric(previous.net_savings_cents, current.net_savings_cents),
                    )
                )
    tracked = snapshot.tracking_started_at.astimezone(LOCAL_TIMEZONE).date()
    today = snapshot.as_of.astimezone(LOCAL_TIMEZONE).date()
    start = max(period.start_date, tracked)
    month = start.replace(day=1) if start.day == 1 else next_month(start)
    month_values: dict[str, int] = {}
    while month < today.replace(day=1) and next_month(month) - timedelta(days=1) <= period.end_date:
        end = next_month(month)
        month_values[month.strftime("%Y-%m")] = sum(
            item.draft.amount_cents
            for item in snapshot.transactions
            if item.draft.type == TransactionType.EXPENSE
            and month <= item.draft.transaction_date < end
        )
        month = end
    if len(month_values) >= 2 and max(month_values.values()) > 0:
        maximum = max(month_values.values())
        observations.append(
            HighestSpendingMonth(
                period,
                tuple(month for month, amount in month_values.items() if amount == maximum),
                maximum,
                month_values,
            )
        )
    return InsightsResult(period, query.comparison_period, supported, tuple(observations))
