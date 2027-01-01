"""Worker-callable ingestion pipeline orchestration.

Runs one ingestion job through the stage sequence documented in ADR 0007 and
ADR 0008::

    resolve -> fetch -> parse -> structure -> embed -> finalize

Each stage is idempotent so a transient retry can safely re-run the sequence:
sources and metadata are re-resolved, PDFs and figure crops are
content-addressed in the blob store, structure is replaced transactionally, and
embeddings are rewritten through the vector store. Blobs are always written
before graph references point at them. Metadata-only identifier records skip
parse and structure and still finish as ``ready`` without a ``pdf_blob``.
"""

from __future__ import annotations

from typing import Any, Protocol

from app.core.config import (
    DEFAULT_INGEST_DOWNLOAD_TIMEOUT_SECONDS,
    DEFAULT_INGEST_MAX_METADATA_BYTES,
    DEFAULT_INGEST_MAX_PDF_BYTES,
)
from app.graph.papers import (
    PaperConflictError,
    PaperIdentityConflictError,
    PaperRecord,
    PaperRepositoryProtocol,
    PaperStatus,
    PaperUpsertInput,
    PendingMetadata,
    PendingSource,
    normalize_arxiv_id,
    normalize_doi,
    normalize_openalex_id,
)
from app.graph.structure import StructureTargetNotFoundError, StructureValidationError
from app.ingest.download import PdfDownloader
from app.ingest.http import HttpClient
from app.ingest.parsing.assets import PdfAssetError
from app.ingest.parsing.models import ParsedDocument, ParsedMetadata
from app.ingest.parsing.parser import (
    ParserConfigurationError,
    ParserInvalidOutputError,
    ParserTimeoutError,
    ParserTransportError,
)
from app.ingest.sources.base import PaperMetadata, SourceResolution
from app.ingest.sources.resolve import SourceResolver
from app.ingest.structure.chunking import ChunkingConfig
from app.ingest.structure.citations import ReferenceCitationResolver
from app.ingest.structure.mapping import (
    CitationResolver,
    PaperStructureWriter,
    write_parsed_document_structure,
)
from app.search.provider import EmbeddingError, EmbeddingTransientError
from app.search.service import EmbeddingService
from app.storage.blobs import BlobStore
from app.workers.jobs import (
    JobRecord,
    JobService,
    JobStage,
    PermanentJobError,
    TransientJobError,
    classify_failure,
    failure_message,
)

_PENDING_STATUS_ORDER: dict[PaperStatus, int] = {
    "queued": 0,
    "fetching": 1,
    "parsing": 2,
    "embedding": 3,
}


class PdfParsingPipeline(Protocol):
    """Stored-PDF parsing boundary consumed by the ingestion handler."""

    def parse_stored_pdf(self, pdf_blob: str) -> ParsedDocument: ...


class IngestionJobHandler:
    """Run resolve, fetch, parse, structure, embed and finalize for one job."""

    def __init__(
        self,
        *,
        papers_repository: PaperRepositoryProtocol,
        blob_store: BlobStore,
        job_service: JobService,
        http: HttpClient,
        source_resolver: SourceResolver | None = None,
        parsing_pipeline: PdfParsingPipeline | None = None,
        structure_writer: PaperStructureWriter | None = None,
        citation_resolver: CitationResolver | None = None,
        embedding_service: EmbeddingService | None = None,
        chunking_config: ChunkingConfig | None = None,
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
        self._parsing_pipeline = parsing_pipeline
        self._structure_writer = structure_writer
        self._citation_resolver = citation_resolver
        self._embedding_service = embedding_service
        self._chunking_config = chunking_config or ChunkingConfig()
        self._http = http
        self._max_metadata_bytes = max_metadata_bytes
        self._timeout = timeout

    def __call__(self, job: JobRecord) -> None:
        paper = self._papers.get(job.paper_id)
        if paper is None:
            raise PermanentJobError(f"Paper not found: {job.paper_id}")
        current = paper
        pending = paper.pending_source
        targeted = pending is not None
        stage: JobStage = "resolve"
        content_complete = False
        try:
            # resolve
            self._job_service.update_stage(job.id, stage)
            resolution = self._source_resolver.resolve(
                current,
                http=self._http,
                max_metadata_bytes=self._max_metadata_bytes,
                timeout=self._timeout,
            )
            pending_metadata = (
                _pending_metadata_to_metadata(pending.metadata) if pending is not None else None
            )
            pending_identifier = _pending_identifier_candidate(pending)
            if targeted:
                self._verify_identity(
                    current.id,
                    pending_metadata,
                    pending_identifier,
                    resolution.metadata,
                )
            else:
                current = self._apply_metadata(current, resolution.metadata)

            # fetch (or decide the source is metadata-only)
            stage = "fetch"
            pdf_blob = self._fetch(job, current, resolution, defer_commit=targeted)
            if pdf_blob is None:
                # Metadata-only paper: no PDF, parse or structure stage.
                if targeted and pending is not None:
                    current = self._commit_targeted(
                        current,
                        pending,
                        pending_metadata=pending_metadata,
                        resolved_metadata=resolution.metadata,
                        parsed_metadata=None,
                        pdf_blob=None,
                    )
                content_complete = True
                stage = "embed"
                self._embed(job, current.id)
                stage = "finalize"
                self._finalize(job, current.id)
                return

            # parse
            stage = "parse"
            self._job_service.update_stage(job.id, stage)
            if not targeted:
                self._advance_paper_status(current.id, "parsing")
            document = self._parse_pdf(pdf_blob)

            # structure
            stage = "structure"
            self._job_service.update_stage(job.id, stage)
            parsed_metadata = _parsed_metadata_to_metadata(document.metadata)
            if targeted and pending is not None:
                self._verify_identity(
                    current.id,
                    pending_metadata,
                    pending_identifier,
                    resolution.metadata,
                    parsed_metadata,
                )
                self._advance_paper_status(current.id, "parsing")
                self._write_structure(current.id, document)
                current = self._commit_targeted(
                    current,
                    pending,
                    pending_metadata=pending_metadata,
                    resolved_metadata=resolution.metadata,
                    parsed_metadata=parsed_metadata,
                    pdf_blob=pdf_blob,
                )
            else:
                current = self._apply_parsed_metadata(current, document.metadata)
                self._write_structure(current.id, document)
            content_complete = True

            # embed
            stage = "embed"
            self._embed(job, current.id)
            # finalize
            stage = "finalize"
            self._finalize(job, current.id)
        except Exception as exc:  # noqa: BLE001 - failures are classified and recorded
            if targeted and isinstance(exc, PaperIdentityConflictError):
                # Wrong source attachment: drop the pending request so retry cannot
                # repeat it, and leave the target untouched (stub stays a stub).
                restore_status = (
                    pending.previous_status
                    if pending is not None and pending.previous_status is not None
                    else paper.status
                )
                self._papers.clear_pending_source(current.id)
                if paper.status != restore_status:
                    self._papers.update_status(current.id, restore_status)
                raise PermanentJobError(str(exc)) from exc
            error = _translate_stage_error(stage, exc)
            self._record_failure(
                current.id,
                job,
                error,
                stage=stage,
                content_complete=content_complete,
            )
            if error is exc:
                raise
            raise error from exc

    def _verify_identity(self, paper_id: str, *candidates: PaperMetadata | None) -> None:
        values: dict[str, list[str]] = {"doi": [], "arxiv_id": [], "openalex_id": []}
        normalizers = {
            "doi": normalize_doi,
            "arxiv_id": normalize_arxiv_id,
            "openalex_id": normalize_openalex_id,
        }
        for metadata in candidates:
            if metadata is None:
                continue
            for identifier, normalizer in normalizers.items():
                value = normalizer(getattr(metadata, identifier))
                if value is not None and value not in values[identifier]:
                    values[identifier].append(value)
        conflicts: dict[str, str] = {}
        contradictions: dict[str, list[str]] = {}
        for identifier, candidate_values in values.items():
            if len(candidate_values) > 1:
                for value in candidate_values:
                    conflicts[f"{identifier}={value}"] = paper_id
                contradictions[identifier] = candidate_values
        if conflicts:
            raise PaperIdentityConflictError(
                paper_id,
                conflicts,
                contradictions=contradictions,
            )
        merged = {
            identifier: candidate_values[0]
            for identifier, candidate_values in values.items()
            if candidate_values
        }
        if merged:
            self._papers.verify_identity(
                paper_id,
                PaperUpsertInput(
                    doi=merged.get("doi"),
                    arxiv_id=merged.get("arxiv_id"),
                    openalex_id=merged.get("openalex_id"),
                ),
            )

    def _commit_targeted(
        self,
        paper: PaperRecord,
        pending: PendingSource,
        *,
        pending_metadata: PaperMetadata | None,
        resolved_metadata: PaperMetadata,
        parsed_metadata: PaperMetadata | None,
        pdf_blob: str | None,
    ) -> PaperRecord:
        merged = _merge_metadata(pending_metadata, resolved_metadata, parsed_metadata)
        updated = self._papers.complete_pending_ingest(
            paper.id,
            merged,
            source=pending.source,
            source_url=pending.value if pending.source == "url" else None,
            pdf_blob=pdf_blob,
        )
        if updated is None:
            raise PermanentJobError(f"Paper not found: {paper.id}")
        return updated

    def _apply_metadata(self, paper: PaperRecord, metadata: PaperMetadata) -> PaperRecord:
        if not metadata.has_metadata():
            return paper
        upsert = PaperUpsertInput(
            title=metadata.title,
            venue=metadata.venue,
            year=metadata.year,
            abstract=metadata.abstract,
            doi=metadata.doi,
            arxiv_id=metadata.arxiv_id,
            openalex_id=metadata.openalex_id,
        )
        updated = self._papers.apply_automatic_metadata(paper.id, upsert)
        if updated is None:
            raise PermanentJobError(f"Paper not found: {paper.id}")
        return updated

    def _apply_parsed_metadata(self, paper: PaperRecord, metadata: ParsedMetadata) -> PaperRecord:
        if not any(
            value is not None
            for value in (
                metadata.title,
                metadata.venue,
                metadata.year,
                metadata.abstract,
                metadata.doi,
                metadata.arxiv_id,
            )
        ):
            return paper
        upsert = PaperUpsertInput(
            title=metadata.title,
            venue=metadata.venue,
            year=metadata.year,
            abstract=metadata.abstract,
            doi=metadata.doi,
            arxiv_id=metadata.arxiv_id,
        )
        updated = self._papers.apply_automatic_metadata(paper.id, upsert)
        if updated is None:
            raise PermanentJobError(f"Paper not found: {paper.id}")
        return updated

    def _fetch(
        self,
        job: JobRecord,
        paper: PaperRecord,
        resolution: SourceResolution,
        *,
        defer_commit: bool = False,
    ) -> str | None:
        if resolution.pdf_url is not None:
            self._job_service.update_stage(job.id, "fetch")
            if not defer_commit:
                self._advance_paper_status(paper.id, "fetching")
            blob_key = self._downloader.download(resolution.pdf_url)
            if not defer_commit:
                self._papers.update_pdf_blob(paper.id, blob_key)
            return blob_key
        if resolution.pdf_blob is not None:
            self._job_service.update_stage(job.id, "fetch")
            if not defer_commit:
                self._advance_paper_status(paper.id, "fetching")
                if paper.pdf_blob != resolution.pdf_blob:
                    self._papers.update_pdf_blob(paper.id, resolution.pdf_blob)
            return resolution.pdf_blob
        if resolution.pdf_optional:
            if paper.pdf_blob is not None:
                # An identifier re-ingest can reuse a previously stored upload.
                self._job_service.update_stage(job.id, "fetch")
                if not defer_commit:
                    self._advance_paper_status(paper.id, "fetching")
                return paper.pdf_blob
            return None
        raise PermanentJobError("Ingestion source did not provide a PDF")

    def _parse_pdf(self, pdf_blob: str) -> ParsedDocument:
        if self._parsing_pipeline is None:
            raise PermanentJobError("Parsing pipeline is not configured")
        return self._parsing_pipeline.parse_stored_pdf(pdf_blob)

    def _write_structure(self, paper_id: str, document: ParsedDocument) -> None:
        if self._structure_writer is None:
            raise PermanentJobError("Structure writer is not configured")
        resolver = self._citation_resolver
        if resolver is None:
            resolver = ReferenceCitationResolver(self._papers)
        write_parsed_document_structure(
            self._structure_writer,
            paper_id,
            document,
            chunking=self._chunking_config,
            citation_resolver=resolver,
        )

    def _embed(self, job: JobRecord, paper_id: str) -> None:
        self._job_service.update_stage(job.id, "embed")
        self._advance_paper_status(paper_id, "embedding")
        if self._embedding_service is not None:
            self._embedding_service.embed_paper_content(paper_id)

    def _finalize(self, job: JobRecord, paper_id: str) -> None:
        self._job_service.update_stage(job.id, "finalize")
        self._papers.update_status(paper_id, "ready")

    def _advance_paper_status(self, paper_id: str, status: PaperStatus) -> PaperRecord | None:
        paper = self._papers.get(paper_id)
        if (
            paper is not None
            and paper.status in _PENDING_STATUS_ORDER
            and status in _PENDING_STATUS_ORDER
            and _PENDING_STATUS_ORDER[status] < _PENDING_STATUS_ORDER[paper.status]
        ):
            # Never regress the furthest stage reached during retries; clearing
            # the previous error reflects the new running attempt.
            return self._papers.update_status(paper_id, paper.status)
        return self._papers.update_status(paper_id, status)

    def _record_failure(
        self,
        paper_id: str,
        job: JobRecord,
        error: BaseException,
        *,
        stage: JobStage,
        content_complete: bool,
    ) -> None:
        message = failure_message(error)
        kind = classify_failure(error)
        retrying = kind == "transient" and job.attempt_count < job.max_attempts
        if retrying:
            paper = self._papers.get(paper_id)
            current_status = paper.status if paper is not None else "queued"
            if current_status not in _PENDING_STATUS_ORDER:
                current_status = "queued"
            self._papers.update_status(
                paper_id,
                current_status,
                ingest_error=message,
            )
            return
        if stage == "embed" and content_complete:
            # Structure and metadata are valid; missing vectors are repaired by
            # the embedding backfill job instead of marking the paper failed.
            self._papers.update_status(paper_id, "ready")
            return
        self._papers.update_status(paper_id, "failed", ingest_error=message)


def _pending_metadata_to_metadata(metadata: PendingMetadata | None) -> PaperMetadata | None:
    if metadata is None:
        return None
    converted = PaperMetadata(
        title=metadata.title,
        venue=metadata.venue,
        year=metadata.year,
        abstract=metadata.abstract,
        doi=metadata.doi,
        arxiv_id=metadata.arxiv_id,
        openalex_id=metadata.openalex_id,
    )
    return converted if converted.has_metadata() else None


def _pending_identifier_candidate(pending: PendingSource | None) -> PaperMetadata | None:
    if (
        pending is None
        or pending.source != "identifier"
        or pending.identifier_kind is None
        or pending.value is None
    ):
        return None
    return PaperMetadata(**{pending.identifier_kind: pending.value})


def _parsed_metadata_to_metadata(metadata: ParsedMetadata) -> PaperMetadata:
    return PaperMetadata(
        title=metadata.title,
        venue=metadata.venue,
        year=metadata.year,
        abstract=metadata.abstract,
        doi=metadata.doi,
        arxiv_id=metadata.arxiv_id,
        openalex_id=None,
    )


def _merge_metadata(*candidates: PaperMetadata | None) -> PaperUpsertInput:
    def pick(attribute: str) -> Any:
        for metadata in reversed(candidates):
            if metadata is None:
                continue
            value = getattr(metadata, attribute)
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value
        return None

    return PaperUpsertInput(
        title=pick("title"),
        venue=pick("venue"),
        year=pick("year"),
        abstract=pick("abstract"),
        doi=pick("doi"),
        arxiv_id=pick("arxiv_id"),
        openalex_id=pick("openalex_id"),
    )


def _translate_stage_error(stage: JobStage, exc: BaseException) -> BaseException:
    """Map stage-specific exceptions into job retry classification."""

    if isinstance(exc, (PermanentJobError, TransientJobError)):
        return exc
    if isinstance(exc, PaperConflictError):
        return PermanentJobError(str(exc))
    if stage == "parse":
        if isinstance(
            exc,
            (ParserConfigurationError, ParserInvalidOutputError, PdfAssetError),
        ):
            return PermanentJobError(str(exc))
        if isinstance(exc, (ParserTimeoutError, ParserTransportError)):
            return TransientJobError(str(exc))
    if stage == "structure" and isinstance(
        exc,
        (StructureValidationError, StructureTargetNotFoundError),
    ):
        return PermanentJobError(str(exc))
    if stage == "embed":
        if isinstance(exc, EmbeddingTransientError):
            return TransientJobError(str(exc))
        if isinstance(exc, EmbeddingError):
            return PermanentJobError(str(exc))
    return exc
