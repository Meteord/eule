"""Offline test doubles for graph-aware retrieval repositories."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.search.graph_models import (
    AnchorCandidates,
    GraphNode,
    NodeType,
    PaperAnchorCandidate,
    WalkEdge,
)


def make_graph_node(
    node_type: NodeType,
    node_id: str,
    *,
    label: str | None = None,
    paper_id: str | None = None,
    paper_title: str | None = None,
    paper_year: int | None = None,
    paper_venue: str | None = None,
    kind: str | None = None,
    claim_subject: str | None = None,
    claim_predicate: str | None = None,
    claim_value: str | None = None,
) -> GraphNode:
    if node_type == "Paper" and paper_id is None:
        paper_id = node_id
        paper_title = paper_title or label
    return GraphNode(
        type=node_type,
        id=node_id,
        label=label,
        paper_id=paper_id,
        paper_title=paper_title,
        paper_year=paper_year,
        paper_venue=paper_venue,
        kind=kind,
        claim_subject=claim_subject,
        claim_predicate=claim_predicate,
        claim_value=claim_value,
    )


@dataclass
class FakeGraphRepository:
    """In-memory read-only graph repository mirroring the walk protocol."""

    nodes: dict[tuple[str, str], GraphNode] = field(default_factory=dict)
    edges: dict[tuple[str, str], list[WalkEdge]] = field(default_factory=dict)
    notes_by_paper: dict[str, tuple[GraphNode, ...]] = field(default_factory=dict)
    candidates: AnchorCandidates = field(default_factory=AnchorCandidates)
    neighbor_calls: list[tuple[tuple[str, str], int, float]] = field(default_factory=list)

    def add_node(self, node: GraphNode) -> GraphNode:
        self.nodes[node.key] = node
        return node

    def add_edge(
        self,
        source: GraphNode,
        target: GraphNode,
        edge_type: str,
        *,
        factor: float = 1.0,
        detail: str | None = None,
    ) -> None:
        if source.key not in self.nodes:
            self.add_node(source)
        if target.key not in self.nodes:
            self.add_node(target)
        self.edges.setdefault(source.key, []).append(
            WalkEdge(edge_type=edge_type, target=target, factor=factor, detail=detail)
        )

    def set_paper_notes(self, paper_id: str, notes: Sequence[GraphNode]) -> None:
        self.notes_by_paper[paper_id] = tuple(notes)

    def set_candidates(
        self,
        *,
        papers: Iterable[PaperAnchorCandidate | Mapping[str, Any]] | None = None,
        authors: Iterable[GraphNode] = (),
        categories: Iterable[GraphNode] = (),
    ) -> None:
        paper_candidates: list[PaperAnchorCandidate] = []
        for paper in papers or ():
            if isinstance(paper, PaperAnchorCandidate):
                paper_candidates.append(paper)
            else:
                paper_candidates.append(PaperAnchorCandidate(**paper))
        self.candidates = AnchorCandidates(
            papers=tuple(paper_candidates),
            authors=tuple(authors),
            categories=tuple(categories),
        )

    def get_node(self, node_type: NodeType, node_id: str) -> GraphNode | None:
        return self.nodes.get((node_type, node_id))

    def neighbors(
        self,
        node: GraphNode,
        *,
        vector_k: int,
        vector_min_similarity: float,
    ) -> tuple[WalkEdge, ...]:
        self.neighbor_calls.append((node.key, vector_k, vector_min_similarity))
        return tuple(self.edges.get(node.key, ()))

    def paper_notes(self, paper_id: str) -> tuple[GraphNode, ...]:
        return self.notes_by_paper.get(paper_id, ())

    def anchor_candidates(self) -> AnchorCandidates:
        return self.candidates
