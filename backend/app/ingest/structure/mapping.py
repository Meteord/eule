"""Map parser-neutral :class:`ParsedDocument` values to :class:`PaperStructure`.

This stage owns the structural mapping only: ordered authors, normalized
sections with structure-aware overlapping chunks, figures with their asset
fields and the resolved citation inputs. Citation resolution itself is a hook
implemented in a later pipeline stage; the writer is called exactly once with
the complete structure so sections, chunks, figures and citations change in one
transaction.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from app.core.config import Settings
from app.graph.structure import (
    AuthorInput,
    CitationInput,
    FigureInput,
    PaperStructure,
    SectionInput,
    WebCitationInput,
    normalize_paper_structure,
)
from app.ingest.parsing.models import SECTION_KINDS, ParsedDocument, SectionKind
from app.ingest.parsing.sections import collapse_text, infer_section_kind
from app.ingest.structure.chunking import ChunkingConfig, chunk_section_text

_FALLBACK_SECTION_TITLE = "Body"


class CitationResolver(Protocol):
    """Hook that turns parsed references into resolved citation inputs (issue #35)."""

    def resolve_citations(
        self,
        paper_id: str,
        document: ParsedDocument,
    ) -> Sequence[CitationInput]: ...


class PaperStructureWriter(Protocol):
    """Narrow writer interface used by the structure stage."""

    def replace_paper_structure(self, paper_id: str, structure: PaperStructure) -> None: ...


def _normalized_section_title(title: str) -> str:
    cleaned = collapse_text(title) if isinstance(title, str) else ""
    return cleaned or _FALLBACK_SECTION_TITLE


def _normalized_section_kind(kind: object, title: str) -> SectionKind:
    if isinstance(kind, str) and kind in SECTION_KINDS:
        return kind
    return infer_section_kind(title)


def _map_authors(document: ParsedDocument) -> tuple[AuthorInput, ...]:
    authors: list[AuthorInput] = []
    seen: set[tuple[str, str]] = set()
    for author in document.metadata.authors:
        name = collapse_text(author.name) if isinstance(author.name, str) else ""
        if not name:
            continue
        orcid = author.orcid.strip() if isinstance(author.orcid, str) else None
        key = (name.casefold(), (orcid or "").casefold())
        if key in seen:
            continue
        seen.add(key)
        authors.append(AuthorInput(name=name, orcid=orcid or None))
    return tuple(authors)


def _map_sections(
    document: ParsedDocument,
    chunking: ChunkingConfig,
) -> tuple[SectionInput, ...]:
    sections: list[SectionInput] = []
    for section in document.sections:
        title = _normalized_section_title(section.title)
        kind = _normalized_section_kind(section.kind, title)
        chunks = chunk_section_text(section.text, config=chunking)
        if not chunks:
            continue
        sections.append(
            SectionInput(
                kind=kind,
                title=title,
                order=section.order,
                chunks=chunks,
            )
        )
    return tuple(sections)


def _map_figures(document: ParsedDocument) -> tuple[FigureInput, ...]:
    return tuple(
        FigureInput(
            order=figure.order,
            label=figure.label,
            caption=figure.caption,
            ocr_text=figure.ocr_text,
            page=figure.page,
            bbox=figure.bbox,
            image_blob=figure.image_blob,
        )
        for figure in document.figures
    )


def map_parsed_document(
    document: ParsedDocument,
    *,
    chunking: ChunkingConfig | None = None,
    citations: Sequence[CitationInput] = (),
    web_citations: Sequence[WebCitationInput] = (),
) -> PaperStructure:
    """Map a parsed document to a validated, normalized paper structure."""

    if not isinstance(document, ParsedDocument):
        raise TypeError("document must be a ParsedDocument")
    chunking_config = chunking or ChunkingConfig()
    return normalize_paper_structure(
        PaperStructure(
            authors=_map_authors(document),
            sections=_map_sections(document, chunking_config),
            figures=_map_figures(document),
            citations=tuple(citations),
            web_citations=tuple(web_citations),
        )
    )


def build_paper_structure(
    paper_id: str,
    document: ParsedDocument,
    *,
    chunking: ChunkingConfig | None = None,
    citation_resolver: CitationResolver | None = None,
) -> PaperStructure:
    """Resolve citations through the hook, then map the document once."""

    citations: Sequence[CitationInput] = (
        citation_resolver.resolve_citations(paper_id, document)
        if citation_resolver is not None
        else ()
    )
    web_resolver = getattr(citation_resolver, "resolve_web_citations", None)
    web_citations: Sequence[WebCitationInput] = (
        web_resolver(paper_id, document) if callable(web_resolver) else ()
    )
    return map_parsed_document(
        document,
        chunking=chunking,
        citations=tuple(citations),
        web_citations=tuple(web_citations),
    )


def write_parsed_document_structure(
    writer: PaperStructureWriter,
    paper_id: str,
    document: ParsedDocument,
    *,
    chunking: ChunkingConfig | None = None,
    citation_resolver: CitationResolver | None = None,
) -> PaperStructure:
    """Resolve citations, map the document and replace the structure in one write."""

    structure = build_paper_structure(
        paper_id,
        document,
        chunking=chunking,
        citation_resolver=citation_resolver,
    )
    writer.replace_paper_structure(paper_id, structure)
    return structure


def chunking_config_from_settings(settings: Settings) -> ChunkingConfig:
    """Build chunking configuration from application settings."""

    return ChunkingConfig(
        target_tokens=settings.chunk_target_tokens,
        overlap_tokens=settings.chunk_overlap_tokens,
    )
