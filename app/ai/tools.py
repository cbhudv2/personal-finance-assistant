"""Request-scoped, allowlisted tools. All user mutations remain in memory here."""

import json
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ValidationError

from app.ai.schemas import (
    ARGUMENT_SCHEMAS,
    EmptyArguments,
    PrepareDelete,
    PrepareTransactions,
    PrepareUpdate,
    RevisePending,
)
from app.domain.enums import OperationType
from app.domain.exceptions import FinanceError
from app.domain.models import Transaction
from app.services.confirmations import ConfirmationService
from app.services.contracts import Change, DraftPatch, MutationBatch, PendingOperation
from app.services.intelligence import IntelligenceService
from app.services.intelligence_contracts import ComparePeriods, PurchaseForecast, SpendingInsights
from app.services.queries import QueryService, SearchQuery, SummaryQuery
from app.services.revisions import patch_payload

MUTATION_TOOLS = frozenset(
    {
        "prepare_transactions",
        "prepare_transaction_update",
        "prepare_transaction_delete",
        "revise_pending_operation",
    }
)


def encode_json(value: object) -> str:
    def convert(item: object) -> object:
        if isinstance(item, (date, datetime)):
            return item.isoformat()
        if isinstance(item, Decimal):
            return str(item)
        if isinstance(item, BaseModel):
            return item.model_dump(mode="json")
        raise TypeError("Unsupported tool output")

    return json.dumps(value, default=convert, ensure_ascii=False, allow_nan=False)


def record_data(item: Transaction) -> dict[str, Any]:
    return {
        "id": item.id,
        **asdict(item.draft),
        "version": item.version,
        "savings_authorized_cents": item.savings_authorized_cents,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


class ToolSession:
    def __init__(
        self, financial: ConfirmationService, today: date, active: PendingOperation | None
    ) -> None:
        self.financial = financial
        self.queries = QueryService(financial)
        self.intelligence = IntelligenceService(financial)
        self.today, self.active = today, active
        self.changes: list[Change] = []
        self.revised_payload: MutationBatch | None = None
        self.revision: tuple[str, int] | None = None
        self.observed: dict[int, Transaction] = {}
        self.read_evidence: set[str] = set()
        self.aborted = False

    def payload(self) -> MutationBatch | None:
        if self.revised_payload is not None:
            return self.revised_payload
        if not self.changes:
            return None
        kinds = {change.operation_type for change in self.changes}
        kind = self.changes[0].operation_type if len(kinds) == 1 else OperationType.UPDATE
        assert kind is not None
        return MutationBatch(operation_type=kind, changes=tuple(self.changes))

    def _append(self, changes: list[Change]) -> dict[str, Any]:
        if self.revision:
            raise FinanceError("A pending revision cannot be combined with unrelated changes.")
        candidate = [*self.changes, *changes]
        # Validate the whole shape before modifying request state.
        MutationBatch(operation_type=OperationType.UPDATE, changes=tuple(candidate))
        self.changes = candidate
        return {"status": "staged", "transaction_count": len(self.changes), "persisted": False}

    def _searched(self, transaction_id: int) -> Transaction:
        if transaction_id not in self.observed:
            raise FinanceError(
                "Search for the target record in this request before editing or deleting it."
            )
        return self.observed[transaction_id]

    async def execute(self, call_id: str, name: str, arguments: str | dict[str, Any]) -> str:
        try:
            schema = ARGUMENT_SCHEMAS.get(name)
            if schema is None:
                if self.changes or self.revision:
                    self.aborted = True
                return encode_json(
                    {
                        "status": "error",
                        "code": "unsupported_tool",
                        "message": "This tool is not allowed.",
                        "batch_aborted": self.aborted,
                    }
                )
            args = schema.model_validate_json(
                arguments if isinstance(arguments, str) else encode_json(arguments)
            )
            result: dict[str, Any]
            if isinstance(args, PrepareTransactions):
                drafts = [item.to_draft(self.today) for item in args.transactions]
                if any(item.transaction_date > self.today for item in drafts):
                    raise FinanceError("Future transactions cannot be recorded.")
                result = self._append(
                    [Change(operation_type=OperationType.CREATE, draft=draft) for draft in drafts]
                )
            elif isinstance(args, PrepareUpdate):
                original = self._searched(args.transaction_id)
                existing = next(
                    (item for item in self.changes if item.transaction_id == original.id), None
                )
                if existing and existing.operation_type != OperationType.UPDATE:
                    raise FinanceError("Conflicting changes address the same record.")
                draft = existing.draft if existing else original.draft
                patch = DraftPatch.model_validate_json(
                    encode_json(
                        {
                            "transaction_index": 0,
                            **args.changes.model_dump(mode="json", exclude_unset=True),
                        }
                    )
                )
                revised = (
                    patch_payload(
                        MutationBatch(
                            operation_type=OperationType.UPDATE,
                            changes=(
                                Change(
                                    transaction_id=original.id,
                                    expected_version=original.version,
                                    draft=draft,
                                ),
                            ),
                        ),
                        (patch,),
                    )
                    .changes[0]
                    .model_copy(update={"operation_type": OperationType.UPDATE})
                )
                if existing:
                    self.changes[self.changes.index(existing)] = revised
                    result = {
                        "status": "staged",
                        "transaction_count": len(self.changes),
                        "persisted": False,
                    }
                else:
                    result = self._append([revised])
            elif isinstance(args, PrepareDelete):
                targets = [self._searched(record_id) for record_id in args.transaction_ids]
                result = self._append(
                    [
                        Change(
                            operation_type=OperationType.DELETE,
                            transaction_id=item.id,
                            expected_version=item.version,
                        )
                        for item in targets
                    ]
                )
            elif isinstance(args, RevisePending):
                if self.active is None or self.active.id != args.operation_id or self.changes:
                    raise FinanceError("Select the intended pending operation for editing first.")
                revision_payload = patch_payload(
                    self.revised_payload or self.active.payload, args.changes
                )
                self.revised_payload = revision_payload
                self.revision = (self.active.id, self.active.version)
                result = {
                    "status": "staged",
                    "operation_id": self.active.id,
                    "transaction_count": len(revision_payload.changes),
                    "persisted": False,
                }
            elif isinstance(args, SearchQuery):
                found = await self.queries.search(args)
                self.observed.update({item.id: item for item in found.transactions})
                self.read_evidence.add(call_id)
                result = {
                    "status": "ok",
                    "transactions": [record_data(item) for item in found.transactions],
                    "total_count": found.total_count,
                    "limit": args.limit,
                    "offset": args.offset,
                }
            elif isinstance(args, SummaryQuery):
                summary = await self.queries.summary(args)
                self.read_evidence.add(call_id)
                result = {"status": "ok", **asdict(summary), "currency": "EUR"}
            elif isinstance(args, ComparePeriods):
                comparison = await self.intelligence.compare(args)
                self.read_evidence.add(call_id)
                result = {"status": "ok", **asdict(comparison), "currency": "EUR"}
            elif isinstance(args, PurchaseForecast):
                forecast = await self.intelligence.forecast(args)
                self.read_evidence.add(call_id)
                result = {"status": "ok", **asdict(forecast), "currency": "EUR"}
            elif isinstance(args, SpendingInsights):
                insights = await self.intelligence.insights(args)
                self.read_evidence.add(call_id)
                result = {"status": "ok", **asdict(insights), "currency": "EUR"}
            elif isinstance(args, EmptyArguments):
                snapshot = await self.financial.snapshot()
                self.read_evidence.add(call_id)
                result = {
                    "status": "ok",
                    "available_balance_cents": snapshot.balances.available_cents,
                    "savings_balance_cents": snapshot.balances.savings_cents,
                    "total_balance_cents": snapshot.balances.total_cents,
                    "currency": "EUR",
                }
            else:
                raise FinanceError("Unsupported tool arguments.")
            return encode_json(result)
        except (ValidationError, FinanceError) as error:
            if name in MUTATION_TOOLS and (self.changes or self.revision):
                self.aborted = True
            code = "invalid_arguments" if isinstance(error, ValidationError) else error.code
            message = (
                "Invalid tool arguments. Correct the fields and retry."
                if isinstance(error, ValidationError)
                else str(error)
            )
            return encode_json(
                {"status": "error", "code": code, "message": message, "batch_aborted": self.aborted}
            )
