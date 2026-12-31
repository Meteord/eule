"""Health endpoints."""

import logging
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.errors import ApiError, ErrorResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    neo4j: Literal["ok"] = "ok"


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Readiness check (API and Neo4j)",
    responses={503: {"model": ErrorResponse}},
)
def health(request: Request) -> HealthResponse:
    client = request.app.state.neo4j
    try:
        client.ping()
    except Exception as exc:
        logger.warning("Neo4j health check failed (%s)", type(exc).__name__)
        raise ApiError(
            503,
            "service_unavailable",
            "Neo4j is unavailable",
            {"service": "neo4j"},
        ) from exc
    return HealthResponse()
