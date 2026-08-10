"""Deterministic four-station causal simulation for fictional YieldBridge data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, ROUND_HALF_EVEN
from typing import Any, Mapping

import rfc8785

from yieldbridge_contracts import (
    EventEnvelope,
    EventType,
    PrivateSimulationConfig,
    StationId,
    event_topic,
    sign_event,
)

from yieldbridge_simulator.deterministic import normal_draw


SIMULATED_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
STATION_ROUTE: tuple[StationId, ...] = (
    StationId.PKG_01,
    StationId.PKG_02,
    StationId.TST_01,
    StationId.TST_02,
)
FAILURE_CODE_ORDER: tuple[str, ...] = (
    "LEAKAGE_HIGH",
    "ON_RESISTANCE_HIGH",
    "BREAKDOWN_LOW",
    "FORWARD_VOLTAGE_OUT_OF_RANGE",
    "THERMAL_RESISTANCE_HIGH",
    "PKG_VISUAL_LOW",
)


@dataclass(frozen=True)
class DeviceSimulation:
    """One device's public process values and value-derived final result."""

    lot_ordinal: int
    device_ordinal: int
    global_device_ordinal: int
    site_id: int
    station_measurements: Mapping[StationId, Mapping[str, float]]
    result: str
    failure_codes: tuple[str, ...]


@dataclass(frozen=True)
class PlannedEvent:
    """Validated MQTT publication unit; publication delay is intentionally absent."""

    topic: str
    payload: bytes


def clip(value: float, minimum: float, maximum: float) -> float:
    return min(maximum, max(minimum, value))


def round_six_half_even(value: float) -> float:
    """Round a finite IEEE-754 result to six decimal places, ties to even."""

    return float(Decimal(str(value)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN))


def site_for_global_ordinal(global_device_ordinal: int) -> int:
    if isinstance(global_device_ordinal, bool) or global_device_ordinal < 1:
        raise ValueError("global_device_ordinal must be positive")
    return 1 + ((global_device_ordinal - 1) % 4)


def alignment_fault_addition(global_device_ordinal: int) -> float:
    if global_device_ordinal < 40:
        return 0.0
    progress = clip((global_device_ordinal - 40 + 1) / 60.0, 0.0, 1.0)
    return 32.0 * progress


def contact_fault_addition(global_device_ordinal: int, site_id: int) -> float:
    if site_id != 3:
        return 0.0
    exposure_index = (global_device_ordinal + 1) // 4
    if exposure_index < 11:
        return 0.0
    progress = clip((exposure_index - 11 + 1) / 40.0, 0.0, 1.0)
    return 220.0 * progress


def thermal_fault_addition(global_device_ordinal: int) -> float:
    if global_device_ordinal < 40:
        return 0.0
    # Import locally only to keep the normative expression obvious at its use.
    import math

    return 14.0 * math.sin(2.0 * math.pi * (global_device_ordinal - 40 + 1) / 8.0)


def _validated_config(
    config: PrivateSimulationConfig | Mapping[str, Any],
) -> PrivateSimulationConfig:
    return PrivateSimulationConfig.model_validate(config)


def _fault_additions(
    config: PrivateSimulationConfig, global_device_ordinal: int, site_id: int
) -> tuple[float, float, float]:
    if config.exact_scenario == "pkg_alignment_drift":
        return alignment_fault_addition(global_device_ordinal), 0.0, 0.0
    if config.exact_scenario == "handler_site3_contact_degradation":
        return 0.0, contact_fault_addition(global_device_ordinal, site_id), 0.0
    if config.exact_scenario == "handler_thermal_instability":
        return 0.0, 0.0, thermal_fault_addition(global_device_ordinal)
    return 0.0, 0.0, 0.0


def _normal(config: PrivateSimulationConfig, lot: int, global_ordinal: int, channel: str) -> float:
    return normal_draw(config.seed, lot, global_ordinal, channel, 0)


def derive_failure_codes(
    tester_measurements: Mapping[str, float], die_visual_score: float
) -> tuple[str, ...]:
    """Derive labels only from frozen measurement limits, in frozen table order."""

    codes: list[str] = []
    if tester_measurements["leakage_current_ua"] > 65:
        codes.append("LEAKAGE_HIGH")
    if tester_measurements["on_resistance_mohm"] > 65:
        codes.append("ON_RESISTANCE_HIGH")
    if tester_measurements["breakdown_voltage_v"] < 560:
        codes.append("BREAKDOWN_LOW")
    if not 1.00 <= tester_measurements["forward_voltage_v"] <= 1.36:
        codes.append("FORWARD_VOLTAGE_OUT_OF_RANGE")
    if tester_measurements["thermal_resistance_c_per_w"] > 1.25:
        codes.append("THERMAL_RESISTANCE_HIGH")
    if die_visual_score < 70:
        codes.append("PKG_VISUAL_LOW")
    return tuple(codes)


def simulate_device(
    config: PrivateSimulationConfig | Mapping[str, Any],
    lot_ordinal: int,
    device_ordinal: int,
) -> DeviceSimulation:
    """Generate all four station measurement sets for one addressed device."""

    validated = _validated_config(config)
    if not 1 <= lot_ordinal <= validated.lot_count:
        raise ValueError("lot_ordinal is outside the configured run")
    if not 1 <= device_ordinal <= validated.devices_per_lot:
        raise ValueError("device_ordinal is outside the configured lot")
    global_ordinal = (lot_ordinal - 1) * validated.devices_per_lot + device_ordinal
    site_id = site_for_global_ordinal(global_ordinal)
    align_add, contact_add, thermal_add = _fault_additions(
        validated, global_ordinal, site_id
    )

    alignment_error = clip(
        3.0 + _normal(validated, lot_ordinal, global_ordinal, "alignment_error_um") + align_add,
        0.0,
        100.0,
    )
    pull_strength = clip(
        0.62 + 0.04 * _normal(validated, lot_ordinal, global_ordinal, "pull_strength_estimate_n"),
        0.0,
        5.0,
    )
    contact_resistance = clip(
        35.0
        + 6.0 * _normal(validated, lot_ordinal, global_ordinal, "socket_contact_resistance_mohm")
        + contact_add,
        0.0,
        1000.0,
    )
    chamber_temperature = clip(
        25.0
        + 0.8 * _normal(validated, lot_ordinal, global_ordinal, "chamber_temperature_c")
        + thermal_add,
        -55.0,
        200.0,
    )

    a = clip((alignment_error - 6.0) / 18.0, 0.0, 2.0)
    w = clip((0.50 - pull_strength) / 0.20, 0.0, 2.0)
    c = clip((contact_resistance - 60.0) / 180.0, 0.0, 2.0)
    t = clip(abs(chamber_temperature - 25.0) / 10.0, 0.0, 2.0)
    die_visual_score = clip(
        98.0 - 20.0 * a + 1.5 * _normal(validated, lot_ordinal, global_ordinal, "die_visual_score"),
        0.0,
        100.0,
    )

    raw_by_station: dict[StationId, dict[str, float]] = {
        StationId.PKG_01: {
            "alignment_error_um": alignment_error,
            "bond_force_n": clip(12.0 + 0.8 * _normal(validated, lot_ordinal, global_ordinal, "pkg01_bond_force_n"), 0.0, 50.0),
            "stage_temperature_c": clip(150.0 + 2.0 * _normal(validated, lot_ordinal, global_ordinal, "stage_temperature_c"), -20.0, 250.0),
            "placement_time_ms": clip(420.0 + 30.0 * _normal(validated, lot_ordinal, global_ordinal, "placement_time_ms"), 10.0, 10000.0),
            "vision_confidence": clip(0.97 + 0.015 * _normal(validated, lot_ordinal, global_ordinal, "vision_confidence"), 0.0, 1.0),
            "vacuum_pressure_kpa": clip(-62.0 + 3.0 * _normal(validated, lot_ordinal, global_ordinal, "vacuum_pressure_kpa"), -101.0, 0.0),
            "cycle_time_ms": clip(980.0 + 60.0 * _normal(validated, lot_ordinal, global_ordinal, "pkg01_cycle_time_ms"), 50.0, 60000.0),
            "die_visual_score": die_visual_score,
        },
        StationId.PKG_02: {
            "bond_force_n": clip(0.72 + 0.04 * _normal(validated, lot_ordinal, global_ordinal, "pkg02_bond_force_n"), 0.0, 5.0),
            "ultrasonic_energy_au": clip(52.0 + 3.0 * _normal(validated, lot_ordinal, global_ordinal, "ultrasonic_energy_au"), 0.0, 100.0),
            "bond_time_ms": clip(38.0 + 3.0 * _normal(validated, lot_ordinal, global_ordinal, "bond_time_ms"), 1.0, 1000.0),
            "loop_height_um": clip(210.0 + 12.0 * _normal(validated, lot_ordinal, global_ordinal, "loop_height_um"), 20.0, 1000.0),
            "pull_strength_estimate_n": pull_strength,
            "inspection_score": clip(96.0 + 2.0 * _normal(validated, lot_ordinal, global_ordinal, "inspection_score"), 0.0, 100.0),
            "cycle_time_ms": clip(1120.0 + 70.0 * _normal(validated, lot_ordinal, global_ordinal, "pkg02_cycle_time_ms"), 50.0, 60000.0),
        },
        StationId.TST_01: {
            "chamber_temperature_c": chamber_temperature,
            "socket_contact_resistance_mohm": contact_resistance,
            "index_time_ms": clip(480.0 + 35.0 * _normal(validated, lot_ordinal, global_ordinal, "index_time_ms"), 10.0, 30000.0),
            "device_position_error_um": clip(abs(12.0 + 5.0 * _normal(validated, lot_ordinal, global_ordinal, "device_position_error_um")), 0.0, 500.0),
            "jam_count": 0.0,
            "temperature_soak_time_s": clip(30.0 + 3.0 * _normal(validated, lot_ordinal, global_ordinal, "temperature_soak_time_s"), 0.0, 3600.0),
            "cycle_time_ms": clip(900.0 + 60.0 * _normal(validated, lot_ordinal, global_ordinal, "tst01_cycle_time_ms"), 50.0, 60000.0),
        },
        StationId.TST_02: {
            "breakdown_voltage_v": clip(610.0 - 18.0 * a - 6.0 * w + 12.0 * _normal(validated, lot_ordinal, global_ordinal, "breakdown_voltage_v"), 0.0, 2000.0),
            "leakage_current_ua": clip(8.0 + 48.0 * a + 12.0 * w + 50.0 * c + 28.0 * t + (3.0 + 10.0 * t) * _normal(validated, lot_ordinal, global_ordinal, "leakage_current_ua"), 0.0, 10000.0),
            "on_resistance_mohm": clip(34.0 + 7.0 * w + 34.0 * c + 5.0 * t + 2.0 * _normal(validated, lot_ordinal, global_ordinal, "on_resistance_mohm"), 0.0, 5000.0),
            "forward_voltage_v": clip(1.18 + 0.035 * _normal(validated, lot_ordinal, global_ordinal, "forward_voltage_v") + 0.025 * t, 0.0, 20.0),
            "thermal_resistance_c_per_w": clip(0.68 + 0.05 * a + 0.48 * t + 0.04 * _normal(validated, lot_ordinal, global_ordinal, "thermal_resistance_c_per_w"), 0.0, 100.0),
            "test_duration_ms": clip(760.0 + 45.0 * _normal(validated, lot_ordinal, global_ordinal, "test_duration_ms") + 35.0 * t, 10.0, 60000.0),
        },
    }
    failure_codes = derive_failure_codes(raw_by_station[StationId.TST_02], die_visual_score)
    published = {
        station: {name: round_six_half_even(value) for name, value in values.items()}
        for station, values in raw_by_station.items()
    }
    return DeviceSimulation(
        lot_ordinal=lot_ordinal,
        device_ordinal=device_ordinal,
        global_device_ordinal=global_ordinal,
        site_id=site_id,
        station_measurements=published,
        result="fail" if failure_codes else "pass",
        failure_codes=failure_codes,
    )


def simulate_run(
    config: PrivateSimulationConfig | Mapping[str, Any],
) -> tuple[DeviceSimulation, ...]:
    validated = _validated_config(config)
    return tuple(
        simulate_device(validated, lot_ordinal, device_ordinal)
        for lot_ordinal in range(1, validated.lot_count + 1)
        for device_ordinal in range(1, validated.devices_per_lot + 1)
    )


def _event_timestamp(base: datetime, zero_based_event_ordinal: int) -> str:
    value = base + timedelta(milliseconds=(zero_based_event_ordinal + 1) * 100)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _validate_base_timestamp(base: datetime) -> None:
    if base.tzinfo is None or base.utcoffset() != UTC.utcoffset(base):
        raise ValueError("base_timestamp must be timezone-aware UTC")
    if base.microsecond % 1000:
        raise ValueError("base_timestamp must have millisecond precision")


def build_run_events(
    config: PrivateSimulationConfig | Mapping[str, Any],
    key_id: str,
    secret: str,
    *,
    base_timestamp: datetime = SIMULATED_EPOCH,
) -> tuple[PlannedEvent, ...]:
    """Build a deterministic, signed, device-by-device run publication plan.

    ``speed_multiplier`` is deliberately not consulted: it controls wall-clock
    sleeps in the eventual publisher, never simulated values, ordering, or time.
    """

    validated = _validated_config(config)
    _validate_base_timestamp(base_timestamp)
    token = validated.run_id.removeprefix("run_")
    output: list[PlannedEvent] = []
    event_ordinal = 0
    for device in simulate_run(validated):
        lot_id = f"LOT-{token}-{device.lot_ordinal:04d}"
        device_id = f"DEV-{token}-{device.lot_ordinal:04d}-{device.device_ordinal:04d}"
        for route_step, station in enumerate(STATION_ROUTE, start=1):
            site_id = device.site_id if route_step >= 3 else None
            enter = (
                EventType.DEVICE_TRANSITION,
                {
                    "transition": "enter",
                    "route_step": route_step,
                    "outcome": None,
                    "site_id": site_id,
                    "cycle_index": device.global_device_ordinal,
                },
            )
            exit_event = (
                EventType.DEVICE_TRANSITION,
                {
                    "transition": "exit",
                    "route_step": route_step,
                    "outcome": "completed",
                    "site_id": site_id,
                    "cycle_index": device.global_device_ordinal,
                },
            )
            if station == StationId.TST_02:
                station_events: tuple[tuple[EventType, dict[str, Any]], ...] = (
                    enter,
                    (
                        EventType.TEST_RESULT,
                        {
                            "site_id": device.site_id,
                            "measurements": device.station_measurements[station],
                            "test_program_version": "SIM-POWER-1.0",
                            "result": device.result,
                            "failure_codes": list(device.failure_codes),
                        },
                    ),
                    exit_event,
                )
            else:
                station_events = (
                    enter,
                    (
                        EventType.TELEMETRY_MEASUREMENT,
                        {
                            "sample_kind": "device_cycle",
                            "measurements": device.station_measurements[station],
                            "station_state": "running",
                            "site_id": site_id,
                            "config_version": "station-baselines-v1",
                        },
                    ),
                    exit_event,
                )
            for station_position, (event_type, payload) in enumerate(station_events, start=1):
                station_sequence = (device.global_device_ordinal - 1) * 3 + station_position
                event: dict[str, Any] = {
                    "event_id": f"evt_{token}_{device.global_device_ordinal:04d}_{route_step}_{station_position}",
                    "event_type": event_type.value,
                    "schema_version": "1.0",
                    "timestamp": _event_timestamp(base_timestamp, event_ordinal),
                    "factory_id": "SIM-FAB-01",
                    "station_id": station.value,
                    "simulation_run_id": validated.run_id,
                    "lot_id": lot_id,
                    "device_id": device_id,
                    "sequence_number": station_sequence,
                    "payload": payload,
                    "simulated": True,
                    "key_id": key_id,
                }
                event["signature"] = sign_event(event, secret)
                envelope = EventEnvelope.model_validate(event)
                output.append(PlannedEvent(event_topic(envelope), rfc8785.dumps(event)))
                event_ordinal += 1
    return tuple(output)
