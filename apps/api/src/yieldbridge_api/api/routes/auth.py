from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.engine import Engine

from yieldbridge_api.auth import (
    AuthDependenciesUnavailable,
    AuthToken,
    AuthorizationContext,
    InvalidCredentialsError,
    LoginThrottledError,
    WsTicket,
    authenticate_user,
    issue_access_token,
    issue_ws_ticket,
    request_fingerprint,
    require_authenticated_user,
)


router = APIRouter(prefix="/auth", tags=["authentication"])


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(ClosedModel):
    username: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=1024)


class EmptyRequest(ClosedModel):
    pass


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "public_engine", None)
    if engine is None:
        raise HTTPException(
            503,
            detail={"code": "auth_unavailable", "message": "Authentication is unavailable"},
        )
    return engine


@router.post("/login", response_model=AuthToken)
def login(body: LoginRequest, request: Request) -> AuthToken:
    settings = request.app.state.settings
    fingerprint = request_fingerprint(request, settings)
    try:
        user = authenticate_user(
            _engine(request),
            settings,
            username=body.username,
            password=body.password,
            fingerprint_hash=fingerprint,
        )
        token = issue_access_token(user, settings)
    except LoginThrottledError as exc:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "login_throttled", "message": "Too many login attempts"},
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail={"code": "invalid_credentials", "message": "Invalid credentials"},
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except AuthDependenciesUnavailable as exc:
        raise HTTPException(
            503,
            detail={"code": "auth_unavailable", "message": "Authentication is unavailable"},
        ) from exc
    return AuthToken(access_token=token, user=user)


@router.post("/ws-ticket", response_model=WsTicket, status_code=201)
def create_ws_ticket(
    body: EmptyRequest,
    request: Request,
    context: AuthorizationContext = Depends(require_authenticated_user),
) -> WsTicket:
    del body
    return issue_ws_ticket(
        _engine(request),
        request.app.state.settings,
        context,
        request_fingerprint(request, request.app.state.settings),
    )
