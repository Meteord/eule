"""Internal records for hybrid search retrieval (ADR 0009, ADR 0010, ADR 0015).

These dataclasses are deliberately separate from the Pydantic API schemas.
The search repository returns :class:`SearchCandidate` rows per source index;
fusion groups them into :class:`SearchHit` records; the API maps those to its
discriminated response models.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

SearchMode = Literal["hybrid", "keyword", "semantic"]
SearchType = Literal["paper", "web_page", "note", "figure"]
SearchCandidateKind = Literal["paper", "chunk", "web_chunk", "note", "figure"]

SEARCH_MODES: tuple[SearchMode, ...] = ("hybrid", "keyword", "semantic")
SEARCH_TYPES: tuple[SearchType, ...] = ("paper", "web_page", "note", "figure")

DEFAULT_SEARCH_TOP_K = 10
MAX_SEARCH_TOP_K = 100
MAX_SEARCH_DEPTH = 500
DEFAULT_RRF_K = 60
DEFAULT_OVERFETCH_FACTOR = 4

MAX_SNIPPET_LENGTH = 500


@dataclass(frozen=True, slots=True)
class SearchFilters:
    """Structured search filters applied inside Cypher for every source."""

    category: str | None = None
    year_from: int | None = None
    year_to: int | None = None
    author: str | None = None
    paper_id: str | None = None
    web_page_id: str | None = None
    section_kind: str | None = None

    @property
    def active(self) -> bool:
        return any(
            value is not None
            for value in (
                self.category,
                self.year_from,
                self.year_to,
                self.author,
                self.paper_id,
                self.web_page_id,
                self.section_kind,
            )
        )


@dataclass(frozen=True, slots=True)
class SearchCandidate:
    """One ranked candidate returned by a full-text or vector index query."""

    kind: SearchCandidateKind
    node_id: str
    score: float
    paper_id: str | None = None
    paper_title: str | None = None
    paper_year: int | None = None
    paper_venue: str | None = None
    text: str | None = None
    abstract: str | None = None
    title: str | None = None
    note_kind: str | None = None
    figure_label: str | None = None
    caption: str | None = None
    ocr_text: str | None = None
    page: int | None = None
    image_blob: str | None = None
    chunk_id: str | None = None
    section_id: str | None = None
    section_title: str | None = None
    section_kind: str | None = None
    web_page_id: str | None = None
    web_page_title: str | None = None
    web_page_url: str | None = None


@dataclass(frozen=True, slots=True)
class RankedCandidateList:
    """Candidates from one source in descending relevance order."""

    source: str
    candidates: tuple[SearchCandidate, ...] = ()


@dataclass(frozen=True, slots=True)
class SearchRequest:
    query: str
    mode: SearchMode = "hybrid"
    types: tuple[SearchType, ...] = SEARCH_TYPES
    top_k: int | None = None
    offset: int = 0
    filters: SearchFilters = field(default_factory=SearchFilters)
    debug: bool = False


@dataclass(frozen=True, slots=True)
class PaperContext:
    id: str
    title: str | None = None
    year: int | None = None
    venue: str | None = None


@dataclass(frozen=True, slots=True)
class WebPageContext:
    id: str
    title: str | None = None
    url: str | None = None


@dataclass(frozen=True, slots=True)
class SectionContext:
    id: str | None = None
    title: str | None = None
    kind: str | None = None


@dataclass(frozen=True, slots=True)
class SourceDebugInfo:
    """Per-source contribution to one fused hit's score."""

    source: str
    rank: int
    score: float
    rrf_score: float


@dataclass(frozen=True, slots=True)
class SearchHit:
    type: SearchType
    id: str
    score: float
    snippet: str | None
    paper: PaperContext | None = None
    web_page: WebPageContext | None = None
    section: SectionContext | None = None
    chunk_id: str | None = None
    title: str | None = None
    note_kind: str | None = None
    figure_label: str | None = None
    caption: str | None = None
    ocr_text: str | None = None
    page: int | None = None
    image_url: str | None = None
    debug: tuple[SourceDebugInfo, ...] = ()


@dataclass(frozen=True, slots=True)
class SearchResult:
    query: str
    mode: SearchMode
    top_k: int
    total: int
    hits: tuple[SearchHit, ...]
    offset: int = 0
