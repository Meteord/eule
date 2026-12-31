"""Deterministic related papers derived from a bounded graph walk (ADR 0020).

The related endpoint is read-only: it seeds the walk with the target paper and
the paper's attached notes, walks explicit and derived edges on read, maps
reached note/section/figure nodes back to their owning paper, and aggregates
explainable reasons and the best path score per related paper. Nothing is
written to the graph.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.search.graph_models import NODE_TYPE_ORDER, GraphNode, GraphRepositoryProtocol
from app.search.walk import (
    GraphWalkService,
    WalkNodeResult,
    WalkPathStep,
    WalkSeed,
)

DEFAULT_RELATED_LIMIT = 10
MAX_RELATED_LIMIT = 100
DEFAULT_RELATED_NOTE_SEED_WEIGHT = 0.8


@dataclass(frozen=True, slots=True)
class RelatedReason:
    type: str
    description: str
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class RelatedPaper:
    paper_id: str
    title: str | None
    year: int | None
    venue: str | None
    score: float
    reasons: tuple[RelatedReason, ...]


@dataclass(frozen=True, slots=True)
class RelatedPapersPage:
    items: tuple[RelatedPaper, ...]
    limit: int
    offset: int
    total: int


_REASON_TYPES: dict[str, str] = {
    "CITES_FORWARD": "citation",
    "CITES_BACKWARD": "citation",
    "NOTE_CITES": "note_citation",
    "CO_CITATION": "co_citation",
    "BIBLIOGRAPHIC_COUPLING": "bibliographic_coupling",
    "SHARED_AUTHOR": "shared_author",
    "AUTHORED": "shared_author",
    "SHARED_CATEGORY": "shared_category",
    "IN_CATEGORY": "shared_category",
    "NOTE_SUPPORTS": "note_link",
    "NOTE_CONTRADICTS": "note_link",
    "NOTE_REFINES": "note_link",
    "NOTE_RELATED_TO": "note_link",
    "SHARED_CLAIM_SUBJECT": "claim_link",
    "SHARED_CLAIM_PREDICATE": "claim_link",
    "VECTOR_KNN": "vector_similarity",
    "RATED": "rating",
}


def _reason_for_step(step: WalkPathStep) -> RelatedReason | None:
    reason_type = _REASON_TYPES.get(step.edge_type)
    if reason_type is None:
        return None
    detail = step.detail
    if step.edge_type == "CITES_FORWARD":
        description = "Seed paper cites this paper"
    elif step.edge_type == "CITES_BACKWARD":
        description = "This paper cites the seed paper"
    elif step.edge_type == "NOTE_CITES":
        description = "A linked note cites this paper"
    elif step.edge_type == "CO_CITATION":
        description = "Co-cited with the seed paper"
        if detail:
            description = f"{description} ({detail})"
    elif step.edge_type == "BIBLIOGRAPHIC_COUPLING":
        description = "Bibliographic coupling with the seed paper"
        if detail:
            description = f"{description} ({detail})"
    elif step.edge_type in {"SHARED_AUTHOR", "AUTHORED"}:
        description = "Shares an author with the seed paper"
        if detail:
            description = f"{description}: {detail}"
    elif step.edge_type in {"SHARED_CATEGORY", "IN_CATEGORY"}:
        description = "Shares a category with the seed paper"
        if detail:
            description = f"{description}: {detail}"
    elif step.edge_type.startswith("NOTE_"):
        relation = step.edge_type.removeprefix("NOTE_")
        description = f"Linked note ({relation})"
        if detail:
            description = f"{description}: {detail}"
    elif step.edge_type == "SHARED_CLAIM_SUBJECT":
        description = "Shares a claim subject"
        if detail:
            description = f"{description}: {detail}"
    elif step.edge_type == "SHARED_CLAIM_PREDICATE":
        description = "Shares a claim predicate"
        if detail:
            description = f"{description}: {detail}"
    elif step.edge_type == "VECTOR_KNN":
        description = "Similar embedding"
        if detail:
            description = f"{description} ({detail})"
    elif step.edge_type == "RATED":
        description = "Rated by the same user"
    else:  # pragma: no cover - mapping and branches stay in sync
        description = step.edge_type.replace("_", " ").lower()
    return RelatedReason(type=reason_type, description=description, detail=detail)


def _reasons_from_path(path: tuple[WalkPathStep, ...]) -> tuple[RelatedReason, ...]:
    for step in reversed(path):
        reason = _reason_for_step(step)
        if reason is not None:
            return (reason,)
    return ()


@dataclass(slots=True)
class _RelatedAccumulator:
    paper_id: str
    title: str | None
    year: int | None
    venue: str | None
    score: float
    reasons: dict[tuple[str, str, str], RelatedReason]


def _candidate_paper(node: GraphNode) -> tuple[str, str | None, int | None, str | None] | None:
    if node.type == "Paper":
        return (node.id, node.label, node.paper_year, node.paper_venue)
    if node.paper_id is not None:
        return (node.paper_id, node.paper_title, node.paper_year, node.paper_venue)
    return None


def _fill_metadata(
    accumulator: _RelatedAccumulator, title: str | None, year: int | None, venue: str | None
) -> None:
    if accumulator.title is None and title is not None:
        accumulator.title = title
    if accumulator.year is None and year is not None:
        accumulator.year = year
    if accumulator.venue is None and venue is not None:
        accumulator.venue = venue


class RelatedPapersService:
    """Rank related papers with reasons from the deterministic graph walk."""

    def __init__(
        self,
        *,
        repository: GraphRepositoryProtocol,
        walk_service: GraphWalkService,
        note_seed_weight: float = DEFAULT_RELATED_NOTE_SEED_WEIGHT,
    ) -> None:
        if (
            isinstance(note_seed_weight, bool)
            or not isinstance(note_seed_weight, (int, float))
            or not math.isfinite(float(note_seed_weight))
            or note_seed_weight <= 0
        ):
            raise ValueError("note_seed_weight must be a positive finite number")
        self._repository = repository
        self._walk_service = walk_service
        self._note_seed_weight = float(note_seed_weight)

    @property
    def repository(self) -> GraphRepositoryProtocol:
        return self._repository

    @property
    def walk_service(self) -> GraphWalkService:
        return self._walk_service

    def _aggregate(
        self, paper_id: str, walk_nodes: tuple[WalkNodeResult, ...]
    ) -> list[_RelatedAccumulator]:
        accumulators: dict[str, _RelatedAccumulator] = {}
        for result in walk_nodes:
            candidate = _candidate_paper(result.node)
            if candidate is None:
                continue
            related_paper_id, title, year, venue = candidate
            if related_paper_id == paper_id:
                continue
            reasons = _reasons_from_path(result.path)
            if not reasons:
                continue
            accumulator = accumulators.get(related_paper_id)
            if accumulator is None:
                accumulator = _RelatedAccumulator(
                    paper_id=related_paper_id,
                    title=title,
                    year=year,
                    venue=venue,
                    score=result.score,
                    reasons={},
                )
                accumulators[related_paper_id] = accumulator
            else:
                accumulator.score = max(accumulator.score, result.score)
                _fill_metadata(accumulator, title, year, venue)
            for reason in reasons:
                accumulator.reasons[(reason.type, reason.description, reason.detail or "")] = reason
        return sorted(
            accumulators.values(),
            key=lambda item: (
                -item.score,
                NODE_TYPE_ORDER.get("Paper", len(NODE_TYPE_ORDER)),
                item.paper_id,
            ),
        )

    def related(
        self,
        paper_id: str,
        *,
        limit: int = DEFAULT_RELATED_LIMIT,
        offset: int = 0,
    ) -> RelatedPapersPage | None:
        """Return deterministic related papers, or ``None`` when the paper is missing."""

        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_RELATED_LIMIT
        ):
            raise ValueError(f"limit must be between 1 and {MAX_RELATED_LIMIT}")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if not isinstance(paper_id, str) or not paper_id.strip():
            return None
        cleaned_id = paper_id.strip()
        paper = self._repository.get_node("Paper", cleaned_id)
        if paper is None:
            return None
        seeds = [
            WalkSeed(node_type="Paper", node_id=cleaned_id, weight=1.0, reason="anchor"),
        ]
        for note in self._repository.paper_notes(cleaned_id):
            seeds.append(
                WalkSeed(
                    node_type="Note",
                    node_id=note.id,
                    weight=self._note_seed_weight,
                    reason="paper_note",
                )
            )
        walk_result = self._walk_service.walk(seeds)
        accumulators = self._aggregate(cleaned_id, walk_result.nodes)
        total = len(accumulators)
        page = accumulators[offset : offset + limit]
        items = tuple(
            RelatedPaper(
                paper_id=item.paper_id,
                title=item.title,
                year=item.year,
                venue=item.venue,
                score=item.score,
                reasons=tuple(item.reasons[key] for key in sorted(item.reasons)),
            )
            for item in page
        )
        return RelatedPapersPage(items=items, limit=limit, offset=offset, total=total)
