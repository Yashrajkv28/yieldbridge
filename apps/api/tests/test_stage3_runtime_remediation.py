from __future__ import annotations

from datetime import UTC, datetime, timedelta
import inspect
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from yieldbridge_api.commands import CommandError, ack_deadline_is_open, acknowledge_command
from yieldbridge_api.config import AppSettings
from yieldbridge_api.ingestion import EventIngestor, EventRejected, run_accepts_event, sequence_gap_warning_values
from yieldbridge_api.internal.routes.commands import CommandAck, router as command_router
from yieldbridge_api.internal.routes.simulator import HolderRecovery, LeaseAck
from yieldbridge_api.leases import LeaseError, acknowledge_lease, recover_holder_config
from yieldbridge_api.main import create_app
from yieldbridge_api.provisioning import creation_audit_details
from yieldbridge_api.simulation_service import run_watchdog
from yieldbridge_contracts import EventEnvelope, sign_event


def _transition(station: str = "TST-01", step: int = 3, transition: str = "enter", site: int = 3) -> EventEnvelope:
    return EventEnvelope.model_validate({
        "event_id": f"evt_site_{station}_{step}_{transition}", "event_type": "device.transition",
        "schema_version": "1.0", "timestamp": "2026-08-05T10:30:01.000Z",
        "factory_id": "SIM-FAB-01", "station_id": station,
        "simulation_run_id": "run_01K1ABCD", "lot_id": "LOT-01K1ABCD-0001",
        "device_id": "DEV-01K1ABCD-0001-0001", "sequence_number": 4,
        "payload": {"transition": transition, "route_step": step,
                    "outcome": None if transition == "enter" else "completed",
                    "site_id": site, "cycle_index": 1},
        "simulated": True, "key_id": "fixture-v1", "signature": "fixture-signature",
    })


def _lifecycle(state: str) -> EventEnvelope:
    return EventEnvelope.model_validate({
        "event_id": f"evt_lifecycle_{state}", "event_type": "simulation.lifecycle",
        "schema_version": "1.0", "timestamp": "2026-08-05T10:30:01.000Z",
        "factory_id": "SIM-FAB-01", "station_id": None,
        "simulation_run_id": "run_01K1ABCD", "lot_id": None, "device_id": None,
        "sequence_number": 1,
        "payload": {"state": state, "mode": "normal", "seed": 1,
                    "speed_multiplier": 1, "simulator_version": "1.0.0"},
        "simulated": True, "key_id": "fixture-v1", "signature": "fixture-signature",
    })


class Scalar:
    def __init__(self, value: object) -> None:
        self.value = value

    def scalar_one_or_none(self) -> object:
        return self.value


class AssignedSiteConnection:
    def __init__(self, assigned: int | None) -> None:
        self.assigned = assigned

    def execute(self, statement: object, params: object = None) -> Scalar:
        return Scalar(self.assigned)


def test_ack_deadline_requires_both_current_and_absolute_windows() -> None:
    first = datetime(2026, 8, 5, 10, 30, tzinfo=UTC)
    assert ack_deadline_is_open(first + timedelta(seconds=5), first + timedelta(seconds=5), first)
    assert not ack_deadline_is_open(first + timedelta(seconds=5, microseconds=1), first + timedelta(seconds=5), first)
    assert not ack_deadline_is_open(first + timedelta(seconds=30, microseconds=1),
                                    first + timedelta(seconds=35), first)
    assert not ack_deadline_is_open(first, None, first)


def test_runtime_timing_settings_are_frozen_and_related() -> None:
    settings = AppSettings()
    assert (settings.command_ack_timeout_seconds, settings.command_max_attempts,
            settings.command_max_age_seconds) == (5, 3, 30)
    assert (settings.simulator_degraded_after_seconds, settings.simulator_failed_after_seconds) == (10, 30)
    with pytest.raises(ValidationError):
        AppSettings(command_ack_timeout_seconds=6)
    with pytest.raises(ValidationError):
        AppSettings(simulator_degraded_after_seconds=30)


def test_runtime_timing_settings_accept_exact_environment_strings(monkeypatch) -> None:
    monkeypatch.setenv("COMMAND_ACK_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("COMMAND_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("COMMAND_MAX_AGE_SECONDS", "30")
    monkeypatch.setenv("SIMULATOR_DEGRADED_AFTER_SECONDS", "10")
    monkeypatch.setenv("SIMULATOR_FAILED_AFTER_SECONDS", "30")
    settings = AppSettings(_env_file=None)
    assert (
        settings.command_ack_timeout_seconds,
        settings.command_max_attempts,
        settings.command_max_age_seconds,
        settings.simulator_degraded_after_seconds,
        settings.simulator_failed_after_seconds,
    ) == (5, 3, 30, 10, 30)


def test_sequence_gap_warning_binds_the_accepted_event_id() -> None:
    event = _transition()
    values = sequence_gap_warning_values(event, 1)
    assert values["event"] == event.event_id
    assert '"previous": 1' in str(values["details"])


class _IngestConnection:
    def __init__(self) -> None:
        self.warning_params: dict[str, object] | None = None
        self.accepted_event_id: str | None = None

    def execute(self, statement: object, params: object = None) -> _Result:
        sql = " ".join(str(statement).split())
        values = params or {}
        if sql.startswith("SELECT canonical_sha256"):
            return _Result(None)
        if sql.startswith("SELECT run_token,state"):
            return _Result(SimpleNamespace(run_token="01K1ABCD", state="running"))
        if sql.startswith("SELECT l.run_id AS lot_run"):
            return _Result(SimpleNamespace(
                lot_run="run_01K1ABCD", device_run="run_01K1ABCD",
                lot_id="LOT-01K1ABCD-0001", status="in_process",
            ))
        if sql.startswith("SELECT high_water_sequence"):
            return _Result(1)
        if sql.startswith("INSERT INTO accepted_events"):
            self.accepted_event_id = values["event_id"]
            return _Result(None)
        if sql.startswith("INSERT INTO data_quality_warnings"):
            self.warning_params = dict(values)
            return _Result(None)
        if sql.startswith("UPDATE stream_offsets") or sql.startswith("INSERT INTO telemetry"):
            return _Result(None)
        raise AssertionError(sql)


def test_sequence_gap_event_is_accepted_with_warning_bound_to_same_event() -> None:
    payload = {
        "event_id": "evt_gap_fixture", "event_type": "telemetry.measurement", "schema_version": "1.0",
        "timestamp": "2026-08-05T10:30:01.000Z", "factory_id": "SIM-FAB-01",
        "station_id": "PKG-01", "simulation_run_id": "run_01K1ABCD",
        "lot_id": "LOT-01K1ABCD-0001", "device_id": "DEV-01K1ABCD-0001-0001", "sequence_number": 3,
        "payload": {"sample_kind": "heartbeat", "measurements": {"alignment_error_um": 1.0},
                    "station_state": "running", "site_id": None, "config_version": "fixture-v1"},
        "simulated": True, "key_id": "fixture-v1", "signature": "placeholder",
    }
    payload["signature"] = sign_event(payload, "fixture-secret")
    connection = _IngestConnection()
    result = EventIngestor(_Engine(connection), "fixture-v1", "fixture-secret").ingest(  # type: ignore[arg-type]
        "yieldbridge/v1/SIM-FAB-01/PKG-01/telemetry",
        json.dumps(payload, separators=(",", ":")).encode(),
    )
    assert result.outcome == "accepted"
    assert connection.accepted_event_id == "evt_gap_fixture"
    assert connection.warning_params is not None
    assert connection.warning_params["event"] == connection.accepted_event_id


def test_site_is_assigned_only_on_tst01_enter_and_then_immutable() -> None:
    ingestor = EventIngestor(None, "fixture-v1", "fixture-secret")  # type: ignore[arg-type]
    ingestor._validate_site(AssignedSiteConnection(None), _transition(site=3))  # type: ignore[arg-type]
    ingestor._validate_site(AssignedSiteConnection(3), _transition("TST-02", 4, "enter", 3))  # type: ignore[arg-type]
    with pytest.raises(EventRejected, match="invalid_state_transition"):
        ingestor._validate_site(AssignedSiteConnection(None), _transition("TST-02", 4, "enter", 3))  # type: ignore[arg-type]
    with pytest.raises(EventRejected, match="invalid_state_transition"):
        ingestor._validate_site(AssignedSiteConnection(2), _transition(site=3))  # type: ignore[arg-type]


def test_lifecycle_must_equal_applied_state() -> None:
    assert run_accepts_event("paused", _lifecycle("paused"))
    assert not run_accepts_event("running", _lifecycle("paused"))
    assert not run_accepts_event("paused", _lifecycle("reset"))
    assert not run_accepts_event("failed", _lifecycle("failed"))


def test_internal_authentication_precedes_strict_body_validation_and_uses_problem() -> None:
    settings = AppSettings(simulator_service_token="local-service-token")
    app = create_app(settings=settings)
    app.include_router(command_router)
    with TestClient(app) as client:
        unauthorized_lease = client.post("/internal/v1/simulator/claims/next", content=b'{"bad":')
        unauthorized_command = client.post(
            "/internal/v1/simulator/runs/run_01K1ABCD/commands/next", content=b'{"bad":')
        unauthorized_recovery = client.post(
            "/internal/v1/simulator/runs/run_01K1ABCD/recover-config", content=b'{"bad":')
        authorized_bad = client.post(
            "/internal/v1/simulator/claims/next", content=b'{"bad":',
            headers={"Authorization": "Bearer local-service-token"},
        )
    for response in (unauthorized_lease, unauthorized_command, unauthorized_recovery):
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_credentials"
    assert authorized_bad.status_code == 422
    assert authorized_bad.json()["error"]["code"] == "validation_error"
    assert "bad" not in authorized_bad.text


def test_private_wire_rejects_boolean_generations() -> None:
    with pytest.raises(ValidationError):
        LeaseAck.model_validate({"simulator_instance_id": "simulator-fixture", "lease_generation": True})
    with pytest.raises(ValidationError):
        HolderRecovery.model_validate({
            "simulator_instance_id": "simulator-fixture", "lease_id": "lease-fixture",
            "lease_generation": True,
        })
    with pytest.raises(ValidationError):
        CommandAck.model_validate({
            "simulator_instance_id": "simulator-fixture", "lease_id": "lease-fixture",
            "lease_generation": True, "command_id": "cmd_fixture", "outcome": "applied",
            "observed_state": "paused", "safe_failure_code": None,
        })


def test_evaluation_override_audit_is_boolean_and_contains_no_truth() -> None:
    details = creation_audit_details("blinded_fault", True)
    assert details == {"mode": "blinded_fault", "evaluation_override_used": True, "simulated": True}
    assert not ({"scenario", "true_cause", "formula_id"} & set(details))


def test_runtime_mutators_preserve_run_command_job_lock_order() -> None:
    ack_source = inspect.getsource(acknowledge_command)
    assert ack_source.index("FROM simulation_runs") < ack_source.index("FROM simulation_commands") \
        < ack_source.index("FROM jobs")

    watchdog_source = inspect.getsource(run_watchdog)
    timeout_path = watchdog_source[
        watchdog_source.index("for candidate in timed_out_candidates"):
        watchdog_source.index("stale_holder_candidates")
    ]
    assert timeout_path.index("FROM simulation_runs") < timeout_path.index("FROM simulation_commands") \
        < timeout_path.index("FROM jobs")

    completion_source = inspect.getsource(EventIngestor._insert_domain_facts)
    assert completion_source.index("FROM simulation_runs") < completion_source.index("FROM simulation_commands") \
        < completion_source.index("FROM jobs")
    assert "runtime_completed_before_command" in completion_source
    assert "append_audit(" in completion_source and "append_outbox(" in completion_source

    lease_ack_source = inspect.getsource(acknowledge_lease)
    run_lock = lease_ack_source.index("FROM simulation_runs WHERE id=:run_id FOR UPDATE")
    lease_lock = lease_ack_source.index("FROM private.simulator_leases WHERE run_id=:run_id")
    assert run_lock < lease_lock


class _Result:
    def __init__(self, value: object) -> None:
        self.value = value

    def first(self) -> object:
        return self.value

    def one(self) -> object:
        return self.value

    def scalar_one(self) -> object:
        return self.value

    def scalar_one_or_none(self) -> object:
        return self.value


class _AckConnection:
    def __init__(self, run: object, command: object, job: object, now: datetime) -> None:
        self.run, self.command, self.job, self.now = run, command, job, now
        self.statements: list[str] = []

    def execute(self, statement: object, params: object = None) -> _Result:
        sql = " ".join(str(statement).split())
        self.statements.append(sql)
        if sql.startswith("SELECT * FROM simulation_runs"):
            return _Result(self.run)
        if sql.startswith("SELECT * FROM simulation_commands"):
            return _Result(self.command)
        if sql.startswith("SELECT * FROM jobs"):
            return _Result(self.job)
        if sql.startswith("SELECT clock_timestamp()"):
            return _Result(self.now)
        raise AssertionError(f"unexpected SQL after deadline guard: {sql}")


class _Begin:
    def __init__(self, connection: _AckConnection) -> None:
        self.connection = connection

    def __enter__(self) -> _AckConnection:
        return self.connection

    def __exit__(self, *args: object) -> None:
        return None


class _Engine:
    def __init__(self, connection: _AckConnection) -> None:
        self.connection = connection

    def begin(self) -> _Begin:
        return _Begin(self.connection)


def _ack_rows(status: str, now: datetime) -> tuple[object, object, object]:
    run = SimpleNamespace(id="run_01K1ABCD", state="running", version=3,
                          last_applied_command_version=0)
    command = SimpleNamespace(
        id="cmd_fixture", run_id=run.id, command_version=1, command_type="pause",
        status=status, job_id="job_fixture", first_delivered_at=now - timedelta(seconds=6),
        ack_deadline=now - timedelta(seconds=1), acknowledged_at=now - timedelta(seconds=2),
        ack_instance_id="simulator-fixture", ack_lease_id="lease-fixture", ack_lease_generation=1,
        ack_outcome="applied", observed_state="paused", safe_failure_code=None,
        ack_public_run_version=4,
    )
    return run, command, SimpleNamespace(id="job_fixture")


def test_unacknowledged_late_ack_is_rejected_after_run_command_job_locks() -> None:
    now = datetime(2026, 8, 5, 10, 31, tzinfo=UTC)
    run, command, job = _ack_rows("delivered", now)
    connection = _AckConnection(run, command, job, now)
    with pytest.raises(CommandError, match="deadline") as caught:
        acknowledge_command(
            _Engine(connection), run_id=run.id, command_version=1,
            simulator_instance_id="simulator-fixture", lease_id="lease-fixture", lease_generation=1,
            command_id=command.id, outcome="applied", observed_state="paused", safe_failure_code=None,
        )  # type: ignore[arg-type]
    assert caught.value.code == "ack_deadline_expired"
    assert connection.statements[:3] == [
        "SELECT * FROM simulation_runs WHERE id=:run FOR UPDATE",
        "SELECT * FROM simulation_commands WHERE run_id=:run AND command_version=:version FOR UPDATE",
        "SELECT * FROM jobs WHERE id=:id FOR UPDATE",
    ]


def test_exact_committed_ack_replays_even_after_deadline() -> None:
    now = datetime(2026, 8, 5, 10, 31, tzinfo=UTC)
    run, command, job = _ack_rows("applied", now)
    connection = _AckConnection(run, command, job, now)
    result = acknowledge_command(
        _Engine(connection), run_id=run.id, command_version=1,
        simulator_instance_id="simulator-fixture", lease_id="lease-fixture", lease_generation=1,
        command_id=command.id, outcome="applied", observed_state="paused", safe_failure_code=None,
    )  # type: ignore[arg-type]
    assert result["status"] == "applied"
    assert not any("clock_timestamp" in statement for statement in connection.statements)


class _RecoveryConnection:
    def __init__(self, instance: str = "simulator-fixture", acknowledged: bool = True,
                 revoked: bool = False, state: str = "running") -> None:
        self.statements: list[str] = []
        self.run = SimpleNamespace(id="run_01K1ABCD", state=state)
        self.lease = SimpleNamespace(
            lease_id="lease-fixture", lease_generation=1, simulator_instance_id=instance,
            request_id="request-fixture", lease_expires_at=datetime(2026, 8, 5, 10, 30, tzinfo=UTC),
            acknowledged_at=datetime(2026, 8, 5, 10, 29, tzinfo=UTC) if acknowledged else None,
            revoked_at=datetime(2026, 8, 5, 10, 31, tzinfo=UTC) if revoked else None,
            private_config_json={
                "run_id": "run_01K1ABCD", "seed": 1, "exact_scenario": "normal",
                "formula_id": "causal-model-v1", "station_baselines_version": "station-baselines-v1",
                "devices_per_lot": 1, "lot_count": 1, "speed_multiplier": 1,
                "fault": {"type": "normal"},
            },
        )

    def execute(self, statement: object, params: object = None) -> _Result:
        sql = " ".join(str(statement).split())
        self.statements.append(sql)
        if sql.startswith("SELECT id,state FROM simulation_runs"):
            return _Result(self.run)
        if sql.startswith("SELECT l.lease_id"):
            return _Result(self.lease)
        if sql.startswith("UPDATE private.simulator_leases"):
            return _Result(None)
        raise AssertionError(sql)


def test_holder_recovery_returns_config_only_to_acknowledged_current_holder() -> None:
    connection = _RecoveryConnection()
    recovered = recover_holder_config(
        _Engine(connection), "run_01K1ABCD", "simulator-fixture", "lease-fixture", 1
    )  # type: ignore[arg-type]
    assert recovered["request_id"] == "request-fixture"
    assert recovered["config"]["run_id"] == "run_01K1ABCD"
    assert connection.statements[0].startswith("SELECT id,state FROM simulation_runs")
    assert connection.statements[-1].startswith("UPDATE private.simulator_leases")

    wrong = _RecoveryConnection(instance="another-simulator")
    with pytest.raises(LeaseError) as denied:
        recover_holder_config(
            _Engine(wrong), "run_01K1ABCD", "simulator-fixture", "lease-fixture", 1
        )  # type: ignore[arg-type]
    assert (denied.value.status_code, denied.value.code) == (403, "lease_owner_mismatch")
