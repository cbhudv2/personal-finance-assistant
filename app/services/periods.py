from datetime import date, datetime, time, timedelta

from app.services.scheduled import JobType
from app.services.transactions import LOCAL_TIMEZONE


def previous_month(day: date) -> date:
    return (day.replace(day=1) - timedelta(days=1)).replace(day=1)


def latest_weekly_due(now: datetime) -> datetime:
    local = now.astimezone(LOCAL_TIMEZONE)
    sunday = local.date() - timedelta(days=(local.weekday() + 1) % 7)
    due = datetime.combine(sunday, time(18), LOCAL_TIMEZONE)
    return due if due <= local else due - timedelta(days=7)


def scheduled_due(kind: JobType, now: datetime) -> datetime:
    local = now.astimezone(LOCAL_TIMEZONE)
    if kind == JobType.WEEKLY_REPORT:
        return latest_weekly_due(local)
    if kind == JobType.DAILY_REMINDER:
        return datetime.combine(local.date(), time(21), LOCAL_TIMEZONE)
    return datetime.combine(
        local.date().replace(day=1),
        time(0 if kind == JobType.MONTHLY_CLOSING else 9),
        LOCAL_TIMEZONE,
    )


def job_period(kind: JobType, due: datetime) -> str:
    day = due.astimezone(LOCAL_TIMEZONE).date()
    if kind in {JobType.MONTHLY_CLOSING, JobType.MONTHLY_REPORT}:
        return previous_month(day).strftime("%Y-%m")
    if kind == JobType.DAILY_REMINDER:
        return day.isoformat()
    year, week, _ = day.isocalendar()
    return f"{year:04}-W{week:02}"
