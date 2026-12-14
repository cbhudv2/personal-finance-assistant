"""Metadata-only logging: never serialize SDK errors, messages or payloads."""

import json
import logging
from datetime import UTC, datetime

EVENTS = frozenset(
    {
        "configuration_validated",
        "application_started",
        "application_shutdown",
        "cloudflare_smoke_passed",
        "cloudflare_smoke_failed",
        "financial_replay_completed",
        "monthly_closing_completed",
        "telegram_request_failed",
        "telegram_delivery_failed",
        "ai_request_completed",
        "ai_request_failed",
        "ai_normalization_rejected",
        "scheduled_job_completed",
        "scheduled_job_failed",
        "notification_failed",
    }
)


class MetadataFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Do not format arbitrary log messages or exception text from dependencies.
        event = (
            record.msg if isinstance(record.msg, str) and record.msg in EVENTS else "external_log"
        )
        fields: dict[str, str | int] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "event": event,
        }
        for key in ("status", "error_class", "duration_ms"):
            value = getattr(record, key, None)
            if isinstance(value, int) or (
                isinstance(value, str) and value.isidentifier() and len(value) < 80
            ):
                fields[key] = value
        return json.dumps(fields)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(MetadataFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
