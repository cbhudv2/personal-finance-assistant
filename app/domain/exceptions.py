"""User-safe financial failures; adapters map codes to localized messages."""


class FinanceError(ValueError):
    code = "invalid_financial_request"


class InvalidAmountError(FinanceError):
    code = "invalid_amount"


class InvalidTransactionError(FinanceError):
    code = "invalid_transaction"


class InvalidDateError(FinanceError):
    code = "invalid_date"


class InsufficientFundsError(FinanceError):
    code = "insufficient_funds"

    def __init__(self, transaction_id: int | None = None) -> None:
        self.transaction_id = transaction_id
        super().__init__("Insufficient funds; provide missing income or correct the records.")


class SavingsAuthorizationRequired(FinanceError):
    code = "savings_authorization_required"


class StaleTransactionError(FinanceError):
    code = "stale_transaction"


class OperationNotFoundError(FinanceError):
    code = "operation_not_found"
