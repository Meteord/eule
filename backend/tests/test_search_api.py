from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.search.models import MAX_SEARCH_DEPTH, SearchFilters
from app.search.provider import EmbeddingProviders, EmbeddingTransientError
from app.search.registry import parse_embedding_spaces
from app.search.retrieval import SearchService
from app.search.service import EmbeddingService
from tests.embedding_fakes import FakeEmbeddingProvider, FakeVectorStore
from tests.fakes import FakeNeo4jClient, noop_schema_bootstrap
from tests.search_fakes import (
    FakeSearchRepository,
    chunk_candidate,
    figure_candidate,
    note_candidate,
    paper_candidate,
)

TEXT: dict[str, Any] = {
    "provider": "fake",
    "model": "text-model",
    "version": "1",
    "dims": 4,
    "modalities": ["text"],
}


def _service(
    repository: FakeSearchRepository,
    *,
    provider: FakeEmbeddingProvider | None = None,
    registry=None,
    default_top_k: int = 10,
) -> SearchService:
    resolved_registry = parse_embedding_spaces({"text": TEXT}) if registry is None else registry
    resolved_provider = provider or FakeEmbeddingProvider()
    embedding_service = EmbeddingService(
        registry=resolved_registry,
        providers=EmbeddingProviders({resolved_provider.name: resolved_provider}),
        store=FakeVectorStore(),
    )
    return SearchService(
        repository=repository,
        embedding_service=embedding_service,
        default_top_k=default_top_k,
    )


def _client(service: SearchService) -> TestClient:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        search_service=service,
    )
    return TestClient(app, raise_server_exceptions=False)


def _repository() -> FakeSearchRepository:
    return FakeSearchRepository(
        fulltext_results={
            "Paper": (paper_candidate("p1", title="Attention paper"),),
            "Chunk": (
                chunk_candidate(
                    "p1",
                    "c1",
                    text="attention chunk",
                    section_id="s1",
                    section_title="Methods",
                    section_kind="methods",
                ),
            ),
            "Note": (
                note_candidate(
                    "n1",
                    title="Attention note",
                    text="note body",
                    note_kind="claim",
                    paper_id="p1",
                    paper_title="Attention paper",
                ),
            ),
            "Figure": (
                figure_candidate(
                    "f1",
                    caption="Attention figure",
                    image_blob="crop",
                    paper_id="p1",
                    paper_title="Attention paper",
                ),
            ),
        }
    )


def test_search_endpoint_returns_typed_hits_with_paper_context_and_debug() -> None:
    repository = _repository()
    service = _service(repository)

    with _client(service) as client:
        response = client.get(
            "/api/v1/search",
            params={"q": "attention", "types": "paper,note,figure", "debug": "true"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "attention"
    assert body["mode"] == "hybrid"
    assert body["top_k"] == 10
    assert body["offset"] == 0
    assert body["total"] == 3
    hits = body["hits"]
    assert [hit["type"] for hit in hits] == ["paper", "note", "figure"]
    paper_hit = hits[0]
    assert paper_hit["id"] == "p1"
    assert paper_hit["payload"]["paper"] == {
        "id": "p1",
        "title": "Attention paper",
        "year": 2024,
        "venue": "Journal",
    }
    assert paper_hit["payload"]["section"] == {
        "id": "s1",
        "title": "Methods",
        "kind": "methods",
    }
    assert paper_hit["payload"]["chunk_id"] == "c1"
    assert paper_hit["snippet"] == "attention chunk"
    assert paper_hit["debug"]["sources"]
    assert all(
        set(entry) == {"source", "rank", "score", "rrf_score"}
        for entry in paper_hit["debug"]["sources"]
    )
    note_hit = hits[1]
    assert note_hit["id"] == "n1"
    assert note_hit["payload"]["title"] == "Attention note"
    assert note_hit["payload"]["kind"] == "claim"
    assert note_hit["payload"]["paper"]["id"] == "p1"
    figure_hit = hits[2]
    assert figure_hit["id"] == "f1"
    assert figure_hit["payload"]["caption"] == "Attention figure"
    assert figure_hit["payload"]["image_url"] == "/api/v1/figures/f1/image"
    assert figure_hit["payload"]["paper"]["id"] == "p1"
    # One hit per paper even though paper and chunk sources both matched.
    assert sum(1 for hit in hits if hit["type"] == "paper") == 1


def test_search_debug_is_null_when_not_requested() -> None:
    service = _service(_repository())

    with _client(service) as client:
        response = client.get("/api/v1/search", params={"q": "attention"})

    assert response.status_code == 200
    assert all(hit["debug"] is None for hit in response.json()["hits"])


def test_search_accepts_repeated_and_comma_separated_types() -> None:
    repository = FakeSearchRepository(
        fulltext_results={
            "Note": (note_candidate("n1"),),
            "Figure": (figure_candidate("f1"),),
            "Paper": (paper_candidate("p1"),),
        }
    )
    service = _service(repository)

    with _client(service) as client:
        repeated = client.get(
            "/api/v1/search", params=[("q", "x"), ("types", "note"), ("types", "figure")]
        )
        comma = client.get("/api/v1/search", params={"q": "x", "types": "note, figure"})

    assert repeated.status_code == 200
    assert {hit["type"] for hit in repeated.json()["hits"]} == {"note", "figure"}
    assert comma.status_code == 200
    assert {hit["type"] for hit in comma.json()["hits"]} == {"note", "figure"}


def test_search_passes_filters_and_overfetches_to_repository() -> None:
    repository = _repository()
    service = _service(repository)

    with _client(service) as client:
        response = client.get(
            "/api/v1/search",
            params={
                "q": "attention",
                "mode": "keyword",
                "top_k": "4",
                "category": "  cat-1  ",
                "year_from": "2020",
                "year_to": "2024",
                "author": "  Alice  ",
                "paper_id": "  p1  ",
                "section_kind": "methods",
            },
        )

    assert response.status_code == 200
    assert repository.calls
    expected = SearchFilters(
        category="cat-1",
        year_from=2020,
        year_to=2024,
        author="Alice",
        paper_id="p1",
        section_kind="methods",
    )
    assert all(call.filters == expected for call in repository.calls)
    assert all(call.limit == 4 and call.fetch_limit == 16 for call in repository.calls)


def test_search_pagination_slices_deterministic_ranking() -> None:
    notes = tuple(note_candidate(f"n{index}", title=f"Note {index}") for index in range(5))
    repository = FakeSearchRepository(fulltext_results={"Note": notes})
    service = _service(repository)

    with _client(service) as client:
        full = client.get(
            "/api/v1/search",
            params={
                "q": "attention",
                "mode": "keyword",
                "types": "note",
                "top_k": "5",
            },
        )
        pages = [
            client.get(
                "/api/v1/search",
                params={
                    "q": "attention",
                    "mode": "keyword",
                    "types": "note",
                    "top_k": "2",
                    "offset": str(offset),
                },
            )
            for offset in (0, 2, 4)
        ]
        repeated = client.get(
            "/api/v1/search",
            params={
                "q": "attention",
                "mode": "keyword",
                "types": "note",
                "top_k": "2",
                "offset": "2",
            },
        )

    assert full.status_code == 200
    full_body = full.json()
    assert full_body["offset"] == 0
    assert full_body["total"] == 5
    page_bodies = [page.json() for page in pages]
    assert [page.status_code for page in pages] == [200, 200, 200]
    assert [page_body["offset"] for page_body in page_bodies] == [0, 2, 4]
    assert [len(page_body["hits"]) for page_body in page_bodies] == [2, 2, 1]
    assert all(page_body["total"] == 5 for page_body in page_bodies)
    concatenated = [hit["id"] for page_body in page_bodies for hit in page_body["hits"]]
    assert concatenated == [hit["id"] for hit in full_body["hits"]]
    assert repeated.status_code == 200
    assert repeated.json() == page_bodies[1]


def test_search_pagination_returns_empty_page_past_the_end() -> None:
    repository = FakeSearchRepository(
        fulltext_results={"Note": (note_candidate("n1"), note_candidate("n2"))}
    )
    service = _service(repository)

    with _client(service) as client:
        response = client.get(
            "/api/v1/search",
            params={
                "q": "attention",
                "mode": "keyword",
                "types": "note",
                "top_k": "5",
                "offset": "10",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["offset"] == 10
    assert body["total"] == 2
    assert body["hits"] == []


def test_search_offset_expands_source_prefix_and_overfetch() -> None:
    repository = _repository()
    service = _service(repository)

    with _client(service) as client:
        response = client.get(
            "/api/v1/search",
            params={
                "q": "attention",
                "mode": "keyword",
                "top_k": "4",
                "offset": "6",
                "category": "cat-1",
            },
        )

    assert response.status_code == 200
    assert response.json()["offset"] == 6
    assert repository.calls
    assert all(call.limit == 10 and call.fetch_limit == 40 for call in repository.calls)


def test_search_uses_configured_default_top_k() -> None:
    service = _service(_repository(), default_top_k=3)

    with _client(service) as client:
        response = client.get("/api/v1/search", params={"q": "attention"})

    assert response.status_code == 200
    assert response.json()["top_k"] == 3
    assert len(response.json()["hits"]) == 3


@pytest.mark.parametrize(
    "params",
    [
        {"q": "   "},
        {"q": "x", "mode": "fuzzy"},
        {"q": "x", "types": "paper,bad"},
        {"q": "x", "types": " "},
        {"q": "x", "top_k": "0"},
        {"q": "x", "top_k": "101"},
        {"q": "x", "offset": "-1"},
        {"q": "x", "offset": "not-an-int"},
        {"q": "x", "offset": str(MAX_SEARCH_DEPTH)},
        {"q": "x", "offset": "491", "top_k": "10"},
        {"q": "x", "category": " "},
        {"q": "x", "author": " "},
        {"q": "x", "paper_id": " "},
        {"q": "x", "section_kind": "unknown"},
        {"q": "x", "year_from": "2025", "year_to": "2020"},
    ],
)
def test_search_validation_errors_use_error_envelope(params: dict[str, str]) -> None:
    repository = _repository()
    service = _service(repository)

    with _client(service) as client:
        response = client.get("/api/v1/search", params=params)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"] == "Request validation failed"
    assert body["error"]["details"]["errors"]
    assert repository.calls == []


def test_missing_q_uses_validation_error_envelope() -> None:
    service = _service(_repository())

    with _client(service) as client:
        response = client.get("/api/v1/search")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_query_embedding_failure_returns_502_envelope_without_keyword_fallback() -> None:
    repository = _repository()
    provider = FakeEmbeddingProvider(errors=[EmbeddingTransientError("provider down")])
    service = _service(repository, provider=provider)

    with _client(service) as client:
        response = client.get("/api/v1/search", params={"q": "attention", "mode": "hybrid"})
        keyword_response = client.get(
            "/api/v1/search", params={"q": "attention", "mode": "keyword"}
        )

    assert response.status_code == 502
    assert response.json() == {
        "error": {
            "code": "embedding_error",
            "message": "Query embedding failed for space 'text': provider down",
            "details": {"space": "text", "reason": "provider down"},
        }
    }
    assert keyword_response.status_code == 200
    assert keyword_response.json()["hits"]
    assert {call.kind for call in repository.calls} == {"fulltext"}


def test_search_uses_injected_config_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    settings = Settings(
        _env_file=None,
        retrieval_top_k=7,
        retrieval_rrf_k=10,
        retrieval_overfetch_factor=2,
    )

    assert settings.retrieval_top_k == 7
    assert settings.retrieval_rrf_k == 10
    assert settings.retrieval_overfetch_factor == 2
    defaults = Settings(_env_file=None)
    assert defaults.retrieval_top_k == 10
    assert defaults.retrieval_rrf_k == 60
    assert defaults.retrieval_overfetch_factor == 4
