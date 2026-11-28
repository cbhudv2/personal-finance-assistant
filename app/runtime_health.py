"""Local readiness and event-loop heartbeat; no remote API dependency."""

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path

DEFAULT_PATH = Path(tempfile.gettempdir()) / "finance-assistant" / "health.json"
HEARTBEAT_SECONDS = 10
MAX_AGE_SECONDS = 45


class RuntimeHealth:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.ready = False

    def clear(self) -> None:
        self.ready = False
        self.path.unlink(missing_ok=True)

    def pulse(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"ready": True, "pid": os.getpid(), "heartbeat": time.monotonic()}),
            encoding="utf-8",
        )
        temporary.replace(self.path)

    async def mark_ready(self, **kwargs: object) -> None:
        self.pulse()
        self.ready = True

    async def heartbeat(self) -> None:
        while True:
            if self.ready:
                self.pulse()
            await asyncio.sleep(HEARTBEAT_SECONDS)


def healthy(path: Path = DEFAULT_PATH) -> bool:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        age = time.monotonic() - state["heartbeat"]
        return state["ready"] is True and type(state["pid"]) is int and 0 <= age <= MAX_AGE_SECONDS
    except (OSError, ValueError, KeyError, TypeError):
        return False


def main() -> int:
    return 0 if healthy(Path(os.environ.get("HEALTH_STATE_PATH", str(DEFAULT_PATH)))) else 1


if __name__ == "__main__":
    raise SystemExit(main())
