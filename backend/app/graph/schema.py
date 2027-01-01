"""Idempotent Neo4j schema bootstrap and local user seed (ADR 0004, ADR 0006)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.graph.driver import GraphClient
from app.search.registry import (
    VECTOR_LABELS,
    EmbeddingSpaceRegistry,
    vector_index_name,
)

# Fixed identity for the single local user of the first iteration (ADR 0006).
LOCAL_USER_ID = "8a3f6e2c-9b1d-4c7a-8e5f-0a2b4c6d8e1f"
LOCAL_USER_NAME = "local"

SHOW_CONSTRAINTS_QUERY = "SHOW CONSTRAINTS YIELD name, type, labelsOrTypes, properties"
SHOW_INDEXES_QUERY = "SHOW INDEXES YIELD name, type, labelsOrTypes, properties, options"

SEED_LOCAL_USER_QUERY = """
MERGE (u:User {id: $id})
ON CREATE SET u.name = $name, u.created_at = $created_at
"""


class SchemaError(RuntimeError):
    """Raised when the existing Neo4j schema conflicts with the expected schema."""


@dataclass(frozen=True, slots=True)
class ConstraintSpec:
    name: str
    label: str
    property: str

    @property
    def ddl(self) -> str:
        return (
            f"CREATE CONSTRAINT {self.name} IF NOT EXISTS "
            f"FOR (n:{self.label}) REQUIRE n.{self.property} IS UNIQUE"
        )

    @property
    def drop_ddl(self) -> str:
        return f"DROP CONSTRAINT {self.name} IF EXISTS"


@dataclass(frozen=True, slots=True)
class FulltextIndexSpec:
    name: str
    label: str
    properties: tuple[str, ...]

    @property
    def ddl(self) -> str:
        properties = ", ".join(f"n.{prop}" for prop in self.properties)
        return (
            f"CREATE FULLTEXT INDEX {self.name} IF NOT EXISTS "
            f"FOR (n:{self.label}) ON EACH [{properties}]"
        )

    @property
    def drop_ddl(self) -> str:
        return f"DROP INDEX {self.name} IF EXISTS"


@dataclass(frozen=True, slots=True)
class VectorIndexSpec:
    """One Neo4j vector index for a ``(label, space)`` pair (ADR 0009)."""

    name: str
    label: str
    property: str
    space: str
    dimensions: int
    similarity_function: str = "cosine"

    @property
    def ddl(self) -> str:
        return (
            f"CREATE VECTOR INDEX {self.name} IF NOT EXISTS "
            f"FOR (n:{self.label}) ON (n.{self.property}) "
            "OPTIONS {indexConfig: {"
            f"`vector.dimensions`: {self.dimensions}, "
            f"`vector.similarity_function`: '{self.similarity_function}'"
            "}}"
        )

    @property
    def drop_ddl(self) -> str:
        return f"DROP INDEX {self.name} IF EXISTS"


_NODE_LABELS = (
    "Paper",
    "WebPage",
    "Author",
    "Section",
    "Chunk",
    "Figure",
    "Note",
    "Category",
    "User",
)
_PAPER_IDENTIFIERS = ("doi", "arxiv_id", "openalex_id", "zotero_key")

SCHEMA_CONSTRAINTS: tuple[ConstraintSpec, ...] = (
    *(ConstraintSpec(f"{label.lower()}_id_unique", label, "id") for label in _NODE_LABELS),
    *(
        ConstraintSpec(f"paper_{identifier}_unique", "Paper", identifier)
        for identifier in _PAPER_IDENTIFIERS
    ),
    ConstraintSpec("webpage_url_unique", "WebPage", "url"),
)

SCHEMA_FULLTEXT_INDEXES: tuple[FulltextIndexSpec, ...] = (
    FulltextIndexSpec("ft_paper", "Paper", ("title", "abstract")),
    FulltextIndexSpec("ft_web_page", "WebPage", ("title", "description")),
    FulltextIndexSpec("ft_chunk", "Chunk", ("text",)),
    FulltextIndexSpec("ft_note", "Note", ("title", "body")),
    FulltextIndexSpec("ft_figure", "Figure", ("caption", "ocr_text")),
)


def vector_index_specs(
    registry: EmbeddingSpaceRegistry | None = None,
) -> tuple[VectorIndexSpec, ...]:
    """Return one vector index per covered ``(label, space)`` pair."""

    if registry is None:
        return ()
    specs: list[VectorIndexSpec] = []
    for space in registry:
        for label in space.covered_labels:
            if label not in VECTOR_LABELS:
                raise SchemaError(f"Unsupported vector label: {label!r}")
            specs.append(
                VectorIndexSpec(
                    name=vector_index_name(label, space.name),
                    label=label,
                    property=space.property_name,
                    space=space.name,
                    dimensions=space.dims,
                )
            )
    specs.sort(key=lambda spec: spec.name)
    return tuple(specs)


def _as_set(value: Any) -> set[str]:
    if value is None:
        return set()
    return {str(item) for item in value}


def _existing_constraints(client: GraphClient) -> dict[str, Any]:
    return {row["name"]: row for row in client.query(SHOW_CONSTRAINTS_QUERY)}


def _existing_indexes(client: GraphClient) -> dict[str, Any]:
    return {row["name"]: row for row in client.query(SHOW_INDEXES_QUERY)}


def _constraint_problem(spec: ConstraintSpec, row: Any) -> str | None:
    actual_type = row.get("type")
    actual_labels = _as_set(row.get("labelsOrTypes"))
    actual_properties = _as_set(row.get("properties"))
    if (
        actual_type == "UNIQUENESS"
        and actual_labels == {spec.label}
        and actual_properties == {spec.property}
    ):
        return None
    return (
        f"constraint {spec.name!r} exists as {actual_type} on "
        f"{sorted(actual_labels)} {sorted(actual_properties)} instead of UNIQUENESS on "
        f"[{spec.label}] {[spec.property]}"
    )


def _index_problem(spec: FulltextIndexSpec, row: Any) -> str | None:
    actual_type = row.get("type")
    actual_labels = _as_set(row.get("labelsOrTypes"))
    actual_properties = _as_set(row.get("properties"))
    if (
        actual_type == "FULLTEXT"
        and actual_labels == {spec.label}
        and actual_properties == set(spec.properties)
    ):
        return None
    return (
        f"index {spec.name!r} exists as {actual_type} on "
        f"{sorted(actual_labels)} {sorted(actual_properties)} instead of FULLTEXT on "
        f"[{spec.label}] {list(spec.properties)}"
    )


def _vector_index_config(row: Any) -> tuple[int | None, str | None]:
    options = row.get("options")
    if not isinstance(options, Mapping):
        return None, None
    config = options.get("indexConfig", options.get("index_config", options))
    if not isinstance(config, Mapping):
        return None, None
    dimensions = config.get("vector.dimensions", config.get("vector_dimensions"))
    similarity = config.get(
        "vector.similarity_function",
        config.get("vector_similarity_function"),
    )
    parsed_dimensions = (
        dimensions if isinstance(dimensions, int) and not isinstance(dimensions, bool) else None
    )
    parsed_similarity = similarity if isinstance(similarity, str) else None
    return parsed_dimensions, parsed_similarity


def _vector_index_problem(spec: VectorIndexSpec, row: Any) -> str | None:
    actual_type = row.get("type")
    actual_labels = _as_set(row.get("labelsOrTypes"))
    actual_properties = _as_set(row.get("properties"))
    if (
        actual_type != "VECTOR"
        or actual_labels != {spec.label}
        or actual_properties != {spec.property}
    ):
        return (
            f"index {spec.name!r} exists as {actual_type} on "
            f"{sorted(actual_labels)} {sorted(actual_properties)} instead of VECTOR on "
            f"[{spec.label}] [{spec.property}]"
        )
    dimensions, similarity = _vector_index_config(row)
    if dimensions != spec.dimensions:
        return (
            f"vector index {spec.name!r} has dimensions {dimensions!r} instead of "
            f"{spec.dimensions}; dimensions are fixed at creation and must not be altered "
            "in place (register a new space and backfill instead)"
        )
    if similarity is None or similarity.casefold() != spec.similarity_function.casefold():
        return (
            f"vector index {spec.name!r} has similarity {similarity!r} instead of "
            f"{spec.similarity_function!r}"
        )
    return None


def _schema_conflicts(
    client: GraphClient,
    registry: EmbeddingSpaceRegistry | None = None,
) -> list[str]:
    constraints = _existing_constraints(client)
    indexes = _existing_indexes(client)
    conflicts: list[str] = []
    for constraint in SCHEMA_CONSTRAINTS:
        row = constraints.get(constraint.name)
        if row is not None:
            problem = _constraint_problem(constraint, row)
            if problem is not None:
                conflicts.append(problem)
    for index in SCHEMA_FULLTEXT_INDEXES:
        row = indexes.get(index.name)
        if row is not None:
            problem = _index_problem(index, row)
            if problem is not None:
                conflicts.append(problem)
    for vector_index in vector_index_specs(registry):
        row = indexes.get(vector_index.name)
        if row is not None:
            problem = _vector_index_problem(vector_index, row)
            if problem is not None:
                conflicts.append(problem)
    return conflicts


def verify_schema(
    client: GraphClient,
    registry: EmbeddingSpaceRegistry | None = None,
) -> None:
    """Raise SchemaError unless all expected constraints and indexes are present and match."""

    constraints = _existing_constraints(client)
    indexes = _existing_indexes(client)
    problems = _schema_conflicts(client, registry)
    for constraint in SCHEMA_CONSTRAINTS:
        row = constraints.get(constraint.name)
        if row is None:
            problems.append(f"constraint {constraint.name!r} is missing")
        elif (problem := _constraint_problem(constraint, row)) is not None:
            problems.append(problem)
    for index in SCHEMA_FULLTEXT_INDEXES:
        row = indexes.get(index.name)
        if row is None:
            problems.append(f"index {index.name!r} is missing")
        elif (problem := _index_problem(index, row)) is not None:
            problems.append(problem)
    for vector_index in vector_index_specs(registry):
        row = indexes.get(vector_index.name)
        if row is None:
            problems.append(f"vector index {vector_index.name!r} is missing")
        elif (problem := _vector_index_problem(vector_index, row)) is not None:
            problems.append(problem)
    if problems:
        unique_problems = list(dict.fromkeys(problems))
        raise SchemaError("Neo4j schema mismatch: " + "; ".join(unique_problems))


def seed_local_user(client: GraphClient) -> None:
    now = datetime.now(UTC).isoformat()
    client.execute_write(
        SEED_LOCAL_USER_QUERY,
        {"id": LOCAL_USER_ID, "name": LOCAL_USER_NAME, "created_at": now},
    )


def apply_schema(
    client: GraphClient,
    registry: EmbeddingSpaceRegistry | None = None,
) -> None:
    """Create missing constraints/indexes and seed the local user.

    Vector indexes come from the configured embedding space registry; existing
    vector indexes with conflicting dimensions or names are rejected before
    any DDL is attempted (dimensions are never altered in place). Existing
    objects are verified again after creation. Re-running is a no-op apart
    from the idempotent local-user MERGE.
    """

    vector_indexes = vector_index_specs(registry)
    conflicts = _schema_conflicts(client, registry)
    if conflicts:
        raise SchemaError("Neo4j schema mismatch: " + "; ".join(conflicts))
    try:
        for constraint in SCHEMA_CONSTRAINTS:
            client.execute_schema(constraint.ddl)
        for index in SCHEMA_FULLTEXT_INDEXES:
            client.execute_schema(index.ddl)
        for vector_index in vector_indexes:
            client.execute_schema(vector_index.ddl)
    except SchemaError:
        raise
    except Exception as exc:
        raise SchemaError(f"Failed to apply Neo4j schema ({type(exc).__name__}): {exc}") from exc
    verify_schema(client, registry)
    seed_local_user(client)
