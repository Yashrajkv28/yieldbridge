from __future__ import annotations

from typing import Any

import pytest

from yieldbridge_api.ingestion import EventIngestor, EventRejected, run_accepts_event
from yieldbridge_contracts import EventEnvelope


def _result(codes: list[str] | None = None) -> EventEnvelope:
    return EventEnvelope.model_validate({
        "event_id": "evt_stage3_result", "event_type": "test.result", "schema_version": "1.0",
        "timestamp": "2026-08-05T10:30:01.000Z", "factory_id": "SIM-FAB-01",
        "station_id": "TST-02", "simulation_run_id": "run_01K1ABCD",
        "lot_id": "LOT-01K1ABCD-0001", "device_id": "DEV-01K1ABCD-0001-0001",
        "sequence_number": 1,
        "payload": {
            "site_id": 1,
            "measurements": {
                "breakdown_voltage_v": 612, "leakage_current_ua": 8,
                "on_resistance_mohm": 34, "forward_voltage_v": 1.18,
                "thermal_resistance_c_per_w": 0.68, "test_duration_ms": 758,
            },
            "test_program_version": "SIM-POWER-1.0",
            "result": "fail" if codes else "pass", "failure_codes": codes or [],
        },
        "simulated": True, "key_id": "fixture-v1", "signature": "fixture-signature",
    })


def _lifecycle(state: str) -> EventEnvelope:
    return EventEnvelope.model_validate({
        "event_id": f"evt_stage3_{state}", "event_type": "simulation.lifecycle", "schema_version": "1.0",
        "timestamp": "2026-08-05T10:30:01.000Z", "factory_id": "SIM-FAB-01",
        "station_id": None, "simulation_run_id": "run_01K1ABCD", "lot_id": None, "device_id": None,
        "sequence_number": 1,
        "payload": {"state": state, "mode": "normal", "seed": 7,
                    "speed_multiplier": 1, "simulator_version": "1.0.0"},
        "simulated": True, "key_id": "fixture-v1", "signature": "fixture-signature",
    })


class Scalar:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value


class ScoreConnection:
    def __init__(self, score: float | None) -> None:
        self.score = score

    def execute(self, statement: object, params: object = None) -> Scalar:
        assert "die_visual_score" in str(statement)
        return Scalar(self.score)


def test_run_accepting_guard_allows_only_applied_running_or_matching_control_lifecycle() -> None:
    result = _result()
    assert run_accepts_event("running", result)
    assert not run_accepts_event("paused", result)
    assert run_accepts_event("paused", _lifecycle("paused"))
    assert run_accepts_event("reset", _lifecycle("reset"))
    assert not run_accepts_event("failed", _lifecycle("failed"))


def test_pkg_visual_low_must_match_accepted_upstream_measurement() -> None:
    ingestor = EventIngestor(None, "fixture-v1", "fixture-secret")  # type: ignore[arg-type]
    ingestor._validate_pkg_visual_code(ScoreConnection(69.99), _result(["PKG_VISUAL_LOW"]))  # type: ignore[arg-type]
    ingestor._validate_pkg_visual_code(ScoreConnection(70.0), _result())  # type: ignore[arg-type]
    with pytest.raises(EventRejected, match="result_contract_violation"):
        ingestor._validate_pkg_visual_code(ScoreConnection(None), _result())  # type: ignore[arg-type]
    with pytest.raises(EventRejected, match="result_contract_violation"):
        ingestor._validate_pkg_visual_code(ScoreConnection(69.0), _result())  # type: ignore[arg-type]
    with pytest.raises(EventRejected, match="result_contract_violation"):
        ingestor._validate_pkg_visual_code(ScoreConnection(80.0), _result(["PKG_VISUAL_LOW"]))  # type: ignore[arg-type]
