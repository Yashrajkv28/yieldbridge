from __future__ import annotations

from fastapi.testclient import TestClient

from yieldbridge_api.auth import AuthorizationContext
from yieldbridge_api.config import AppSettings
from yieldbridge_api.main import create_app


class StubProbe:
    def check(self) -> dict[str, bool]:
        return {"postgres": True, "mqtt": True}


def client() -> TestClient:
    application = create_app(AppSettings(_env_file=None), StubProbe())
    application.state.auth_context_provider = lambda _request: AuthorizationContext(
        user_id="usr_00000000000000000000000000000000",
        role="admin",
    )
    return TestClient(application)


def assert_problem(response: object, status: int, code: str) -> None:
    assert response.status_code == status
    payload = response.json()
    assert set(payload) == {"error"}
    assert set(payload["error"]) == {"code", "message", "request_id", "details"}
    assert payload["error"]["code"] == code
    assert payload["error"]["request_id"] == response.headers["X-Request-ID"]
    assert isinstance(payload["error"]["details"], list)
    assert all(set(item) == {"field", "reason"} for item in payload["error"]["details"])


def test_public_404_uses_closed_problem_and_safe_generated_request_id() -> None:
    with client() as test_client:
        response = test_client.get("/api/v1/not-a-route", headers={"X-Request-ID": "unsafe value"})
    assert_problem(response, 404, "not_found")
    assert response.headers["X-Request-ID"].startswith("req_")


def test_public_validation_problem_preserves_safe_request_id() -> None:
    request_id = "request_fixture_123"
    with client() as test_client:
        response = test_client.get("/api/v1/lots?limit=0", headers={"X-Request-ID": request_id})
    assert_problem(response, 422, "validation_error")
    assert response.headers["X-Request-ID"] == request_id
    assert response.json()["error"]["details"] == [
        {
            "field": "query.limit",
            "reason": "Input should be greater than or equal to 1",
        }
    ]


def test_internal_auth_error_uses_the_same_safe_problem_shape() -> None:
    with client() as test_client:
        response = test_client.post("/internal/v1/simulator/claims/next")
    assert_problem(response, 401, "invalid_credentials")
