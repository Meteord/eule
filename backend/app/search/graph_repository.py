"""Read-only Neo4j implementation of the graph-aware retrieval repository.

All Cypher lives here and is parameterized. Explicit edges come from the stored
model; derived edges (co-citation, bibliographic coupling, shared author,
shared category, shared claim subject/predicate and vector kNN over paper/note
embeddings) are computed on read and never stored. There are no writes in this
module: every operation runs through ``run_read``.

The vector lookup borrows the ``db.index.vector.queryNodes`` + Cypher
post-processing pattern used by Neo4j's ``neo4j-graphrag-python`` retrievers,
while keeping the walk service independent of that package's result types.
``RATED`` is a weak peer signal between paper/note nodes rated by the same
user because ``User`` is not a walk node.
See the PR for the evaluation of ``VectorCypherRetriever`` /
``HybridCypherRetriever`` behind this service.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from app.graph.driver import GraphClient, GraphTransaction
from app.search.graph_models import (
    NODE_TYPE_ORDER,
    NODE_TYPES,
    AnchorCandidates,
    GraphNode,
    NodeType,
    PaperAnchorCandidate,
    WalkEdge,
)
from app.search.registry import EmbeddingSpaceRegistry, vector_index_name


@dataclass(frozen=True, slots=True)
class _RawEdge:
    edge_type: str
    target_type: NodeType
    target_id: str
    factor: float = 1.0
    detail: str | None = None


_PAPER_EDGE_QUERIES: tuple[str, ...] = (
    """
    MATCH (p:Paper {id: $id})-[:CITES]->(q:Paper)
    WHERE q.id <> $id
    RETURN DISTINCT 'CITES_FORWARD' AS edge_type, 'Paper' AS target_type,
           q.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (q:Paper)-[:CITES]->(p:Paper {id: $id})
    WHERE q.id <> $id
    RETURN DISTINCT 'CITES_BACKWARD' AS edge_type, 'Paper' AS target_type,
           q.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (a:Author)-[:AUTHORED]->(p:Paper {id: $id})
    RETURN DISTINCT 'AUTHORED' AS edge_type, 'Author' AS target_type,
           a.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (p:Paper {id: $id})-[:HAS_SECTION]->(s:Section)
    RETURN DISTINCT 'HAS_SECTION' AS edge_type, 'Section' AS target_type,
           s.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (p:Paper {id: $id})-[:HAS_FIGURE]->(f:Figure)
    RETURN DISTINCT 'HAS_FIGURE' AS edge_type, 'Figure' AS target_type,
           f.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (n:Note)-[:PART_OF]->(p:Paper {id: $id})
    RETURN DISTINCT 'PART_OF' AS edge_type, 'Note' AS target_type,
           n.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (p:Paper {id: $id})-[:IN_CATEGORY]->(c:Category)
    RETURN DISTINCT 'IN_CATEGORY' AS edge_type, 'Category' AS target_type,
           c.id AS target_id, 1.0 AS factor, c.name AS detail
    """,
    """
    MATCH (n:Note)-[:CITES]->(p:Paper {id: $id})
    RETURN DISTINCT 'NOTE_CITES' AS edge_type, 'Note' AS target_type,
           n.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (p:Paper {id: $id})<-[:RATED]-(u:User)-[rm:RATED]->(q:Paper)
    WHERE q.id <> $id
    WITH q, max(toFloat(rm.relevance) / 5.0) AS factor
    RETURN DISTINCT 'RATED' AS edge_type, 'Paper' AS target_type,
           q.id AS target_id, factor, 'same user rating' AS detail
    """,
    """
    MATCH (p:Paper {id: $id})<-[:RATED]-(u:User)-[rm:RATED]->(q:Note)
    WITH q, max(toFloat(rm.relevance) / 5.0) AS factor
    RETURN DISTINCT 'RATED' AS edge_type, 'Note' AS target_type,
           q.id AS target_id, factor, 'same user rating' AS detail
    """,
    """
    MATCH (c:Paper)-[:CITES]->(p:Paper {id: $id})
    WHERE c.id <> $id
    MATCH (c)-[:CITES]->(q:Paper)
    WHERE q.id <> $id AND q.id <> c.id
    WITH q, count(DISTINCT c) AS shared
    RETURN DISTINCT 'CO_CITATION' AS edge_type, 'Paper' AS target_type,
           q.id AS target_id, 1.0 AS factor,
           'shared citing papers: ' + toString(shared) AS detail
    """,
    """
    MATCH (p:Paper {id: $id})-[:CITES]->(r:Paper)
    WHERE r.id <> $id
    MATCH (q:Paper)-[:CITES]->(r)
    WHERE q.id <> $id AND q.id <> r
    WITH q, count(DISTINCT r) AS shared
    RETURN DISTINCT 'BIBLIOGRAPHIC_COUPLING' AS edge_type, 'Paper' AS target_type,
           q.id AS target_id, 1.0 AS factor,
           'shared references: ' + toString(shared) AS detail
    """,
    """
    MATCH (a:Author)-[:AUTHORED]->(p:Paper {id: $id})
    MATCH (a)-[:AUTHORED]->(q:Paper)
    WHERE q.id <> $id
    WITH q, min(a.name) AS example, count(DISTINCT a) AS shared
    RETURN DISTINCT 'SHARED_AUTHOR' AS edge_type, 'Paper' AS target_type,
           q.id AS target_id, 1.0 AS factor,
           example + CASE WHEN shared > 1
               THEN ' (+' + toString(shared - 1) + ' more)' ELSE '' END AS detail
    """,
    """
    MATCH (p:Paper {id: $id})-[:IN_CATEGORY]->(c:Category)<-[:IN_CATEGORY]-(q:Paper)
    WHERE q.id <> $id
    WITH q, min(c.name) AS example, count(DISTINCT c) AS shared
    RETURN DISTINCT 'SHARED_CATEGORY' AS edge_type, 'Paper' AS target_type,
           q.id AS target_id, 1.0 AS factor,
           example + CASE WHEN shared > 1
               THEN ' (+' + toString(shared - 1) + ' more)' ELSE '' END AS detail
    """,
)

_AUTHOR_EDGE_QUERIES: tuple[str, ...] = (
    """
    MATCH (a:Author {id: $id})-[:AUTHORED]->(p:Paper)
    RETURN DISTINCT 'AUTHORED' AS edge_type, 'Paper' AS target_type,
           p.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
)

_CATEGORY_EDGE_QUERIES: tuple[str, ...] = (
    """
    MATCH (c:Category {id: $id})<-[:SUBCATEGORY_OF*0..]-(d:Category)
          <-[:IN_CATEGORY]-(p:Paper)
    WITH p, min(d.name) AS category_name
    RETURN DISTINCT 'IN_CATEGORY' AS edge_type, 'Paper' AS target_type,
           p.id AS target_id, 1.0 AS factor, category_name AS detail
    """,
    """
    MATCH (c:Category {id: $id})<-[:SUBCATEGORY_OF*0..]-(d:Category)
          <-[:IN_CATEGORY]-(n:Note)
    WITH n, min(d.name) AS category_name
    RETURN DISTINCT 'IN_CATEGORY' AS edge_type, 'Note' AS target_type,
           n.id AS target_id, 1.0 AS factor, category_name AS detail
    """,
)

_SECTION_EDGE_QUERIES: tuple[str, ...] = (
    """
    MATCH (p:Paper)-[:HAS_SECTION]->(s:Section {id: $id})
    RETURN DISTINCT 'HAS_SECTION' AS edge_type, 'Paper' AS target_type,
           p.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (n:Note)-[:PART_OF]->(s:Section {id: $id})
    RETURN DISTINCT 'PART_OF' AS edge_type, 'Note' AS target_type,
           n.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
)

_FIGURE_EDGE_QUERIES: tuple[str, ...] = (
    """
    MATCH (p:Paper)-[:HAS_FIGURE]->(f:Figure {id: $id})
    RETURN DISTINCT 'HAS_FIGURE' AS edge_type, 'Paper' AS target_type,
           p.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (n:Note)-[:PART_OF]->(f:Figure {id: $id})
    RETURN DISTINCT 'PART_OF' AS edge_type, 'Note' AS target_type,
           n.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
)

_NOTE_EDGE_QUERIES: tuple[str, ...] = (
    """
    MATCH (n:Note {id: $id})-[:PART_OF]->(parent)
    WITH parent, head([label IN labels(parent)
                       WHERE label IN ['Paper', 'Section', 'Figure', 'Note']]) AS parent_type
    WHERE parent_type IS NOT NULL
    RETURN DISTINCT 'PART_OF' AS edge_type, parent_type AS target_type,
           parent.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (child:Note)-[:PART_OF]->(n:Note {id: $id})
    RETURN DISTINCT 'PART_OF' AS edge_type, 'Note' AS target_type,
           child.id AS target_id, 1.0 AS factor, 'child note' AS detail
    """,
    """
    MATCH (n:Note {id: $id})-[r:SUPPORTS|CONTRADICTS|REFINES|RELATED_TO]->(other:Note)
    RETURN DISTINCT 'NOTE_' + type(r) AS edge_type, 'Note' AS target_type,
           other.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (other:Note)-[r:SUPPORTS|CONTRADICTS|REFINES|RELATED_TO]->(n:Note {id: $id})
    RETURN DISTINCT 'NOTE_' + type(r) AS edge_type, 'Note' AS target_type,
           other.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (n:Note {id: $id})-[:CITES]->(p:Paper)
    RETURN DISTINCT 'NOTE_CITES' AS edge_type, 'Paper' AS target_type,
           p.id AS target_id, 1.0 AS factor, NULL AS detail
    """,
    """
    MATCH (n:Note {id: $id})-[:IN_CATEGORY]->(c:Category)
    RETURN DISTINCT 'IN_CATEGORY' AS edge_type, 'Category' AS target_type,
           c.id AS target_id, 1.0 AS factor, c.name AS detail
    """,
    """
    MATCH (n:Note {id: $id})<-[:RATED]-(u:User)-[rm:RATED]->(q:Paper)
    WITH q, max(toFloat(rm.relevance) / 5.0) AS factor
    RETURN DISTINCT 'RATED' AS edge_type, 'Paper' AS target_type,
           q.id AS target_id, factor, 'same user rating' AS detail
    """,
    """
    MATCH (n:Note {id: $id})<-[:RATED]-(u:User)-[rm:RATED]->(q:Note)
    WHERE q.id <> $id
    WITH q, max(toFloat(rm.relevance) / 5.0) AS factor
    RETURN DISTINCT 'RATED' AS edge_type, 'Note' AS target_type,
           q.id AS target_id, factor, 'same user rating' AS detail
    """,
    """
    MATCH (n:Note {id: $id})-[:IN_CATEGORY]->(c:Category)<-[:IN_CATEGORY]-(m:Note)
    WHERE m.id <> $id
    WITH m, min(c.name) AS example, count(DISTINCT c) AS shared
    RETURN DISTINCT 'SHARED_CATEGORY' AS edge_type, 'Note' AS target_type,
           m.id AS target_id, 1.0 AS factor,
           example + CASE WHEN shared > 1
               THEN ' (+' + toString(shared - 1) + ' more)' ELSE '' END AS detail
    """,
    """
    MATCH (n:Note {id: $id})
    WHERE n.claim_subject IS NOT NULL AND trim(toString(n.claim_subject)) <> ''
    MATCH (m:Note)
    WHERE m.id <> $id
      AND m.claim_subject IS NOT NULL
      AND toLower(trim(toString(m.claim_subject))) =
          toLower(trim(toString(n.claim_subject)))
    WITH n, m, toString(n.claim_subject) AS subject,
         CASE WHEN n.claim_value IS NOT NULL AND m.claim_value IS NOT NULL
                   AND toLower(trim(toString(m.claim_value))) <>
                       toLower(trim(toString(n.claim_value)))
              THEN ' (different value)' ELSE '' END AS value_note
    RETURN DISTINCT 'SHARED_CLAIM_SUBJECT' AS edge_type, 'Note' AS target_type,
           m.id AS target_id, 1.0 AS factor,
           'subject: ' + subject + value_note AS detail
    """,
    """
    MATCH (n:Note {id: $id})
    WHERE n.claim_predicate IS NOT NULL AND trim(toString(n.claim_predicate)) <> ''
    MATCH (m:Note)
    WHERE m.id <> $id
      AND m.claim_predicate IS NOT NULL
      AND toLower(trim(toString(m.claim_predicate))) =
          toLower(trim(toString(n.claim_predicate)))
    WITH n, m, toString(n.claim_predicate) AS predicate,
         CASE WHEN n.claim_value IS NOT NULL AND m.claim_value IS NOT NULL
                   AND toLower(trim(toString(m.claim_value))) <>
                       toLower(trim(toString(n.claim_value)))
              THEN ' (different value)' ELSE '' END AS value_note
    RETURN DISTINCT 'SHARED_CLAIM_PREDICATE' AS edge_type, 'Note' AS target_type,
           m.id AS target_id, 1.0 AS factor,
           'predicate: ' + predicate + value_note AS detail
    """,
)

_EDGE_QUERIES: dict[str, tuple[str, ...]] = {
    "Paper": _PAPER_EDGE_QUERIES,
    "Author": _AUTHOR_EDGE_QUERIES,
    "Category": _CATEGORY_EDGE_QUERIES,
    "Section": _SECTION_EDGE_QUERIES,
    "Figure": _FIGURE_EDGE_QUERIES,
    "Note": _NOTE_EDGE_QUERIES,
}


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _node_type(value: Any) -> NodeType | None:
    if isinstance(value, str) and value in NODE_TYPES:
        return cast(NodeType, value)
    return None


class Neo4jGraphRepository:
    """Read-only graph repository for walks, anchors and related papers."""

    def __init__(
        self,
        client: GraphClient,
        *,
        registry: EmbeddingSpaceRegistry | None = None,
    ) -> None:
        self._client = client
        self._registry = registry or EmbeddingSpaceRegistry()

    @property
    def registry(self) -> EmbeddingSpaceRegistry:
        return self._registry

    @staticmethod
    def _parse_edges(rows: Iterable[Mapping[str, Any]]) -> list[_RawEdge]:
        edges: list[_RawEdge] = []
        for row in rows:
            edge_type = _optional_text(row.get("edge_type"))
            target_type = _node_type(row.get("target_type"))
            target_id = _optional_text(row.get("target_id"))
            if edge_type is None or target_type is None or target_id is None:
                continue
            raw_factor = row.get("factor")
            factor = 1.0 if raw_factor is None else float(raw_factor)
            edges.append(
                _RawEdge(
                    edge_type=edge_type,
                    target_type=target_type,
                    target_id=target_id,
                    factor=factor,
                    detail=_optional_text(row.get("detail")),
                )
            )
        return edges

    def _load_nodes(
        self, tx: GraphTransaction, refs: Iterable[tuple[NodeType, str]]
    ) -> dict[tuple[NodeType, str], GraphNode]:
        by_type: dict[NodeType, set[str]] = {}
        for node_type, node_id in refs:
            by_type.setdefault(node_type, set()).add(node_id)
        nodes: dict[tuple[NodeType, str], GraphNode] = {}
        ids = sorted(by_type.get("Paper", ()))
        if ids:
            rows = tx.run(
                "MATCH (p:Paper) WHERE p.id IN $ids "
                "RETURN p.id AS id, p.title AS title, p.year AS year, p.venue AS venue",
                {"ids": ids},
            )
            for row in rows:
                paper_id = str(row["id"])
                title = _optional_text(row.get("title"))
                nodes[("Paper", paper_id)] = GraphNode(
                    type="Paper",
                    id=paper_id,
                    label=title,
                    paper_id=paper_id,
                    paper_title=title,
                    paper_year=_optional_int(row.get("year")),
                    paper_venue=_optional_text(row.get("venue")),
                )
        ids = sorted(by_type.get("Author", ()))
        if ids:
            rows = tx.run(
                "MATCH (a:Author) WHERE a.id IN $ids RETURN a.id AS id, a.name AS name",
                {"ids": ids},
            )
            for row in rows:
                author_id = str(row["id"])
                nodes[("Author", author_id)] = GraphNode(
                    type="Author",
                    id=author_id,
                    label=_optional_text(row.get("name")),
                )
        ids = sorted(by_type.get("Category", ()))
        if ids:
            rows = tx.run(
                "MATCH (c:Category) WHERE c.id IN $ids RETURN c.id AS id, c.name AS name",
                {"ids": ids},
            )
            for row in rows:
                category_id = str(row["id"])
                nodes[("Category", category_id)] = GraphNode(
                    type="Category",
                    id=category_id,
                    label=_optional_text(row.get("name")),
                )
        ids = sorted(by_type.get("Section", ()))
        if ids:
            rows = tx.run(
                "MATCH (s:Section) WHERE s.id IN $ids "
                "OPTIONAL MATCH (p:Paper)-[:HAS_SECTION]->(s) "
                "RETURN s.id AS id, s.title AS title, s.kind AS kind, "
                "p.id AS paper_id, p.title AS paper_title, "
                "p.year AS paper_year, p.venue AS paper_venue",
                {"ids": ids},
            )
            for row in rows:
                section_id = str(row["id"])
                nodes[("Section", section_id)] = GraphNode(
                    type="Section",
                    id=section_id,
                    label=_optional_text(row.get("title")),
                    paper_id=_optional_text(row.get("paper_id")),
                    paper_title=_optional_text(row.get("paper_title")),
                    paper_year=_optional_int(row.get("paper_year")),
                    paper_venue=_optional_text(row.get("paper_venue")),
                    kind=_optional_text(row.get("kind")),
                )
        ids = sorted(by_type.get("Figure", ()))
        if ids:
            rows = tx.run(
                "MATCH (f:Figure) WHERE f.id IN $ids "
                "OPTIONAL MATCH (p:Paper)-[:HAS_FIGURE]->(f) "
                "RETURN f.id AS id, f.label AS label, f.caption AS caption, "
                "p.id AS paper_id, p.title AS paper_title, "
                "p.year AS paper_year, p.venue AS paper_venue",
                {"ids": ids},
            )
            for row in rows:
                figure_id = str(row["id"])
                label = _optional_text(row.get("label")) or _optional_text(row.get("caption"))
                nodes[("Figure", figure_id)] = GraphNode(
                    type="Figure",
                    id=figure_id,
                    label=label,
                    paper_id=_optional_text(row.get("paper_id")),
                    paper_title=_optional_text(row.get("paper_title")),
                    paper_year=_optional_int(row.get("paper_year")),
                    paper_venue=_optional_text(row.get("paper_venue")),
                )
        ids = sorted(by_type.get("Note", ()))
        if ids:
            rows = tx.run(
                "MATCH (n:Note) WHERE n.id IN $ids "
                "OPTIONAL MATCH (n)-[:PART_OF*1..]->(anc) "
                "OPTIONAL MATCH (p:Paper) "
                "WHERE (anc:Paper AND p = anc) "
                "   OR (anc:Section AND EXISTS { MATCH (p)-[:HAS_SECTION]->(anc) }) "
                "   OR (anc:Figure AND EXISTS { MATCH (p)-[:HAS_FIGURE]->(anc) }) "
                "WITH n, head(collect(DISTINCT p)) AS p "
                "RETURN n.id AS id, n.title AS title, n.kind AS kind, "
                "n.claim_subject AS claim_subject, n.claim_predicate AS claim_predicate, "
                "n.claim_value AS claim_value, "
                "p.id AS paper_id, p.title AS paper_title, "
                "p.year AS paper_year, p.venue AS paper_venue",
                {"ids": ids},
            )
            for row in rows:
                note_id = str(row["id"])
                nodes[("Note", note_id)] = GraphNode(
                    type="Note",
                    id=note_id,
                    label=_optional_text(row.get("title")),
                    paper_id=_optional_text(row.get("paper_id")),
                    paper_title=_optional_text(row.get("paper_title")),
                    paper_year=_optional_int(row.get("paper_year")),
                    paper_venue=_optional_text(row.get("paper_venue")),
                    kind=_optional_text(row.get("kind")),
                    claim_subject=_optional_text(row.get("claim_subject")),
                    claim_predicate=_optional_text(row.get("claim_predicate")),
                    claim_value=_optional_text(row.get("claim_value")),
                )
        return nodes

    def _vector_edges(
        self,
        tx: GraphTransaction,
        label: str,
        node_id: str,
        *,
        vector_k: int,
        vector_min_similarity: float,
    ) -> list[_RawEdge]:
        if label not in {"Paper", "Note"}:
            return []
        edges: list[_RawEdge] = []
        for space in self._registry.for_label(label):
            property_name = space.property_name
            index_name = vector_index_name(label, space.name)
            rows = tx.run(
                f"MATCH (n:{label} {{id: $id}}) RETURN n.{property_name} AS vector",
                {"id": node_id},
            )
            if not rows or rows[0].get("vector") is None:
                continue
            vector = [float(value) for value in rows[0]["vector"]]
            rows = tx.run(
                f"CALL db.index.vector.queryNodes('{index_name}', $k, $vector) "
                "YIELD node, score "
                "WHERE node.id <> $id AND score >= $min_similarity "
                "RETURN node.id AS target_id, score AS similarity "
                "ORDER BY score DESC, node.id ASC "
                "LIMIT $k",
                {
                    "id": node_id,
                    "k": vector_k,
                    "vector": vector,
                    "min_similarity": vector_min_similarity,
                },
            )
            for row in rows:
                target_id = _optional_text(row.get("target_id"))
                similarity = float(row.get("similarity", 0.0))
                if target_id is None:
                    continue
                factor = max(0.0, min(1.0, similarity))
                if factor <= 0:
                    continue
                edges.append(
                    _RawEdge(
                        edge_type="VECTOR_KNN",
                        target_type=cast(NodeType, label),
                        target_id=target_id,
                        factor=factor,
                        detail=f"similarity {similarity:.3f}",
                    )
                )
        return edges

    def _neighbors(
        self,
        tx: GraphTransaction,
        node: GraphNode,
        *,
        vector_k: int,
        vector_min_similarity: float,
    ) -> tuple[WalkEdge, ...]:
        queries = _EDGE_QUERIES.get(node.type)
        if queries is None:
            return ()
        raw_edges: list[_RawEdge] = []
        for statement in queries:
            raw_edges.extend(self._parse_edges(tx.run(statement, {"id": node.id})))
        if node.type in {"Paper", "Note"}:
            raw_edges.extend(
                self._vector_edges(
                    tx,
                    node.type,
                    node.id,
                    vector_k=vector_k,
                    vector_min_similarity=vector_min_similarity,
                )
            )
        deduped: dict[tuple[str, str, str], _RawEdge] = {}
        for edge in raw_edges:
            key = (edge.target_type, edge.target_id, edge.edge_type)
            existing = deduped.get(key)
            if existing is None or (
                edge.factor > existing.factor
                or (
                    edge.factor == existing.factor and (edge.detail or "") < (existing.detail or "")
                )
            ):
                deduped[key] = edge
        refs = {(edge.target_type, edge.target_id) for edge in deduped.values()}
        nodes = self._load_nodes(tx, refs)
        edges: list[WalkEdge] = []
        for edge in deduped.values():
            target = nodes.get((edge.target_type, edge.target_id))
            if target is None:
                continue
            edges.append(
                WalkEdge(
                    edge_type=edge.edge_type,
                    target=target,
                    factor=edge.factor,
                    detail=edge.detail,
                )
            )
        edges.sort(
            key=lambda edge: (
                NODE_TYPE_ORDER.get(edge.target.type, len(NODE_TYPES)),
                edge.target.id,
                edge.edge_type,
                edge.detail or "",
            )
        )
        return tuple(edges)

    def get_node(self, node_type: NodeType, node_id: str) -> GraphNode | None:
        if node_type not in NODE_TYPES:
            raise ValueError(f"Unknown walk node type: {node_type!r}")

        def work(tx: GraphTransaction) -> GraphNode | None:
            return self._load_nodes(tx, [(node_type, node_id)]).get((node_type, node_id))

        return self._client.run_read(work)

    def neighbors(
        self,
        node: GraphNode,
        *,
        vector_k: int,
        vector_min_similarity: float,
    ) -> tuple[WalkEdge, ...]:
        def work(tx: GraphTransaction) -> tuple[WalkEdge, ...]:
            return self._neighbors(
                tx,
                node,
                vector_k=vector_k,
                vector_min_similarity=vector_min_similarity,
            )

        return self._client.run_read(work)

    def paper_notes(self, paper_id: str) -> tuple[GraphNode, ...]:
        def work(tx: GraphTransaction) -> tuple[GraphNode, ...]:
            rows = tx.run(
                """
                MATCH (p:Paper {id: $id})
                MATCH (n:Note)-[:PART_OF*1..]->(parent)
                WHERE parent = p
                   OR (parent:Section AND EXISTS { MATCH (p)-[:HAS_SECTION]->(parent) })
                   OR (parent:Figure AND EXISTS { MATCH (p)-[:HAS_FIGURE]->(parent) })
                RETURN DISTINCT n.id AS id
                ORDER BY id
                """,
                {"id": paper_id},
            )
            ids = [str(row["id"]) for row in rows if row.get("id") is not None]
            nodes = self._load_nodes(tx, [("Note", note_id) for note_id in ids])
            return tuple(nodes[("Note", note_id)] for note_id in ids if ("Note", note_id) in nodes)

        return self._client.run_read(work)

    def anchor_candidates(self) -> AnchorCandidates:
        def work(tx: GraphTransaction) -> AnchorCandidates:
            paper_rows = tx.run(
                "MATCH (p:Paper) "
                "RETURN p.id AS id, p.title AS title, p.doi AS doi, "
                "p.arxiv_id AS arxiv_id, p.openalex_id AS openalex_id "
                "ORDER BY p.id"
            )
            papers = tuple(
                PaperAnchorCandidate(
                    id=str(row["id"]),
                    title=_optional_text(row.get("title")),
                    doi=_optional_text(row.get("doi")),
                    arxiv_id=_optional_text(row.get("arxiv_id")),
                    openalex_id=_optional_text(row.get("openalex_id")),
                )
                for row in paper_rows
                if row.get("id") is not None
            )
            author_rows = tx.run("MATCH (a:Author) RETURN a.id AS id, a.name AS name ORDER BY a.id")
            authors = tuple(
                GraphNode(
                    type="Author",
                    id=str(row["id"]),
                    label=_optional_text(row.get("name")),
                )
                for row in author_rows
                if row.get("id") is not None
            )
            category_rows = tx.run(
                "MATCH (c:Category) RETURN c.id AS id, c.name AS name ORDER BY c.id"
            )
            categories = tuple(
                GraphNode(
                    type="Category",
                    id=str(row["id"]),
                    label=_optional_text(row.get("name")),
                )
                for row in category_rows
                if row.get("id") is not None
            )
            return AnchorCandidates(papers=papers, authors=authors, categories=categories)

        return self._client.run_read(work)


GraphRepository = Neo4jGraphRepository
