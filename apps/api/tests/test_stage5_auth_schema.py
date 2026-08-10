from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr, ValidationError
import pytest

from yieldbridge_api.auth import AuthToken, User, WsTicket
from yieldbridge_api.config import AppSettings


ROOT = Path(__file__).parents[3]
SCHEMA = ROOT / "infra" / "postgres" / "04-stage5-auth-schema.sql"


def test_stage5_auth_schema_is_append_only_and_hash_only_for_attempts() -> None:
    sql = SCHEMA.read_text(encoding="utf-8")
    assert "CREATE TABLE users" in sql
    assert "password_hash LIKE '$argon2id$%'" in sql
    assert "CREATE TABLE auth_events" in sql
    assert "REVOKE UPDATE, DELETE ON auth_events" in sql
    assert "username_hash" in sql and "fingerprint_hash" in sql
    assert "password text" not in sql.lower()
    assert "CREATE TABLE ws_auth_tickets" in sql
    assert "expires_at <= created_at + interval '60 seconds'" in sql


def test_auth_settings_mask_secrets_and_freeze_security_ttls() -> None:
    settings = AppSettings(
        _env_file=None,
        jwt_secret=SecretStr("j" * 32),
        auth_demo_password=SecretStr("local-demo-only"),
    )
    representation = repr(settings)
    assert "j" * 32 not in representation
    assert "local-demo-only" not in representation
    assert settings.auth_access_ttl_seconds == 900
    assert settings.auth_ws_ticket_ttl_seconds == 60
    assert settings.auth_issuer == "yieldbridge-local"


def test_public_auth_models_are_closed() -> None:
    user = User(id="usr_" + "a" * 32, username="operator", role="operator")
    token = AuthToken(access_token="signed-token", user=user)
    assert token.expires_in == 900 and token.token_type == "bearer"
    assert WsTicket(ticket="x" * 32).expires_in == 60
    with pytest.raises(ValidationError):
        AuthToken.model_validate(token.model_dump() | {"refresh_token": "not-allowed"})
