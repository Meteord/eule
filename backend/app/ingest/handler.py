"""Worker-callable source resolution and fetch handler for ingestion jobs.

This issue (source intake and resolution) implements the resolve/fetch/finalize
part of the ingestion job contract. Parsing, structure and embeddings remain
out of scope for later pipeline stages; papers with a PDF are left at
``fetching`` (the furthest completed stage) rather than pretending to be ready,
while identifier records with no open-access PDF are finalized as ``ready``
with metadata only and no ``pdf_blob`` (issue #31 decision).
"""

from __future__ import annotations

from app.core.config import (
    DEFAULT_INGEST_DOWNLOAD_TIMEOUT_SECONDS,
    DEFAULT_INGEST_MAX_METADATA_BYTES,
    DEFAULT_INGEST_MAX_PDF_BYTES,
)
from app.graph.papers import (
    PaperConflictError,
    PaperRecord,
    PaperRepositoryProtocol,
    PaperUpsertInput,
)
from app.ingest.download import PdfDownloader
from app.ingest.http import HttpClient
from app.ingest.sources.base import PaperMetadata, SourceResolution
from app.ingest.sources.resolve import SourceResolver
from app.storage.blobs import BlobStore
from app.workers.jobs import (
    JobRecord,
    JobService,
    PermanentJobError,
    classify_failure,
    failure_message,
)


class IngestionJobHandler:
    """Resolve source metadata, fetch the PDF and update the graph status."""

    def __init__(
        self,
        *,
        papers_repository: PaperRepositoryProtocol,
        blob_store: BlobStore,
        job_service: JobService,
        http: HttpClient,
        source_resolver: SourceResolver | None = None,
        max_pdf_bytes: int = DEFAULT_INGEST_MAX_PDF_BYTES,
        max_metadata_bytes: int = DEFAULT_INGEST_MAX_METADATA_BYTES,
        timeout: float = DEFAULT_INGEST_DOWNLOAD_TIMEOUT_SECONDS,
    ) -> None:
        self._papers = papers_repository
        self._job_service = job_service
        self._source_resolver = source_resolver or SourceResolver()
        self._downloader = PdfDownloader(
            blob_store=blob_store,
            http=http,
            max_pdf_bytes=max_pdf_bytes,
            timeout=timeout,
        )
        self._http = http
        self._max_metadata_bytes = max_metadata_bytes
        self._timeout = timeout

    def __call__(self, job: JobRecord) -> None:
        paper = self._papers.get(job.paper_id)
        if paper is None:
            raise PermanentJobError(f"Paper not found: {job.paper_id}")
        current = paper
        try:
            self._job_service.update_stage(job.id, "resolve")
            resolution = self._source_resolver.resolve(
                paper,
                http=self._http,
                max_metadata_bytes=self._max_metadata_bytes,
                timeout=self._timeout,
            )
            current = self._apply_metadata(paper, resolution.metadata)
            self._fetch_or_finalize(job, current, resolution)
        except PaperConflictError as exc:
            error = PermanentJobError(str(exc))
            self._record_failure(current.id, job, error)
            raise error from exc
        except Exception as exc:
            self._record_failure(current.id, job, exc)
            raise

    def _apply_metadata(self, paper: PaperRecord, metadata: PaperMetadata) -> PaperRecord:
        if not metadata.has_metadata():
            return paper
        upsert = PaperUpsertInput(
            title=metadata.title,
            venue=metadata.venue,
            year=metadata.year,
            abstract=metadata.abstract,
            doi=metadata.doi or paper.doi,
            arxiv_id=metadata.arxiv_id or paper.arxiv_id,
            openalex_id=metadata.openalex_id or paper.openalex_id,
            zotero_key=paper.zotero_key,
        )
        result = self._papers.upsert(upsert)
        return result.paper

    def _fetch_or_finalize(
        self,
        job: JobRecord,
        paper: PaperRecord,
        resolution: SourceResolution,
    ) -> None:
        if resolution.pdf_url is not None:
            self._job_service.update_stage(job.id, "fetch")
            self._papers.update_status(paper.id, "fetching")
            blob_key = self._downloader.download(resolution.pdf_url)
            self._papers.update_pdf_blob(paper.id, blob_key)
            return
        if resolution.pdf_blob is not None:
            self._job_service.update_stage(job.id, "fetch")
            self._papers.update_status(paper.id, "fetching")
            return
        if resolution.pdf_optional:
            self._job_service.update_stage(job.id, "finalize")
            self._papers.update_status(paper.id, "ready")
            return
        raise PermanentJobError("Ingestion source did not provide a PDF")

    def _record_failure(self, paper_id: str, job: JobRecord, error: BaseException) -> None:
        message = failure_message(error)
        kind = classify_failure(error)
        retrying = kind == "transient" and job.attempt_count < job.max_attempts
        if retrying:
            paper = self._papers.get(paper_id)
            current_status = paper.status if paper is not None else "queued"
            if current_status not in ("queued", "fetching"):
                current_status = "queued"
            self._papers.update_status(
                paper_id,
                current_status,
                ingest_error=message,
            )
            return
        self._papers.update_status(paper_id, "failed", ingest_error=message)
