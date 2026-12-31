"""Build the default ingestion worker handler from settings and graph/storage."""

from __future__ import annotations

from app.core.config import DEFAULT_INGEST_MAX_METADATA_BYTES, Settings
from app.graph.driver import GraphClient
from app.graph.papers import PaperRepositoryProtocol
from app.graph.structure import PaperStructureRepository
from app.ingest.handler import IngestionJobHandler, PdfParsingPipeline
from app.ingest.http import HttpClient, UrllibHttpClient
from app.ingest.parsing.factory import build_document_parsing_pipeline
from app.ingest.sources.resolve import SourceResolver
from app.ingest.structure.citations import ReferenceCitationResolver
from app.ingest.structure.mapping import (
    CitationResolver,
    PaperStructureWriter,
    chunking_config_from_settings,
)
from app.search.factory import build_embedding_service
from app.search.service import EmbeddingService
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
    parsing_pipeline: PdfParsingPipeline | None = None,
    structure_writer: PaperStructureWriter | None = None,
    citation_resolver: CitationResolver | None = None,
    embedding_service: EmbeddingService | None = None,
    graph_client: GraphClient | None = None,
) -> IngestionJobHandler:
    """Build the full ingestion job handler with configured external adapters."""

    resolved_http = http or UrllibHttpClient()
    resolved_parsing = parsing_pipeline or build_document_parsing_pipeline(
        settings=settings,
        blob_store=blob_store,
    )
    resolved_writer = structure_writer
    if resolved_writer is None and graph_client is not None:
        resolved_writer = PaperStructureRepository(graph_client)
    resolved_resolver = citation_resolver
    if resolved_resolver is None:
        resolved_resolver = ReferenceCitationResolver(papers_repository)
    resolved_embedding = embedding_service
    if resolved_embedding is None and graph_client is not None:
        resolved_embedding = build_embedding_service(
            settings,
            client=graph_client,
            blob_store=blob_store,
        )

    return IngestionJobHandler(
        papers_repository=papers_repository,
        blob_store=blob_store,
        job_service=job_service,
        http=resolved_http,
        source_resolver=source_resolver,
        parsing_pipeline=resolved_parsing,
        structure_writer=resolved_writer,
        citation_resolver=resolved_resolver,
        embedding_service=resolved_embedding,
        chunking_config=chunking_config_from_settings(settings),
        max_pdf_bytes=settings.ingest_max_pdf_bytes,
        max_metadata_bytes=getattr(
            settings,
            "ingest_max_metadata_bytes",
            DEFAULT_INGEST_MAX_METADATA_BYTES,
        ),
        timeout=settings.ingest_download_timeout_seconds,
    )
