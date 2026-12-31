"""Build the configured parser and quality gate from application settings."""

from __future__ import annotations

from app.core.config import Settings
from app.ingest.parsing.grobid import (
    GrobidClient,
    GrobidParser,
    GrobidTransport,
    UrllibGrobidTransport,
)
from app.ingest.parsing.pdf_text import PdfTextLayerExtractor
from app.ingest.parsing.quality import DocumentQualityGate
from app.storage.blobs import BlobStore


def build_document_quality_gate(
    *,
    settings: Settings,
    blob_store: BlobStore,
    transport: GrobidTransport | None = None,
    pdf_text_extractor: PdfTextLayerExtractor | None = None,
) -> DocumentQualityGate:
    """Construct the GROBID parser and quality gate from ``EULE_*`` settings."""

    client = GrobidClient(
        base_url=settings.grobid_url,
        transport=transport or UrllibGrobidTransport(),
        timeout=settings.grobid_timeout_seconds,
        max_response_bytes=settings.grobid_max_response_bytes,
    )
    return DocumentQualityGate(
        blob_store=blob_store,
        parser=GrobidParser(client),
        min_text_tokens=settings.ingest_min_text_tokens,
        min_pdf_text_tokens=settings.ingest_min_pdf_text_tokens,
        pdf_text_extractor=pdf_text_extractor,
    )
