from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from yieldbridge_api.api.routes import simulations as routes
from yieldbridge_api.api.routes.simulations import router
from yieldbridge_api.provisioning import ProvisionedRun
from yieldbridge_api.simulation_service import (
    GroundTruthRevealRecord,
    SimulationMutationError,
    _replay_request_hash,
    replay_simulation_run,
    reveal_simulation_ground_truth,
)


NOW = datetime(2026, 8, 6, 12, 30, tzinfo=UTC)
RUN_ID = "run_01ABCDEF"
INCIDENT_ID = "inc_" + "1" * 32
ANALYSIS_ID = "ana_" + "2" * 32


class Result:
    def __init__(self, *, rows=(), scalar=None):
        self.rows = list(rows)
        self.scalar = scalar

    def first(self):
        return self.rows[0] if self.rows else None

    def one(self):
        if len(self.rows) != 1:
            raise AssertionError(f"expected one row, got {len(self.rows)}")
        return self.rows[0]

    def scalar_one_or_none(self):
        return self.scalar

    def scalar_one(self):
        if self.scalar is None:
            raise AssertionError("expected a scalar")
        return self.scalar


class Connection:
    def __init__(self, handler):
        self.handler = handler

    def execute(self, statement, params=None):
        return self.handler(str(statement), dict(params or {}))


class Context:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, *_):
        return False


class Engine:
    def __init__(self, handler):
        self.connection = Connection(handler)
        self.begin_calls = 0

    def begin(self):
        self.begin_calls += 1
        return Context(self.connection)

    def connect(self):
        return Context(self.connection)


def run_row(run_id: str = RUN_ID, *, source_run_id: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=run_id,
        run_token=run_id.removeprefix("run_"),
        factory_id="SIM-FAB-01",
        source_run_id=source_run_id,
        mode="blinded_fault",
        state="provisioning",
        desired_state=None,
        health="healthy",
        seed=2,
        speed_multiplier=12.5,
        devices_per_lot=2,
        lot_count=1,
        version=1,
        last_issued_command_version=0,
        last_applied_command_version=0,
        pending_command_id=None,
        simulator_version=None,
        created_at=NOW,
        started_at=None,
        completed_at=None,
        failure_code=None,
    )


def app_for(role: str, public_handler=None) -> FastAPI:
    app = FastAPI()
    app.state.auth_context_provider = lambda _request: {
        "user_id": f"usr_{role}",
        "role": role,
    }
    app.state.truth_engine = object()
    app.state.public_engine = Engine(
        public_handler or (lambda _sql, _params: Result(rows=[run_row()]))
    )
    app.include_router(router, prefix="/api/v1")
    return app


def test_replay_is_admin_only_and_returns_only_public_run(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    def replay(_engine, **kwargs):
        calls.append(kwargs)
        return ProvisionedRun(run_id=RUN_ID, run_token="01ABCDEF")

    monkeypatch.setattr(routes, "replay_simulation_run", replay)
    body = {"expected_version": 4, "speed_multiplier": None, "confirmation": True}
    for role in ("operator", "engineer", "auditor"):
        with TestClient(app_for(role)) as client:
            assert client.post(f"/api/v1/simulations/{RUN_ID}/replay", json=body).status_code == 403
    with TestClient(app_for("admin")) as client:
        response = client.post(
            f"/api/v1/simulations/{RUN_ID}/replay",
            json=body,
            headers={"Idempotency-Key": "replay-0001"},
        )
    assert response.status_code == 201
    payload = response.json()
    assert payload["source_run_id"] is None
    assert "exact_scenario" not in payload
    assert "true_hypothesis" not in payload
    assert calls[0]["actor_role"] == "admin"
    assert calls[0]["idempotency_key"] == "replay-0001"


def test_replay_request_is_closed_confirmed_and_printable_ascii(monkeypatch) -> None:
    monkeypatch.setattr(
        routes,
        "replay_simulation_run",
        lambda *_args, **_kwargs: ProvisionedRun(run_id=RUN_ID, run_token="01ABCDEF"),
    )
    with TestClient(app_for("admin")) as client:
        assert client.post(
            f"/api/v1/simulations/{RUN_ID}/replay",
            json={"expected_version": 1, "speed_multiplier": None, "confirmation": True},
        ).status_code == 422
        assert client.post(
            f"/api/v1/simulations/{RUN_ID}/replay",
            json={"expected_version": 1, "speed_multiplier": None, "confirmation": False},
            headers={"Idempotency-Key": "replay-0001"},
        ).status_code == 422
        assert client.post(
            f"/api/v1/simulations/{RUN_ID}/replay",
            json={
                "expected_version": 1,
                "speed_multiplier": None,
                "confirmation": True,
                "exact_scenario": "pkg_alignment_drift",
            },
            headers={"Idempotency-Key": "replay-0002"},
        ).status_code == 422
    with pytest.raises(HTTPException) as caught:
        routes._printable_idempotency_key("unsafe-\u2603")
    assert getattr(caught.value, "status_code", None) == 422
    assert caught.value.detail["code"] == "validation_error"


def test_reveal_role_matrix_confirmation_and_separate_truth_schema(monkeypatch) -> None:
    record = GroundTruthRevealRecord(
        run_id=RUN_ID,
        incident_id=INCIDENT_ID,
        analysis_id=ANALYSIS_ID,
        exact_scenario="pkg_alignment_drift",
        true_hypothesis="PKG_ALIGNMENT_DRIFT",
        affected_station_id="PKG-01",
        affected_site_id=None,
        fault_start_ordinal=40,
        fault_end_ordinal=200,
        prediction_matched=True,
        revealed_at=NOW,
        audit_id="aud_" + "3" * 32,
    )
    monkeypatch.setattr(routes, "reveal_simulation_ground_truth", lambda *_args, **_kwargs: record)
    body = {"incident_id": INCIDENT_ID, "analysis_id": ANALYSIS_ID, "confirmation": True}
    with TestClient(app_for("operator")) as client:
        assert client.post(
            f"/api/v1/simulations/{RUN_ID}/reveal-ground-truth", json=body
        ).status_code == 403
    for role in ("engineer", "admin", "auditor"):
        with TestClient(app_for(role)) as client:
            response = client.post(
                f"/api/v1/simulations/{RUN_ID}/reveal-ground-truth", json=body
            )
        assert response.status_code == 200
        assert response.json() == {
            "run_id": RUN_ID,
            "incident_id": INCIDENT_ID,
            "analysis_id": ANALYSIS_ID,
            "exact_scenario": "pkg_alignment_drift",
            "true_hypothesis": "PKG_ALIGNMENT_DRIFT",
            "affected_station_id": "PKG-01",
            "affected_site_id": None,
            "fault_start_ordinal": 40,
            "fault_end_ordinal": 200,
            "prediction_matched": True,
            "revealed_at": "2026-08-06T12:30:00.000Z",
            "audit_id": "aud_" + "3" * 32,
            "disclaimer": "Confirmed simulated ground truth only",
            "simulated": True,
        }
    with TestClient(app_for("admin")) as client:
        assert client.post(
            f"/api/v1/simulations/{RUN_ID}/reveal-ground-truth",
            json=body | {"confirmation": False},
        ).status_code == 422
        assert client.post(
            f"/api/v1/simulations/{RUN_ID}/reveal-ground-truth",
            json=body | {"exact_scenario": "pkg_alignment_drift"},
        ).status_code == 422


def test_mutation_errors_preserve_frozen_public_codes(monkeypatch) -> None:
    monkeypatch.setattr(
        routes,
        "replay_simulation_run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            SimulationMutationError(404, "source_not_found", "Replay source run not found")
        ),
    )
    with TestClient(app_for("admin")) as client:
        response = client.post(
            f"/api/v1/simulations/{RUN_ID}/replay",
            json={"expected_version": 1, "speed_multiplier": None, "confirmation": True},
            headers={"Idempotency-Key": "replay-0001"},
        )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "source_not_found"

    monkeypatch.setattr(
        routes,
        "reveal_simulation_ground_truth",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            SimulationMutationError(409, "analysis_required", "Analysis required")
        ),
    )
    with TestClient(app_for("auditor")) as client:
        response = client.post(
            f"/api/v1/simulations/{RUN_ID}/reveal-ground-truth",
            json={"incident_id": INCIDENT_ID, "analysis_id": ANALYSIS_ID, "confirmation": True},
        )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "analysis_required"


@pytest.mark.parametrize("source_state", ["completed", "reset"])
def test_replay_copies_private_values_but_issues_new_global_identities(
    monkeypatch, source_state: str,
) -> None:
    statements: list[tuple[str, dict[str, object]]] = []
    source = SimpleNamespace(
        id=RUN_ID,
        factory_id="SIM-FAB-01",
        seed=2,
        mode="blinded_fault",
        state=source_state,
        speed_multiplier=10.0,
        devices_per_lot=2,
        lot_count=1,
        version=7,
    )
    truth = SimpleNamespace(
        truth_version="truth-v1",
        exact_scenario="handler_site3_contact_degradation",
        true_hypothesis="HANDLER_CONTACT_DEGRADATION",
        formula_id="causal-model-v1",
        private_config_json={
            "run_id": RUN_ID,
            "seed": 2,
            "exact_scenario": "handler_site3_contact_degradation",
            "formula_id": "causal-model-v1",
            "speed_multiplier": 10.0,
            "fault": {"type": "handler_site3_contact_degradation", "site_id": 3},
        },
        blinding_secret_version="selector-v1",
        fault_start_ordinal=43,
        fault_end_ordinal=200,
        affected_station_id="TST-01",
        affected_site_id=3,
        expected_measurements_json=["socket_contact_resistance_mohm"],
        segmentation_parameters_json={"kind": "handler_site", "site_id": 3},
    )

    def handler(sql, params):
        statements.append((sql, params))
        if "simulation-replay:source" in sql:
            return Result(rows=[source])
        if "simulation-replay:active */" in sql:
            return Result(scalar=None)
        if "simulation-replay:truth" in sql:
            return Result(rows=[truth])
        if "simulation-replay:token-exists" in sql:
            return Result(scalar=None)
        return Result()

    audits: list[dict[str, object]] = []
    monkeypatch.setattr("yieldbridge_api.simulation_service.secrets.choice", lambda _choices: "A")
    monkeypatch.setattr(
        "yieldbridge_api.simulation_service.append_audit",
        lambda _connection, **kwargs: audits.append(kwargs) or "aud_test",
    )
    engine = Engine(handler)
    replay = replay_simulation_run(
        engine,  # type: ignore[arg-type]
        source_run_id=RUN_ID,
        expected_version=7,
        speed_multiplier=25.0,
        actor_user_id="usr_admin",
        actor_role="admin",
        request_id="req_replay",
    )
    assert engine.begin_calls == 1
    assert replay == ProvisionedRun(run_id="run_AAAAAAAA", run_token="AAAAAAAA")
    run_insert = next(params for sql, params in statements if "simulation-replay:insert-run" in sql)
    assert run_insert == {
        "id": "run_AAAAAAAA",
        "token": "AAAAAAAA",
        "factory": "SIM-FAB-01",
        "source": RUN_ID,
        "seed": 2,
        "mode": "blinded_fault",
        "speed": 25.0,
        "devices": 2,
        "lots": 1,
    }
    truth_insert = next(params for sql, params in statements if "simulation-replay:insert-truth" in sql)
    truth_sql = next(sql for sql, _params in statements if "simulation-replay:insert-truth" in sql)
    copied_config = json.loads(str(truth_insert["config"]))
    assert copied_config["run_id"] == "run_AAAAAAAA"
    assert copied_config["speed_multiplier"] == 25.0
    assert copied_config["exact_scenario"] == "handler_site3_contact_degradation"
    assert copied_config["fault"] == truth.private_config_json["fault"]
    assert truth_insert["scenario"] == truth.exact_scenario
    assert "revealed_at" not in truth_sql and "revealed_by" not in truth_sql
    lot_insert = next(params for sql, params in statements if "simulation-replay:insert-lot" in sql)
    device_insert = next(params for sql, params in statements if "simulation-replay:insert-devices" in sql)
    assert lot_insert["id"] == "LOT-AAAAAAAA-0001"
    assert device_insert["token"] == "AAAAAAAA"
    assert device_insert["run"] == "run_AAAAAAAA"
    assert audits == [{
        "actor_user_id": "usr_admin",
        "actor_role": "admin",
        "action": "simulation.replayed",
        "resource_type": "simulation_run",
        "resource_id": "run_AAAAAAAA",
        "request_id": "req_replay",
        "before_version": None,
        "after_version": 1,
        "details": {
            "source_run_id": RUN_ID,
            "speed_overridden": True,
            "simulated": True,
        },
    }]


@pytest.mark.parametrize(
    ("source", "active", "code"),
    [
        (None, None, "source_not_found"),
        (SimpleNamespace(state="completed", version=8), None, "stale_version"),
        (SimpleNamespace(state="running", version=7), None, "source_not_replayable"),
        (
            SimpleNamespace(
                id=RUN_ID, factory_id="SIM-FAB-01", seed=2, mode="blinded_fault",
                state="completed", speed_multiplier=10.0, devices_per_lot=2,
                lot_count=1, version=7,
            ),
            "run_ACTIVE01",
            "run_active",
        ),
    ],
)
def test_replay_rejects_missing_stale_nonterminal_and_active_conflicts(source, active, code) -> None:
    def handler(sql, _params):
        if "simulation-replay:source" in sql:
            return Result(rows=[] if source is None else [source])
        if "simulation-replay:active */" in sql:
            return Result(scalar=active)
        return Result()

    with pytest.raises(SimulationMutationError) as caught:
        replay_simulation_run(
            Engine(handler),  # type: ignore[arg-type]
            source_run_id=RUN_ID,
            expected_version=7,
            speed_multiplier=None,
            actor_user_id="usr_admin",
            actor_role="admin",
            request_id="req_replay",
        )
    assert caught.value.code == code


def test_replay_idempotency_returns_original_run_without_recopying_truth() -> None:
    request_hash = _replay_request_hash(7, None)

    def handler(sql, _params):
        if "simulation-replay:idempotency-read" in sql:
            return Result(rows=[SimpleNamespace(
                request_sha256=request_hash,
                response_json={"run_id": "run_REPLAY01", "run_token": "REPLAY01"},
                is_live=True,
            )])
        if "simulation-replay:source" in sql:
            raise AssertionError("an idempotent replay must not provision another run")
        return Result()

    replay = replay_simulation_run(
        Engine(handler),  # type: ignore[arg-type]
        source_run_id=RUN_ID,
        expected_version=7,
        speed_multiplier=None,
        actor_user_id="usr_admin",
        actor_role="admin",
        request_id="req_retry",
        idempotency_key="replay-0001",
    )
    assert replay == ProvisionedRun(run_id="run_REPLAY01", run_token="REPLAY01")
    with pytest.raises(SimulationMutationError) as caught:
        replay_simulation_run(
            Engine(handler),  # type: ignore[arg-type]
            source_run_id=RUN_ID,
            expected_version=8,
            speed_multiplier=None,
            actor_user_id="usr_admin",
            actor_role="admin",
            request_id="req_conflict",
            idempotency_key="replay-0001",
        )
    assert caught.value.code == "idempotency_conflict"


def test_reveal_requires_completed_run_and_current_verified_analysis() -> None:
    def running_handler(sql, _params):
        if "simulation-reveal:run" in sql:
            return Result(rows=[SimpleNamespace(id=RUN_ID, state="running")])
        raise AssertionError("analysis must not be queried before completion")

    with pytest.raises(SimulationMutationError) as caught:
        reveal_simulation_ground_truth(
            Engine(running_handler),  # type: ignore[arg-type]
            run_id=RUN_ID,
            incident_id=INCIDENT_ID,
            analysis_id=ANALYSIS_ID,
            actor_user_id="usr_engineer",
            actor_role="engineer",
            request_id="req_reveal",
        )
    assert caught.value.code == "analysis_required"

    def stale_analysis_handler(sql, _params):
        if "simulation-reveal:run" in sql:
            return Result(rows=[SimpleNamespace(id=RUN_ID, state="completed")])
        if "simulation-reveal:analysis" in sql:
            return Result(rows=[SimpleNamespace(
                incident_id=INCIDENT_ID,
                run_id=RUN_ID,
                version=3,
                latest_analysis_id="ana_other",
                analysis_id=ANALYSIS_ID,
                incident_version=2,
                leading_hypothesis="PKG_ALIGNMENT_DRIFT",
                verification_status="passed",
            )])
        raise AssertionError("truth must remain unread for a stale analysis")

    with pytest.raises(SimulationMutationError) as caught:
        reveal_simulation_ground_truth(
            Engine(stale_analysis_handler),  # type: ignore[arg-type]
            run_id=RUN_ID,
            incident_id=INCIDENT_ID,
            analysis_id=ANALYSIS_ID,
            actor_user_id="usr_auditor",
            actor_role="auditor",
            request_id="req_reveal",
        )
    assert caught.value.code == "analysis_required"


def test_reveal_is_atomic_compares_prediction_and_audits_only_safe_identifiers(monkeypatch) -> None:
    statements: list[tuple[str, dict[str, object]]] = []
    prediction = SimpleNamespace(
        incident_id=INCIDENT_ID,
        run_id=RUN_ID,
        version=3,
        latest_analysis_id=ANALYSIS_ID,
        analysis_id=ANALYSIS_ID,
        incident_version=3,
        leading_hypothesis="HANDLER_THERMAL_INSTABILITY",
        verification_status="passed",
    )
    truth = SimpleNamespace(
        exact_scenario="handler_thermal_instability",
        true_hypothesis="HANDLER_THERMAL_INSTABILITY",
        affected_station_id="TST-01",
        affected_site_id=None,
        fault_start_ordinal=40,
        fault_end_ordinal=200,
        revealed_at=None,
    )

    def handler(sql, params):
        statements.append((sql, params))
        if "simulation-reveal:run" in sql:
            return Result(rows=[SimpleNamespace(id=RUN_ID, state="completed")])
        if "simulation-reveal:analysis" in sql:
            return Result(rows=[prediction])
        if "simulation-reveal:truth" in sql:
            return Result(rows=[truth])
        if "simulation-reveal:update" in sql:
            return Result(scalar=NOW)
        return Result()

    audits: list[dict[str, object]] = []
    monkeypatch.setattr(
        "yieldbridge_api.simulation_service.append_audit",
        lambda _connection, **kwargs: audits.append(kwargs) or "aud_" + "4" * 32,
    )
    engine = Engine(handler)
    reveal = reveal_simulation_ground_truth(
        engine,  # type: ignore[arg-type]
        run_id=RUN_ID,
        incident_id=INCIDENT_ID,
        analysis_id=ANALYSIS_ID,
        actor_user_id="usr_auditor",
        actor_role="auditor",
        request_id="req_reveal",
    )
    assert engine.begin_calls == 1
    assert reveal.prediction_matched is True
    assert reveal.exact_scenario == "handler_thermal_instability"
    assert reveal.revealed_at == NOW
    assert any("simulation-reveal:update" in sql for sql, _ in statements)
    assert audits[0]["details"] == {
        "incident_id": INCIDENT_ID,
        "analysis_id": ANALYSIS_ID,
        "simulated": True,
    }
    assert not any(
        forbidden in json.dumps(audits[0]["details"])
        for forbidden in ("exact_scenario", "true_hypothesis", "fault_start_ordinal", "formula_id")
    )


def test_already_revealed_conflicts_without_overwrite_or_second_audit(monkeypatch) -> None:
    def handler(sql, _params):
        if "simulation-reveal:run" in sql:
            return Result(rows=[SimpleNamespace(id=RUN_ID, state="completed")])
        if "simulation-reveal:analysis" in sql:
            return Result(rows=[SimpleNamespace(
                incident_id=INCIDENT_ID,
                run_id=RUN_ID,
                version=3,
                latest_analysis_id=ANALYSIS_ID,
                analysis_id=ANALYSIS_ID,
                incident_version=3,
                leading_hypothesis="PKG_ALIGNMENT_DRIFT",
                verification_status="passed",
            )])
        if "simulation-reveal:truth" in sql:
            return Result(rows=[SimpleNamespace(revealed_at=NOW)])
        if "simulation-reveal:update" in sql:
            raise AssertionError("already revealed truth must not be overwritten")
        return Result()

    monkeypatch.setattr(
        "yieldbridge_api.simulation_service.append_audit",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not audit twice")),
    )
    with pytest.raises(SimulationMutationError) as caught:
        reveal_simulation_ground_truth(
            Engine(handler),  # type: ignore[arg-type]
            run_id=RUN_ID,
            incident_id=INCIDENT_ID,
            analysis_id=ANALYSIS_ID,
            actor_user_id="usr_admin",
            actor_role="admin",
            request_id="req_repeat",
        )
    assert caught.value.code == "already_revealed"
