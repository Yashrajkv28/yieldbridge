from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy import text
from sqlalchemy.engine import Engine

from yieldbridge_api.commands import CommandError, issue_command
from yieldbridge_api.config import AppSettings
from yieldbridge_api.auth import (
    AuthorizationContext,
    require_authenticated_user,
    require_roles,
)
from yieldbridge_api.problem import request_id_for
from yieldbridge_api.provisioning import ProvisioningError, provision_simulation_run
from yieldbridge_api.simulation_service import (
    SimulationMutationError,
    replay_simulation_run,
    reveal_simulation_ground_truth,
)

router = APIRouter(prefix="/simulations", tags=["simulations"])


def _rfc3339(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_serializer("*", check_fields=False)
    def serialize_datetimes(self, value: object) -> object:
        return _rfc3339(value) if isinstance(value, datetime) else value


simulation_authorization = require_authenticated_user
_require_admin = require_roles("admin")
_require_reveal = require_roles("engineer", "admin", "auditor")


class SimulationCreate(ClosedModel):
    mode: Literal["normal", "blinded_fault"]
    seed: int = Field(ge=0, le=4_294_967_295)
    speed_multiplier: float = Field(ge=0.1, le=100)
    devices_per_lot: int = Field(ge=1, le=200)
    lot_count: int = Field(ge=1, le=20)


class ExpectedVersion(ClosedModel):
    expected_version: int = Field(ge=1, le=9_007_199_254_740_991)


class ConfirmedExpectedVersion(ExpectedVersion):
    confirmation: Literal[True]


class ReplayCreate(ConfirmedExpectedVersion):
    speed_multiplier: float | None = Field(default=None, ge=0.1, le=100)


class RevealRequest(ClosedModel):
    incident_id: str = Field(min_length=1, max_length=200)
    analysis_id: str = Field(min_length=1, max_length=200)
    confirmation: Literal[True]


class SimulationRun(ClosedModel):
    run_id: str
    run_token: str = Field(min_length=8, max_length=8)
    factory_id: Literal["SIM-FAB-01"]
    source_run_id: str | None
    mode: Literal["normal", "blinded_fault"]
    state: Literal["provisioning", "running", "paused", "completed", "reset", "failed"]
    desired_state: Literal["running", "paused", "reset"] | None
    health: Literal["healthy", "degraded", "failed"]
    seed: int
    speed_multiplier: float
    devices_per_lot: int
    lot_count: int
    version: int
    last_issued_command_version: int
    last_applied_command_version: int
    pending_command_id: str | None
    simulator_version: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    failure_code: Literal[
        "provisioning_failed", "simulator_lease_failed", "simulation_command_failed",
        "simulation_command_timeout", "runtime_failed",
    ] | None
    simulated: Literal[True] = True


class CurrentSimulation(ClosedModel):
    run: SimulationRun | None


class SimulationPage(ClosedModel):
    items: list[SimulationRun]
    next_cursor: str | None


class Job(ClosedModel):
    job_id: str
    job_type: Literal[
        "incident_analysis", "simulation_pause", "simulation_resume",
        "simulation_reset", "blinded_fault_activation",
    ]
    resource_id: str
    status: Literal["queued", "running", "succeeded", "failed", "fallback_succeeded"]
    command_version: int | None
    created_at: datetime
    completed_at: datetime | None
    result_resource_id: str | None
    safe_failure_code: str | None


class GroundTruthReveal(ClosedModel):
    run_id: str
    incident_id: str
    analysis_id: str
    exact_scenario: Literal[
        "pkg_alignment_drift",
        "handler_site3_contact_degradation",
        "handler_thermal_instability",
        "normal",
    ]
    true_hypothesis: Literal[
        "PKG_ALIGNMENT_DRIFT",
        "HANDLER_CONTACT_DEGRADATION",
        "HANDLER_THERMAL_INSTABILITY",
    ] | None
    affected_station_id: Literal["PKG-01", "PKG-02", "TST-01", "TST-02"] | None
    affected_site_id: int | None = Field(default=None, ge=1, le=4)
    fault_start_ordinal: int | None
    fault_end_ordinal: int | None
    prediction_matched: bool | None
    revealed_at: datetime
    audit_id: str
    disclaimer: Literal["Confirmed simulated ground truth only"] = "Confirmed simulated ground truth only"
    simulated: Literal[True] = True


def _public_engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "public_engine", None)
    if engine is None:
        raise HTTPException(503, detail={"code": "not_ready", "message": "Database unavailable"})
    return engine


def _truth_engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "truth_engine", None)
    if engine is None:
        raise HTTPException(503, detail={"code": "not_ready", "message": "Provisioning unavailable"})
    return engine


RUN_SELECT = """
  SELECT id,run_token,factory_id,source_run_id,mode,state,desired_state,health,seed,
         speed_multiplier,devices_per_lot,lot_count,version,last_issued_command_version,
         last_applied_command_version,pending_command_id,simulator_version,created_at,
         started_at,completed_at,failure_code
  FROM simulation_runs
"""


def _run(row: object) -> SimulationRun:
    return SimulationRun(
        run_id=row.id, run_token=row.run_token, factory_id=row.factory_id,
        source_run_id=row.source_run_id, mode=row.mode, state=row.state,
        desired_state=row.desired_state, health=row.health, seed=row.seed,
        speed_multiplier=row.speed_multiplier, devices_per_lot=row.devices_per_lot,
        lot_count=row.lot_count, version=row.version,
        last_issued_command_version=row.last_issued_command_version,
        last_applied_command_version=row.last_applied_command_version,
        pending_command_id=row.pending_command_id, simulator_version=row.simulator_version,
        created_at=row.created_at, started_at=row.started_at, completed_at=row.completed_at,
        failure_code=row.failure_code,
    )


def _command_error(error: CommandError | ProvisioningError) -> HTTPException:
    details = ([{"field": "current_version", "reason": str(error.details["current_version"])}]
               if isinstance(error, CommandError) and "current_version" in error.details else [])
    return HTTPException(error.status_code, detail={"code": error.code, "message": error.message, "details": details})


def _mutation_error(error: SimulationMutationError) -> HTTPException:
    details = ([{"field": "current_version", "reason": str(error.details["current_version"])}]
               if "current_version" in error.details else [])
    return HTTPException(
        error.status_code,
        detail={"code": error.code, "message": error.message, "details": details},
    )


def _printable_idempotency_key(value: str | None) -> str | None:
    if value is not None and any(ord(character) < 32 or ord(character) > 126 for character in value):
        raise HTTPException(
            422,
            detail={
                "code": "validation_error",
                "message": "Idempotency-Key must contain printable ASCII only",
                "details": [],
            },
        )
    return value


@router.get("/current", response_model=CurrentSimulation)
def current_simulation(request: Request, _: AuthorizationContext = Depends(simulation_authorization)) -> CurrentSimulation:
    with _public_engine(request).connect() as connection:
        row = connection.execute(text(
            RUN_SELECT + " WHERE state IN ('provisioning','running','paused') ORDER BY created_at DESC,id DESC LIMIT 1"
        )).first()
    return CurrentSimulation(run=_run(row) if row else None)


@router.get("", response_model=SimulationPage)
def list_simulations(
    request: Request,
    state: Literal["provisioning", "running", "paused", "completed", "reset", "failed"] | None = None,
    mode: Literal["normal", "blinded_fault"] | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _: AuthorizationContext = Depends(simulation_authorization),
) -> SimulationPage:
    conditions: list[str] = []
    params: dict[str, object] = {"limit": limit + 1}
    if state is not None:
        conditions.append("state=:state")
        params["state"] = state
    if mode is not None:
        conditions.append("mode=:mode")
        params["mode"] = mode
    if cursor is not None:
        conditions.append("(created_at,id) < (SELECT created_at,id FROM simulation_runs WHERE id=:cursor)")
        params["cursor"] = cursor
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with _public_engine(request).connect() as connection:
        rows = connection.execute(text(RUN_SELECT + where + " ORDER BY created_at DESC,id DESC LIMIT :limit"), params).all()
    next_cursor = rows[limit - 1].id if len(rows) > limit else None
    return SimulationPage(items=[_run(row) for row in rows[:limit]], next_cursor=next_cursor)


@router.get("/{run_id}", response_model=SimulationRun)
def get_simulation(run_id: str, request: Request,
                   _: AuthorizationContext = Depends(simulation_authorization)) -> SimulationRun:
    with _public_engine(request).connect() as connection:
        row = connection.execute(text(RUN_SELECT + " WHERE id=:run"), {"run": run_id}).first()
    if not row:
        raise HTTPException(404, detail={"code": "not_found", "message": "Simulation run not found"})
    return _run(row)


@router.post("", response_model=SimulationRun, status_code=201)
def create_simulation(
    body: SimulationCreate,
    request: Request,
    context: AuthorizationContext = Depends(_require_admin),
) -> SimulationRun:
    settings: AppSettings = request.app.state.settings
    if body.mode == "blinded_fault" and not settings.blinding_secret_value:
        raise HTTPException(503, detail={"code": "provisioning_failed", "message": "Blinded provisioning is unavailable"})
    try:
        provisioned = provision_simulation_run(
            _truth_engine(request), **body.model_dump(), blinding_secret=settings.blinding_secret_value,
            blinding_secret_version_id=settings.blinding_secret_version_id,
            actor_user_id=context.user_id, actor_role=context.role, request_id=request_id_for(request),
            evaluation_mode=settings.evaluation_mode,
        )
    except ProvisioningError as error:
        raise _command_error(error) from error
    with _public_engine(request).connect() as connection:
        row = connection.execute(text(RUN_SELECT + " WHERE id=:run"), {"run": provisioned.run_id}).one()
    return _run(row)


def _issue(
    *, request: Request, run_id: str, command_type: str, expected_version: int,
    context: AuthorizationContext, idempotency_key: str | None,
) -> Job:
    body_hash = hashlib.sha256(json.dumps(
        {"command_type": command_type, "expected_version": expected_version},
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    try:
        job = issue_command(
            _public_engine(request), run_id=run_id, command_type=command_type,  # type: ignore[arg-type]
            expected_version=expected_version, actor_user_id=context.user_id, actor_role=context.role,
            request_id=request_id_for(request), idempotency_key=idempotency_key, request_sha256=body_hash,
        )
    except CommandError as error:
        raise _command_error(error) from error
    return Job.model_validate(job)


@router.post("/{run_id}/pause", response_model=Job, status_code=202)
def pause_simulation(run_id: str, body: ExpectedVersion, request: Request,
                     context: AuthorizationContext = Depends(_require_admin),
                     idempotency_key: str | None = Header(default=None, alias="Idempotency-Key",
                                                          min_length=8, max_length=128)) -> Job:
    return _issue(request=request, run_id=run_id, command_type="pause", expected_version=body.expected_version,
                  context=context, idempotency_key=idempotency_key)


@router.post("/{run_id}/resume", response_model=Job, status_code=202)
def resume_simulation(run_id: str, body: ExpectedVersion, request: Request,
                      context: AuthorizationContext = Depends(_require_admin),
                      idempotency_key: str | None = Header(default=None, alias="Idempotency-Key",
                                                           min_length=8, max_length=128)) -> Job:
    return _issue(request=request, run_id=run_id, command_type="resume", expected_version=body.expected_version,
                  context=context, idempotency_key=idempotency_key)


@router.post("/{run_id}/reset", response_model=Job, status_code=202)
def reset_simulation(run_id: str, body: ConfirmedExpectedVersion, request: Request,
                     context: AuthorizationContext = Depends(_require_admin),
                     idempotency_key: str | None = Header(default=None, alias="Idempotency-Key",
                                                          min_length=8, max_length=128)) -> Job:
    return _issue(request=request, run_id=run_id, command_type="reset", expected_version=body.expected_version,
                  context=context, idempotency_key=idempotency_key)


@router.post("/{run_id}/inject-blinded-fault", response_model=Job, status_code=202)
def inject_blinded_fault(run_id: str, body: ConfirmedExpectedVersion, request: Request,
                         context: AuthorizationContext = Depends(_require_admin),
                         idempotency_key: str | None = Header(default=None, alias="Idempotency-Key",
                                                              min_length=8, max_length=128)) -> Job:
    return _issue(request=request, run_id=run_id, command_type="activate_blinded_fault",
                  expected_version=body.expected_version, context=context, idempotency_key=idempotency_key)


@router.post("/{run_id}/replay", response_model=SimulationRun, status_code=201)
def replay_simulation(
    run_id: str,
    body: ReplayCreate,
    request: Request,
    context: AuthorizationContext = Depends(_require_admin),
    idempotency_key: str = Header(
        alias="Idempotency-Key", min_length=8, max_length=128,
    ),
) -> SimulationRun:
    try:
        provisioned = replay_simulation_run(
            _truth_engine(request),
            source_run_id=run_id,
            expected_version=body.expected_version,
            speed_multiplier=body.speed_multiplier,
            actor_user_id=context.user_id,
            actor_role=context.role,
            request_id=request_id_for(request),
            idempotency_key=_printable_idempotency_key(idempotency_key),
        )
    except SimulationMutationError as error:
        raise _mutation_error(error) from error
    with _public_engine(request).connect() as connection:
        row = connection.execute(
            text(RUN_SELECT + " WHERE id=:run"), {"run": provisioned.run_id}
        ).one()
    return _run(row)


@router.post("/{run_id}/reveal-ground-truth", response_model=GroundTruthReveal)
def reveal_ground_truth(
    run_id: str,
    body: RevealRequest,
    request: Request,
    context: AuthorizationContext = Depends(_require_reveal),
) -> GroundTruthReveal:
    try:
        reveal = reveal_simulation_ground_truth(
            _truth_engine(request),
            run_id=run_id,
            incident_id=body.incident_id,
            analysis_id=body.analysis_id,
            actor_user_id=context.user_id,
            actor_role=context.role,
            request_id=request_id_for(request),
        )
    except SimulationMutationError as error:
        raise _mutation_error(error) from error
    return GroundTruthReveal(**reveal.__dict__)
