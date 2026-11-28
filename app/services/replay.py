"""Pure chronological financial replay; no persistence or external clients."""

from collections.abc import Sequence
from datetime import date

from app.domain.enums import TransactionType
from app.domain.exceptions import InsufficientFundsError, InvalidDateError, InvalidTransactionError
from app.domain.models import (
    AuthorizationIncrease,
    Balances,
    Funding,
    MonthlyClosing,
    ReplayResult,
    Transaction,
)
from app.domain.money import validate_cents
from app.domain.rules import calculate_funding


def next_month(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1)


def replay(
    transactions: Sequence[Transaction], *, tracking_date: date, as_of: date
) -> ReplayResult:
    if tracking_date > as_of:
        raise InvalidDateError("Tracking cannot start in the future.")
    if len({item.id for item in transactions}) != len(transactions):
        raise InvalidTransactionError("Transaction IDs must be unique.")
    ordered = sorted(transactions, key=lambda item: (item.draft.transaction_date, item.id))
    start = min([tracking_date, *(item.draft.transaction_date for item in ordered)])
    month = start.replace(day=1)
    available = savings = 0
    closings: list[MonthlyClosing] = []
    funding: list[Funding] = []
    increases: list[AuthorizationIncrease] = []

    def close_through(day: date) -> None:
        nonlocal month, available, savings
        while next_month(month) <= day:
            # Opening/closing savings are immediately before/after this transfer.
            closings.append(
                MonthlyClosing(month.strftime("%Y-%m"), available, savings, savings + available)
            )
            savings += available
            available = 0
            month = next_month(month)

    for item in ordered:
        draft = item.draft
        if draft.transaction_date > as_of:
            raise InvalidDateError("Only actual transactions dated today or earlier are allowed.")
        close_through(draft.transaction_date)
        if draft.type == TransactionType.INCOME:
            available += draft.amount_cents
            validate_cents(available, allow_zero=True)
        else:
            try:
                available_used, savings_used = calculate_funding(
                    draft.amount_cents, Balances(available, savings)
                )
            except InsufficientFundsError as error:
                raise InsufficientFundsError(item.id) from error
            available -= available_used
            savings -= savings_used
            funding.append(Funding(item.id, available_used, savings_used))
            if savings_used > item.savings_authorized_cents:
                increases.append(
                    AuthorizationIncrease(item.id, item.savings_authorized_cents, savings_used)
                )
        validate_cents(available + savings, allow_zero=True)
    close_through(as_of)
    return ReplayResult(
        Balances(available, savings), tuple(closings), tuple(funding), tuple(increases)
    )
