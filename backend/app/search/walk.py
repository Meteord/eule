"""Deterministic bounded weighted expansion over the curated graph (ADR 0020).

The walk is a pure application-layer algorithm over a read-only repository.
It is cycle-safe (each node is visited at most once), produces a best path per
node, respects a hop limit and node budget, and sorts every tie deterministically
by score, node type and node id so repeated requests and shuffled repository
rows return identical results. Chunks are never walk nodes.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.search.graph_models import (
    DEFAULT_EDGE_WEIGHTS,
    NODE_TYPE_ORDER,
    NODE_TYPES,
    GraphNode,
    GraphRepositoryProtocol,
    NodeType,
    WalkEdge,
    describe_edge,
    parse_edge_weight_overrides,
)

DEFAULT_MAX_HOPS = 3
DEFAULT_NODE_BUDGET = 30
DEFAULT_DECAY = 0.7
DEFAULT_VECTOR_K = 5
DEFAULT_VECTOR_MIN_SIMILARITY = 0.0
MAX_WALK_HOPS = 10
MAX_NODE_BUDGET = 500


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


@dataclass(frozen=True, slots=True)
class WalkConfig:
    """Weights, decay and safety budgets for one walk service."""

    max_hops: int = DEFAULT_MAX_HOPS
    node_budget: int = DEFAULT_NODE_BUDGET
    decay: float = DEFAULT_DECAY
    vector_k: int = DEFAULT_VECTOR_K
    vector_min_similarity: float = DEFAULT_VECTOR_MIN_SIMILARITY
    edge_weights: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_EDGE_WEIGHTS))

    def __post_init__(self) -> None:
        if not _is_positive_int(self.max_hops) or self.max_hops > MAX_WALK_HOPS:
            raise ValueError(f"max_hops must be an integer between 1 and {MAX_WALK_HOPS}")
        if not _is_positive_int(self.node_budget) or self.node_budget > MAX_NODE_BUDGET:
            raise ValueError(f"node_budget must be an integer between 1 and {MAX_NODE_BUDGET}")
        if (
            isinstance(self.decay, bool)
            or not isinstance(self.decay, (int, float))
            or not math.isfinite(float(self.decay))
            or not 0 < float(self.decay) <= 1
        ):
            raise ValueError("decay must be a finite number greater than 0 and at most 1")
        if not _is_positive_int(self.vector_k) or self.vector_k > 100:
            raise ValueError("vector_k must be an integer between 1 and 100")
        minimum = float(self.vector_min_similarity)
        if not math.isfinite(minimum) or not -1.0 <= minimum <= 1.0:
            raise ValueError("vector_min_similarity must be between -1 and 1")
        if not isinstance(self.edge_weights, Mapping):
            raise ValueError("edge_weights must be a mapping")
        overrides = parse_edge_weight_overrides(dict(self.edge_weights))
        merged = {**DEFAULT_EDGE_WEIGHTS, **overrides}
        object.__setattr__(self, "decay", float(self.decay))
        object.__setattr__(self, "vector_min_similarity", minimum)
        object.__setattr__(
            self,
            "edge_weights",
            {key: float(merged[key]) for key in sorted(merged)},
        )

    @classmethod
    def from_settings(cls, settings: Any) -> WalkConfig:
        return cls(
            max_hops=int(getattr(settings, "graph_walk_max_hops", DEFAULT_MAX_HOPS)),
            node_budget=int(getattr(settings, "graph_walk_max_nodes", DEFAULT_NODE_BUDGET)),
            decay=float(getattr(settings, "graph_walk_decay", DEFAULT_DECAY)),
            edge_weights=dict(getattr(settings, "graph_walk_edge_weights", {}) or {}),
        )

    def weight_for(self, edge_type: str) -> float:
        return float(self.edge_weights.get(edge_type, 0.0))


@dataclass(frozen=True, slots=True)
class WalkSeed:
    """A weighted anchor node for a walk."""

    node_type: NodeType
    node_id: str
    weight: float = 1.0
    reason: str = "anchor"


@dataclass(frozen=True, slots=True)
class WalkPathStep:
    edge_type: str
    from_type: NodeType
    from_id: str
    to_type: NodeType
    to_id: str
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class WalkNodeResult:
    node: GraphNode
    score: float
    depth: int
    path: tuple[WalkPathStep, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class WalkResult:
    nodes: tuple[WalkNodeResult, ...]
    max_hops: int
    node_budget: int


@dataclass(frozen=True, slots=True)
class _Proposal:
    node: GraphNode
    score: float
    depth: int
    path: tuple[WalkPathStep, ...]
    reason: str

    @property
    def signature(self) -> tuple[tuple[str, str, str, str, str, str], ...]:
        return tuple(
            (
                step.edge_type,
                step.from_type,
                step.from_id,
                step.to_type,
                step.to_id,
                step.detail or "",
            )
            for step in self.path
        )

    @property
    def sort_key(self) -> tuple[float, int, str]:
        return (
            -self.score,
            NODE_TYPE_ORDER.get(self.node.type, len(NODE_TYPES)),
            self.node.id,
        )


def _edge_reason(edge: WalkEdge) -> str:
    description = describe_edge(edge.edge_type)
    return f"{description}: {edge.detail}" if edge.detail else description


class GraphWalkService:
    """Run bounded weighted walks from seed nodes over the graph repository."""

    def __init__(
        self,
        *,
        repository: GraphRepositoryProtocol,
        config: WalkConfig | None = None,
    ) -> None:
        self._repository = repository
        self._config = config or WalkConfig()

    @property
    def config(self) -> WalkConfig:
        return self._config

    @property
    def repository(self) -> GraphRepositoryProtocol:
        return self._repository

    def _normalize_seeds(self, seeds: Sequence[WalkSeed]) -> list[WalkSeed]:
        normalized: dict[tuple[str, str], WalkSeed] = {}
        for seed in seeds:
            if seed.node_type not in NODE_TYPES:
                raise ValueError(f"Unknown walk node type: {seed.node_type!r}")
            if not isinstance(seed.node_id, str) or not seed.node_id.strip():
                continue
            if (
                isinstance(seed.weight, bool)
                or not isinstance(seed.weight, (int, float))
                or not math.isfinite(float(seed.weight))
                or seed.weight <= 0
            ):
                continue
            cleaned_id = seed.node_id.strip()
            key = (seed.node_type, cleaned_id)
            candidate = WalkSeed(
                node_type=seed.node_type,
                node_id=cleaned_id,
                weight=float(seed.weight),
                reason=seed.reason or "anchor",
            )
            existing = normalized.get(key)
            if existing is None or (candidate.weight, candidate.reason) > (
                existing.weight,
                existing.reason,
            ):
                normalized[key] = candidate
        return sorted(
            normalized.values(),
            key=lambda seed: (
                -seed.weight,
                NODE_TYPE_ORDER.get(seed.node_type, len(NODE_TYPES)),
                seed.node_id,
                seed.reason,
            ),
        )

    def walk(
        self,
        seeds: Sequence[WalkSeed],
        *,
        max_hops: int | None = None,
        node_budget: int | None = None,
    ) -> WalkResult:
        hops = self._config.max_hops if max_hops is None else max_hops
        budget = self._config.node_budget if node_budget is None else node_budget
        if not _is_positive_int(hops) or hops > MAX_WALK_HOPS:
            raise ValueError(f"max_hops must be an integer between 1 and {MAX_WALK_HOPS}")
        if not _is_positive_int(budget) or budget > MAX_NODE_BUDGET:
            raise ValueError(f"node_budget must be an integer between 1 and {MAX_NODE_BUDGET}")

        results: dict[tuple[str, str], WalkNodeResult] = {}
        frontier: list[WalkNodeResult] = []
        for seed in self._normalize_seeds(seeds):
            if len(results) >= budget:
                break
            node = self._repository.get_node(seed.node_type, seed.node_id)
            if node is None or node.key in results:
                continue
            result = WalkNodeResult(
                node=node,
                score=seed.weight,
                depth=0,
                path=(),
                reason=seed.reason,
            )
            results[node.key] = result
            frontier.append(result)

        for depth in range(1, hops + 1):
            if not frontier or len(results) >= budget:
                break
            proposals: dict[tuple[str, str], _Proposal] = {}
            for parent in sorted(
                frontier,
                key=lambda item: (
                    -item.score,
                    NODE_TYPE_ORDER.get(item.node.type, len(NODE_TYPES)),
                    item.node.id,
                ),
            ):
                edges = self._repository.neighbors(
                    parent.node,
                    vector_k=self._config.vector_k,
                    vector_min_similarity=self._config.vector_min_similarity,
                )
                sorted_edges = sorted(
                    edges,
                    key=lambda edge: (
                        NODE_TYPE_ORDER.get(edge.target.type, len(NODE_TYPES)),
                        edge.target.id,
                        edge.edge_type,
                        edge.detail or "",
                    ),
                )
                for edge in sorted_edges:
                    target = edge.target
                    if target.type not in NODE_TYPES:
                        continue
                    if target.key in results:
                        continue
                    edge_weight = self._config.weight_for(edge.edge_type)
                    factor = float(edge.factor)
                    if (
                        edge_weight <= 0
                        or not math.isfinite(factor)
                        or factor <= 0
                        or not math.isfinite(float(parent.score))
                    ):
                        continue
                    score = parent.score * edge_weight * factor * self._config.decay
                    if not math.isfinite(score) or score <= 0:
                        continue
                    step = WalkPathStep(
                        edge_type=edge.edge_type,
                        from_type=parent.node.type,
                        from_id=parent.node.id,
                        to_type=target.type,
                        to_id=target.id,
                        detail=edge.detail,
                    )
                    proposal = _Proposal(
                        node=target,
                        score=score,
                        depth=depth,
                        path=parent.path + (step,),
                        reason=_edge_reason(edge),
                    )
                    existing = proposals.get(target.key)
                    if existing is None or (
                        proposal.score > existing.score
                        or (
                            proposal.score == existing.score
                            and proposal.signature < existing.signature
                        )
                    ):
                        proposals[target.key] = proposal

            selected: list[WalkNodeResult] = []
            for proposal in sorted(proposals.values(), key=lambda item: item.sort_key):
                if len(results) >= budget:
                    break
                if proposal.node.key in results:
                    continue
                result = WalkNodeResult(
                    node=proposal.node,
                    score=proposal.score,
                    depth=proposal.depth,
                    path=proposal.path,
                    reason=proposal.reason,
                )
                results[proposal.node.key] = result
                selected.append(result)
            frontier = selected

        ordered = sorted(
            results.values(),
            key=lambda item: (
                -item.score,
                NODE_TYPE_ORDER.get(item.node.type, len(NODE_TYPES)),
                item.node.id,
            ),
        )
        return WalkResult(
            nodes=tuple(ordered),
            max_hops=hops,
            node_budget=budget,
        )
