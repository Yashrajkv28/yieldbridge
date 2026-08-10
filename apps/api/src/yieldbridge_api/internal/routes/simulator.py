from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy.engine import Engine

from yieldbridge_api.config import AppSettings
from yieldbridge_api.leases import (
    LeaseError,
    acknowledge_lease,
    claim_next as claim_next_lease,
    recover_holder_config,
)
from yieldbridge_api.problem import strict_json_body
from yieldbridge_api.security import require_simulator_service_token
from yieldbridge_contracts import PrivateSimulationConfig

router = APIRouter(prefix="/internal/v1/simulator", include_in_schema=False)


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LeaseRequest(ClosedModel):
    simulator_instance_id: str = Field(min_length=8, max_length=80)
    request_id: str = Field(min_length=8, max_length=80)


class LeaseAck(ClosedModel):
    simulator_instance_id: str = Field(min_length=8, max_length=80)
    lease_generation: int = Field(ge=1, le=3, strict=True)


class HolderRecovery(ClosedModel):
    simulator_instance_id: str = Field(min_length=8, max_length=80)
    lease_id: str = Field(min_length=8, max_length=120)
    lease_generation: int = Field(ge=1, le=3, strict=True)


class LeaseResponse(ClosedModel):
    lease_id: str
    lease_generation: int
    simulator_instance_id: str
    request_id: str
    lease_expires_at: datetime
    config: PrivateSimulationConfig

    @field_serializer("lease_expires_at")
    def serialize_expiry(self, value: datetime) -> str:
        return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class LeaseAckResponse(ClosedModel):
    run_id: str
    lease_id: str
    lease_generation: int
    state: Literal["running"]
    acknowledged_at: datetime

    @field_serializer("acknowledged_at")
    def serialize_acknowledged_at(self, value: datetime) -> str:
        return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _truth_engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "truth_engine", None)
    if engine is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "simulator_lease_unavailable", "message": "No simulator lease is available"},
        )
    return engine


@router.post("/claims/next", response_model=LeaseResponse, responses={204: {"description": "No eligible run"}})
async def claim_next(request: Request) -> LeaseResponse | Response:
    settings: AppSettings = request.app.state.settings
    require_simulator_service_token(settings.simulator_service_token, request.headers.get("Authorization"))
    body = strict_json_body(await request.body(), LeaseRequest)
    engine = _truth_engine(request)
    lease = claim_next_lease(engine, body.simulator_instance_id, body.request_id)
    if lease is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return LeaseResponse.model_validate(lease)


@router.post("/claims/{lease_id}/ack", response_model=LeaseAckResponse)
async def ack_claim(
    lease_id: str,
    request: Request,
) -> LeaseAckResponse:
    settings: AppSettings = request.app.state.settings
    require_simulator_service_token(settings.simulator_service_token, request.headers.get("Authorization"))
    body = strict_json_body(await request.body(), LeaseAck)
    try:
        result = acknowledge_lease(
            _truth_engine(request), lease_id, body.simulator_instance_id, body.lease_generation
        )
    except LeaseError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": error.message},
        ) from error
    return LeaseAckResponse.model_validate(result)


@router.post("/runs/{run_id}/recover-config", response_model=LeaseResponse)
async def recover_config(run_id: str, request: Request) -> LeaseResponse:
    settings: AppSettings = request.app.state.settings
    require_simulator_service_token(settings.simulator_service_token, request.headers.get("Authorization"))
    body = strict_json_body(await request.body(), HolderRecovery)
    try:
        result = recover_holder_config(
            _truth_engine(request), run_id, body.simulator_instance_id,
            body.lease_id, body.lease_generation,
        )
    except LeaseError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": error.message},
        ) from error
    return LeaseResponse.model_validate(result)
