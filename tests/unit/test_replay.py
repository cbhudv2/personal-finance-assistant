from dataclasses import replace
from datetime import date

import pytest

from app.domain.exceptions import InsufficientFundsError, InvalidDateError
from app.domain.models import Balances, Transaction
from app.services.replay import replay
from tests.fixtures.finance import expense, income


def test_historical_expense_recalculates_closings_not_current_income():
    ledger = [
        Transaction(1, income(100000, date(2026, 11, 1))),
        Transaction(2, expense(75000, date(2026, 11, 2))),
        Transaction(3, income(80000, date(2026, 12, 1))),
    ]
    kwargs = {"tracking_date": date(2026, 11, 1), "as_of": date(2026, 12, 12)}
    assert replay(ledger, **kwargs).balances == Balances(80000, 25000)
    corrected = replay([*ledger, Transaction(4, expense(5000, date(2026, 11, 3)))], **kwargs)
    assert corrected.balances == Balances(80000, 20000)
    assert corrected.closings[0].transferred_cents == 20000


def test_intermediate_insufficiency_cannot_be_hidden_by_later_income():
    ledger = [
        Transaction(1, expense(100, date(2026, 11, 1))),
        Transaction(2, income(500, date(2026, 11, 2))),
    ]
    with pytest.raises(InsufficientFundsError) as error:
        replay(ledger, tracking_date=date(2026, 11, 1), as_of=date(2026, 11, 28))
    assert error.value.transaction_id == 1


def test_same_day_order_is_id_order_not_list_order():
    ledger = [Transaction(2, income(100)), Transaction(1, expense(100))]
    with pytest.raises(InsufficientFundsError):
        replay(ledger, tracking_date=date(2026, 11, 1), as_of=date(2026, 11, 28))


def test_savings_permission_increases_are_explicit_outputs():
    ledger = [
        Transaction(1, income(10000, date(2026, 10, 1))),
        Transaction(2, income(10000, date(2026, 11, 1))),
        Transaction(3, expense(15000, date(2026, 11, 2)), savings_authorized_cents=5000),
    ]
    kwargs = {"tracking_date": date(2026, 10, 1), "as_of": date(2026, 11, 28)}
    assert not replay(ledger, **kwargs).authorization_increases
    ledger[1] = replace(ledger[1], draft=income(7000, date(2026, 11, 1)))
    result = replay(ledger, **kwargs)
    increase = result.authorization_increases[0]
    assert (increase.transaction_id, increase.previous_cents, increase.required_cents) == (
        3,
        5000,
        8000,
    )
    assert result.balances == Balances(0, 2000)


def test_missing_months_and_year_boundaries_include_zero_closings():
    result = replay(
        [Transaction(1, income(1000, date(2025, 12, 31)))],
        tracking_date=date(2025, 12, 31),
        as_of=date(2026, 3, 1),
    )
    assert [item.month for item in result.closings] == ["2025-12", "2026-01", "2026-02"]
    assert [item.transferred_cents for item in result.closings] == [1000, 0, 0]
    assert result.balances == Balances(0, 1000)


def test_leap_day_and_month_boundary_apply_before_first_transaction():
    result = replay(
        [
            Transaction(1, income(1000, date(2024, 2, 29))),
            Transaction(2, income(500, date(2024, 3, 1))),
        ],
        tracking_date=date(2024, 2, 29),
        as_of=date(2024, 3, 1),
    )
    assert result.balances == Balances(500, 1000)


def test_future_records_are_rejected():
    with pytest.raises(InvalidDateError):
        replay(
            [Transaction(1, income(100, date(2026, 11, 29)))],
            tracking_date=date(2026, 11, 1),
            as_of=date(2026, 11, 28),
        )


def test_forecast_exclusion_does_not_change_actual_balances():
    result = replay(
        [Transaction(1, income(100000)), Transaction(2, expense(60000, exclude=True))],
        tracking_date=date(2026, 11, 1),
        as_of=date(2026, 11, 28),
    )
    assert result.balances == Balances(40000, 0)
