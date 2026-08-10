from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from yieldbridge_api.api.routes.incident_actions import router as incident_actions_router
from yieldbridge_api.api.routes.operations import router as operations_router


NOW = datetime(2026, 8, 6, 10, 0, tzinfo=UTC)


class Result:
    def __init__(self, *, rows=(), scalar=None):
        self._rows = list(rows)
        self._scalar = scalar

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._scalar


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

    def connect(self):
        return Context(self.connection)

    def begin(self):
        self.begin_calls += 1
        return Context(self.connection)


def application(role: str, handler) -> tuple[FastAPI, Engine]:
    app = FastAPI()
    engine = Engine(handler)
    app.state.public_engine = engine
    app.state.auth_context_provider = lambda _request: {"user_id": f"usr_{role}", "role": role}
    app.include_router(operations_router, prefix="/api/v1")
    app.include_router(incident_actions_router, prefix="/api/v1")
    return app, engine


def test_all_authenticated_roles_can_read_factory_page() -> None:
    row = SimpleNamespace(
        id="SIM-FAB-01", name="YieldBridge Fictional Factory",
        current_run_id="run_01ABCDEF", station_count=4,
    )
    for role in ("operator", "engineer", "admin", "auditor"):
        app, _ = application(
            role,
            lambda sql, _params: Result(rows=[row]) if "stage5:list-factories" in sql else None,
        )
        with TestClient(app) as client:
            response = client.get("/api/v1/factories")
        assert response.status_code == 200
        assert response.json() == {
            "items": [{
                "factory_id": "SIM-FAB-01", "name": "YieldBridge Fictional Factory",
                "current_run_id": "run_01ABCDEF", "station_count": 4, "simulated": True,
            }],
            "next_cursor": None,
        }


def test_unknown_station_detail_uses_normative_not_found_response() -> None:
    app, _ = application("operator", lambda _sql, _params: Result(rows=[]))
    with TestClient(app) as client:
        response = client.get("/api/v1/stations/UNKNOWN")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"


def test_audit_and_quarantine_are_admin_auditor_only() -> None:
    forbidden_handler = lambda *_: (_ for _ in ()).throw(AssertionError("must not query"))
    for role in ("operator", "engineer"):
        app, _ = application(role, forbidden_handler)
        with TestClient(app) as client:
            assert client.get("/api/v1/audit").status_code == 403
            assert client.get("/api/v1/quarantine").status_code == 403

    audit_row = SimpleNamespace(
        id="aud_" + "a" * 32, actor_user_id=None, actor_role="service",
        action="simulation.lease_failed", resource_type="simulation_run",
        resource_id="run_01ABCDEF", request_id="req_service", before_version=1,
        after_version=2, occurred_at=NOW, details_json={"simulated": True},
        entry_hash="b" * 64,
    )
    for role in ("admin", "auditor"):
        app, _ = application(
            role,
            lambda sql, _params: Result(rows=[audit_row]) if "stage5:list-audit" in sql else Result(rows=[]),
        )
        with TestClient(app) as client:
            response = client.get("/api/v1/audit")
        assert response.status_code == 200
        assert response.json()["items"][0]["actor_role"] == "service"


def test_operator_non_acknowledgement_is_denied_before_transaction() -> None:
    app, engine = application(
        "operator", lambda *_: (_ for _ in ()).throw(AssertionError("must not query")),
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/incidents/inc_demo/transitions",
            json={"expected_version": 4, "target_status": "monitoring", "note": None},
        )
    assert response.status_code == 403
    assert engine.begin_calls == 0


def test_incident_action_requests_are_closed() -> None:
    app, _ = application("admin", lambda *_: Result())
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/incidents/inc_demo/notes",
            json={"expected_version": 4, "note": "safe", "private_truth": "forbidden"},
        )
    assert response.status_code == 422
