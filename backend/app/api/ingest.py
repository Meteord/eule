"""Ingestion intake endpoint: multipart PDF, direct URL and identifiers (ADR 0007)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.api.dependencies import (
    get_blob_store,
    get_identifier_lookup_http,
    get_identifier_lookup_provider,
    get_job_service,
    get_papers_repository,
)
from app.api.errors import ApiError, ErrorResponse, sanitized_validation_errors
from app.core.config import (
    DEFAULT_INGEST_DOWNLOAD_TIMEOUT_SECONDS,
    DEFAULT_INGEST_MAX_METADATA_BYTES,
    DEFAULT_INGEST_MAX_PDF_BYTES,
)
from app.graph.papers import (
    PaperRecord,
    PaperRepositoryProtocol,
    PaperStatus,
    PaperUpsertInput,
    PendingMetadata,
    PendingSource,
)
from app.ingest.http import HttpClient, validate_http_url
from app.ingest.identifiers import InvalidIdentifierError, parse_identifier
from app.ingest.lookup import (
    IdentifierLookupProvider,
    LookupCandidate,
    LookupProviderError,
    LookupQuery,
)
from app.ingest.sources.resolve import SOURCE_URL_EXTERNAL_ID
from app.ingest.validation import (
    DEFAULT_UPLOAD_CHUNK_SIZE,
    PdfTooLargeError,
    PdfValidationError,
    validated_pdf_chunks,
)
from app.storage.blobs import BlobStore
from app.workers.jobs import JobService

router = APIRouter(tags=["ingestion"])


class PaperIngestResponse(BaseModel):
    paper_id: str
    job_id: str
    status: PaperStatus


class PaperIngestOutcomeResponse(PaperIngestResponse):
    outcome: Literal["created", "continued"]


class IdentifierLookupCandidateResponse(BaseModel):
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None


class IdentifierLookupResponse(BaseModel):
    provider: str
    items: list[IdentifierLookupCandidateResponse]


class IngestJsonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["url", "identifier"]
    value: str = Field(min_length=1)

    @field_validator("value")
    @classmethod
    def _strip_value(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("value must not be blank")
        return stripped


class UploadMetadataRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str | None = None
    venue: str | None = None
    year: int | None = Field(default=None, ge=1, le=9999)
    abstract: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None

    @field_validator("title", "venue", "abstract", "doi", "arxiv_id", "openalex_id")
    @classmethod
    def _clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


def _validation_error(
    message: str,
    errors: list[dict[str, Any]] | None = None,
) -> ApiError:
    return ApiError(422, "validation_error", message, {"errors": errors or []})


def _json_validation_error(exc: ValidationError) -> ApiError:
    return ApiError(
        422,
        "validation_error",
        "Request validation failed",
        {"errors": jsonable_encoder(sanitized_validation_errors(exc.errors()))},
    )


def _upsert_and_enqueue(
    *,
    papers: PaperRepositoryProtocol,
    job_service: JobService,
    data: PaperUpsertInput,
    pdf_blob: str | None = None,
) -> PaperIngestOutcomeResponse:
    result = papers.upsert(data)
    paper = result.paper
    if pdf_blob is not None:
        updated = papers.update_pdf_blob(paper.id, pdf_blob)
        if updated is None:
            raise ApiError(500, "internal_error", "Paper disappeared during upload")
        paper = updated
    enqueued = job_service.enqueue_ingestion(paper.id)
    if enqueued.created:
        updated_paper = papers.update_status(paper.id, "queued")
        if updated_paper is not None:
            paper = updated_paper
    return PaperIngestOutcomeResponse(
        paper_id=paper.id,
        job_id=enqueued.job.id,
        status=paper.status,
        outcome="created" if result.created else "continued",
    )


def _ingest_identifier(
    raw_identifier: str,
    *,
    papers: PaperRepositoryProtocol,
    job_service: JobService,
) -> PaperIngestOutcomeResponse:
    try:
        parsed = parse_identifier(raw_identifier)
    except InvalidIdentifierError as exc:
        raise _validation_error(
            "Invalid identifier",
            [{"loc": ["body", "value"], "msg": str(exc), "type": "value_error"}],
        ) from exc
    if parsed.kind == "doi":
        data = PaperUpsertInput(doi=parsed.value, status="queued", source="identifier")
    elif parsed.kind == "arxiv_id":
        data = PaperUpsertInput(arxiv_id=parsed.value, status="queued", source="identifier")
    else:
        data = PaperUpsertInput(openalex_id=parsed.value, status="queued", source="identifier")
    return _upsert_and_enqueue(papers=papers, job_service=job_service, data=data)


def _ingest_url(
    raw_url: str,
    *,
    papers: PaperRepositoryProtocol,
    job_service: JobService,
) -> PaperIngestOutcomeResponse:
    try:
        url = validate_http_url(raw_url)
    except ValueError as exc:
        raise _validation_error(
            "Invalid URL",
            [{"loc": ["body", "value"], "msg": str(exc), "type": "value_error"}],
        ) from exc
    return _upsert_and_enqueue(
        papers=papers,
        job_service=job_service,
        data=PaperUpsertInput(
            external_ids={SOURCE_URL_EXTERNAL_ID: url},
            status="queued",
            source="url",
        ),
    )


async def _store_upload(
    upload: Any,
    *,
    blob_store: BlobStore,
    max_pdf_bytes: int,
) -> str:
    await upload.seek(0)

    def chunks():  # type: ignore[no-untyped-def]
        while True:
            chunk = upload.file.read(DEFAULT_UPLOAD_CHUNK_SIZE)
            if not chunk:
                break
            yield chunk

    try:
        return blob_store.put_stream(validated_pdf_chunks(chunks(), max_bytes=max_pdf_bytes))
    except PdfTooLargeError as exc:
        raise ApiError(
            413,
            "payload_too_large",
            str(exc),
            {"max_bytes": max_pdf_bytes},
        ) from exc
    except PdfValidationError as exc:
        raise _validation_error(
            "Invalid PDF upload",
            [{"loc": ["body", "file"], "msg": str(exc), "type": "value_error"}],
        ) from exc


def _form_upload_metadata(form: Any) -> UploadMetadataRequest:
    raw: dict[str, Any] = {}
    for field_name in (
        "title",
        "venue",
        "year",
        "abstract",
        "doi",
        "arxiv_id",
        "openalex_id",
    ):
        value = form.get(field_name)
        if isinstance(value, str) and value.strip():
            raw[field_name] = value.strip()
    try:
        return UploadMetadataRequest.model_validate(raw)
    except ValidationError as exc:
        raise _json_validation_error(exc) from exc


def _ensure_target_eligible(paper: PaperRecord, job_service: JobService) -> None:
    active = job_service.get_active_job(paper.id)
    if active is not None:
        raise ApiError(
            409,
            "active_job",
            "Paper already has an active ingestion job",
            {"paper_id": paper.id, "job_id": active.id},
        )
    if paper.status not in ("stub", "failed"):
        raise ApiError(
            409,
            "paper_not_eligible",
            "Only stub or failed papers can be targeted for ingestion",
            {
                "paper_id": paper.id,
                "status": paper.status,
                "allowed_statuses": ["stub", "failed"],
            },
        )


def _validated_identifier_pending(
    raw_identifier: str,
    *,
    papers: PaperRepositoryProtocol,
    target: PaperRecord,
) -> PendingSource:
    try:
        parsed = parse_identifier(raw_identifier)
    except InvalidIdentifierError as exc:
        raise _validation_error(
            "Invalid identifier",
            [{"loc": ["body", "value"], "msg": str(exc), "type": "value_error"}],
        ) from exc
    if parsed.kind == "doi":
        candidate = PaperUpsertInput(doi=parsed.value)
    elif parsed.kind == "arxiv_id":
        candidate = PaperUpsertInput(arxiv_id=parsed.value)
    else:
        candidate = PaperUpsertInput(openalex_id=parsed.value)
    papers.verify_identity(target.id, candidate)
    return PendingSource(
        source="identifier",
        value=parsed.value,
        identifier_kind=parsed.kind,
        previous_status=target.status,
    )


def _validated_url_pending(raw_url: str, *, target: PaperRecord) -> PendingSource:
    try:
        url = validate_http_url(raw_url)
    except ValueError as exc:
        raise _validation_error(
            "Invalid URL",
            [{"loc": ["body", "value"], "msg": str(exc), "type": "value_error"}],
        ) from exc
    return PendingSource(source="url", value=url, previous_status=target.status)


def _pending_metadata_from_upload(metadata: UploadMetadataRequest) -> PendingMetadata | None:
    pending = PendingMetadata(
        title=metadata.title,
        venue=metadata.venue,
        year=metadata.year,
        abstract=metadata.abstract,
        doi=metadata.doi,
        arxiv_id=metadata.arxiv_id,
        openalex_id=metadata.openalex_id,
    )
    return None if pending.is_empty() else pending


def _queue_targeted_ingest(
    *,
    paper: PaperRecord,
    pending_source: PendingSource,
    papers: PaperRepositoryProtocol,
    job_service: JobService,
) -> PaperIngestResponse:
    updated = papers.set_pending_source(paper.id, pending_source, status="queued")
    if updated is None:
        raise ApiError(500, "internal_error", "Paper disappeared during ingestion intake")
    enqueued = job_service.enqueue_ingestion(paper.id)
    if not enqueued.created:
        # Another intake created an active job concurrently. Restore the original
        # target state so the active job's pending source is never replaced.
        if paper.pending_source is not None:
            papers.set_pending_source(paper.id, paper.pending_source)
        else:
            papers.clear_pending_source(paper.id)
        papers.update_status(paper.id, paper.status, ingest_error=paper.ingest_error)
        raise ApiError(
            409,
            "active_job",
            "Paper already has an active ingestion job",
            {"paper_id": paper.id, "job_id": enqueued.job.id},
        )
    return PaperIngestResponse(
        paper_id=updated.id,
        job_id=enqueued.job.id,
        status=updated.status,
    )


@router.get(
    "/papers/{paper_id}/identifier-candidates",
    response_model=IdentifierLookupResponse,
    summary="Look up identifier candidates for a stub or failed paper",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
    },
)
def lookup_identifier_candidates(
    paper_id: str,
    request: Request,
    papers: Annotated[PaperRepositoryProtocol, Depends(get_papers_repository)],
    provider: Annotated[IdentifierLookupProvider, Depends(get_identifier_lookup_provider)],
    http: Annotated[HttpClient, Depends(get_identifier_lookup_http)],
) -> IdentifierLookupResponse:
    paper = papers.get(paper_id)
    if paper is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    if paper.doi or paper.arxiv_id or paper.openalex_id:
        raise ApiError(
            409,
            "identifier_present",
            "Paper already has a canonical identifier",
            {"paper_id": paper.id},
        )
    if paper.status not in ("stub", "failed"):
        raise ApiError(
            409,
            "paper_not_eligible",
            "Only stub or failed papers can be looked up",
            {
                "paper_id": paper.id,
                "status": paper.status,
                "allowed_statuses": ["stub", "failed"],
            },
        )
    title = (paper.title or "").strip()
    if not title:
        raise ApiError(
            422,
            "lookup_metadata_missing",
            "Add a title before looking up identifiers",
            {"paper_id": paper.id, "fields": ["title"]},
        )
    query = LookupQuery(
        title=title,
        authors=tuple(name for author in paper.authors if (name := author.name.strip())),
        year=paper.year,
    )
    settings = getattr(request.app.state, "settings", None)
    timeout = (
        settings.ingest_download_timeout_seconds
        if settings is not None
        else DEFAULT_INGEST_DOWNLOAD_TIMEOUT_SECONDS
    )
    max_metadata_bytes = (
        settings.ingest_max_metadata_bytes
        if settings is not None
        else DEFAULT_INGEST_MAX_METADATA_BYTES
    )
    try:
        candidates = provider.search(
            query,
            http=http,
            max_metadata_bytes=max_metadata_bytes,
            timeout=timeout,
        )
    except LookupProviderError as exc:
        raise ApiError(
            exc.status_code,
            exc.code,
            str(exc),
            {"provider": provider.name, "retryable": exc.retryable},
        ) from exc
    items = [candidate for candidate in candidates if candidate.has_identifier()]
    return IdentifierLookupResponse(
        provider=provider.name,
        items=[_lookup_candidate_response(candidate) for candidate in items],
    )


def _lookup_candidate_response(candidate: LookupCandidate) -> IdentifierLookupCandidateResponse:
    return IdentifierLookupCandidateResponse(
        title=candidate.title,
        authors=list(candidate.authors),
        year=candidate.year,
        venue=candidate.venue,
        doi=candidate.doi,
        arxiv_id=candidate.arxiv_id,
        openalex_id=candidate.openalex_id,
    )


@router.post(
    "/papers/{paper_id}/reingest",
    status_code=202,
    response_model=PaperIngestResponse,
    summary="Re-run ingestion for an existing paper",
    responses={404: {"model": ErrorResponse}},
)
def reingest_paper(
    paper_id: str,
    papers: Annotated[PaperRepositoryProtocol, Depends(get_papers_repository)],
    job_service: Annotated[JobService, Depends(get_job_service)],
) -> PaperIngestResponse:
    paper = papers.get(paper_id)
    if paper is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    enqueued = job_service.enqueue_ingestion(paper.id)
    if enqueued.created:
        updated = papers.update_status(paper.id, "queued")
        if updated is None:
            raise ApiError(500, "internal_error", "Paper disappeared during reingestion")
        paper = updated
    return PaperIngestResponse(
        paper_id=paper.id,
        job_id=enqueued.job.id,
        status=paper.status,
    )


@router.post(
    "/papers/{paper_id}/ingest",
    status_code=202,
    response_model=PaperIngestResponse,
    summary="Ingest a supplied source into an existing stub or failed paper",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {
                            "file": {"type": "string", "format": "binary"},
                            "title": {"type": "string"},
                            "venue": {"type": "string"},
                            "year": {"type": "integer"},
                            "abstract": {"type": "string"},
                            "doi": {"type": "string"},
                            "arxiv_id": {"type": "string"},
                            "openalex_id": {"type": "string"},
                        },
                    },
                },
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["source", "value"],
                        "additionalProperties": False,
                        "properties": {
                            "source": {"type": "string", "enum": ["url", "identifier"]},
                            "value": {"type": "string"},
                        },
                    }
                },
            },
        }
    },
)
async def ingest_paper_target(
    paper_id: str,
    request: Request,
    papers: Annotated[PaperRepositoryProtocol, Depends(get_papers_repository)],
    job_service: Annotated[JobService, Depends(get_job_service)],
    blob_store: Annotated[BlobStore, Depends(get_blob_store)],
) -> PaperIngestResponse:
    paper = papers.get(paper_id)
    if paper is None:
        raise ApiError(404, "not_found", "Paper not found", {"id": paper_id})
    _ensure_target_eligible(paper, job_service)
    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    settings = getattr(request.app.state, "settings", None)
    max_pdf_bytes = (
        settings.ingest_max_pdf_bytes if settings is not None else DEFAULT_INGEST_MAX_PDF_BYTES
    )

    if media_type == "application/json":
        try:
            payload = await request.json()
        except Exception as exc:  # noqa: BLE001 - malformed JSON is a client error
            raise _validation_error("Request body must be valid JSON") from exc
        try:
            parsed = IngestJsonRequest.model_validate(payload)
        except ValidationError as exc:
            raise _json_validation_error(exc) from exc
        if parsed.source == "url":
            pending = _validated_url_pending(parsed.value, target=paper)
        else:
            pending = _validated_identifier_pending(
                parsed.value,
                papers=papers,
                target=paper,
            )
        return _queue_targeted_ingest(
            paper=paper,
            pending_source=pending,
            papers=papers,
            job_service=job_service,
        )

    if media_type in ("multipart/form-data", "application/x-www-form-urlencoded"):
        try:
            form = await request.form()
        except Exception as exc:  # noqa: BLE001 - malformed form is a client error
            raise _validation_error("Request form data is invalid") from exc
        upload = form.get("file")
        if upload is None:
            upload = form.get("pdf")
        if upload is not None and hasattr(upload, "file") and hasattr(upload, "filename"):
            metadata = _form_upload_metadata(form)
            papers.verify_identity(
                paper.id,
                PaperUpsertInput(
                    title=metadata.title,
                    venue=metadata.venue,
                    year=metadata.year,
                    abstract=metadata.abstract,
                    doi=metadata.doi,
                    arxiv_id=metadata.arxiv_id,
                    openalex_id=metadata.openalex_id,
                ),
            )
            blob_key = await _store_upload(
                upload,
                blob_store=blob_store,
                max_pdf_bytes=max_pdf_bytes,
            )
            pending = PendingSource(
                source="upload",
                pdf_blob=blob_key,
                metadata=_pending_metadata_from_upload(metadata),
                previous_status=paper.status,
            )
            return _queue_targeted_ingest(
                paper=paper,
                pending_source=pending,
                papers=papers,
                job_service=job_service,
            )
        url_value = form.get("url")
        identifier_value = form.get("identifier")
        if isinstance(url_value, str) and url_value.strip():
            pending = _validated_url_pending(url_value, target=paper)
            return _queue_targeted_ingest(
                paper=paper,
                pending_source=pending,
                papers=papers,
                job_service=job_service,
            )
        if isinstance(identifier_value, str) and identifier_value.strip():
            pending = _validated_identifier_pending(
                identifier_value,
                papers=papers,
                target=paper,
            )
            return _queue_targeted_ingest(
                paper=paper,
                pending_source=pending,
                papers=papers,
                job_service=job_service,
            )
        source = form.get("source")
        value = form.get("value")
        if isinstance(source, str) and source in ("url", "identifier") and isinstance(value, str):
            pending = (
                _validated_url_pending(value, target=paper)
                if source == "url"
                else _validated_identifier_pending(value, papers=papers, target=paper)
            )
            return _queue_targeted_ingest(
                paper=paper,
                pending_source=pending,
                papers=papers,
                job_service=job_service,
            )
        raise _validation_error(
            "Provide a PDF file, a URL or an identifier",
            [
                {
                    "loc": ["body"],
                    "msg": "Provide multipart field 'file', 'url' or 'identifier'",
                    "type": "value_error",
                }
            ],
        )

    raise ApiError(
        415,
        "unsupported_media_type",
        "Use multipart/form-data for PDF uploads or application/json for URL/identifier requests",
    )


@router.post(
    "/papers/ingest",
    status_code=202,
    response_model=PaperIngestOutcomeResponse,
    summary="Create or reuse a paper and enqueue ingestion",
    responses={
        409: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {
                            "file": {"type": "string", "format": "binary"},
                            "title": {"type": "string"},
                            "venue": {"type": "string"},
                            "year": {"type": "integer"},
                            "abstract": {"type": "string"},
                            "doi": {"type": "string"},
                            "arxiv_id": {"type": "string"},
                            "openalex_id": {"type": "string"},
                        },
                    },
                },
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["source", "value"],
                        "additionalProperties": False,
                        "properties": {
                            "source": {"type": "string", "enum": ["url", "identifier"]},
                            "value": {"type": "string"},
                        },
                    }
                },
            },
        }
    },
)
async def ingest_paper(
    request: Request,
    papers: Annotated[PaperRepositoryProtocol, Depends(get_papers_repository)],
    job_service: Annotated[JobService, Depends(get_job_service)],
    blob_store: Annotated[BlobStore, Depends(get_blob_store)],
) -> PaperIngestOutcomeResponse:
    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    settings = getattr(request.app.state, "settings", None)
    max_pdf_bytes = (
        settings.ingest_max_pdf_bytes if settings is not None else DEFAULT_INGEST_MAX_PDF_BYTES
    )

    if media_type == "application/json":
        try:
            payload = await request.json()
        except Exception as exc:  # noqa: BLE001 - malformed JSON is a client error
            raise _validation_error("Request body must be valid JSON") from exc
        try:
            parsed = IngestJsonRequest.model_validate(payload)
        except ValidationError as exc:
            raise _json_validation_error(exc) from exc
        if parsed.source == "url":
            return _ingest_url(parsed.value, papers=papers, job_service=job_service)
        return _ingest_identifier(parsed.value, papers=papers, job_service=job_service)

    if media_type in ("multipart/form-data", "application/x-www-form-urlencoded"):
        try:
            form = await request.form()
        except Exception as exc:  # noqa: BLE001 - malformed form is a client error
            raise _validation_error("Request form data is invalid") from exc
        upload = form.get("file")
        if upload is None:
            upload = form.get("pdf")
        if upload is not None and hasattr(upload, "file") and hasattr(upload, "filename"):
            metadata = _form_upload_metadata(form)
            blob_key = await _store_upload(
                upload,
                blob_store=blob_store,
                max_pdf_bytes=max_pdf_bytes,
            )
            return _upsert_and_enqueue(
                papers=papers,
                job_service=job_service,
                data=PaperUpsertInput(
                    title=metadata.title,
                    venue=metadata.venue,
                    year=metadata.year,
                    abstract=metadata.abstract,
                    doi=metadata.doi,
                    arxiv_id=metadata.arxiv_id,
                    openalex_id=metadata.openalex_id,
                    status="queued",
                    source="upload",
                ),
                pdf_blob=blob_key,
            )
        url_value = form.get("url")
        identifier_value = form.get("identifier")
        if isinstance(url_value, str) and url_value.strip():
            return _ingest_url(url_value, papers=papers, job_service=job_service)
        if isinstance(identifier_value, str) and identifier_value.strip():
            return _ingest_identifier(
                identifier_value,
                papers=papers,
                job_service=job_service,
            )
        source = form.get("source")
        value = form.get("value")
        if isinstance(source, str) and source in ("url", "identifier") and isinstance(value, str):
            if source == "url":
                return _ingest_url(value, papers=papers, job_service=job_service)
            return _ingest_identifier(value, papers=papers, job_service=job_service)
        raise _validation_error(
            "Provide a PDF file, a URL or an identifier",
            [
                {
                    "loc": ["body"],
                    "msg": "Provide multipart field 'file', 'url' or 'identifier'",
                    "type": "value_error",
                }
            ],
        )

    raise ApiError(
        415,
        "unsupported_media_type",
        "Use multipart/form-data for PDF uploads or application/json for URL/identifier requests",
    )
