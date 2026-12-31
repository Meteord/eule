"""Parser-neutral document ingestion pipeline (ADR 0008).

The quality gate makes the primary/fallback decision. This pipeline invokes
the fallback parser only when the gate returns a :class:`FallbackDecision`,
then runs the shared PDF figure/asset extraction stage for both parser paths.
"""

from __future__ import annotations

from collections.abc import Callable

from app.ingest.parsing.assets import PdfFigureAssetExtractor
from app.ingest.parsing.models import FallbackDecision, ParsedDocument, ParseOutcome
from app.ingest.parsing.parser import DocumentParser
from app.ingest.parsing.quality import DocumentQualityGate
from app.storage.blobs import BlobStore


class DocumentParsingPipeline:
    """Run the quality gate, lazy fallback parser and shared asset extraction."""

    def __init__(
        self,
        *,
        blob_store: BlobStore,
        quality_gate: DocumentQualityGate,
        fallback_parser_factory: Callable[[], DocumentParser],
        asset_extractor: PdfFigureAssetExtractor | None = None,
    ) -> None:
        self._blob_store = blob_store
        self._quality_gate = quality_gate
        self._fallback_parser_factory = fallback_parser_factory
        self._fallback_parser: DocumentParser | None = None
        self._asset_extractor = asset_extractor

    def parse_stored_pdf(self, pdf_blob: str) -> ParsedDocument:
        """Read a stored PDF blob and return a normalized document with assets."""

        pdf_bytes = self._blob_store.read_bytes(pdf_blob)
        return self.parse_pdf(pdf_bytes)

    def parse_pdf(self, pdf_bytes: bytes) -> ParsedDocument:
        outcome: ParseOutcome = self._quality_gate.parse_pdf(pdf_bytes)
        if isinstance(outcome, FallbackDecision):
            if self._fallback_parser is None:
                self._fallback_parser = self._fallback_parser_factory()
            document = self._fallback_parser.parse(pdf_bytes)
        else:
            document = outcome
        if self._asset_extractor is not None:
            document = self._asset_extractor.extract(pdf_bytes, document)
        return document
