from app.domain.exceptions import InsufficientFundsError
from app.domain.models import Balances
from app.domain.money import validate_cents


def calculate_funding(amount_cents: int, balances: Balances) -> tuple[int, int]:
    validate_cents(amount_cents)
    validate_cents(balances.available_cents, allow_zero=True)
    validate_cents(balances.savings_cents, allow_zero=True)
    if amount_cents > balances.total_cents:
        raise InsufficientFundsError()
    available = min(amount_cents, balances.available_cents)
    return available, amount_cents - available
