"""APScheduler 3.x adapter. Job state lives in the application SQLite tables."""

import asyncio
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.services.automation import DISPATCH_GRACE_SECONDS, AutomationService
from app.services.scheduled import JobType
from app.services.transactions import LOCAL_TIMEZONE

logger = logging.getLogger(__name__)


def job_triggers() -> dict[JobType, CronTrigger]:
    return {
        JobType.MONTHLY_CLOSING: CronTrigger(day=1, hour=0, minute=0, timezone=LOCAL_TIMEZONE),
        JobType.MONTHLY_REPORT: CronTrigger(day=1, hour=9, minute=0, timezone=LOCAL_TIMEZONE),
        JobType.WEEKLY_REPORT: CronTrigger(
            day_of_week="sun", hour=18, minute=0, timezone=LOCAL_TIMEZONE
        ),
        JobType.DAILY_REMINDER: CronTrigger(hour=21, minute=0, timezone=LOCAL_TIMEZONE),
    }


class SchedulerRuntime:
    def __init__(self, automation: AutomationService) -> None:
        self.automation = automation
        self.scheduler = AsyncIOScheduler(timezone=LOCAL_TIMEZONE)
        self.running: set[asyncio.Task[object]] = set()

    async def _run(self, kind: JobType) -> None:
        task = asyncio.current_task()
        if task:
            self.running.add(task)
        try:
            await self.automation.run(kind)
        except Exception as error:
            logger.error("scheduled_job_failed", extra={"error_class": type(error).__name__})
        finally:
            if task:
                self.running.discard(task)

    def start(self) -> None:
        for kind, trigger in job_triggers().items():
            self.scheduler.add_job(
                self._run,
                trigger=trigger,
                args=[kind],
                id=kind.value,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=DISPATCH_GRACE_SECONDS,
                replace_existing=True,
            )
        self.scheduler.start()

    async def close(self) -> None:
        if self.scheduler.running:
            self.scheduler.pause()
            self.scheduler.remove_all_jobs()
            self.scheduler.shutdown(wait=False)
            await asyncio.sleep(0)
        for task in tuple(self.running):
            task.cancel()
        if self.running:
            await asyncio.gather(*tuple(self.running), return_exceptions=True)
