from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_SAFE_INTEGER = 9_007_199_254_740_991
RFC3339_UTC_MILLISECONDS = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$"
)


class StationId(StrEnum):
    PKG_01 = "PKG-01"
    PKG_02 = "PKG-02"
    TST_01 = "TST-01"
    TST_02 = "TST-02"


STATION_ROUTE_STEP: dict[StationId, int] = {
    StationId.PKG_01: 1,
    StationId.PKG_02: 2,
    StationId.TST_01: 3,
    StationId.TST_02: 4,
}


class EventType(StrEnum):
    TELEMETRY_MEASUREMENT = "telemetry.measurement"
    STATION_STATE_CHANGED = "station.state_changed"
    STATION_ALARM = "station.alarm"
    DEVICE_TRANSITION = "device.transition"
    TEST_RESULT = "test.result"
    SIMULATION_LIFECYCLE = "simulation.lifecycle"


class SimulationMode(StrEnum):
    NORMAL = "normal"
    BLINDED_FAULT = "blinded_fault"


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TelemetryPayload(ClosedModel):
    sample_kind: Literal["heartbeat", "device_cycle"]
    measurements: dict[str, float]
    station_state: Literal["idle", "running", "warning", "stopped", "maintenance"]
    site_id: int | None = Field(default=None, ge=1, le=4)
    config_version: str = Field(min_length=1, max_length=80)

    @field_validator("measurements")
    @classmethod
    def finite_measurements(cls, value: dict[str, float]) -> dict[str, float]:
        if not value:
            raise ValueError("measurements must not be empty")
        if any(isinstance(item, bool) or not math.isfinite(item) for item in value.values()):
            raise ValueError("measurements must be finite numbers")
        return value


class DeviceTransitionPayload(ClosedModel):
    transition: Literal["enter", "exit"]
    route_step: int = Field(ge=1, le=4)
    outcome: Literal["completed", "failed", "skipped"] | None = None
    site_id: int | None = Field(default=None, ge=1, le=4)
    cycle_index: int = Field(ge=1, le=MAX_SAFE_INTEGER)

    @model_validator(mode="after")
    def transition_outcome_is_consistent(self) -> DeviceTransitionPayload:
        if self.transition == "enter" and self.outcome is not None:
            raise ValueError("enter transition outcome must be null")
        if self.transition == "exit" and self.outcome is None:
            raise ValueError("exit transition outcome is required")
        return self


class TestMeasurements(ClosedModel):
    breakdown_voltage_v: float
    leakage_current_ua: float
    on_resistance_mohm: float
    forward_voltage_v: float
    thermal_resistance_c_per_w: float
    test_duration_ms: float

    @model_validator(mode="after")
    def all_values_are_finite(self) -> TestMeasurements:
        if any(isinstance(item, bool) or not math.isfinite(item) for item in self.model_dump().values()):
            raise ValueError("test measurements must be finite numbers")
        return self


FailureCode = Literal[
    "LEAKAGE_HIGH",
    "ON_RESISTANCE_HIGH",
    "BREAKDOWN_LOW",
    "FORWARD_VOLTAGE_OUT_OF_RANGE",
    "THERMAL_RESISTANCE_HIGH",
    "PKG_VISUAL_LOW",
]


class TestResultPayload(ClosedModel):
    site_id: int = Field(ge=1, le=4)
    measurements: TestMeasurements
    test_program_version: str = Field(min_length=1, max_length=80)
    result: Literal["pass", "fail"]
    failure_codes: list[FailureCode] = Field(max_length=6)

    @model_validator(mode="after")
    def result_matches_codes_and_limits(self) -> TestResultPayload:
        if len(set(self.failure_codes)) != len(self.failure_codes):
            raise ValueError("failure codes must be unique")
        measurements = self.measurements
        # Device outcomes are evaluated against full-precision simulated values,
        # while the wire contract publishes values rounded to six decimals.  A
        # value rendered exactly on a limit is therefore genuinely ambiguous:
        # its hidden pre-rounding value may lie on either side.  Codes at those
        # exact boundaries are allowed but not required; away from a boundary
        # they remain exact and fail closed.
        required_tester_codes: list[str] = []
        allowed_tester_codes: list[str] = []
        if measurements.leakage_current_ua > 65:
            required_tester_codes.append("LEAKAGE_HIGH")
        if measurements.leakage_current_ua >= 65:
            allowed_tester_codes.append("LEAKAGE_HIGH")
        if measurements.on_resistance_mohm > 65:
            required_tester_codes.append("ON_RESISTANCE_HIGH")
        if measurements.on_resistance_mohm >= 65:
            allowed_tester_codes.append("ON_RESISTANCE_HIGH")
        if measurements.breakdown_voltage_v < 560:
            required_tester_codes.append("BREAKDOWN_LOW")
        if measurements.breakdown_voltage_v <= 560:
            allowed_tester_codes.append("BREAKDOWN_LOW")
        if not 1.00 <= measurements.forward_voltage_v <= 1.36:
            required_tester_codes.append("FORWARD_VOLTAGE_OUT_OF_RANGE")
        if not 1.00 < measurements.forward_voltage_v < 1.36:
            allowed_tester_codes.append("FORWARD_VOLTAGE_OUT_OF_RANGE")
        if measurements.thermal_resistance_c_per_w > 1.25:
            required_tester_codes.append("THERMAL_RESISTANCE_HIGH")
        if measurements.thermal_resistance_c_per_w >= 1.25:
            allowed_tester_codes.append("THERMAL_RESISTANCE_HIGH")

        supplied_tester_codes = [
            code for code in self.failure_codes if code != "PKG_VISUAL_LOW"
        ]
        visual_code_present = "PKG_VISUAL_LOW" in self.failure_codes
        if any(code not in supplied_tester_codes for code in required_tester_codes):
            raise ValueError("tester failure codes must include every limit violation")
        if any(code not in allowed_tester_codes for code in supplied_tester_codes):
            raise ValueError("tester failure codes must match measurements in stable order")
        if supplied_tester_codes != [
            code for code in allowed_tester_codes if code in supplied_tester_codes
        ]:
            raise ValueError("tester failure codes must match measurements in stable order")
        if visual_code_present and self.failure_codes[-1] != "PKG_VISUAL_LOW":
            raise ValueError("PKG_VISUAL_LOW must occupy its stable final position")
        if self.result == "pass" and (self.failure_codes or required_tester_codes):
            raise ValueError("passing results cannot contain or recompute failure codes")
        if self.result == "fail" and not self.failure_codes:
            raise ValueError("failing results require at least one derived failure code")
        return self


class SimulationLifecyclePayload(ClosedModel):
    state: Literal["running", "paused", "completed", "reset", "failed"]
    mode: SimulationMode
    seed: int = Field(ge=0, le=4_294_967_295)
    speed_multiplier: float = Field(ge=0.1, le=100)
    simulator_version: str = Field(min_length=1, max_length=40)


MEASUREMENT_REGISTRY: dict[StationId, dict[str, tuple[str, float, float]]] = {
    StationId.PKG_01: {
        "alignment_error_um": ("um", 0, 100),
        "bond_force_n": ("N", 0, 50),
        "stage_temperature_c": ("degC", -20, 250),
        "placement_time_ms": ("ms", 10, 10_000),
        "vision_confidence": ("1", 0, 1),
        "vacuum_pressure_kpa": ("kPa_gauge", -101, 0),
        "cycle_time_ms": ("ms", 50, 60_000),
        "die_visual_score": ("score_0_100", 0, 100),
    },
    StationId.PKG_02: {
        "bond_force_n": ("N", 0, 5),
        "ultrasonic_energy_au": ("arbitrary_unit", 0, 100),
        "bond_time_ms": ("ms", 1, 1_000),
        "loop_height_um": ("um", 20, 1_000),
        "pull_strength_estimate_n": ("N", 0, 5),
        "inspection_score": ("score_0_100", 0, 100),
        "cycle_time_ms": ("ms", 50, 60_000),
    },
    StationId.TST_01: {
        "chamber_temperature_c": ("degC", -55, 200),
        "socket_contact_resistance_mohm": ("mohm", 0, 1_000),
        "index_time_ms": ("ms", 10, 30_000),
        "device_position_error_um": ("um", 0, 500),
        "jam_count": ("count", 0, 1_000_000),
        "temperature_soak_time_s": ("s", 0, 3_600),
        "cycle_time_ms": ("ms", 50, 60_000),
    },
    StationId.TST_02: {
        "breakdown_voltage_v": ("V", 0, 2_000),
        "leakage_current_ua": ("uA", 0, 10_000),
        "on_resistance_mohm": ("mohm", 0, 5_000),
        "forward_voltage_v": ("V", 0, 20),
        "thermal_resistance_c_per_w": ("degC/W", 0, 100),
        "test_duration_ms": ("ms", 10, 60_000),
    },
}


class EventEnvelope(ClosedModel):
    event_id: str = Field(min_length=8, max_length=80)
    event_type: EventType
    schema_version: Literal["1.0"]
    timestamp: datetime
    factory_id: Literal["SIM-FAB-01"]
    station_id: StationId | None
    simulation_run_id: str = Field(pattern=r"^run_[0-9A-HJKMNP-TV-Z]{8}$")
    lot_id: str | None = Field(default=None, pattern=r"^LOT-[0-9A-HJKMNP-TV-Z]{8}-[0-9]{4}$")
    device_id: str | None = Field(default=None, pattern=r"^DEV-[0-9A-HJKMNP-TV-Z]{8}-[0-9]{4}-[0-9]{4}$")
    sequence_number: int = Field(ge=0, le=MAX_SAFE_INTEGER)
    payload: dict[str, Any]
    simulated: Literal[True]
    key_id: str = Field(min_length=1, max_length=40)
    signature: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")

    @field_validator("timestamp", mode="before")
    @classmethod
    def timestamp_must_be_exact_utc_milliseconds(cls, value: object) -> object:
        if not isinstance(value, str) or RFC3339_UTC_MILLISECONDS.fullmatch(value) is None:
            raise ValueError("timestamp must be RFC3339 UTC with exactly three fractional digits and Z")
        return value

    @field_validator("timestamp")
    @classmethod
    def timestamp_must_be_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() != UTC.utcoffset(value):
            raise ValueError("timestamp must be timezone-aware UTC")
        return value

    @model_validator(mode="after")
    def identity_and_payload_contract(self) -> EventEnvelope:
        device_scoped = self.event_type in {
            EventType.TELEMETRY_MEASUREMENT,
            EventType.DEVICE_TRANSITION,
            EventType.TEST_RESULT,
        }
        if (self.lot_id is None) != (self.device_id is None):
            raise ValueError("lot_id and device_id must be provided together")
        if device_scoped and (self.lot_id is None or self.device_id is None or self.station_id is None):
            raise ValueError("device-scoped event identity is required")
        if self.event_type == EventType.SIMULATION_LIFECYCLE and any(
            value is not None for value in (self.station_id, self.lot_id, self.device_id)
        ):
            raise ValueError("lifecycle identity must be run-scoped")
        if self.event_type == EventType.TEST_RESULT and self.station_id != StationId.TST_02:
            raise ValueError("test results must originate from TST-02")
        if self.event_type == EventType.DEVICE_TRANSITION:
            payload = DeviceTransitionPayload.model_validate(self.payload)
            if self.station_id is None or payload.route_step != STATION_ROUTE_STEP[self.station_id]:
                raise ValueError("route step does not match station")
            self.payload = payload.model_dump(mode="json")
        elif self.event_type == EventType.TELEMETRY_MEASUREMENT:
            payload = TelemetryPayload.model_validate(self.payload)
            if self.station_id is None:
                raise ValueError("telemetry station is required")
            registry = MEASUREMENT_REGISTRY[self.station_id]
            if payload.sample_kind == "device_cycle" and set(payload.measurements) != set(registry):
                raise ValueError("device-cycle telemetry must include the exact station measurement set")
            if not set(payload.measurements).issubset(registry):
                raise ValueError("unknown station measurement")
            for name, value in payload.measurements.items():
                _, minimum, maximum = registry[name]
                if not minimum <= value <= maximum:
                    raise ValueError(f"broad bound violation: {name}")
            if STATION_ROUTE_STEP[self.station_id] >= 3 and payload.site_id is None:
                raise ValueError("test station telemetry requires site_id")
            if STATION_ROUTE_STEP[self.station_id] < 3 and payload.site_id is not None:
                raise ValueError("packaging telemetry site_id must be null")
            self.payload = payload.model_dump(mode="json")
        elif self.event_type == EventType.TEST_RESULT:
            self.payload = TestResultPayload.model_validate(self.payload).model_dump(mode="json")
        elif self.event_type == EventType.SIMULATION_LIFECYCLE:
            self.payload = SimulationLifecyclePayload.model_validate(self.payload).model_dump(mode="json")
        return self


def measurement_unit(station_id: StationId, name: str) -> str:
    return MEASUREMENT_REGISTRY[station_id][name][0]
