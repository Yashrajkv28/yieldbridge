from __future__ import annotations

import json
import logging
import os
import stat
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Literal, TypedDict

import paho.mqtt.client as mqtt
import rfc8785

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from yieldbridge_contracts import (
    EventEnvelope,
    EventType,
    PrivateSimulationConfig,
    StationId,
    event_topic,
    sign_event,
)
from yieldbridge_contracts.events import RFC3339_UTC_MILLISECONDS
from yieldbridge_contracts.mqtt import mqtt_connect_probe
from yieldbridge_simulator.config import SimulatorSettings, get_settings
from yieldbridge_simulator.engine import PlannedEvent, build_run_events
from yieldbridge_simulator.logging_config import configure_logging

logger = logging.getLogger("yieldbridge.simulator")


class ResponseLostError(RuntimeError):
    """The request may have committed, but no HTTP response was received."""


class TerminalRuntimeError(RuntimeError):
    """The acknowledged holder can no longer make safe local progress."""


class SimulatorLeaseWire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    lease_id: str = Field(min_length=1, max_length=120)
    lease_generation: int = Field(ge=1)
    simulator_instance_id: str = Field(min_length=8, max_length=80)
    request_id: str = Field(min_length=8, max_length=80)
    lease_expires_at: str
    config: PrivateSimulationConfig

    @field_validator("config", mode="before")
    @classmethod
    def config_is_strict(cls, value: object) -> PrivateSimulationConfig:
        return PrivateSimulationConfig.model_validate(value, strict=True)

    @field_validator("lease_expires_at")
    @classmethod
    def expiry_is_exact_utc_milliseconds(cls, value: str) -> str:
        if RFC3339_UTC_MILLISECONDS.fullmatch(value) is None:
            raise ValueError("lease_expires_at must be exact UTC milliseconds")
        return value


class SimulatorLeaseAckResponseWire(BaseModel):
    """Strict closed wire contract for the definitive initial holder ACK."""

    model_config = ConfigDict(extra="forbid", strict=True)

    run_id: str = Field(pattern=r"^run_[0-9A-HJKMNP-TV-Z]{8}$")
    lease_id: str = Field(min_length=1, max_length=120)
    lease_generation: int = Field(ge=1, le=3)
    state: Literal["running"]
    acknowledged_at: str

    @field_validator("acknowledged_at")
    @classmethod
    def acknowledged_at_is_exact_utc_milliseconds(cls, value: str) -> str:
        if RFC3339_UTC_MILLISECONDS.fullmatch(value) is None:
            raise ValueError("acknowledged_at must be exact UTC milliseconds")
        return value


class CommandDeliveryWire(BaseModel):
    """Closed private command delivery contract."""

    model_config = ConfigDict(extra="forbid", strict=True)

    command_id: str = Field(min_length=1, max_length=120)
    run_id: str = Field(pattern=r"^run_[0-9A-HJKMNP-TV-Z]{8}$")
    command_version: int = Field(ge=1, le=9_007_199_254_740_991)
    command_type: Literal["pause", "resume", "reset", "activate_blinded_fault"]
    desired_state: Literal["paused", "running", "reset"] | None
    delivery_attempt: int = Field(ge=1, le=3)
    ack_deadline: str

    @field_validator("ack_deadline")
    @classmethod
    def deadline_is_exact_utc_milliseconds(cls, value: str) -> str:
        if RFC3339_UTC_MILLISECONDS.fullmatch(value) is None:
            raise ValueError("ack_deadline must be exact UTC milliseconds")
        return value

    @model_validator(mode="after")
    def desired_state_matches_type(self) -> CommandDeliveryWire:
        expected = {
            "pause": "paused",
            "resume": "running",
            "reset": "reset",
            "activate_blinded_fault": None,
        }[self.command_type]
        if self.desired_state != expected:
            raise ValueError("desired_state does not match command_type")
        return self


class CommandAckResponseWire(BaseModel):
    """Closed response contract used before changing local applied state."""

    model_config = ConfigDict(extra="forbid", strict=True)

    run_id: str = Field(pattern=r"^run_[0-9A-HJKMNP-TV-Z]{8}$")
    command_id: str = Field(min_length=1, max_length=120)
    command_version: int = Field(ge=1, le=9_007_199_254_740_991)
    status: Literal["applied", "failed"]
    public_run_version: int = Field(ge=1, le=9_007_199_254_740_991)
    applied_state: Literal["running", "paused", "reset", "failed"]
    acknowledged_at: str

    @field_validator("acknowledged_at")
    @classmethod
    def acknowledged_at_is_exact_utc_milliseconds(cls, value: str) -> str:
        if RFC3339_UTC_MILLISECONDS.fullmatch(value) is None:
            raise ValueError("acknowledged_at must be exact UTC milliseconds")
        return value


@dataclass(frozen=True)
class LeaseHolder:
    """Only the non-secret holder identity retained after plan materialization."""

    run_id: str
    simulator_instance_id: str
    lease_id: str
    lease_generation: int


@dataclass
class AppliedRunState:
    observed_state: Literal["running", "paused", "reset", "failed"] = "running"
    last_applied_command_version: int = 0
    blinded_fault_active: bool = False


class RuntimeCheckpoint(BaseModel):
    """Strict, closed simulator-only restart checkpoint."""

    model_config = ConfigDict(extra="forbid", strict=True)

    checkpoint_version: Literal["1.0"]
    run_id: str = Field(pattern=r"^run_[0-9A-HJKMNP-TV-Z]{8}$")
    lease_id: str = Field(min_length=1, max_length=120)
    lease_generation: int = Field(ge=1, le=3)
    simulator_instance_id: str = Field(min_length=8, max_length=80)
    request_id: str = Field(min_length=8, max_length=80)
    initial_lease_acknowledged: bool
    published_event_index: int = Field(ge=0, le=48_000)
    observed_state: Literal["running", "paused", "reset", "failed"]
    last_applied_command_version: int = Field(ge=0, le=9_007_199_254_740_991)
    blinded_fault_active: bool
    chunk_uses_configured_plan: bool | None
    pending_command: CommandDeliveryWire | None

    @field_validator(
        "initial_lease_acknowledged", "blinded_fault_active", "chunk_uses_configured_plan",
        mode="before",
    )
    @classmethod
    def booleans_are_not_coerced(cls, value: object) -> object:
        if value is not None and type(value) is not bool:
            raise ValueError("checkpoint boolean fields must be exact booleans")
        return value


class Heartbeat(TypedDict):
    timestamp: str
    api_live: bool
    mqtt_ready: bool
    publishing: bool


def _clear_mutable(value: object) -> None:
    """Best-effort recursive clearing for private wire/checkpoint shapes."""

    if isinstance(value, dict):
        for nested in list(value.values()):
            _clear_mutable(nested)
        value.clear()
    elif isinstance(value, list):
        for nested in value:
            _clear_mutable(nested)
        value.clear()


def validate_runtime_settings(settings: SimulatorSettings) -> None:
    """Fail before health/network/MQTT work when runtime-only secrets are absent."""

    if not settings.simulator_service_token.get_secret_value().strip():
        raise RuntimeError("simulator startup failed: service secret is empty")
    if not settings.mqtt_hmac_secret.get_secret_value().strip():
        raise RuntimeError("simulator startup failed: HMAC secret is empty")
    if not settings.simulator_state_path.strip():
        raise RuntimeError("simulator startup failed: durable state path is empty")
    _ensure_private_state_directory(Path(settings.simulator_state_path).parent)


def _checkpoint_path(settings: SimulatorSettings) -> Path | None:
    rendered = settings.simulator_state_path.strip()
    return Path(rendered) if rendered else None


def _ensure_private_state_directory(directory: Path) -> None:
    if directory.is_symlink():
        raise RuntimeError("runtime state directory failed private-object validation")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not directory.is_dir() or directory.is_symlink():
        raise RuntimeError("runtime state directory failed private-object validation")
    if os.name == "posix":
        metadata = directory.stat(follow_symlinks=False)
        if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
            raise RuntimeError("runtime state directory permissions are not private")


def _verify_private_state_file(path: Path) -> None:
    if path.is_symlink():
        raise RuntimeError("runtime state file failed private-object validation")
    metadata = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(metadata.st_mode):
        raise RuntimeError("runtime state file failed private-object validation")
    if os.name == "posix":
        if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
            raise RuntimeError("runtime state file permissions are not private")


def _fsync_state_directory(directory: Path) -> None:
    if os.name != "posix":
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    descriptor = os.open(directory, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_runtime_checkpoint(path: Path | None, checkpoint: dict[str, Any]) -> None:
    if path is None:
        return
    try:
        validated = RuntimeCheckpoint.model_validate(checkpoint, strict=True)
    except ValidationError:
        _clear_mutable(checkpoint)
        raise RuntimeError("runtime checkpoint failed closed-schema validation") from None
    encoded = json.dumps(
        validated.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    if len(encoded) > 65_536:
        raise RuntimeError("runtime checkpoint exceeds the private size limit")
    _ensure_private_state_directory(path.parent)
    if os.path.lexists(path):
        _verify_private_state_file(path)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    descriptor: int | None = None
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = None
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        for replace_attempt in range(5):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if replace_attempt == 4:
                    raise
                time.sleep(0.005 * (replace_attempt + 1))
        _verify_private_state_file(path)
        _fsync_state_directory(path.parent)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def load_runtime_checkpoint(path: Path) -> dict[str, Any]:
    try:
        _ensure_private_state_directory(path.parent)
        _verify_private_state_file(path)
        if path.stat().st_size > 65_536:
            raise RuntimeError("runtime checkpoint exceeds the private size limit")
        raw = json.loads(path.read_text(encoding="utf-8"))
        validated = RuntimeCheckpoint.model_validate(raw, strict=True)
        result = validated.model_dump(mode="json")
    except RuntimeError:
        raise
    except (OSError, ValueError, UnicodeError, ValidationError):
        if "raw" in locals():
            _clear_mutable(raw)
        raise RuntimeError("runtime checkpoint failed closed-schema validation") from None
    _clear_mutable(raw)
    return result


def update_runtime_checkpoint(path: Path | None, **changes: object) -> None:
    if path is None:
        return
    checkpoint = load_runtime_checkpoint(path)
    try:
        checkpoint.update(changes)
        write_runtime_checkpoint(path, checkpoint)
    finally:
        _clear_mutable(checkpoint)


def clear_runtime_checkpoint(path: Path | None) -> None:
    if path is None:
        return
    try:
        _verify_private_state_file(path)
        path.unlink()
        _fsync_state_directory(path.parent)
    except FileNotFoundError:
        return


def runtime_checkpoint_exists(settings: SimulatorSettings) -> bool:
    path = _checkpoint_path(settings)
    if path is None or not os.path.lexists(path):
        return False
    _ensure_private_state_directory(path.parent)
    _verify_private_state_file(path)
    return True


def api_is_live(settings: SimulatorSettings) -> bool:
    try:
        with urllib.request.urlopen(settings.api_health_url, timeout=1.5) as response:
            payload = json.load(response)
            return response.status == 200 and payload.get("status") == "ok"
    except (OSError, urllib.error.URLError, ValueError):
        return False


def mqtt_is_ready(settings: SimulatorSettings) -> bool:
    return mqtt_connect_probe(settings.mqtt_host, settings.mqtt_port, timeout_seconds=1.5)


def collect_status(settings: SimulatorSettings, publishing: bool = False) -> Heartbeat:
    return {
        "timestamp": datetime.now(UTC).isoformat(),
        "api_live": api_is_live(settings),
        "mqtt_ready": mqtt_is_ready(settings),
        "publishing": publishing,
    }


def write_heartbeat(path: Path, heartbeat: Heartbeat) -> None:
    temporary_path = path.with_name(f"{path.name}.tmp")
    temporary_path.write_text(
        json.dumps(heartbeat, separators=(",", ":"), sort_keys=True),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def _post_json(url: str, body: dict[str, Any], token: str) -> tuple[int, dict[str, Any] | None]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body, separators=(",", ":")).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            if response.status == 204:
                return 204, None
            try:
                body = json.load(response)
            except (ValueError, UnicodeError):
                # Private response bodies are never surfaced, including malformed JSON.
                return response.status, None
            return response.status, body
    except urllib.error.HTTPError as error:
        # Error body is intentionally not logged because private responses are redacted wholesale.
        return error.code, None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ResponseLostError("HTTP response was not received") from error


def request_lease(settings: SimulatorSettings, request_id: str) -> dict[str, Any] | None:
    status, body = _post_json(
        f"{settings.api_internal_base_url}/claims/next",
        {"simulator_instance_id": settings.simulator_instance_id, "request_id": request_id},
        settings.simulator_service_token.get_secret_value(),
    )
    if status == 204:
        return None
    if status != 200 or body is None:
        _clear_mutable(body)
        raise RuntimeError(f"lease request failed with safe status {status}")
    try:
        validated = SimulatorLeaseWire.model_validate(body, strict=True).model_dump(mode="json")
    except ValidationError:
        _clear_mutable(body)
        if isinstance(body, dict):
            body["config"] = None
        raise RuntimeError("lease response failed closed-schema validation") from None
    zeroize_private_config(body)
    return validated


def recover_holder_config(
    settings: SimulatorSettings,
    holder: LeaseHolder,
    request_id: str,
    post_function: Callable[[str, dict[str, Any], str], tuple[int, dict[str, Any] | None]] = _post_json,
) -> dict[str, Any]:
    """Retrieve private config only in memory for an acknowledged exact holder."""

    status, response = post_function(
        f"{settings.api_internal_base_url}/runs/{holder.run_id}/recover-config",
        {
            "simulator_instance_id": holder.simulator_instance_id,
            "lease_id": holder.lease_id,
            "lease_generation": holder.lease_generation,
        },
        settings.simulator_service_token.get_secret_value(),
    )
    if status != 200 or response is None:
        _clear_mutable(response)
        error_type = TerminalRuntimeError if status in (403, 409) else RuntimeError
        raise error_type(f"holder config recovery failed with safe status {status}")
    try:
        validated = SimulatorLeaseWire.model_validate(response, strict=True)
    except ValidationError:
        _clear_mutable(response)
        raise RuntimeError("holder config recovery failed closed-schema validation") from None
    if (
        validated.config.run_id != holder.run_id
        or validated.lease_id != holder.lease_id
        or validated.lease_generation != holder.lease_generation
        or validated.simulator_instance_id != holder.simulator_instance_id
        or validated.request_id != request_id
    ):
        _clear_mutable(response)
        raise TerminalRuntimeError("holder config recovery identity failed closed validation")
    recovered = validated.model_dump(mode="json")
    zeroize_private_config(response)
    return recovered


def _parse_exact_millisecond_timestamp(value: object) -> datetime:
    if not isinstance(value, str) or RFC3339_UTC_MILLISECONDS.fullmatch(value) is None:
        raise RuntimeError("lease expiry is not exact RFC3339 UTC milliseconds")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def acknowledge(
    settings: SimulatorSettings,
    lease: dict[str, Any],
    post_function: Callable[[str, dict[str, Any], str], tuple[int, dict[str, Any] | None]] = _post_json,
    now_function: Callable[[], datetime] = lambda: datetime.now(UTC),
    *,
    allow_expired_idempotent_recovery: bool = False,
) -> dict[str, Any]:
    expiry = _parse_exact_millisecond_timestamp(lease.get("lease_expires_at"))
    url = f"{settings.api_internal_base_url}/claims/{lease['lease_id']}/ack"
    body = {
        "simulator_instance_id": settings.simulator_instance_id,
        "lease_generation": lease["lease_generation"],
    }
    token = settings.simulator_service_token.get_secret_value()
    for attempt in range(settings.simulator_initial_ack_retries):
        if not allow_expired_idempotent_recovery and now_function() >= expiry:
            raise TerminalRuntimeError(
                "lease acknowledgement failed closed because the lease expired"
            )
        try:
            status, response = post_function(url, body, token)
        except ResponseLostError:
            if attempt + 1 < settings.simulator_initial_ack_retries and (
                allow_expired_idempotent_recovery or now_function() < expiry
            ):
                continue
            raise RuntimeError("lease acknowledgement response was not recovered before expiry") from None
        if status != 200 or response is None:
            _clear_mutable(response)
            raise TerminalRuntimeError(
                f"lease acknowledgement failed with safe status {status}"
            )
        try:
            validated = SimulatorLeaseAckResponseWire.model_validate(response, strict=True)
        except ValidationError:
            _clear_mutable(response)
            raise TerminalRuntimeError(
                "lease acknowledgement response failed closed-schema validation"
            ) from None
        expected_run_id = lease.get("config", {}).get("run_id") if isinstance(lease.get("config"), dict) else None
        if (
            validated.run_id != expected_run_id
            or validated.lease_id != lease.get("lease_id")
            or validated.lease_generation != lease.get("lease_generation")
        ):
            _clear_mutable(response)
            raise TerminalRuntimeError(
                "lease acknowledgement response failed closed-schema validation"
            )
        return validated.model_dump(mode="json")
    raise RuntimeError("lease acknowledgement failed closed")


def poll_next_command(
    settings: SimulatorSettings,
    holder: LeaseHolder,
    last_applied_command_version: int,
    post_function: Callable[[str, dict[str, Any], str], tuple[int, dict[str, Any] | None]] = _post_json,
) -> dict[str, Any] | None:
    """Poll exactly the next command while retaining no private simulation truth."""

    url = f"{settings.api_internal_base_url}/runs/{holder.run_id}/commands/next"
    request_body = {
        "simulator_instance_id": holder.simulator_instance_id,
        "lease_id": holder.lease_id,
        "lease_generation": holder.lease_generation,
        "last_applied_command_version": last_applied_command_version,
    }
    token = settings.simulator_service_token.get_secret_value()
    for attempt in range(settings.simulator_command_poll_retries):
        try:
            status, response = post_function(url, request_body, token)
            break
        except ResponseLostError:
            if attempt + 1 == settings.simulator_command_poll_retries:
                raise RuntimeError("command poll response was not recovered") from None
    else:
        raise RuntimeError("command poll response was not recovered")
    if status == 204:
        if response is not None:
            _clear_mutable(response)
            raise RuntimeError("command poll 204 response failed closed-schema validation")
        return None
    if status != 200 or response is None:
        _clear_mutable(response)
        error_type = TerminalRuntimeError if status in (403, 409) else RuntimeError
        raise error_type(f"command poll failed with safe status {status}")
    try:
        delivery = CommandDeliveryWire.model_validate(response, strict=True)
    except ValidationError:
        _clear_mutable(response)
        raise RuntimeError("command delivery failed closed-schema validation") from None
    if delivery.run_id != holder.run_id:
        _clear_mutable(response)
        raise RuntimeError("command delivery identity failed closed-schema validation")
    if delivery.command_version != last_applied_command_version + 1:
        _clear_mutable(response)
        raise RuntimeError("command delivery cursor failed closed-schema validation")
    validated_response = delivery.model_dump(mode="json")
    _clear_mutable(response)
    return validated_response


def acknowledge_command(
    settings: SimulatorSettings,
    holder: LeaseHolder,
    command: dict[str, Any],
    outcome: Literal["applied", "failed"],
    observed_state: Literal["running", "paused", "reset", "failed"],
    safe_failure_code: str | None,
    post_function: Callable[[str, dict[str, Any], str], tuple[int, dict[str, Any] | None]] = _post_json,
    now_function: Callable[[], datetime] = lambda: datetime.now(UTC),
    *,
    allow_expired_idempotent_recovery: bool = False,
) -> dict[str, Any]:
    """ACK idempotently; local state must not change until this returns validated 200."""

    try:
        delivery = CommandDeliveryWire.model_validate(command, strict=True)
    except ValidationError:
        raise RuntimeError("command ACK input failed closed-schema validation") from None
    if delivery.run_id != holder.run_id:
        raise RuntimeError("command ACK identity failed closed-schema validation")
    deadline = _parse_exact_millisecond_timestamp(delivery.ack_deadline)
    body = {
        "simulator_instance_id": holder.simulator_instance_id,
        "lease_id": holder.lease_id,
        "lease_generation": holder.lease_generation,
        "command_id": delivery.command_id,
        "outcome": outcome,
        "observed_state": observed_state,
        "safe_failure_code": safe_failure_code,
    }
    url = (
        f"{settings.api_internal_base_url}/runs/{holder.run_id}/commands/"
        f"{delivery.command_version}/ack"
    )
    token = settings.simulator_service_token.get_secret_value()
    for attempt in range(settings.simulator_command_ack_retries):
        if not allow_expired_idempotent_recovery and now_function() >= deadline:
            raise TerminalRuntimeError(
                "command acknowledgement failed closed because the deadline expired"
            )
        try:
            status, response = post_function(url, body, token)
        except ResponseLostError:
            if attempt + 1 < settings.simulator_command_ack_retries and (
                allow_expired_idempotent_recovery or now_function() < deadline
            ):
                continue
            raise RuntimeError("command acknowledgement response was not recovered before deadline") from None
        if status != 200 or response is None:
            _clear_mutable(response)
            error_type = TerminalRuntimeError if status in (403, 409) else RuntimeError
            raise error_type(f"command acknowledgement failed with safe status {status}")
        try:
            validated = CommandAckResponseWire.model_validate(response, strict=True)
        except ValidationError:
            _clear_mutable(response)
            raise RuntimeError("command acknowledgement response failed closed-schema validation") from None
        expected_status = "applied" if outcome == "applied" else "failed"
        if (
            validated.run_id != holder.run_id
            or validated.command_id != delivery.command_id
            or validated.command_version != delivery.command_version
            or validated.status != expected_status
            or validated.applied_state != observed_state
        ):
            _clear_mutable(response)
            raise RuntimeError("command acknowledgement identity failed closed-schema validation")
        return validated.model_dump(mode="json")
    raise RuntimeError("command acknowledgement failed closed")


def zeroize_private_config(lease: dict[str, Any]) -> None:
    config = lease.get("config")
    _clear_mutable(config)
    lease["config"] = None


def _timestamp(base: datetime, ordinal: int) -> str:
    value = base + timedelta(milliseconds=ordinal * 100)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def build_vertical_slice_events(config: dict[str, Any], key_id: str, secret: str) -> list[tuple[str, bytes]]:
    run_id = config["run_id"]
    token = run_id.removeprefix("run_")
    lot_id = f"LOT-{token}-0001"
    device_id = f"DEV-{token}-0001-0001"
    base = datetime.now(UTC)
    station_measurements: dict[StationId, dict[str, float]] = {
        StationId.PKG_01: {
            "alignment_error_um": 3.2, "bond_force_n": 12.1, "stage_temperature_c": 150.2,
            "placement_time_ms": 421.0, "vision_confidence": 0.98, "vacuum_pressure_kpa": -62.0,
            "cycle_time_ms": 982.0, "die_visual_score": 97.0,
        },
        StationId.PKG_02: {
            "bond_force_n": 0.72, "ultrasonic_energy_au": 52.0, "bond_time_ms": 38.0,
            "loop_height_um": 211.0, "pull_strength_estimate_n": 0.63,
            "inspection_score": 96.0, "cycle_time_ms": 1118.0,
        },
        StationId.TST_01: {
            "chamber_temperature_c": 25.1, "socket_contact_resistance_mohm": 34.0,
            "index_time_ms": 477.0, "device_position_error_um": 11.0, "jam_count": 0.0,
            "temperature_soak_time_s": 30.0, "cycle_time_ms": 899.0,
        },
        StationId.TST_02: {
            "breakdown_voltage_v": 612.0, "leakage_current_ua": 8.0,
            "on_resistance_mohm": 34.0, "forward_voltage_v": 1.18,
            "thermal_resistance_c_per_w": 0.68, "test_duration_ms": 758.0,
        },
    }
    output: list[tuple[str, bytes]] = []
    ordinal = 0
    for route_step, station in enumerate(StationId, start=1):
        site_id = 1 if route_step >= 3 else None
        enter_event = (EventType.DEVICE_TRANSITION, {
                "transition": "enter", "route_step": route_step, "outcome": None,
                "site_id": site_id, "cycle_index": 1,
            })
        exit_event = (EventType.DEVICE_TRANSITION, {
                "transition": "exit", "route_step": route_step, "outcome": "completed",
                "site_id": site_id, "cycle_index": 1,
            })
        if station == StationId.TST_02:
            # TST-02 publishes its authoritative measurements only in test.result.
            station_events = [enter_event, (EventType.TEST_RESULT, {
                "site_id": 1, "measurements": station_measurements[station],
                "test_program_version": "SIM-POWER-1.0", "result": "pass", "failure_codes": [],
            }), exit_event]
        else:
            station_events = [enter_event, (EventType.TELEMETRY_MEASUREMENT, {
                "sample_kind": "device_cycle", "measurements": station_measurements[station],
                "station_state": "running", "site_id": site_id,
                "config_version": "station-baselines-v1",
            }), exit_event]
        for sequence, (event_type, payload) in enumerate(station_events, start=1):
            ordinal += 1
            event: dict[str, Any] = {
                "event_id": f"evt_{token}_{route_step}_{sequence}",
                "event_type": event_type.value,
                "schema_version": "1.0",
                "timestamp": _timestamp(base, ordinal),
                "factory_id": "SIM-FAB-01",
                "station_id": station.value,
                "simulation_run_id": run_id,
                "lot_id": lot_id,
                "device_id": device_id,
                "sequence_number": sequence,
                "payload": payload,
                "simulated": True,
                "key_id": key_id,
            }
            event["signature"] = sign_event(event, secret)
            envelope = EventEnvelope.model_validate(event)
            output.append((event_topic(envelope), rfc8785.dumps(event)))
    return output


class MqttPublisher:
    def __init__(self, settings: SimulatorSettings) -> None:
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=settings.simulator_instance_id)
        self.client.connect(settings.mqtt_host, settings.mqtt_port, 30)
        self.client.loop_start()

    def publish(self, topic: str, payload: bytes) -> None:
        result = self.client.publish(topic, payload, qos=1, retain=False)
        result.wait_for_publish(timeout=5)
        if not result.is_published():
            raise RuntimeError("MQTT publish was not acknowledged")

    def close(self) -> None:
        self.client.disconnect()
        self.client.loop_stop()


def _validate_plan_topology(
    normal_plan: tuple[PlannedEvent, ...], configured_plan: tuple[PlannedEvent, ...]
) -> None:
    if not normal_plan or len(normal_plan) % 12 or len(normal_plan) != len(configured_plan):
        raise RuntimeError("simulation plans failed closed topology validation")
    identity_keys = (
        "event_id",
        "event_type",
        "timestamp",
        "factory_id",
        "station_id",
        "simulation_run_id",
        "lot_id",
        "device_id",
        "sequence_number",
        "key_id",
    )
    for normal_event, configured_event in zip(normal_plan, configured_plan, strict=True):
        if normal_event.topic != configured_event.topic:
            raise RuntimeError("simulation plans failed closed topic validation")
        normal_body = json.loads(normal_event.payload)
        configured_body = json.loads(configured_event.payload)
        if any(normal_body[key] != configured_body[key] for key in identity_keys):
            raise RuntimeError("simulation plans failed closed identity validation")


def _materialize_stage3_plans(
    settings: SimulatorSettings, lease: dict[str, Any]
) -> tuple[LeaseHolder, tuple[PlannedEvent, ...], tuple[PlannedEvent, ...], float, bool]:
    """Build both blinded choices, then best-effort clear all private config dictionaries."""

    validated_config: dict[str, Any] | None = None
    normal_config: dict[str, Any] | None = None
    try:
        try:
            validated_config = PrivateSimulationConfig.model_validate(
                lease.get("config"), strict=True
            ).model_dump(mode="json")
        except ValidationError:
            raise RuntimeError("private simulation config failed closed validation") from None
        run_id = validated_config["run_id"]
        if lease.get("simulator_instance_id") != settings.simulator_instance_id:
            raise RuntimeError("lease holder identity failed closed validation")
        holder = LeaseHolder(
            run_id=run_id,
            simulator_instance_id=settings.simulator_instance_id,
            lease_id=str(lease["lease_id"]),
            lease_generation=int(lease["lease_generation"]),
        )
        configured_plan = build_run_events(
            validated_config,
            settings.mqtt_hmac_key_id,
            settings.mqtt_hmac_secret.get_secret_value(),
        )
        normal_config = dict(validated_config)
        normal_config["exact_scenario"] = "normal"
        normal_config["fault"] = {"type": "normal"}
        normal_plan = build_run_events(
            normal_config,
            settings.mqtt_hmac_key_id,
            settings.mqtt_hmac_secret.get_secret_value(),
        )
        _validate_plan_topology(normal_plan, configured_plan)
        speed_multiplier = float(validated_config["speed_multiplier"])
        starts_activated = validated_config["exact_scenario"] == "normal"
        return holder, normal_plan, configured_plan, speed_multiplier, starts_activated
    finally:
        if normal_config is not None:
            zeroize_private_config({"config": normal_config})
        if validated_config is not None:
            zeroize_private_config({"config": validated_config})
        zeroize_private_config(lease)


def _apply_command_delivery(
    settings: SimulatorSettings,
    holder: LeaseHolder,
    state: AppliedRunState,
    command: dict[str, Any],
    command_ack_function: Callable[
        [SimulatorSettings, LeaseHolder, dict[str, Any], str, str, str | None], dict[str, Any]
    ],
    checkpoint_path: Path | None = None,
) -> str:
    """Stop before ACK for pause/reset and apply every transition only after validated ACK."""

    try:
        delivery = CommandDeliveryWire.model_validate(command, strict=True)
    except ValidationError:
        raise RuntimeError("command delivery failed closed local validation") from None
    if delivery.command_version != state.last_applied_command_version + 1:
        raise RuntimeError("command delivery cursor failed closed local validation")
    target: Literal["running", "paused", "reset"] | None = None
    valid = False
    if delivery.command_type == "pause" and state.observed_state == "running":
        target, valid = "paused", True
    elif delivery.command_type == "resume" and state.observed_state == "paused":
        target, valid = "running", True
    elif delivery.command_type == "reset" and state.observed_state in ("running", "paused"):
        target, valid = "reset", True
    elif (
        delivery.command_type == "activate_blinded_fault"
        and state.observed_state == "running"
        and not state.blinded_fault_active
    ):
        target, valid = "running", True

    if not valid or target is None:
        update_runtime_checkpoint(
            checkpoint_path, pending_command=delivery.model_dump(mode="json")
        )
        command_ack_function(
            settings,
            holder,
            command,
            "failed",
            "failed",
            "simulator_state_mismatch",
        )
        state.observed_state = "failed"
        update_runtime_checkpoint(
            checkpoint_path,
            observed_state=state.observed_state,
            pending_command=None,
        )
        return delivery.command_type

    # Publication is single-threaded and remains stopped throughout this call.
    update_runtime_checkpoint(
        checkpoint_path, pending_command=delivery.model_dump(mode="json")
    )
    command_ack_function(settings, holder, command, "applied", target, None)
    state.observed_state = target
    state.last_applied_command_version = delivery.command_version
    if delivery.command_type == "activate_blinded_fault":
        state.blinded_fault_active = True
    update_runtime_checkpoint(
        checkpoint_path,
        observed_state=state.observed_state,
        last_applied_command_version=state.last_applied_command_version,
        blinded_fault_active=state.blinded_fault_active,
        pending_command=None,
    )
    return delivery.command_type


def _checkpoint_for_new_lease(lease: dict[str, Any]) -> dict[str, Any]:
    try:
        validated = SimulatorLeaseWire.model_validate(lease, strict=True)
    except ValidationError:
        _clear_mutable(lease)
        raise RuntimeError("lease failed closed local validation") from None
    config = validated.config
    return {
        "checkpoint_version": "1.0",
        "run_id": config.run_id,
        "lease_id": validated.lease_id,
        "lease_generation": validated.lease_generation,
        "simulator_instance_id": validated.simulator_instance_id,
        "request_id": validated.request_id,
        "initial_lease_acknowledged": False,
        "published_event_index": 0,
        "observed_state": "running",
        "last_applied_command_version": 0,
        "blinded_fault_active": config.exact_scenario == "normal",
        "chunk_uses_configured_plan": None,
        "pending_command": None,
    }


def _execute_materialized_stage3(
    settings: SimulatorSettings,
    lease: dict[str, Any],
    checkpoint_path: Path | None,
    publisher_factory: Callable[[SimulatorSettings], MqttPublisher],
    command_poll_function: Callable[
        [SimulatorSettings, LeaseHolder, int], dict[str, Any] | None
    ],
    command_ack_function: Callable[
        [SimulatorSettings, LeaseHolder, dict[str, Any], str, str, str | None], dict[str, Any]
    ],
    sleep_function: Callable[[float], None],
    monotonic_function: Callable[[], float],
    heartbeat_function: Callable[[], None],
) -> int:
    holder, normal_plan, configured_plan, speed_multiplier, starts_activated = (
        _materialize_stage3_plans(settings, lease)
    )
    if checkpoint_path is None:
        checkpoint = {
            "published_event_index": 0,
            "observed_state": "running",
            "last_applied_command_version": 0,
            "blinded_fault_active": starts_activated,
            "chunk_uses_configured_plan": None,
            "pending_command": None,
        }
    else:
        checkpoint = load_runtime_checkpoint(checkpoint_path)
    try:
        published = checkpoint["published_event_index"]
        if type(published) is not int or not 0 <= published <= len(configured_plan):
            raise RuntimeError("runtime checkpoint event index failed closed validation")
        state = AppliedRunState(
            observed_state=checkpoint["observed_state"],
            last_applied_command_version=checkpoint["last_applied_command_version"],
            blinded_fault_active=checkpoint["blinded_fault_active"],
        )
        chunk_choice = checkpoint["chunk_uses_configured_plan"]
        pending_command = (
            CommandDeliveryWire.model_validate(
                checkpoint["pending_command"], strict=True
            ).model_dump(mode="json")
            if checkpoint["pending_command"] is not None
            else None
        )
    finally:
        _clear_mutable(checkpoint)

    if state.observed_state in ("reset", "failed"):
        clear_runtime_checkpoint(checkpoint_path)
        return published

    # A crash may happen after the server commits an ACK but before local state
    # advances. Replaying this exact pending command is therefore mandatory.
    if pending_command is not None:
        _apply_command_delivery(
            settings,
            holder,
            state,
            pending_command,
            command_ack_function,
            checkpoint_path,
        )
        _clear_mutable(pending_command)
        if state.observed_state in ("reset", "failed"):
            clear_runtime_checkpoint(checkpoint_path)
            return published

    publisher = publisher_factory(settings)
    next_command_poll = monotonic_function()
    next_publication = next_command_poll
    delay = settings.simulator_base_event_interval_seconds / speed_multiplier
    closed_cleanly = False
    try:
        while published < len(configured_plan):
            heartbeat_function()
            now = monotonic_function()
            if state.observed_state == "paused" or now >= next_command_poll:
                command = command_poll_function(
                    settings, holder, state.last_applied_command_version
                )
                next_command_poll = monotonic_function() + settings.simulator_command_poll_interval_seconds
                if command is not None:
                    command_type = _apply_command_delivery(
                        settings,
                        holder,
                        state,
                        command,
                        command_ack_function,
                        checkpoint_path,
                    )
                    _clear_mutable(command)
                    if command_type == "resume" and state.observed_state == "running":
                        next_publication = monotonic_function()
                    if command_type in ("pause", "reset"):
                        continue

            if state.observed_state in ("reset", "failed"):
                break
            if state.observed_state == "paused":
                remaining = max(0.0, next_command_poll - monotonic_function())
                sleep_function(min(settings.simulator_command_poll_interval_seconds, remaining))
                continue

            now = monotonic_function()
            if now >= next_publication:
                if chunk_choice is None:
                    if published % 12:
                        raise RuntimeError("runtime checkpoint chunk choice is missing")
                    chunk_choice = state.blinded_fault_active
                    update_runtime_checkpoint(
                        checkpoint_path, chunk_uses_configured_plan=chunk_choice
                    )
                chunk_start = (published // 12) * 12
                source = configured_plan if chunk_choice else normal_plan
                selected_chunk = source[chunk_start : chunk_start + 12]
                event = selected_chunk[published % 12]
                publisher.publish(event.topic, event.payload)
                published += 1
                if published % 12 == 0:
                    chunk_choice = None
                update_runtime_checkpoint(
                    checkpoint_path,
                    published_event_index=published,
                    chunk_uses_configured_plan=chunk_choice,
                )
                next_publication = monotonic_function() + delay
                continue

            wake_at = min(next_command_poll, next_publication)
            sleep_function(max(0.0, wake_at - now))
        closed_cleanly = True
    finally:
        publisher.close()

    if closed_cleanly and (
        published == len(configured_plan) or state.observed_state in ("reset", "failed")
    ):
        clear_runtime_checkpoint(checkpoint_path)
    return published


def execute_stage3_lease(
    settings: SimulatorSettings,
    lease: dict[str, Any],
    ack_function: Callable[[SimulatorSettings, dict[str, Any]], dict[str, Any]] = acknowledge,
    publisher_factory: Callable[[SimulatorSettings], MqttPublisher] = MqttPublisher,
    command_poll_function: Callable[
        [SimulatorSettings, LeaseHolder, int], dict[str, Any] | None
    ] = poll_next_command,
    command_ack_function: Callable[
        [SimulatorSettings, LeaseHolder, dict[str, Any], str, str, str | None], dict[str, Any]
    ] = acknowledge_command,
    sleep_function: Callable[[float], None] = time.sleep,
    monotonic_function: Callable[[], float] = time.monotonic,
    heartbeat_function: Callable[[], None] = lambda: None,
    checkpoint_path: Path | None = None,
) -> int:
    """Publish a command-controlled deterministic Stage 3 run.

    The publisher is not constructed until the initial lease ACK has returned a
    validated 200 and both plans have been safely materialized.
    """

    resolved_path = checkpoint_path if checkpoint_path is not None else _checkpoint_path(settings)
    checkpoint = _checkpoint_for_new_lease(lease)
    try:
        write_runtime_checkpoint(resolved_path, checkpoint)
    finally:
        _clear_mutable(checkpoint)
    try:
        ack_function(settings, lease)
        update_runtime_checkpoint(resolved_path, initial_lease_acknowledged=True)
        return _execute_materialized_stage3(
            settings,
            lease,
            resolved_path,
            publisher_factory,
            command_poll_function,
            command_ack_function,
            sleep_function,
            monotonic_function,
            heartbeat_function,
        )
    except TerminalRuntimeError:
        clear_runtime_checkpoint(resolved_path)
        zeroize_private_config(lease)
        raise
    except Exception:
        zeroize_private_config(lease)
        raise


def recover_stage3_checkpoint(
    settings: SimulatorSettings,
    publisher_factory: Callable[[SimulatorSettings], MqttPublisher] = MqttPublisher,
    command_poll_function: Callable[
        [SimulatorSettings, LeaseHolder, int], dict[str, Any] | None
    ] = poll_next_command,
    command_ack_function: Callable[
        [SimulatorSettings, LeaseHolder, dict[str, Any], str, str, str | None], dict[str, Any]
    ] | None = None,
    sleep_function: Callable[[float], None] = time.sleep,
    monotonic_function: Callable[[], float] = time.monotonic,
    heartbeat_function: Callable[[], None] = lambda: None,
    checkpoint_path: Path | None = None,
    recovery_ack_function: Callable[[SimulatorSettings, dict[str, Any]], dict[str, Any]] | None = None,
    claim_recovery_function: Callable[
        [SimulatorSettings, str], dict[str, Any] | None
    ] | None = None,
    config_recovery_function: Callable[
        [SimulatorSettings, LeaseHolder, str], dict[str, Any]
    ] | None = None,
) -> int:
    """Recover config in memory, re-ACK, and continue a crash-interrupted run."""

    resolved_path = checkpoint_path if checkpoint_path is not None else _checkpoint_path(settings)
    if resolved_path is None:
        raise RuntimeError("runtime recovery requires a durable state path")
    checkpoint = load_runtime_checkpoint(resolved_path)
    try:
        holder = LeaseHolder(
            run_id=checkpoint["run_id"],
            simulator_instance_id=checkpoint["simulator_instance_id"],
            lease_id=checkpoint["lease_id"],
            lease_generation=checkpoint["lease_generation"],
        )
        request_id = checkpoint["request_id"]
        initial_acknowledged = checkpoint["initial_lease_acknowledged"]
    finally:
        _clear_mutable(checkpoint)

    if recovery_ack_function is None:
        def recovery_ack_function(
            value_settings: SimulatorSettings, value_lease: dict[str, Any]
        ) -> dict[str, Any]:
            return acknowledge(
                value_settings,
                value_lease,
                allow_expired_idempotent_recovery=True,
            )
    if command_ack_function is None:
        def command_ack_function(
            value_settings: SimulatorSettings,
            holder: LeaseHolder,
            command: dict[str, Any],
            outcome: str,
            observed_state: str,
            safe_failure_code: str | None,
        ) -> dict[str, Any]:
            return acknowledge_command(
                value_settings,
                holder,
                command,
                outcome,
                observed_state,
                safe_failure_code,
                allow_expired_idempotent_recovery=True,
            )
    if claim_recovery_function is None:
        claim_recovery_function = request_lease
    if config_recovery_function is None:
        config_recovery_function = recover_holder_config

    lease: dict[str, Any] | None = None
    try:
        if initial_acknowledged:
            lease = config_recovery_function(settings, holder, request_id)
        else:
            lease = claim_recovery_function(settings, request_id)
            if lease is None:
                # A committed initial ACK whose 200 response was lost moves the
                # public run out of the claimable queue. The exact stored holder
                # can still recover its config through the authenticated holder
                # route; an actually unacknowledged lease is recovered by the
                # idempotent claim replay above.
                lease = config_recovery_function(settings, holder, request_id)
            try:
                replayed = SimulatorLeaseWire.model_validate(lease, strict=True)
            except ValidationError:
                _clear_mutable(lease)
                raise TerminalRuntimeError(
                    "pre-ACK claim recovery failed closed validation"
                ) from None
            if (
                replayed.config.run_id != holder.run_id
                or replayed.lease_id != holder.lease_id
                or replayed.lease_generation != holder.lease_generation
                or replayed.simulator_instance_id != holder.simulator_instance_id
                or replayed.request_id != request_id
            ):
                _clear_mutable(lease)
                raise TerminalRuntimeError(
                    "pre-ACK claim recovery identity failed closed validation"
                )
        recovery_ack_function(settings, lease)
        update_runtime_checkpoint(resolved_path, initial_lease_acknowledged=True)
        return _execute_materialized_stage3(
            settings,
            lease,
            resolved_path,
            publisher_factory,
            command_poll_function,
            command_ack_function,
            sleep_function,
            monotonic_function,
            heartbeat_function,
        )
    except TerminalRuntimeError:
        clear_runtime_checkpoint(resolved_path)
        if lease is not None:
            zeroize_private_config(lease)
        raise
    except Exception:
        if lease is not None:
            zeroize_private_config(lease)
        raise


def execute_acknowledged_lease(
    settings: SimulatorSettings,
    lease: dict[str, Any],
    ack_function: Callable[[SimulatorSettings, dict[str, Any]], dict[str, Any]] = acknowledge,
    publisher_factory: Callable[[SimulatorSettings], MqttPublisher] = MqttPublisher,
) -> int:
    # This call is deliberately the only path to constructing a publisher.
    validated_config: dict[str, Any] | None = None
    try:
        ack_function(settings, lease)
        try:
            validated_config = PrivateSimulationConfig.model_validate(
                lease.get("config"), strict=True
            ).model_dump(mode="json")
        except ValidationError:
            raise RuntimeError("private simulation config failed closed validation") from None
        events = build_vertical_slice_events(
            validated_config,
            settings.mqtt_hmac_key_id,
            settings.mqtt_hmac_secret.get_secret_value(),
        )
    finally:
        if validated_config is not None:
            zeroize_private_config({"config": validated_config})
        zeroize_private_config(lease)
    publisher = publisher_factory(settings)
    try:
        for topic, payload in events:
            publisher.publish(topic, payload)
        return len(events)
    finally:
        publisher.close()


def process_available_lease(settings: SimulatorSettings, request_id: str) -> bool:
    """Stage 2 compatibility helper retained for the original vertical-slice tests."""

    lease = request_lease(settings, request_id)
    if lease is None:
        return False
    execute_acknowledged_lease(settings, lease)
    return True


def process_available_stage3_lease(
    settings: SimulatorSettings,
    request_id: str,
    heartbeat_function: Callable[[], None] = lambda: None,
) -> bool:
    if runtime_checkpoint_exists(settings):
        recover_stage3_checkpoint(settings, heartbeat_function=heartbeat_function)
        return True
    lease = request_lease(settings, request_id)
    if lease is None:
        return False
    execute_stage3_lease(settings, lease, heartbeat_function=heartbeat_function)
    return True


def run(settings: SimulatorSettings) -> None:
    validate_runtime_settings(settings)
    heartbeat_path = Path(settings.simulator_heartbeat_path)
    logger.info(
        "Simulator Stage 3 started",
        extra={"instance_id": settings.simulator_instance_id, "simulated": True},
    )
    request_id = f"request_{uuid.uuid4().hex}"
    while True:
        publishing = False
        try:
            if runtime_checkpoint_exists(settings):
                publishing = True
                last_heartbeat = 0.0

                def active_heartbeat() -> None:
                    nonlocal last_heartbeat
                    now = time.monotonic()
                    if now - last_heartbeat >= 5.0:
                        write_heartbeat(
                            heartbeat_path, collect_status(settings, publishing=True)
                        )
                        last_heartbeat = now

                active_heartbeat()
                published = recover_stage3_checkpoint(
                    settings, heartbeat_function=active_heartbeat
                )
                publishing = False
                logger.info(
                    "Simulated deterministic run recovery ended",
                    extra={"event_count": published, "simulated": True},
                )
                request_id = f"request_{uuid.uuid4().hex}"
            else:
                lease = request_lease(settings, request_id)
                if lease is None:
                    # A 204 definitively ends this empty claim cycle.
                    request_id = f"request_{uuid.uuid4().hex}"
                else:
                    publishing = True
                    last_heartbeat = 0.0

                    def active_heartbeat() -> None:
                        nonlocal last_heartbeat
                        now = time.monotonic()
                        if now - last_heartbeat >= 5.0:
                            write_heartbeat(
                                heartbeat_path, collect_status(settings, publishing=True)
                            )
                            last_heartbeat = now

                    active_heartbeat()
                    published = execute_stage3_lease(
                        settings, lease, heartbeat_function=active_heartbeat
                    )
                    publishing = False
                    logger.info(
                        "Simulated deterministic run publication ended",
                        extra={"event_count": published, "simulated": True},
                    )
                    request_id = f"request_{uuid.uuid4().hex}"
        except Exception:
            publishing = False
            # Do not render exception values or chains from private endpoints.
            logger.error(
                "Simulator lease cycle failed closed",
                extra={"failure_code": "simulator_runtime_error", "simulated": True},
            )
            # The request id deliberately remains unchanged. A transport loss
            # before the claim response must replay the same unexpired lease.
        write_heartbeat(heartbeat_path, collect_status(settings, publishing=publishing))
        time.sleep(settings.simulator_poll_interval_seconds)


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    run(settings)


if __name__ == "__main__":
    main()
