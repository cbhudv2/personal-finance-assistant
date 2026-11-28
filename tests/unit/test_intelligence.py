import json
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.domain.enums import Category
from app.domain.models import Transaction
from app.domain.money import MAX_CENTS
from app.services.forecasting import build_forecast
from app.services.insights import build_insights, compare
from app.services.intelligence_contracts import (
    CategoryChange,
    CategoryLeaders,
    ComparePeriods,
    HighestSpendingMonth,
    LargestExpense,
    Period,
    PurchaseForecast,
    SavingsChange,
    SpendingInsights,
)
from app.services.replay import replay
from app.services.scheduled import AnalyticsSnapshot
from app.services.transactions import LOCAL_TIMEZONE
from tests.fixtures.finance import expense, income


def snapshot(*drafts, tracking=date(2026, 8, 1), today=date(2026, 11, 28)):
    ledger = tuple(Transaction(index, draft) for index, draft in enumerate(drafts, 1))
    result = replay(ledger, tracking_date=tracking, as_of=today)
    return AnalyticsSnapshot(
        datetime.combine(today, time(12), LOCAL_TIMEZONE),
        datetime.combine(tracking, time(12), LOCAL_TIMEZONE),
        "en",
        result.balances,
        ledger,
        result.closings,
    )


def history():
    return snapshot(
        income(50000, date(2026, 8, 1)),
        expense(30000, date(2026, 8, 2)),
        income(50000, date(2026, 9, 1)),
        expense(25000, date(2026, 9, 2)),
        income(50000, date(2026, 10, 1)),
        expense(20000, date(2026, 10, 2)),
        expense(60000),
    )


def test_spec_forecast_uses_savings_and_two_future_closings():
    result = build_forecast(history(), PurchaseForecast(purchase_price_cents=60000))
    assert result.current_savings_cents == 15000
    assert result.remaining_amount_cents == 45000
    assert result.average_monthly_savings_cents == 25000
    assert [month.adjusted_savings_cents for month in result.history_months] == [
        20000,
        25000,
        30000,
    ]
    assert result.estimated_months == Decimal("1.8")
    assert result.required_monthly_closings == 2
    assert result.estimated_affordable_date == date(2027, 1, 1)
    assert result.forecast_status == "available" and not result.limited_history
    assert "not a guarantee" in result.assumption


def test_initial_partial_month_is_excluded_and_two_months_warn():
    data = replace(history(), tracking_started_at=datetime(2026, 8, 15, tzinfo=LOCAL_TIMEZONE))
    result = build_forecast(data, PurchaseForecast(purchase_price_cents=60000))
    assert [month.month for month in result.history_months] == ["2026-09", "2026-10"]
    assert result.average_monthly_savings_cents == 27500
    assert result.limited_history


def test_single_full_month_and_empty_full_months_are_included():
    data = snapshot(income(30000, date(2026, 8, 1)), today=date(2026, 9, 1))
    one = build_forecast(data, PurchaseForecast(purchase_price_cents=60000))
    assert one.history_months_used == 1 and one.limited_history
    assert one.estimated_affordable_date == date(2026, 10, 1)
    data = snapshot(income(30000, date(2026, 8, 1)))
    three = build_forecast(data, PurchaseForecast(purchase_price_cents=60000))
    assert three.average_monthly_savings_cents == 10000
    assert [month.adjusted_savings_cents for month in three.history_months] == [30000, 0, 0]


def test_current_available_money_is_never_purchase_savings_or_history():
    data = snapshot(income(1000000), tracking=date(2026, 11, 1))
    result = build_forecast(data, PurchaseForecast(purchase_price_cents=60000))
    assert result.current_savings_cents == 0 and result.remaining_amount_cents == 60000
    assert result.forecast_status == "insufficient_history"
    assert result.estimated_affordable_date is None and result.estimated_months is None
    assert result.history_months == ()


def test_savings_cover_purchase_without_eligible_history():
    data = snapshot(income(60000, date(2026, 10, 1)), tracking=date(2026, 11, 28))
    result = build_forecast(data, PurchaseForecast(purchase_price_cents=60000))
    assert result.forecast_status == "affordable_now" and result.affordable_now
    assert result.history_months_used == 0
    assert result.required_monthly_closings == result.estimated_months == 0
    assert result.estimated_affordable_date == date(2026, 11, 28)


@pytest.mark.parametrize("spending", [0, 100])
def test_nonpositive_pace_with_gap_has_no_predictable_date(spending):
    drafts = [income(10000, date(2026, 7, 1))]
    if spending:
        drafts.append(expense(spending, date(2026, 8, 1)))
    result = build_forecast(snapshot(*drafts), PurchaseForecast(purchase_price_cents=20000))
    assert result.forecast_status == "nonpositive_pace"
    assert result.estimated_affordable_date is result.required_monthly_closings is None


def test_exclusion_changes_only_historical_pace():
    drafts = [income(100000, date(2026, 10, 1)), expense(60000, date(2026, 10, 2))]
    actual = snapshot(*drafts, tracking=date(2026, 10, 1))
    excluded = snapshot(
        drafts[0], replace(drafts[1], exclude_from_forecast=True), tracking=date(2026, 10, 1)
    )
    before = build_forecast(actual, PurchaseForecast(purchase_price_cents=100000))
    after = build_forecast(excluded, PurchaseForecast(purchase_price_cents=100000))
    assert before.current_savings_cents == after.current_savings_cents == 40000
    assert before.average_monthly_savings_cents == 40000
    assert after.average_monthly_savings_cents == 100000
    assert (
        after.history_months[0].expenses_cents
        == after.history_months[0].excluded_expenses_cents
        == 60000
    )


def test_integer_ceiling_does_not_add_closing_for_repeating_decimal_pace():
    data = snapshot(income(1, date(2026, 8, 1)))
    result = build_forecast(data, PurchaseForecast(purchase_price_cents=2))
    assert result.required_monthly_closings == 3
    assert result.estimated_affordable_date == date(2027, 2, 1)


def test_last_three_only_current_month_excluded_and_large_date_is_safe():
    data = snapshot(
        income(1000, date(2026, 7, 1)),
        income(1, date(2026, 8, 1)),
        income(999999),
        tracking=date(2026, 7, 1),
    )
    result = build_forecast(data, PurchaseForecast(purchase_price_cents=MAX_CENTS))
    assert result.average_monthly_savings_cents == Decimal(1) / 3
    assert result.history_months[0].month == "2026-08"
    assert result.date_out_of_range and result.estimated_affordable_date is None
    assert result.required_monthly_closings > 100000


def test_period_comparison_zero_baseline_negative_net_and_categories():
    data = snapshot(
        income(10000, date(2026, 8, 1)),
        expense(3000, date(2026, 9, 1)),
        expense(1500, date(2026, 10, 1)),
    )
    result = compare(
        data,
        ComparePeriods(
            first_period=Period(start_date=date(2026, 9, 1), end_date=date(2026, 9, 30)),
            second_period=Period(start_date=date(2026, 10, 1), end_date=date(2026, 10, 31)),
        ),
    )
    assert result.income.percentage_change is None
    assert result.expenses.absolute_change_cents == -1500
    assert result.expenses.percentage_change == -50
    assert result.net_savings.absolute_change_cents == 1500
    assert result.net_savings.percentage_change == -50
    assert result.categories[Category.ESSENTIALS_LIVING.value] == result.expenses
    assert not result.same_calendar_days
    assert result.first_period.fully_tracked and result.second_period.fully_tracked


def test_insights_ties_and_changes_are_supported_by_exact_figures():
    data = snapshot(
        income(10000, date(2026, 9, 1)),
        expense(1000, date(2026, 9, 2)),
        income(10000, date(2026, 10, 1)),
        expense(2000, date(2026, 10, 2)),
        expense(2000, date(2026, 10, 3), Category.LIFESTYLE_MISC),
    )
    result = build_insights(
        data,
        SpendingInsights(
            start_date=date(2026, 10, 1),
            end_date=date(2026, 10, 31),
            comparison_period=Period(start_date=date(2026, 9, 1), end_date=date(2026, 9, 30)),
        ),
    )
    assert (
        result.comparison_supported
    )  # Equivalent calendar months, even with different day counts.
    largest = next(item for item in result.observations if isinstance(item, LargestExpense))
    assert largest.transaction_id == 4 and largest.tie_count == 2
    leaders = next(item for item in result.observations if isinstance(item, CategoryLeaders))
    assert leaders.categories == (Category.ESSENTIALS_LIVING, Category.LIFESTYLE_MISC)
    assert leaders.share_per_category_percent == 50 and leaders.total_expenses_cents == 4000
    changes = [item for item in result.observations if isinstance(item, CategoryChange)]
    assert len(changes) == 2
    assert changes[0].previous_cents == 1000 and changes[0].change.percentage_change == 100
    assert changes[1].previous_cents == 0 and changes[1].change.percentage_change is None
    savings = next(item for item in result.observations if isinstance(item, SavingsChange))
    assert savings.previous_cents == 9000 and savings.current_cents == 6000


@pytest.mark.parametrize(
    "start,end,prior_start,prior_end,tracking",
    [
        (
            date(2026, 10, 1),
            date(2026, 10, 31),
            date(2026, 9, 1),
            date(2026, 9, 30),
            date(2026, 9, 15),
        ),
        (
            date(2026, 11, 1),
            date(2026, 11, 30),
            date(2026, 10, 1),
            date(2026, 10, 31),
            date(2026, 8, 1),
        ),
        (
            date(2026, 10, 1),
            date(2026, 10, 20),
            date(2026, 9, 1),
            date(2026, 9, 30),
            date(2026, 8, 1),
        ),
    ],
)
def test_insights_skip_unsupported_comparisons(start, end, prior_start, prior_end, tracking):
    data = snapshot(
        income(10000, date(2026, 9, 1)), expense(1000, date(2026, 10, 1)), tracking=tracking
    )
    result = build_insights(
        data,
        SpendingInsights(
            start_date=start,
            end_date=end,
            comparison_period=Period(start_date=prior_start, end_date=prior_end),
        ),
    )
    assert not result.comparison_supported
    assert not any(
        isinstance(item, (CategoryChange, SavingsChange)) for item in result.observations
    )


def test_highest_month_ignores_partial_and_current_months_and_retains_ties():
    data = snapshot(
        income(100000, date(2026, 8, 1)),
        expense(50000, date(2026, 8, 2)),
        expense(1000, date(2026, 9, 1)),
        expense(1000, date(2026, 10, 1)),
        expense(40000),
        tracking=date(2026, 8, 15),
    )
    result = build_insights(
        data, SpendingInsights(start_date=date(2026, 8, 1), end_date=date(2026, 11, 28))
    )
    highest = next(item for item in result.observations if isinstance(item, HighestSpendingMonth))
    assert highest.months == ("2026-09", "2026-10")
    assert highest.amount_cents == 1000
    assert highest.monthly_expenses_cents == {"2026-09": 1000, "2026-10": 1000}


def test_empty_records_do_not_generate_patterns():
    result = build_insights(
        snapshot(), SpendingInsights(start_date=date(2026, 8, 1), end_date=date(2026, 10, 31))
    )
    assert not result.observations


@pytest.mark.parametrize("value", [True, 1.5, 0, -1, MAX_CENTS + 1, "60000"])
def test_forecast_rejects_invalid_prices(value):
    with pytest.raises(ValidationError):
        PurchaseForecast.model_validate_json(json.dumps({"purchase_price_cents": value}))


def test_reject_inverted_period_and_extra_financial_assumptions():
    with pytest.raises(ValidationError):
        SpendingInsights(start_date=date(2026, 11, 2), end_date=date(2026, 11, 1))
    with pytest.raises(ValidationError):
        PurchaseForecast(purchase_price_cents=60000, reduce_living_expenses=True)
