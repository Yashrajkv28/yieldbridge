from __future__ import annotations

import json
import logging
import os
import stat
import traceback
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from yieldbridge_simulator.config import SimulatorSettings
from yieldbridge_simulator.engine import build_run_events
from yieldbridge_simulator.service import (
    LeaseHolder,
    ResponseLostError,
    TerminalRuntimeError,
    acknowledge,
    acknowledge_command,
    clear_runtime_checkpoint,
    execute_stage3_lease,
    load_runtime_checkpoint,
    poll_next_command,
    recover_holder_config,
    recover_stage3_checkpoint,
    request_lease,
    run,
    validate_runtime_settings,
)
import yieldbridge_simulator.service as simulator_service


SECRET = "yieldbridge-stage3-runtime-fixture-secret"
KEY_ID = "stage3-runtime-v1"


def private_config(
    scenario: str = "normal", *, speed_multiplier: float = 1.0, devices_per_lot: int = 1
) -> dict[str, object]:
    faults: dict[str, dict[str, object]] = {
        "normal": {"type": "normal"},
        "pkg_alignment_drift": {
            "type": "pkg_alignment_drift",
            "start_global_ordinal": 40,
            "ramp_devices": 60,
            "max_addition_um": 32,
        },
        "handler_site3_contact_degradation": {
            "type": "handler_site3_contact_degradation",
            "site_id": 3,
            "first_site_exposure_index": 11,
            "ramp_site_exposures": 40,
            "max_addition_mohm": 220,
        },
        "handler_thermal_instability": {
            "type": "handler_thermal_instability",
            "start_global_ordinal": 40,
            "amplitude_c": 14,
            "period_devices": 8,
        },
    }
    return {
        "run_id": "run_STG3RTM0",
        "seed": 20260806,
        "exact_scenario": scenario,
        "formula_id": "causal-model-v1",
        "station_baselines_version": "station-baselines-v1",
        "devices_per_lot": devices_per_lot,
        "lot_count": 1,
        "speed_multiplier": speed_multiplier,
        "fault": faults[scenario],
    }


def lease(config: dict[str, object]) -> dict[str, object]:
    return {
        "lease_id": "lease_stage3_runtime",
        "lease_generation": 1,
        "simulator_instance_id": "simulator-local-1",
        "request_id": "request-stage3-runtime",
        "lease_expires_at": "2099-08-06T10:30:30.000Z",
        "config": config,
    }


def settings(**overrides: object) -> SimulatorSettings:
    values: dict[str, object] = {
        "simulator_state_path": "",
    }
    values.update(overrides)
    return SimulatorSettings(
        _env_file=None,
        simulator_service_token="service-fixture",
        mqtt_hmac_key_id=KEY_ID,
        mqtt_hmac_secret=SECRET,
        simulator_base_event_interval_seconds=0.1,
        simulator_command_poll_interval_seconds=0.05,
        **values,
    )


class RecordingPublisher:
    def __init__(self, order: list[str] | None = None) -> None:
        self.messages: list[tuple[str, bytes]] = []
        self.order = order
        self.closed = False

    def publish(self, topic: str, payload: bytes) -> None:
        self.messages.append((topic, payload))
        if self.order is not None:
            self.order.append("publish")

    def close(self) -> None:
        self.closed = True


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0
        self.sleeps.append(seconds)
        self.now += seconds if seconds > 0 else 0.000001


class SimulatedCrash(RuntimeError):
    pass


class CrashAfterRecordedPublish(RecordingPublisher):
    def __init__(self, crash_on_count: int) -> None:
        super().__init__()
        self.crash_on_count = crash_on_count

    def publish(self, topic: str, payload: bytes) -> None:
        super().publish(topic, payload)
        if len(self.messages) == self.crash_on_count:
            raise SimulatedCrash("simulated process loss")


def delivery(
    command_type: str, version: int = 1, *, command_id: str | None = None
) -> dict[str, object]:
    desired = {
        "pause": "paused",
        "resume": "running",
        "reset": "reset",
        "activate_blinded_fault": None,
    }[command_type]
    return {
        "command_id": command_id or f"cmd_stage3_{version}",
        "run_id": "run_STG3RTM0",
        "command_version": version,
        "command_type": command_type,
        "desired_state": desired,
        "delivery_attempt": 1,
        "ack_deadline": "2099-08-06T10:30:30.000Z",
    }


def successful_initial_ack(
    value_settings: SimulatorSettings, value_lease: dict[str, Any]
) -> dict[str, object]:
    return {"state": "running"}


def no_command(
    value_settings: SimulatorSettings, holder: LeaseHolder, cursor: int
) -> None:
    return None


def applied_ack(
    value_settings: SimulatorSettings,
    holder: LeaseHolder,
    command: dict[str, Any],
    outcome: str,
    observed_state: str,
    safe_failure_code: str | None,
) -> dict[str, object]:
    assert outcome == "applied"
    assert safe_failure_code is None
    return {"status": "applied", "applied_state": observed_state}


def test_initial_lease_ack_failure_constructs_no_publisher_and_zeroizes_truth() -> None:
    value_lease = lease(private_config("pkg_alignment_drift"))
    config_reference = value_lease["config"]
    publishers: list[RecordingPublisher] = []

    def fail_ack(value_settings: SimulatorSettings, body: dict[str, Any]) -> dict[str, object]:
        raise RuntimeError("initial ACK unavailable")

    with pytest.raises(RuntimeError, match="initial ACK unavailable"):
        execute_stage3_lease(
            settings(),
            value_lease,
            ack_function=fail_ack,
            publisher_factory=lambda _: publishers.append(RecordingPublisher()) or publishers[-1],
        )

    assert publishers == []
    assert config_reference == {}
    assert value_lease["config"] is None


def test_runtime_publishes_full_four_station_stream_and_speed_only_changes_delay() -> None:
    outputs: list[tuple[list[tuple[str, bytes]], float]] = []
    for speed in (0.5, 2.0):
        publisher = RecordingPublisher()
        clock = FakeClock()
        count = execute_stage3_lease(
            settings(),
            lease(private_config(speed_multiplier=speed)),
            ack_function=successful_initial_ack,
            publisher_factory=lambda _, item=publisher: item,
            command_poll_function=no_command,
            command_ack_function=applied_ack,
            sleep_function=clock.sleep,
            monotonic_function=clock.monotonic,
        )
        assert count == len(publisher.messages) == 12
        assert publisher.closed is True
        assert {json.loads(body)["station_id"] for _, body in publisher.messages} == {
            "PKG-01", "PKG-02", "TST-01", "TST-02"
        }
        outputs.append((publisher.messages, clock.now))

    assert outputs[0][0] == outputs[1][0]
    assert outputs[0][1] > outputs[1][1]


def test_pause_and_resume_are_acked_before_publication_and_cursor_is_exact() -> None:
    order: list[str] = []
    publisher = RecordingPublisher(order)
    clock = FakeClock()
    commands = iter([delivery("pause", 1), delivery("resume", 2), None])
    cursors: list[int] = []

    def poll(value_settings: SimulatorSettings, holder: LeaseHolder, cursor: int):
        cursors.append(cursor)
        command = next(commands, None)
        order.append(f"poll:{command['command_type']}" if command else "poll:none")
        return command

    def ack(
        value_settings: SimulatorSettings,
        holder: LeaseHolder,
        command: dict[str, Any],
        outcome: str,
        observed_state: str,
        safe_failure_code: str | None,
    ) -> dict[str, object]:
        assert publisher.messages == []
        order.append(f"ack:{command['command_type']}:{observed_state}")
        return {"status": "applied"}

    count = execute_stage3_lease(
        settings(), lease(private_config()), successful_initial_ack,
        lambda _: publisher, poll, ack, clock.sleep, clock.monotonic,
    )

    assert count == 12
    assert cursors[:2] == [0, 1]
    assert order[:5] == [
        "poll:pause", "ack:pause:paused", "poll:resume", "ack:resume:running", "publish"
    ]


def test_reset_stops_before_ack_and_abandons_every_remaining_event() -> None:
    publisher = RecordingPublisher()
    clock = FakeClock()
    delivered = False

    def poll(value_settings: SimulatorSettings, holder: LeaseHolder, cursor: int):
        nonlocal delivered
        if delivered:
            return None
        delivered = True
        return delivery("reset")

    def ack(
        value_settings: SimulatorSettings,
        holder: LeaseHolder,
        command: dict[str, Any],
        outcome: str,
        observed_state: str,
        safe_failure_code: str | None,
    ) -> dict[str, object]:
        assert publisher.messages == []
        assert observed_state == "reset"
        return {"status": "applied"}

    count = execute_stage3_lease(
        settings(), lease(private_config(devices_per_lot=3)), successful_initial_ack,
        lambda _: publisher, poll, ack, clock.sleep, clock.monotonic,
    )

    assert count == 0
    assert publisher.messages == []
    assert publisher.closed is True


def test_mid_device_activation_waits_for_ack_and_switches_only_at_next_device_chunk() -> None:
    configured = private_config("pkg_alignment_drift", devices_per_lot=41)
    normal = deepcopy(configured)
    normal["exact_scenario"] = "normal"
    normal["fault"] = {"type": "normal"}
    normal_plan = build_run_events(normal, KEY_ID, SECRET)
    fault_plan = build_run_events(configured, KEY_ID, SECRET)
    publisher = RecordingPublisher()
    clock = FakeClock()
    activated = False

    def poll(value_settings: SimulatorSettings, holder: LeaseHolder, cursor: int):
        nonlocal activated
        # First event of device 40 has published, so its 12-event chunk is already frozen normal.
        if not activated and len(publisher.messages) == 39 * 12 + 1:
            activated = True
            return delivery("activate_blinded_fault")
        return None

    def ack(
        value_settings: SimulatorSettings,
        holder: LeaseHolder,
        command: dict[str, Any],
        outcome: str,
        observed_state: str,
        safe_failure_code: str | None,
    ) -> dict[str, object]:
        assert len(publisher.messages) == 39 * 12 + 1
        assert outcome == "applied" and observed_state == "running"
        return {"status": "applied"}

    count = execute_stage3_lease(
        settings(), lease(deepcopy(configured)), successful_initial_ack,
        lambda _: publisher, poll, ack, clock.sleep, clock.monotonic,
    )

    assert count == 41 * 12
    published_payloads = [body for _, body in publisher.messages]
    assert published_payloads[39 * 12 : 40 * 12] == [
        event.payload for event in normal_plan[39 * 12 : 40 * 12]
    ]
    assert published_payloads[40 * 12 : 41 * 12] == [
        event.payload for event in fault_plan[40 * 12 : 41 * 12]
    ]
    assert published_payloads[40 * 12 : 41 * 12] != [
        event.payload for event in normal_plan[40 * 12 : 41 * 12]
    ]


def test_command_http_contracts_fail_closed_and_never_render_private_error_bodies() -> None:
    holder = LeaseHolder("run_STG3RTM0", "simulator-local-1", "lease_stage3_runtime", 1)
    secret_body = {"private_truth": "pkg_alignment_drift"}

    with pytest.raises(RuntimeError, match="safe status 403") as poll_error:
        poll_next_command(settings(), holder, 0, lambda url, body, token: (403, secret_body))
    assert "pkg_alignment_drift" not in str(poll_error.value)

    malformed = delivery("pause") | {"unexpected": "private-value"}
    with pytest.raises(RuntimeError, match="closed-schema validation") as schema_error:
        poll_next_command(settings(), holder, 0, lambda url, body, token: (200, malformed))
    assert "private-value" not in str(schema_error.value)


def test_command_ack_response_loss_retries_identical_body_then_validates_identity() -> None:
    holder = LeaseHolder("run_STG3RTM0", "simulator-local-1", "lease_stage3_runtime", 1)
    command = delivery("pause")
    response = {
        "run_id": "run_STG3RTM0",
        "command_id": command["command_id"],
        "command_version": 1,
        "status": "applied",
        "public_run_version": 3,
        "applied_state": "paused",
        "acknowledged_at": "2026-08-06T10:30:00.000Z",
    }
    calls: list[tuple[str, dict[str, object], str]] = []

    def lost_then_recovered(url: str, body: dict[str, object], token: str):
        calls.append((url, dict(body), token))
        if len(calls) == 1:
            raise ResponseLostError("response lost after commit")
        return 200, response

    result = acknowledge_command(
        settings(), holder, command, "applied", "paused", None, lost_then_recovered
    )

    assert result == response
    assert len(calls) == 2
    assert calls[0] == calls[1]

    wrong = response | {"command_id": "cmd_wrong_identity"}
    with pytest.raises(RuntimeError, match="identity failed"):
        acknowledge_command(
            settings(), holder, command, "applied", "paused", None,
            lambda url, body, token: (200, wrong),
        )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("lease_generation",), True),
        (("lease_generation",), 1.5),
        (("lease_generation",), "1"),
        (("config", "seed"), True),
        (("config", "seed"), 1.5),
        (("config", "seed"), "1"),
        (("config", "devices_per_lot"), True),
        (("config", "devices_per_lot"), 1.5),
        (("config", "speed_multiplier"), "1"),
    ],
)
def test_private_lease_wire_rejects_bool_fraction_and_string_number_coercion(
    monkeypatch: pytest.MonkeyPatch, path: tuple[str, ...], value: object
) -> None:
    wire = lease(private_config())
    target: dict[str, object] = wire
    for component in path[:-1]:
        target = target[component]  # type: ignore[assignment]
    target[path[-1]] = value
    monkeypatch.setattr(
        simulator_service, "_post_json", lambda url, body, token: (200, wire)
    )

    with pytest.raises(RuntimeError, match="closed-schema validation"):
        request_lease(settings(), "request-strict-runtime")

    assert wire == {"config": None}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("command_version", True),
        ("command_version", 1.5),
        ("command_version", "1"),
        ("delivery_attempt", False),
        ("delivery_attempt", 1.5),
        ("delivery_attempt", "1"),
    ],
)
def test_private_command_wire_rejects_integer_coercion_and_clears_response(
    field: str, value: object
) -> None:
    holder = LeaseHolder("run_STG3RTM0", "simulator-local-1", "lease_stage3_runtime", 1)
    wire = delivery("pause")
    wire[field] = value

    with pytest.raises(RuntimeError, match="closed-schema validation"):
        poll_next_command(settings(), holder, 0, lambda url, body, token: (200, wire))

    assert wire == {}


def test_private_validation_traceback_and_runtime_log_do_not_render_markers(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    marker = "PRIVATE_TRUTH_MARKER_DO_NOT_RENDER"
    malformed = lease(private_config())
    malformed["config"][marker] = marker
    monkeypatch.setattr(
        simulator_service, "_post_json", lambda url, body, token: (200, malformed)
    )

    with pytest.raises(RuntimeError) as captured:
        request_lease(settings(), "request-private-marker")
    rendered = "".join(
        traceback.format_exception(type(captured.value), captured.value, captured.value.__traceback__)
    )
    assert marker not in rendered
    assert malformed == {"config": None}

    request_ids: list[str] = []

    def response_lost(value_settings: SimulatorSettings, request_id: str):
        request_ids.append(request_id)
        if len(request_ids) == 1:
            raise ResponseLostError(marker)
        return None

    sleep_calls = 0

    def stop_after_retry(seconds: float) -> None:
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls == 2:
            raise SimulatedCrash("stop test loop")

    monkeypatch.setattr(simulator_service, "runtime_checkpoint_exists", lambda value: False)
    monkeypatch.setattr(simulator_service, "request_lease", response_lost)
    monkeypatch.setattr(simulator_service, "collect_status", lambda value, publishing=False: {
        "timestamp": "2026-08-06T10:30:00+00:00",
        "api_live": True,
        "mqtt_ready": True,
        "publishing": publishing,
    })
    monkeypatch.setattr(simulator_service, "write_heartbeat", lambda path, heartbeat: None)
    monkeypatch.setattr(simulator_service.time, "sleep", stop_after_retry)
    caplog.set_level(logging.ERROR, logger="yieldbridge.simulator")

    with pytest.raises(SimulatedCrash, match="stop test loop"):
        run(settings(simulator_state_path=str(tmp_path / "state" / "runtime.json")))

    assert len(request_ids) == 2
    assert request_ids[0] == request_ids[1]
    assert marker not in caplog.text
    assert any(
        getattr(record, "failure_code", None) == "simulator_runtime_error"
        for record in caplog.records
    )


def test_command_poll_response_loss_retries_identical_cursor_and_body() -> None:
    holder = LeaseHolder("run_STG3RTM0", "simulator-local-1", "lease_stage3_runtime", 1)
    calls: list[tuple[str, dict[str, object], str]] = []

    def two_losses_then_empty(url: str, body: dict[str, object], token: str):
        calls.append((url, dict(body), token))
        if len(calls) < 3:
            raise ResponseLostError("transport unavailable")
        return 204, None

    assert poll_next_command(
        settings(simulator_command_poll_retries=3), holder, 7, two_losses_then_empty
    ) is None
    assert len(calls) == 3
    assert calls[0] == calls[1] == calls[2]
    assert calls[0][1]["last_applied_command_version"] == 7


def test_invalid_local_transition_uses_backend_allowlisted_safe_failure_code(tmp_path: Path) -> None:
    checkpoint = tmp_path / "invalid-transition.json"
    publisher = RecordingPublisher()
    clock = FakeClock()
    commands = iter([delivery("pause", 1), delivery("pause", 2)])
    acknowledgements: list[tuple[str, str, str | None]] = []

    def poll(value_settings: SimulatorSettings, holder: LeaseHolder, cursor: int):
        return next(commands, None)

    def ack(
        value_settings: SimulatorSettings,
        holder: LeaseHolder,
        command: dict[str, Any],
        outcome: str,
        observed_state: str,
        safe_failure_code: str | None,
    ) -> dict[str, object]:
        acknowledgements.append((outcome, observed_state, safe_failure_code))
        return {"status": outcome}

    count = execute_stage3_lease(
        settings(simulator_state_path=str(checkpoint)),
        lease(private_config()),
        successful_initial_ack,
        lambda _: publisher,
        poll,
        ack,
        clock.sleep,
        clock.monotonic,
        checkpoint_path=checkpoint,
    )

    assert count == 0
    assert acknowledgements == [
        ("applied", "paused", None),
        ("failed", "failed", "simulator_state_mismatch"),
    ]
    assert not checkpoint.exists()


def test_event_publish_crash_recovers_with_exact_idempotent_replay(tmp_path: Path) -> None:
    checkpoint = tmp_path / "publish-crash.json"
    crashing = CrashAfterRecordedPublish(crash_on_count=5)
    first_clock = FakeClock()
    runtime_settings = settings(simulator_state_path=str(checkpoint))

    with pytest.raises(SimulatedCrash, match="simulated process loss"):
        execute_stage3_lease(
            runtime_settings,
            lease(private_config()),
            successful_initial_ack,
            lambda _: crashing,
            no_command,
            applied_ack,
            first_clock.sleep,
            first_clock.monotonic,
            checkpoint_path=checkpoint,
        )

    assert checkpoint.exists()
    checkpoint_text = checkpoint.read_text(encoding="utf-8")
    assert "exact_scenario" not in checkpoint_text
    assert "formula_id" not in checkpoint_text
    assert str(private_config()["seed"]) not in checkpoint_text
    persisted = load_runtime_checkpoint(checkpoint)
    assert persisted["published_event_index"] == 4
    recovered = RecordingPublisher()
    second_clock = FakeClock()
    reacks: list[str] = []

    def recovery_ack(value_settings: SimulatorSettings, value_lease: dict[str, Any]):
        reacks.append(value_lease["lease_id"])
        return {"state": "running"}

    count = recover_stage3_checkpoint(
        runtime_settings,
        publisher_factory=lambda _: recovered,
        command_poll_function=no_command,
        command_ack_function=applied_ack,
        sleep_function=second_clock.sleep,
        monotonic_function=second_clock.monotonic,
        checkpoint_path=checkpoint,
        recovery_ack_function=recovery_ack,
        config_recovery_function=lambda value_settings, holder, request_id: lease(
            private_config()
        ),
    )

    assert count == 12
    assert reacks == ["lease_stage3_runtime"]
    assert crashing.messages[-1] == recovered.messages[0]
    event_ids = [json.loads(body)["event_id"] for _, body in crashing.messages + recovered.messages]
    assert len(set(event_ids)) == 12
    assert len(event_ids) == 13
    assert not checkpoint.exists()


def test_pending_activation_ack_is_durable_and_replayed_before_fault_publication(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "pending-command.json"
    runtime_settings = settings(simulator_state_path=str(checkpoint))
    configured = private_config("pkg_alignment_drift", devices_per_lot=40)
    crashing_publisher = RecordingPublisher()
    clock = FakeClock()
    poll_count = 0
    ack_bodies: list[dict[str, object]] = []

    def activation_once(value_settings: SimulatorSettings, holder: LeaseHolder, cursor: int):
        nonlocal poll_count
        poll_count += 1
        return delivery("activate_blinded_fault") if poll_count == 1 else None

    def committed_then_crashed(
        value_settings: SimulatorSettings,
        holder: LeaseHolder,
        command: dict[str, Any],
        outcome: str,
        observed_state: str,
        safe_failure_code: str | None,
    ) -> dict[str, object]:
        ack_bodies.append({
            "command": deepcopy(command), "outcome": outcome,
            "observed_state": observed_state, "safe_failure_code": safe_failure_code,
        })
        raise SimulatedCrash("ACK response lost after commit")

    with pytest.raises(SimulatedCrash, match="ACK response lost after commit"):
        execute_stage3_lease(
            runtime_settings,
            lease(deepcopy(configured)),
            successful_initial_ack,
            lambda _: crashing_publisher,
            activation_once,
            committed_then_crashed,
            clock.sleep,
            clock.monotonic,
            checkpoint_path=checkpoint,
        )

    assert crashing_publisher.messages == []
    checkpoint_text = checkpoint.read_text(encoding="utf-8")
    for marker in ("exact_scenario", "formula_id", '"fault":', "pkg_alignment_drift"):
        assert marker not in checkpoint_text
    persisted = load_runtime_checkpoint(checkpoint)
    assert persisted["pending_command"]["command_type"] == "activate_blinded_fault"
    recovered = RecordingPublisher()
    recovery_clock = FakeClock()

    def recovered_ack(
        value_settings: SimulatorSettings,
        holder: LeaseHolder,
        command: dict[str, Any],
        outcome: str,
        observed_state: str,
        safe_failure_code: str | None,
    ) -> dict[str, object]:
        ack_bodies.append({
            "command": deepcopy(command), "outcome": outcome,
            "observed_state": observed_state, "safe_failure_code": safe_failure_code,
        })
        assert recovered.messages == []
        return {"status": "applied"}

    count = recover_stage3_checkpoint(
        runtime_settings,
        publisher_factory=lambda _: recovered,
        command_poll_function=no_command,
        command_ack_function=recovered_ack,
        sleep_function=recovery_clock.sleep,
        monotonic_function=recovery_clock.monotonic,
        checkpoint_path=checkpoint,
        recovery_ack_function=successful_initial_ack,
        config_recovery_function=lambda value_settings, holder, request_id: lease(
            deepcopy(configured)
        ),
    )

    assert count == 40 * 12
    assert ack_bodies[0] == ack_bodies[1]
    expected_fault = build_run_events(configured, KEY_ID, SECRET)
    assert recovered.messages[-12:] == [
        (event.topic, event.payload) for event in expected_fault[-12:]
    ]
    assert not checkpoint.exists()


def test_checkpoint_validation_is_closed_strict_and_marker_safe(tmp_path: Path) -> None:
    checkpoint = tmp_path / "malformed-checkpoint.json"
    payload = _checkpoint_payload_for_test()
    payload["published_event_index"] = "1"
    payload["private_marker"] = "CHECKPOINT_PRIVATE_MARKER"
    checkpoint.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(RuntimeError) as captured:
        load_runtime_checkpoint(checkpoint)

    rendered = "".join(
        traceback.format_exception(type(captured.value), captured.value, captured.value.__traceback__)
    )
    assert "CHECKPOINT_PRIVATE_MARKER" not in rendered


def _checkpoint_payload_for_test() -> dict[str, object]:
    return {
        "checkpoint_version": "1.0",
        "run_id": "run_STG3RTM0",
        "lease_id": "lease_stage3_runtime",
        "lease_generation": 1,
        "simulator_instance_id": "simulator-local-1",
        "request_id": "request-stage3-runtime",
        "initial_lease_acknowledged": True,
        "published_event_index": 0,
        "observed_state": "running",
        "last_applied_command_version": 0,
        "blinded_fault_active": True,
        "chunk_uses_configured_plan": None,
        "pending_command": None,
    }


def test_runtime_rejects_empty_secrets_before_any_network_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty = SimulatorSettings(
        _env_file=None,
        simulator_service_token="",
        mqtt_hmac_secret="",
        simulator_state_path="state-fixture.json",
    )
    monkeypatch.setattr(
        simulator_service,
        "request_lease",
        lambda *args: pytest.fail("network must not be used before secret validation"),
    )

    with pytest.raises(RuntimeError, match="service secret is empty"):
        run(empty)
    with pytest.raises(RuntimeError, match="service secret is empty"):
        validate_runtime_settings(empty)


def test_clear_runtime_checkpoint_is_idempotent(tmp_path: Path) -> None:
    checkpoint = tmp_path / "clear.json"
    checkpoint.write_text("{}", encoding="utf-8")
    clear_runtime_checkpoint(checkpoint)
    clear_runtime_checkpoint(checkpoint)
    assert not checkpoint.exists()


@pytest.mark.parametrize("generation", [True, 1.5, "1"])
def test_initial_ack_wire_rejects_generation_coercion_before_identity(
    generation: object,
) -> None:
    response = {
        "run_id": "run_STG3RTM0",
        "lease_id": "lease_stage3_runtime",
        "lease_generation": generation,
        "state": "running",
        "acknowledged_at": "2026-08-06T10:30:00.000Z",
    }

    with pytest.raises(TerminalRuntimeError, match="closed-schema validation"):
        acknowledge(
            settings(),
            lease(private_config()),
            lambda url, body, token: (200, response),
        )

    assert response == {}


@pytest.mark.parametrize(
    "response_factory",
    [
        lambda: (500, {"private_marker": "ACK_500_PRIVATE_MARKER"}),
        lambda: (200, {
            "run_id": "run_STG3RTM0",
            "lease_id": "lease_stage3_runtime",
            "lease_generation": True,
            "state": "running",
            "acknowledged_at": "2026-08-06T10:30:00.000Z",
            "private_marker": "ACK_MALFORMED_PRIVATE_MARKER",
        }),
    ],
)
def test_definitive_initial_ack_failure_clears_checkpoint_config_and_response(
    tmp_path: Path, response_factory,
) -> None:
    checkpoint = tmp_path / "ack-terminal" / "runtime.json"
    runtime_settings = settings(simulator_state_path=str(checkpoint))
    value_lease = lease(private_config("pkg_alignment_drift"))
    config_reference = value_lease["config"]
    status, response = response_factory()

    def terminal_ack(value_settings: SimulatorSettings, body: dict[str, Any]):
        return acknowledge(
            value_settings,
            body,
            lambda url, request_body, token: (status, response),
        )

    with pytest.raises(TerminalRuntimeError):
        execute_stage3_lease(
            runtime_settings,
            value_lease,
            ack_function=terminal_ack,
            publisher_factory=lambda _: pytest.fail("publisher must not be constructed"),
            checkpoint_path=checkpoint,
        )

    assert not checkpoint.exists()
    assert config_reference == {}
    assert value_lease["config"] is None
    assert response == {}


def test_pre_ack_checkpoint_contains_only_allowlisted_non_secret_state(tmp_path: Path) -> None:
    checkpoint = tmp_path / "pre-ack" / "runtime.json"
    runtime_settings = settings(simulator_state_path=str(checkpoint))
    value_lease = lease(private_config("pkg_alignment_drift"))

    def crash_before_ack(value_settings: SimulatorSettings, body: dict[str, Any]):
        raise SimulatedCrash("crash before initial ACK")

    with pytest.raises(SimulatedCrash, match="crash before initial ACK"):
        execute_stage3_lease(
            runtime_settings,
            value_lease,
            ack_function=crash_before_ack,
            checkpoint_path=checkpoint,
        )

    raw = checkpoint.read_text(encoding="utf-8")
    decoded = json.loads(raw)
    assert set(decoded) == {
        "checkpoint_version", "run_id", "lease_id", "lease_generation",
        "simulator_instance_id", "request_id", "initial_lease_acknowledged",
        "published_event_index", "observed_state", "last_applied_command_version",
        "blinded_fault_active", "chunk_uses_configured_plan", "pending_command",
    }
    for marker in (
        "exact_scenario", "formula_id", "station_baselines_version", '"fault":',
        "pkg_alignment_drift", str(private_config()["seed"]),
    ):
        assert marker not in raw


def test_pre_ack_recovery_replays_stored_claim_request_id_and_never_calls_recover_config(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "pre-ack-replay" / "runtime.json"
    runtime_settings = settings(simulator_state_path=str(checkpoint))

    with pytest.raises(SimulatedCrash):
        execute_stage3_lease(
            runtime_settings,
            lease(private_config()),
            ack_function=lambda value_settings, body: (_ for _ in ()).throw(
                SimulatedCrash("pre-ACK process loss")
            ),
            checkpoint_path=checkpoint,
        )

    request_ids: list[str] = []

    def replay_claim(value_settings: SimulatorSettings, request_id: str):
        request_ids.append(request_id)
        return lease(private_config())

    publisher = RecordingPublisher()
    clock = FakeClock()
    count = recover_stage3_checkpoint(
        runtime_settings,
        publisher_factory=lambda _: publisher,
        command_poll_function=no_command,
        command_ack_function=applied_ack,
        sleep_function=clock.sleep,
        monotonic_function=clock.monotonic,
        checkpoint_path=checkpoint,
        recovery_ack_function=successful_initial_ack,
        claim_recovery_function=replay_claim,
        config_recovery_function=lambda *args: pytest.fail(
            "recover-config must not be used before initial ACK"
        ),
    )

    assert count == 12
    assert request_ids == ["request-stage3-runtime"]
    assert len(publisher.messages) == 12
    assert not checkpoint.exists()


def test_lost_initial_ack_response_recovers_exact_committed_holder_config(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "ack-response-lost" / "runtime.json"
    runtime_settings = settings(simulator_state_path=str(checkpoint))

    with pytest.raises(ResponseLostError):
        execute_stage3_lease(
            runtime_settings,
            lease(private_config("pkg_alignment_drift")),
            ack_function=lambda value_settings, body: (_ for _ in ()).throw(
                ResponseLostError("initial ACK response lost after commit")
            ),
            checkpoint_path=checkpoint,
        )

    recovered_holders: list[tuple[LeaseHolder, str]] = []

    def recover_committed_holder(
        value_settings: SimulatorSettings, holder: LeaseHolder, request_id: str
    ) -> dict[str, Any]:
        recovered_holders.append((holder, request_id))
        return lease(private_config("pkg_alignment_drift"))

    publisher = RecordingPublisher()
    clock = FakeClock()
    count = recover_stage3_checkpoint(
        runtime_settings,
        publisher_factory=lambda _: publisher,
        command_poll_function=no_command,
        command_ack_function=applied_ack,
        sleep_function=clock.sleep,
        monotonic_function=clock.monotonic,
        checkpoint_path=checkpoint,
        recovery_ack_function=successful_initial_ack,
        claim_recovery_function=lambda value_settings, request_id: None,
        config_recovery_function=recover_committed_holder,
    )

    assert count == 12
    assert recovered_holders == [(
        LeaseHolder("run_STG3RTM0", "simulator-local-1", "lease_stage3_runtime", 1),
        "request-stage3-runtime",
    )]
    assert len(publisher.messages) == 12
    assert not checkpoint.exists()


def test_post_ack_recover_config_client_uses_exact_holder_wire_and_zeroizes_response() -> None:
    holder = LeaseHolder(
        "run_STG3RTM0", "simulator-local-1", "lease_stage3_runtime", 1
    )
    response = lease(private_config("handler_thermal_instability"))
    calls: list[tuple[str, dict[str, object], str]] = []

    def post(url: str, body: dict[str, object], token: str):
        calls.append((url, dict(body), token))
        return 200, response

    recovered = recover_holder_config(
        settings(), holder, "request-stage3-runtime", post
    )

    assert calls == [(
        "http://api:8000/internal/v1/simulator/runs/run_STG3RTM0/recover-config",
        {
            "simulator_instance_id": "simulator-local-1",
            "lease_id": "lease_stage3_runtime",
            "lease_generation": 1,
        },
        "service-fixture",
    )]
    assert recovered["config"]["exact_scenario"] == "handler_thermal_instability"
    assert response["config"] is None


def test_post_ack_recover_config_rejects_coercion_and_clears_private_response() -> None:
    holder = LeaseHolder(
        "run_STG3RTM0", "simulator-local-1", "lease_stage3_runtime", 1
    )
    response = lease(private_config("pkg_alignment_drift"))
    response["lease_generation"] = "1"
    config_reference = response["config"]

    with pytest.raises(RuntimeError, match="closed-schema validation") as captured:
        recover_holder_config(
            settings(), holder, "request-stage3-runtime",
            lambda url, body, token: (200, response),
        )

    assert "pkg_alignment_drift" not in "".join(
        traceback.format_exception(
            type(captured.value), captured.value, captured.value.__traceback__
        )
    )
    assert response == {}
    assert config_reference == {}


def test_checkpoint_default_is_dedicated_per_user_not_project_or_shared_tmp() -> None:
    default_settings = SimulatorSettings(_env_file=None)
    path = Path(default_settings.simulator_state_path)
    assert path.name == "runtime-checkpoint.json"
    rendered = str(path).lower().replace("_", "-")
    assert "yieldbridge-simulator" in rendered or "yieldbridgesimulator" in rendered
    assert path.parent != Path("/tmp")
    assert path.is_absolute()


@pytest.mark.skipif(os.name != "posix", reason="POSIX ownership and mode checks")
def test_checkpoint_directory_and_file_modes_are_private_and_insecure_objects_fail_closed(
    tmp_path: Path,
) -> None:
    private_path = tmp_path / "private-state" / "runtime.json"
    simulator_service.write_runtime_checkpoint(private_path, _checkpoint_payload_for_test())
    assert stat.S_IMODE(private_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(private_path.stat().st_mode) == 0o600

    insecure_directory = tmp_path / "insecure-state"
    insecure_directory.mkdir(mode=0o755)
    os.chmod(insecure_directory, 0o755)
    with pytest.raises(RuntimeError, match="permissions are not private"):
        simulator_service.write_runtime_checkpoint(
            insecure_directory / "runtime.json", _checkpoint_payload_for_test()
        )
