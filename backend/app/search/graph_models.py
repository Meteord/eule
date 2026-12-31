"""Typed models and defaults for deterministic graph-aware retrieval (ADR 0020).

The walk operates on ``Paper``, ``Section``, ``Note``, ``Figure``, ``Category``
and ``Author`` nodes. ``Chunk`` nodes stay the evidence unit and are never
returned or traversed by the walk. Explicit edges come from the stored graph;
derived edges are computed by the repository on read and never persisted.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

NodeType = Literal["Paper", "Section", "Note", "Figure", "Category", "Author"]

NODE_TYPES: tuple[NodeType, ...] = (
    "Paper",
    "Section",
    "Note",
    "Figure",
    "Category",
    "Author",
)

NODE_TYPE_ORDER: dict[str, int] = {node_type: index for index, node_type in enumerate(NODE_TYPES)}

EDGE_TYPES: tuple[str, ...] = (
    "CITES_FORWARD",
    "CITES_BACKWARD",
    "AUTHORED",
    "HAS_SECTION",
    "HAS_FIGURE",
    "PART_OF",
    "NOTE_SUPPORTS",
    "NOTE_CONTRADICTS",
    "NOTE_REFINES",
    "NOTE_RELATED_TO",
    "NOTE_CITES",
    "IN_CATEGORY",
    "RATED",
    "CO_CITATION",
    "BIBLIOGRAPHIC_COUPLING",
    "SHARED_AUTHOR",
    "SHARED_CATEGORY",
    "SHARED_CLAIM_SUBJECT",
    "SHARED_CLAIM_PREDICATE",
    "VECTOR_KNN",
)

# Code defaults from ADR 0020. Every edge weight is overridable through
# EULE_GRAPH_WALK_EDGE_WEIGHTS and WalkConfig.
DEFAULT_EDGE_WEIGHTS: dict[str, float] = {
    "CITES_FORWARD": 1.0,
    "CITES_BACKWARD": 1.0,
    "AUTHORED": 0.5,
    "HAS_SECTION": 0.45,
    "HAS_FIGURE": 0.4,
    "PART_OF": 0.6,
    "NOTE_SUPPORTS": 0.9,
    "NOTE_CONTRADICTS": 1.0,
    "NOTE_REFINES": 0.85,
    "NOTE_RELATED_TO": 0.75,
    "NOTE_CITES": 0.8,
    "IN_CATEGORY": 0.55,
    "RATED": 0.15,
    "CO_CITATION": 0.5,
    "BIBLIOGRAPHIC_COUPLING": 0.5,
    "SHARED_AUTHOR": 0.35,
    "SHARED_CATEGORY": 0.3,
    "SHARED_CLAIM_SUBJECT": 0.65,
    "SHARED_CLAIM_PREDICATE": 0.45,
    "VECTOR_KNN": 0.45,
}

EDGE_DESCRIPTIONS: dict[str, str] = {
    "CITES_FORWARD": "cites",
    "CITES_BACKWARD": "cited by",
    "AUTHORED": "authored",
    "HAS_SECTION": "has section",
    "HAS_FIGURE": "has figure",
    "PART_OF": "part of",
    "NOTE_SUPPORTS": "note supports",
    "NOTE_CONTRADICTS": "note contradicts",
    "NOTE_REFINES": "note refines",
    "NOTE_RELATED_TO": "note related to",
    "NOTE_CITES": "note cites",
    "IN_CATEGORY": "in category",
    "RATED": "rated",
    "CO_CITATION": "co-citation",
    "BIBLIOGRAPHIC_COUPLING": "bibliographic coupling",
    "SHARED_AUTHOR": "shared author",
    "SHARED_CATEGORY": "shared category",
    "SHARED_CLAIM_SUBJECT": "shared claim subject",
    "SHARED_CLAIM_PREDICATE": "shared claim predicate",
    "VECTOR_KNN": "vector similarity",
}


def parse_edge_weight_overrides(value: object) -> dict[str, float]:
    """Validate a JSON/object map of edge-weight overrides."""

    if value is None:
        return {}
    parsed: object = value
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return {}
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise ValueError("graph_walk_edge_weights must be a JSON object") from exc
    if not isinstance(parsed, Mapping):
        raise ValueError("graph_walk_edge_weights must be a JSON object")
    overrides: dict[str, float] = {}
    for key, raw_weight in parsed.items():
        if not isinstance(key, str) or key not in DEFAULT_EDGE_WEIGHTS:
            raise ValueError(f"Unknown graph walk edge type: {key!r}")
        if isinstance(raw_weight, bool) or not isinstance(raw_weight, (int, float)):
            raise ValueError(f"Edge weight for {key!r} must be a non-negative number")
        weight = float(raw_weight)
        if not math.isfinite(weight) or weight < 0:
            raise ValueError(f"Edge weight for {key!r} must be a non-negative finite number")
        overrides[key] = weight
    return dict(sorted(overrides.items()))


def describe_edge(edge_type: str) -> str:
    return EDGE_DESCRIPTIONS.get(edge_type, edge_type.lower().replace("_", " "))


@dataclass(frozen=True, slots=True)
class GraphNode:
    """One walk-graph node with the small metadata needed for explanations."""

    type: NodeType
    id: str
    label: str | None = None
    paper_id: str | None = None
    paper_title: str | None = None
    paper_year: int | None = None
    paper_venue: str | None = None
    kind: str | None = None
    claim_subject: str | None = None
    claim_predicate: str | None = None
    claim_value: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.type, self.id)


@dataclass(frozen=True, slots=True)
class WalkEdge:
    """A typed directed neighbor returned by the graph repository."""

    edge_type: str
    target: GraphNode
    factor: float = 1.0
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class PaperAnchorCandidate:
    id: str
    title: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None


@dataclass(frozen=True, slots=True)
class AnchorCandidates:
    papers: tuple[PaperAnchorCandidate, ...] = ()
    authors: tuple[GraphNode, ...] = ()
    categories: tuple[GraphNode, ...] = ()


class GraphRepositoryProtocol(Protocol):
    """Read-only graph access consumed by walk, anchors and related services."""

    def get_node(self, node_type: NodeType, node_id: str) -> GraphNode | None: ...

    def neighbors(
        self,
        node: GraphNode,
        *,
        vector_k: int,
        vector_min_similarity: float,
    ) -> tuple[WalkEdge, ...]: ...

    def paper_notes(self, paper_id: str) -> tuple[GraphNode, ...]: ...

    def anchor_candidates(self) -> AnchorCandidates: ...
