"""Paper read and manual metadata update endpoints (ADR 0015, ADR 0016)."""

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.errors import ApiError, ErrorResponse
from app.graph.papers import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    EditableField,
    PaperRecord,
    PaperRepositoryProtocol,
    PaperStatus,
)

router = APIRouter(tags=["papers"])


class PaperResponse(BaseModel):
    id: str
    title: str | None = None
    venue: str | None = None
    year: int | None = None
    abstract: str | None = None
    manual_fields: list[EditableField] = Field(default_factory=list)
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    zotero_key: str | None = None
    external_ids: dict[str, Any] = Field(default_factory=dict)
    status: PaperStatus
    source: str | None = None
    pdf_blob: str | None = None
    ingest_error: str | None = None
    created_at: str
    updated_at: str


class PaperListResponse(BaseModel):
    items: list[PaperResponse]
    limit: int
    offset: int
    total: int


class PaperUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1)
    venue: str | None = Field(default=None, min_length=1)
    year: int | None = Field(default=None, ge=1, le=9999)
    abstract: str | None = Field(default=None, min_length=1)

    @field_validator("title", "venue", "abstract")
    @classmethod
    def _reject_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value


def _paper_response(record: PaperRecord) -> PaperResponse:
    return PaperResponse(
        id=record.id,
        title=record.title,
        venue=record.venue,
        year=record.year,
        abstract=record.abstract,
        manual_fields=list(record.manual_fields),
        doi=record.doi,
        arxiv_id=record.arxiv_id,
        openalex_id=record.openalex_id,
        zotero_key=record.zotero_key,
        external_ids=record.external_ids,
        status=record.status,
        source=record.source,
        pdf_blob=record.pdf_blob,
        ingest_error=record.ingest_error,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def get_papers_repository(request: Request) -> PaperRepositoryProtocol:
    return cast(PaperRepositoryProtocol, request.app.state.papers_repository)


@router.get(
    "/papers",
    response_model=PaperListResponse,
    summary="List papers",
    responses={422: {"model": ErrorResponse}},
)
def list_papers(
    repository: Annotated[PaperRepositoryProtocol, Depends(get_papers_repository)],
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
    status: Annotated[PaperStatus | None, Query()] = None,
    year: Annotated[int | None, Query(ge=1, le=9999)] = None,
) -> PaperListResponse:
    page = repository.list(limit=limit, offset=offset, status=status, year=year)
    return PaperListResponse(
        items=[_paper_response(item) for item in page.items],
        limit=page.limit,
        offset=page.offset,
        total=page.total,
    )


@router.get(
    "/papers/{paper_id}",
    response_model=PaperResponse,
    summary="Get paper metadata",
    responses={404: {"model": ErrorResponse}},
)
def get_paper(
    paper_id: str,
    repository: Annotated[PaperRepositoryProtocol, Depends(get_papers_repository)],
) -> PaperResponse:
    record = repository.get(paper_id)
    if record is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    return _paper_response(record)


@router.patch(
    "/papers/{paper_id}",
    response_model=PaperResponse,
    summary="Correct paper metadata manually",
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def update_paper(
    paper_id: str,
    payload: PaperUpdateRequest,
    repository: Annotated[PaperRepositoryProtocol, Depends(get_papers_repository)],
) -> PaperResponse:
    changes = payload.model_dump(exclude_unset=True)
    record = repository.update_manual_metadata(paper_id, changes)
    if record is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    return _paper_response(record)
