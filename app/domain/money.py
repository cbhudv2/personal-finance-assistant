"""Exact normalized amount parsing; natural language extraction belongs to AI."""

import re
from decimal import Decimal

from app.domain.exceptions import InvalidAmountError

MAX_CENTS = 2**63 - 1


def validate_cents(value: int, *, allow_zero: bool = False) -> None:
    if type(value) is not int or value < (0 if allow_zero else 1) or value > MAX_CENTS:
        raise InvalidAmountError("Money must be integer EUR cents within SQLite's integer range.")


def parse_money(amount: str, *, currency: str = "EUR") -> int:
    """Parse an extracted decimal amount; the currency label never changes its value."""
    if not isinstance(amount, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", amount.strip()):
        raise InvalidAmountError("Use a positive decimal amount with at most two decimal places.")
    # Check length before Decimal arithmetic so its context cannot round a huge input.
    normalized = amount.strip().lstrip("0") or "0"
    if len(normalized.split(".")[0]) > 17:
        raise InvalidAmountError("Amount exceeds SQLite's integer range.")
    cents = int(Decimal(normalized) * 100)
    validate_cents(cents)
    return cents
