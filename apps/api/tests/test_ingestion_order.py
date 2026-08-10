from __future__ import annotations

from collections.abc import Iterator

import pytest

from yieldbridge_api.ingestion import EventIngestor, EventRejected
from yieldbridge_contracts import EventEnvelope


class ScalarResult:
    def __init__(self, value: object = None) -> None:
        self.value = value

    def scalar_one(self) -> object:
        return self.value


class RecordingConnection:
    def __init__(self, scalars: list[int] | None = None) -> None:
        self.scalars: Iterator[int] = iter(scalars or [])
        self.statements: list[str] = []

    def execute(self, statement: object, params: object = None) -> ScalarResult:
        rendered = " ".join(str(statement).split())
        self.statements.append(rendered)
        if rendered.startswith("SELECT count(*)"):
            return ScalarResult(next(self.scalars))
        return ScalarResult()


def envelope(event_type: str, payload: dict[str, object], event_id: str) -> EventEnvelope:
    return EventEnvelope.model_validate(
        {
            "event_id": event_id,
            "event_type": event_type,
            "schema_version": "1.0",
            "timestamp": "2026-08-05T10:30:01.123Z",
            "factory_id": "SIM-FAB-01",
            "station_id": "TST-02",
            "simulation_run_id": "run_01K1ABCD",
            "lot_id": "LOT-01K1ABCD-0001",
            "device_id": "DEV-01K1ABCD-0001-0001",
            "sequence_number": 2,
            "payload": payload,
            "simulated": True,
            "key_id": "fixture-v1",
            "signature": "fixture_signature",
        }
    )


def tst02_exit() -> EventEnvelope:
    return envelope(
        "device.transition",
        {"transition": "exit", "route_step": 4, "outcome": "completed", "site_id": 1, "cycle_index": 1},
        "evt_order_exit",
    )


def tst02_result() -> EventEnvelope:
    return envelope(
        "test.result",
        {
            "site_id": 1,
            "measurements": {
                "breakdown_voltage_v": 612.0,
                "leakage_current_ua": 8.0,
                "on_resistance_mohm": 34.0,
                "forward_voltage_v": 1.18,
                "thermal_resistance_c_per_w": 0.68,
                "test_duration_ms": 758.0,
            },
            "test_program_version": "SIM-POWER-1.0",
            "result": "pass",
            "failure_codes": [],
        },
        "evt_order_result",
    )


def test_tst02_result_requires_enter_and_precedes_exit() -> None:
    ingestor = EventIngestor(None, "fixture-v1", "fixture-secret")  # type: ignore[arg-type]
    ingestor._validate_route(RecordingConnection([1, 0]), tst02_result())  # type: ignore[arg-type]
    with pytest.raises(EventRejected, match="invalid_state_transition"):
        ingestor._validate_route(RecordingConnection([0, 0]), tst02_result())  # type: ignore[arg-type]


def test_terminal_tst02_exit_requires_preceding_test_result() -> None:
    ingestor = EventIngestor(None, "fixture-v1", "fixture-secret")  # type: ignore[arg-type]
    with pytest.raises(EventRejected, match="invalid_state_transition"):
        ingestor._validate_route(RecordingConnection([1, 0]), tst02_exit())  # type: ignore[arg-type]
    ingestor._validate_route(RecordingConnection([1, 1]), tst02_exit())  # type: ignore[arg-type]


def test_terminal_exit_completion_updates_share_domain_fact_transaction_connection() -> None:
    ingestor = EventIngestor(None, "fixture-v1", "fixture-secret")  # type: ignore[arg-type]
    connection = RecordingConnection()
    ingestor._insert_domain_facts(connection, tst02_exit())  # type: ignore[arg-type]

    assert connection.statements[0].startswith("INSERT INTO process_events")
    completion_updates = [statement for statement in connection.statements if "SET status='completed'" in statement]
    assert len(completion_updates) == 2
    assert any("UPDATE simulation_runs SET state='completed'" in statement for statement in connection.statements)
