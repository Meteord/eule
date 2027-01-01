"""Neo4j persistence for vectors and embedding source records.

All Cypher lives here (inside ``app/search``) and is parameterized except for
validated space property names and fixed label names. Vectors are stored in
``emb_<space>`` on covered nodes and the producing model in ``embedding_meta``,
a compact JSON document property keyed by space name (Neo4j node properties
are scalar, matching the ``external_ids`` convention in ``app/graph/papers.py``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.graph.driver import GraphClient, GraphTransaction
from app.search.provider import validate_vectors
from app.search.registry import (
    VECTOR_LABELS,
    EmbeddingSpaceSpec,
)

_PROPERTY_PATTERN = re.compile(r"\Aemb_[a-z][a-z0-9_]{0,31}\Z")
_LABEL_PATTERN = re.compile(r"\A[A-Z][A-Za-z]*\Z")


class EmbeddingStoreError(ValueError):
    """Raised for invalid vector store identifiers or payloads."""


def encode_embedding_meta(meta: Mapping[str, str]) -> str:
    """Serialize the per-node space -> producing-model map as compact JSON."""

    return json.dumps(
        {str(key): str(value) for key, value in sorted(meta.items())},
        sort_keys=True,
        separators=(",", ":"),
    )


def decode_embedding_meta(raw: Any) -> dict[str, str]:
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return {str(key): str(value) for key, value in raw.items() if isinstance(value, str)}
    if isinstance(raw, str):
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        if isinstance(parsed, dict):
            return {str(key): str(value) for key, value in parsed.items() if isinstance(value, str)}
    return {}


def _validate_label(label: str) -> str:
    if label not in VECTOR_LABELS or _LABEL_PATTERN.fullmatch(label) is None:
        raise EmbeddingStoreError(f"Unsupported vector label: {label!r}")
    return label


def _validated_property(space: EmbeddingSpaceSpec) -> str:
    prop = space.property_name
    if _PROPERTY_PATTERN.fullmatch(prop) is None:
        raise EmbeddingStoreError(f"Invalid vector property name: {prop!r}")
    return prop


@dataclass(frozen=True, slots=True)
class VectorTarget:
    """Common state of a node for one space."""

    has_vector: bool
    embedding_meta: dict[str, str]


def is_vector_current(target: VectorTarget, space: EmbeddingSpaceSpec) -> bool:
    """Return whether a node already has the expected vector for a space."""

    return target.has_vector and target.embedding_meta.get(space.name) == space.meta


@dataclass(frozen=True, slots=True)
class PaperVectorTarget(VectorTarget):
    paper_id: str
    title: str | None
    abstract: str | None


@dataclass(frozen=True, slots=True)
class ChunkVectorTarget(VectorTarget):
    chunk_id: str
    text: str
    section_title: str | None
    paper_title: str | None


@dataclass(frozen=True, slots=True)
class NoteVectorTarget(VectorTarget):
    note_id: str
    title: str
    body: str


@dataclass(frozen=True, slots=True)
class FigureVectorTarget(VectorTarget):
    figure_id: str
    caption: str | None
    ocr_text: str | None
    image_blob: str | None


class VectorStoreProtocol(Protocol):
    """Persistence boundary used by the embedding service and backfill job."""

    def paper_targets(
        self, space: EmbeddingSpaceSpec, *, paper_id: str | None = None
    ) -> tuple[PaperVectorTarget, ...]: ...

    def chunk_targets(
        self, space: EmbeddingSpaceSpec, *, paper_id: str | None = None
    ) -> tuple[ChunkVectorTarget, ...]: ...

    def note_targets(
        self, space: EmbeddingSpaceSpec, *, note_id: str | None = None
    ) -> tuple[NoteVectorTarget, ...]: ...

    def figure_targets(
        self, space: EmbeddingSpaceSpec, *, paper_id: str | None = None
    ) -> tuple[FigureVectorTarget, ...]: ...

    def write_vectors(
        self,
        label: str,
        space: EmbeddingSpaceSpec,
        vectors: Mapping[str, Sequence[float]],
    ) -> int: ...


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text.strip() else None


def _has_vector_value(value: Any) -> bool:
    return value is True


class Neo4jVectorStore:
    """Neo4j-backed vector store and embedding source reader."""

    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def paper_targets(
        self, space: EmbeddingSpaceSpec, *, paper_id: str | None = None
    ) -> tuple[PaperVectorTarget, ...]:
        prop = _validated_property(space)
        query = f"""
        MATCH (p:Paper)
        WHERE $paper_id IS NULL OR p.id = $paper_id
        RETURN p.id AS id, p.title AS title, p.abstract AS abstract,
               p.{prop} IS NOT NULL AS has_vector,
               p.embedding_meta AS embedding_meta
        ORDER BY p.id
        """
        rows = self._client.query(query, {"paper_id": paper_id})
        return tuple(
            PaperVectorTarget(
                paper_id=str(row["id"]),
                title=_optional_text(row.get("title")),
                abstract=_optional_text(row.get("abstract")),
                has_vector=_has_vector_value(row.get("has_vector")),
                embedding_meta=decode_embedding_meta(row.get("embedding_meta")),
            )
            for row in rows
        )

    def chunk_targets(
        self, space: EmbeddingSpaceSpec, *, paper_id: str | None = None
    ) -> tuple[ChunkVectorTarget, ...]:
        prop = _validated_property(space)
        query = f"""
        MATCH (p:Paper)-[:HAS_SECTION]->(s:Section)-[:HAS_CHUNK]->(c:Chunk)
        WHERE $paper_id IS NULL OR p.id = $paper_id
        RETURN c.id AS id, c.text AS text, s.title AS section_title,
               p.title AS paper_title,
               c.{prop} IS NOT NULL AS has_vector,
               c.embedding_meta AS embedding_meta
        ORDER BY p.id, s.order, c.order, c.id
        """
        rows = self._client.query(query, {"paper_id": paper_id})
        return tuple(
            ChunkVectorTarget(
                chunk_id=str(row["id"]),
                text=str(row.get("text") or ""),
                section_title=_optional_text(row.get("section_title")),
                paper_title=_optional_text(row.get("paper_title")),
                has_vector=_has_vector_value(row.get("has_vector")),
                embedding_meta=decode_embedding_meta(row.get("embedding_meta")),
            )
            for row in rows
        )

    def web_page_chunk_targets(
        self, space: EmbeddingSpaceSpec, *, page_id: str | None = None
    ) -> tuple[ChunkVectorTarget, ...]:
        prop = _validated_property(space)
        query = f"""
        MATCH (w:WebPage)-[:HAS_SECTION]->(s:Section)-[:HAS_CHUNK]->(c:Chunk)
        WHERE $page_id IS NULL OR w.id = $page_id
        RETURN c.id AS id, c.text AS text, s.title AS section_title,
               w.title AS paper_title,
               c.{prop} IS NOT NULL AS has_vector,
               c.embedding_meta AS embedding_meta
        ORDER BY w.id, s.order, c.order, c.id
        """
        rows = self._client.query(query, {"page_id": page_id})
        return tuple(
            ChunkVectorTarget(
                chunk_id=str(row["id"]),
                text=str(row.get("text") or ""),
                section_title=_optional_text(row.get("section_title")),
                paper_title=_optional_text(row.get("paper_title")),
                has_vector=_has_vector_value(row.get("has_vector")),
                embedding_meta=decode_embedding_meta(row.get("embedding_meta")),
            )
            for row in rows
        )

    def note_targets(
        self, space: EmbeddingSpaceSpec, *, note_id: str | None = None
    ) -> tuple[NoteVectorTarget, ...]:
        prop = _validated_property(space)
        query = f"""
        MATCH (n:Note)
        WHERE $note_id IS NULL OR n.id = $note_id
        RETURN n.id AS id, n.title AS title, n.body AS body,
               n.{prop} IS NOT NULL AS has_vector,
               n.embedding_meta AS embedding_meta
        ORDER BY n.id
        """
        rows = self._client.query(query, {"note_id": note_id})
        return tuple(
            NoteVectorTarget(
                note_id=str(row["id"]),
                title=str(row.get("title") or ""),
                body=str(row.get("body") or ""),
                has_vector=_has_vector_value(row.get("has_vector")),
                embedding_meta=decode_embedding_meta(row.get("embedding_meta")),
            )
            for row in rows
        )

    def figure_targets(
        self, space: EmbeddingSpaceSpec, *, paper_id: str | None = None
    ) -> tuple[FigureVectorTarget, ...]:
        prop = _validated_property(space)
        query = f"""
        MATCH (f:Figure)
        WHERE $paper_id IS NULL
           OR EXISTS {{ MATCH (:Paper {{id: $paper_id}})-[:HAS_FIGURE]->(f) }}
        RETURN f.id AS id, f.caption AS caption, f.ocr_text AS ocr_text,
               f.image_blob AS image_blob,
               f.{prop} IS NOT NULL AS has_vector,
               f.embedding_meta AS embedding_meta
        ORDER BY f.id
        """
        rows = self._client.query(query, {"paper_id": paper_id})
        return tuple(
            FigureVectorTarget(
                figure_id=str(row["id"]),
                caption=_optional_text(row.get("caption")),
                ocr_text=_optional_text(row.get("ocr_text")),
                image_blob=_optional_text(row.get("image_blob")),
                has_vector=_has_vector_value(row.get("has_vector")),
                embedding_meta=decode_embedding_meta(row.get("embedding_meta")),
            )
            for row in rows
        )

    def write_vectors(
        self,
        label: str,
        space: EmbeddingSpaceSpec,
        vectors: Mapping[str, Sequence[float]],
    ) -> int:
        validated_label = _validate_label(label)
        prop = _validated_property(space)
        if label not in space.covered_labels:
            raise EmbeddingStoreError(f"Space {space.name!r} does not cover label {label!r}")
        if not vectors:
            return 0
        node_ids = list(vectors.keys())
        validated_vectors = validate_vectors(
            space,
            [vectors[node_id] for node_id in node_ids],
            expected_count=len(node_ids),
        )
        vector_by_id = dict(zip(node_ids, validated_vectors, strict=True))

        def work(tx: GraphTransaction) -> int:
            rows = tx.run(
                f"MATCH (n:{validated_label}) WHERE n.id IN $ids "
                "RETURN n.id AS id, n.embedding_meta AS embedding_meta",
                {"ids": node_ids},
            )
            existing_meta = {
                str(row["id"]): decode_embedding_meta(row.get("embedding_meta")) for row in rows
            }
            payload: list[dict[str, Any]] = []
            for node_id, vector in vector_by_id.items():
                if node_id not in existing_meta:
                    continue
                meta = dict(existing_meta[node_id])
                meta[space.name] = space.meta
                payload.append(
                    {
                        "id": node_id,
                        "vector": list(vector),
                        "embedding_meta": encode_embedding_meta(meta),
                    }
                )
            if not payload:
                return 0
            tx.run(
                f"UNWIND $rows AS row "
                f"MATCH (n:{validated_label} {{id: row.id}}) "
                f"SET n.{prop} = row.vector, n.embedding_meta = row.embedding_meta",
                {"rows": payload},
            )
            return len(payload)

        return self._client.run_write(work)


# Singular alias matching the graph repository naming style.
EmbeddingStore = Neo4jVectorStore
