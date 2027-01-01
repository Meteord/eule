"""Offline retrieval metrics for the evaluation harness (ADR 0009).

The functions here are pure and operate on ranked hits plus resolved relevance
targets, so metric calculations are unit-tested without Neo4j, embedding
providers or the search service. A hit matches a target when its result type
and node id match; paper targets with a section additionally require the hit's
section context (the best chunk section) to match that section id.

Metrics per query:

- ``recall_at_k``: fraction of expected targets retrieved in the top ``k``.
- ``mrr``: reciprocal rank of the first relevant hit in the ranked list.
- ``ndcg_at_10``: graded nDCG@10 with gain ``2**relevance - 1``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from app.search.models import SearchResult, SearchType


@dataclass(frozen=True, slots=True)
class RankedHit:
    """The identity fields of one search hit relevant to evaluation."""

    type: SearchType
    id: str
    section_id: str | None = None


@dataclass(frozen=True, slots=True)
class TargetIdentity:
    """Resolved graph identity of one expected result."""

    result_type: SearchType
    id: str
    section_id: str | None = None


@dataclass(frozen=True, slots=True)
class RelevanceTarget:
    """An expected result with its graded relevance (default 1)."""

    identity: TargetIdentity
    relevance: int = 1

    def __post_init__(self) -> None:
        if (
            isinstance(self.relevance, bool)
            or not isinstance(self.relevance, int)
            or self.relevance < 1
        ):
            raise ValueError("relevance must be a positive integer")


@dataclass(frozen=True, slots=True)
class QueryMetrics:
    recall_at_k: float
    mrr: float
    ndcg_at_10: float


@dataclass(frozen=True, slots=True)
class MetricSummary:
    queries: int
    recall_at_k: float
    mrr: float
    ndcg_at_10: float

    def to_dict(self) -> dict[str, int | float]:
        return {
            "queries": self.queries,
            "recall_at_k": round(self.recall_at_k, 6),
            "mrr": round(self.mrr, 6),
            "ndcg_at_10": round(self.ndcg_at_10, 6),
        }


def ranked_hits_from_result(result: SearchResult) -> tuple[RankedHit, ...]:
    """Adapt a ``SearchResult`` from the real search service."""

    return tuple(
        RankedHit(
            type=hit.type,
            id=hit.id,
            section_id=hit.section.id if hit.section is not None else None,
        )
        for hit in result.hits
    )


def _matches(hit: RankedHit, identity: TargetIdentity) -> bool:
    if hit.type != identity.result_type:
        return False
    if hit.id != identity.id:
        return False
    if identity.section_id is not None:
        return hit.type == "paper" and hit.section_id == identity.section_id
    return True


def match_targets(
    hits: Sequence[RankedHit],
    targets: Sequence[RelevanceTarget],
    *,
    cutoff: int | None = None,
) -> tuple[int | None, ...]:
    """Return the ``targets`` index matched at each rank, or ``None``.

    Each expected target can be matched at most once; duplicate hits of the
    same target therefore do not inflate recall or nDCG. When ``cutoff`` is
    provided only the first ``cutoff`` hits are considered.
    """

    selected = hits if cutoff is None else hits[:cutoff]
    matched_targets: set[int] = set()
    matches: list[int | None] = []
    for hit in selected:
        match_index: int | None = None
        for index, target in enumerate(targets):
            if index in matched_targets:
                continue
            if _matches(hit, target.identity):
                match_index = index
                matched_targets.add(index)
                break
        matches.append(match_index)
    return tuple(matches)


def recall_at_k(
    hits: Sequence[RankedHit],
    targets: Sequence[RelevanceTarget],
    *,
    k: int,
) -> float:
    if not targets:
        raise ValueError("at least one relevance target is required")
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError("k must be a positive integer")
    matches = match_targets(hits, targets, cutoff=k)
    retrieved = sum(1 for match in matches if match is not None)
    return retrieved / len(targets)


def reciprocal_rank(
    hits: Sequence[RankedHit],
    targets: Sequence[RelevanceTarget],
) -> float:
    if not targets:
        raise ValueError("at least one relevance target is required")
    matches = match_targets(hits, targets)
    for rank, match in enumerate(matches, start=1):
        if match is not None:
            return 1.0 / rank
    return 0.0


def _dcg(grades: Sequence[int]) -> float:
    return math.fsum(
        ((2**grade) - 1) / math.log2(rank + 1) for rank, grade in enumerate(grades, start=1)
    )


def ndcg_at_k(
    hits: Sequence[RankedHit],
    targets: Sequence[RelevanceTarget],
    *,
    k: int = 10,
) -> float:
    if not targets:
        raise ValueError("at least one relevance target is required")
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError("k must be a positive integer")
    matches = match_targets(hits, targets, cutoff=k)
    grades = [targets[match].relevance if match is not None else 0 for match in matches[:k]]
    ideal_grades = sorted((target.relevance for target in targets), reverse=True)[:k]
    ideal = _dcg(ideal_grades)
    if ideal == 0:
        return 0.0
    return _dcg(grades) / ideal


def evaluate_ranking(
    hits: Sequence[RankedHit],
    targets: Sequence[RelevanceTarget],
    *,
    k: int = 10,
    ndcg_k: int = 10,
) -> QueryMetrics:
    return QueryMetrics(
        recall_at_k=recall_at_k(hits, targets, k=k),
        mrr=reciprocal_rank(hits, targets),
        ndcg_at_10=ndcg_at_k(hits, targets, k=ndcg_k),
    )


def summarize_metrics(metrics: Sequence[QueryMetrics]) -> MetricSummary:
    """Macro-average query metrics; an empty group yields zeroes."""

    count = len(metrics)
    if count == 0:
        return MetricSummary(queries=0, recall_at_k=0.0, mrr=0.0, ndcg_at_10=0.0)
    return MetricSummary(
        queries=count,
        recall_at_k=math.fsum(metric.recall_at_k for metric in metrics) / count,
        mrr=math.fsum(metric.mrr for metric in metrics) / count,
        ndcg_at_10=math.fsum(metric.ndcg_at_10 for metric in metrics) / count,
    )
