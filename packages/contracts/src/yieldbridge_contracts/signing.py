from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

import rfc8785

from yieldbridge_contracts.events import MAX_SAFE_INTEGER


class DuplicateJsonKeyError(ValueError):
    pass


class UnsafeIntegerError(ValueError):
    pass


def _pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJsonKeyError(key)
        result[key] = value
    return result


def _safe_integer(raw: str) -> int:
    value = int(raw)
    if not -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
        raise UnsafeIntegerError(raw)
    return value


def _invalid_constant(raw: str) -> None:
    raise ValueError(f"invalid JSON number: {raw}")


def parse_json_strict(raw: bytes) -> dict[str, Any]:
    text = raw.decode("utf-8", errors="strict")
    parsed = json.loads(
        text,
        object_pairs_hook=_pairs_without_duplicates,
        parse_int=_safe_integer,
        parse_constant=_invalid_constant,
    )
    if not isinstance(parsed, dict):
        raise ValueError("event must be a JSON object")
    # RFC 8785 encoding also rejects lone surrogates and non-finite floats.
    rfc8785.dumps(parsed)
    return parsed


def canonical_unsigned(event: dict[str, Any]) -> bytes:
    unsigned = dict(event)
    unsigned.pop("signature", None)
    return rfc8785.dumps(unsigned)


def sign_event(event: dict[str, Any], secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), canonical_unsigned(event), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def verify_event_signature(event: dict[str, Any], secret: str) -> bool:
    provided = event.get("signature")
    if not isinstance(provided, str):
        return False
    return hmac.compare_digest(provided, sign_event(event, secret))


def canonical_complete_sha256(event: dict[str, Any]) -> str:
    return hashlib.sha256(rfc8785.dumps(event)).hexdigest()
