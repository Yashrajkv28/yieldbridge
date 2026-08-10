from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_state_path() -> str:
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return str(base / "YieldBridgeSimulator" / "state" / "runtime-checkpoint.json")
    xdg_state_home = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg_state_home) if xdg_state_home else Path.home() / ".local" / "state"
    return str(base / "yieldbridge-simulator" / "runtime-checkpoint.json")


class SimulatorSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: str = Field(default="local", validation_alias="YIELDBRIDGE_ENV")
    log_level: str = "INFO"
    api_internal_base_url: str = "http://api:8000/internal/v1/simulator"
    api_health_url: str = "http://api:8000/api/v1/health/live"
    mqtt_host: str = "mosquitto"
    mqtt_port: int = Field(default=1883, ge=1, le=65535)
    simulator_service_token: SecretStr = SecretStr("")
    mqtt_hmac_key_id: str = Field(default="local-v1", min_length=1, max_length=40)
    mqtt_hmac_secret: SecretStr = SecretStr("")
    simulator_instance_id: str = Field(default="simulator-local-1", min_length=8, max_length=80)
    simulator_poll_interval_seconds: float = Field(default=2.0, ge=0.25, le=60)
    simulator_command_poll_interval_seconds: float = Field(default=0.25, ge=0.05, le=10)
    simulator_base_event_interval_seconds: float = Field(default=0.1, ge=0, le=10)
    simulator_initial_ack_retries: int = Field(default=3, ge=1, le=3)
    simulator_command_poll_retries: int = Field(default=3, ge=1, le=3)
    simulator_command_ack_retries: int = Field(default=3, ge=1, le=3)
    simulator_heartbeat_path: str = "/tmp/yieldbridge-simulator-heartbeat"
    simulator_state_path: str = _default_state_path()


@lru_cache(maxsize=1)
def get_settings() -> SimulatorSettings:
    return SimulatorSettings()
