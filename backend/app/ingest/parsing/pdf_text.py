"""Local PDF text-layer inspection using PyMuPDF (ADR 0008).

The quality gate checks the PDF's embedded text layer before asking GROBID to
parse it. Scanned PDFs without a usable text layer go straight to the fallback
decision, and corrupt/unreadable files are reported as controlled failures.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import pymupdf


class PdfTextLayerError(ValueError):
    """The PDF could not be opened or its text layer could not be read."""


@dataclass(frozen=True, slots=True)
class PdfTextLayer:
    """Text-layer summary extracted locally from a PDF."""

    page_count: int
    text: str
    token_count: int


class PdfTextLayerExtractor(Protocol):
    """Interface for the local text-layer check, injectable in tests."""

    def extract(self, pdf_bytes: bytes) -> PdfTextLayer: ...


def count_text_tokens(text: str) -> int:
    """Count whitespace-delimited tokens (the pipeline's text threshold unit)."""

    if not isinstance(text, str):
        raise TypeError("text must be a string")
    return len(text.split())


class PyMuPdfTextLayerExtractor:
    """Read the text layer of a PDF with PyMuPDF."""

    def extract(self, pdf_bytes: bytes) -> PdfTextLayer:
        if not isinstance(pdf_bytes, (bytes, bytearray, memoryview)):
            raise TypeError("pdf_bytes must be bytes-like")
        data = bytes(pdf_bytes)
        if not data:
            raise PdfTextLayerError("PDF is empty")
        try:
            with pymupdf.open(stream=data, filetype="pdf") as document:
                page_count = document.page_count
                pages = [page.get_text("text") for page in document]
        except Exception as exc:  # noqa: BLE001 - PyMuPDF raises RuntimeError/ValueError subtypes
            raise PdfTextLayerError(f"Could not read PDF text layer: {exc}") from exc
        text = "\n".join(pages).strip()
        return PdfTextLayer(
            page_count=page_count,
            text=text,
            token_count=count_text_tokens(text),
        )
