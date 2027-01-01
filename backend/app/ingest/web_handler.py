"""Worker pipeline for a single web page: fetch, extract, structure, embed."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

from app.core.config import DEFAULT_CHUNK_OVERLAP_TOKENS, DEFAULT_CHUNK_TARGET_TOKENS
from app.graph.web_pages import WebPageRepositoryProtocol
from app.graph.web_structure import PageSectionInput, WebPageStructureWriter
from app.ingest.web.extract import EXTRACTOR_VERSION, EmptyContentError, extract_page
from app.ingest.web.fetch import WebFetcher, decode_html
from app.search.service import EmbeddingService
from app.storage.blobs import BlobStore
from app.workers.jobs import (
    JobRecord,
    JobService,
    PermanentJobError,
    classify_failure,
    failure_message,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WebIngestionConfig:
    timeout: float = 30.0
    max_page_bytes: int = 10 * 1024 * 1024
    chunk_target_tokens: int = DEFAULT_CHUNK_TARGET_TOKENS
    chunk_overlap_tokens: int = DEFAULT_CHUNK_OVERLAP_TOKENS


class WebPageJobHandler:
    def __init__(
        self,
        *,
        pages: WebPageRepositoryProtocol,
        structure_writer: WebPageStructureWriter,
        blob_store: BlobStore,
        job_service: JobService,
        fetcher: WebFetcher,
        embedding_service: EmbeddingService | None = None,
        config: WebIngestionConfig | None = None,
    ) -> None:
        self._pages = pages
        self._structure = structure_writer
        self._blobs = blob_store
        self._jobs = job_service
        self._fetcher = fetcher
        self._embeddings = embedding_service
        self._config = config or WebIngestionConfig()

    def __call__(self, job: JobRecord) -> None:
        page = self._pages.get(job.paper_id)
        if page is None:
            raise PermanentJobError(f"Web page not found: {job.paper_id}")
        stage = "fetch"
        content_complete = False
        try:
            self._jobs.update_stage(job.id, "fetch")
            self._pages.update_status(page.id, "fetching")
            response = self._fetcher.fetch(
                page.url,
                max_bytes=self._config.max_page_bytes,
                timeout=self._config.timeout,
            )
            html = decode_html(response.body, response.headers)

            stage = "extract"
            self._jobs.update_stage(job.id, "extract")
            self._pages.update_status(page.id, "extracting")
            extracted = extract_page(html, base_url=response.final_url)

            stage = "structure"
            self._jobs.update_stage(job.id, "structure")
            self._structure.replace_web_page_structure(
                page.id,
                [
                    PageSectionInput(
                        title=section.title,
                        level=section.level,
                        order=section.order,
                        text=section.text,
                    )
                    for section in extracted.sections
                ],
            )
            raw_blob = self._blobs.put_bytes(response.body)
            self._pages.record_fetch_success(
                page.id,
                title=extracted.title,
                description=extracted.description,
                site_name=extracted.site_name,
                author=extracted.author,
                published_at=extracted.published_at,
                final_url=response.final_url,
                canonical_url=extracted.canonical_url,
                language=extracted.language,
                raw_html_blob=raw_blob,
                content_hash=hashlib.sha256(response.body).hexdigest(),
                extractor_version=EXTRACTOR_VERSION,
            )
            content_complete = True

            stage = "embed"
            self._jobs.update_stage(job.id, "embed")
            self._pages.update_status(page.id, "embedding")
            if self._embeddings is not None:
                self._embeddings.embed_web_page_chunks(page.id)

            stage = "finalize"
            self._jobs.update_stage(job.id, "finalize")
            self._pages.update_status(page.id, "ready")
        except Exception as exc:  # noqa: BLE001
            message = failure_message(exc)
            self._pages.record_failure(page.id, message)
            if content_complete and stage in {"embed", "finalize"}:
                logger.warning("Web page %s embedding failed: %s", page.id, message)
                return
            if isinstance(exc, EmptyContentError):
                raise PermanentJobError(message) from exc
            if classify_failure(exc) == "permanent":
                raise PermanentJobError(message) from exc
            raise
