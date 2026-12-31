import uuid
from datetime import datetime
from typing import Any

import pytest

from app.graph.schema import (
    LOCAL_USER_ID,
    LOCAL_USER_NAME,
    SCHEMA_CONSTRAINTS,
    SCHEMA_FULLTEXT_INDEXES,
    SchemaError,
    apply_schema,
    verify_schema,
)
from tests.fakes import FakeSchemaClient


def _constraint_row(spec: Any) -> dict[str, Any]:
    return {
        "name": spec.name,
        "type": "UNIQUENESS",
        "labelsOrTypes": [spec.label],
        "properties": [spec.property],
    }


def _index_row(spec: Any) -> dict[str, Any]:
    return {
        "name": spec.name,
        "type": "FULLTEXT",
        "labelsOrTypes": [spec.label],
        "properties": list(spec.properties),
    }


def _full_schema_client() -> FakeSchemaClient:
    return FakeSchemaClient(
        constraints=[_constraint_row(spec) for spec in SCHEMA_CONSTRAINTS],
        indexes=[_index_row(spec) for spec in SCHEMA_FULLTEXT_INDEXES],
    )


def _apply_schema_ddl(fake: FakeSchemaClient, statement: str) -> None:
    for constraint in SCHEMA_CONSTRAINTS:
        if statement == constraint.ddl:
            fake.constraints.append(_constraint_row(constraint))
            return
    for index in SCHEMA_FULLTEXT_INDEXES:
        if statement == index.ddl:
            fake.indexes.append(_index_row(index))
            return


def test_expected_schema_objects_match_adr() -> None:
    constraint_names = {spec.name for spec in SCHEMA_CONSTRAINTS}
    assert {
        "paper_id_unique",
        "author_id_unique",
        "section_id_unique",
        "chunk_id_unique",
        "figure_id_unique",
        "note_id_unique",
        "category_id_unique",
        "user_id_unique",
        "paper_doi_unique",
        "paper_arxiv_id_unique",
        "paper_openalex_id_unique",
        "paper_zotero_key_unique",
    } == constraint_names

    assert [(index.name, index.label, index.properties) for index in SCHEMA_FULLTEXT_INDEXES] == [
        ("ft_paper", "Paper", ("title", "abstract")),
        ("ft_chunk", "Chunk", ("text",)),
        ("ft_note", "Note", ("title", "body")),
        ("ft_figure", "Figure", ("caption", "ocr_text")),
    ]


def test_schema_ddl_is_idempotent_and_does_not_create_vector_indexes() -> None:
    for constraint in SCHEMA_CONSTRAINTS:
        assert constraint.ddl.startswith("CREATE CONSTRAINT ")
        assert " IF NOT EXISTS " in constraint.ddl
        assert "REQUIRE n." in constraint.ddl
        assert constraint.ddl.endswith(" IS UNIQUE")
    for index in SCHEMA_FULLTEXT_INDEXES:
        assert index.ddl.startswith("CREATE FULLTEXT INDEX ")
        assert " IF NOT EXISTS " in index.ddl
        assert "VECTOR" not in index.ddl.upper()


def test_schema_identifiers_are_safe_fragments() -> None:
    for spec in (*SCHEMA_CONSTRAINTS, *SCHEMA_FULLTEXT_INDEXES):
        assert spec.name.replace("_", "").isalnum()
        assert spec.label.replace("_", "").isalnum()
    for constraint in SCHEMA_CONSTRAINTS:
        assert constraint.property.replace("_", "").isalnum()
    for index in SCHEMA_FULLTEXT_INDEXES:
        assert all(prop.replace("_", "").isalnum() for prop in index.properties)


def test_local_user_id_is_a_fixed_uuid() -> None:
    parsed = uuid.UUID(LOCAL_USER_ID)
    assert str(parsed) == LOCAL_USER_ID
    assert LOCAL_USER_NAME == "local"


def test_apply_schema_executes_all_ddl_and_seeds_user() -> None:
    fake = FakeSchemaClient(on_execute_schema=_apply_schema_ddl)

    apply_schema(fake)

    assert fake.schema_statements == [
        *(constraint.ddl for constraint in SCHEMA_CONSTRAINTS),
        *(index.ddl for index in SCHEMA_FULLTEXT_INDEXES),
    ]
    assert len(fake.writes) == 1
    statement, parameters = fake.writes[0]
    assert "MERGE (u:User {id: $id})" in statement
    assert "ON CREATE SET" in statement
    assert parameters["id"] == LOCAL_USER_ID
    assert parameters["name"] == LOCAL_USER_NAME
    datetime.fromisoformat(parameters["created_at"])


def test_apply_schema_is_repeatable_against_existing_schema() -> None:
    fake = _full_schema_client()
    apply_schema(fake)
    apply_schema(fake)

    expected = [constraint.ddl for constraint in SCHEMA_CONSTRAINTS] + [
        index.ddl for index in SCHEMA_FULLTEXT_INDEXES
    ]
    assert fake.schema_statements == expected * 2
    assert len(fake.writes) == 2


def test_conflicting_existing_constraint_fails_before_any_ddl() -> None:
    constraints = [
        _constraint_row(spec)
        if spec.name != "paper_id_unique"
        else {
            "name": "paper_id_unique",
            "type": "UNIQUENESS",
            "labelsOrTypes": ["Paper"],
            "properties": ["title"],
        }
        for spec in SCHEMA_CONSTRAINTS
    ]
    fake = FakeSchemaClient(
        constraints=constraints,
        indexes=[_index_row(spec) for spec in SCHEMA_FULLTEXT_INDEXES],
    )

    with pytest.raises(SchemaError, match="paper_id_unique"):
        apply_schema(fake)

    assert fake.schema_statements == []
    assert fake.writes == []


def test_conflicting_existing_index_fails_before_any_ddl() -> None:
    indexes = [
        _index_row(spec)
        if spec.name != "ft_chunk"
        else {
            "name": "ft_chunk",
            "type": "RANGE",
            "labelsOrTypes": ["Chunk"],
            "properties": ["text"],
        }
        for spec in SCHEMA_FULLTEXT_INDEXES
    ]
    fake = FakeSchemaClient(
        constraints=[_constraint_row(spec) for spec in SCHEMA_CONSTRAINTS],
        indexes=indexes,
    )

    with pytest.raises(SchemaError, match="ft_chunk"):
        apply_schema(fake)

    assert fake.schema_statements == []


def test_apply_schema_verifies_ddl_took_effect() -> None:
    fake = FakeSchemaClient()

    with pytest.raises(SchemaError, match="missing"):
        apply_schema(fake)

    assert len(fake.schema_statements) == len(SCHEMA_CONSTRAINTS) + len(SCHEMA_FULLTEXT_INDEXES)
    assert fake.writes == []


def test_apply_schema_wraps_ddl_errors() -> None:
    def fail(_fake: FakeSchemaClient, _statement: str) -> None:
        raise RuntimeError("neo4j rejected DDL")

    fake = FakeSchemaClient(on_execute_schema=fail)

    with pytest.raises(SchemaError, match="neo4j rejected DDL"):
        apply_schema(fake)


def test_verify_schema_accepts_matching_objects() -> None:
    verify_schema(_full_schema_client())
