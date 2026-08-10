from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

SENSITIVE_KEY_PARTS = (
    "authorization",
    "cookie",
    "credential",
    "password",
    "private_config",
    "secret",
    "token",
    "api_key",
)
BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[a-z0-9._~+\-/]+=*")
SENSITIVE_QUERY_PATTERN = re.compile(
    r"(?i)([?&](?:ticket|token|access_token|api[_-]?key|authorization)=)[^&\s\"']*"
)
REDACTED = "[REDACTED]"


def redact(value: Any, key: str | None = None) -> Any:
    """Recursively redact credential-bearing keys and bearer values."""

    normalized_key = (key or "").lower()
    if any(part in normalized_key for part in SENSITIVE_KEY_PARTS):
        return REDACTED
    if isinstance(value, Mapping):
        return {str(item_key): redact(item_value, str(item_key)) for item_key, item_value in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        without_bearer = BEARER_PATTERN.sub("Bearer [REDACTED]", value)
        return SENSITIVE_QUERY_PATTERN.sub(lambda match: f"{match.group(1)}{REDACTED}", without_bearer)
    return value


class JsonFormatter(logging.Formatter):
    """Compact JSON logs with positive, redacted structured fields."""

    _reserved = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        extras = {
            key: value
            for key, value in record.__dict__.items()
            if key not in self._reserved and not key.startswith("_")
        }
        if extras:
            payload["context"] = redact(extras)
        if record.exc_info:
            payload["error_type"] = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
        return json.dumps(payload, separators=(",", ":"), default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(logger_name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
        uvicorn_logger.setLevel(level.upper())
    logging.getLogger("uvicorn.access").disabled = True
