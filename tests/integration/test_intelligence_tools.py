import json
from datetime import UTC, date, datetime

from app.ai.schemas import ARGUMENT_SCHEMAS
from app.domain.enums import OperationType
from app.services.automation import AutomationService
from app.services.confirmations import ConfirmationService
from app.services.contracts import Change, MutationBatch
from app.services.intelligence import IntelligenceService
from app.services.intelligence_contracts import PurchaseForecast
from app.services.queries import QueryService, SummaryQuery
from app.services.scheduled import JobType
from tests.fixtures.finance import create_batch, expense, income, record
from tests.fixtures.nararouter import agent_for, calls, final, tool
from tests.fixtures.telegram import harness


async def test_only_confirmed_toggle_changes_forecast_and_actual_reports_keep_purchase(core):
    database, _, clock = core
    financial = ConfirmationService(database.transaction, database.financial_lock, clock)
    async with database.transaction() as repo:
        await repo.set_setting("tracking_started_at", "2026-11-01T00:00:00+00:00")
    await record(financial, income(100000, date(2026, 11, 1)))
    clock.value = datetime(2026, 12, 1, 12, tzinfo=UTC)
    intelligence = IntelligenceService(financial)
    query = PurchaseForecast(purchase_price_cents=200000)
    before = await intelligence.forecast(query)
    client = harness(financial)
    try:
        pending = await financial.prepare(create_batch(expense(60000)))
        pending = await client.controller.publish_pending(pending.id)
        await client.click(pending, "forecast", index=0)
        selected = await financial.get_operation(pending.id)
        assert selected.version == selected.presented_version == 2
        assert selected.payload.changes[0].draft.exclude_from_forecast
        assert await intelligence.forecast(query) == before
        await client.click(selected, update_id=101)
        after = await intelligence.forecast(query)
        assert before.current_savings_cents == 100000
        assert after.current_savings_cents == 40000
        assert before.average_monthly_savings_cents == after.average_monthly_savings_cents == 100000
        assert after.history_months[0].excluded_expenses_cents == 60000
        summary = await QueryService(financial).summary(
            SummaryQuery(start_date=date(2026, 11, 1), end_date=date(2026, 11, 30))
        )
        assert summary.expenses_cents == summary.excluded_expenses_cents == 60000
        assert summary.net_savings_cents == 40000
        async with database.transaction() as repo:
            assert len(await repo.transactions()) == 2
            assert len(await repo.operations()) == 2
    finally:
        await client.bot.session.close()


async def test_all_intelligence_tools_use_native_calls_and_read_evidence_without_mutation(core):
    database, _, clock = core
    financial = ConfirmationService(database.transaction, database.financial_lock, clock)
    await record(financial, income(100000), expense(20000))
    async with database.transaction() as repo:
        operations_before = await repo.operations()
        transactions_before = await repo.transactions()
    assert len(ARGUMENT_SCHEMAS) == 10
    async with agent_for(
        financial,
        [
            calls(
                tool(
                    "estimate_purchase_affordability",
                    {"purchase_description": "TV", "purchase_price_cents": 60000},
                    "forecast1",
                ),
                tool(
                    "compare_periods",
                    {
                        "first_period": {"start_date": "2026-10-01", "end_date": "2026-10-31"},
                        "second_period": {"start_date": "2026-11-01", "end_date": "2026-11-28"},
                    },
                    "compare01",
                ),
                tool(
                    "get_spending_insights",
                    {"start_date": "2026-11-01", "end_date": "2026-11-28"},
                    "insight01",
                ),
            ),
            final(
                "answer",
                "There is insufficient completed history for a forecast.",
                evidence=("forecast1", "compare01", "insight01"),
            ),
        ],
    ) as (agent, script):
        response = await agent.respond(
            10, 1010, "Can I afford a TV for 600? Compare months and show insights."
        )
    assert response.operation_id is None
    outputs = {
        item["tool_call_id"]: json.loads(item["content"])
        for item in script.requests[-1]["messages"]
        if item["role"] == "tool"
    }
    assert all(item["status"] == "ok" and item["currency"] == "EUR" for item in outputs.values())
    assert outputs["forecast1"]["forecast_status"] == "insufficient_history"
    assert outputs["forecast1"]["current_savings_cents"] == 0
    assert outputs["compare01"]["expenses"]["percentage_change"] is None
    assert outputs["insight01"]["observations"][0]["amount_cents"] == 20000
    async with database.transaction() as repo:
        assert await repo.operations() == operations_before
        assert await repo.transactions() == transactions_before


async def test_scheduled_monthly_report_includes_supported_category_and_savings_changes(core):
    database, financial, clock = core
    async with database.transaction() as repo:
        await repo.set_setting("tracking_started_at", "2026-10-01T00:00:00+00:00")
    await record(
        financial,
        income(100000, date(2026, 10, 1)),
        expense(10000, date(2026, 10, 2)),
        income(100000, date(2026, 11, 1)),
        expense(20000),
    )
    clock.value = datetime(2026, 12, 1, 8, tzinfo=UTC)  # 09:00 Europe/Podgorica.
    messages = []

    async def send(content):
        assert not database.financial_lock.locked()
        messages.append(content)

    assert await AutomationService(financial, send).run(JobType.MONTHLY_REPORT)
    body = "".join(messages)
    assert "Spending observations" in body
    assert "100.00%" in body
    assert "2026-10-01" in body and "2026-10-31" in body
    assert "€900.00" in body and "€800.00" in body


async def test_forecast_replays_historical_corrections_without_caching_old_values(core):
    database, financial, clock = core
    async with database.transaction() as repo:
        await repo.set_setting("tracking_started_at", "2026-10-01T00:00:00+00:00")
    await record(financial, income(100000, date(2026, 10, 1)), expense(20000, date(2026, 10, 2)))
    clock.value = datetime(2026, 12, 1, 12, tzinfo=UTC)
    intelligence = IntelligenceService(financial)
    query = PurchaseForecast(purchase_price_cents=200000)
    before = await intelligence.forecast(query)
    pending = await financial.prepare(
        MutationBatch(
            operation_type=OperationType.UPDATE,
            changes=(
                Change(
                    transaction_id=2, expected_version=1, draft=expense(50000, date(2026, 10, 2))
                ),
            ),
        )
    )
    assert await intelligence.forecast(query) == before
    await financial.confirm(pending.id, pending.version)
    corrected = await intelligence.forecast(query)
    assert corrected.current_savings_cents == 50000
    assert corrected.average_monthly_savings_cents == 25000
    deleting = await financial.prepare(
        MutationBatch(
            operation_type=OperationType.DELETE,
            changes=(Change(transaction_id=2, expected_version=2),),
        )
    )
    await financial.confirm(deleting.id, deleting.version)
    removed = await intelligence.forecast(query)
    assert removed.current_savings_cents == 100000
    assert removed.average_monthly_savings_cents == 50000
