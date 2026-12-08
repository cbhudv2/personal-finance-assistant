from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.ai.client import native_tools
from app.ai.schemas import ARGUMENT_SCHEMAS, ProposedTransaction
from app.domain.enums import TransactionType
from app.services.queries import QueryService, SearchQuery, SummaryQuery
from tests.fixtures.finance import expense, income, record


async def test_summary_aggregates_all_matches_not_truncated_search(core):
    service = core[1]
    await record(service, income(100000), *(expense(100) for _ in range(120)))
    query = QueryService(service)
    results = await query.search(SearchQuery(type=TransactionType.EXPENSE, limit=5))
    assert len(results.transactions) == 5 and results.total_count == 120
    summary = await query.summary(
        SummaryQuery(
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30),
            type=TransactionType.EXPENSE,
            group_by="date",
        )
    )
    assert summary.count == 120 and summary.expenses_cents == 12000
    assert summary.calendar_days == 28 and summary.effective_end_date == date(2026, 11, 28)
    assert summary.average_daily_spending_cents == Decimal(12000) / Decimal(28)
    assert summary.savings_rate is None and summary.filtered
    assert summary.groups["2026-11-28"]["net_savings_cents"] == -12000


async def test_search_is_literal_parameterized_and_can_address_exact_id(core):
    await record(
        core[1],
        income(100, description="Bob's 100% income"),
        income(200, description="Other income"),
    )
    queries = QueryService(core[1])
    found = await queries.search(SearchQuery(description_query="100%"))
    assert found.total_count == 1 and found.transactions[0].id == 1
    injected = await queries.search(SearchQuery(description_query="' OR 1=1 --"))
    assert injected.total_count == 0
    exact = await queries.search(SearchQuery(transaction_id=1))
    assert exact.total_count == 1
    assert exact.transactions[0].created_at is not None
    ordered = await queries.search(
        SearchQuery(sort_by="amount_cents", sort_order="desc", offset=1, limit=1)
    )
    assert ordered.total_count == 2 and ordered.transactions[0].draft.amount_cents == 100


async def test_summary_keeps_excluded_purchases_in_actual_expenses(core):
    await record(core[1], income(100000), expense(60000, exclude=True))
    summary = await QueryService(core[1]).summary(
        SummaryQuery(start_date=date(2026, 11, 28), end_date=date(2026, 11, 28))
    )
    assert summary.expenses_cents == summary.excluded_expenses_cents == 60000
    assert summary.net_savings_cents == 40000
    assert summary.savings_rate == Decimal("0.4")


@pytest.mark.parametrize(
    "args",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 10001},
        {"sort_by": "amount; DROP TABLE transactions"},
        {"sort_order": "up"},
        {"limit": True},
        {"start_date": "2026-12-01", "end_date": "2026-11-01"},
        {"category": "food"},
        {"sql": "SELECT * FROM transactions"},
    ],
)
def test_query_inputs_are_bounded_strict_and_allowlisted(args):
    import json

    with pytest.raises(ValidationError):
        SearchQuery.model_validate_json(json.dumps(args))


@pytest.mark.parametrize(
    "changes",
    [
        {"amount_cents": True},
        {"amount_cents": 1.001},
        {"category": "food"},
        {"exclude_from_forecast": True},
        {"savings_authorized_cents": 100},
        {"type": "transfer"},
    ],
)
def test_proposed_transactions_reject_unsafe_or_invalid_fields(changes):
    import json

    data = {
        "type": "expense",
        "amount_cents": 100,
        "description": "Food",
        "category": "essentials_living",
        **changes,
    }
    with pytest.raises(ValidationError):
        ProposedTransaction.model_validate_json(json.dumps(data))


def test_native_registry_contains_only_implemented_preparation_and_read_tools():
    names = {item["function"]["name"] for item in native_tools()}
    assert names == set(ARGUMENT_SCHEMAS)
    assert not names & {
        "confirm",
        "commit",
        "execute_sql",
        "cancel",
        "withdraw_savings",
        "run_python",
    }
