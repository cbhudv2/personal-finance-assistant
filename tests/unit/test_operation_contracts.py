from datetime import date

import pytest
from pydantic import ValidationError

from app.domain.enums import OperationType
from app.services.contracts import Change, MutationBatch
from tests.fixtures.finance import create_batch, expense, income


def test_persisted_batch_round_trip_preserves_strict_domain_values():
    batch = create_batch(income(80000), expense(5000))
    result = MutationBatch.model_validate_json(batch.model_dump_json())
    assert result == batch
    assert type(result.changes[0].draft.transaction_date) is date


@pytest.mark.parametrize(
    "changes",
    [
        (),
        (Change(transaction_id=1, draft=income(100)),),
        (Change(expected_version=1, draft=income(100)),),
        (Change(transaction_id=1, expected_version=1),),
        (
            Change(transaction_id=1, expected_version=1, draft=income(100)),
            Change(transaction_id=1, expected_version=1, draft=income(200)),
        ),
    ],
)
def test_invalid_update_batch_shapes_rejected(changes):
    with pytest.raises(ValidationError):
        MutationBatch(operation_type=OperationType.UPDATE, changes=changes)


def test_unknown_persisted_fields_are_rejected():
    with pytest.raises(ValidationError):
        MutationBatch.model_validate_json('{"operation_type":"create","changes":[],"sql":"x"}')
