import json
import logging

from app.logging_config import MetadataFormatter


def test_logs_never_include_arbitrary_messages_or_exceptions():
    record = logging.LogRecord(
        "httpx", logging.ERROR, __file__, 1, "API key secret; conversation text", (), None
    )
    record.exc_text = "secret SDK error payload"
    output = MetadataFormatter().format(record)
    assert "secret" not in output
    assert "conversation" not in output
    assert json.loads(output)["event"] == "external_log"


def test_known_events_preserve_safe_metadata_only():
    record = logging.LogRecord(
        "app", logging.INFO, __file__, 1, "nararouter_smoke_failed", (), None
    )
    record.error_class = "TimeoutError"
    record.duration_ms = 123
    record.payload = "private data"
    result = json.loads(MetadataFormatter().format(record))
    assert result["error_class"] == "TimeoutError"
    assert result["duration_ms"] == 123
    assert "payload" not in result
