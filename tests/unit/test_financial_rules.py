from dataclasses import replace
from datetime import date, datetime

import pytest

from app.domain.enums import Category, TransactionType
from app.domain.exceptions import (
    InsufficientFundsError,
    InvalidAmountError,
    InvalidTransactionError,
)
from app.domain.models import Balances, Transaction, TransactionDraft
from app.domain.money import MAX_CENTS, parse_money
from app.domain.rules import calculate_funding
from tests.fixtures.finance import expense, income


@pytest.mark.parametrize(
    "amount,expected", [("30", 3000), ("0.01", 1), (" 12.50 ", 1250), ("0001.1", 110)]
)
def test_exact_money_conversion_and_currency_labels(amount, expected):
    assert parse_money(amount) == expected
    assert parse_money(amount, currency="USD") == expected


@pytest.mark.parametrize(
    "amount",
    ["0", "-1", "+1", "1.001", "1e3", "nan", "inf", "1,50", "$30", "", 1.1, True, str(MAX_CENTS)],
)
def test_invalid_normalized_money(amount):
    with pytest.raises(InvalidAmountError):
        parse_money(amount)


def test_sqlite_money_boundary_is_exact():
    assert parse_money("92233720368547758.07") == MAX_CENTS
    with pytest.raises(InvalidAmountError):
        parse_money("92233720368547758.08")


@pytest.mark.parametrize("amount", [0, -1, 1.5, True, MAX_CENTS + 1])
def test_drafts_reject_invalid_integer_cents(amount):
    with pytest.raises(InvalidAmountError):
        income(amount)


@pytest.mark.parametrize(
    "amount,balances,expected",
    [
        (50, Balances(100, 10), (50, 0)),
        (150, Balances(100, 100), (100, 50)),
        (200, Balances(100, 100), (100, 100)),
        (20, Balances(0, 20), (0, 20)),
    ],
)
def test_available_first_funding(amount, balances, expected):
    assert calculate_funding(amount, balances) == expected


def test_insufficient_total_blocks_funding():
    with pytest.raises(InsufficientFundsError):
        calculate_funding(201, Balances(100, 100))


@pytest.mark.parametrize(
    "changes",
    [
        {"category": Category.FIXED_BILLS},
        {"description": "   "},
        {"type": "income"},
        {"transaction_date": datetime(2026, 11, 28)},
        {"exclude_from_forecast": True},
    ],
)
def test_invalid_income_fields(changes):
    with pytest.raises(InvalidTransactionError):
        replace(income(100), **changes)


def test_expense_category_and_forecast_threshold():
    with pytest.raises(InvalidTransactionError):
        TransactionDraft(TransactionType.EXPENSE, 100, "Food", None, date(2026, 11, 28))
    with pytest.raises(InvalidTransactionError):
        expense(15000, exclude=True)
    assert expense(15001, exclude=True).exclude_from_forecast
    assert not expense(15001).exclude_from_forecast


def test_savings_authorization_bounds():
    with pytest.raises(InvalidTransactionError):
        Transaction(1, income(100), savings_authorized_cents=1)
    with pytest.raises(InvalidTransactionError):
        Transaction(1, expense(100), savings_authorized_cents=101)
