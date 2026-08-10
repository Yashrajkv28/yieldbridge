from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Literal

from fastapi import Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import text
from sqlalchemy.engine import Engine

from yieldbridge_api.config import AppSettings


Role = Literal["operator", "engineer", "admin", "auditor"]
JWT_CLAIMS = frozenset({"sub", "role", "iat", "exp", "jti", "iss"})
MAX_AUTHORIZATION_LENGTH = 4096
MAX_FINGERPRINT_PART_LENGTH = 512
DEMO_USERS: tuple[tuple[str, Role], ...] = (
    ("operator", "operator"),
    ("engineer", "engineer"),
    ("admin", "admin"),
    ("auditor", "auditor"),
)


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AuthorizationContext(ClosedModel):
    user_id: str
    role: Role


class User(ClosedModel):
    id: str
    username: str
    role: Role


class AuthToken(ClosedModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: Literal[900] = 900
    user: User


class WsTicket(ClosedModel):
    ticket: str = Field(min_length=32, max_length=256)
    expires_in: Literal[60] = 60


class JwtClaims(ClosedModel):
    sub: str = Field(pattern=r"^usr_[0-9a-f]{32}$")
    role: Role
    iat: int
    exp: int
    jti: str = Field(pattern=r"^jti_[0-9a-f]{32}$")
    iss: str = Field(min_length=1, max_length=120)

    @field_validator("iat", "exp", mode="before")
    @classmethod
    def reject_boolean_timestamps(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("timestamp must be an integer")
        return value


class AuthDependenciesUnavailable(RuntimeError):
    pass


class InvalidCredentialsError(Exception):
    pass


class LoginThrottledError(Exception):
    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        super().__init__("login attempt limit reached")


def _require_auth_dependencies() -> tuple[Any, Any, Any, Any]:
    try:
        import jwt
        from argon2 import PasswordHasher
        from argon2.exceptions import InvalidHashError, VerificationError
        from argon2.low_level import Type
    except ImportError as exc:  # pragma: no cover - exercised by startup packaging checks
        raise AuthDependenciesUnavailable(
            "Stage 5 authentication requires the PyJWT and argon2-cffi packages"
        ) from exc
    return jwt, PasswordHasher, (InvalidHashError, VerificationError), Type


@lru_cache(maxsize=1)
def _password_hasher() -> Any:
    _, password_hasher, _, argon_type = _require_auth_dependencies()
    return password_hasher(
        time_cost=3,
        memory_cost=65_536,
        parallelism=4,
        hash_len=32,
        salt_len=16,
        type=argon_type.ID,
    )


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    # This is intentionally generated at runtime. It is not a real credential;
    # it makes unknown-user verification follow the Argon2id path.
    return str(_password_hasher().hash(secrets.token_urlsafe(32)))


def hash_password(password: SecretStr | str) -> str:
    value = password.get_secret_value() if isinstance(password, SecretStr) else password
    return str(_password_hasher().hash(value))


def verify_password(password_hash: str, password: SecretStr | str) -> bool:
    value = password.get_secret_value() if isinstance(password, SecretStr) else password
    _, _, verification_errors, _ = _require_auth_dependencies()
    try:
        return bool(_password_hasher().verify(password_hash, value))
    except verification_errors:
        return False


def validate_auth_runtime_configuration(settings: AppSettings) -> None:
    if len(settings.jwt_secret.get_secret_value()) < 32:
        raise RuntimeError("JWT_SECRET must contain at least 32 characters")
    if len(settings.auth_demo_password.get_secret_value()) < 8:
        raise RuntimeError("AUTH_DEMO_PASSWORD must contain at least 8 characters")
    _require_auth_dependencies()


def provision_demo_users(engine: Engine, settings: AppSettings) -> None:
    """Idempotently provision local demo roles without persisting plaintext passwords."""

    validate_auth_runtime_configuration(settings)
    demo_password = settings.auth_demo_password
    with engine.begin() as connection:
        for username, role in DEMO_USERS:
            row = connection.execute(
                text(
                    "SELECT id,password_hash,role,enabled FROM users "
                    "WHERE username=:username FOR UPDATE"
                ),
                {"username": username},
            ).first()
            if row is None:
                connection.execute(
                    text(
                        "INSERT INTO users(id,username,role,password_hash,enabled) "
                        "VALUES(:id,:username,:role,:password_hash,true)"
                    ),
                    {
                        "id": f"usr_{secrets.token_hex(16)}",
                        "username": username,
                        "role": role,
                        "password_hash": hash_password(demo_password),
                    },
                )
                continue
            values = row._mapping
            password_matches = verify_password(str(values["password_hash"]), demo_password)
            if not password_matches or values["role"] != role or not values["enabled"]:
                connection.execute(
                    text(
                        "UPDATE users SET role=:role,password_hash=:password_hash,"
                        "enabled=true,updated_at=now() WHERE id=:id"
                    ),
                    {
                        "id": values["id"],
                        "role": role,
                        "password_hash": (
                            values["password_hash"]
                            if password_matches
                            else hash_password(demo_password)
                        ),
                    },
                )
    _dummy_password_hash()


def _normalized_username(username: str) -> str:
    return username.strip().lower()


def _keyed_hash(settings: AppSettings, value: str) -> str:
    return hmac.new(
        settings.jwt_secret.get_secret_value().encode("utf-8"),
        value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def request_fingerprint(request: Request, settings: AppSettings) -> str:
    host = request.client.host if request.client is not None else "unknown"
    user_agent = request.headers.get("user-agent", "")[:MAX_FINGERPRINT_PART_LENGTH]
    return _keyed_hash(settings, f"{host}\n{user_agent}")


def username_fingerprint(username: str, settings: AppSettings) -> str:
    return _keyed_hash(settings, _normalized_username(username))


def _append_auth_event(
    connection: Any,
    *,
    event_type: str,
    actor_user_id: str | None,
    username_hash: str | None,
    fingerprint_hash: str | None,
    created_at: datetime,
) -> None:
    connection.execute(
        text(
            "INSERT INTO auth_events(id,event_type,actor_user_id,username_hash,"
            "fingerprint_hash,created_at) VALUES(:id,:event_type,:actor_user_id,"
            ":username_hash,:fingerprint_hash,:created_at)"
        ),
        {
            "id": f"aut_{secrets.token_hex(16)}",
            "event_type": event_type,
            "actor_user_id": actor_user_id,
            "username_hash": username_hash,
            "fingerprint_hash": fingerprint_hash,
            "created_at": created_at,
        },
    )


def _lock_login_bucket(connection: Any, username_hash: str, fingerprint_hash: str) -> None:
    if connection.dialect.name == "postgresql":
        # Lock each dimension in stable order so concurrent attempts cannot
        # evade either the per-username or per-client bound.
        for bucket in sorted((f"fingerprint:{fingerprint_hash}", f"username:{username_hash}")):
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:bucket,0))"),
                {"bucket": bucket},
            )


def authenticate_user(
    engine: Engine,
    settings: AppSettings,
    *,
    username: str,
    password: SecretStr,
    fingerprint_hash: str,
    now: datetime | None = None,
) -> User:
    normalized = _normalized_username(username)
    username_hash = username_fingerprint(normalized, settings)
    observed_at = (now or datetime.now(UTC)).astimezone(UTC)
    cutoff = observed_at - timedelta(seconds=settings.auth_login_window_seconds)
    authenticated_user: User | None = None
    throttled = False

    with engine.begin() as connection:
        _lock_login_bucket(connection, username_hash, fingerprint_hash)
        counts = connection.execute(
            text(
                "SELECT "
                "count(*) FILTER (WHERE username_hash=:username_hash) AS username_failures,"
                "count(*) FILTER (WHERE fingerprint_hash=:fingerprint_hash) AS fingerprint_failures "
                "FROM auth_events WHERE event_type='login_failed' AND created_at>=:cutoff "
                "AND (username_hash=:username_hash OR fingerprint_hash=:fingerprint_hash)"
            ),
            {
                "username_hash": username_hash,
                "fingerprint_hash": fingerprint_hash,
                "cutoff": cutoff,
            },
        ).one()
        if (
            int(counts.username_failures) >= settings.auth_login_max_failures
            or int(counts.fingerprint_failures) >= settings.auth_login_max_failures
        ):
            _append_auth_event(
                connection,
                event_type="login_throttled",
                actor_user_id=None,
                username_hash=username_hash,
                fingerprint_hash=fingerprint_hash,
                created_at=observed_at,
            )
            throttled = True
        else:
            row = connection.execute(
                text(
                    "SELECT id,username,role,password_hash,enabled FROM users "
                    "WHERE username=:username"
                ),
                {"username": normalized},
            ).first()
            password_hash = _dummy_password_hash() if row is None else str(row.password_hash)
            password_matches = verify_password(password_hash, password)
            valid = bool(row is not None and row.enabled and password_matches)
            actor_user_id = str(row.id) if valid else None
            _append_auth_event(
                connection,
                event_type="login_succeeded" if valid else "login_failed",
                actor_user_id=actor_user_id,
                username_hash=username_hash,
                fingerprint_hash=fingerprint_hash,
                created_at=observed_at,
            )
            if valid:
                authenticated_user = User(
                    id=str(row.id), username=str(row.username), role=str(row.role)
                )
    # Raise only after the transaction commits the append-only audit decision.
    if throttled:
        raise LoginThrottledError(settings.auth_login_window_seconds)
    if authenticated_user is None:
        raise InvalidCredentialsError
    return authenticated_user


def issue_access_token(user: User, settings: AppSettings, now: datetime | None = None) -> str:
    jwt, _, _, _ = _require_auth_dependencies()
    secret = settings.jwt_secret.get_secret_value()
    if len(secret) < 32:
        raise RuntimeError("JWT signing is not configured")
    issued = int((now or datetime.now(UTC)).astimezone(UTC).timestamp())
    claims = {
        "sub": user.id,
        "role": user.role,
        "iat": issued,
        "exp": issued + settings.auth_access_ttl_seconds,
        "jti": f"jti_{secrets.token_hex(16)}",
        "iss": settings.auth_issuer,
    }
    if frozenset(claims) != JWT_CLAIMS:
        raise RuntimeError("JWT claim contract changed")
    return str(jwt.encode(claims, secret, algorithm="HS256"))


def decode_access_token(token: str, settings: AppSettings) -> JwtClaims:
    jwt, _, _, _ = _require_auth_dependencies()
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "HS256":
            raise ValueError("unexpected algorithm")
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.auth_issuer,
            options={
                "require": sorted(JWT_CLAIMS),
                "verify_signature": True,
                "verify_exp": True,
                "verify_iat": True,
                "verify_iss": True,
                "verify_aud": False,
            },
        )
        if frozenset(payload) != JWT_CLAIMS:
            raise ValueError("unexpected claims")
        claims = JwtClaims.model_validate(payload)
        if claims.exp - claims.iat != settings.auth_access_ttl_seconds:
            raise ValueError("unexpected token lifetime")
        return claims
    except Exception as exc:
        raise InvalidCredentialsError from exc


def _bearer_token(authorization: str | None) -> str:
    candidate = authorization or ""
    if len(candidate) > MAX_AUTHORIZATION_LENGTH:
        return ""
    scheme, separator, token = candidate.partition(" ")
    if separator != " " or scheme.lower() != "bearer" or not token or " " in token:
        return ""
    return token


def _invalid_bearer() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "invalid_credentials", "message": "Invalid credentials"},
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_authenticated_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> AuthorizationContext:
    # Tests can explicitly inject a closed context. There is intentionally no
    # default user and no environment-based authentication bypass.
    provider = getattr(request.app.state, "auth_context_provider", None)
    if provider is not None:
        supplied = provider(request)
        return (
            supplied
            if isinstance(supplied, AuthorizationContext)
            else AuthorizationContext.model_validate(supplied)
        )

    token = _bearer_token(authorization)
    if not token:
        raise _invalid_bearer()
    try:
        claims = decode_access_token(token, request.app.state.settings)
    except (InvalidCredentialsError, AuthDependenciesUnavailable):
        raise _invalid_bearer() from None
    engine = getattr(request.app.state, "public_engine", None)
    if engine is None:
        raise HTTPException(
            503,
            detail={"code": "auth_unavailable", "message": "Authentication is unavailable"},
        )
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT id,role,enabled FROM users WHERE id=:id"), {"id": claims.sub}
        ).first()
    if row is None or not row.enabled or row.role != claims.role:
        raise _invalid_bearer()
    return AuthorizationContext(user_id=str(row.id), role=str(row.role))


def require_roles(*roles: Role) -> Any:
    allowed = frozenset(roles)

    def dependency(
        context: AuthorizationContext = Depends(require_authenticated_user),
    ) -> AuthorizationContext:
        if context.role not in allowed:
            raise HTTPException(
                403,
                detail={"code": "forbidden", "message": "This role cannot perform the operation"},
            )
        return context

    return dependency


def issue_ws_ticket(
    engine: Engine,
    settings: AppSettings,
    context: AuthorizationContext,
    fingerprint_hash: str,
    now: datetime | None = None,
) -> WsTicket:
    created_at = (now or datetime.now(UTC)).astimezone(UTC)
    expires_at = created_at + timedelta(seconds=settings.auth_ws_ticket_ttl_seconds)
    ticket = secrets.token_urlsafe(32)
    ticket_hash = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO ws_auth_tickets(id,ticket_hash,user_id,created_at,expires_at) "
                "VALUES(:id,:ticket_hash,:user_id,:created_at,:expires_at)"
            ),
            {
                "id": f"wst_{secrets.token_hex(16)}",
                "ticket_hash": ticket_hash,
                "user_id": context.user_id,
                "created_at": created_at,
                "expires_at": expires_at,
            },
        )
        _append_auth_event(
            connection,
            event_type="ws_ticket_issued",
            actor_user_id=context.user_id,
            username_hash=None,
            fingerprint_hash=fingerprint_hash,
            created_at=created_at,
        )
    return WsTicket(ticket=ticket, expires_in=60)


def consume_ws_ticket(
    engine: Engine,
    settings: AppSettings,
    ticket: str,
    fingerprint_hash: str,
    now: datetime | None = None,
) -> AuthorizationContext:
    if not 32 <= len(ticket) <= 256:
        raise InvalidCredentialsError
    observed_at = (now or datetime.now(UTC)).astimezone(UTC)
    ticket_hash = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
    with engine.begin() as connection:
        row = connection.execute(
            text(
                "UPDATE ws_auth_tickets SET consumed_at=:observed_at "
                "WHERE ticket_hash=:ticket_hash AND consumed_at IS NULL "
                "AND expires_at>:observed_at RETURNING user_id"
            ),
            {"ticket_hash": ticket_hash, "observed_at": observed_at},
        ).first()
        if row is None:
            raise InvalidCredentialsError
        user = connection.execute(
            text("SELECT id,role,enabled FROM users WHERE id=:id"), {"id": row.user_id}
        ).first()
        if user is None or not user.enabled:
            raise InvalidCredentialsError
        _append_auth_event(
            connection,
            event_type="ws_ticket_consumed",
            actor_user_id=str(user.id),
            username_hash=None,
            fingerprint_hash=fingerprint_hash,
            created_at=observed_at,
        )
        return AuthorizationContext(user_id=str(user.id), role=str(user.role))
