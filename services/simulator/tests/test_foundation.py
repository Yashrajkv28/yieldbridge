from datetime import UTC, datetime, timedelta
import json
import logging
from pathlib import Path

from yieldbridge_simulator.config import SimulatorSettings
from yieldbridge_simulator.healthcheck import heartbeat_is_healthy
from yieldbridge_simulator.logging_config import JsonFormatter
from yieldbridge_simulator.service import collect_status, write_heartbeat


def test_simulator_settings_mask_service_token() -> None:
    settings = SimulatorSettings(_env_file=None, simulator_service_token="local-secret")

    assert "local-secret" not in repr(settings)
    assert settings.mqtt_host == "mosquitto"


def test_health_loop_can_write_heartbeat(tmp_path: Path) -> None:
    heartbeat = tmp_path / "heartbeat"
    now = datetime.now(UTC)
    write_heartbeat(
        heartbeat,
        {"timestamp": now.isoformat(), "api_live": True, "mqtt_ready": True, "publishing": False},
    )

    assert heartbeat.exists()
    payload = json.loads(heartbeat.read_text(encoding="utf-8"))
    assert payload == {
        "timestamp": now.isoformat(),
        "api_live": True,
        "mqtt_ready": True,
        "publishing": False,
    }


def test_collect_status_records_api_and_mqtt_dependency_state(monkeypatch) -> None:
    settings = SimulatorSettings(_env_file=None)
    monkeypatch.setattr("yieldbridge_simulator.service.api_is_live", lambda value: False)
    monkeypatch.setattr("yieldbridge_simulator.service.mqtt_is_ready", lambda value: True)

    status = collect_status(settings)

    assert status["api_live"] is False
    assert status["mqtt_ready"] is True
    assert status["publishing"] is False


def test_healthcheck_requires_fresh_api_and_mqtt_success(tmp_path: Path) -> None:
    now = datetime(2026, 8, 5, 12, 0, tzinfo=UTC)
    path = tmp_path / "heartbeat"

    healthy = {"timestamp": now.isoformat(), "api_live": True, "mqtt_ready": True, "publishing": False}
    write_heartbeat(path, healthy)
    assert heartbeat_is_healthy(path, 15, now=now) is True

    write_heartbeat(path, healthy | {"api_live": False})
    assert heartbeat_is_healthy(path, 15, now=now) is False

    write_heartbeat(path, healthy | {"mqtt_ready": False})
    assert heartbeat_is_healthy(path, 15, now=now) is False

    write_heartbeat(path, healthy | {"timestamp": (now - timedelta(seconds=16)).isoformat()})
    assert heartbeat_is_healthy(path, 15, now=now) is False


def test_simulator_json_logging_preserves_extras_and_redacts_secrets() -> None:
    record = logging.LogRecord(
        name="yieldbridge.simulator",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="poll used Bearer message-secret",
        args=(),
        exc_info=None,
    )
    record.instance_id = "simulator-1"
    record.context = {"api_live": True, "service_token": "token-secret"}

    rendered = JsonFormatter().format(record)
    payload = json.loads(rendered)

    assert "message-secret" not in rendered
    assert "token-secret" not in rendered
    assert payload["context"]["instance_id"] == "simulator-1"
    assert payload["context"]["context"]["api_live"] is True
    assert payload["context"]["context"]["service_token"] == "[REDACTED]"
