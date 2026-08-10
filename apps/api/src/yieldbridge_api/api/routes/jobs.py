from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from yieldbridge_api.api.routes.simulations import (
    AuthorizationContext,
    Job,
    _public_engine,
    simulation_authorization,
)
from yieldbridge_api.commands import get_job

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=Job)
def job_status(
    job_id: str,
    request: Request,
    context: AuthorizationContext = Depends(simulation_authorization),
) -> Job:
    job = get_job(_public_engine(request), job_id, context.user_id, context.role)
    if job is None:
        raise HTTPException(404, detail={"code": "not_found", "message": "Job not found"})
    return Job.model_validate(job)
