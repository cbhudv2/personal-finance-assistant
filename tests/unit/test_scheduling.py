from datetime import UTC, date, datetime, timedelta

from app.domain.models import Balances, Transaction
from app.scheduler.setup import SchedulerRuntime, job_triggers
from app.services.calendar_reports import build_calendar_report
from app.services.intelligence_contracts import CategoryChange
from app.services.periods import job_period, latest_weekly_due
from app.services.scheduled import AnalyticsSnapshot, JobType
from app.services.transactions import LOCAL_TIMEZONE
from tests.fixtures.finance import expense, income


def test_cron_times_use_named_sunday_and_podgorica_across_dst():
    triggers = job_triggers()
    for now, offset in [
        (datetime(2027, 3, 27, tzinfo=UTC), 2),
        (datetime(2027, 10, 30, tzinfo=UTC), 1),
    ]:
        weekly = triggers[JobType.WEEKLY_REPORT].get_next_fire_time(None, now)
        assert weekly.weekday() == 6 and weekly.hour == 18
        assert weekly.utcoffset() == timedelta(hours=offset)
    start = datetime(2027, 3, 27, 22, tzinfo=LOCAL_TIMEZONE)
    daily = triggers[JobType.DAILY_REMINDER].get_next_fire_time(None, start)
    assert daily.hour == 21 and daily.date() == date(2027, 3, 28)
    assert daily.astimezone(UTC).hour == 19


def test_monthly_triggers_and_iso_year_keys():
    now = datetime(2027, 12, 31, 12, tzinfo=LOCAL_TIMEZONE)
    triggers = job_triggers()
    assert triggers[JobType.MONTHLY_CLOSING].get_next_fire_time(None, now) == datetime(
        2028, 1, 1, tzinfo=LOCAL_TIMEZONE
    )
    assert triggers[JobType.MONTHLY_REPORT].get_next_fire_time(None, now).hour == 9
    assert (
        job_period(JobType.WEEKLY_REPORT, datetime(2027, 1, 3, 18, tzinfo=LOCAL_TIMEZONE))
        == "2026-W53"
    )
    assert (
        job_period(JobType.MONTHLY_CLOSING, datetime(2027, 1, 1, tzinfo=LOCAL_TIMEZONE))
        == "2026-12"
    )


def test_weekly_recovery_selects_cutoff_only_once_it_has_elapsed():
    before = datetime(2026, 11, 29, 17, 59, tzinfo=LOCAL_TIMEZONE)
    assert latest_weekly_due(before).date() == date(2026, 11, 22)
    assert latest_weekly_due(before + timedelta(minutes=1)).date() == date(2026, 11, 29)


def test_weekly_cutoff_excludes_later_confirmations_and_recovery_is_labelled():
    due = datetime(2026, 11, 29, 18, tzinfo=LOCAL_TIMEZONE)
    ledger = (
        Transaction(
            1, income(10000, date(2026, 11, 1)), created_at=datetime(2026, 11, 1, tzinfo=UTC)
        ),
        Transaction(
            2, expense(1000, date(2026, 11, 20)), created_at=datetime(2026, 11, 20, tzinfo=UTC)
        ),
        Transaction(3, expense(2000, date(2026, 11, 29)), created_at=due - timedelta(hours=1)),
        Transaction(4, expense(3000, date(2026, 11, 29)), created_at=due + timedelta(minutes=1)),
    )
    snapshot = AnalyticsSnapshot(
        due + timedelta(hours=1),
        datetime(2026, 11, 1, tzinfo=UTC),
        "en",
        Balances(4000),
        ledger,
        (),
    )
    normal = build_calendar_report(snapshot, JobType.WEEKLY_REPORT, due)
    recovered = build_calendar_report(snapshot, JobType.WEEKLY_REPORT, due, recovered=True)
    assert normal.summary.expense_cents == 2000
    assert normal.previous_expense_cents == 1000
    assert normal.expense_change_percent == 100
    category_change = next(item for item in normal.observations if isinstance(item, CategoryChange))
    assert category_change.current_cents == normal.summary.expense_cents
    assert category_change.previous_cents == normal.previous_expense_cents
    assert recovered.summary.expense_cents == 5000 and recovered.recomputed
    assert recovered.biggest.id == 4
    recovered_change = next(
        item for item in recovered.observations if isinstance(item, CategoryChange)
    )
    assert recovered_change.current_cents == 5000


async def test_scheduler_registers_one_instance_per_job_and_shuts_down():
    class Automation:
        async def run(self, kind):
            raise AssertionError("No scheduled job should execute in this setup test")

    runtime = SchedulerRuntime(Automation())
    runtime.start()
    jobs = runtime.scheduler.get_jobs()
    assert {job.id for job in jobs} == {kind.value for kind in JobType}
    assert all(job.coalesce and job.max_instances == 1 for job in jobs)
    await runtime.close()
    assert not runtime.scheduler.running
