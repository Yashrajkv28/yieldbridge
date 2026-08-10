"""Stage 5 operational dashboard, audit, and quarantine routes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.engine import Engine

from yieldbridge_api.auth import AuthorizationContext, require_authenticated_user, require_roles
from yieldbridge_api.stage5_operations import (
    AuditPage,
    FactoryPage,
    OperationError,
    QuarantinePage,
    StationPage,
    StationSummary,
    TelemetryPage,
    get_station,
    list_audit,
    list_factories,
    list_quarantine,
    list_stations,
    station_telemetry,
)


router = APIRouter(tags=["operations"])


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "public_engine", None)
    if engine is None:
        raise HTTPException(503, detail={"code": "not_ready", "message": "Database unavailable"})
    return engine


def _http(error: OperationError) -> HTTPException:
    details = [{"field": key, "reason": str(value)} for key, value in error.details.items()]
    return HTTPException(
        error.status_code,
        detail={"code": error.code, "message": error.message, "details": details},
    )


@router.get("/factories", response_model=FactoryPage)
def factories(
    request: Request,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _: AuthorizationContext = Depends(require_authenticated_user),
) -> FactoryPage:
    return list_factories(_engine(request), cursor=cursor, limit=limit)


@router.get("/stations", response_model=StationPage)
def stations(
    request: Request,
    factory_id: Literal["SIM-FAB-01"] | None = None,
    state: Literal["idle", "running", "warning", "stopped", "maintenance"] | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _: AuthorizationContext = Depends(require_authenticated_user),
) -> StationPage:
    return list_stations(
        _engine(request), factory_id=factory_id, state=state, cursor=cursor, limit=limit,
    )


@router.get("/stations/{station_id}", response_model=StationSummary)
def station(
    station_id: str,
    request: Request,
    _: AuthorizationContext = Depends(require_authenticated_user),
) -> StationSummary:
    value = get_station(_engine(request), station_id)
    if value is None:
        raise HTTPException(404, detail={"code": "not_found", "message": "Station not found"})
    return value


@router.get("/stations/{station_id}/telemetry", response_model=TelemetryPage)
def telemetry(
    station_id: str,
    request: Request,
    from_: datetime = Query(alias="from"),
    to: datetime = Query(),
    measurement: str | None = Query(default=None, min_length=1, max_length=80),
    site_id: int | None = Query(default=None, ge=1, le=4),
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _: AuthorizationContext = Depends(require_authenticated_user),
) -> TelemetryPage:
    try:
        return station_telemetry(
            _engine(request), station_id=station_id, start=from_, end=to,
            measurement=measurement, site_id=site_id, cursor=cursor, limit=limit,
        )
    except OperationError as error:
        raise _http(error) from error


@router.get("/audit", response_model=AuditPage)
def audit(
    request: Request,
    actor_user_id: str | None = Query(default=None, min_length=1, max_length=200),
    action: str | None = Query(default=None, min_length=1, max_length=120),
    resource_type: str | None = Query(default=None, min_length=1, max_length=120),
    resource_id: str | None = Query(default=None, min_length=1, max_length=200),
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _: AuthorizationContext = Depends(require_roles("admin", "auditor")),
) -> AuditPage:
    return list_audit(
        _engine(request), actor_user_id=actor_user_id, action=action,
        resource_type=resource_type, resource_id=resource_id, cursor=cursor, limit=limit,
    )


@router.get("/quarantine", response_model=QuarantinePage)
def quarantine(
    request: Request,
    reason_code: str | None = Query(default=None, min_length=1, max_length=100),
    resolution_status: Literal["open", "reviewed"] | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _: AuthorizationContext = Depends(require_roles("admin", "auditor")),
) -> QuarantinePage:
    return list_quarantine(
        _engine(request), reason_code=reason_code, resolution_status=resolution_status,
        cursor=cursor, limit=limit,
    )
