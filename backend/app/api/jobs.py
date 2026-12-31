"""Ingestion job status endpoint (ADR 0007, ADR 0015)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.dependencies import get_job_service
from app.api.errors import ApiError, ErrorResponse
from app.workers.jobs import JobRecord, JobService, JobStage, JobState

router = APIRouter(tags=["jobs"])


class JobResponse(BaseModel):
    id: str
    paper_id: str
    stage: JobStage
    state: JobState
    attempt_count: int
    max_attempts: int
    last_error: str | None = None
    created_at: str
    updated_at: str
    started_at: str | None = None
    finished_at: str | None = None
    next_attempt_at: str | None = None


def _job_response(record: JobRecord) -> JobResponse:
    return JobResponse(
        id=record.id,
        paper_id=record.paper_id,
        stage=record.stage,
        state=record.state,
        attempt_count=record.attempt_count,
        max_attempts=record.max_attempts,
        last_error=record.last_error,
        created_at=record.created_at,
        updated_at=record.updated_at,
        started_at=record.started_at,
        finished_at=record.finished_at,
        next_attempt_at=record.next_attempt_at,
    )


@router.get(
    "/jobs/{job_id}",
    response_model=JobResponse,
    summary="Get ingestion job status",
    responses={404: {"model": ErrorResponse}},
)
def get_job(
    job_id: str,
    service: Annotated[JobService, Depends(get_job_service)],
) -> JobResponse:
    record = service.get_job(job_id)
    if record is None:
        raise ApiError(404, "not_found", "Job not found", {"id": job_id})
    return _job_response(record)
