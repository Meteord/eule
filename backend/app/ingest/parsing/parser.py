"""Parser boundary shared by GROBID and later fallback implementations.

Every implementation turns PDF bytes into a :class:`ParsedDocument` or raises
one of the typed parser errors. Callers (notably the quality gate) never see
parser-specific TEI or HTTP exceptions.
"""

from __future__ import annotations

from typing import Protocol

from app.ingest.parsing.models import ParsedDocument, ParserName


class DocumentParserError(Exception):
    """Base error for controlled parser failures."""


class ParserTimeoutError(DocumentParserError):
    """The parser service did not answer within its configured timeout."""


class ParserTransportError(DocumentParserError):
    """The parser service could not be reached or returned an HTTP error."""


class ParserInvalidOutputError(DocumentParserError):
    """The parser returned malformed, incomplete or oversized output."""


class ParserConfigurationError(DocumentParserError):
    """A required parser service is not configured for this parse path."""


class DocumentParser(Protocol):
    """Parser-neutral interface consumed by the quality gate."""

    name: ParserName

    def parse(self, pdf_bytes: bytes) -> ParsedDocument: ...
