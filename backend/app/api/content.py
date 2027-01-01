"""Read-side content endpoints: outline, sections, figures, PDFs and citations.

Responses expose stable API schemas only; blob keys, storage coordinates and
filesystem paths never leave the server. Figure crops and PDFs stream from the
configured :class:`BlobStore` with a strong content-hash ETag, bounded reads,
HEAD requests without body streaming and optional single byte-range support
with ``If-Range`` validation (ADR 0015, ADR 0019).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Any, BinaryIO
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app.api.dependencies import (
    get_blob_store,
    get_content_repository,
    get_papers_repository,
)
from app.api.errors import ApiError, ErrorResponse
from app.graph.content import (
    CitationPage,
    CitationRecord,
    ContentRepositoryProtocol,
    FigureRecord,
    OutlineFigureRecord,
    OutlineSectionRecord,
    PaperOutlineRecord,
    SectionRecord,
)
from app.graph.papers import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    PaperRepositoryProtocol,
    PaperStatus,
)
from app.graph.structure import (
    ChunkInput,
    CitationSource,
    SectionKind,
)
from app.ingest.structure.chunking import reconstruct_section_text
from app.storage.blobs import (
    BlobCorruptError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreError,
    InvalidBlobKeyError,
)

router = APIRouter(tags=["content"])

STREAM_CHUNK_SIZE = 64 * 1024
PDF_MEDIA_TYPE = "application/pdf"
FIGURE_IMAGE_MEDIA_TYPE = "image/png"


class OutlineSectionResponse(BaseModel):
    id: str
    title: str
    kind: SectionKind
    order: int
    chunk_count: int = 0


class FigureAnchorResponse(BaseModel):
    id: str
    label: str | None = None
    caption: str | None = None
    page: int | None = None
    bbox: list[float] | None = None
    order: int
    image_url: str | None = None


class PaperOutlineResponse(BaseModel):
    paper_id: str
    title: str | None = None
    sections: list[OutlineSectionResponse] = Field(default_factory=list)
    figures: list[FigureAnchorResponse] = Field(default_factory=list)


class ChunkResponse(BaseModel):
    id: str
    order: int
    text: str
    token_count: int
    char_start: int
    char_end: int


class SectionResponse(BaseModel):
    id: str
    paper_id: str
    title: str
    kind: SectionKind
    order: int
    text: str
    chunks: list[ChunkResponse] = Field(default_factory=list)


class FigureResponse(BaseModel):
    id: str
    paper_id: str
    label: str | None = None
    caption: str | None = None
    ocr_text: str | None = None
    page: int | None = None
    bbox: list[float] | None = None
    order: int
    image_url: str | None = None


class CitationItemResponse(BaseModel):
    paper_id: str
    title: str | None = None
    venue: str | None = None
    year: int | None = None
    status: PaperStatus
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    source: CitationSource
    context: str | None = None


class CitationListResponse(BaseModel):
    items: list[CitationItemResponse] = Field(default_factory=list)
    limit: int
    offset: int
    total: int


def _figure_image_url(figure_id: str, image_blob: str | None) -> str | None:
    if image_blob is None:
        return None
    return f"/api/v1/figures/{quote(figure_id, safe='')}/image"


def _outline_section_response(record: OutlineSectionRecord) -> OutlineSectionResponse:
    return OutlineSectionResponse(
        id=record.id,
        title=record.title,
        kind=record.kind,
        order=record.order,
        chunk_count=record.chunk_count,
    )


def _outline_figure_response(record: OutlineFigureRecord) -> FigureAnchorResponse:
    return FigureAnchorResponse(
        id=record.id,
        label=record.label,
        caption=record.caption,
        page=record.page,
        bbox=list(record.bbox) if record.bbox is not None else None,
        order=record.order,
        image_url=_figure_image_url(record.id, record.image_blob),
    )


def _outline_response(record: PaperOutlineRecord) -> PaperOutlineResponse:
    return PaperOutlineResponse(
        paper_id=record.paper_id,
        title=record.title,
        sections=[_outline_section_response(section) for section in record.sections],
        figures=[_outline_figure_response(figure) for figure in record.figures],
    )


def _section_response(record: SectionRecord) -> SectionResponse:
    chunks = [
        ChunkInput(
            text=chunk.text,
            order=chunk.order,
            token_count=chunk.token_count,
            char_start=chunk.char_start,
            char_end=chunk.char_end,
        )
        for chunk in record.chunks
    ]
    try:
        text = reconstruct_section_text(chunks)
    except ValueError as exc:
        raise ApiError(
            500,
            "invalid_section_chunks",
            "Stored section chunks could not be reconstructed",
            {"id": record.id},
        ) from exc
    return SectionResponse(
        id=record.id,
        paper_id=record.paper_id,
        title=record.title,
        kind=record.kind,
        order=record.order,
        text=text,
        chunks=[
            ChunkResponse(
                id=chunk.id,
                order=chunk.order,
                text=chunk.text,
                token_count=chunk.token_count,
                char_start=chunk.char_start,
                char_end=chunk.char_end,
            )
            for chunk in record.chunks
        ],
    )


def _figure_response(record: FigureRecord) -> FigureResponse:
    return FigureResponse(
        id=record.id,
        paper_id=record.paper_id,
        label=record.label,
        caption=record.caption,
        ocr_text=record.ocr_text,
        page=record.page,
        bbox=list(record.bbox) if record.bbox is not None else None,
        order=record.order,
        image_url=_figure_image_url(record.id, record.image_blob),
    )


def _citation_response(record: CitationRecord) -> CitationItemResponse:
    return CitationItemResponse(
        paper_id=record.paper_id,
        title=record.title,
        venue=record.venue,
        year=record.year,
        status=record.status,
        doi=record.doi,
        arxiv_id=record.arxiv_id,
        openalex_id=record.openalex_id,
        source=record.source,
        context=record.context,
    )


def _citation_list_response(page: CitationPage) -> CitationListResponse:
    return CitationListResponse(
        items=[_citation_response(item) for item in page.items],
        limit=page.limit,
        offset=page.offset,
        total=page.total,
    )


def _open_blob(
    blob_store: BlobStore,
    key: str,
    *,
    not_found_message: str,
    details: dict[str, Any],
) -> BinaryIO:
    try:
        return blob_store.open(key)
    except BlobNotFoundError as exc:
        raise ApiError(404, "not_found", not_found_message, details) from exc
    except BlobCorruptError as exc:
        raise ApiError(
            500,
            "blob_corrupt",
            "Stored content failed its integrity check",
            details,
        ) from exc
    except InvalidBlobKeyError as exc:
        raise ApiError(
            500,
            "blob_corrupt",
            "Stored content reference is invalid",
            details,
        ) from exc
    except BlobStoreError as exc:
        raise ApiError(
            502,
            "blob_store_error",
            "Blob storage read failed",
            details,
        ) from exc


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    bare_etag = etag.removeprefix("W/").strip()
    for candidate in if_none_match.split(","):
        token = candidate.strip()
        if not token:
            continue
        if token == "*":
            return True
        if token.removeprefix("W/").strip() == bare_etag:
            return True
    return False


def _if_range_allows_partial(if_range: str | None, etag: str) -> bool:
    """Return whether a Range request may be served partially (RFC 9110).

    Only a strong ETag that matches the current representation permits a
    partial response. Dates and weak validators are treated as stale so the
    client receives the full representation instead of a mismatched range.
    """

    if not if_range:
        return True
    candidate = if_range.strip()
    if candidate.startswith("W/"):
        return False
    return candidate == etag


def _parse_non_negative_int(value: str) -> int:
    if not value or not value.isascii() or not value.isdigit():
        raise ValueError("invalid range integer")
    return int(value)


def _parse_range_header(header: str, total_size: int) -> tuple[int, int]:
    unit, separator, spec = header.partition("=")
    if not separator or unit.strip().lower() != "bytes":
        raise ValueError("unsupported range unit")
    spec = spec.strip()
    if not spec or "," in spec or total_size <= 0:
        raise ValueError("unsupported range")
    start_text, dash, end_text = spec.partition("-")
    if not dash:
        raise ValueError("invalid range")
    if not start_text:
        suffix_length = _parse_non_negative_int(end_text)
        if suffix_length <= 0:
            raise ValueError("invalid suffix range")
        start = max(total_size - suffix_length, 0)
        return start, total_size - 1
    start = _parse_non_negative_int(start_text)
    if start >= total_size:
        raise ValueError("range start beyond content")
    if not end_text:
        end = total_size - 1
    else:
        end = _parse_non_negative_int(end_text)
        if end < start:
            raise ValueError("range end before start")
        end = min(end, total_size - 1)
    return start, end


def _stream_blob(
    *,
    request: Request,
    blob_store: BlobStore,
    key: str,
    media_type: str,
    not_found_message: str,
    details: dict[str, Any],
) -> Response:
    handle = _open_blob(
        blob_store,
        key,
        not_found_message=not_found_message,
        details=details,
    )
    try:
        handle.seek(0, 2)
        total_size = handle.tell()
        handle.seek(0)
        etag = f'"{key}"'
        if _etag_matches(request.headers.get("if-none-match"), etag):
            handle.close()
            return Response(
                status_code=304,
                headers={"ETag": etag, "Accept-Ranges": "bytes"},
            )

        range_header = request.headers.get("range")
        if not _if_range_allows_partial(request.headers.get("if-range"), etag):
            range_header = None
        if range_header is None:
            status_code = 200
            length = total_size
            headers = {
                "ETag": etag,
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
            }
        else:
            try:
                start, end = _parse_range_header(range_header, total_size)
            except ValueError as exc:
                raise ApiError(
                    416,
                    "range_not_satisfiable",
                    "Requested range is not satisfiable",
                    {"size": total_size},
                    headers={
                        "Content-Range": f"bytes */{total_size}",
                        "Accept-Ranges": "bytes",
                        "ETag": etag,
                    },
                ) from exc
            length = end - start + 1
            status_code = 206
            handle.seek(start)
            headers = {
                "ETag": etag,
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
                "Content-Range": f"bytes {start}-{end}/{total_size}",
            }
    except BaseException:
        handle.close()
        raise

    if request.method == "HEAD":
        handle.close()
        return Response(
            status_code=status_code,
            media_type=media_type,
            headers=headers,
        )

    def _iter_bytes() -> Iterator[bytes]:
        remaining = length
        try:
            while remaining > 0:
                chunk = handle.read(min(STREAM_CHUNK_SIZE, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk
        finally:
            handle.close()

    return StreamingResponse(
        _iter_bytes(),
        status_code=status_code,
        media_type=media_type,
        headers=headers,
    )


@router.get(
    "/papers/{paper_id}/outline",
    response_model=PaperOutlineResponse,
    summary="Get a paper's ordered outline",
    responses={404: {"model": ErrorResponse}},
)
def get_paper_outline(
    paper_id: str,
    repository: Annotated[ContentRepositoryProtocol, Depends(get_content_repository)],
) -> PaperOutlineResponse:
    outline = repository.get_outline(paper_id)
    if outline is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    return _outline_response(outline)


@router.get(
    "/sections/{section_id}",
    response_model=SectionResponse,
    summary="Get a section with reconstructed text and chunk spans",
    responses={404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_section(
    section_id: str,
    repository: Annotated[ContentRepositoryProtocol, Depends(get_content_repository)],
) -> SectionResponse:
    section = repository.get_section(section_id)
    if section is None:
        raise ApiError(404, "not_found", "Section not found", {"id": section_id})
    return _section_response(section)


@router.get(
    "/figures/{figure_id}",
    response_model=FigureResponse,
    summary="Get figure metadata and image URL",
    responses={404: {"model": ErrorResponse}},
)
def get_figure(
    figure_id: str,
    repository: Annotated[ContentRepositoryProtocol, Depends(get_content_repository)],
) -> FigureResponse:
    figure = repository.get_figure(figure_id)
    if figure is None:
        raise ApiError(404, "not_found", "Figure not found", {"id": figure_id})
    return _figure_response(figure)


@router.get(
    "/figures/{figure_id}/image",
    summary="Stream a figure crop from the blob store",
    responses={
        200: {"content": {FIGURE_IMAGE_MEDIA_TYPE: {}}, "description": "Figure crop image"},
        206: {"content": {FIGURE_IMAGE_MEDIA_TYPE: {}}, "description": "Partial figure crop"},
        404: {"model": ErrorResponse},
        416: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
    },
)
def get_figure_image(
    figure_id: str,
    request: Request,
    repository: Annotated[ContentRepositoryProtocol, Depends(get_content_repository)],
    blob_store: Annotated[BlobStore, Depends(get_blob_store)],
) -> Response:
    figure = repository.get_figure(figure_id)
    if figure is None:
        raise ApiError(404, "not_found", "Figure not found", {"id": figure_id})
    if figure.image_blob is None:
        raise ApiError(
            404,
            "not_found",
            "Figure image not available",
            {"figure_id": figure_id},
        )
    return _stream_blob(
        request=request,
        blob_store=blob_store,
        key=figure.image_blob,
        media_type=FIGURE_IMAGE_MEDIA_TYPE,
        not_found_message="Figure image not found",
        details={"figure_id": figure_id},
    )


@router.get(
    "/papers/{paper_id}/pdf",
    summary="Stream a paper's PDF from the blob store",
    responses={
        200: {"content": {PDF_MEDIA_TYPE: {}}, "description": "PDF document"},
        206: {"content": {PDF_MEDIA_TYPE: {}}, "description": "Partial PDF document"},
        404: {"model": ErrorResponse},
        416: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
    },
)
def get_paper_pdf(
    paper_id: str,
    request: Request,
    papers: Annotated[PaperRepositoryProtocol, Depends(get_papers_repository)],
    blob_store: Annotated[BlobStore, Depends(get_blob_store)],
) -> Response:
    paper = papers.get(paper_id)
    if paper is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    if paper.pdf_blob is None:
        raise ApiError(
            404,
            "not_found",
            "PDF not available",
            {"paper_id": paper_id},
        )
    return _stream_blob(
        request=request,
        blob_store=blob_store,
        key=paper.pdf_blob,
        media_type=PDF_MEDIA_TYPE,
        not_found_message="PDF not found",
        details={"paper_id": paper_id},
    )


@router.get(
    "/papers/{paper_id}/references",
    response_model=CitationListResponse,
    summary="List papers referenced by this paper",
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def list_references(
    paper_id: str,
    repository: Annotated[ContentRepositoryProtocol, Depends(get_content_repository)],
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CitationListResponse:
    page = repository.list_references(paper_id, limit=limit, offset=offset)
    if page is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    return _citation_list_response(page)


@router.get(
    "/papers/{paper_id}/citations",
    response_model=CitationListResponse,
    summary="List papers citing this paper",
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def list_citations(
    paper_id: str,
    repository: Annotated[ContentRepositoryProtocol, Depends(get_content_repository)],
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CitationListResponse:
    page = repository.list_citations(paper_id, limit=limit, offset=offset)
    if page is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    return _citation_list_response(page)
