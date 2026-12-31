"""Offline test doubles for search retrieval."""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.search.models import SearchCandidate, SearchFilters
from app.search.registry import EmbeddingSpaceSpec


@dataclass(frozen=True, slots=True)
class RecordedSearchCall:
    kind: str
    label: str
    limit: int
    fetch_limit: int
    filters: SearchFilters
    query: str | None = None
    space: str | None = None
    vector: tuple[float, ...] | None = None


class FakeSearchRepository:
    """Scriptable in-memory search repository recording source queries."""

    def __init__(
        self,
        *,
        fulltext_results: Mapping[str, Sequence[SearchCandidate]] | None = None,
        vector_results: Mapping[tuple[str, str], Sequence[SearchCandidate]] | None = None,
    ) -> None:
        self.fulltext_results = {
            label: tuple(candidates) for label, candidates in (fulltext_results or {}).items()
        }
        self.vector_results = {
            key: tuple(candidates) for key, candidates in (vector_results or {}).items()
        }
        self.calls: list[RecordedSearchCall] = []
        self._lock = threading.Lock()

    def search_fulltext(
        self,
        *,
        label: str,
        query: str,
        limit: int,
        fetch_limit: int,
        filters: SearchFilters,
    ) -> tuple[SearchCandidate, ...]:
        with self._lock:
            self.calls.append(
                RecordedSearchCall(
                    kind="fulltext",
                    label=label,
                    query=query,
                    limit=limit,
                    fetch_limit=fetch_limit,
                    filters=filters,
                )
            )
        return self.fulltext_results.get(label, ())

    def search_vector(
        self,
        *,
        label: str,
        space: EmbeddingSpaceSpec,
        vector: Sequence[float],
        limit: int,
        fetch_limit: int,
        filters: SearchFilters,
    ) -> tuple[SearchCandidate, ...]:
        with self._lock:
            self.calls.append(
                RecordedSearchCall(
                    kind="vector",
                    label=label,
                    space=space.name,
                    vector=tuple(float(value) for value in vector),
                    limit=limit,
                    fetch_limit=fetch_limit,
                    filters=filters,
                )
            )
        return self.vector_results.get((label, space.name), ())


def paper_candidate(
    paper_id: str,
    *,
    title: str | None = "Paper title",
    abstract: str | None = "Paper abstract",
    year: int | None = 2024,
    venue: str | None = "Journal",
    score: float = 1.0,
) -> SearchCandidate:
    return SearchCandidate(
        kind="paper",
        node_id=paper_id,
        score=score,
        paper_id=paper_id,
        paper_title=title,
        paper_year=year,
        paper_venue=venue,
        abstract=abstract,
    )


def chunk_candidate(
    paper_id: str,
    chunk_id: str,
    *,
    text: str = "Chunk text",
    section_id: str | None = "section-1",
    section_title: str | None = "Methods",
    section_kind: str | None = "methods",
    paper_title: str | None = "Paper title",
    paper_year: int | None = 2024,
    paper_venue: str | None = "Journal",
    score: float = 1.0,
) -> SearchCandidate:
    return SearchCandidate(
        kind="chunk",
        node_id=chunk_id,
        score=score,
        paper_id=paper_id,
        paper_title=paper_title,
        paper_year=paper_year,
        paper_venue=paper_venue,
        text=text,
        chunk_id=chunk_id,
        section_id=section_id,
        section_title=section_title,
        section_kind=section_kind,
    )


def note_candidate(
    note_id: str,
    *,
    title: str | None = "Note title",
    text: str | None = "Note body",
    note_kind: str | None = "claim",
    paper_id: str | None = "paper-1",
    paper_title: str | None = "Paper title",
    paper_year: int | None = 2024,
    paper_venue: str | None = "Journal",
    score: float = 1.0,
) -> SearchCandidate:
    return SearchCandidate(
        kind="note",
        node_id=note_id,
        score=score,
        paper_id=paper_id,
        paper_title=paper_title,
        paper_year=paper_year,
        paper_venue=paper_venue,
        title=title,
        text=text,
        note_kind=note_kind,
    )


def figure_candidate(
    figure_id: str,
    *,
    figure_label: str | None = "Fig. 1",
    caption: str | None = "Figure caption",
    ocr_text: str | None = "Figure OCR",
    page: int | None = 3,
    image_blob: str | None = "blob-key",
    paper_id: str | None = "paper-1",
    paper_title: str | None = "Paper title",
    paper_year: int | None = 2024,
    paper_venue: str | None = "Journal",
    score: float = 1.0,
) -> SearchCandidate:
    return SearchCandidate(
        kind="figure",
        node_id=figure_id,
        score=score,
        paper_id=paper_id,
        paper_title=paper_title,
        paper_year=paper_year,
        paper_venue=paper_venue,
        figure_label=figure_label,
        caption=caption,
        ocr_text=ocr_text,
        page=page,
        image_blob=image_blob,
    )
