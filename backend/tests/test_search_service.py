from collections.abc import Mapping
from typing import Any

import pytest

from app.search.models import MAX_SEARCH_DEPTH, SearchFilters, SearchRequest
from app.search.provider import (
    EmbeddingProviders,
    EmbeddingTransientError,
    TextInput,
)
from app.search.registry import parse_embedding_spaces
from app.search.retrieval import QueryEmbeddingError, SearchService
from app.search.service import EmbeddingService
from tests.embedding_fakes import (
    FakeEmbeddingProvider,
    FakeVectorStore,
    deterministic_vector,
)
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
IMAGE: dict[str, Any] = {
    "provider": "fake",
    "model": "mm-model",
    "version": "2",
    "dims": 4,
    "modalities": ["text", "image"],
}


def _registry(spaces: Mapping[str, Any] | None = None):
    return parse_embedding_spaces({"text": TEXT, "image": IMAGE} if spaces is None else spaces)


def _embedding_service(
    registry,
    provider: FakeEmbeddingProvider,
) -> EmbeddingService:
    return EmbeddingService(
        registry=registry,
        providers=EmbeddingProviders({provider.name: provider}),
        store=FakeVectorStore(),
    )


def _service(
    repository: FakeSearchRepository,
    *,
    registry=None,
    provider: FakeEmbeddingProvider | None = None,
    rrf_k: int = 60,
    overfetch_factor: int = 4,
    default_top_k: int = 10,
) -> tuple[SearchService, FakeEmbeddingProvider]:
    resolved_registry = _registry() if registry is None else registry
    resolved_provider = provider or FakeEmbeddingProvider()
    return (
        SearchService(
            repository=repository,
            embedding_service=_embedding_service(resolved_registry, resolved_provider),
            rrf_k=rrf_k,
            overfetch_factor=overfetch_factor,
            default_top_k=default_top_k,
        ),
        resolved_provider,
    )


def _populated_repository() -> FakeSearchRepository:
    return FakeSearchRepository(
        fulltext_results={
            "Paper": (paper_candidate("p1"),),
            "Chunk": (chunk_candidate("p1", "c1", text="chunk text"),),
            "Note": (note_candidate("n1"),),
            "Figure": (figure_candidate("f1"),),
        },
        vector_results={
            ("Paper", "text"): (paper_candidate("p1"),),
            ("Chunk", "text"): (chunk_candidate("p1", "c1", text="vector chunk"),),
            ("Note", "text"): (note_candidate("n1"),),
            ("Figure", "text"): (figure_candidate("f1"),),
            ("Figure", "image"): (figure_candidate("f2"),),
        },
    )


def test_hybrid_embeds_query_once_per_applicable_space_and_fuses_sources() -> None:
    repository = _populated_repository()
    service, provider = _service(repository)

    result = service.search(
        SearchRequest(query="find attention", mode="hybrid", top_k=10, debug=True)
    )

    assert len(provider.calls) == 2
    assert [(call.space, call.task) for call in provider.calls] == [
        ("text", "query"),
        ("image", "query"),
    ]
    for call in provider.calls:
        item = call.inputs[0]
        assert isinstance(item, TextInput)
        assert item.text == "find attention"
    assert len(repository.calls) == 11
    fulltext_labels = {call.label for call in repository.calls if call.kind == "fulltext"}
    assert fulltext_labels == {"Paper", "Chunk", "WebChunk", "Note", "Figure"}
    vector_calls = [call for call in repository.calls if call.kind == "vector"]
    assert {(call.label, call.space) for call in vector_calls} == {
        ("Paper", "text"),
        ("Chunk", "text"),
        ("WebChunk", "text"),
        ("Note", "text"),
        ("Figure", "text"),
        ("Figure", "image"),
    }
    expected_vectors = {
        "text": deterministic_vector(_registry().require("text"), TextInput("find attention")),
        "image": deterministic_vector(_registry().require("image"), TextInput("find attention")),
    }
    for call in vector_calls:
        assert call.space is not None
        assert call.vector == expected_vectors[call.space]

    assert [(hit.type, hit.id) for hit in result.hits] == [
        ("paper", "p1"),
        ("note", "n1"),
        ("figure", "f1"),
        ("figure", "f2"),
    ]
    paper_hit = next(hit for hit in result.hits if hit.type == "paper")
    assert paper_hit.snippet in {"chunk text", "vector chunk"}
    assert {entry.source for entry in paper_hit.debug} == {
        "keyword:paper",
        "keyword:chunk",
        "semantic:paper:text",
        "semantic:chunk:text",
    }


def test_keyword_mode_skips_embedding_and_only_runs_fulltext() -> None:
    repository = _populated_repository()
    provider = FakeEmbeddingProvider(errors=[EmbeddingTransientError("must not be called")])
    service, _ = _service(repository, provider=provider)

    result = service.search(SearchRequest(query="attention", mode="keyword"))

    assert provider.calls == []
    assert repository.calls
    assert {call.kind for call in repository.calls} == {"fulltext"}
    assert result.mode == "keyword"
    assert {hit.type for hit in result.hits} == {"paper", "note", "figure"}
    lucene_queries = {call.query for call in repository.calls}
    assert lucene_queries == {"attention"}


def test_semantic_mode_uses_only_vector_sources() -> None:
    repository = _populated_repository()
    service, provider = _service(repository)

    result = service.search(SearchRequest(query="attention", mode="semantic", types=("paper",)))

    assert len(provider.calls) == 1
    assert provider.calls[0].space == "text"
    assert repository.calls
    assert {call.kind for call in repository.calls} == {"vector"}
    assert {(call.label, call.space) for call in repository.calls} == {
        ("Paper", "text"),
        ("Chunk", "text"),
    }
    assert {hit.type for hit in result.hits} == {"paper"}


def test_type_selection_limits_sources_and_embedding_spaces() -> None:
    repository = _populated_repository()
    service, provider = _service(repository)

    result = service.search(SearchRequest(query="attention", mode="semantic", types=("note",)))

    assert len(provider.calls) == 1
    assert provider.calls[0].space == "text"
    assert [(call.label, call.space) for call in repository.calls] == [("Note", "text")]
    assert {hit.type for hit in result.hits} == {"note"}

    note_repository = _populated_repository()
    note_service, note_provider = _service(note_repository)
    note_service.search(SearchRequest(query="attention", mode="hybrid", types=("note",)))
    assert len(note_provider.calls) == 1
    assert {call.label for call in note_repository.calls} == {"Note"}


def test_figure_search_degrades_to_text_space_when_no_image_space_configured() -> None:
    repository = _populated_repository()
    service, provider = _service(
        repository,
        registry=_registry({"text": TEXT}),
    )

    result = service.search(SearchRequest(query="attention", mode="hybrid", types=("figure",)))

    assert len(provider.calls) == 1
    assert provider.calls[0].space == "text"
    assert {(call.kind, call.label, call.space) for call in repository.calls} == {
        ("fulltext", "Figure", None),
        ("vector", "Figure", "text"),
    }
    assert {hit.type for hit in result.hits} == {"figure"}


def test_overfetch_only_when_filters_are_active() -> None:
    repository = _populated_repository()
    service, _ = _service(repository)

    service.search(SearchRequest(query="attention", top_k=3))
    assert all(call.limit == 3 and call.fetch_limit == 3 for call in repository.calls)

    repository.calls.clear()
    filters = SearchFilters(
        category="cat-1",
        year_from=2020,
        year_to=2024,
        author="Alice",
        paper_id="p1",
        section_kind="methods",
    )
    service.search(SearchRequest(query="attention", mode="keyword", top_k=3, filters=filters))

    assert repository.calls
    assert all(call.limit == 3 and call.fetch_limit == 12 for call in repository.calls)
    assert all(call.filters == filters for call in repository.calls)

    repository.calls.clear()
    service.search(
        SearchRequest(
            query="attention",
            mode="keyword",
            top_k=3,
            offset=2,
            filters=filters,
        )
    )
    assert repository.calls
    assert all(call.limit == 5 and call.fetch_limit == 20 for call in repository.calls)
    assert all(call.filters == filters for call in repository.calls)


def test_pagination_uses_full_prefix_depth_and_preserves_source_ranks() -> None:
    class LimitAwareSearchRepository(FakeSearchRepository):
        def search_fulltext(self, **kwargs: Any) -> tuple[Any, ...]:
            candidates = super().search_fulltext(**kwargs)
            return candidates[: kwargs["limit"]]

    notes = tuple(note_candidate(f"n{index}") for index in range(10))
    repository = LimitAwareSearchRepository(fulltext_results={"Note": notes})
    service, _ = _service(repository)

    result = service.search(
        SearchRequest(
            query="attention",
            mode="keyword",
            types=("note",),
            top_k=2,
            offset=6,
            debug=True,
        )
    )

    assert [(call.label, call.limit, call.fetch_limit) for call in repository.calls] == [
        ("Note", 8, 8)
    ]
    assert result.offset == 6
    assert result.top_k == 2
    assert result.total == 8
    assert [hit.id for hit in result.hits] == ["n6", "n7"]
    assert [entry.rank for hit in result.hits for entry in hit.debug] == [7, 8]

    # The same retrieval depth gives a deterministic slice of the ranking.
    full = service.search(
        SearchRequest(
            query="attention",
            mode="keyword",
            types=("note",),
            top_k=8,
            offset=0,
            debug=True,
        )
    )
    assert full.offset == 0
    assert full.total == 8
    assert full.hits[6:8] == result.hits


def test_pagination_returns_empty_page_when_offset_is_past_total() -> None:
    repository = FakeSearchRepository(
        fulltext_results={"Note": (note_candidate("n1"), note_candidate("n2"))}
    )
    service, _ = _service(repository)

    result = service.search(
        SearchRequest(
            query="attention",
            mode="keyword",
            types=("note",),
            top_k=5,
            offset=10,
        )
    )

    assert result.offset == 10
    assert result.total == 2
    assert result.hits == ()
    assert all(call.limit == 15 and call.fetch_limit == 15 for call in repository.calls)


def test_pagination_depth_boundary_is_allowed_and_exceeding_it_is_rejected() -> None:
    repository = _populated_repository()
    service, _ = _service(repository)

    boundary = service.search(
        SearchRequest(
            query="attention",
            mode="keyword",
            types=("note",),
            top_k=10,
            offset=MAX_SEARCH_DEPTH - 10,
        )
    )
    assert boundary.offset == MAX_SEARCH_DEPTH - 10
    assert all(
        call.limit == MAX_SEARCH_DEPTH and call.fetch_limit == MAX_SEARCH_DEPTH
        for call in repository.calls
    )

    with pytest.raises(ValueError, match="at most"):
        service.search(
            SearchRequest(query="q", mode="keyword", top_k=10, offset=MAX_SEARCH_DEPTH - 9)
        )
    with pytest.raises(ValueError, match="offset"):
        service.search(SearchRequest(query="q", mode="keyword", offset=-1))
    bad_offset: Any = True
    with pytest.raises(ValueError, match="offset"):
        service.search(SearchRequest(query="q", mode="keyword", offset=bad_offset))


def test_query_embedding_failure_raises_without_keyword_fallback() -> None:
    repository = _populated_repository()
    provider = FakeEmbeddingProvider(errors=[EmbeddingTransientError("embedding down")])
    service, _ = _service(repository, provider=provider)

    with pytest.raises(QueryEmbeddingError) as exc_info:
        service.search(SearchRequest(query="attention", mode="hybrid"))

    assert exc_info.value.space == "text"
    assert "embedding down" in exc_info.value.reason
    assert exc_info.value.details["space"] == "text"
    assert repository.calls == []

    # Keyword mode does not embed, so the same failing provider is irrelevant.
    keyword_result = service.search(SearchRequest(query="attention", mode="keyword"))
    assert keyword_result.hits
    assert {call.kind for call in repository.calls} == {"fulltext"}


def test_failed_second_space_embedding_does_not_run_queries() -> None:
    repository = _populated_repository()

    class FailingImageProvider(FakeEmbeddingProvider):
        def embed_batch(self, space, inputs, *, task="document"):
            if space.name == "image":
                raise EmbeddingTransientError("image space failed")
            return super().embed_batch(space, inputs, task=task)

    provider = FailingImageProvider()
    service, _ = _service(repository, provider=provider)

    with pytest.raises(QueryEmbeddingError) as exc_info:
        service.search(SearchRequest(query="attention", mode="hybrid"))

    assert exc_info.value.space == "image"
    assert repository.calls == []


def test_top_k_truncates_after_grouping_and_total_counts_all_results() -> None:
    papers = [paper_candidate(f"p{index}") for index in range(5)]
    repository = FakeSearchRepository(fulltext_results={"Paper": tuple(papers)})
    service, _ = _service(repository, default_top_k=3)

    result = service.search(SearchRequest(query="attention", mode="keyword"))

    assert result.top_k == 3
    assert len(result.hits) == 3
    assert result.total == 5

    explicit = service.search(SearchRequest(query="attention", mode="keyword", top_k=2))
    assert explicit.top_k == 2
    assert len(explicit.hits) == 2
    assert explicit.total == 5


def test_service_validates_request_values() -> None:
    service, _ = _service(FakeSearchRepository())
    with pytest.raises(ValueError, match="must not be blank"):
        service.search(SearchRequest(query="  "))
    with pytest.raises(ValueError, match="Unknown search type"):
        bad_types: Any = ("bad",)
        service.search(SearchRequest(query="q", types=bad_types))
    with pytest.raises(ValueError, match="year_from"):
        service.search(
            SearchRequest(
                query="q",
                filters=SearchFilters(year_from=2025, year_to=2020),
            )
        )
    with pytest.raises(ValueError, match="top_k"):
        service.search(SearchRequest(query="q", top_k=101))
    with pytest.raises(ValueError, match="rrf_k"):
        SearchService(
            repository=FakeSearchRepository(),
            embedding_service=_embedding_service(_registry(), FakeEmbeddingProvider()),
            rrf_k=0,
        )


def test_empty_registry_in_semantic_mode_returns_no_hits_without_embedding() -> None:
    repository = _populated_repository()
    provider = FakeEmbeddingProvider()
    service, _ = _service(repository, registry=_registry({}), provider=provider)

    semantic = service.search(SearchRequest(query="attention", mode="semantic"))
    hybrid = service.search(SearchRequest(query="attention", mode="hybrid"))

    assert semantic.hits == ()
    assert provider.calls == []
    assert hybrid.hits
    assert {call.kind for call in repository.calls} == {"fulltext"}


def test_lucene_query_is_escaped_before_repository_call() -> None:
    repository = _populated_repository()
    service, _ = _service(repository, registry=_registry({}))

    service.search(SearchRequest(query='attention OR title:foo* "bar"', mode="keyword"))

    queries = {call.query for call in repository.calls}
    assert len(queries) == 1
    escaped = next(iter(queries))
    assert escaped is not None
    assert " OR " not in escaped
    assert "title\\:foo\\*" in escaped
    assert '\\"bar\\"' in escaped


def test_sequence_types_are_deduplicated() -> None:
    repository = _populated_repository()
    service, _ = _service(repository, registry=_registry({}))
    request = SearchRequest(query="attention", mode="keyword", types=("note", "note"))

    result = service.search(request)

    assert result.hits
    assert {hit.type for hit in result.hits} == {"note"}
