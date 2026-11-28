from datetime import date

from app.domain.enums import OperationType, TransactionType
from app.domain.models import TransactionDraft
from app.services.contracts import Change, MutationBatch


def create_batch(*drafts):
    return MutationBatch(
        operation_type=OperationType.CREATE, changes=tuple(Change(draft=draft) for draft in drafts)
    )


def income(amount, day=date(2026, 11, 28), description="Salary"):
    return TransactionDraft(TransactionType.INCOME, amount, description, None, day)


def expense(amount, day=date(2026, 11, 28), category=None, exclude=False):
    from app.domain.enums import Category

    return TransactionDraft(
        TransactionType.EXPENSE,
        amount,
        "Synthetic expense",
        category or Category.ESSENTIALS_LIVING,
        day,
        exclude,
    )


async def record(service, *drafts, authorize_savings=False):
    operation = await service.prepare(create_batch(*drafts))
    outcome = await service.confirm(
        operation.id, operation.version, authorize_savings=authorize_savings
    )
    assert outcome.status == "confirmed"
    return outcome.operation
