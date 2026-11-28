import asyncio
import json
import time

import pytest

from app import runtime_health
from app.runtime_health import RuntimeHealth, healthy


async def test_readiness_heartbeat_and_shutdown(tmp_path, monkeypatch):
    health = RuntimeHealth(tmp_path / "runtime" / "health.json")
    assert not healthy(health.path)
    await health.mark_ready()
    assert healthy(health.path)
    before = health.path.read_text()
    monkeypatch.setattr(runtime_health, "HEARTBEAT_SECONDS", 0.01)
    task = asyncio.create_task(health.heartbeat())
    try:
        await asyncio.sleep(0.025)
        assert healthy(health.path) and health.path.read_text() != before
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        health.clear()
    assert not healthy(health.path)


@pytest.mark.parametrize(
    "value",
    [
        "not JSON",
        "{}",
        "[]",
        "null",
        json.dumps({"ready": False, "pid": 12, "heartbeat": time.monotonic()}),
        json.dumps({"ready": True, "pid": 12, "heartbeat": time.monotonic() - 60}),
        json.dumps({"ready": True, "pid": 12, "heartbeat": time.monotonic() + 100}),
    ],
)
def test_unready_stale_future_or_corrupt_marker_is_unhealthy(tmp_path, value):
    path = tmp_path / "health.json"
    path.write_text(value)
    assert not healthy(path)
