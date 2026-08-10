from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, ConfigDict

from yieldbridge_api.readiness import ReadinessProbe

router = APIRouter(prefix="/health", tags=["health"])


class LiveResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok"]


class ComponentStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    postgres: Literal["ok", "not_ready"]
    mqtt: Literal["ok", "not_ready"]


class ReadyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok", "not_ready"]
    components: ComponentStatus


@router.get("/live", response_model=LiveResponse)
def liveness() -> LiveResponse:
    return LiveResponse(status="ok")


@router.get("/ready", response_model=ReadyResponse)
def readiness(request: Request, response: Response) -> ReadyResponse:
    probe: ReadinessProbe = request.app.state.readiness_probe
    checks = probe.check()
    ready = all(checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(
        status="ok" if ready else "not_ready",
        components=ComponentStatus(
            postgres="ok" if checks.get("postgres", False) else "not_ready",
            mqtt="ok" if checks.get("mqtt", False) else "not_ready",
        ),
    )

