"""Reciprocal Rank Fusion and hit grouping for hybrid search (ADR 0009).

``fuse_ranked_lists`` takes ordered candidate lists per source index (Lucene
full-text or vector), assigns 1-based ranks, collapses duplicate results
within a source, sums Reciprocal Rank Fusion contributions across sources and
groups chunk hits under their paper while keeping the best snippet and section
context. Full-text and vector sources feed the same function; keyword and
semantic modes simply disable one side of the pipeline.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.search.models import (
    MAX_SNIPPET_LENGTH,
    PaperContext,
    RankedCandidateList,
    SearchCandidate,
    SearchHit,
    SearchType,
    SectionContext,
    SourceDebugInfo,
    WebPageContext,
)

_TYPE_ORDER: dict[SearchType, int] = {"paper": 0, "web_page": 1, "note": 2, "figure": 3}
_WHITESPACE_PATTERN = re.compile(r"\s+")


def _snippet(text: str | None, *, max_length: int = MAX_SNIPPET_LENGTH) -> str | None:
    if text is None:
        return None
    cleaned = _WHITESPACE_PATTERN.sub(" ", text).strip()
    if not cleaned:
        return None
    if len(cleaned) <= max_length:
        return cleaned
    if max_length <= 3:
        return cleaned[:max_length]
    return cleaned[: max_length - 3].rstrip() + "..."


def _result_key(candidate: SearchCandidate) -> tuple[SearchType, str]:
    if candidate.kind == "chunk":
        if not candidate.paper_id:
            raise ValueError("Chunk candidate is missing its paper_id")
        return ("paper", candidate.paper_id)
    if candidate.kind == "web_chunk":
        if not candidate.web_page_id:
            raise ValueError("Web chunk candidate is missing its web_page_id")
        return ("web_page", candidate.web_page_id)
    if candidate.kind == "paper":
        paper_id = candidate.paper_id or candidate.node_id
        return ("paper", paper_id)
    if candidate.kind == "note":
        return ("note", candidate.node_id)
    return ("figure", candidate.node_id)


@dataclass(frozen=True, slots=True)
class _Contribution:
    source: str
    rank: int
    score: float
    rrf_score: float
    candidate: SearchCandidate


@dataclass
class _Group:
    hit_type: SearchType
    result_id: str
    contributions: list[_Contribution]

    @property
    def score(self) -> float:
        return math.fsum(contribution.rrf_score for contribution in self.contributions)


def _select_contribution(
    contributions: Sequence[_Contribution],
    kinds: frozenset[str] | None = None,
) -> _Contribution | None:
    eligible = [
        contribution
        for contribution in contributions
        if kinds is None or contribution.candidate.kind in kinds
    ]
    if not eligible:
        return None
    eligible.sort(
        key=lambda contribution: (
            -contribution.rrf_score,
            contribution.rank,
            contribution.source,
            contribution.candidate.node_id,
        )
    )
    return eligible[0]


def _paper_context_from_candidate(
    candidate: SearchCandidate,
    *,
    paper_id: str,
) -> PaperContext:
    return PaperContext(
        id=paper_id,
        title=candidate.paper_title,
        year=candidate.paper_year,
        venue=candidate.paper_venue,
    )


def _paper_context(
    contributions: Sequence[_Contribution],
    *,
    paper_id: str,
) -> PaperContext | None:
    # Prefer metadata from a paper-level hit, then fall back to chunk/figure
    # candidates that carry the same joined paper fields.
    chosen = _select_contribution(contributions, frozenset({"paper"}))
    if chosen is None:
        chosen = _select_contribution(contributions)
    if chosen is None:
        return None
    return _paper_context_from_candidate(chosen.candidate, paper_id=paper_id)


def _build_hit(group: _Group, *, debug: bool) -> SearchHit:
    contributions = group.contributions
    debug_entries: tuple[SourceDebugInfo, ...] = ()
    if debug:
        ordered = sorted(
            contributions,
            key=lambda contribution: (
                -contribution.rrf_score,
                contribution.rank,
                contribution.source,
            ),
        )
        debug_entries = tuple(
            SourceDebugInfo(
                source=contribution.source,
                rank=contribution.rank,
                score=contribution.score,
                rrf_score=contribution.rrf_score,
            )
            for contribution in ordered
        )

    if group.hit_type == "paper":
        chunk = _select_contribution(contributions, frozenset({"chunk"}))
        paper = _select_contribution(contributions, frozenset({"paper"}))
        snippet_source = chunk or paper
        snippet = None
        if snippet_source is not None:
            candidate = snippet_source.candidate
            if candidate.kind == "chunk":
                snippet = _snippet(candidate.text)
            else:
                snippet = _snippet(candidate.abstract or candidate.paper_title)
        section = None
        chunk_id = None
        if chunk is not None:
            candidate = chunk.candidate
            section = SectionContext(
                id=candidate.section_id,
                title=candidate.section_title,
                kind=candidate.section_kind,
            )
            chunk_id = candidate.chunk_id or candidate.node_id
        return SearchHit(
            type="paper",
            id=group.result_id,
            score=group.score,
            snippet=snippet,
            paper=_paper_context(contributions, paper_id=group.result_id),
            section=section,
            chunk_id=chunk_id,
            debug=debug_entries,
        )

    if group.hit_type == "web_page":
        chunk = _select_contribution(contributions, frozenset({"web_chunk"}))
        if chunk is None:
            raise ValueError("Web page search group has no chunk contribution")
        candidate = chunk.candidate
        return SearchHit(
            type="web_page",
            id=group.result_id,
            score=group.score,
            snippet=_snippet(candidate.text),
            web_page=WebPageContext(
                id=group.result_id,
                title=candidate.web_page_title,
                url=candidate.web_page_url,
            ),
            section=SectionContext(
                id=candidate.section_id,
                title=candidate.section_title,
                kind=candidate.section_kind,
            ),
            chunk_id=candidate.chunk_id or candidate.node_id,
            debug=debug_entries,
        )

    primary = _select_contribution(contributions)
    if primary is None:  # pragma: no cover - groups always have contributions
        raise AssertionError("Search group has no contributions")
    candidate = primary.candidate
    paper_context = None
    if candidate.paper_id:
        paper_context = _paper_context_from_candidate(candidate, paper_id=candidate.paper_id)

    if group.hit_type == "note":
        return SearchHit(
            type="note",
            id=group.result_id,
            score=group.score,
            snippet=_snippet(candidate.text or candidate.title),
            paper=paper_context,
            title=candidate.title,
            note_kind=candidate.note_kind,
            debug=debug_entries,
        )

    image_url = f"/api/v1/figures/{group.result_id}/image" if candidate.image_blob else None
    return SearchHit(
        type="figure",
        id=group.result_id,
        score=group.score,
        snippet=_snippet(candidate.caption or candidate.ocr_text or candidate.figure_label),
        paper=paper_context,
        figure_label=candidate.figure_label,
        caption=candidate.caption,
        ocr_text=candidate.ocr_text,
        page=candidate.page,
        image_url=image_url,
        debug=debug_entries,
    )


def fuse_ranked_lists(
    ranked_lists: Sequence[RankedCandidateList],
    *,
    rrf_k: int = 60,
    debug: bool = False,
) -> tuple[SearchHit, ...]:
    """Fuse per-source candidate lists with RRF and group them by result.

    Ranks are 1-based within each source. Duplicate results inside one source
    list keep their best (first) rank; chunk candidates are grouped under
    their paper together with paper-index hits. The returned hits are sorted
    by fused RRF score descending with a deterministic type/id tie-break.
    """

    if isinstance(rrf_k, bool) or not isinstance(rrf_k, int) or rrf_k < 1:
        raise ValueError("rrf_k must be a positive integer")
    groups: dict[tuple[SearchType, str], _Group] = {}
    for ranked in ranked_lists:
        seen: set[tuple[SearchType, str]] = set()
        for rank, candidate in enumerate(ranked.candidates, start=1):
            key = _result_key(candidate)
            if key in seen:
                continue
            seen.add(key)
            rrf_score = 1.0 / (rrf_k + rank)
            group = groups.get(key)
            if group is None:
                group = _Group(hit_type=key[0], result_id=key[1], contributions=[])
                groups[key] = group
            group.contributions.append(
                _Contribution(
                    source=ranked.source,
                    rank=rank,
                    score=candidate.score,
                    rrf_score=rrf_score,
                    candidate=candidate,
                )
            )
    hits = [_build_hit(group, debug=debug) for group in groups.values()]
    hits.sort(key=lambda hit: (-hit.score, _TYPE_ORDER[hit.type], hit.id))
    return tuple(hits)
