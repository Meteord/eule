"""Build the default ingestion worker handler from settings and graph/storage."""

from __future__ import annotations

from app.core.config import DEFAULT_INGEST_MAX_METADATA_BYTES, Settings
from app.graph.papers import PaperRepositoryProtocol
from app.ingest.handler import IngestionJobHandler
from app.ingest.http import HttpClient, UrllibHttpClient
from app.ingest.sources.resolve import SourceResolver
from app.storage.blobs import BlobStore
from app.workers.jobs import JobService


def build_ingestion_handler(
    *,
    settings: Settings,
    papers_repository: PaperRepositoryProtocol,
    blob_store: BlobStore,
    job_service: JobService,
    http: HttpClient | None = None,
    source_resolver: SourceResolver | None = None,
) -> IngestionJobHandler:
    return IngestionJobHandler(
        papers_repository=papers_repository,
        blob_store=blob_store,
        job_service=job_service,
        http=http or UrllibHttpClient(),
        source_resolver=source_resolver,
        max_pdf_bytes=settings.ingest_max_pdf_bytes,
        max_metadata_bytes=getattr(
            settings,
            "ingest_max_metadata_bytes",
            DEFAULT_INGEST_MAX_METADATA_BYTES,
        ),
        timeout=settings.ingest_download_timeout_seconds,
    )
