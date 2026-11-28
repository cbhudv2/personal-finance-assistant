from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from pydantic import Field

from app.domain.models import Balances, MonthlyClosing, Transaction
from app.services.contracts import StrictModel


class JobType(StrEnum):
    MONTHLY_CLOSING = "monthly_closing"
    MONTHLY_REPORT = "monthly_report"
    WEEKLY_REPORT = "weekly_report"
    DAILY_REMINDER = "daily_reminder"


class JobStatus(StrEnum):
    PENDING = "pending"
    EXECUTED = "executed"
    NOTIFIED = "notified"
    SUPPRESSED = "suppressed"
    SKIPPED = "skipped"
    FAILED = "failed"


class JobPayload(StrictModel):
    parts: tuple[str, ...] = Field(min_length=1)


@dataclass(frozen=True)
class ScheduledExecution:
    job_type: JobType
    period_key: str
    status: JobStatus
    executed_at: datetime | None = None
    notified_at: datetime | None = None
    payload: JobPayload | None = None
    delivery_cursor: int = 0


@dataclass(frozen=True)
class AnalyticsSnapshot:
    as_of: datetime
    tracking_started_at: datetime
    language: str
    balances: Balances
    transactions: tuple[Transaction, ...]
    closings: tuple[MonthlyClosing, ...]
