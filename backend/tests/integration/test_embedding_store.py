import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.graph.notes import NoteCreateInput, NoteParent, NotesRepository
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.schema import (
    SHOW_INDEXES_QUERY,
    SchemaError,
    apply_schema,
    vector_index_specs,
    verify_schema,
)
from app.graph.structure import (
    ChunkInput,
    FigureInput,
    PaperStructure,
    PaperStructureRepository,
    SectionInput,
)
from app.main import create_app
from app.search.backfill import EmbeddingBackfillService
from app.search.provider import EmbeddingProviders, EmbeddingTransientError
from app.search.registry import parse_embedding_spaces
from app.search.service import EmbeddingService
from app.search.store import Neo4jVectorStore, decode_embedding_meta
from app.storage import FilesystemBlobStore
from tests.embedding_fakes import FakeEmbeddingProvider

pytestmark = pytest.mark.integration

TEXT: dict[str, Any] = {
    "provider": "fake",
    "model": "text-model",
    "version": "1",
    "dims": 4,
    "modalities": ["text"],
}
IMAGE: dict[str, Any] = {
    "provider": "fake",
    "model": "mm-model",
    "version": "2",
    "dims": 4,
    "modalities": ["text", "image"],
}


def _registry(spaces: Mapping[str, Any] | None = None):
    return parse_embedding_spaces({"text": TEXT, "image": IMAGE} if spaces is None else spaces)


def _vector_dimensions(row: Any) -> int:
    options = row["options"]
    assert isinstance(options, dict)
    config = options["indexConfig"]
    return int(config["vector.dimensions"])


def test_apply_schema_provisions_vector_indexes_and_validates_them(
    neo4j_client: Neo4jClient,
) -> None:
    registry = _registry()
    apply_schema(neo4j_client, registry)
    verify_schema(neo4j_client, registry)
    apply_schema(neo4j_client, registry)

    indexes = {row["name"]: row for row in neo4j_client.query(SHOW_INDEXES_QUERY)}
    for spec in vector_index_specs(registry):
        row = indexes[spec.name]
        assert row["type"] == "VECTOR"
        assert set(row["labelsOrTypes"]) == {spec.label}
        assert set(row["properties"]) == {spec.property}
        assert _vector_dimensions(row) == spec.dimensions
        assert row["options"]["indexConfig"]["vector.similarity_function"].lower() == "cosine"


def test_apply_schema_rejects_dimension_conflict_without_altering_index(
    neo4j_client: Neo4jClient,
) -> None:
    neo4j_client.execute_schema(
        "CREATE VECTOR INDEX vec_chunk_text IF NOT EXISTS "
        "FOR (n:Chunk) ON (n.emb_text) "
        "OPTIONS {indexConfig: {`vector.dimensions`: 8, "
        "`vector.similarity_function`: 'cosine'}}"
    )
    registry = _registry({"text": TEXT})

    with pytest.raises(SchemaError, match="vec_chunk_text") as exc_info:
        apply_schema(neo4j_client, registry)

    assert "dimensions 8 instead of 4" in str(exc_info.value)
    indexes = {row["name"]: row for row in neo4j_client.query(SHOW_INDEXES_QUERY)}
    assert _vector_dimensions(indexes["vec_chunk_text"]) == 8
    for spec in vector_index_specs(registry):
        if spec.name != "vec_chunk_text":
            assert spec.name not in indexes


def test_adding_space_provisions_new_index_without_changing_existing_vectors(
    neo4j_client: Neo4jClient,
) -> None:
    registry_v1 = _registry({"text": TEXT})
    apply_schema(neo4j_client, registry_v1)
    neo4j_client.execute_write(
        "CREATE (:Paper {id: 'p1', title: 'Paper', emb_text: $vector, embedding_meta: $meta})",
        {"vector": [0.1, 0.2, 0.3, 0.4], "meta": json.dumps({"text": "fake/text-model@1"})},
    )

    v2_space: dict[str, Any] = {
        "provider": "fake",
        "model": "text-model-v2",
        "version": "1",
        "dims": 3,
        "modalities": ["text"],
    }
    registry_v2 = _registry({"text": TEXT, "text_v2": v2_space})
    apply_schema(neo4j_client, registry_v2)
    verify_schema(neo4j_client, registry_v2)

    indexes = {row["name"]: row for row in neo4j_client.query(SHOW_INDEXES_QUERY)}
    assert _vector_dimensions(indexes["vec_paper_text"]) == 4
    assert _vector_dimensions(indexes["vec_paper_text_v2"]) == 3

    before = neo4j_client.query(
        "MATCH (p:Paper {id: 'p1'}) RETURN p.emb_text AS vector, p.embedding_meta AS meta"
    )[0]
    assert list(before["vector"]) == [0.1, 0.2, 0.3, 0.4]

    store = Neo4jVectorStore(neo4j_client)
    written = store.write_vectors(
        "Paper",
        registry_v2.require("text_v2"),
        {"p1": [0.5, 0.6, 0.7]},
    )
    assert written == 1
    after = neo4j_client.query(
        "MATCH (p:Paper {id: 'p1'}) RETURN p.emb_text AS text_vector, "
        "p.emb_text_v2 AS v2_vector, p.embedding_meta AS meta"
    )[0]
    assert list(after["text_vector"]) == [0.1, 0.2, 0.3, 0.4]
    assert list(after["v2_vector"]) == [0.5, 0.6, 0.7]
    assert decode_embedding_meta(after["meta"]) == {
        "text": "fake/text-model@1",
        "text_v2": "fake/text-model-v2@1",
    }


def test_backfill_writes_vectors_and_metadata_without_changing_user_data(
    neo4j_client: Neo4jClient,
    tmp_path: Path,
) -> None:
    registry = _registry()
    apply_schema(neo4j_client, registry)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    crop_key = blob_store.put_bytes(b"figure-crop")
    papers = PapersRepository(neo4j_client)
    paper = papers.upsert(PaperUpsertInput(title="Paper title", abstract="Abstract")).paper
    PaperStructureRepository(neo4j_client).replace_paper_structure(
        paper.id,
        PaperStructure(
            sections=(
                SectionInput(
                    kind="methods",
                    title="Methods",
                    order=0,
                    chunks=(
                        ChunkInput(
                            text="Chunk body",
                            order=0,
                            token_count=2,
                            char_start=0,
                            char_end=10,
                        ),
                    ),
                ),
            ),
            figures=(
                FigureInput(
                    order=0,
                    label="Fig. 1",
                    caption="Figure caption",
                    ocr_text="Figure OCR",
                    image_blob=crop_key,
                ),
            ),
        ),
    )
    note = NotesRepository(neo4j_client).create(
        NoteCreateInput(
            kind="note",
            title="Note title",
            body="Note body",
            parent=NoteParent(type="paper", id=paper.id),
        ),
        user_id="8a3f6e2c-9b1d-4c7a-8e5f-0a2b4c6d8e1f",
    )
    chunk_id = extra_id(neo4j_client, "Chunk")
    figure_id = extra_id(neo4j_client, "Figure")
    provider = FakeEmbeddingProvider()
    service = EmbeddingService(
        registry=registry,
        providers=EmbeddingProviders({"fake": provider}),
        store=Neo4jVectorStore(neo4j_client),
        blob_store=blob_store,
    )

    report = EmbeddingBackfillService(service).run()

    assert report.total_embedded == 5
    text_report = report.space_report("text")
    image_report = report.space_report("image")
    assert text_report is not None and text_report.total_embedded == 4
    assert image_report is not None and image_report.total_embedded == 1

    chunk_rows = neo4j_client.query(
        "MATCH (c:Chunk {id: $id}) RETURN c.text AS text, c.emb_text AS vector, "
        "c.embedding_meta AS meta",
        {"id": chunk_id},
    )
    assert chunk_rows[0]["text"] == "Chunk body"
    assert len(chunk_rows[0]["vector"]) == 4
    assert decode_embedding_meta(chunk_rows[0]["meta"]) == {"text": "fake/text-model@1"}

    figure_rows = neo4j_client.query(
        "MATCH (f:Figure {id: $id}) RETURN f.caption AS caption, "
        "f.emb_text AS text_vector, f.emb_image AS image_vector, "
        "f.embedding_meta AS meta",
        {"id": figure_id},
    )
    assert figure_rows[0]["caption"] == "Figure caption"
    assert len(figure_rows[0]["text_vector"]) == 4
    assert len(figure_rows[0]["image_vector"]) == 4
    assert decode_embedding_meta(figure_rows[0]["meta"]) == {
        "text": "fake/text-model@1",
        "image": "fake/mm-model@2",
    }

    note_before = neo4j_client.query(
        "MATCH (n:Note {id: $id}) RETURN n.title AS title, n.body AS body, "
        "n.updated_at AS updated_at",
        {"id": note.id},
    )[0]
    assert note_before["title"] == "Note title"
    assert note_before["body"] == "Note body"

    calls = len(provider.calls)
    second = EmbeddingBackfillService(service).run()
    assert second.total_embedded == 0
    assert len(provider.calls) == calls
    note_after = neo4j_client.query(
        "MATCH (n:Note {id: $id}) RETURN n.title AS title, n.body AS body, "
        "n.updated_at AS updated_at",
        {"id": note.id},
    )[0]
    assert dict(note_after) == dict(note_before)

    # Stale metadata and a changed vector are repaired by another run.
    neo4j_client.execute_write(
        "MATCH (c:Chunk {id: $id}) SET c.emb_text = [0.0, 0.0, 0.0, 0.0], c.embedding_meta = $meta",
        {"id": chunk_id, "meta": json.dumps({"text": "fake/old@1"})},
    )
    repaired = EmbeddingBackfillService(service).run(spaces=["text"])
    assert repaired.total_embedded == 1
    repaired_rows = neo4j_client.query(
        "MATCH (c:Chunk {id: $id}) RETURN c.emb_text AS vector, c.embedding_meta AS meta",
        {"id": chunk_id},
    )
    assert list(repaired_rows[0]["vector"]) != [0.0, 0.0, 0.0, 0.0]
    assert decode_embedding_meta(repaired_rows[0]["meta"]) == {"text": "fake/text-model@1"}


def extra_id(client: Neo4jClient, label: str) -> str:
    rows = client.query(f"MATCH (n:{label}) RETURN n.id AS id LIMIT 1")
    assert rows
    return str(rows[0]["id"])


def test_vector_index_serves_similarity_queries(
    neo4j_client: Neo4jClient,
) -> None:
    registry = _registry({"text": TEXT})
    apply_schema(neo4j_client, registry)
    store = Neo4jVectorStore(neo4j_client)
    neo4j_client.execute_write("CREATE (:Chunk {id: 'c1', text: 'one', order: 0, token_count: 1})")
    neo4j_client.execute_write("CREATE (:Chunk {id: 'c2', text: 'two', order: 1, token_count: 1})")
    space = registry.require("text")
    store.write_vectors("Chunk", space, {"c1": [0.0, 0.0, 0.0, 1.0]})
    store.write_vectors("Chunk", space, {"c2": [1.0, 0.0, 0.0, 0.0]})
    neo4j_client.query("CALL db.awaitIndexes(15)")

    rows = neo4j_client.query(
        "CALL db.index.vector.queryNodes('vec_chunk_text', 1, $vector) "
        "YIELD node, score RETURN node.id AS id, score",
        {"vector": [0.0, 0.0, 0.0, 1.0]},
    )

    assert rows
    assert rows[0]["id"] == "c1"
    assert rows[0]["score"] == pytest.approx(1.0)


def test_note_api_embeds_after_write_and_survives_provider_failure(
    neo4j_client: Neo4jClient,
    neo4j_settings: Settings,
) -> None:
    registry = _registry({"text": TEXT})
    apply_schema(neo4j_client, registry)
    paper = PapersRepository(neo4j_client).upsert(PaperUpsertInput(title="Parent")).paper
    provider = FakeEmbeddingProvider()
    service = EmbeddingService(
        registry=registry,
        providers=EmbeddingProviders({"fake": provider}),
        store=Neo4jVectorStore(neo4j_client),
    )
    with TestClient(
        create_app(settings=neo4j_settings, embedding_service=service),
        raise_server_exceptions=False,
    ) as client:
        created = client.post(
            "/api/v1/notes",
            json={
                "kind": "note",
                "title": "Embedded note",
                "body": "Body",
                "parent": {"type": "paper", "id": paper.id},
            },
        )
        assert created.status_code == 201
        note_id = created.json()["id"]

    rows = neo4j_client.query(
        "MATCH (n:Note {id: $id}) RETURN n.emb_text AS vector, n.embedding_meta AS meta",
        {"id": note_id},
    )
    assert len(rows[0]["vector"]) == 4
    assert decode_embedding_meta(rows[0]["meta"]) == {"text": "fake/text-model@1"}

    provider.fail_with(EmbeddingTransientError("provider down"))
    with TestClient(
        create_app(settings=neo4j_settings, embedding_service=service),
        raise_server_exceptions=False,
    ) as client:
        updated = client.patch(f"/api/v1/notes/{note_id}", json={"body": "Updated"})
        assert updated.status_code == 200
        assert updated.json()["body"] == "Updated"
        failed = client.post(
            "/api/v1/notes",
            json={
                "kind": "note",
                "title": "Saved despite failure",
                "body": "Still saved",
                "parent": {"type": "paper", "id": paper.id},
            },
        )
        assert failed.status_code == 201
        failed_id = failed.json()["id"]

    assert (
        neo4j_client.query("MATCH (n:Note {id: $id}) RETURN n.body AS body", {"id": note_id})[0][
            "body"
        ]
        == "Updated"
    )
    assert (
        neo4j_client.query("MATCH (n:Note {id: $id}) RETURN n.title AS title", {"id": failed_id})[
            0
        ]["title"]
        == "Saved despite failure"
    )
