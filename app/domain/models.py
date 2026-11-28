from dataclasses import dataclass
from datetime import date, datetime

from app.domain.enums import Category, TransactionType
from app.domain.exceptions import InvalidTransactionError
from app.domain.money import validate_cents


@dataclass(frozen=True)
class TransactionDraft:
    type: TransactionType
    amount_cents: int
    description: str
    category: Category | None
    transaction_date: date
    exclude_from_forecast: bool = False

    def __post_init__(self) -> None:
        validate_cents(self.amount_cents)
        if not isinstance(self.type, TransactionType):
            raise InvalidTransactionError("Invalid transaction type.")
        if not isinstance(self.description, str) or not self.description.strip():
            raise InvalidTransactionError("Description must not be empty.")
        if type(self.transaction_date) is not date:
            raise InvalidTransactionError("An effective local date is required.")
        if self.type == TransactionType.INCOME and self.category is not None:
            raise InvalidTransactionError("Income cannot have an expense category.")
        if self.type == TransactionType.EXPENSE and not isinstance(self.category, Category):
            raise InvalidTransactionError("Expenses need one supported category.")
        if type(self.exclude_from_forecast) is not bool or (
            self.exclude_from_forecast
            and (self.type != TransactionType.EXPENSE or self.amount_cents <= 15000)
        ):
            raise InvalidTransactionError("Forecast exclusion requires an expense above EUR 150.")


@dataclass(frozen=True)
class Transaction:
    id: int
    draft: TransactionDraft
    savings_authorized_cents: int = 0
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        validate_cents(self.savings_authorized_cents, allow_zero=True)
        if (
            type(self.id) is not int
            or self.id <= 0
            or type(self.version) is not int
            or self.version < 1
        ):
            raise InvalidTransactionError("Transaction ID and version must be positive integers.")
        if self.savings_authorized_cents > self.draft.amount_cents or (
            self.draft.type == TransactionType.INCOME and self.savings_authorized_cents != 0
        ):
            raise InvalidTransactionError("Invalid savings authorization.")


@dataclass(frozen=True)
class Balances:
    available_cents: int = 0
    savings_cents: int = 0

    def __post_init__(self) -> None:
        validate_cents(self.available_cents, allow_zero=True)
        validate_cents(self.savings_cents, allow_zero=True)
        validate_cents(self.total_cents, allow_zero=True)

    @property
    def total_cents(self) -> int:
        return self.available_cents + self.savings_cents


@dataclass(frozen=True)
class Funding:
    transaction_id: int
    available_cents: int
    savings_cents: int


@dataclass(frozen=True)
class AuthorizationIncrease:
    transaction_id: int
    previous_cents: int
    required_cents: int


@dataclass(frozen=True)
class MonthlyClosing:
    month: str
    transferred_cents: int
    opening_savings_cents: int
    closing_savings_cents: int


@dataclass(frozen=True)
class ReplayResult:
    balances: Balances
    closings: tuple[MonthlyClosing, ...]
    funding: tuple[Funding, ...]
    authorization_increases: tuple[AuthorizationIncrease, ...]
