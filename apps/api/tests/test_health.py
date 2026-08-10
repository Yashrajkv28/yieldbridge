from fastapi.testclient import TestClient

from yieldbridge_api.config import AppSettings
from yieldbridge_api.main import create_app


class StubProbe:
    def __init__(self, postgres: bool, mqtt: bool) -> None:
        self.components = {"postgres": postgres, "mqtt": mqtt}

    def check(self) -> dict[str, bool]:
        return self.components


def test_liveness_is_process_only() -> None:
    app = create_app(AppSettings(_env_file=None), StubProbe(False, False))
    with TestClient(app) as client:
        response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_reports_both_components() -> None:
    app = create_app(AppSettings(_env_file=None), StubProbe(True, False))
    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "components": {"postgres": "ok", "mqtt": "not_ready"},
    }


def test_readiness_succeeds_only_when_all_components_are_ready() -> None:
    app = create_app(AppSettings(_env_file=None), StubProbe(True, True))
    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"

