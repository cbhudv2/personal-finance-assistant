from enum import StrEnum


class TransactionType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"


class Category(StrEnum):
    FIXED_BILLS = "fixed_bills"
    ESSENTIALS_LIVING = "essentials_living"
    LIFESTYLE_MISC = "lifestyle_misc"


class OperationType(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"


class OperationStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
