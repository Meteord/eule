"""Hybrid search endpoint (ADR 0009, ADR 0010, ADR 0015)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.api.dependencies import get_search_service
from app.api.errors import ApiError, ErrorResponse
from app.graph.structure import SectionKind
from app.search.models import (
    MAX_SEARCH_DEPTH,
    MAX_SEARCH_TOP_K,
    SEARCH_TYPES,
    SearchFilters,
    SearchHit,
    SearchMode,
    SearchRequest,
    SearchType,
)
from app.search.retrieval import SearchService

router = APIRouter(tags=["search"])


class SearchPaperContext(BaseModel):
    id: str
    title: str | None = None
    year: int | None = None
    venue: str | None = None


class SearchWebPageContext(BaseModel):
    id: str
    title: str | None = None
    url: str | None = None


class SearchSectionContext(BaseModel):
    id: str | None = None
    title: str | None = None
    kind: str | None = None


class SearchSourceDebug(BaseModel):
    source: str
    rank: int
    score: float
    rrf_score: float


class SearchDebug(BaseModel):
    sources: list[SearchSourceDebug] = Field(default_factory=list)


class SearchPaperPayload(BaseModel):
    paper: SearchPaperContext
    section: SearchSectionContext | None = None
    chunk_id: str | None = None


class SearchWebPagePayload(BaseModel):
    web_page: SearchWebPageContext
    section: SearchSectionContext | None = None
    chunk_id: str | None = None


class SearchNotePayload(BaseModel):
    title: str | None = None
    kind: str | None = None
    paper: SearchPaperContext | None = None


class SearchFigurePayload(BaseModel):
    label: str | None = None
    caption: str | None = None
    ocr_text: str | None = None
    page: int | None = None
    image_url: str | None = None
    paper: SearchPaperContext | None = None


class SearchPaperHit(BaseModel):
    type: Literal["paper"] = "paper"
    id: str
    score: float
    snippet: str | None = None
    payload: SearchPaperPayload
    debug: SearchDebug | None = None


class SearchWebPageHit(BaseModel):
    type: Literal["web_page"] = "web_page"
    id: str
    score: float
    snippet: str | None = None
    payload: SearchWebPagePayload
    debug: SearchDebug | None = None


class SearchNoteHit(BaseModel):
    type: Literal["note"] = "note"
    id: str
    score: float
    snippet: str | None = None
    payload: SearchNotePayload
    debug: SearchDebug | None = None


class SearchFigureHit(BaseModel):
    type: Literal["figure"] = "figure"
    id: str
    score: float
    snippet: str | None = None
    payload: SearchFigurePayload
    debug: SearchDebug | None = None


SearchHitResponse = Annotated[
    SearchPaperHit | SearchWebPageHit | SearchNoteHit | SearchFigureHit,
    Field(discriminator="type"),
]


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    top_k: int
    offset: int
    total: int
    hits: list[SearchHitResponse]


def _validation_error(loc: str, message: str) -> ApiError:
    return ApiError(
        422,
        "validation_error",
        "Request validation failed",
        {"errors": [{"loc": ["query", loc], "msg": message}]},
    )


def _clean_required_text(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise _validation_error(field_name, "must not be blank")
    return cleaned


def _clean_optional_text(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    return _clean_required_text(value, field_name)


def _parse_types(values: list[str] | None) -> tuple[SearchType, ...]:
    if values is None:
        return SEARCH_TYPES
    selected: list[SearchType] = []
    for value in values:
        for part in value.split(","):
            item = part.strip()
            if item not in SEARCH_TYPES:
                raise _validation_error(
                    "types",
                    f"must be a comma-separated subset of {', '.join(SEARCH_TYPES)}",
                )
            if item not in selected:
                selected.append(item)
    if not selected:
        raise _validation_error("types", "must not be empty")
    return tuple(selected)


def _paper_context(hit: SearchHit) -> SearchPaperContext | None:
    if hit.paper is None:
        return None
    return SearchPaperContext(
        id=hit.paper.id,
        title=hit.paper.title,
        year=hit.paper.year,
        venue=hit.paper.venue,
    )


def _hit_response(
    hit: SearchHit,
) -> SearchPaperHit | SearchWebPageHit | SearchNoteHit | SearchFigureHit:
    debug = None
    if hit.debug:
        debug = SearchDebug(
            sources=[
                SearchSourceDebug(
                    source=entry.source,
                    rank=entry.rank,
                    score=entry.score,
                    rrf_score=entry.rrf_score,
                )
                for entry in hit.debug
            ]
        )
    paper = _paper_context(hit)
    if hit.type == "paper":
        return SearchPaperHit(
            id=hit.id,
            score=hit.score,
            snippet=hit.snippet,
            payload=SearchPaperPayload(
                paper=paper or SearchPaperContext(id=hit.id),
                section=(
                    SearchSectionContext(
                        id=hit.section.id,
                        title=hit.section.title,
                        kind=hit.section.kind,
                    )
                    if hit.section is not None
                    else None
                ),
                chunk_id=hit.chunk_id,
            ),
            debug=debug,
        )
    if hit.type == "web_page":
        web_page = hit.web_page
        return SearchWebPageHit(
            id=hit.id,
            score=hit.score,
            snippet=hit.snippet,
            payload=SearchWebPagePayload(
                web_page=SearchWebPageContext(
                    id=web_page.id if web_page is not None else hit.id,
                    title=web_page.title if web_page is not None else None,
                    url=web_page.url if web_page is not None else None,
                ),
                section=(
                    SearchSectionContext(
                        id=hit.section.id,
                        title=hit.section.title,
                        kind=hit.section.kind,
                    )
                    if hit.section is not None
                    else None
                ),
                chunk_id=hit.chunk_id,
            ),
            debug=debug,
        )
    if hit.type == "note":
        return SearchNoteHit(
            id=hit.id,
            score=hit.score,
            snippet=hit.snippet,
            payload=SearchNotePayload(
                title=hit.title,
                kind=hit.note_kind,
                paper=paper,
            ),
            debug=debug,
        )
    return SearchFigureHit(
        id=hit.id,
        score=hit.score,
        snippet=hit.snippet,
        payload=SearchFigurePayload(
            label=hit.figure_label,
            caption=hit.caption,
            ocr_text=hit.ocr_text,
            page=hit.page,
            image_url=hit.image_url,
            paper=paper,
        ),
        debug=debug,
    )


@router.get(
    "/search",
    response_model=SearchResponse,
    summary="Search papers, notes and figures",
    responses={422: {"model": ErrorResponse}, 502: {"model": ErrorResponse}},
)
def search(
    service: Annotated[SearchService, Depends(get_search_service)],
    q: Annotated[str, Query(min_length=1, max_length=1000)],
    mode: Annotated[SearchMode, Query()] = "hybrid",
    types: Annotated[
        list[str] | None,
        Query(
            description=(
                "Result types to include: a repeated parameter or comma-separated subset "
                "of paper, web_page, note, figure (default: all)."
            )
        ),
    ] = None,
    top_k: Annotated[int | None, Query(ge=1, le=MAX_SEARCH_TOP_K)] = None,
    offset: Annotated[
        int,
        Query(
            ge=0,
            description=(
                "Zero-based offset into the fused ranking. "
                f"`offset + top_k` must not exceed {MAX_SEARCH_DEPTH}."
            ),
        ),
    ] = 0,
    category: Annotated[
        str | None,
        Query(
            min_length=1,
            description=(
                "Filter by category id, including all descendant categories in the taxonomy tree."
            ),
        ),
    ] = None,
    year_from: Annotated[int | None, Query(ge=1, le=9999)] = None,
    year_to: Annotated[int | None, Query(ge=1, le=9999)] = None,
    author: Annotated[str | None, Query(min_length=1)] = None,
    paper_id: Annotated[str | None, Query(min_length=1)] = None,
    web_page_id: Annotated[str | None, Query(min_length=1)] = None,
    section_kind: Annotated[SectionKind | None, Query()] = None,
    debug: Annotated[bool, Query()] = False,
) -> SearchResponse:
    query_text = _clean_required_text(q, "q")
    cleaned_category = _clean_optional_text(category, "category")
    cleaned_author = _clean_optional_text(author, "author")
    cleaned_paper_id = _clean_optional_text(paper_id, "paper_id")
    cleaned_web_page_id = _clean_optional_text(web_page_id, "web_page_id")
    if year_from is not None and year_to is not None and year_from > year_to:
        raise _validation_error("year_from", "must be less than or equal to year_to")
    effective_top_k = service.default_top_k if top_k is None else top_k
    if offset + effective_top_k > MAX_SEARCH_DEPTH:
        raise _validation_error(
            "offset",
            f"offset + top_k must be less than or equal to {MAX_SEARCH_DEPTH}",
        )
    request = SearchRequest(
        query=query_text,
        mode=mode,
        types=_parse_types(types),
        top_k=top_k,
        offset=offset,
        filters=SearchFilters(
            category=cleaned_category,
            year_from=year_from,
            year_to=year_to,
            author=cleaned_author,
            paper_id=cleaned_paper_id,
            web_page_id=cleaned_web_page_id,
            section_kind=section_kind,
        ),
        debug=debug,
    )
    result = service.search(request)
    return SearchResponse(
        query=result.query,
        mode=result.mode,
        top_k=result.top_k,
        offset=result.offset,
        total=result.total,
        hits=[_hit_response(hit) for hit in result.hits],
    )
