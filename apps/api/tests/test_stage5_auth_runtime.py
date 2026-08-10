from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

jwt = pytest.importorskip("jwt", reason="PyJWT Stage 5 dependency is not installed")
pytest.importorskip("argon2", reason="argon2-cffi Stage 5 dependency is not installed")

from yieldbridge_api.auth import (  # noqa: E402
    AuthorizationContext,
    InvalidCredentialsError,
    User,
    consume_ws_ticket,
    decode_access_token,
    hash_password,
    issue_access_token,
)
from yieldbridge_api.config import AppSettings  # noqa: E402
from yieldbridge_api.main import create_app  # noqa: E402
from yieldbridge_api.models import metadata  # noqa: E402


class StubProbe:
    def check(self) -> dict[str, bool]:
        return {"postgres": True, "mqtt": True}


def _settings(**updates: object) -> AppSettings:
    return AppSettings(
        _env_file=None,
        jwt_secret="stage5-jwt-secret-" + "j" * 48,
        auth_demo_password="stage5-demo-password",
        **updates,
    )


def _application() -> tuple[object, object, AppSettings, str]:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata.create_all(engine)
    settings = _settings()
    password_hash = hash_password("correct-horse-local-only")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users(id,username,role,password_hash,enabled,created_at,updated_at) "
                "VALUES(:id,'operator','operator',:password_hash,true,:now,:now)"
            ),
            {
                "id": "usr_" + "a" * 32,
                "password_hash": password_hash,
                "now": datetime.now(UTC),
            },
        )
    app = create_app(settings, StubProbe())
    app.state.public_engine = engine
    return app, engine, settings, password_hash


def test_login_argon2id_jwt_claims_and_operational_bearer_enforcement() -> None:
    app, engine, settings, password_hash = _application()
    assert password_hash.startswith("$argon2id$")
    assert "correct-horse-local-only" not in password_hash
    with TestClient(app) as client:
        assert client.get("/api/v1/lots").status_code == 401
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "operator", "password": "correct-horse-local-only"},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["expires_in"] == 900
        assert payload["user"]["role"] == "operator"
        raw_claims = jwt.decode(
            payload["access_token"],
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            issuer="yieldbridge-local",
        )
        assert set(raw_claims) == {"sub", "role", "iat", "exp", "jti", "iss"}
        assert raw_claims["exp"] - raw_claims["iat"] == 900
        lots = client.get(
            "/api/v1/lots",
            headers={"Authorization": f"Bearer {payload['access_token']}"},
        )
        assert lots.status_code == 200 and lots.json()["items"] == []
    engine.dispose()


def test_expiration_issuer_role_and_algorithm_spoofing_are_rejected() -> None:
    app, engine, settings, _ = _application()
    user = User(id="usr_" + "a" * 32, username="operator", role="operator")
    expired = issue_access_token(user, settings, datetime.now(UTC) - timedelta(seconds=901))
    with pytest.raises(InvalidCredentialsError):
        decode_access_token(expired, settings)
    current = issue_access_token(user, settings)
    with pytest.raises(InvalidCredentialsError):
        decode_access_token(current, _settings(auth_issuer="another-issuer"))

    now = int(datetime.now(UTC).timestamp())
    spoofed = jwt.encode(
        {
            "sub": user.id, "role": "admin", "iat": now, "exp": now + 900,
            "jti": "jti_" + "b" * 32, "iss": "yieldbridge-local",
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )
    wrong_algorithm = jwt.encode(
        {
            "sub": user.id, "role": "operator", "iat": now, "exp": now + 900,
            "jti": "jti_" + "c" * 32, "iss": "yieldbridge-local",
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS384",
    )
    with TestClient(app) as client:
        for token in (expired, spoofed, wrong_algorithm):
            assert client.get(
                "/api/v1/lots", headers={"Authorization": f"Bearer {token}"}
            ).status_code == 401
    engine.dispose()


def test_role_matrix_blocks_operator_simulation_control_and_analysis() -> None:
    app, engine, settings, _ = _application()
    operator = User(id="usr_" + "a" * 32, username="operator", role="operator")
    token = issue_access_token(operator, settings)
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        create = client.post(
            "/api/v1/simulations",
            headers=headers,
            json={
                "mode": "normal", "seed": 1, "speed_multiplier": 1,
                "devices_per_lot": 1, "lot_count": 1,
            },
        )
        analyze = client.post(
            "/api/v1/incidents/inc_" + "a" * 32 + "/analyze",
            headers=headers,
            json={"expected_version": 1},
        )
    assert create.status_code == 403
    assert analyze.status_code == 403
    engine.dispose()


def test_known_and_unknown_bad_logins_are_generic_then_db_throttled() -> None:
    app, engine, _, _ = _application()
    with TestClient(app) as client:
        known = client.post(
            "/api/v1/auth/login", json={"username": "operator", "password": "wrong"}
        )
        unknown = client.post(
            "/api/v1/auth/login", json={"username": "nobody", "password": "wrong"}
        )
        assert known.status_code == unknown.status_code == 401
        assert known.json()["error"]["code"] == unknown.json()["error"]["code"]
        assert known.json()["error"]["message"] == unknown.json()["error"]["message"]
        for index in range(3):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": f"missing{index}", "password": "wrong"},
            )
            assert response.status_code == 401
        throttled = client.post(
            "/api/v1/auth/login", json={"username": "another", "password": "wrong"}
        )
        assert throttled.status_code == 429
        assert throttled.json()["error"]["code"] == "login_throttled"
        assert throttled.headers["retry-after"] == "300"
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT username_hash,fingerprint_hash FROM auth_events")
            ).all()
        assert rows and all(len(row.username_hash) == 64 for row in rows)
        assert all(len(row.fingerprint_hash) == 64 for row in rows)
    engine.dispose()


def test_ws_ticket_is_sixty_seconds_and_consumed_at_most_once() -> None:
    app, engine, settings, _ = _application()
    operator = User(id="usr_" + "a" * 32, username="operator", role="operator")
    token = issue_access_token(operator, settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/ws-ticket",
            headers={"Authorization": f"Bearer {token}"},
            json={},
        )
        assert response.status_code == 201
        payload = response.json()
        assert payload["expires_in"] == 60
        fingerprint = "f" * 64
        context = consume_ws_ticket(engine, settings, payload["ticket"], fingerprint)
        assert context == AuthorizationContext(user_id=operator.id, role="operator")
        with pytest.raises(InvalidCredentialsError):
            consume_ws_ticket(engine, settings, payload["ticket"], fingerprint)
        with engine.connect() as connection:
            stored = connection.execute(text("SELECT ticket_hash FROM ws_auth_tickets")).scalar_one()
        assert stored != payload["ticket"] and len(stored) == 64
    engine.dispose()


def test_explicit_auth_override_has_no_permissive_default() -> None:
    app, engine, _, _ = _application()
    with TestClient(app) as client:
        assert client.get("/api/v1/lots").status_code == 401
        app.state.auth_context_provider = lambda _request: AuthorizationContext(
            user_id="usr_" + "d" * 32,
            role="auditor",
        )
        assert client.get("/api/v1/lots").status_code == 200
    engine.dispose()
