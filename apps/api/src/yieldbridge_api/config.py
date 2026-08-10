from __future__ import annotations

from functools import lru_cache

from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    """Server-owned settings. Secret values remain masked in repr/serialization."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: str = Field(default="local", validation_alias="YIELDBRIDGE_ENV")
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    database_url: SecretStr = SecretStr("sqlite+pysqlite:///./yieldbridge.db")
    truth_database_url: SecretStr = SecretStr("sqlite+pysqlite:///./yieldbridge-truth.db")
    mqtt_host: str = "localhost"
    mqtt_port: int = Field(default=1883, ge=1, le=65535)
    mqtt_keepalive_seconds: int = Field(default=30, ge=5, le=300)
    readiness_timeout_seconds: float = Field(default=1.0, gt=0, le=10)

    simulator_service_token: SecretStr = SecretStr("")
    blinding_secret_versioned: SecretStr = SecretStr("")
    blinding_secret_version_id: str = Field(default="local-v1", min_length=1, max_length=80)
    evaluation_mode: bool = False
    command_ack_timeout_seconds: Literal[5] = 5
    command_max_attempts: Literal[3] = 3
    command_max_age_seconds: Literal[30] = 30
    simulator_degraded_after_seconds: Literal[10] = 10
    simulator_failed_after_seconds: Literal[30] = 30
    mqtt_hmac_key_id: str = Field(default="local-v1", min_length=1, max_length=40)
    mqtt_hmac_secret: SecretStr = SecretStr("")
    mqtt_max_payload_bytes: int = Field(default=131_072, ge=1_024, le=1_048_576)

    jwt_secret: SecretStr = SecretStr("")
    auth_demo_password: SecretStr = SecretStr("")
    auth_issuer: str = Field(default="yieldbridge-local", min_length=1, max_length=120)
    auth_access_ttl_seconds: Literal[900] = 900
    auth_ws_ticket_ttl_seconds: Literal[60] = 60
    auth_login_window_seconds: Literal[300] = 300
    auth_login_max_failures: Literal[5] = 5

    gemini_enabled: bool = False
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-2.5-flash"
    gemini_timeout_seconds: float = Field(default=8.0, ge=1.0, le=30.0)
    gemini_max_attempts: int = Field(default=2, ge=1, le=2)
    gemini_call_limit_per_incident_version: Literal[1] = 1

    @field_validator(
        "command_ack_timeout_seconds",
        "command_max_attempts",
        "command_max_age_seconds",
        "simulator_degraded_after_seconds",
        "simulator_failed_after_seconds",
        "gemini_call_limit_per_incident_version",
        "auth_access_ttl_seconds",
        "auth_ws_ticket_ttl_seconds",
        "auth_login_window_seconds",
        "auth_login_max_failures",
        mode="before",
    )
    @classmethod
    def parse_frozen_integer_environment_values(cls, value: object) -> object:
        """Accept settings' string input while preserving exact literals."""

        if isinstance(value, str) and value.isascii() and value.isdecimal():
            return int(value)
        return value

    @property
    def database_url_value(self) -> str:
        return self.database_url.get_secret_value()

    @property
    def truth_database_url_value(self) -> str:
        return self.truth_database_url.get_secret_value()

    @property
    def blinding_secret_value(self) -> str:
        return self.blinding_secret_versioned.get_secret_value()

    @model_validator(mode="after")
    def validate_runtime_deadline_relationships(self) -> "AppSettings":
        if self.command_ack_timeout_seconds * self.command_max_attempts > self.command_max_age_seconds:
            raise ValueError("retry window must not exceed the absolute command deadline")
        if self.simulator_degraded_after_seconds >= self.simulator_failed_after_seconds:
            raise ValueError("degraded holder threshold must precede failed threshold")
        return self


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    return AppSettings()
