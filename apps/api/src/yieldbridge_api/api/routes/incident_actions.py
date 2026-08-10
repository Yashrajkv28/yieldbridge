"""Optimistically locked, audited simulated incident decision routes."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import Engine

from yieldbridge_api.auth import AuthorizationContext, require_authenticated_user
from yieldbridge_api.problem import request_id_for
from yieldbridge_api.reasoning.models import SafeActionCode
from yieldbridge_api.stage5_operations import (
    IncidentNoteResult,
    IncidentSummary,
    MaintenanceEvent,
    MaintenancePage,
    OperationError,
    add_incident_note,
    create_maintenance,
    get_maintenance,
    list_maintenance,
    transition_incident,
)


router = APIRouter(tags=["incident-actions"])


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IncidentTransitionRequest(ClosedModel):
    expected_version: int = Field(ge=1, le=9_007_199_254_740_991)
    target_status: Literal["acknowledged", "monitoring", "resolved", "closed", "open"]
    note: str | None = Field(default=None, min_length=1, max_length=1000)


class IncidentNoteRequest(ClosedModel):
    expected_version: int = Field(ge=1, le=9_007_199_254_740_991)
    note: str = Field(min_length=1, max_length=1000)


class MaintenanceCreate(ClosedModel):
    expected_version: int = Field(ge=1, le=9_007_199_254_740_991)
    station_id: Literal["PKG-01", "PKG-02", "TST-01", "TST-02"]
    action_code: SafeActionCode
    notes: str | None = Field(default=None, min_length=1, max_length=1000)
    outcome_code: str | None = Field(default=None, min_length=1, max_length=80)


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


@router.post("/incidents/{incident_id}/transitions", response_model=IncidentSummary)
def transition(
    incident_id: str,
    body: IncidentTransitionRequest,
    request: Request,
    context: AuthorizationContext = Depends(require_authenticated_user),
) -> IncidentSummary:
    try:
        return transition_incident(
            _engine(request), incident_id=incident_id, expected_version=body.expected_version,
            target_status=body.target_status, note=body.note,
            actor_user_id=context.user_id, actor_role=context.role,
            request_id=request_id_for(request),
        )
    except OperationError as error:
        raise _http(error) from error


@router.post("/incidents/{incident_id}/notes", response_model=IncidentNoteResult, status_code=201)
def note(
    incident_id: str,
    body: IncidentNoteRequest,
    request: Request,
    context: AuthorizationContext = Depends(require_authenticated_user),
) -> IncidentNoteResult:
    try:
        return add_incident_note(
            _engine(request), incident_id=incident_id, expected_version=body.expected_version,
            note=body.note, actor_user_id=context.user_id, actor_role=context.role,
            request_id=request_id_for(request),
        )
    except OperationError as error:
        raise _http(error) from error


@router.get("/maintenance", response_model=MaintenancePage)
def maintenance(
    request: Request,
    run_id: str | None = Query(default=None, min_length=1, max_length=200),
    incident_id: str | None = Query(default=None, min_length=1, max_length=200),
    station_id: Literal["PKG-01", "PKG-02", "TST-01", "TST-02"] | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _: AuthorizationContext = Depends(require_authenticated_user),
) -> MaintenancePage:
    return list_maintenance(
        _engine(request), run_id=run_id, incident_id=incident_id,
        station_id=station_id, cursor=cursor, limit=limit,
    )


@router.get("/maintenance/{maintenance_id}", response_model=MaintenanceEvent)
def maintenance_detail(
    maintenance_id: str,
    request: Request,
    _: AuthorizationContext = Depends(require_authenticated_user),
) -> MaintenanceEvent:
    value = get_maintenance(_engine(request), maintenance_id)
    if value is None:
        raise HTTPException(404, detail={"code": "not_found", "message": "Maintenance record not found"})
    return value


@router.post("/incidents/{incident_id}/maintenance", response_model=MaintenanceEvent, status_code=201)
def record_maintenance(
    incident_id: str,
    body: MaintenanceCreate,
    request: Request,
    context: AuthorizationContext = Depends(require_authenticated_user),
) -> MaintenanceEvent:
    try:
        return create_maintenance(
            _engine(request), incident_id=incident_id, expected_version=body.expected_version,
            station_id=body.station_id, action_code=body.action_code, notes=body.notes,
            outcome_code=body.outcome_code, actor_user_id=context.user_id,
            actor_role=context.role, request_id=request_id_for(request),
        )
    except OperationError as error:
        raise _http(error) from error
