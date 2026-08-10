from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy.engine import Engine

from yieldbridge_api.commands import CommandError, acknowledge_command, poll_next_command
from yieldbridge_api.config import AppSettings
from yieldbridge_api.problem import strict_json_body
from yieldbridge_api.security import require_simulator_service_token

router = APIRouter(prefix="/internal/v1/simulator/runs", include_in_schema=False)


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_serializer("*", check_fields=False)
    def serialize_datetimes(self, value: object) -> object:
        if isinstance(value, datetime):
            return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return value


class CommandPollRequest(ClosedModel):
    simulator_instance_id: str = Field(min_length=8, max_length=80)
    lease_id: str = Field(min_length=8, max_length=120)
    lease_generation: int = Field(ge=1, le=3, strict=True)
    last_applied_command_version: int = Field(ge=0, le=9_007_199_254_740_991, strict=True)


class CommandDelivery(ClosedModel):
    command_id: str
    run_id: str
    command_version: int
    command_type: Literal["pause", "resume", "reset", "activate_blinded_fault"]
    desired_state: Literal["paused", "running", "reset"] | None
    delivery_attempt: int = Field(ge=1, le=3)
    ack_deadline: datetime


class CommandAck(ClosedModel):
    simulator_instance_id: str = Field(min_length=8, max_length=80)
    lease_id: str = Field(min_length=8, max_length=120)
    lease_generation: int = Field(ge=1, le=3, strict=True)
    command_id: str
    outcome: Literal["applied", "failed"]
    observed_state: Literal["running", "paused", "reset", "failed"]
    safe_failure_code: Literal[
        "simulator_apply_failed", "simulator_state_mismatch", "simulator_runtime_error"
    ] | None = None


class CommandAckResponse(ClosedModel):
    run_id: str
    command_id: str
    command_version: int
    status: Literal["applied", "failed"]
    public_run_version: int
    applied_state: Literal["running", "paused", "reset", "failed"]
    acknowledged_at: datetime


def _truth_engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "truth_engine", None)
    if engine is None:
        raise HTTPException(503, detail={"code": "not_ready", "message": "Command service unavailable"})
    return engine


def _authorized_engine(request: Request) -> Engine:
    settings: AppSettings = request.app.state.settings
    require_simulator_service_token(settings.simulator_service_token, request.headers.get("Authorization"))
    return _truth_engine(request)


def _raise(error: CommandError) -> None:
    raise HTTPException(error.status_code, detail={"code": error.code, "message": error.message}) from error


@router.post("/{run_id}/commands/next", response_model=CommandDelivery,
             responses={204: {"description": "No command available"}})
async def next_command(
    run_id: str,
    request: Request,
) -> CommandDelivery | Response:
    engine = _authorized_engine(request)
    body = strict_json_body(await request.body(), CommandPollRequest)
    settings: AppSettings = request.app.state.settings
    try:
        command = poll_next_command(
            engine, run_id=run_id, **body.model_dump(),
            ack_timeout_seconds=settings.command_ack_timeout_seconds,
            max_attempts=settings.command_max_attempts,
            absolute_deadline_seconds=settings.command_max_age_seconds,
        )
    except CommandError as error:
        _raise(error)
    if command is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return CommandDelivery.model_validate(command)


@router.post("/{run_id}/commands/{command_version}/ack", response_model=CommandAckResponse)
async def ack_command(
    run_id: str,
    command_version: str,
    request: Request,
) -> CommandAckResponse:
    engine = _authorized_engine(request)
    if not command_version.isascii() or not command_version.isdecimal() \
            or not 1 <= int(command_version) <= 9_007_199_254_740_991:
        raise HTTPException(422, detail={"code": "validation_error", "message": "Request validation failed"})
    body = strict_json_body(await request.body(), CommandAck)
    try:
        result = acknowledge_command(
            engine, run_id=run_id, command_version=int(command_version),
            absolute_deadline_seconds=request.app.state.settings.command_max_age_seconds,
            **body.model_dump(),
        )
    except CommandError as error:
        _raise(error)
    return CommandAckResponse.model_validate(result)
