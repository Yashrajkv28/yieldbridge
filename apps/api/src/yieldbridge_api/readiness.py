from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from yieldbridge_contracts.mqtt import mqtt_connect_probe
from yieldbridge_api.config import AppSettings


class ReadinessProbe(Protocol):
    def check(self) -> dict[str, bool]: ...


@dataclass
class InfrastructureReadinessProbe:
    settings: AppSettings
    _engine: Engine | None = None

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            connect_args: dict[str, float] = {}
            if self.settings.database_url_value.startswith("sqlite"):
                connect_args["timeout"] = self.settings.readiness_timeout_seconds
            self._engine = create_engine(
                self.settings.database_url_value,
                pool_pre_ping=True,
                connect_args=connect_args,
            )
        return self._engine

    def _postgres_ready(self) -> bool:
        try:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    def _mqtt_ready(self) -> bool:
        return mqtt_connect_probe(
            self.settings.mqtt_host,
            self.settings.mqtt_port,
            self.settings.readiness_timeout_seconds,
        )

    def check(self) -> dict[str, bool]:
        return {"postgres": self._postgres_ready(), "mqtt": self._mqtt_ready()}

    def close(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
