import hmac

from fastapi.testclient import TestClient
from pydantic import SecretStr

from yieldbridge_api.config import AppSettings
from yieldbridge_api.main import create_app


class StubProbe:
    def check(self) -> dict[str, bool]:
        return {"postgres": True, "mqtt": True}


def _client() -> TestClient:
    settings = AppSettings(
        _env_file=None,
        simulator_service_token=SecretStr("local-service-token"),
    )
    return TestClient(create_app(settings, StubProbe()))


def test_service_auth_denies_missing_wrong_and_browser_tokens() -> None:
    with _client() as client:
        missing = client.post("/internal/v1/simulator/claims/next")
        wrong = client.post(
            "/internal/v1/simulator/claims/next",
            headers={"Authorization": "Bearer wrong-token"},
        )
        browser = client.post(
            "/internal/v1/simulator/claims/next",
            headers={"Authorization": "Bearer browser.jwt.value"},
        )

    for response in (missing, wrong, browser):
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_credentials"


def test_service_auth_uses_constant_time_digest_comparison(monkeypatch) -> None:
    calls: list[tuple[bytes, bytes]] = []
    original_compare = hmac.compare_digest

    def recording_compare(left: bytes, right: bytes) -> bool:
        calls.append((left, right))
        return original_compare(left, right)

    monkeypatch.setattr("yieldbridge_api.security.hmac.compare_digest", recording_compare)
    with _client() as client:
        response = client.post("/internal/v1/simulator/claims/next")

    assert response.status_code == 401
    assert len(calls) == 1
    assert len(calls[0][0]) == len(calls[0][1]) == 32


def test_valid_service_auth_then_validates_the_closed_body() -> None:
    with _client() as client:
        response = client.post(
            "/internal/v1/simulator/claims/next",
            headers={"Authorization": "Bearer local-service-token"},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_internal_route_is_absent_from_public_openapi() -> None:
    with _client() as client:
        schema = client.get("/openapi.json").json()

    assert "/internal/v1/simulator/claims/next" not in schema["paths"]
