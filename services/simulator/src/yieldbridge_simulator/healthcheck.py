from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from yieldbridge_simulator.config import get_settings


def heartbeat_is_healthy(
    path: Path,
    max_age_seconds: float,
    now: datetime | None = None,
) -> bool:
    try:
        payload: Any = json.loads(path.read_text(encoding="utf-8"))
        timestamp = datetime.fromisoformat(payload["timestamp"])
        if timestamp.tzinfo is None or timestamp.utcoffset() != UTC.utcoffset(timestamp):
            return False
        current = now or datetime.now(UTC)
        age = (current - timestamp).total_seconds()
        return (
            0 <= age <= max_age_seconds
            and payload.get("api_live") is True
            and payload.get("mqtt_ready") is True
            and payload.get("publishing") is False
        )
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return False


def main() -> int:
    settings = get_settings()
    heartbeat = Path(settings.simulator_heartbeat_path)
    max_age = max(15.0, settings.simulator_poll_interval_seconds * 4)
    return 0 if heartbeat_is_healthy(heartbeat, max_age) else 1


if __name__ == "__main__":
    sys.exit(main())
