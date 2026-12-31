"""Read-side content repository: outline, sections, figures and citations.

Graph records returned here are internal shapes; API schemas live with the
routers (ADR 0015). All Cypher is parameterized and fixed to the label and
relationship names in ADR 0004.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast

from app.graph.driver import GraphClient, GraphTransaction
from app.graph.papers import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, PAPER_STATUSES, PaperStatus
from app.graph.structure import CITATION_SOURCES, SECTION_KINDS, CitationSource, SectionKind

CitationDirection = Literal["outgoing", "incoming"]

_GET_PAPER_HEADER = """
MATCH (p:Paper {id: $paper_id})
RETURN p.id AS id, p.title AS title
"""

_GET_OUTLINE_SECTIONS = """
MATCH (p:Paper {id: $paper_id})-[:HAS_SECTION]->(s:Section)
OPTIONAL MATCH (s)-[:HAS_CHUNK]->(c:Chunk)
RETURN s.id AS id, s.title AS title, s.kind AS kind,
       coalesce(s.order, 0) AS order, count(c) AS chunk_count
ORDER BY coalesce(s.order, 0), s.id
"""

_GET_OUTLINE_FIGURES = """
MATCH (p:Paper {id: $paper_id})-[:HAS_FIGURE]->(f:Figure)
RETURN f.id AS id, f.label AS label, f.caption AS caption, f.page AS page,
       f.bbox AS bbox, coalesce(f.order, 0) AS order, f.image_blob AS image_blob
ORDER BY coalesce(f.order, 0), f.id
"""

_GET_SECTION = """
MATCH (p:Paper)-[:HAS_SECTION]->(s:Section {id: $section_id})
RETURN p.id AS paper_id, s.id AS id, s.title AS title, s.kind AS kind,
       coalesce(s.order, 0) AS order
"""

_GET_SECTION_CHUNKS = """
MATCH (s:Section {id: $section_id})-[r:HAS_CHUNK]->(c:Chunk)
RETURN c.id AS id, c.text AS text, coalesce(c.order, r.order, 0) AS order,
       coalesce(c.token_count, 0) AS token_count,
       coalesce(c.char_start, 0) AS char_start,
       coalesce(c.char_end, 0) AS char_end
ORDER BY coalesce(c.order, r.order, 0), c.id
"""

_GET_FIGURE = """
MATCH (p:Paper)-[:HAS_FIGURE]->(f:Figure {id: $figure_id})
RETURN p.id AS paper_id, f.id AS id, f.label AS label, f.caption AS caption,
       f.ocr_text AS ocr_text, f.page AS page, f.bbox AS bbox,
       coalesce(f.order, 0) AS order, f.image_blob AS image_blob
"""

_CITATION_RETURN = """
RETURN t.id AS paper_id, t.title AS title, t.venue AS venue, t.year AS year,
       t.status AS status, t.doi AS doi, t.arxiv_id AS arxiv_id,
       t.openalex_id AS openalex_id,
       coalesce(r.source, 'parsed') AS source, r.context AS context
ORDER BY coalesce(t.title, ''), t.id
SKIP $offset LIMIT $limit
"""

_OUTGOING_CITATIONS = "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(t:Paper)" + _CITATION_RETURN
_OUTGOING_CITATIONS_COUNT = (
    "MATCH (p:Paper {id: $paper_id})-[:CITES]->(t:Paper) RETURN count(DISTINCT t) AS total"
)
_INCOMING_CITATIONS = "MATCH (t:Paper)-[r:CITES]->(p:Paper {id: $paper_id})" + _CITATION_RETURN
_INCOMING_CITATIONS_COUNT = (
    "MATCH (t:Paper)-[:CITES]->(p:Paper {id: $paper_id}) RETURN count(DISTINCT t) AS total"
)


class ContentPaginationError(ValueError):
    """Raised when a content list request has invalid pagination values."""


@dataclass(frozen=True, slots=True)
class OutlineSectionRecord:
    """Ordered section summary shown in a paper outline."""

    id: str
    title: str
    kind: SectionKind
    order: int
    chunk_count: int


@dataclass(frozen=True, slots=True)
class OutlineFigureRecord:
    """Ordered figure anchor shown in a paper outline or figure endpoint."""

    id: str
    label: str | None
    caption: str | None
    page: int | None
    bbox: tuple[float, float, float, float] | None
    order: int
    image_blob: str | None


@dataclass(frozen=True, slots=True)
class PaperOutlineRecord:
    """Everything needed to render a paper's structural outline."""

    paper_id: str
    title: str | None
    sections: tuple[OutlineSectionRecord, ...]
    figures: tuple[OutlineFigureRecord, ...]


@dataclass(frozen=True, slots=True)
class ChunkRecord:
    """One ordered retrieval chunk with its section-relative character span."""

    id: str
    text: str
    order: int
    token_count: int
    char_start: int
    char_end: int


@dataclass(frozen=True, slots=True)
class SectionRecord:
    """A section and its ordered chunks for reconstruction."""

    id: str
    paper_id: str
    title: str
    kind: SectionKind
    order: int
    chunks: tuple[ChunkRecord, ...]


@dataclass(frozen=True, slots=True)
class FigureRecord:
    """Figure metadata including its internal blob key."""

    id: str
    paper_id: str
    label: str | None
    caption: str | None
    ocr_text: str | None
    page: int | None
    bbox: tuple[float, float, float, float] | None
    order: int
    image_blob: str | None


@dataclass(frozen=True, slots=True)
class CitationRecord:
    """One outgoing or incoming citation edge with its provenance."""

    paper_id: str
    title: str | None
    venue: str | None
    year: int | None
    status: PaperStatus
    doi: str | None
    arxiv_id: str | None
    openalex_id: str | None
    source: CitationSource
    context: str | None


@dataclass(frozen=True, slots=True)
class CitationPage:
    """Paginated citation listing."""

    items: tuple[CitationRecord, ...]
    limit: int
    offset: int
    total: int


class ContentRepositoryProtocol(Protocol):
    """Read-side graph repository consumed by the content API."""

    def get_outline(self, paper_id: str) -> PaperOutlineRecord | None: ...

    def get_section(self, section_id: str) -> SectionRecord | None: ...

    def get_figure(self, figure_id: str) -> FigureRecord | None: ...

    def list_references(
        self,
        paper_id: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> CitationPage | None: ...

    def list_citations(
        self,
        paper_id: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> CitationPage | None: ...


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _int_value(value: Any, default: int = 0) -> int:
    parsed = _optional_int(value)
    return parsed if parsed is not None else default


def _bbox(value: Any) -> tuple[float, float, float, float] | None:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    coordinates: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        coordinates.append(float(item))
    return (coordinates[0], coordinates[1], coordinates[2], coordinates[3])


def _section_kind(value: Any) -> SectionKind:
    if value in SECTION_KINDS:
        return cast(SectionKind, value)
    return "other"


def _paper_status(value: Any) -> PaperStatus:
    if value in PAPER_STATUSES:
        return cast(PaperStatus, value)
    return "stub"


def _citation_source(value: Any) -> CitationSource:
    if value == "manual":
        return "manual"
    if value in CITATION_SOURCES:
        return cast(CitationSource, value)
    return "parsed"


def _validate_page_values(limit: int, offset: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE_SIZE:
        raise ContentPaginationError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ContentPaginationError("offset must be a non-negative integer")


def _outline_section_from_row(row: Any) -> OutlineSectionRecord:
    return OutlineSectionRecord(
        id=str(row["id"]),
        title=_optional_text(row.get("title")) or "",
        kind=_section_kind(row.get("kind")),
        order=_int_value(row.get("order")),
        chunk_count=_int_value(row.get("chunk_count")),
    )


def _outline_figure_from_row(row: Any) -> OutlineFigureRecord:
    return OutlineFigureRecord(
        id=str(row["id"]),
        label=_optional_text(row.get("label")),
        caption=_optional_text(row.get("caption")),
        page=_optional_int(row.get("page")),
        bbox=_bbox(row.get("bbox")),
        order=_int_value(row.get("order")),
        image_blob=_optional_text(row.get("image_blob")),
    )


def _chunk_from_row(row: Any) -> ChunkRecord:
    return ChunkRecord(
        id=str(row["id"]),
        text=_optional_text(row.get("text")) or "",
        order=_int_value(row.get("order")),
        token_count=_int_value(row.get("token_count")),
        char_start=_int_value(row.get("char_start")),
        char_end=_int_value(row.get("char_end")),
    )


def _figure_from_row(row: Any) -> FigureRecord:
    return FigureRecord(
        id=str(row["id"]),
        paper_id=str(row["paper_id"]),
        label=_optional_text(row.get("label")),
        caption=_optional_text(row.get("caption")),
        ocr_text=_optional_text(row.get("ocr_text")),
        page=_optional_int(row.get("page")),
        bbox=_bbox(row.get("bbox")),
        order=_int_value(row.get("order")),
        image_blob=_optional_text(row.get("image_blob")),
    )


def _citation_from_row(row: Any) -> CitationRecord:
    return CitationRecord(
        paper_id=str(row["paper_id"]),
        title=_optional_text(row.get("title")),
        venue=_optional_text(row.get("venue")),
        year=_optional_int(row.get("year")),
        status=_paper_status(row.get("status")),
        doi=_optional_text(row.get("doi")),
        arxiv_id=_optional_text(row.get("arxiv_id")),
        openalex_id=_optional_text(row.get("openalex_id")),
        source=_citation_source(row.get("source")),
        context=_optional_text(row.get("context")),
    )


def _paper_exists(tx: GraphTransaction, paper_id: str) -> bool:
    rows = tx.run(
        "MATCH (p:Paper {id: $paper_id}) RETURN p.id AS id LIMIT 1", {"paper_id": paper_id}
    )
    return bool(rows)


class ContentRepository:
    """Neo4j-backed read repository for paper content endpoints."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def get_outline(self, paper_id: str) -> PaperOutlineRecord | None:
        def work(tx: GraphTransaction) -> PaperOutlineRecord | None:
            headers = tx.run(_GET_PAPER_HEADER, {"paper_id": paper_id})
            if not headers:
                return None
            header = headers[0]
            sections = tx.run(_GET_OUTLINE_SECTIONS, {"paper_id": paper_id})
            figures = tx.run(_GET_OUTLINE_FIGURES, {"paper_id": paper_id})
            return PaperOutlineRecord(
                paper_id=str(header["id"]),
                title=_optional_text(header.get("title")),
                sections=tuple(_outline_section_from_row(row) for row in sections),
                figures=tuple(_outline_figure_from_row(row) for row in figures),
            )

        return self._client.run_read(work)

    def get_section(self, section_id: str) -> SectionRecord | None:
        def work(tx: GraphTransaction) -> SectionRecord | None:
            rows = tx.run(_GET_SECTION, {"section_id": section_id})
            if not rows:
                return None
            row = rows[0]
            chunk_rows = tx.run(_GET_SECTION_CHUNKS, {"section_id": section_id})
            return SectionRecord(
                id=str(row["id"]),
                paper_id=str(row["paper_id"]),
                title=_optional_text(row.get("title")) or "",
                kind=_section_kind(row.get("kind")),
                order=_int_value(row.get("order")),
                chunks=tuple(_chunk_from_row(chunk_row) for chunk_row in chunk_rows),
            )

        return self._client.run_read(work)

    def get_figure(self, figure_id: str) -> FigureRecord | None:
        def work(tx: GraphTransaction) -> FigureRecord | None:
            rows = tx.run(_GET_FIGURE, {"figure_id": figure_id})
            if not rows:
                return None
            return _figure_from_row(rows[0])

        return self._client.run_read(work)

    def list_references(
        self,
        paper_id: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> CitationPage | None:
        return self._list_citations(
            paper_id,
            direction="outgoing",
            limit=limit,
            offset=offset,
        )

    def list_citations(
        self,
        paper_id: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> CitationPage | None:
        return self._list_citations(
            paper_id,
            direction="incoming",
            limit=limit,
            offset=offset,
        )

    def _list_citations(
        self,
        paper_id: str,
        *,
        direction: CitationDirection,
        limit: int,
        offset: int,
    ) -> CitationPage | None:
        _validate_page_values(limit, offset)
        count_query = (
            _OUTGOING_CITATIONS_COUNT if direction == "outgoing" else _INCOMING_CITATIONS_COUNT
        )
        page_query = _OUTGOING_CITATIONS if direction == "outgoing" else _INCOMING_CITATIONS

        def work(tx: GraphTransaction) -> CitationPage | None:
            if not _paper_exists(tx, paper_id):
                return None
            count_rows = tx.run(count_query, {"paper_id": paper_id})
            total = int(count_rows[0]["total"]) if count_rows else 0
            rows = tx.run(
                page_query,
                {"paper_id": paper_id, "limit": limit, "offset": offset},
            )
            return CitationPage(
                items=tuple(_citation_from_row(row) for row in rows),
                limit=limit,
                offset=offset,
                total=total,
            )

        return self._client.run_read(work)
