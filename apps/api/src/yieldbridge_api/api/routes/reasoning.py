"""Closed, role-checked incident reasoning endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from yieldbridge_api.api.routes.simulations import (
    AuthorizationContext,
    ExpectedVersion,
    Job,
    _public_engine,
    simulation_authorization,
)
from yieldbridge_api.commands import get_job
from yieldbridge_api.reasoning.models import VerifiedAnalysis
from yieldbridge_api.reasoning_runtime import (
    IncidentEvidenceUnavailableError,
    IncidentNotFoundError,
    IncidentVersionConflictError,
    enqueue_analysis_job,
)


router = APIRouter(prefix="/incidents", tags=["reasoning"])


def require_incident_analyst(
    context: AuthorizationContext = Depends(simulation_authorization),
) -> AuthorizationContext:
    if context.role not in ("engineer", "admin"):
        raise HTTPException(
            403,
            detail={"code": "forbidden", "message": "Engineer or administrator role required"},
        )
    return context


@router.post(
    "/{incident_id}/analyze",
    response_model=Job | VerifiedAnalysis,
    responses={
        200: {"model": VerifiedAnalysis, "description": "Verified durable cache hit"},
        202: {"model": Job, "description": "Durable local analysis job queued"},
    },
)
def analyze_incident(
    incident_id: str,
    body: ExpectedVersion,
    request: Request,
    response: Response,
    context: AuthorizationContext = Depends(require_incident_analyst),
) -> Job | VerifiedAnalysis:
    engine = _public_engine(request)
    try:
        queued = enqueue_analysis_job(
            engine,
            incident_id=incident_id,
            expected_version=body.expected_version,
            requester_user_id=context.user_id,
        )
    except IncidentNotFoundError as exc:
        raise HTTPException(
            404, detail={"code": "not_found", "message": "Incident not found"}
        ) from exc
    except IncidentVersionConflictError as exc:
        raise HTTPException(
            409,
            detail={
                "code": "stale_version",
                "message": "Incident version changed",
                "details": [{"field": "current_version", "reason": str(exc.actual)}],
            },
        ) from exc
    except IncidentEvidenceUnavailableError as exc:
        raise HTTPException(
            409,
            detail={
                "code": "evidence_unavailable",
                "message": "Current aggregate evidence is not ready for analysis",
            },
        ) from exc

    if queued.analysis is not None:
        response.status_code = 200
        return queued.analysis
    if queued.job_id is None:
        raise HTTPException(
            503,
            detail={"code": "analysis_unavailable", "message": "Analysis job unavailable"},
        )
    if queued.call_limit_reached:
        raise HTTPException(
            429,
            detail={
                "code": "call_limit",
                "message": "The analysis call limit was reached for this incident version",
            },
        )
    if queued.job_status in ("failed", "fallback_succeeded", "succeeded"):
        raise HTTPException(
            503,
            detail={
                "code": "analysis_failed",
                "message": "The local incident analysis did not produce a durable verified result",
            },
        )
    stored = get_job(engine, queued.job_id, context.user_id, context.role)
    if stored is None:
        raise HTTPException(
            503,
            detail={"code": "analysis_unavailable", "message": "Analysis job unavailable"},
        )
    response.status_code = 202
    return Job.model_validate(stored)
