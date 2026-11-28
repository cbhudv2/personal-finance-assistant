"""Deterministic scheduled report snapshots, independent of notification delivery."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal

from app.domain.enums import TransactionType
from app.domain.models import Transaction
from app.services.insights import build_insights
from app.services.intelligence_contracts import Observation, Period, SpendingInsights
from app.services.periods import previous_month
from app.services.reports import Summary, summarize
from app.services.scheduled import AnalyticsSnapshot, JobType
from app.services.transactions import LOCAL_TIMEZONE


@dataclass(frozen=True)
class CalendarReport:
    job_type: JobType
    summary: Summary
    cutoff: datetime
    recomputed: bool
    biggest: Transaction | None
    savings_rate: Decimal | None
    savings_at_closing_cents: int | None
    previous_expense_cents: int | None
    expense_change_cents: int | None
    expense_change_percent: Decimal | None
    observations: tuple[Observation, ...] = ()


def _known_before(ledger: tuple[Transaction, ...], cutoff: datetime) -> tuple[Transaction, ...]:
    return tuple(item for item in ledger if item.created_at is None or item.created_at <= cutoff)


def build_calendar_report(
    snapshot: AnalyticsSnapshot, kind: JobType, due: datetime, recovered: bool = False
) -> CalendarReport:
    local = due.astimezone(LOCAL_TIMEZONE)
    previous_expenses = None
    closing_savings = None
    recomputed = recovered
    ledger = snapshot.transactions
    if kind == JobType.WEEKLY_REPORT:
        end = local.date()
        start = end - timedelta(days=6)
        cutoff = local
        selected = ledger if recovered else _known_before(ledger, cutoff)
        recomputed = recovered or any(
            item.updated_at is not None and item.updated_at > cutoff
            for item in selected
            if start <= item.draft.transaction_date <= end
        )
        prior_cutoff = cutoff - timedelta(days=7)
        prior_start, prior_end = start - timedelta(days=7), end - timedelta(days=7)
        if snapshot.tracking_started_at.astimezone(LOCAL_TIMEZONE).date() <= prior_start:
            prior_ledger = ledger if recovered else _known_before(ledger, prior_cutoff)
            previous_expenses = summarize(prior_ledger, prior_start, prior_end).expense_cents
    else:
        start = previous_month(local.date())
        end = local.date().replace(day=1) - timedelta(days=1)
        cutoff = snapshot.as_of.astimezone(LOCAL_TIMEZONE)
        selected = ledger
        closing = next(
            (item for item in snapshot.closings if item.month == start.strftime("%Y-%m")), None
        )
        closing_savings = closing.closing_savings_cents if closing else None
    summary = summarize(selected, start, end)
    expenses = [
        item
        for item in selected
        if item.draft.type == TransactionType.EXPENSE
        and start <= item.draft.transaction_date <= end
    ]
    biggest = (
        max(expenses, key=lambda item: (item.draft.amount_cents, -item.id)) if expenses else None
    )
    delta = summary.expense_cents - previous_expenses if previous_expenses is not None else None
    report = CalendarReport(
        kind,
        summary,
        cutoff,
        recomputed,
        biggest,
        Decimal(summary.net_cents) / Decimal(summary.income_cents)
        if summary.income_cents
        else None,
        closing_savings,
        previous_expenses,
        delta,
        Decimal(delta) / Decimal(previous_expenses) * 100
        if previous_expenses and delta is not None
        else None,
    )
    if kind == JobType.WEEKLY_REPORT:
        comparison = Period(start_date=start - timedelta(days=7), end_date=end - timedelta(days=7))
    else:
        comparison = Period(start_date=previous_month(start), end_date=start - timedelta(days=1))
    insight_snapshot = snapshot
    if kind == JobType.WEEKLY_REPORT and not recovered:
        eligible = tuple(
            item
            for item in snapshot.transactions
            if item.created_at is None
            or item.created_at
            <= (
                cutoff - timedelta(days=7)
                if comparison.start_date <= item.draft.transaction_date <= comparison.end_date
                else cutoff
            )
        )
        insight_snapshot = replace(snapshot, transactions=eligible)
    insights = build_insights(
        insight_snapshot,
        SpendingInsights(start_date=start, end_date=end, comparison_period=comparison),
    )
    return replace(
        report,
        observations=tuple(
            item
            for item in insights.observations
            if item.kind not in {"largest_expense", "largest_category"}
        ),
    )
