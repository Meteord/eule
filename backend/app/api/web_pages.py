"""Web page intake, inspection and manual refresh endpoints (ADR 0026)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import get_job_service, get_web_pages_repository
from app.api.errors import ApiError
from app.graph.web_pages import (
    WebPageRecord,
    WebPageRepositoryProtocol,
    WebPageStatus,
)
from app.web.urls import normalize_web_url
from app.workers.jobs import JobService

router = APIRouter(prefix="/web-pages", tags=["web pages"])


class WebPageCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1)


class WebPageIngestResponse(BaseModel):
    page_id: str
    job_id: str
    status: WebPageStatus
    outcome: str


class WebPageSectionResponse(BaseModel):
    id: str
    title: str
    order: int
    level: int | None = None
    text: str


class WebPageResponse(BaseModel):
    id: str
    url: str
    title: str | None = None
    description: str | None = None
    site_name: str | None = None
    author: str | None = None
    published_at: str | None = None
    final_url: str | None = None
    canonical_url: str | None = None
    language: str | None = None
    fetched_at: str | None = None
    status: WebPageStatus
    ingest_error: str | None = None
    has_content: bool
    sections: list[WebPageSectionResponse] = Field(default_factory=list)


def _page_response(pages: WebPageRepositoryProtocol, page: WebPageRecord) -> WebPageResponse:
    return WebPageResponse(
        id=page.id,
        url=page.url,
        title=page.title,
        description=page.description,
        site_name=page.site_name,
        author=page.author,
        published_at=page.published_at,
        final_url=page.final_url,
        canonical_url=page.canonical_url,
        language=page.language,
        fetched_at=page.fetched_at,
        status=page.status,
        ingest_error=page.ingest_error,
        has_content=page.has_content,
        sections=[
            WebPageSectionResponse(
                id=item.id,
                title=item.title,
                order=item.order,
                level=item.level,
                text=item.text,
            )
            for item in pages.content(page.id)
        ],
    )


def _invalid_url(message: str) -> ApiError:
    return ApiError(
        422,
        "validation_error",
        "Invalid URL",
        {"errors": [{"loc": ["body", "url"], "msg": message, "type": "value_error"}]},
    )


@router.post("", status_code=202, response_model=WebPageIngestResponse)
def create_web_page(
    body: WebPageCreateRequest,
    pages: Annotated[WebPageRepositoryProtocol, Depends(get_web_pages_repository)],
    jobs: Annotated[JobService, Depends(get_job_service)],
) -> WebPageIngestResponse:
    try:
        url = normalize_web_url(body.url)
    except ValueError as exc:
        raise _invalid_url(str(exc)) from exc
    page, created = pages.create_or_get(url, queued=True)
    enqueued = jobs.enqueue_web_page(page.id)
    if enqueued.created:
        page = pages.update_status(page.id, "queued") or page
    return WebPageIngestResponse(
        page_id=page.id,
        job_id=enqueued.job.id,
        status=page.status,
        outcome="created" if created else "continued",
    )


@router.get("/{page_id}", response_model=WebPageResponse)
def get_web_page(
    page_id: str,
    pages: Annotated[WebPageRepositoryProtocol, Depends(get_web_pages_repository)],
) -> WebPageResponse:
    page = pages.get(page_id)
    if page is None:
        raise ApiError(404, "web_page_not_found", "Web page not found")
    return _page_response(pages, page)


@router.post("/{page_id}/refresh", status_code=202, response_model=WebPageIngestResponse)
def refresh_web_page(
    page_id: str,
    pages: Annotated[WebPageRepositoryProtocol, Depends(get_web_pages_repository)],
    jobs: Annotated[JobService, Depends(get_job_service)],
) -> WebPageIngestResponse:
    page = pages.get(page_id)
    if page is None:
        raise ApiError(404, "web_page_not_found", "Web page not found")
    enqueued = jobs.enqueue_web_page(page.id, refresh=True)
    if enqueued.created:
        page = pages.update_status(page.id, "queued") or page
    return WebPageIngestResponse(
        page_id=page.id,
        job_id=enqueued.job.id,
        status=page.status,
        outcome="continued",
    )
