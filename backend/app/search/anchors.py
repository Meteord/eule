"""Deterministic entity-mention linking to graph anchor nodes (ADR 0020).

Mentions of a paper title, DOI/arXiv/OpenAlex identifier, author name or
category name resolve to existing graph nodes only. Normalization is
case/whitespace/punctuation insensitive; ambiguous mentions (more than one
candidate node) and unknown mentions resolve to nothing. The service is
read-only and has no LLM or embedding dependency, so issue #55 agent tools can
call :meth:`EntityAnchorService.resolve_text` or
:func:`resolve_entity_mentions` directly.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from app.graph.papers import normalize_arxiv_id, normalize_doi, normalize_openalex_id
from app.search.graph_models import (
    NODE_TYPE_ORDER,
    NODE_TYPES,
    AnchorCandidates,
    GraphNode,
    GraphRepositoryProtocol,
)
from app.search.walk import WalkSeed

AnchorMatch = str

_TRAILING_PUNCTUATION = ".,;:!?)]}\"'"
_DOI_PATTERN = re.compile(r"(?i)(10\.\d{4,9}/[^\s<>\"']+)")
_ARXIV_URL_PATTERN = re.compile(
    r"(?i)https?://(?:export\.)?arxiv\.org/(?:abs|pdf)/"
    r"([a-z\-]+(?:\.[a-z]{2})?/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?"
)
_ARXIV_PATTERN = re.compile(
    r"(?i)(?<![a-z0-9])(?:arxiv:\s*)?"
    r"((?:[a-z\-]+(?:\.[a-z]{2})?/\d{7})|(?:\d{4}\.\d{4,5}))(?:v\d+)?(?![0-9])"
)
_OPENALEX_URL_PATTERN = re.compile(r"(?i)https?://openalex\.org/(w\d+)")
_OPENALEX_PATTERN = re.compile(r"(?i)(?<![a-z0-9])(?:openalex:\s*)?(w\d{6,})(?![0-9])")
_NON_WORD_PATTERN = re.compile(r"[^\w\s]+", re.UNICODE)
_WHITESPACE_PATTERN = re.compile(r"\s+")


def normalize_entity_text(value: str) -> str:
    """Normalize titles, author names and category names for matching."""

    text = unicodedata.normalize("NFKC", value).casefold()
    text = _NON_WORD_PATTERN.sub(" ", text)
    return _WHITESPACE_PATTERN.sub(" ", text).strip()


def _clean_identifier_text(value: str) -> str:
    cleaned = value.strip()
    while cleaned and cleaned[-1] in _TRAILING_PUNCTUATION:
        cleaned = cleaned[:-1]
    return cleaned.strip()


@dataclass(frozen=True, slots=True)
class EntityAnchor:
    """A resolved entity mention with its evidence."""

    node: GraphNode
    matched_by: AnchorMatch
    mention: str
    weight: float = 1.0

    def to_seed(self, *, weight: float | None = None) -> WalkSeed:
        resolved_weight = self.weight if weight is None else weight
        return WalkSeed(
            node_type=self.node.type,
            node_id=self.node.id,
            weight=resolved_weight,
            reason=f"entity:{self.matched_by}",
        )


class EntityAnchorService:
    """Resolve mentions to graph nodes through the read-only repository."""

    def __init__(
        self,
        *,
        repository: GraphRepositoryProtocol,
        anchor_weight: float = 1.0,
    ) -> None:
        if (
            isinstance(anchor_weight, bool)
            or not isinstance(anchor_weight, (int, float))
            or not math.isfinite(float(anchor_weight))
            or anchor_weight <= 0
        ):
            raise ValueError("anchor_weight must be a positive finite number")
        self._repository = repository
        self._anchor_weight = float(anchor_weight)

    @property
    def repository(self) -> GraphRepositoryProtocol:
        return self._repository

    @staticmethod
    def _indexes(
        candidates: AnchorCandidates,
    ) -> tuple[dict[str, dict[str, list[GraphNode]]], dict[str, list[tuple[str, GraphNode]]]]:
        identifier_nodes: dict[str, dict[str, list[GraphNode]]] = {
            "doi": {},
            "arxiv_id": {},
            "openalex_id": {},
        }
        entities: dict[str, list[tuple[str, GraphNode]]] = {}
        for paper_candidate in candidates.papers:
            paper_node = GraphNode(
                type="Paper",
                id=paper_candidate.id,
                label=paper_candidate.title,
                paper_id=paper_candidate.id,
                paper_title=paper_candidate.title,
            )
            for kind, raw_value, normalizer in (
                ("doi", paper_candidate.doi, normalize_doi),
                ("arxiv_id", paper_candidate.arxiv_id, normalize_arxiv_id),
                ("openalex_id", paper_candidate.openalex_id, normalize_openalex_id),
            ):
                if raw_value is None:
                    continue
                normalized_value = normalizer(raw_value)
                if normalized_value is None:
                    continue
                identifier_nodes[kind].setdefault(normalized_value, []).append(paper_node)
            if paper_candidate.title:
                key = normalize_entity_text(paper_candidate.title)
                if key:
                    entities.setdefault(key, []).append(("paper_title", paper_node))
        for author in candidates.authors:
            if author.type != "Author" or not author.label:
                continue
            key = normalize_entity_text(author.label)
            if key:
                entities.setdefault(key, []).append(("author_name", author))
        for category in candidates.categories:
            if category.type != "Category" or not category.label:
                continue
            key = normalize_entity_text(category.label)
            if key:
                entities.setdefault(key, []).append(("category_name", category))
        return identifier_nodes, entities

    def _identifier_anchor(
        self,
        mention: str,
        *,
        identifier_nodes: dict[str, dict[str, list[GraphNode]]],
    ) -> EntityAnchor | None:
        cleaned = _clean_identifier_text(mention)
        if not cleaned:
            return None
        for kind, normalizer in (
            ("doi", normalize_doi),
            ("arxiv_id", normalize_arxiv_id),
            ("openalex_id", normalize_openalex_id),
        ):
            normalized = normalizer(cleaned)
            if normalized is None:
                continue
            matches = identifier_nodes[kind].get(normalized, [])
            unique = {node.key: node for node in matches}
            if len(unique) == 1:
                node = next(iter(unique.values()))
                return EntityAnchor(
                    node=node,
                    matched_by=kind,
                    mention=mention,
                    weight=self._anchor_weight,
                )
            if len(unique) > 1:
                return None
        return None

    @staticmethod
    def _entity_anchor(
        mention: str,
        entities: dict[str, list[tuple[str, GraphNode]]],
        *,
        weight: float,
    ) -> EntityAnchor | None:
        key = normalize_entity_text(mention)
        if not key:
            return None
        matches = entities.get(key, [])
        unique_nodes = {node.key: (kind, node) for kind, node in matches}
        if len(unique_nodes) != 1:
            return None
        _, (kind, node) = next(iter(unique_nodes.items()))
        return EntityAnchor(node=node, matched_by=kind, mention=mention, weight=weight)

    @staticmethod
    def _sort_anchors(anchors: dict[tuple[str, str], EntityAnchor]) -> tuple[EntityAnchor, ...]:
        return tuple(
            sorted(
                anchors.values(),
                key=lambda anchor: (
                    -anchor.weight,
                    NODE_TYPE_ORDER.get(anchor.node.type, len(NODE_TYPES)),
                    anchor.node.id,
                    anchor.matched_by,
                ),
            )
        )

    @staticmethod
    def _record_anchor(
        anchors: dict[tuple[str, str], EntityAnchor],
        anchor: EntityAnchor | None,
    ) -> None:
        if anchor is None:
            return
        existing = anchors.get(anchor.node.key)
        if existing is None or (anchor.matched_by, anchor.mention) < (
            existing.matched_by,
            existing.mention,
        ):
            anchors[anchor.node.key] = anchor

    def resolve_mentions(self, mentions: Sequence[str]) -> tuple[EntityAnchor, ...]:
        """Resolve explicit entity mentions; unknown/ambiguous mentions are dropped."""

        identifier_nodes, entities = self._indexes(self._repository.anchor_candidates())
        anchors: dict[tuple[str, str], EntityAnchor] = {}
        for mention in mentions:
            if not isinstance(mention, str) or not mention.strip():
                continue
            anchor = self._identifier_anchor(mention, identifier_nodes=identifier_nodes)
            if anchor is None:
                anchor = self._entity_anchor(mention, entities, weight=self._anchor_weight)
            self._record_anchor(anchors, anchor)
        return self._sort_anchors(anchors)

    def resolve_text(self, text: str) -> tuple[EntityAnchor, ...]:
        """Extract and resolve identifiers/known entity names from free text.

        This is the clean entry point for issue #55 agent tools. Only existing
        graph nodes are returned; ambiguous or unknown mentions produce nothing.
        """

        if not isinstance(text, str) or not text.strip():
            return ()
        identifier_nodes, entities = self._indexes(self._repository.anchor_candidates())
        anchors: dict[tuple[str, str], EntityAnchor] = {}

        identifier_mentions: list[str] = []
        for pattern in (
            _DOI_PATTERN,
            _ARXIV_URL_PATTERN,
            _ARXIV_PATTERN,
            _OPENALEX_URL_PATTERN,
            _OPENALEX_PATTERN,
        ):
            identifier_mentions.extend(match.group(0) for match in pattern.finditer(text))
        for mention in sorted(set(identifier_mentions)):
            self._record_anchor(
                anchors,
                self._identifier_anchor(mention, identifier_nodes=identifier_nodes),
            )

        normalized_text = normalize_entity_text(text)
        padded = f" {normalized_text} "
        for key in sorted(entities, key=lambda item: (-len(item), item)):
            if len({node.key for _, node in entities[key]}) != 1:
                continue
            if f" {key} " not in padded:
                continue
            self._record_anchor(
                anchors,
                self._entity_anchor(key, entities, weight=self._anchor_weight),
            )
        return self._sort_anchors(anchors)


def resolve_entity_mentions(
    text: str,
    *,
    service: EntityAnchorService,
) -> tuple[EntityAnchor, ...]:
    """Resolve paper/author/category/identifier mentions in free text."""

    return service.resolve_text(text)


__all__ = [
    "EntityAnchor",
    "EntityAnchorService",
    "normalize_entity_text",
    "resolve_entity_mentions",
]
