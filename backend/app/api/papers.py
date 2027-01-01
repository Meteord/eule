"""Paper read and manual metadata update endpoints (ADR 0015, ADR 0016)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.dependencies import (
    get_categories_repository,
    get_current_user_id,
    get_papers_repository,
    get_ratings_repository,
    get_related_papers_service,
)
from app.api.errors import ApiError, ErrorResponse
from app.graph.categories import CategoryRepositoryProtocol
from app.graph.papers import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    EditableField,
    PaperRecord,
    PaperRepositoryProtocol,
    PaperStatus,
)
from app.graph.ratings import RatingRepositoryProtocol
from app.search.related import (
    DEFAULT_RELATED_LIMIT,
    MAX_RELATED_LIMIT,
    RelatedPapersService,
)

router = APIRouter(tags=["papers"])


class AuthorResponse(BaseModel):
    id: str
    name: str
    orcid: str | None = None
    openalex_id: str | None = None


class PaperResponse(BaseModel):
    id: str
    title: str | None = None
    venue: str | None = None
    year: int | None = None
    abstract: str | None = None
    authors: list[AuthorResponse] = Field(default_factory=list)
    manual_fields: list[EditableField] = Field(default_factory=list)
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    zotero_key: str | None = None
    external_ids: dict[str, Any] = Field(default_factory=dict)
    status: PaperStatus
    source: str | None = None
    has_pdf: bool = False
    ingest_error: str | None = None
    created_at: str
    updated_at: str
    category_ids: list[str] = Field(default_factory=list)
    rating: int | None = None


class PaperListResponse(BaseModel):
    items: list[PaperResponse]
    limit: int
    offset: int
    total: int


class RelatedReasonResponse(BaseModel):
    type: str
    description: str
    detail: str | None = None


class RelatedPaperResponse(BaseModel):
    id: str
    title: str | None = None
    year: int | None = None
    venue: str | None = None
    score: float
    reasons: list[RelatedReasonResponse]


class RelatedPaperListResponse(BaseModel):
    items: list[RelatedPaperResponse]
    limit: int
    offset: int
    total: int


class PaperUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1)
    venue: str | None = Field(default=None, min_length=1)
    year: int | None = Field(default=None, ge=1, le=9999)
    abstract: str | None = Field(default=None, min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _reject_unsupported_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            supported = {"title", "venue", "year", "abstract"}
            if any(key not in supported for key in data):
                raise ValueError("Only title, venue, year and abstract can be updated")
        return data

    @field_validator("title", "venue", "abstract")
    @classmethod
    def _reject_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value


def _paper_response(
    record: PaperRecord,
    *,
    category_ids: list[str] | None = None,
    rating: int | None = None,
) -> PaperResponse:
    return PaperResponse(
        id=record.id,
        title=record.title,
        venue=record.venue,
        year=record.year,
        abstract=record.abstract,
        authors=[
            AuthorResponse(
                id=author.id,
                name=author.name,
                orcid=author.orcid,
                openalex_id=author.openalex_id,
            )
            for author in record.authors
        ],
        manual_fields=list(record.manual_fields),
        doi=record.doi,
        arxiv_id=record.arxiv_id,
        openalex_id=record.openalex_id,
        zotero_key=record.zotero_key,
        external_ids=record.external_ids,
        status=record.status,
        source=record.source,
        has_pdf=bool(record.pdf_blob),
        ingest_error=record.ingest_error,
        created_at=record.created_at,
        updated_at=record.updated_at,
        category_ids=list(category_ids or []),
        rating=rating,
    )


def _normalize_category_filter(value: str | None) -> str | None:
    if value is None:
        return None
    category = value.strip()
    if not category:
        raise ApiError(
            422,
            "validation_error",
            "Request validation failed",
            {"errors": [{"loc": ["query", "category"], "msg": "must not be blank"}]},
        )
    return category


def _enrich_papers(
    records: list[PaperRecord] | tuple[PaperRecord, ...],
    *,
    categories: CategoryRepositoryProtocol,
    ratings: RatingRepositoryProtocol,
    user_id: str,
) -> list[PaperResponse]:
    ids = [record.id for record in records]
    category_map = categories.category_ids_for_targets("paper", ids)
    rating_map = ratings.get_ratings("paper", ids, user_id=user_id) if ids else {}
    return [
        _paper_response(
            record,
            category_ids=list(category_map.get(record.id, ())),
            rating=(rating_map[record.id].relevance if record.id in rating_map else None),
        )
        for record in records
    ]


@router.get(
    "/papers",
    response_model=PaperListResponse,
    summary="List papers",
    responses={422: {"model": ErrorResponse}},
)
def list_papers(
    repository: Annotated[PaperRepositoryProtocol, Depends(get_papers_repository)],
    categories: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
    ratings: Annotated[RatingRepositoryProtocol, Depends(get_ratings_repository)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
    status: Annotated[PaperStatus | None, Query()] = None,
    year: Annotated[int | None, Query(ge=1, le=9999)] = None,
    category: Annotated[
        str | None,
        Query(
            min_length=1,
            description=(
                "Filter papers by category id, including all descendant categories "
                "in the taxonomy tree."
            ),
        ),
    ] = None,
) -> PaperListResponse:
    page = repository.list(
        limit=limit,
        offset=offset,
        status=status,
        year=year,
        category=_normalize_category_filter(category),
    )
    return PaperListResponse(
        items=_enrich_papers(
            page.items,
            categories=categories,
            ratings=ratings,
            user_id=user_id,
        ),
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
    categories: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
    ratings: Annotated[RatingRepositoryProtocol, Depends(get_ratings_repository)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> PaperResponse:
    record = repository.get(paper_id)
    if record is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    return _enrich_papers(
        [record],
        categories=categories,
        ratings=ratings,
        user_id=user_id,
    )[0]


@router.get(
    "/papers/{paper_id}/related",
    response_model=RelatedPaperListResponse,
    summary="Get graph-related papers",
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def related_papers(
    paper_id: str,
    service: Annotated[RelatedPapersService, Depends(get_related_papers_service)],
    limit: Annotated[int, Query(ge=1, le=MAX_RELATED_LIMIT)] = DEFAULT_RELATED_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RelatedPaperListResponse:
    page = service.related(paper_id, limit=limit, offset=offset)
    if page is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    return RelatedPaperListResponse(
        items=[
            RelatedPaperResponse(
                id=item.paper_id,
                title=item.title,
                year=item.year,
                venue=item.venue,
                score=item.score,
                reasons=[
                    RelatedReasonResponse(
                        type=reason.type,
                        description=reason.description,
                        detail=reason.detail,
                    )
                    for reason in item.reasons
                ],
            )
            for item in page.items
        ],
        limit=page.limit,
        offset=page.offset,
        total=page.total,
    )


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
    categories: Annotated[CategoryRepositoryProtocol, Depends(get_categories_repository)],
    ratings: Annotated[RatingRepositoryProtocol, Depends(get_ratings_repository)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> PaperResponse:
    changes = payload.model_dump(exclude_unset=True)
    record = repository.update_manual_metadata(paper_id, changes)
    if record is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    return _enrich_papers(
        [record],
        categories=categories,
        ratings=ratings,
        user_id=user_id,
    )[0]
