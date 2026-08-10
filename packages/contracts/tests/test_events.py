import pytest
from pydantic import ValidationError

from yieldbridge_contracts import EventEnvelope, EventType


def _envelope() -> dict[str, object]:
    return {
        "event_id": "evt_stage1_fixture",
        "event_type": EventType.SIMULATION_LIFECYCLE,
        "schema_version": "1.0",
        "timestamp": "2026-08-05T00:00:00.000Z",
        "factory_id": "SIM-FAB-01",
        "station_id": None,
        "simulation_run_id": "run_01K1ABCD",
        "lot_id": None,
        "device_id": None,
        "sequence_number": 0,
        "payload": {
            "state": "running",
            "mode": "normal",
            "seed": 0,
            "speed_multiplier": 1,
            "simulator_version": "1.0.0",
        },
        "simulated": True,
        "key_id": "fixture-v1",
        "signature": "fixture_signature",
    }


def test_event_envelope_is_closed_and_requires_simulated_true() -> None:
    assert EventEnvelope.model_validate(_envelope()).simulated is True

    unexpected = _envelope() | {"ground_truth": "forbidden"}
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate(unexpected)

    not_simulated = _envelope() | {"simulated": False}
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate(not_simulated)


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-08-05T00:00:00.123456Z",
        "2026-08-05T05:30:00.000+05:30",
        "2026-08-05T00:00:00Z",
        "2026-08-05 00:00:00.000Z",
    ],
)
def test_event_timestamp_rejects_noncanonical_precision_or_zone(timestamp: str) -> None:
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate(_envelope() | {"timestamp": timestamp})


def test_event_timestamp_accepts_exact_utc_milliseconds() -> None:
    event = EventEnvelope.model_validate(_envelope() | {"timestamp": "2026-08-05T10:30:01.007Z"})
    assert event.timestamp.microsecond == 7_000


def _test_result_payload(
    *,
    leakage_current_ua: float = 8.0,
    failure_codes: list[str] | None = None,
    result: str = "pass",
) -> dict[str, object]:
    return {
        "site_id": 1,
        "measurements": {
            "breakdown_voltage_v": 612.0,
            "leakage_current_ua": leakage_current_ua,
            "on_resistance_mohm": 34.0,
            "forward_voltage_v": 1.18,
            "thermal_resistance_c_per_w": 0.68,
            "test_duration_ms": 758.0,
        },
        "test_program_version": "SIM-POWER-1.0",
        "result": result,
        "failure_codes": failure_codes or [],
    }


def _test_result_envelope(payload: dict[str, object]) -> dict[str, object]:
    return _envelope() | {
        "event_id": "evt_test_result_fixture",
        "event_type": "test.result",
        "station_id": "TST-02",
        "lot_id": "LOT-01K1ABCD-0001",
        "device_id": "DEV-01K1ABCD-0001-0001",
        "sequence_number": 2,
        "payload": payload,
    }


def test_visual_failure_code_is_allowed_only_as_stable_upstream_derived_code() -> None:
    visual_only = _test_result_payload(result="fail", failure_codes=["PKG_VISUAL_LOW"])
    EventEnvelope.model_validate(_test_result_envelope(visual_only))

    tester_and_visual = _test_result_payload(
        leakage_current_ua=70.0,
        result="fail",
        failure_codes=["LEAKAGE_HIGH", "PKG_VISUAL_LOW"],
    )
    EventEnvelope.model_validate(_test_result_envelope(tester_and_visual))

    wrong_order = _test_result_payload(
        leakage_current_ua=70.0,
        result="fail",
        failure_codes=["PKG_VISUAL_LOW", "LEAKAGE_HIGH"],
    )
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate(_test_result_envelope(wrong_order))


def test_tester_failure_codes_remain_exact_and_stably_ordered() -> None:
    missing_tester_code = _test_result_payload(
        leakage_current_ua=70.0,
        result="fail",
        failure_codes=["PKG_VISUAL_LOW"],
    )
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate(_test_result_envelope(missing_tester_code))

    unexpected_tester_code = _test_result_payload(
        result="fail",
        failure_codes=["LEAKAGE_HIGH"],
    )
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate(_test_result_envelope(unexpected_tester_code))


@pytest.mark.parametrize(
    ("measurement", "boundary", "failure_code"),
    [
        ("leakage_current_ua", 65.0, "LEAKAGE_HIGH"),
        ("on_resistance_mohm", 65.0, "ON_RESISTANCE_HIGH"),
        ("breakdown_voltage_v", 560.0, "BREAKDOWN_LOW"),
        ("forward_voltage_v", 1.00, "FORWARD_VOLTAGE_OUT_OF_RANGE"),
        ("forward_voltage_v", 1.36, "FORWARD_VOLTAGE_OUT_OF_RANGE"),
        ("thermal_resistance_c_per_w", 1.25, "THERMAL_RESISTANCE_HIGH"),
    ],
)
def test_exact_published_boundary_accepts_pre_rounding_outcome(
    measurement: str,
    boundary: float,
    failure_code: str,
) -> None:
    passing = _test_result_payload()
    passing["measurements"][measurement] = boundary  # type: ignore[index]
    EventEnvelope.model_validate(_test_result_envelope(passing))

    failing = _test_result_payload(result="fail", failure_codes=[failure_code])
    failing["measurements"][measurement] = boundary  # type: ignore[index]
    EventEnvelope.model_validate(_test_result_envelope(failing))


def test_boundary_exception_does_not_allow_wrong_code_or_order() -> None:
    wrong = _test_result_payload(result="fail", failure_codes=["ON_RESISTANCE_HIGH"])
    wrong["measurements"]["leakage_current_ua"] = 65.0  # type: ignore[index]
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate(_test_result_envelope(wrong))

    wrong_order = _test_result_payload(
        result="fail",
        failure_codes=["ON_RESISTANCE_HIGH", "LEAKAGE_HIGH"],
    )
    wrong_order["measurements"]["leakage_current_ua"] = 65.0  # type: ignore[index]
    wrong_order["measurements"]["on_resistance_mohm"] = 65.0  # type: ignore[index]
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate(_test_result_envelope(wrong_order))
