"""Configurable PDF parsing quality gate (ADR 0008).

The gate reads a stored PDF, checks its local text layer, invokes the primary
parser and returns either a usable :class:`ParsedDocument` or a typed
:class:`FallbackDecision` with a specific reason. It knows nothing about TEI or
GROBID-specific details: parser failures arrive through the parser boundary.
"""

from __future__ import annotations

from app.ingest.parsing.models import (
    FallbackDecision,
    FallbackReason,
    ParsedDocument,
    ParseOutcome,
)
from app.ingest.parsing.parser import (
    DocumentParser,
    ParserInvalidOutputError,
    ParserTimeoutError,
    ParserTransportError,
)
from app.ingest.parsing.pdf_text import (
    PdfTextLayerError,
    PdfTextLayerExtractor,
    PyMuPdfTextLayerExtractor,
    count_text_tokens,
)
from app.storage.blobs import BlobStore


def document_body_token_count(document: ParsedDocument) -> int:
    """Count body-text tokens, excluding abstract and reference sections."""

    total = 0
    for section in document.sections:
        if section.kind in {"abstract", "references"}:
            continue
        total += count_text_tokens(section.text)
    return total


class DocumentQualityGate:
    """Turn a stored PDF into a normalized document or a fallback decision."""

    def __init__(
        self,
        *,
        blob_store: BlobStore,
        parser: DocumentParser,
        min_text_tokens: int,
        min_pdf_text_tokens: int,
        pdf_text_extractor: PdfTextLayerExtractor | None = None,
    ) -> None:
        if isinstance(min_text_tokens, bool) or min_text_tokens < 1:
            raise ValueError("min_text_tokens must be a positive integer")
        if isinstance(min_pdf_text_tokens, bool) or min_pdf_text_tokens < 1:
            raise ValueError("min_pdf_text_tokens must be a positive integer")
        self._blob_store = blob_store
        self._parser = parser
        self._min_text_tokens = min_text_tokens
        self._min_pdf_text_tokens = min_pdf_text_tokens
        self._pdf_text_extractor = pdf_text_extractor or PyMuPdfTextLayerExtractor()

    def parse_stored_pdf(self, pdf_blob: str) -> ParseOutcome:
        """Parse a content-addressed PDF blob into a document or fallback."""

        pdf_bytes = self._blob_store.read_bytes(pdf_blob)
        return self.parse_pdf(pdf_bytes)

    def parse_pdf(self, pdf_bytes: bytes) -> ParseOutcome:
        """Apply the quality gate to PDF bytes."""

        try:
            layer = self._pdf_text_extractor.extract(pdf_bytes)
        except PdfTextLayerError as exc:
            return self._fallback("pdf_unreadable", str(exc))
        if layer.token_count < self._min_pdf_text_tokens:
            return self._fallback(
                "no_pdf_text_layer",
                (
                    f"PDF text layer has {layer.token_count} tokens "
                    f"(minimum {self._min_pdf_text_tokens})"
                ),
            )

        try:
            document = self._parser.parse(pdf_bytes)
        except ParserTimeoutError as exc:
            return self._fallback("timeout", str(exc))
        except ParserTransportError as exc:
            return self._fallback("transport_error", str(exc))
        except ParserInvalidOutputError as exc:
            return self._fallback("invalid_output", str(exc))

        body_tokens = document_body_token_count(document)
        if body_tokens == 0:
            return self._fallback(
                "missing_body_text",
                "Parsed document contains no body text outside abstract and references",
            )
        if body_tokens < self._min_text_tokens:
            return self._fallback(
                "short_body_text",
                (f"Parsed body text has {body_tokens} tokens (minimum {self._min_text_tokens})"),
            )
        return document

    def _fallback(self, reason: FallbackReason, detail: str) -> FallbackDecision:
        return FallbackDecision(
            reason=reason,
            detail=detail,
            parser=self._parser.name,
        )
