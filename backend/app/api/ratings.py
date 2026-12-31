"""Rating endpoints: one relevance score per user and paper/note (ADR 0005, ADR 0006)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import get_current_user_id, get_ratings_repository
from app.api.errors import ErrorResponse
from app.graph.ratings import RatingRepositoryProtocol

router = APIRouter(tags=["ratings"])


class RatingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    relevance: int = Field(ge=1, le=5, strict=True)


class RatingResponse(BaseModel):
    relevance: int
    created_at: str


@router.put(
    "/papers/{paper_id}/rating",
    response_model=RatingResponse,
    summary="Set or replace a paper's rating",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def put_paper_rating(
    paper_id: str,
    payload: RatingRequest,
    repository: Annotated[RatingRepositoryProtocol, Depends(get_ratings_repository)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> RatingResponse:
    record = repository.set_rating("paper", paper_id, payload.relevance, user_id=user_id)
    return RatingResponse(relevance=record.relevance, created_at=record.created_at)


@router.put(
    "/notes/{note_id}/rating",
    response_model=RatingResponse,
    summary="Set or replace a note's rating",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def put_note_rating(
    note_id: str,
    payload: RatingRequest,
    repository: Annotated[RatingRepositoryProtocol, Depends(get_ratings_repository)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> RatingResponse:
    record = repository.set_rating("note", note_id, payload.relevance, user_id=user_id)
    return RatingResponse(relevance=record.relevance, created_at=record.created_at)
