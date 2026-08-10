from __future__ import annotations

from datetime import UTC, datetime
import re

from fastapi.testclient import TestClient

from yieldbridge_api.api.routes import reasoning as route
from yieldbridge_api.auth import AuthorizationContext
from yieldbridge_api.config import AppSettings
from yieldbridge_api.main import create_app
from yieldbridge_api.reasoning import ReasoningService, ReasoningSettings
from yieldbridge_api.reasoning_runtime import (
    AnalysisEnqueueResult,
    IncidentVersionConflictError,
)
from test_stage4_reasoning_contracts import incident_brief


class StubProbe:
    def check(self) -> dict[str, bool]:
        return {"postgres": True, "mqtt": True}


class DummyEngine:
    def dispose(self) -> None:
        pass


def _client(role: str = "engineer"):
    app = create_app(AppSettings(_env_file=None), StubProbe())
    app.state.public_engine = DummyEngine()
    app.state.auth_context_provider = lambda _request: AuthorizationContext(
        user_id="usr_00000000000000000000000000000000", role=role
    )
    return TestClient(app)


def _job() -> dict[str, object]:
    return {
        "job_id": "job_" + "1" * 32,
        "job_type": "incident_analysis",
        "resource_id": "inc_01",
        "status": "queued",
        "command_version": None,
        "created_at": datetime(2026, 8, 6, tzinfo=UTC),
        "completed_at": None,
        "result_resource_id": None,
        "safe_failure_code": None,
    }


def test_analyze_queues_durable_job_and_reuses_inflight_job(monkeypatch) -> None:
    result = AnalysisEnqueueResult(
        "inc_01", 3, "a" * 64, "job_" + "1" * 32, "queued", None
    )
    monkeypatch.setattr(route, "enqueue_analysis_job", lambda *args, **kwargs: result)
    monkeypatch.setattr(route, "get_job", lambda *args, **kwargs: _job())

    with _client() as client:
        response = client.post("/api/v1/incidents/inc_01/analyze", json={"expected_version": 3})

    assert response.status_code == 202
    assert response.json()["job_id"] == "job_" + "1" * 32
    assert response.json()["status"] == "queued"


def test_analyze_returns_verified_cache_hit_as_200(monkeypatch) -> None:
    analysis = ReasoningService(ReasoningSettings()).analyze(incident_brief()).analysis
    result = AnalysisEnqueueResult("inc_01", 3, "a" * 64, None, None, analysis)
    monkeypatch.setattr(route, "enqueue_analysis_job", lambda *args, **kwargs: result)

    with _client() as client:
        response = client.post("/api/v1/incidents/inc_01/analyze", json={"expected_version": 3})

    assert response.status_code == 200
    assert response.json()["verification_status"] == "passed"
    assert response.json()["analysis_mode"] == "deterministic"
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z",
        response.json()["created_at"],
    )


def test_analyze_is_closed_role_checked_and_maps_stale_version(monkeypatch) -> None:
    with _client("operator") as client:
        denied = client.post(
            "/api/v1/incidents/inc_01/analyze",
            json={"expected_version": 3, "unexpected": True},
        )
    assert denied.status_code == 403

    def stale(*args, **kwargs):
        raise IncidentVersionConflictError("inc_01", 3, 4)

    monkeypatch.setattr(route, "enqueue_analysis_job", stale)
    with _client() as client:
        response = client.post("/api/v1/incidents/inc_01/analyze", json={"expected_version": 3})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "stale_version"


def test_terminal_job_without_cache_reports_local_failure_not_provider_limit(monkeypatch) -> None:
    result = AnalysisEnqueueResult(
        "inc_01", 3, "a" * 64, "job_" + "1" * 32, "failed", None
    )
    monkeypatch.setattr(route, "enqueue_analysis_job", lambda *args, **kwargs: result)
    with _client() as client:
        response = client.post("/api/v1/incidents/inc_01/analyze", json={"expected_version": 3})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "analysis_failed"


def test_consumed_provider_cycle_reports_call_limit(monkeypatch) -> None:
    result = AnalysisEnqueueResult(
        "inc_01", 3, "a" * 64, "job_" + "1" * 32, "failed", None, True
    )
    monkeypatch.setattr(route, "enqueue_analysis_job", lambda *args, **kwargs: result)
    with _client() as client:
        response = client.post("/api/v1/incidents/inc_01/analyze", json={"expected_version": 3})
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "call_limit"
