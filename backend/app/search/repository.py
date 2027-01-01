"""Neo4j full-text and vector candidate queries for hybrid search (ADR 0009).

All Cypher lives here and is parameterized. Dynamic identifiers are limited to
fixed full-text index names and vector index names produced by the validated
embedding space registry (``vec_<label>_<space>``). Filters are applied inside
the surrounding Cypher query; callers over-fetch from the index when filters
are active so post-index filtering still yields ``top_k`` candidates.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, cast

from app.graph.driver import GraphClient, GraphTransaction
from app.search.models import SearchCandidate, SearchCandidateKind, SearchFilters
from app.search.registry import (
    EmbeddingRegistryError,
    EmbeddingSpaceSpec,
    vector_index_name,
)

_FULLTEXT_INDEXES: dict[str, str] = {
    "Paper": "ft_paper",
    "Chunk": "ft_chunk",
    "WebChunk": "ft_chunk",
    "Note": "ft_note",
    "Figure": "ft_figure",
}


class SearchRepositoryProtocol(Protocol):
    """Candidate retrieval boundary consumed by the search service."""

    def search_fulltext(
        self,
        *,
        label: str,
        query: str,
        limit: int,
        fetch_limit: int,
        filters: SearchFilters,
    ) -> tuple[SearchCandidate, ...]: ...

    def search_vector(
        self,
        *,
        label: str,
        space: EmbeddingSpaceSpec,
        vector: Sequence[float],
        limit: int,
        fetch_limit: int,
        filters: SearchFilters,
    ) -> tuple[SearchCandidate, ...]: ...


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


def _candidate_from_row(row: Mapping[str, Any]) -> SearchCandidate:
    kind = cast(SearchCandidateKind, str(row["kind"]))
    score_value = row.get("score")
    score = float(score_value) if score_value is not None else 0.0
    return SearchCandidate(
        kind=kind,
        node_id=str(row["node_id"]),
        score=score,
        paper_id=_optional_text(row.get("paper_id")),
        paper_title=_optional_text(row.get("paper_title")),
        paper_year=_optional_int(row.get("paper_year")),
        paper_venue=_optional_text(row.get("paper_venue")),
        text=_optional_text(row.get("text")),
        abstract=_optional_text(row.get("abstract")),
        title=_optional_text(row.get("title")),
        note_kind=_optional_text(row.get("note_kind")),
        figure_label=_optional_text(row.get("figure_label")),
        caption=_optional_text(row.get("caption")),
        ocr_text=_optional_text(row.get("ocr_text")),
        page=_optional_int(row.get("page")),
        image_blob=_optional_text(row.get("image_blob")),
        chunk_id=_optional_text(row.get("chunk_id")),
        section_id=_optional_text(row.get("section_id")),
        section_title=_optional_text(row.get("section_title")),
        section_kind=_optional_text(row.get("section_kind")),
        web_page_id=_optional_text(row.get("web_page_id")),
        web_page_title=_optional_text(row.get("web_page_title")),
        web_page_url=_optional_text(row.get("web_page_url")),
    )


def _where(clauses: Sequence[str]) -> str:
    if not clauses:
        return ""
    return "WHERE " + " AND ".join(clauses)


def _paper_filter_clauses(
    filters: SearchFilters,
    *,
    alias: str = "p",
    section_alias: str | None = None,
) -> list[str]:
    clauses: list[str] = []
    if filters.year_from is not None:
        clauses.append(f"{alias}.year >= $year_from")
    if filters.year_to is not None:
        clauses.append(f"{alias}.year <= $year_to")
    if filters.author is not None:
        clauses.append(
            f"EXISTS {{ MATCH (a:Author)-[:AUTHORED]->({alias}) "
            "WHERE toLower(a.name) CONTAINS $author }"
        )
    if filters.paper_id is not None:
        clauses.append(f"{alias}.id = $paper_id")
    if filters.category is not None:
        clauses.append(
            f"EXISTS {{ MATCH ({alias})-[:IN_CATEGORY]->(c:Category)"
            "-[:SUBCATEGORY_OF*0..]->(:Category {id: $category}) }"
        )
    if filters.section_kind is not None:
        if section_alias is not None:
            clauses.append(f"{section_alias}.kind = $section_kind")
        else:
            clauses.append(
                f"EXISTS {{ MATCH ({alias})-[:HAS_SECTION]->(s:Section) "
                "WHERE s.kind = $section_kind }"
            )
    return clauses


def _web_page_filter_clauses(
    filters: SearchFilters, *, section_alias: str | None = None
) -> list[str]:
    clauses: list[str] = []
    if (
        filters.year_from is not None
        or filters.year_to is not None
        or filters.author is not None
        or filters.paper_id is not None
    ):
        clauses.append("false")
    if filters.web_page_id is not None:
        clauses.append("w.id = $web_page_id")
    if filters.category is not None:
        clauses.append(
            "EXISTS { MATCH (w)-[:IN_CATEGORY]->(c:Category)"
            "-[:SUBCATEGORY_OF*0..]->(:Category {id: $category}) }"
        )
    if filters.section_kind is not None:
        if section_alias is not None:
            clauses.append(f"{section_alias}.kind = $section_kind")
        else:
            clauses.append(
                "EXISTS { MATCH (w)-[:HAS_SECTION]->(s:Section) WHERE s.kind = $section_kind }"
            )
    return clauses


def _note_filter_clauses(filters: SearchFilters) -> list[str]:
    clauses: list[str] = []
    if filters.year_from is not None:
        clauses.append("p.year >= $year_from")
    if filters.year_to is not None:
        clauses.append("p.year <= $year_to")
    if filters.author is not None:
        clauses.append(
            "EXISTS { MATCH (a:Author)-[:AUTHORED]->(p) WHERE toLower(a.name) CONTAINS $author }"
        )
    if filters.paper_id is not None:
        clauses.append("p.id = $paper_id")
    if filters.category is not None:
        clauses.append(
            "EXISTS { MATCH (n)-[:IN_CATEGORY]->(c:Category)"
            "-[:SUBCATEGORY_OF*0..]->(:Category {id: $category}) }"
        )
    if filters.section_kind is not None:
        clauses.append(
            "EXISTS { MATCH (n)-[:PART_OF*1..]->(s:Section) WHERE s.kind = $section_kind }"
        )
    return clauses


def _query_parameters(
    *,
    limit: int,
    fetch_limit: int,
    filters: SearchFilters,
) -> dict[str, Any]:
    return {
        "limit": limit,
        "fetch_limit": fetch_limit,
        "year_from": filters.year_from,
        "year_to": filters.year_to,
        "author": filters.author.lower() if filters.author is not None else None,
        "paper_id": filters.paper_id,
        "web_page_id": filters.web_page_id,
        "category": filters.category,
        "section_kind": filters.section_kind,
    }


def _candidate_query(
    label: str,
    source_clause: str,
    filters: SearchFilters,
) -> str:
    if label == "Paper":
        where = _where(_paper_filter_clauses(filters))
        return f"""
        {source_clause}
        YIELD node AS p, score
        {where}
        RETURN 'paper' AS kind, p.id AS node_id,
               p.id AS paper_id, p.title AS paper_title,
               p.year AS paper_year, p.venue AS paper_venue,
               p.abstract AS abstract,
               score
        ORDER BY score DESC, p.id ASC
        LIMIT $limit
        """
    if label == "Chunk":
        where = _where(_paper_filter_clauses(filters, alias="p", section_alias="s"))
        return f"""
        {source_clause}
        YIELD node AS c, score
        MATCH (p:Paper)-[:HAS_SECTION]->(s:Section)-[:HAS_CHUNK]->(c)
        {where}
        RETURN 'chunk' AS kind, c.id AS node_id,
               c.id AS chunk_id, c.text AS text,
               s.id AS section_id, s.title AS section_title, s.kind AS section_kind,
               p.id AS paper_id, p.title AS paper_title,
               p.year AS paper_year, p.venue AS paper_venue,
               score
        ORDER BY score DESC, c.id ASC
        LIMIT $limit
        """
    if label == "WebChunk":
        where = _where(_web_page_filter_clauses(filters, section_alias="s"))
        return f"""
        {source_clause}
        YIELD node AS c, score
        MATCH (w:WebPage)-[:HAS_SECTION]->(s:Section)-[:HAS_CHUNK]->(c)
        {where}
        RETURN 'web_chunk' AS kind, c.id AS node_id,
               c.id AS chunk_id, c.text AS text,
               s.id AS section_id, s.title AS section_title, s.kind AS section_kind,
               w.id AS web_page_id, w.title AS web_page_title, w.url AS web_page_url,
               score
        ORDER BY score DESC, c.id ASC
        LIMIT $limit
        """
    if label == "Note":
        where = _where(_note_filter_clauses(filters))
        return f"""
        {source_clause}
        YIELD node AS n, score
        OPTIONAL MATCH (n)-[:PART_OF*1..]->(anc)
        OPTIONAL MATCH (p:Paper)
        WHERE (anc:Paper AND p = anc)
           OR (anc:Section AND EXISTS {{ MATCH (p)-[:HAS_SECTION]->(anc) }})
           OR (anc:Figure AND EXISTS {{ MATCH (p)-[:HAS_FIGURE]->(anc) }})
        WITH n, score, head(collect(DISTINCT p)) AS p
        {where}
        RETURN 'note' AS kind, n.id AS node_id,
               n.title AS title, n.body AS text, n.kind AS note_kind,
               p.id AS paper_id, p.title AS paper_title,
               p.year AS paper_year, p.venue AS paper_venue,
               score
        ORDER BY score DESC, n.id ASC
        LIMIT $limit
        """
    if label == "Figure":
        where = _where(_paper_filter_clauses(filters, alias="p"))
        return f"""
        {source_clause}
        YIELD node AS f, score
        MATCH (p:Paper)-[:HAS_FIGURE]->(f)
        {where}
        RETURN 'figure' AS kind, f.id AS node_id,
               f.label AS figure_label, f.caption AS caption,
               f.ocr_text AS ocr_text, f.page AS page, f.image_blob AS image_blob,
               p.id AS paper_id, p.title AS paper_title,
               p.year AS paper_year, p.venue AS paper_venue,
               score
        ORDER BY score DESC, f.id ASC
        LIMIT $limit
        """
    raise ValueError(f"Unsupported search label: {label!r}")


def _validate_limits(limit: int, fetch_limit: int) -> None:
    for name, value in (("limit", limit), ("fetch_limit", fetch_limit)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    if fetch_limit < limit:
        raise ValueError("fetch_limit must be greater than or equal to limit")


class Neo4jSearchRepository:
    """Neo4j-backed full-text and vector candidate reader."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def _run(self, query: str, parameters: Mapping[str, Any]) -> tuple[SearchCandidate, ...]:
        def work(tx: GraphTransaction) -> tuple[SearchCandidate, ...]:
            rows = tx.run(query, parameters)
            return tuple(_candidate_from_row(row) for row in rows)

        return self._client.run_read(work)

    def search_fulltext(
        self,
        *,
        label: str,
        query: str,
        limit: int,
        fetch_limit: int,
        filters: SearchFilters,
    ) -> tuple[SearchCandidate, ...]:
        _validate_limits(limit, fetch_limit)
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must not be blank")
        index_name = _FULLTEXT_INDEXES.get(label)
        if index_name is None:
            raise ValueError(f"Unsupported full-text label: {label!r}")
        clause = (
            f"CALL db.index.fulltext.queryNodes('{index_name}', $query, {{limit: $fetch_limit}})"
        )
        statement = _candidate_query(label, clause, filters)
        parameters = _query_parameters(limit=limit, fetch_limit=fetch_limit, filters=filters)
        parameters["query"] = query
        return self._run(statement, parameters)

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
        _validate_limits(limit, fetch_limit)
        index_label = "Chunk" if label == "WebChunk" else label
        if index_label not in space.covered_labels:
            raise EmbeddingRegistryError(
                f"Space {space.name!r} does not cover label {index_label!r}"
            )
        index_name = vector_index_name(index_label, space.name)
        clause = f"CALL db.index.vector.queryNodes('{index_name}', $fetch_k, $vector)"
        statement = _candidate_query(label, clause, filters)
        parameters = _query_parameters(limit=limit, fetch_limit=fetch_limit, filters=filters)
        parameters["fetch_k"] = fetch_limit
        parameters["vector"] = [float(value) for value in vector]
        return self._run(statement, parameters)


SearchRepository = Neo4jSearchRepository
