from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from yieldbridge_api.stage5_operations import (
    FactoryPage,
    OperationError,
    QuarantineEntry,
    list_quarantine,
    require_utc_window,
    sanitize_audit_details,
    station_telemetry,
)


NOW = datetime(2026, 8, 6, 10, 0, tzinfo=UTC)


class Result:
    def __init__(self, *, rows=(), first=None, scalar=None, one=None):
        self._rows = list(rows)
        self._first = first
        self._scalar = scalar
        self._one = one

    def all(self):
        return list(self._rows)

    def first(self):
        return self._first

    def scalar_one_or_none(self):
        return self._scalar

    def one(self):
        return self._one


class Connection:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[tuple[str, dict[str, object]]] = []

    def execute(self, statement, params=None):
        sql = str(statement)
        values = dict(params or {})
        self.calls.append((sql, values))
        return self.handler(sql, values)


class ConnectContext:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, *_):
        return False


class Engine:
    def __init__(self, connection):
        self.connection = connection

    def connect(self):
        return ConnectContext(self.connection)


def test_closed_models_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        FactoryPage.model_validate({"items": [], "next_cursor": None, "private_truth": "no"})
    with pytest.raises(ValidationError):
        QuarantineEntry.model_validate({
            "quarantine_id": "q1", "received_at": NOW, "topic": "safe/topic",
            "raw_sha256": "a" * 64, "event_id_if_parseable": None,
            "reason_code": "invalid_hmac", "redacted_excerpt": None,
            "resolution_status": "open", "run_id_if_parseable": "forbidden",
        })


def test_raw_telemetry_window_requires_offsets_and_caps_at_24_hours() -> None:
    assert require_utc_window(NOW, NOW + timedelta(hours=24))[1] == NOW + timedelta(hours=24)
    with pytest.raises(OperationError, match="24 hours") as too_large:
        require_utc_window(NOW, NOW + timedelta(hours=24, microseconds=1))
    assert too_large.value.code == "window_too_large"
    with pytest.raises(OperationError) as naive:
        require_utc_window(NOW.replace(tzinfo=None), NOW)
    assert naive.value.code == "invalid_window"


def test_telemetry_filter_pagination_and_public_projection() -> None:
    rows = [SimpleNamespace(
        telemetry_id=f"tel_{index}", source_event_id=f"evt_{index}", station_id="TST-01",
        device_id=f"DEV-01ABCDEF-0001-000{index}", lot_id="LOT-01ABCDEF-0001",
        site_id=3, measurement_name="chamber_temperature_c", value=25.0 + index,
        unit="degC", quality="valid", event_timestamp=NOW - timedelta(seconds=index),
        sequence_number=index,
    ) for index in (1, 2)]

    def handler(sql, _params):
        if "SELECT 1 FROM stations" in sql:
            return Result(scalar=1)
        if "stage5:station-telemetry" in sql:
            return Result(rows=rows)
        raise AssertionError(sql)

    connection = Connection(handler)
    page = station_telemetry(
        Engine(connection), station_id="TST-01", start=NOW - timedelta(hours=1), end=NOW,
        measurement="chamber_temperature_c", site_id=3, cursor=None, limit=1,
    )
    assert len(page.items) == 1
    assert page.next_cursor == "tel_1"
    assert page.items[0].event_id == "evt_1"
    assert page.items[0].measurement.unit == "degC"
    query, params = next(call for call in connection.calls if "stage5:station-telemetry" in call[0])
    assert "private." not in query
    assert params["measurement"] == "chamber_temperature_c"
    assert params["site_id"] == 3


def test_telemetry_rejects_unregistered_station_measurement_before_query() -> None:
    connection = Connection(lambda *_: (_ for _ in ()).throw(AssertionError("must not query")))
    with pytest.raises(OperationError) as error:
        station_telemetry(
            Engine(connection), station_id="PKG-01", start=NOW, end=NOW,
            measurement="secret_fault_setting", site_id=None, cursor=None, limit=50,
        )
    assert error.value.code == "invalid_measurement"


def test_quarantine_is_paginated_and_defensively_redacted() -> None:
    rows = [
        SimpleNamespace(
            id="q1", received_at=NOW, topic="yieldbridge/v1/SIM-FAB-01/PKG-01/telemetry",
            raw_sha256="a" * 64, event_id_if_parseable="evt_x", reason_code="invalid_hmac",
            redacted_excerpt='{"api_key":"must-never-leak"}', resolution_status="open",
        ),
        SimpleNamespace(
            id="q2", received_at=NOW - timedelta(seconds=1), topic="safe/topic",
            raw_sha256="b" * 64, event_id_if_parseable=None, reason_code="invalid_json",
            redacted_excerpt="safe excerpt", resolution_status="reviewed",
        ),
    ]
    connection = Connection(lambda sql, _params: Result(rows=rows) if "stage5:list-quarantine" in sql else None)
    page = list_quarantine(
        Engine(connection), reason_code=None, resolution_status=None, cursor=None, limit=1,
    )
    assert page.next_cursor == "q1"
    assert page.items[0].redacted_excerpt == "[redacted]"
    assert "run_id_if_parseable" not in page.items[0].model_dump()


def test_audit_details_are_positive_allowlisted_and_flat() -> None:
    safe = sanitize_audit_details({
        "target_status": "acknowledged", "simulated": True, "note": "reviewed",
        "private_config": {"secret": 1}, "formula_id": "hidden", "unknown": "drop",
        "health": {"nested": "drop"}, "provider": "api_key must not be logged",
    })
    assert safe == {
        "target_status": "acknowledged", "simulated": True, "note": "reviewed",
        "provider": "[redacted]",
    }


def test_stage5_migration_is_public_only_append_only_and_indexed() -> None:
    migration = Path(__file__).parents[3] / "infra" / "postgres" / "04-stage5-operations.sql"
    sql = migration.read_text(encoding="utf-8")
    assert "CREATE TABLE maintenance_events" in sql
    assert "REVOKE UPDATE, DELETE ON maintenance_events" in sql
    assert "telemetry_station_measurement_time_idx" in sql
    assert "quarantined_events_reason_received_idx" in sql
    assert "recorded_by text NOT NULL REFERENCES users(id)" in sql
    assert "CREATE TABLE users" not in sql
    assert "private." not in sql
