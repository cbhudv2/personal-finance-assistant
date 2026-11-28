"""Pure proposal revisions shared by AI staging and the pending-operation workflow."""

from dataclasses import replace

from app.domain.enums import TransactionType
from app.domain.exceptions import FinanceError
from app.services.contracts import DraftPatch, MutationBatch


def patch_payload(payload: MutationBatch, patches: tuple[DraftPatch, ...]) -> MutationBatch:
    indices = [patch.transaction_index for patch in patches]
    if not indices or len(indices) != len(set(indices)):
        raise FinanceError("Each edit must address a distinct transaction.")
    changes = list(payload.changes)
    for patch in patches:
        if patch.transaction_index >= len(changes):
            raise FinanceError("Transaction index is outside this batch.")
        change = changes[patch.transaction_index]
        draft = change.draft
        if draft is None:
            raise FinanceError("A pending deletion has no transaction fields to edit.")
        fields = patch.model_dump(exclude_unset=True, exclude={"transaction_index"})
        fields["exclude_from_forecast"] = False
        revised = replace(draft, **fields)
        if revised.type == TransactionType.EXPENSE and revised.amount_cents > 15000:
            revised = replace(revised, exclude_from_forecast=draft.exclude_from_forecast)
        changes[patch.transaction_index] = change.model_copy(update={"draft": revised})
    return payload.model_copy(update={"changes": tuple(changes)})
