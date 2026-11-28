"""Durable scheduled execution with separate, resumable notification delivery."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from app.domain.enums import TransactionType
from app.localization import catalog, split_text
from app.services.calendar_reports import build_calendar_report
from app.services.periods import job_period, latest_weekly_due, scheduled_due
from app.services.report_templates import calendar_report_text, closing_text
from app.services.scheduled import JobPayload, JobStatus, JobType, ScheduledExecution
from app.services.transactions import LOCAL_TIMEZONE, FinancialService

logger = logging.getLogger(__name__)
DISPATCH_GRACE_SECONDS = 60


class AutomationService:
    def __init__(self, financial: FinancialService, send: Callable[[str], Awaitable[None]]) -> None:
        self.financial, self.send = financial, send
        self.job_lock = asyncio.Lock()

    async def run(self, kind: JobType, *, recovered: bool = False) -> bool:
        if recovered and kind != JobType.WEEKLY_REPORT:
            raise ValueError("Only the latest weekly report is recovered")
        async with self.job_lock:
            now = self.financial._now()
            due = scheduled_due(kind, now)
            elapsed = (now - due.astimezone(UTC)).total_seconds()
            if not recovered and not 0 <= elapsed < DISPATCH_GRACE_SECONDS:
                await self.financial.reconstruct()
                return False
            execution = await self._prepare(kind, due, now, recovered)
            if execution.status in {JobStatus.NOTIFIED, JobStatus.SUPPRESSED, JobStatus.SKIPPED}:
                return False
            return await self._deliver(execution)

    async def _prepare(
        self, kind: JobType, due: datetime, now: datetime, recovered: bool
    ) -> ScheduledExecution:
        key = job_period(kind, due)
        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
            snapshot = await self.financial._analytics_in(repo, now)
            existing = await repo.execution(kind, key)
            if existing and (
                existing.status in {JobStatus.NOTIFIED, JobStatus.SUPPRESSED, JobStatus.SKIPPED}
                or not recovered
                and existing.payload is not None
            ):
                return existing
            body = None
            status = JobStatus.SKIPPED
            tracked = snapshot.tracking_started_at.astimezone(LOCAL_TIMEZONE)
            if kind == JobType.MONTHLY_CLOSING:
                closing = next((item for item in snapshot.closings if item.month == key), None)
                if closing:
                    body = closing_text(closing, snapshot.language)
            elif kind == JobType.DAILY_REMINDER:
                has_expense = any(
                    item.draft.type == TransactionType.EXPENSE
                    and item.draft.transaction_date == due.date()
                    for item in snapshot.transactions
                )
                if has_expense:
                    status = JobStatus.SUPPRESSED
                elif due >= tracked:
                    body = catalog(snapshot.language)["daily_reminder"]
            elif (kind == JobType.WEEKLY_REPORT and due >= tracked) or (
                kind == JobType.MONTHLY_REPORT
                and (due.date().replace(day=1) - timedelta(days=1)) >= tracked.date()
            ):
                body = calendar_report_text(
                    build_calendar_report(snapshot, kind, due, recovered), snapshot.language
                )
            execution = ScheduledExecution(
                kind,
                key,
                JobStatus.EXECUTED if body else status,
                executed_at=now,
                payload=JobPayload(parts=tuple(split_text(body))) if body else None,
            )
            await repo.save_execution(execution)
            return execution

    async def _deliver(self, execution: ScheduledExecution) -> bool:
        if execution.payload is None:
            return False
        parts = execution.payload.parts
        for index in range(execution.delivery_cursor, len(parts)):
            for attempt in range(3):
                try:
                    await self.send(parts[index])
                    break
                except Exception as error:
                    logger.warning(
                        "notification_failed", extra={"error_class": type(error).__name__}
                    )
                    if attempt == 2:
                        execution = replace(execution, status=JobStatus.FAILED)
                        async with self.financial.write_lock, self.financial.unit_of_work() as repo:
                            await repo.save_execution(execution)
                        return False
                    await asyncio.sleep(0.1 * (attempt + 1))
            last = index + 1 == len(parts)
            execution = replace(
                execution,
                delivery_cursor=index + 1,
                status=JobStatus.NOTIFIED if last else JobStatus.EXECUTED,
                notified_at=self.financial._now() if last else None,
            )
            async with self.financial.write_lock, self.financial.unit_of_work() as repo:
                await repo.save_execution(execution)
        logger.info("scheduled_job_completed", extra={"status": execution.job_type.value})
        return True

    async def recover(self) -> bool:
        """Discard old backlog and recover only the latest due weekly period."""
        async with self.job_lock:
            now = self.financial._now()
            latest = latest_weekly_due(now)
            async with self.financial.write_lock, self.financial.unit_of_work() as repo:
                snapshot = await self.financial._analytics_in(repo, now)
                started = snapshot.tracking_started_at.astimezone(LOCAL_TIMEZONE)
                due = latest_weekly_due(started)
                if due < started:
                    due += timedelta(days=7)
                existing = {
                    row.period_key: row for row in await repo.executions(JobType.WEEKLY_REPORT)
                }
                while due < latest:
                    key = job_period(JobType.WEEKLY_REPORT, due)
                    old = existing.get(key)
                    if old is None or old.notified_at is None and old.status != JobStatus.SKIPPED:
                        await repo.save_execution(
                            ScheduledExecution(
                                JobType.WEEKLY_REPORT, key, JobStatus.SKIPPED, executed_at=now
                            )
                        )
                    due += timedelta(days=7)
        return await self.run(JobType.WEEKLY_REPORT, recovered=True)
