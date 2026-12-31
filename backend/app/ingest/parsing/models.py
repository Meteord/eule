"""Parser-neutral document contract for the ingestion pipeline (ADR 0008).

Downstream stages consume :class:`ParsedDocument` values only. Parser-specific
formats (GROBID TEI, OCR Markdown) stay behind the parser boundary in
:mod:`app.ingest.parsing.parser`; nothing below this module may depend on TEI
or on which parser produced a document.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

SectionKind = Literal[
    "abstract",
    "introduction",
    "methods",
    "results",
    "discussion",
    "references",
    "other",
]

SECTION_KINDS: tuple[SectionKind, ...] = (
    "abstract",
    "introduction",
    "methods",
    "results",
    "discussion",
    "references",
    "other",
)

ParserName = Literal["grobid", "mistral_ocr"]

FallbackReason = Literal[
    "pdf_unreadable",
    "no_pdf_text_layer",
    "timeout",
    "transport_error",
    "invalid_output",
    "missing_body_text",
    "short_body_text",
]


@dataclass(frozen=True, slots=True)
class DocumentProvenance:
    """Which parser produced a document and, when known, its version."""

    parser: ParserName
    version: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedAuthor:
    """An author entry in document metadata, in document order."""

    name: str
    orcid: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedMetadata:
    """Scholarly metadata extracted from the document header."""

    title: str | None = None
    abstract: str | None = None
    authors: tuple[ParsedAuthor, ...] = ()
    venue: str | None = None
    year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedSection:
    """One ordered structural section with its clean body text."""

    kind: SectionKind
    title: str
    order: int
    text: str


@dataclass(frozen=True, slots=True)
class ParsedFigure:
    """A figure or table reference with caption, PDF location and optional asset.

    Parsers supply reference metadata (label, caption, page, bbox). The
    parser-neutral asset stage locates/crops the image region, stores the crop
    in the blob store and fills ``image_blob`` plus any region text it can
    extract as ``ocr_text``.
    """

    order: int
    label: str | None = None
    caption: str | None = None
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    ocr_text: str | None = None
    image_blob: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedReference:
    """A raw reference plus whatever structured fields the parser supplied.

    Reference resolution and stub creation happen in a later stage. Keeping
    both ``raw`` and the structured fields lets that stage apply identifier
    rules and fall back to raw text without depending on the parser format.
    """

    order: int
    raw: str
    title: str | None = None
    authors: tuple[str, ...] = ()
    year: int | None = None
    venue: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    url: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """One parser-neutral normalized document for ingestion."""

    metadata: ParsedMetadata = field(default_factory=ParsedMetadata)
    sections: tuple[ParsedSection, ...] = ()
    figures: tuple[ParsedFigure, ...] = ()
    references: tuple[ParsedReference, ...] = ()
    provenance: DocumentProvenance = field(
        default_factory=lambda: DocumentProvenance(parser="grobid")
    )


@dataclass(frozen=True, slots=True)
class FallbackDecision:
    """Typed quality-gate decision that the primary parser is not usable."""

    reason: FallbackReason
    detail: str
    parser: ParserName = "grobid"


ParseOutcome = ParsedDocument | FallbackDecision
