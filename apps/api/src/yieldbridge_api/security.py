from __future__ import annotations

import hashlib
import hmac

from fastapi import Header, HTTPException, status
from pydantic import SecretStr

MAX_AUTHORIZATION_LENGTH = 1024


def _bearer_value(authorization: str | None) -> str:
    candidate = authorization or ""
    if len(candidate) > MAX_AUTHORIZATION_LENGTH:
        return ""
    scheme, separator, token = candidate.partition(" ")
    if separator != " " or scheme.lower() != "bearer" or not token or " " in token:
        return ""
    return token


def constant_time_service_token_matches(provided: str, configured: SecretStr) -> bool:
    """Hash both bounded values before a fixed-length constant-time comparison."""

    expected_value = configured.get_secret_value()
    provided_digest = hashlib.sha256(provided.encode("utf-8")).digest()
    expected_digest = hashlib.sha256(expected_value.encode("utf-8")).digest()
    return bool(expected_value) and hmac.compare_digest(provided_digest, expected_digest)


def require_simulator_service_token(
    configured: SecretStr,
    authorization: str | None,
) -> None:
    if not constant_time_service_token_matches(_bearer_value(authorization), configured):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "invalid_credentials", "message": "Invalid service credentials"},
            headers={"WWW-Authenticate": "Bearer"},
        )


def authorization_header(authorization: str | None = Header(default=None)) -> str | None:
    return authorization

