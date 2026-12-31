from datetime import datetime
from typing import Any

import pytest
from neo4j.exceptions import ConstraintError

from app.graph.driver import Neo4jClient
from app.graph.schema import (
    LOCAL_USER_ID,
    SCHEMA_CONSTRAINTS,
    SCHEMA_FULLTEXT_INDEXES,
    SHOW_CONSTRAINTS_QUERY,
    SHOW_INDEXES_QUERY,
    SchemaError,
    apply_schema,
    verify_schema,
)

pytestmark = pytest.mark.integration


def _row_fingerprint(row: Any, keys: tuple[str, ...]) -> tuple[Any, ...]:
    values = []
    for key in keys:
        value = row.get(key)
        if isinstance(value, list):
            value = tuple(sorted(str(item) for item in value))
        values.append(value)
    return tuple(values)


def _schema_fingerprint(client: Neo4jClient) -> tuple[list[Any], list[Any]]:
    constraints = sorted(
        (
            _row_fingerprint(row, ("name", "type", "labelsOrTypes", "properties"))
            for row in client.query(SHOW_CONSTRAINTS_QUERY)
        ),
        key=str,
    )
    expected_index_names = {spec.name for spec in SCHEMA_FULLTEXT_INDEXES}
    indexes = sorted(
        (
            _row_fingerprint(row, ("name", "type", "labelsOrTypes", "properties"))
            for row in client.query(SHOW_INDEXES_QUERY)
            if row["name"] in expected_index_names
        ),
        key=str,
    )
    return constraints, indexes


def test_apply_schema_creates_expected_objects_and_is_idempotent(
    neo4j_client: Neo4jClient,
) -> None:
    apply_schema(neo4j_client)
    verify_schema(neo4j_client)

    constraints = {row["name"]: row for row in neo4j_client.query(SHOW_CONSTRAINTS_QUERY)}
    indexes = {row["name"]: row for row in neo4j_client.query(SHOW_INDEXES_QUERY)}
    for spec in SCHEMA_CONSTRAINTS:
        row = constraints[spec.name]
        assert row["type"] == "UNIQUENESS"
        assert set(row["labelsOrTypes"]) == {spec.label}
        assert set(row["properties"]) == {spec.property}
    for spec in SCHEMA_FULLTEXT_INDEXES:
        row = indexes[spec.name]
        assert row["type"] == "FULLTEXT"
        assert set(row["labelsOrTypes"]) == {spec.label}
        assert set(row["properties"]) == set(spec.properties)

    before = _schema_fingerprint(neo4j_client)
    apply_schema(neo4j_client)
    after = _schema_fingerprint(neo4j_client)

    assert after == before


def test_local_user_seed_is_idempotent_and_preserves_other_data(
    neo4j_client: Neo4jClient,
) -> None:
    apply_schema(neo4j_client)
    first = neo4j_client.query(
        "MATCH (u:User {id: $id}) RETURN u.name AS name, u.created_at AS created_at",
        {"id": LOCAL_USER_ID},
    )
    assert len(first) == 1
    assert first[0]["name"] == "local"
    first_created_at = first[0]["created_at"]
    datetime.fromisoformat(first_created_at)

    neo4j_client.execute_write(
        "CREATE (:Paper {id: $id, title: $title})",
        {"id": "p1", "title": "Existing paper"},
    )
    apply_schema(neo4j_client)

    second = neo4j_client.query(
        "MATCH (u:User {id: $id}) RETURN u.created_at AS created_at",
        {"id": LOCAL_USER_ID},
    )
    user_count = neo4j_client.query("MATCH (u:User) RETURN count(u) AS count")
    paper_count = neo4j_client.query("MATCH (p:Paper {id: 'p1'}) RETURN count(p) AS count")

    assert len(second) == 1
    assert second[0]["created_at"] == first_created_at
    assert user_count[0]["count"] == 1
    assert paper_count[0]["count"] == 1


def test_uniqueness_constraints_reject_duplicates(neo4j_client: Neo4jClient) -> None:
    apply_schema(neo4j_client)
    neo4j_client.execute_write(
        "CREATE (:Paper {id: $id, doi: $doi})",
        {"id": "p1", "doi": "10.1000/example"},
    )

    with pytest.raises(ConstraintError):
        neo4j_client.execute_write(
            "CREATE (:Paper {id: $id, doi: $doi})",
            {"id": "p2", "doi": "10.1000/example"},
        )

    with pytest.raises(ConstraintError):
        neo4j_client.execute_write(
            "CREATE (:Paper {id: $id})",
            {"id": "p1"},
        )

    # Identifier uniqueness ignores nodes without that property.
    neo4j_client.execute_write("CREATE (:Paper {id: $id})", {"id": "p3"})
    neo4j_client.execute_write("CREATE (:Paper {id: $id})", {"id": "p4"})


def test_apply_schema_fails_on_conflicting_constraint(
    neo4j_client: Neo4jClient,
) -> None:
    neo4j_client.execute_schema(
        "CREATE CONSTRAINT paper_id_unique IF NOT EXISTS FOR (n:Paper) REQUIRE n.title IS UNIQUE"
    )

    with pytest.raises(SchemaError, match="paper_id_unique"):
        apply_schema(neo4j_client)

    indexes = {row["name"] for row in neo4j_client.query(SHOW_INDEXES_QUERY)}
    assert "ft_paper" not in indexes
