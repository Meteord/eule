from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.graph.notes import NoteCreateInput, NoteParent, NotesRepository
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.schema import LOCAL_USER_ID, apply_schema
from app.search.models import SearchRequest
from app.search.provider import EmbeddingProviders
from app.search.registry import parse_embedding_spaces, spaces_to_config
from app.search.repository import Neo4jSearchRepository
from app.search.retrieval import SearchService
from app.search.service import EmbeddingService
from app.search.store import Neo4jVectorStore
from app.storage import FilesystemBlobStore
from evals.corpus import load_corpus, load_queries
from evals.runner import DEFAULT_CORPUS_PATH, DEFAULT_QUERIES_PATH, run_evaluation
from evals.seeding import seed_corpus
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


def test_eval_runner_seeds_searches_and_purges_only_eval_corpus(
    neo4j_client: Neo4jClient,
    neo4j_settings: Settings,
    tmp_path: Path,
) -> None:
    registry = parse_embedding_spaces({"text": TEXT, "image": IMAGE})
    settings = neo4j_settings.model_copy(
        update={
            "embedding_spaces": spaces_to_config(registry),
            "chunk_target_tokens": 150,
            "chunk_overlap_tokens": 20,
            "retrieval_rrf_k": 60,
            "retrieval_overfetch_factor": 4,
            "retrieval_top_k": 10,
        }
    )
    client = neo4j_client
    apply_schema(client, registry)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    provider = FakeEmbeddingProvider()
    embedding_service = EmbeddingService(
        registry=registry,
        providers=EmbeddingProviders({provider.name: provider}),
        store=Neo4jVectorStore(client),
        blob_store=blob_store,
    )
    search_service = SearchService(
        repository=Neo4jSearchRepository(client),
        embedding_service=embedding_service,
        rrf_k=settings.retrieval_rrf_k,
        overfetch_factor=settings.retrieval_overfetch_factor,
        default_top_k=settings.retrieval_top_k,
    )

    papers_repo = PapersRepository(client)
    notes_repo = NotesRepository(client)
    user_paper = papers_repo.upsert(
        PaperUpsertInput(title="Unrelated Researcher Paper", status="ready")
    ).paper
    user_note = notes_repo.create(
        NoteCreateInput(
            kind="note",
            title="Unrelated researcher note",
            body="This note must survive evaluation corpus seeding.",
            parent=NoteParent(type="paper", id=user_paper.id),
        ),
        user_id=LOCAL_USER_ID,
    )

    corpus = load_corpus(DEFAULT_CORPUS_PATH)
    query_set = load_queries(DEFAULT_QUERIES_PATH, corpus=corpus)

    ids = seed_corpus(
        corpus=corpus,
        client=client,
        blob_store=blob_store,
        embedding_service=embedding_service,
        chunk_target_tokens=settings.chunk_target_tokens,
        chunk_overlap_tokens=settings.chunk_overlap_tokens,
    )
    assert len(ids.papers) == 4
    assert len(ids.notes) == 7
    assert papers_repo.get(user_paper.id) is not None
    assert notes_repo.get(user_note.id) is not None

    result = run_evaluation(
        corpus=corpus,
        query_set=query_set,
        ids=ids,
        search_service=search_service,
        settings=settings,
        registry=registry,
        modes=("keyword", "hybrid", "semantic"),
        top_k=10,
        k=10,
        git_revision="integration-test",
        git_dirty=False,
        timestamp="2026-12-31T00:00:00Z",
    )

    assert result["schema_version"] == 1
    assert result["config"]["chunking"] == {"target_tokens": 150, "overlap_tokens": 20}
    assert result["config"]["spaces"][0]["name"] == "image"
    assert result["config"]["spaces"][1]["name"] == "text"
    assert len(result["evaluations"]) == len(query_set.queries) * 3
    assert set(result["summary"]["hybrid"]["by_result_type"]) == {"paper", "note", "figure"}
    assert result["summary"]["keyword"]["overall"]["queries"] == len(query_set.queries)
    assert result["summary"]["semantic"]["overall"]["queries"] == len(query_set.queries)

    hybrid_response = search_service.search(
        SearchRequest(
            query="masked language model pretraining",
            mode="hybrid",
            types=("paper",),
            top_k=10,
        )
    )
    assert any(hit.type == "paper" for hit in hybrid_response.hits)
    captioned = search_service.search(
        SearchRequest(
            query="Transformer model architecture diagram",
            mode="keyword",
            types=("figure",),
            top_k=10,
        )
    )
    assert captioned.hits

    # Re-seeding purges the marked corpus without duplicating notes and keeps
    # unrelated researcher data intact.
    second_ids = seed_corpus(
        corpus=corpus,
        client=client,
        blob_store=blob_store,
        embedding_service=embedding_service,
        chunk_target_tokens=settings.chunk_target_tokens,
        chunk_overlap_tokens=settings.chunk_overlap_tokens,
    )
    assert len(second_ids.notes) == 7
    note_count = client.query("MATCH (n:Note) RETURN count(n) AS count")[0]["count"]
    assert note_count == 8
    assert papers_repo.get(user_paper.id) is not None
    assert notes_repo.get(user_note.id) is not None
