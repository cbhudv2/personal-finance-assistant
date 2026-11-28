import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, time

import pytest

from app.domain.models import Balances
from app.services.automation import AutomationService
from app.services.scheduled import JobStatus, JobType
from app.services.transactions import LOCAL_TIMEZONE
from tests.fixtures.finance import create_batch, expense, income, record


class Sink:
    def __init__(self, database):
        self.database = database
        self.messages = []
        self.fail = False
        self.fail_after = None
        self.attempts = 0

    async def send(self, content):
        assert not self.database.financial_lock.locked()
        self.attempts += 1
        if self.fail or self.fail_after is not None and len(self.messages) >= self.fail_after:
            raise RuntimeError("Synthetic Telegram outage")
        self.messages.append(content)


def set_local(core, day, hour=0, minute=0):
    core[2].value = datetime.combine(day, time(hour, minute), LOCAL_TIMEZONE).astimezone(UTC)


@pytest.fixture
def automated(core):
    sink = Sink(core[0])
    return AutomationService(core[1], sink.send), sink


async def test_monthly_closing_notifies_once_including_zero_transfer(core, automated):
    automation, sink = automated
    set_local(core, date(2026, 12, 1))
    outcomes = await asyncio.gather(*(automation.run(JobType.MONTHLY_CLOSING) for _ in range(2)))
    assert outcomes == [True, False]
    assert len(sink.messages) == 1 and "€0.00" in sink.messages[0]
    async with core[0].transaction() as repo:
        execution = await repo.execution(JobType.MONTHLY_CLOSING, "2026-11")
        assert execution.status == JobStatus.NOTIFIED and execution.notified_at
        assert len(await repo.closings()) == 1


async def test_closing_and_confirmation_share_lock_and_refresh_boundary_effects(core, automated):
    automation, sink = automated
    set_local(core, date(2026, 11, 30), 23, 59)
    await record(core[1], income(10000, date(2026, 11, 30)))
    pending = await core[1].prepare(create_batch(income(1000, date(2026, 11, 30))))
    set_local(core, date(2026, 12, 1))
    notified, outcome = await asyncio.gather(
        automation.run(JobType.MONTHLY_CLOSING), core[1].confirm(pending.id, pending.version)
    )
    assert notified and outcome.status == "refreshed"
    assert len(sink.messages) == 1
    assert (await core[1].reconstruct()).balances == Balances(0, 10000)
    refreshed = outcome.operation
    assert (await core[1].confirm(refreshed.id, refreshed.version)).status == "confirmed"
    result = await core[1].reconstruct()
    assert result.balances == Balances(0, 11000)
    assert len(result.closings) == 1 and result.closings[0].transferred_cents == 11000
    assert not await automation.run(JobType.MONTHLY_CLOSING)


async def test_failed_closing_delivery_does_not_repeat_financial_transfer(core, automated):
    automation, sink = automated
    await record(core[1], income(10000))
    set_local(core, date(2026, 12, 1))
    sink.fail = True
    assert not await automation.run(JobType.MONTHLY_CLOSING)
    assert sink.attempts == 3
    assert (await core[1].reconstruct()).balances == Balances(0, 10000)
    sink.fail = False
    assert await automation.run(JobType.MONTHLY_CLOSING)
    assert (await core[1].reconstruct()).balances == Balances(0, 10000)
    assert len(sink.messages) == 1


async def test_monthly_report_includes_actuals_categories_rate_and_savings(core, automated):
    automation, sink = automated
    await record(core[1], income(80000), expense(20000))
    set_local(core, date(2026, 12, 1), 9)
    assert await automation.run(JobType.MONTHLY_REPORT)
    body = "".join(sink.messages)
    for expected in (
        "Income: €800.00",
        "Expenses: €200.00",
        "Net savings: €600.00",
        "75.00%",
        "Accumulated savings at closing: €600.00",
    ):
        assert expected in body
    assert "2026-11-01 – 2026-11-30" in body


async def test_zero_income_month_has_undefined_rate(core, automated):
    automation, sink = automated
    await record(core[1], income(1000, date(2026, 10, 1)))
    await record(core[1], expense(500), authorize_savings=True)
    set_local(core, date(2026, 12, 1), 9)
    await automation.run(JobType.MONTHLY_REPORT)
    assert "Savings rate: —" in "".join(sink.messages)


@pytest.mark.parametrize(
    "kind", [JobType.DAILY_REMINDER, JobType.MONTHLY_CLOSING, JobType.MONTHLY_REPORT]
)
async def test_missed_nonweekly_notifications_are_not_recovered(core, automated, kind):
    automation, sink = automated
    await record(core[1], income(10000))
    set_local(core, date(2027, 2, 3), 12)
    assert not await automation.run(kind)
    assert not sink.messages
    result = await core[1].reconstruct()
    assert result.balances == Balances(0, 10000)
    assert [closing.month for closing in result.closings] == ["2026-11", "2026-12", "2027-01"]


async def test_pending_expense_and_income_do_not_suppress_daily_reminder(core, automated):
    automation, sink = automated
    await record(core[1], income(10000))
    await core[1].prepare(create_batch(expense(1000)))
    set_local(core, date(2026, 11, 28), 21)
    assert await automation.run(JobType.DAILY_REMINDER)
    assert sink.messages == ["Hey, did you spend any money today?"]
    assert not await automation.run(JobType.DAILY_REMINDER)


async def test_confirmed_expense_suppresses_reminder(core, automated):
    automation, sink = automated
    await record(core[1], income(10000), expense(1000))
    set_local(core, date(2026, 11, 28), 21)
    assert not await automation.run(JobType.DAILY_REMINDER)
    assert not sink.messages
    async with core[0].transaction() as repo:
        assert (
            await repo.execution(JobType.DAILY_REMINDER, "2026-11-28")
        ).status == JobStatus.SUPPRESSED


async def test_expense_on_another_effective_date_does_not_suppress_today(core, automated):
    automation, sink = automated
    await record(core[1], income(10000, date(2026, 11, 27)), expense(1000, date(2026, 11, 27)))
    set_local(core, date(2026, 11, 28), 21)
    assert await automation.run(JobType.DAILY_REMINDER)


async def test_recovery_sends_only_latest_week_and_repeated_restart_is_noop(core, automated):
    automation, sink = automated
    await record(core[1], income(10000))
    set_local(core, date(2026, 12, 15), 12)
    assert await automation.recover()
    assert len(sink.messages) == 1
    assert "2026-12-07 – 2026-12-13" in sink.messages[0]
    assert "Recovered/recomputed" in sink.messages[0]
    assert not await AutomationService(core[1], sink.send).recover()
    async with core[0].transaction() as repo:
        executions = await repo.executions(JobType.WEEKLY_REPORT)
        assert [row.period_key for row in executions if row.status == JobStatus.NOTIFIED] == [
            "2026-W50"
        ]
        assert any(row.status == JobStatus.SKIPPED for row in executions)
        for kind in (JobType.MONTHLY_REPORT, JobType.MONTHLY_CLOSING, JobType.DAILY_REMINDER):
            assert not await repo.executions(kind)


async def test_no_report_before_tracking_and_new_sunday_evening_does_not_catch_up(core, automated):
    automation, sink = automated
    # The latest cutoff precedes initial tracking, so there is no report to recover.
    assert not await automation.recover()
    assert not sink.messages
    set_local(core, date(2026, 11, 29), 20)
    async with core[0].transaction() as repo:
        await repo.set_setting("tracking_started_at", core[2].value.isoformat())
    assert not await automation.recover()
    assert not sink.messages


async def test_failed_weekly_delivery_can_be_recovered_after_restart(core, automated):
    automation, sink = automated
    set_local(core, date(2026, 11, 29), 18)
    sink.fail = True
    assert not await automation.run(JobType.WEEKLY_REPORT)
    sink.fail = False
    set_local(core, date(2026, 11, 30), 12)
    assert await AutomationService(core[1], sink.send).recover()
    assert "Recovered/recomputed" in sink.messages[-1]


async def test_persisted_chunk_progress_prevents_resending_accepted_parts(core, automated):
    automation, sink = automated
    await record(core[1], income(10000), replace(expense(1000), description="😀" * 4500))
    set_local(core, date(2026, 11, 29), 18)
    sink.fail_after = 1
    assert not await automation.run(JobType.WEEKLY_REPORT)
    async with core[0].transaction() as repo:
        job = await repo.execution(JobType.WEEKLY_REPORT, "2026-W48")
    assert job.delivery_cursor == 1 and len(job.payload.parts) > 1
    first = sink.messages[0]
    sink.fail_after = None
    assert await automation.run(JobType.WEEKLY_REPORT)
    assert sink.messages == list(job.payload.parts)
    assert sink.messages.count(first) == 1


async def test_notifications_use_saved_language_and_never_require_ai(core, automated):
    automation, sink = automated
    async with core[0].transaction() as repo:
        await repo.set_setting("preferred_language", "sr")
    set_local(core, date(2026, 11, 28), 21)
    assert await automation.run(JobType.DAILY_REMINDER)
    assert sink.messages == ["Hej, da li ste danas potrošili novac?"]
