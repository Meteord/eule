"""Graph maintenance helpers for the opt-in retrieval evaluation corpus.

Evaluation data is tagged in ``Paper.external_ids`` with :data:`EVAL_CORPUS_FIELD`
so a run can purge only its own corpus (papers, their derived sections/chunks/
figures and notes anchored under them) without touching researcher data. All
Cypher is parameterized here, following the repository convention.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from app.graph.driver import GraphClient, GraphTransaction

EVAL_CORPUS_FIELD = "eval_corpus"
AWAIT_INDEXES_SECONDS = 30


def corpus_marker(corpus_name: str) -> str:
    """Return the compact JSON substring identifying one evaluation corpus."""

    return f'"{EVAL_CORPUS_FIELD}":{json.dumps(corpus_name, separators=(",", ":"))}'


_PAPER_MATCH = "p.external_ids IS NOT NULL AND p.external_ids CONTAINS $marker"

_DELETE_CORPUS_NOTES = f"""
MATCH (p:Paper)
WHERE {_PAPER_MATCH}
MATCH (n:Note)-[:PART_OF*1..]->(parent)
WHERE parent = p
   OR (parent:Section AND EXISTS {{ MATCH (p)-[:HAS_SECTION]->(parent) }})
   OR (parent:Figure AND EXISTS {{ MATCH (p)-[:HAS_FIGURE]->(parent) }})
DETACH DELETE n
"""

_DELETE_CORPUS_CHUNKS = f"""
MATCH (p:Paper)
WHERE {_PAPER_MATCH}
MATCH (p)-[:HAS_SECTION]->(:Section)-[:HAS_CHUNK]->(c:Chunk)
DETACH DELETE c
"""

_DELETE_CORPUS_SECTIONS = f"""
MATCH (p:Paper)
WHERE {_PAPER_MATCH}
MATCH (p)-[:HAS_SECTION]->(s:Section)
DETACH DELETE s
"""

_DELETE_CORPUS_FIGURES = f"""
MATCH (p:Paper)
WHERE {_PAPER_MATCH}
MATCH (p)-[:HAS_FIGURE]->(f:Figure)
DETACH DELETE f
"""

_DELETE_CORPUS_PAPERS = f"""
MATCH (p:Paper)
WHERE {_PAPER_MATCH}
DETACH DELETE p
"""

_DELETE_ORPHAN_AUTHORS = """
MATCH (a:Author)
WHERE NOT (a)-[:AUTHORED]->(:Paper)
DETACH DELETE a
"""

_SECTION_IDS_QUERY = """
MATCH (p:Paper {id: $paper_id})-[:HAS_SECTION]->(s:Section)
RETURN s.order AS `order`, s.id AS id
ORDER BY `order` ASC, id ASC
"""

_FIGURE_IDS_QUERY = """
MATCH (p:Paper {id: $paper_id})-[:HAS_FIGURE]->(f:Figure)
RETURN f.order AS `order`, f.id AS id
ORDER BY `order` ASC, id ASC
"""


@dataclass(frozen=True, slots=True)
class PaperArtifacts:
    """Seeded section/figure UUIDs keyed by their structure order."""

    section_ids: dict[int, str]
    figure_ids: dict[int, str]


class EvalGraphRepository:
    """Neo4j operations scoped to the marked evaluation corpus."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def purge_corpus(self, corpus_name: str) -> None:
        """Delete only papers marked with ``corpus_name`` and their eval data."""

        marker = corpus_marker(corpus_name)

        def work(tx: GraphTransaction) -> None:
            for statement in (
                _DELETE_CORPUS_NOTES,
                _DELETE_CORPUS_CHUNKS,
                _DELETE_CORPUS_SECTIONS,
                _DELETE_CORPUS_FIGURES,
                _DELETE_CORPUS_PAPERS,
                _DELETE_ORPHAN_AUTHORS,
            ):
                tx.run(statement, {"marker": marker})

        self._client.run_write(work)

    def artifact_ids(self, paper_id: str) -> PaperArtifacts:
        """Return section and figure ids for one seeded paper."""

        def work(tx: GraphTransaction) -> PaperArtifacts:
            section_rows = tx.run(_SECTION_IDS_QUERY, {"paper_id": paper_id})
            figure_rows = tx.run(_FIGURE_IDS_QUERY, {"paper_id": paper_id})
            return PaperArtifacts(
                section_ids={int(row["order"]): str(row["id"]) for row in section_rows},
                figure_ids={int(row["order"]): str(row["id"]) for row in figure_rows},
            )

        return self._client.run_read(work)

    def await_indexes(self, timeout_seconds: int = AWAIT_INDEXES_SECONDS) -> None:
        """Wait for Neo4j indexes to become online after bulk seeding."""

        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int)
            or timeout_seconds < 1
        ):
            raise ValueError("timeout_seconds must be a positive integer")
        self._client.query(f"CALL db.awaitIndexes({timeout_seconds})")
