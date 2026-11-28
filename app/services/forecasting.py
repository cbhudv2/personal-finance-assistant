"""Savings-only purchase forecasts from completed, tracked calendar months."""

from datetime import date, timedelta
from decimal import Decimal

from app.domain.enums import TransactionType
from app.services.intelligence_contracts import (
    ForecastMonth,
    ForecastResult,
    ForecastStatus,
    PurchaseForecast,
)
from app.services.replay import next_month
from app.services.scheduled import AnalyticsSnapshot
from app.services.transactions import LOCAL_TIMEZONE


def build_forecast(snapshot: AnalyticsSnapshot, query: PurchaseForecast) -> ForecastResult:
    today = snapshot.as_of.astimezone(LOCAL_TIMEZONE).date()
    tracking = snapshot.tracking_started_at.astimezone(LOCAL_TIMEZONE).date()
    first_eligible = tracking if tracking.day == 1 else next_month(tracking)
    last_completed = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    candidates = []
    month = last_completed
    for _ in range(3):
        if month >= first_eligible:
            candidates.append(month)
        if month.year == 1 and month.month == 1:
            break
        month = (month - timedelta(days=1)).replace(day=1)
    months = []
    for month in reversed(candidates):
        end = next_month(month)
        rows = [
            item.draft
            for item in snapshot.transactions
            if month <= item.draft.transaction_date < end
        ]
        income = sum(item.amount_cents for item in rows if item.type == TransactionType.INCOME)
        expenses = sum(item.amount_cents for item in rows if item.type == TransactionType.EXPENSE)
        excluded = sum(item.amount_cents for item in rows if item.exclude_from_forecast)
        months.append(
            ForecastMonth(
                month.strftime("%Y-%m"), income, expenses, excluded, income - expenses + excluded
            )
        )
    count = len(months)
    total = sum(month.adjusted_savings_cents for month in months)
    pace = Decimal(total) / Decimal(count) if count else None
    remaining = max(0, query.purchase_price_cents - snapshot.balances.savings_cents)
    estimated = None
    closings = None
    affordable_date = None
    out_of_range = False
    status: ForecastStatus
    if remaining == 0:
        status = "affordable_now"
        estimated, closings, affordable_date = Decimal(0), 0, today
    elif not count:
        status = "insufficient_history"
    elif total <= 0:
        status = "nonpositive_pace"
    else:
        status = "available"
        assert pace is not None
        estimated = Decimal(remaining * count) / Decimal(total)
        # Integer ceiling avoids an extra closing caused by Decimal division rounding.
        closings = (remaining * count + total - 1) // total
        month_index = today.year * 12 + today.month - 1 + closings
        year, month_zero = divmod(month_index, 12)
        if year <= 9999:
            affordable_date = date(year, month_zero + 1, 1)
        else:
            out_of_range = True
    return ForecastResult(
        query.purchase_price_cents,
        snapshot.balances.savings_cents,
        remaining,
        pace,
        tuple(months),
        count,
        estimated,
        closings,
        affordable_date,
        remaining == 0,
        0 < count < 3,
        status,
        out_of_range,
    )
