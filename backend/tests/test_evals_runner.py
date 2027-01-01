import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.search.models import (
    PaperContext,
    SearchHit,
    SearchRequest,
    SearchResult,
    SearchType,
    SectionContext,
)
from app.search.provider import EmbeddingProviders
from app.search.registry import parse_embedding_spaces, spaces_to_config
from app.search.retrieval import SearchService
from app.search.service import EmbeddingService
from evals.corpus import (
    Corpus,
    CorpusIds,
    ExpectedSpec,
    QueryFiltersSpec,
    QuerySet,
    QuerySpec,
    load_corpus,
)
from evals.runner import (
    DEFAULT_CORPUS_PATH,
    evaluate_queries,
    format_comparison,
    resolve_queries,
    run_evaluation,
    summarize_evaluations,
)
from tests.embedding_fakes import FakeEmbeddingProvider, FakeVectorStore
from tests.search_fakes import FakeSearchRepository, paper_candidate

TEXT_SPACE: dict[str, Any] = {
    "provider": "fake",
    "model": "text-model",
    "version": "2",
    "dims": 16,
    "modalities": ["text"],
}


def _settings_and_registry() -> tuple[Settings, Any]:
    registry = parse_embedding_spaces({"text": TEXT_SPACE})
    settings = Settings(
        _env_file=None,
        neo4j_password="super-secret-neo4j-password",  # pragma: allowlist secret
        blob_backend="filesystem",
        embedding_spaces=spaces_to_config(registry),
        embedding_api_url="https://embeddings.example.invalid/v1",
        embedding_api_key="super-secret-embedding-key",  # pragma: allowlist secret
        chunk_target_tokens=400,
        chunk_overlap_tokens=50,
        retrieval_top_k=7,
        retrieval_rrf_k=33,
        retrieval_overfetch_factor=2,
    )
    return settings, registry


def _synthetic_ids(corpus: Corpus) -> CorpusIds:
    return CorpusIds(
        papers={paper.key: f"paper-{paper.key}" for paper in corpus.papers},
        sections={
            (paper.key, section.key): f"section-{paper.key}-{section.key}"
            for paper in corpus.papers
            for section in paper.sections
        },
        figures={
            figure.key: (f"paper-{paper.key}", f"figure-{figure.key}")
            for paper in corpus.papers
            for figure in paper.figures
        },
        notes={note.key: f"note-{note.key}" for note in corpus.notes},
        categories={category.key: f"category-{category.key}" for category in corpus.categories},
    )


def _tiny_query_set(corpus: Corpus) -> QuerySet:
    by_paper = corpus.paper_map()
    attention = by_paper["attention-is-all-you-need"]
    assert attention.categories
    return QuerySet(
        version="1",
        source_path=Path("queries.json"),
        queries=(
            QuerySpec(
                id="q-passage",
                query="scaled dot-product attention",
                result_type="paper",
                category="passage",
                requires_visual=False,
                filters=QueryFiltersSpec(category=attention.categories[0]),
                expected=(
                    ExpectedSpec(
                        paper="attention-is-all-you-need",
                        section="scaled-dot-product-attention",
                    ),
                ),
            ),
            QuerySpec(
                id="q-year",
                query="dense retriever",
                result_type="paper",
                category="filter",
                requires_visual=False,
                filters=QueryFiltersSpec(year_from=2020, year_to=2020),
                expected=(ExpectedSpec(paper="dense-passage-retrieval"),),
            ),
            QuerySpec(
                id="q-note",
                query="multi-head subspaces",
                result_type="note",
                category="note",
                requires_visual=False,
                filters=QueryFiltersSpec(),
                expected=(ExpectedSpec(note="note-attention-multihead"),),
            ),
            QuerySpec(
                id="q-figure-caption",
                query="transformer architecture diagram",
                result_type="figure",
                category="figure_caption",
                requires_visual=False,
                filters=QueryFiltersSpec(),
                expected=(ExpectedSpec(figure="transformer-architecture"),),
            ),
            QuerySpec(
                id="q-figure-visual",
                query="two column blocks with arrows",
                result_type="figure",
                category="figure_visual",
                requires_visual=True,
                filters=QueryFiltersSpec(),
                expected=(ExpectedSpec(figure="transformer-architecture"),),
            ),
        ),
    )


def _hit(
    *,
    result_type: SearchType,
    target_id: str,
    section_id: str | None = None,
    score: float = 0.5,
    snippet: str = "snippet",
) -> SearchHit:
    if result_type == "paper":
        return SearchHit(
            type="paper",
            id=target_id,
            score=score,
            snippet=snippet,
            paper=PaperContext(id=target_id, title="Paper"),
            section=(
                SectionContext(id=section_id, title="Section", kind="methods")
                if section_id is not None
                else None
            ),
        )
    if result_type == "note":
        return SearchHit(type="note", id=target_id, score=score, snippet=snippet)
    return SearchHit(type="figure", id=target_id, score=score, snippet=snippet)


@dataclass
class ScriptedSearchService:
    responses: Mapping[tuple[str, str], tuple[SearchHit, ...]]
    calls: list[SearchRequest]

    def search(self, request: SearchRequest) -> SearchResult:
        self.calls.append(request)
        hits = self.responses.get((request.query, request.mode), ())
        return SearchResult(
            query=request.query,
            mode=request.mode,
            top_k=request.top_k or 10,
            total=len(hits),
            hits=hits,
        )


def _scripted_service(corpus: Corpus, ids: CorpusIds) -> ScriptedSearchService:
    attention_section = ids.sections[("attention-is-all-you-need", "scaled-dot-product-attention")]
    attention_figure = ids.figures["transformer-architecture"][1]
    responses: dict[tuple[str, str], tuple[SearchHit, ...]] = {}
    for mode in ("hybrid", "keyword", "semantic"):
        responses[("scaled dot-product attention", mode)] = (
            _hit(
                result_type="paper",
                target_id=ids.papers["attention-is-all-you-need"],
                section_id=attention_section,
                score=0.01,
            ),
        )
        responses[("multi-head subspaces", mode)] = (
            _hit(
                result_type="note",
                target_id=ids.notes["note-attention-multihead"],
            ),
        )
        responses[("transformer architecture diagram", mode)] = (
            _hit(result_type="figure", target_id=attention_figure),
        )
    responses[("dense retriever", "hybrid")] = (
        _hit(result_type="paper", target_id=ids.papers["dense-passage-retrieval"]),
    )
    responses[("dense retriever", "keyword")] = responses[("dense retriever", "hybrid")]
    responses[("two column blocks with arrows", "hybrid")] = (
        _hit(result_type="figure", target_id=attention_figure),
    )
    responses[("two column blocks with arrows", "semantic")] = (
        _hit(result_type="figure", target_id=attention_figure),
    )
    # Keyword mode cannot match the visual-only figure query.
    return ScriptedSearchService(responses=responses, calls=[])


def test_run_evaluation_reports_metrics_per_mode_and_result_type() -> None:
    corpus = load_corpus(DEFAULT_CORPUS_PATH)
    ids = _synthetic_ids(corpus)
    query_set = _tiny_query_set(corpus)
    service = _scripted_service(corpus, ids)
    settings, registry = _settings_and_registry()
    assert service.calls == []

    result = run_evaluation(
        corpus=corpus,
        query_set=query_set,
        ids=ids,
        search_service=service,
        settings=settings,
        registry=registry,
        modes=("hybrid", "keyword", "semantic"),
        top_k=10,
        k=10,
        git_revision="abc1234",
        git_dirty=False,
        timestamp="2026-12-31T00:00:00Z",
    )

    assert result["schema_version"] == 1
    config = result["config"]
    assert config["timestamp"] == "2026-12-31T00:00:00Z"
    assert config["git_revision"] == "abc1234"
    assert config["git_dirty"] is False
    assert config["spaces"] == [
        {
            "name": "text",
            "provider": "fake",
            "model": "text-model",
            "version": "2",
            "dims": 16,
            "modalities": ["text"],
            "embedding_meta": "fake/text-model@2",
        }
    ]
    assert config["chunking"] == {"target_tokens": 400, "overlap_tokens": 50}
    assert config["retrieval"] == {
        "rrf_k": 33,
        "overfetch_factor": 2,
        "default_top_k": 7,
    }
    assert config["evaluation"] == {
        "top_k": 10,
        "recall_k": 10,
        "ndcg_k": 10,
        "modes": ["hybrid", "keyword", "semantic"],
    }
    assert config["corpus"]["name"] == corpus.name
    assert config["corpus"]["queries"] == 5

    summary = result["summary"]
    assert set(summary) == {"hybrid", "keyword", "semantic"}
    for mode in summary:
        assert set(summary[mode]["by_result_type"]) == {"paper", "web_page", "note", "figure"}

    assert summary["hybrid"]["overall"] == {
        "queries": 5,
        "recall_at_k": 1.0,
        "mrr": 1.0,
        "ndcg_at_10": 1.0,
    }
    assert summary["keyword"]["by_result_type"]["figure"]["recall_at_k"] == 0.5
    assert summary["semantic"]["by_result_type"]["paper"]["recall_at_k"] == 0.5
    assert summary["semantic"]["by_result_type"]["note"]["recall_at_k"] == 1.0

    evaluations = result["evaluations"]
    assert len(evaluations) == 15
    visual_keyword = next(
        item
        for item in evaluations
        if item["query_id"] == "q-figure-visual" and item["mode"] == "keyword"
    )
    assert visual_keyword["requires_visual"] is True
    assert visual_keyword["metrics"] == {
        "recall_at_k": 0.0,
        "mrr": 0.0,
        "ndcg_at_10": 0.0,
    }
    assert visual_keyword["ranked"] == []

    passage_hybrid = next(
        item for item in evaluations if item["query_id"] == "q-passage" and item["mode"] == "hybrid"
    )
    assert passage_hybrid["ranked"] == [
        {
            "type": "paper",
            "score": 0.01,
            "ref": "attention-is-all-you-need",
            "section": "scaled-dot-product-attention",
        }
    ]

    # Requests target the query's result type and resolve corpus-key filters.
    for request in service.calls:
        assert request.top_k == 10
        assert request.debug is False
        assert len(request.types) == 1
    passage_request = next(
        call for call in service.calls if call.query == "scaled dot-product attention"
    )
    assert passage_request.types == ("paper",)
    assert passage_request.filters.category == "category-transformers"
    year_request = next(call for call in service.calls if call.query == "dense retriever")
    assert year_request.filters.year_from == 2020
    assert year_request.filters.year_to == 2020

    serialized = json.dumps(result)
    assert "super-secret-neo4j-password" not in serialized
    assert "super-secret-embedding-key" not in serialized
    assert "embeddings.example.invalid" not in serialized


def test_evaluate_queries_handles_duplicate_modes_and_validates_options() -> None:
    corpus = load_corpus(DEFAULT_CORPUS_PATH)
    ids = _synthetic_ids(corpus)
    query_set = _tiny_query_set(corpus)
    resolved = resolve_queries(query_set, corpus, ids)
    service = _scripted_service(corpus, ids)

    evaluations = evaluate_queries(
        resolved,
        search_service=service,
        ids=ids,
        modes=("hybrid", "hybrid"),  # type: ignore[arg-type]
        top_k=10,
        k=10,
    )
    assert len(evaluations) == 5
    summary = summarize_evaluations(evaluations)
    assert set(summary) == {"hybrid"}

    with pytest.raises(ValueError, match="Unknown search mode"):
        evaluate_queries(
            resolved,
            search_service=service,
            ids=ids,
            modes=("bad",),
        )
    with pytest.raises(ValueError, match="top_k must be at least"):
        evaluate_queries(
            resolved,
            search_service=service,
            ids=ids,
            modes=("keyword",),
            top_k=5,
        )


def test_format_comparison_reports_metric_deltas() -> None:
    corpus = load_corpus(DEFAULT_CORPUS_PATH)
    ids = _synthetic_ids(corpus)
    query_set = _tiny_query_set(corpus)
    settings, registry = _settings_and_registry()
    current = run_evaluation(
        corpus=corpus,
        query_set=query_set,
        ids=ids,
        search_service=_scripted_service(corpus, ids),
        settings=settings,
        registry=registry,
        modes=("hybrid",),
        top_k=10,
        k=10,
        git_revision="current",
        git_dirty=False,
        timestamp="2026-12-31T00:00:00Z",
    )
    previous = json.loads(json.dumps(current))
    previous["summary"]["hybrid"]["overall"]["mrr"] = 0.25
    previous["summary"]["hybrid"]["by_result_type"]["figure"]["recall_at_k"] = 0.5

    lines = format_comparison(current["summary"], previous["summary"])
    assert any(line.startswith("hybrid/overall:") and "mrr=+0.7500" in line for line in lines)
    assert any(
        line.startswith("hybrid/figure:") and "recall_at_k=+0.5000" in line for line in lines
    )


def test_runner_uses_real_search_service_contract_offline() -> None:
    corpus = load_corpus(DEFAULT_CORPUS_PATH)
    ids = _synthetic_ids(corpus)
    paper_id = ids.papers["attention-is-all-you-need"]
    query_set = QuerySet(
        version="1",
        source_path=Path("queries.json"),
        queries=(
            QuerySpec(
                id="q-keyword",
                query="attention",
                result_type="paper",
                category="paper",
                requires_visual=False,
                filters=QueryFiltersSpec(),
                expected=(ExpectedSpec(paper="attention-is-all-you-need"),),
            ),
        ),
    )
    settings, registry = _settings_and_registry()
    repository = FakeSearchRepository(fulltext_results={"Paper": (paper_candidate(paper_id),)})
    assert repository.calls == []
    embedding_service = EmbeddingService(
        registry=registry,
        providers=EmbeddingProviders({"fake": FakeEmbeddingProvider()}),
        store=FakeVectorStore(),
    )
    search_service = SearchService(
        repository=repository,
        embedding_service=embedding_service,
        rrf_k=33,
    )

    result = run_evaluation(
        corpus=corpus,
        query_set=query_set,
        ids=ids,
        search_service=search_service,
        settings=settings,
        registry=registry,
        modes=("keyword",),
        top_k=10,
        k=10,
        git_revision="rev",
        git_dirty=False,
        timestamp="2026-12-31T00:00:00Z",
    )

    assert result["summary"]["keyword"]["by_result_type"]["paper"]["recall_at_k"] == 1.0
    evaluation = result["evaluations"][0]
    assert evaluation["mode"] == "keyword"
    assert evaluation["ranked"][0]["ref"] == "attention-is-all-you-need"
    assert {call.label for call in repository.calls} == {"Paper", "Chunk"}
    assert all(call.kind == "fulltext" for call in repository.calls)
