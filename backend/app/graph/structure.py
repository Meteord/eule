"""Derived paper structure writer: authors, sections, chunks, figures, citations.

The writer owns only parser-derived content for one paper (ADR 0004, ADR 0016).
It runs in a single transaction and never deletes notes, categories, ratings,
manual citations or manual metadata. Matching sections and figures keep their
UUIDs so attached notes stay anchored; notes attached to unmatched nodes are
moved to the paper with ``detached_from_*`` context before the old node is
deleted.

All Cypher is parameterized. Dynamic labels/property names come only from the
fixed mappings and tuples in this module.
"""

from __future__ import annotations

import math
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from app.graph.driver import GraphClient, GraphTransaction
from app.graph.papers import (
    PaperStubInput,
    create_paper_stub,
    normalize_openalex_id,
    normalize_paper_stub_input,
)

SectionKind = Literal[
    "abstract",
    "introduction",
    "methods",
    "results",
    "discussion",
    "references",
    "other",
]
CitationSource = Literal["parsed", "manual"]
DetachedFromType = Literal["section", "figure"]

SECTION_KINDS: tuple[SectionKind, ...] = (
    "abstract",
    "introduction",
    "methods",
    "results",
    "discussion",
    "references",
    "other",
)
CITATION_SOURCES: tuple[CitationSource, ...] = ("parsed", "manual")
DETACHED_FROM_TYPES: tuple[DetachedFromType, ...] = ("section", "figure")

DETACHED_SNAPSHOT_MAX_LENGTH = 200

_ORCID_PREFIXES = ("https://orcid.org/", "http://orcid.org/", "orcid:")
_FIGURE_OPTIONAL_FIELDS = ("label", "caption", "ocr_text", "page", "bbox", "image_blob")

_DETACH_SECTION_NOTES = """
MATCH (n:Note)-[r:PART_OF]->(s:Section {id: $old_id})
MATCH (p:Paper {id: $paper_id})
DELETE r
CREATE (n)-[:PART_OF]->(p)
SET n.detached_from_type = 'section',
    n.detached_from_id = $old_id,
    n.detached_from_label = $label,
    n.detached_from_snapshot = $snapshot
"""

_DETACH_FIGURE_NOTES = """
MATCH (n:Note)-[r:PART_OF]->(f:Figure {id: $old_id})
MATCH (p:Paper {id: $paper_id})
DELETE r
CREATE (n)-[:PART_OF]->(p)
SET n.detached_from_type = 'figure',
    n.detached_from_id = $old_id,
    n.detached_from_label = $label,
    n.detached_from_snapshot = $snapshot
"""


class StructureValidationError(ValueError):
    """Raised when a paper structure payload is malformed or internally inconsistent."""

    def __init__(self, message: str, details: Mapping[str, Any] | None = None) -> None:
        self.details = dict(details or {})
        super().__init__(message)


class StructureTargetNotFoundError(LookupError):
    """Raised when the target paper or a cited paper does not exist."""

    def __init__(
        self,
        target: str,
        target_id: str,
        *,
        missing_ids: Sequence[str] | None = None,
    ) -> None:
        self.target = target
        self.target_id = target_id
        details: dict[str, Any] = {"target": target, "id": target_id}
        if missing_ids:
            details["missing_ids"] = [str(item) for item in missing_ids]
        self.details = details
        label = "Paper" if target == "paper" else "Cited paper"
        super().__init__(f"{label} not found: {target_id}")


@dataclass(frozen=True, slots=True)
class AuthorInput:
    """Parser-agnostic author entry; list order defines ``AUTHORED.position``."""

    name: str
    orcid: str | None = None
    openalex_id: str | None = None


@dataclass(frozen=True, slots=True)
class ChunkInput:
    """A retrieval-sized passage inside one section.

    ``char_start`` and ``char_end`` are zero-based, end-exclusive character
    offsets into the section's normalized text; ``text`` is that exact slice.
    """

    text: str
    order: int
    token_count: int
    char_start: int
    char_end: int


@dataclass(frozen=True, slots=True)
class SectionInput:
    """A structural unit of a paper and its ordered chunks."""

    kind: SectionKind
    title: str
    order: int
    chunks: tuple[ChunkInput, ...] = ()


@dataclass(frozen=True, slots=True)
class FigureInput:
    """An extracted figure or table image and its metadata."""

    order: int
    label: str | None = None
    caption: str | None = None
    ocr_text: str | None = None
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    image_blob: str | None = None


@dataclass(frozen=True, slots=True)
class CitationInput:
    """A parsed citation reference to an existing paper or a planned stub.

    ``stub`` is set only for unresolved references: the structure transaction
    creates the stub ``Paper`` with ``paper_id`` if it does not exist yet, so a
    failed structure write leaves no stub or citation edge behind.
    """

    paper_id: str
    context: str | None = None
    stub: PaperStubInput | None = None


@dataclass(frozen=True, slots=True)
class WebPageCitationStub:
    """Metadata carried by a reference that cites an unfetched web page."""

    url: str
    title: str | None = None
    site_name: str | None = None
    author: str | None = None


@dataclass(frozen=True, slots=True)
class WebCitationInput:
    """A parsed citation whose target is a web page, resolved by exact URL."""

    page_id: str
    url: str
    context: str | None = None
    stub: WebPageCitationStub | None = None


@dataclass(frozen=True, slots=True)
class PaperStructure:
    """Typed, parser-agnostic derived structure for one paper."""

    authors: tuple[AuthorInput, ...] = ()
    sections: tuple[SectionInput, ...] = ()
    figures: tuple[FigureInput, ...] = ()
    citations: tuple[CitationInput, ...] = ()
    web_citations: tuple[WebCitationInput, ...] = ()


@dataclass(frozen=True, slots=True)
class _OldSection:
    id: str
    title: str | None
    kind: str | None
    order: int | None


@dataclass(frozen=True, slots=True)
class _OldFigure:
    id: str
    label: str | None
    caption: str | None
    ocr_text: str | None
    image_blob: str | None
    order: int | None


@dataclass(frozen=True, slots=True)
class _ExistingAuthor:
    id: str
    name: str
    orcid: str | None
    openalex_id: str | None


def _clean_optional_text(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise StructureValidationError(
            f"{field_name} must be a string", {"field": field_name, "value": value}
        )
    cleaned = value.strip()
    return cleaned or None


def _require_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise StructureValidationError(f"{field_name} must be a string", {"field": field_name})
    cleaned = value.strip()
    if not cleaned:
        raise StructureValidationError(f"{field_name} must not be blank", {"field": field_name})
    return cleaned


def _normalize_match_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    return " ".join(normalized.split()).casefold()


def normalize_section_key(kind: Any, title: Any) -> tuple[str, str]:
    """Normalize ``(kind, title)`` for section identity matching."""

    kind_text = kind.strip().casefold() if isinstance(kind, str) else ""
    title_text = _normalize_match_text(title) if isinstance(title, str) else ""
    return kind_text, title_text


def normalize_figure_label(label: Any) -> str | None:
    """Normalize a figure label for identity matching; unlabeled figures yield ``None``."""

    if not isinstance(label, str):
        return None
    normalized = _normalize_match_text(label)
    return normalized or None


def _normalize_orcid(value: Any) -> str | None:
    cleaned = _clean_optional_text(value, "authors.orcid")
    if cleaned is None:
        return None
    lowered = cleaned.lower()
    for prefix in _ORCID_PREFIXES:
        if lowered.startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
            break
    cleaned = cleaned.strip("/")
    return cleaned.upper() or None


def _normalize_optional_identifier(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise StructureValidationError(f"{field_name} must be a string", {"field": field_name})
    return value.strip() or None


def _normalize_order(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StructureValidationError(
            f"{field_name} must be a non-negative integer",
            {"field": field_name, "value": value},
        )
    return value


def _normalize_non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StructureValidationError(
            f"{field_name} must be a non-negative integer",
            {"field": field_name, "value": value},
        )
    return value


def _normalize_page(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise StructureValidationError(
            "figures.page must be a positive integer",
            {"field": "figures.page", "value": value},
        )
    return value


def _normalize_bbox(value: Any) -> tuple[float, float, float, float] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 4:
        raise StructureValidationError(
            "figures.bbox must be a sequence of four finite numbers",
            {"field": "figures.bbox", "value": value},
        )
    coordinates: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise StructureValidationError(
                "figures.bbox must be a sequence of four finite numbers",
                {"field": "figures.bbox", "value": value},
            )
        coordinate = float(item)
        if not math.isfinite(coordinate):
            raise StructureValidationError(
                "figures.bbox must be a sequence of four finite numbers",
                {"field": "figures.bbox", "value": value},
            )
        coordinates.append(coordinate)
    return (coordinates[0], coordinates[1], coordinates[2], coordinates[3])


def _sequence_items(value: Any, field_name: str, item_type: type[Any]) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise StructureValidationError(
            f"{field_name} must be a sequence", {"field": field_name, "value": value}
        )
    items = tuple(value)
    for index, item in enumerate(items):
        if not isinstance(item, item_type):
            raise StructureValidationError(
                f"{field_name}[{index}] must be {item_type.__name__}",
                {"field": field_name, "index": index},
            )
    return items


def _normalize_author(author: AuthorInput) -> AuthorInput:
    return AuthorInput(
        name=_require_text(author.name, "authors.name"),
        orcid=_normalize_orcid(author.orcid),
        openalex_id=normalize_openalex_id(
            _normalize_optional_identifier(author.openalex_id, "authors.openalex_id")
        ),
    )


def _author_identity_key(author: AuthorInput) -> tuple[str, str]:
    if author.orcid is not None:
        return ("orcid", author.orcid)
    if author.openalex_id is not None:
        return ("openalex", author.openalex_id)
    return ("name", _normalize_match_text(author.name))


def _normalize_chunk(chunk: ChunkInput, section_index: int, chunk_index: int) -> ChunkInput:
    prefix = f"sections[{section_index}].chunks[{chunk_index}]"
    if not isinstance(chunk.text, str):
        raise StructureValidationError(
            f"{prefix}.text must be a string", {"field": f"{prefix}.text"}
        )
    if not chunk.text.strip():
        raise StructureValidationError(
            f"{prefix}.text must not be blank", {"field": f"{prefix}.text"}
        )
    char_start = _normalize_non_negative_int(chunk.char_start, f"{prefix}.char_start")
    char_end = _normalize_non_negative_int(chunk.char_end, f"{prefix}.char_end")
    if char_end <= char_start:
        raise StructureValidationError(
            f"{prefix}.char_end must be greater than char_start",
            {
                "field": f"{prefix}.char_end",
                "char_start": char_start,
                "char_end": char_end,
            },
        )
    if char_end - char_start != len(chunk.text):
        raise StructureValidationError(
            f"{prefix}.character span must match text length",
            {
                "field": f"{prefix}.text",
                "text_length": len(chunk.text),
                "char_start": char_start,
                "char_end": char_end,
            },
        )
    return ChunkInput(
        text=chunk.text,
        order=_normalize_order(chunk.order, f"{prefix}.order"),
        token_count=_normalize_non_negative_int(chunk.token_count, f"{prefix}.token_count"),
        char_start=char_start,
        char_end=char_end,
    )


def _normalize_section(section: SectionInput, index: int) -> SectionInput:
    if section.kind not in SECTION_KINDS:
        raise StructureValidationError(
            f"Unknown section kind: {section.kind!r}",
            {"field": f"sections[{index}].kind", "value": section.kind},
        )
    chunks = _sequence_items(section.chunks, f"sections[{index}].chunks", ChunkInput)
    normalized_chunks = [
        _normalize_chunk(cast(ChunkInput, chunk), index, chunk_index)
        for chunk_index, chunk in enumerate(chunks)
    ]
    seen_orders: set[int] = set()
    for chunk in normalized_chunks:
        if chunk.order in seen_orders:
            raise StructureValidationError(
                f"Duplicate chunk order {chunk.order} in section {section.title!r}",
                {"field": f"sections[{index}].chunks.order", "value": chunk.order},
            )
        seen_orders.add(chunk.order)
    normalized_chunks.sort(key=lambda item: item.order)
    return SectionInput(
        kind=section.kind,
        title=_require_text(section.title, f"sections[{index}].title"),
        order=_normalize_order(section.order, f"sections[{index}].order"),
        chunks=tuple(normalized_chunks),
    )


def _normalize_figure(figure: FigureInput, index: int) -> FigureInput:
    prefix = f"figures[{index}]"
    return FigureInput(
        order=_normalize_order(figure.order, f"{prefix}.order"),
        label=_clean_optional_text(figure.label, f"{prefix}.label"),
        caption=_clean_optional_text(figure.caption, f"{prefix}.caption"),
        ocr_text=_clean_optional_text(figure.ocr_text, f"{prefix}.ocr_text"),
        page=_normalize_page(figure.page),
        bbox=_normalize_bbox(figure.bbox),
        image_blob=_clean_optional_text(figure.image_blob, f"{prefix}.image_blob"),
    )


def _normalize_citation_stub(stub: Any, index: int) -> PaperStubInput | None:
    if stub is None:
        return None
    if not isinstance(stub, PaperStubInput):
        raise StructureValidationError(
            f"citations[{index}].stub must be a PaperStubInput",
            {"field": f"citations[{index}].stub"},
        )
    try:
        return normalize_paper_stub_input(stub)
    except ValueError as exc:
        raise StructureValidationError(str(exc), {"field": f"citations[{index}].stub"}) from exc


def _normalize_citations(citations: Sequence[CitationInput]) -> tuple[CitationInput, ...]:
    normalized: list[CitationInput] = []
    seen: set[str] = set()
    for index, citation in enumerate(citations):
        paper_id = _require_text(citation.paper_id, f"citations[{index}].paper_id")
        context = _clean_optional_text(citation.context, f"citations[{index}].context")
        stub = _normalize_citation_stub(citation.stub, index)
        if paper_id in seen:
            continue
        seen.add(paper_id)
        normalized.append(CitationInput(paper_id=paper_id, context=context, stub=stub))
    return tuple(normalized)


def normalize_paper_structure(structure: PaperStructure) -> PaperStructure:
    """Validate a structure and return a normalized, deterministically ordered copy."""

    if not isinstance(structure, PaperStructure):
        raise StructureValidationError("structure must be a PaperStructure", {"field": "structure"})

    raw_authors = _sequence_items(structure.authors, "authors", AuthorInput)
    authors: list[AuthorInput] = []
    seen_author_keys: set[tuple[str, str]] = set()
    for raw_author in raw_authors:
        author = _normalize_author(cast(AuthorInput, raw_author))
        key = _author_identity_key(author)
        if key in seen_author_keys:
            raise StructureValidationError(
                f"Duplicate author in structure: {author.name!r}",
                {"field": "authors", "value": author.name},
            )
        seen_author_keys.add(key)
        authors.append(author)

    raw_sections = _sequence_items(structure.sections, "sections", SectionInput)
    sections = [
        _normalize_section(cast(SectionInput, section), index)
        for index, section in enumerate(raw_sections)
    ]
    seen_section_orders: set[int] = set()
    for section in sections:
        if section.order in seen_section_orders:
            raise StructureValidationError(
                f"Duplicate section order: {section.order}",
                {"field": "sections.order", "value": section.order},
            )
        seen_section_orders.add(section.order)
    sections.sort(key=lambda item: item.order)

    raw_figures = _sequence_items(structure.figures, "figures", FigureInput)
    figures = [
        _normalize_figure(cast(FigureInput, figure), index)
        for index, figure in enumerate(raw_figures)
    ]
    seen_figure_orders: set[int] = set()
    for figure in figures:
        if figure.order in seen_figure_orders:
            raise StructureValidationError(
                f"Duplicate figure order: {figure.order}",
                {"field": "figures.order", "value": figure.order},
            )
        seen_figure_orders.add(figure.order)
    figures.sort(key=lambda item: item.order)

    raw_citations = _sequence_items(structure.citations, "citations", CitationInput)
    citations = _normalize_citations([cast(CitationInput, citation) for citation in raw_citations])
    web_citations: list[WebCitationInput] = []
    seen_web_urls: set[str] = set()
    for index, raw in enumerate(structure.web_citations):
        if not isinstance(raw, WebCitationInput):
            raise StructureValidationError(
                "web_citations entries must be WebCitationInput",
                {"field": f"web_citations[{index}]"},
            )
        from app.web.urls import normalize_web_url

        try:
            url = normalize_web_url(raw.url)
        except ValueError as exc:
            raise StructureValidationError(
                str(exc), {"field": f"web_citations[{index}].url"}
            ) from exc
        if url in seen_web_urls:
            continue
        seen_web_urls.add(url)
        stub = raw.stub
        if stub is not None and not isinstance(stub, WebPageCitationStub):
            raise StructureValidationError("web citation stub is invalid")
        web_citations.append(
            WebCitationInput(
                page_id=_require_text(raw.page_id, f"web_citations[{index}].page_id"),
                url=url,
                context=_clean_optional_text(raw.context, f"web_citations[{index}].context"),
                stub=stub,
            )
        )

    return PaperStructure(
        authors=tuple(authors),
        sections=tuple(sections),
        figures=tuple(figures),
        citations=citations,
        web_citations=tuple(web_citations),
    )


def _snapshot_text(value: str) -> str:
    collapsed = " ".join(value.split())
    if len(collapsed) <= DETACHED_SNAPSHOT_MAX_LENGTH:
        return collapsed
    return collapsed[: DETACHED_SNAPSHOT_MAX_LENGTH - 3].rstrip() + "..."


def _row_optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _row_order(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _old_section_from_row(row: Mapping[str, Any]) -> _OldSection:
    return _OldSection(
        id=str(row["id"]),
        title=_row_optional_text(row.get("title")),
        kind=_row_optional_text(row.get("kind")),
        order=_row_order(row.get("order")),
    )


def _old_figure_from_row(row: Mapping[str, Any]) -> _OldFigure:
    return _OldFigure(
        id=str(row["id"]),
        label=_row_optional_text(row.get("label")),
        caption=_row_optional_text(row.get("caption")),
        ocr_text=_row_optional_text(row.get("ocr_text")),
        image_blob=_row_optional_text(row.get("image_blob")),
        order=_row_order(row.get("order")),
    )


def _order_sort_key(order: int | None) -> int:
    return order if order is not None else 0


def _match_sections(
    old_sections: Sequence[_OldSection], new_sections: Sequence[SectionInput]
) -> tuple[list[tuple[SectionInput, str | None]], list[_OldSection]]:
    ordered_old = sorted(old_sections, key=lambda item: (_order_sort_key(item.order), item.id))
    old_by_key: dict[tuple[str, str], list[str]] = {}
    for old in ordered_old:
        key = normalize_section_key(old.kind, old.title)
        old_by_key.setdefault(key, []).append(old.id)

    ordered_new = sorted(new_sections, key=lambda item: item.order)
    occurrences: dict[tuple[str, str], int] = {}
    matched_old_ids: set[str] = set()
    matches: list[tuple[SectionInput, str | None]] = []
    for section in ordered_new:
        key = normalize_section_key(section.kind, section.title)
        occurrence = occurrences.get(key, 0)
        occurrences[key] = occurrence + 1
        candidates = old_by_key.get(key, [])
        old_id = candidates[occurrence] if occurrence < len(candidates) else None
        if old_id is not None:
            matched_old_ids.add(old_id)
        matches.append((section, old_id))
    unmatched = [old for old in ordered_old if old.id not in matched_old_ids]
    return matches, unmatched


def _match_figures(
    old_figures: Sequence[_OldFigure], new_figures: Sequence[FigureInput]
) -> tuple[list[tuple[FigureInput, str | None]], list[_OldFigure]]:
    ordered_old = sorted(old_figures, key=lambda item: (_order_sort_key(item.order), item.id))
    ordered_new = sorted(new_figures, key=lambda item: item.order)
    assigned: dict[int, str] = {}
    used_old_ids: set[str] = set()

    # Rule 1: identical image_blob content hash.
    for new_index, figure in enumerate(ordered_new):
        blob = figure.image_blob
        if blob is None:
            continue
        for old in ordered_old:
            if old.id in used_old_ids:
                continue
            if old.image_blob == blob:
                assigned[new_index] = old.id
                used_old_ids.add(old.id)
                break

    # Rule 2: normalized label plus occurrence ordinal among remaining figures.
    old_by_label: dict[str, list[_OldFigure]] = {}
    for old in ordered_old:
        if old.id in used_old_ids:
            continue
        label_key = normalize_figure_label(old.label)
        if label_key is not None:
            old_by_label.setdefault(label_key, []).append(old)

    label_occurrences: dict[str, int] = {}
    for new_index, figure in enumerate(ordered_new):
        if new_index in assigned:
            continue
        label_key = normalize_figure_label(figure.label)
        if label_key is None:
            continue
        occurrence = label_occurrences.get(label_key, 0)
        label_occurrences[label_key] = occurrence + 1
        candidates = old_by_label.get(label_key, [])
        if occurrence < len(candidates):
            old = candidates[occurrence]
            assigned[new_index] = old.id
            used_old_ids.add(old.id)

    matches = [(figure, assigned.get(index)) for index, figure in enumerate(ordered_new)]
    unmatched = [old for old in ordered_old if old.id not in used_old_ids]
    return matches, unmatched


class _AuthorLookup:
    def __init__(self, authors: Sequence[_ExistingAuthor]) -> None:
        self.by_orcid: dict[str, str] = {}
        self.by_openalex: dict[str, str] = {}
        self.by_name: dict[str, list[str]] = {}
        for author in sorted(authors, key=lambda item: item.id):
            if author.orcid is not None:
                orcid = _normalize_orcid(author.orcid)
                if orcid is not None:
                    self.by_orcid.setdefault(orcid, author.id)
            if author.openalex_id is not None:
                openalex_id = normalize_openalex_id(author.openalex_id)
                if openalex_id is not None:
                    self.by_openalex.setdefault(openalex_id, author.id)
            self.by_name.setdefault(_normalize_match_text(author.name), []).append(author.id)

    def find(self, author: AuthorInput, *, exclude: set[str]) -> str | None:
        candidates: list[str] = []
        if author.orcid is not None and author.orcid in self.by_orcid:
            candidates.append(self.by_orcid[author.orcid])
        if author.openalex_id is not None and author.openalex_id in self.by_openalex:
            candidates.append(self.by_openalex[author.openalex_id])
        candidates.extend(self.by_name.get(_normalize_match_text(author.name), []))
        for candidate in candidates:
            if candidate not in exclude:
                return candidate
        return None


def _detach_notes(
    tx: GraphTransaction,
    *,
    paper_id: str,
    node_label: Literal["Section", "Figure"],
    old_id: str,
    label: str,
    snapshot: str,
) -> None:
    query = _DETACH_SECTION_NOTES if node_label == "Section" else _DETACH_FIGURE_NOTES
    tx.run(
        query,
        {
            "paper_id": paper_id,
            "old_id": old_id,
            "label": label,
            "snapshot": snapshot,
        },
    )


def _figure_updates(figure: FigureInput) -> dict[str, Any]:
    updates: dict[str, Any] = {"order": figure.order}
    for name in ("label", "caption", "ocr_text", "page", "image_blob"):
        value = getattr(figure, name)
        if value is not None:
            updates[name] = value
    if figure.bbox is not None:
        updates["bbox"] = list(figure.bbox)
    return updates


def _write_parsed_citation(tx: GraphTransaction, paper_id: str, citation: CitationInput) -> None:
    rows = tx.run(
        "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(t:Paper {id: $target_id}) "
        "RETURN r.source AS source",
        {"paper_id": paper_id, "target_id": citation.paper_id},
    )
    sources = [row.get("source") for row in rows]
    if any(source == "manual" for source in sources):
        # Manual provenance wins; never downgrade, overwrite or duplicate it.
        return
    if rows:
        if citation.context is None:
            tx.run(
                "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(t:Paper {id: $target_id}) "
                "WHERE coalesce(r.source, '') <> 'manual' "
                "SET r.source = 'parsed' REMOVE r.context",
                {"paper_id": paper_id, "target_id": citation.paper_id},
            )
        else:
            tx.run(
                "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(t:Paper {id: $target_id}) "
                "WHERE coalesce(r.source, '') <> 'manual' "
                "SET r.source = 'parsed', r.context = $context",
                {
                    "paper_id": paper_id,
                    "target_id": citation.paper_id,
                    "context": citation.context,
                },
            )
        return
    if citation.context is None:
        tx.run(
            "MATCH (p:Paper {id: $paper_id}), (t:Paper {id: $target_id}) "
            "CREATE (p)-[r:CITES {source: 'parsed'}]->(t)",
            {"paper_id": paper_id, "target_id": citation.paper_id},
        )
    else:
        tx.run(
            "MATCH (p:Paper {id: $paper_id}), (t:Paper {id: $target_id}) "
            "CREATE (p)-[r:CITES {source: 'parsed', context: $context}]->(t)",
            {
                "paper_id": paper_id,
                "target_id": citation.paper_id,
                "context": citation.context,
            },
        )


class PaperStructureRepository:
    """Neo4j-backed writer for parser-derived paper structure."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def replace_paper_structure(self, paper_id: str, structure: PaperStructure) -> None:
        """Replace one paper's derived subgraph in a single transaction."""

        normalized_paper_id = _require_text(paper_id, "paper_id")
        normalized = normalize_paper_structure(structure)
        for citation in normalized.citations:
            if citation.paper_id == normalized_paper_id:
                raise StructureValidationError(
                    "A paper cannot cite itself",
                    {"field": "citations.paper_id", "value": citation.paper_id},
                )

        def work(tx: GraphTransaction) -> None:
            self._replace_in_transaction(tx, normalized_paper_id, normalized)

        self._client.run_write(work)

    def add_manual_citation(
        self,
        citing_paper_id: str,
        cited_paper_id: str,
        *,
        context: str | None = None,
    ) -> bool:
        """Add a manual citation; promote an existing parsed edge instead of duplicating.

        Returns ``True`` when an edge was created or promoted, ``False`` when a
        manual edge already existed unchanged.
        """

        normalized_citing = _require_text(citing_paper_id, "citing_paper_id")
        normalized_cited = _require_text(cited_paper_id, "cited_paper_id")
        normalized_context = _clean_optional_text(context, "context")
        if normalized_citing == normalized_cited:
            raise StructureValidationError(
                "A paper cannot cite itself",
                {"field": "cited_paper_id", "value": normalized_cited},
            )

        def work(tx: GraphTransaction) -> bool:
            _require_paper(tx, normalized_citing, "paper")
            _require_paper(tx, normalized_cited, "citation")
            rows = tx.run(
                "MATCH (p:Paper {id: $citing_id})-[r:CITES]->(t:Paper {id: $cited_id}) "
                "RETURN r.source AS source",
                {"citing_id": normalized_citing, "cited_id": normalized_cited},
            )
            if rows:
                if any(row.get("source") == "manual" for row in rows):
                    return False
                if normalized_context is None:
                    tx.run(
                        "MATCH (p:Paper {id: $citing_id})-[r:CITES]->"
                        "(t:Paper {id: $cited_id}) "
                        "WHERE coalesce(r.source, '') <> 'manual' "
                        "SET r.source = 'manual'",
                        {"citing_id": normalized_citing, "cited_id": normalized_cited},
                    )
                else:
                    tx.run(
                        "MATCH (p:Paper {id: $citing_id})-[r:CITES]->"
                        "(t:Paper {id: $cited_id}) "
                        "WHERE coalesce(r.source, '') <> 'manual' "
                        "SET r.source = 'manual', r.context = $context",
                        {
                            "citing_id": normalized_citing,
                            "cited_id": normalized_cited,
                            "context": normalized_context,
                        },
                    )
                return True
            if normalized_context is None:
                tx.run(
                    "MATCH (p:Paper {id: $citing_id}), (t:Paper {id: $cited_id}) "
                    "CREATE (p)-[:CITES {source: 'manual'}]->(t)",
                    {"citing_id": normalized_citing, "cited_id": normalized_cited},
                )
            else:
                tx.run(
                    "MATCH (p:Paper {id: $citing_id}), (t:Paper {id: $cited_id}) "
                    "CREATE (p)-[:CITES {source: 'manual', context: $context}]->(t)",
                    {
                        "citing_id": normalized_citing,
                        "cited_id": normalized_cited,
                        "context": normalized_context,
                    },
                )
            return True

        return self._client.run_write(work)

    def _replace_in_transaction(
        self,
        tx: GraphTransaction,
        paper_id: str,
        structure: PaperStructure,
    ) -> None:
        _require_paper(tx, paper_id, "paper")
        missing_stubs = self._require_cited_papers(tx, structure.citations)
        self._replace_authors(tx, paper_id, structure.authors)
        self._replace_sections(tx, paper_id, structure.sections)
        self._replace_figures(tx, paper_id, structure.figures)
        for citation in missing_stubs:
            assert citation.stub is not None
            create_paper_stub(tx, citation.paper_id, citation.stub)
        self._replace_citations(tx, paper_id, structure.citations, structure.web_citations)

    @staticmethod
    def _require_cited_papers(
        tx: GraphTransaction, citations: Sequence[CitationInput]
    ) -> list[CitationInput]:
        target_ids = [citation.paper_id for citation in citations]
        if not target_ids:
            return []
        rows = tx.run(
            "MATCH (p:Paper) WHERE p.id IN $ids RETURN collect(DISTINCT p.id) AS found",
            {"ids": target_ids},
        )
        found = {str(item) for item in (rows[0]["found"] or [])} if rows else set()
        missing = [citation for citation in citations if citation.paper_id not in found]
        missing_without_stub = [citation.paper_id for citation in missing if citation.stub is None]
        if missing_without_stub:
            raise StructureTargetNotFoundError(
                "citation",
                missing_without_stub[0],
                missing_ids=missing_without_stub,
            )
        return missing

    def _replace_authors(
        self, tx: GraphTransaction, paper_id: str, authors: Sequence[AuthorInput]
    ) -> None:
        old_rows = tx.run(
            "MATCH (a:Author)-[r:AUTHORED]->(p:Paper {id: $paper_id}) RETURN a.id AS id",
            {"paper_id": paper_id},
        )
        old_author_ids = [str(row["id"]) for row in old_rows if row.get("id") is not None]

        existing_rows = tx.run(
            "MATCH (a:Author) "
            "RETURN a.id AS id, a.name AS name, a.orcid AS orcid, "
            "a.openalex_id AS openalex_id ORDER BY a.id"
        )
        existing_authors = [
            _ExistingAuthor(
                id=str(row["id"]),
                name=str(row.get("name") or ""),
                orcid=_row_optional_text(row.get("orcid")),
                openalex_id=_row_optional_text(row.get("openalex_id")),
            )
            for row in existing_rows
            if row.get("id") is not None
        ]
        lookup = _AuthorLookup(existing_authors)
        used_ids: set[str] = set()
        new_author_ids: list[str] = []

        for position, author in enumerate(authors):
            author_id = lookup.find(author, exclude=used_ids)
            if author_id is not None:
                updates: dict[str, Any] = {"name": author.name}
                if author.orcid is not None:
                    updates["orcid"] = author.orcid
                if author.openalex_id is not None:
                    updates["openalex_id"] = author.openalex_id
                tx.run(
                    "MATCH (a:Author {id: $id}) SET a += $updates",
                    {"id": author_id, "updates": updates},
                )
            else:
                author_id = str(uuid.uuid4())
                properties: dict[str, Any] = {"id": author_id, "name": author.name}
                if author.orcid is not None:
                    properties["orcid"] = author.orcid
                if author.openalex_id is not None:
                    properties["openalex_id"] = author.openalex_id
                tx.run(
                    "CREATE (a:Author) SET a = $properties",
                    {"properties": properties},
                )
            used_ids.add(author_id)
            new_author_ids.append(author_id)
            tx.run(
                "MATCH (p:Paper {id: $paper_id}), (a:Author {id: $author_id}) "
                "MERGE (a)-[r:AUTHORED]->(p) SET r.position = $position",
                {"paper_id": paper_id, "author_id": author_id, "position": position},
            )

        tx.run(
            "MATCH (a:Author)-[r:AUTHORED]->(p:Paper {id: $paper_id}) "
            "WHERE NOT a.id IN $author_ids DELETE r",
            {"paper_id": paper_id, "author_ids": new_author_ids},
        )
        keep_ids = set(new_author_ids)
        stale_author_ids = [
            author_id for author_id in dict.fromkeys(old_author_ids) if author_id not in keep_ids
        ]
        if stale_author_ids:
            # Delete only authors left completely isolated. Shared authors and
            # authors carrying any other (user) relationship are preserved.
            tx.run(
                "MATCH (a:Author) WHERE a.id IN $author_ids "
                "OPTIONAL MATCH (a)-[r]-() "
                "WITH a, count(r) AS degree "
                "WHERE degree = 0 "
                "DELETE a",
                {"author_ids": stale_author_ids},
            )

    def _replace_sections(
        self, tx: GraphTransaction, paper_id: str, sections: Sequence[SectionInput]
    ) -> None:
        old_rows = tx.run(
            "MATCH (p:Paper {id: $paper_id})-[:HAS_SECTION]->(s:Section) "
            "RETURN s.id AS id, s.title AS title, s.kind AS kind, s.order AS order "
            "ORDER BY coalesce(s.order, 0), s.id",
            {"paper_id": paper_id},
        )
        old_sections = [_old_section_from_row(row) for row in old_rows]
        matches, unmatched = _match_sections(old_sections, sections)

        # Chunks carry no user data and are always replaced.
        tx.run(
            "MATCH (p:Paper {id: $paper_id})-[:HAS_SECTION]->(:Section)"
            "-[:HAS_CHUNK]->(c:Chunk) "
            "DETACH DELETE c",
            {"paper_id": paper_id},
        )

        for old in unmatched:
            title = old.title or ""
            kind = old.kind or ""
            label = title
            snapshot = _snapshot_text(f"{kind}: {title}" if (kind or title) else "")
            _detach_notes(
                tx,
                paper_id=paper_id,
                node_label="Section",
                old_id=old.id,
                label=label,
                snapshot=snapshot,
            )
            tx.run(
                "MATCH (s:Section {id: $id}) DETACH DELETE s",
                {"id": old.id},
            )

        for section, old_id in matches:
            if old_id is not None:
                section_id = old_id
                tx.run(
                    "MATCH (s:Section {id: $id}) "
                    "SET s.title = $title, s.kind = $kind, s.order = $order",
                    {
                        "id": section_id,
                        "title": section.title,
                        "kind": section.kind,
                        "order": section.order,
                    },
                )
            else:
                section_id = str(uuid.uuid4())
                tx.run(
                    "MATCH (p:Paper {id: $paper_id}) "
                    "CREATE (p)-[:HAS_SECTION {order: $order}]->"
                    "(s:Section {id: $id, title: $title, kind: $kind, order: $order})",
                    {
                        "paper_id": paper_id,
                        "id": section_id,
                        "title": section.title,
                        "kind": section.kind,
                        "order": section.order,
                    },
                )
            tx.run(
                "MATCH (p:Paper {id: $paper_id}), (s:Section {id: $section_id}) "
                "MERGE (p)-[r:HAS_SECTION]->(s) SET r.order = $order",
                {
                    "paper_id": paper_id,
                    "section_id": section_id,
                    "order": section.order,
                },
            )
            if section.chunks:
                chunk_payload = [
                    {
                        "id": str(uuid.uuid4()),
                        "text": chunk.text,
                        "order": chunk.order,
                        "token_count": chunk.token_count,
                        "char_start": chunk.char_start,
                        "char_end": chunk.char_end,
                    }
                    for chunk in section.chunks
                ]
                tx.run(
                    "MATCH (s:Section {id: $section_id}) "
                    "UNWIND $chunks AS chunk "
                    "CREATE (s)-[:HAS_CHUNK {order: chunk.order}]->"
                    "(c:Chunk {id: chunk.id, text: chunk.text, order: chunk.order, "
                    "token_count: chunk.token_count, char_start: chunk.char_start, "
                    "char_end: chunk.char_end})",
                    {"section_id": section_id, "chunks": chunk_payload},
                )

    def _replace_figures(
        self, tx: GraphTransaction, paper_id: str, figures: Sequence[FigureInput]
    ) -> None:
        old_rows = tx.run(
            "MATCH (p:Paper {id: $paper_id})-[:HAS_FIGURE]->(f:Figure) "
            "RETURN f.id AS id, f.label AS label, f.caption AS caption, "
            "f.ocr_text AS ocr_text, f.image_blob AS image_blob, f.order AS order "
            "ORDER BY coalesce(f.order, 0), f.id",
            {"paper_id": paper_id},
        )
        old_figures = [_old_figure_from_row(row) for row in old_rows]
        matches, unmatched = _match_figures(old_figures, figures)

        for old in unmatched:
            detached_label = old.label or old.caption or ""
            snapshot_source = old.caption or old.ocr_text or old.label or ""
            _detach_notes(
                tx,
                paper_id=paper_id,
                node_label="Figure",
                old_id=old.id,
                label=detached_label,
                snapshot=_snapshot_text(snapshot_source),
            )
            tx.run(
                "MATCH (f:Figure {id: $id}) DETACH DELETE f",
                {"id": old.id},
            )

        for figure, old_id in matches:
            updates = _figure_updates(figure)
            if old_id is not None:
                figure_id = old_id
                removals = [
                    name for name in _FIGURE_OPTIONAL_FIELDS if getattr(figure, name) is None
                ]
                statement = "MATCH (f:Figure {id: $id}) SET f += $updates"
                if removals:
                    statement += " " + " ".join(f"REMOVE f.{name}" for name in removals)
                tx.run(statement, {"id": figure_id, "updates": updates})
            else:
                figure_id = str(uuid.uuid4())
                properties = {"id": figure_id, **updates}
                tx.run(
                    "MATCH (p:Paper {id: $paper_id}) "
                    "CREATE (p)-[:HAS_FIGURE {order: $order}]->(f:Figure) "
                    "SET f = $properties",
                    {
                        "paper_id": paper_id,
                        "order": figure.order,
                        "properties": properties,
                    },
                )
            tx.run(
                "MATCH (p:Paper {id: $paper_id}), (f:Figure {id: $figure_id}) "
                "MERGE (p)-[r:HAS_FIGURE]->(f) SET r.order = $order",
                {
                    "paper_id": paper_id,
                    "figure_id": figure_id,
                    "order": figure.order,
                },
            )

    @staticmethod
    def _replace_citations(
        tx: GraphTransaction,
        paper_id: str,
        citations: Sequence[CitationInput],
        web_citations: Sequence[WebCitationInput] = (),
    ) -> None:
        target_ids = [citation.paper_id for citation in citations]
        if target_ids:
            tx.run(
                "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(t:Paper) "
                "WHERE r.source = 'parsed' AND NOT t.id IN $target_ids "
                "DELETE r",
                {"paper_id": paper_id, "target_ids": target_ids},
            )
        else:
            tx.run(
                "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(:Paper) "
                "WHERE r.source = 'parsed' DELETE r",
                {"paper_id": paper_id},
            )
        web_urls = [citation.url for citation in web_citations]
        if web_urls:
            tx.run(
                "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(w:WebPage) "
                "WHERE r.source = 'parsed' AND NOT w.url IN $urls DELETE r",
                {"paper_id": paper_id, "urls": web_urls},
            )
        else:
            tx.run(
                "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(:WebPage) "
                "WHERE r.source = 'parsed' DELETE r",
                {"paper_id": paper_id},
            )
        for citation in citations:
            _write_parsed_citation(tx, paper_id, citation)
        for web_citation in web_citations:
            tx.run(
                """
                MERGE (w:WebPage {url: $url})
                ON CREATE SET w.id = $page_id, w.status = 'stub',
                              w.title = $title, w.site_name = $site_name,
                              w.author = $author, w.created_at = $now, w.updated_at = $now
                WITH w
                MATCH (p:Paper {id: $paper_id})
                MERGE (p)-[r:CITES {source: 'parsed'}]->(w)
                SET r.context = $context
                """,
                {
                    "paper_id": paper_id,
                    "url": web_citation.url,
                    "page_id": web_citation.page_id,
                    "title": web_citation.stub.title if web_citation.stub else None,
                    "site_name": web_citation.stub.site_name if web_citation.stub else None,
                    "author": web_citation.stub.author if web_citation.stub else None,
                    "context": web_citation.context,
                    "now": datetime.now(UTC).isoformat(),
                },
            )


def _require_paper(tx: GraphTransaction, paper_id: str, target: str) -> None:
    rows = tx.run(
        "MATCH (p:Paper {id: $id}) RETURN p.id AS id LIMIT 1",
        {"id": paper_id},
    )
    if not rows:
        raise StructureTargetNotFoundError(target, paper_id)


# Singular class name for callers that prefer it; both instantiate the same class.
StructureRepository = PaperStructureRepository


class StructureRepositoryProtocol(Protocol):
    """Repository interface consumed by the ingestion worker."""

    def replace_paper_structure(self, paper_id: str, structure: PaperStructure) -> None: ...

    def add_manual_citation(
        self,
        citing_paper_id: str,
        cited_paper_id: str,
        *,
        context: str | None = None,
    ) -> bool: ...


def replace_paper_structure(client: GraphClient, paper_id: str, structure: PaperStructure) -> None:
    """Module-level convenience wrapper around :class:`PaperStructureRepository`."""

    PaperStructureRepository(client).replace_paper_structure(paper_id, structure)


def add_manual_citation(
    client: GraphClient,
    citing_paper_id: str,
    cited_paper_id: str,
    *,
    context: str | None = None,
) -> bool:
    """Module-level convenience wrapper around :class:`PaperStructureRepository`."""

    return PaperStructureRepository(client).add_manual_citation(
        citing_paper_id, cited_paper_id, context=context
    )
