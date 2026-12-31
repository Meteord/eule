import json
from pathlib import Path
from typing import Any

import pytest

from evals.corpus import (
    CorpusIds,
    CorpusValidationError,
    load_corpus,
    load_queries,
    resolve_queries,
)
from evals.runner import DEFAULT_CORPUS_PATH, DEFAULT_QUERIES_PATH


def _synthetic_ids() -> CorpusIds:
    corpus = load_corpus(DEFAULT_CORPUS_PATH)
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


def _minimal_corpus_payload() -> dict[str, Any]:
    return {
        "version": "1",
        "name": "unit-corpus",
        "categories": [
            {"key": "root", "name": "Root", "parent": None},
            {"key": "child", "name": "Child", "parent": "root"},
        ],
        "papers": [
            {
                "key": "p1",
                "title": "Paper One",
                "abstract": "Abstract one",
                "year": 2020,
                "venue": "Venue",
                "arxiv_id": "1234.56789",
                "categories": ["child"],
                "authors": ["Ada Lovelace"],
                "sections": [
                    {
                        "key": "intro",
                        "kind": "introduction",
                        "title": "Introduction",
                        "text": "A short paper introduction with enough words to chunk.",
                    }
                ],
                "figures": [
                    {
                        "key": "f1",
                        "label": "Figure 1",
                        "caption": "A caption",
                        "ocr_text": "",
                        "page": 1,
                        "image": "figures/f1.png",
                    }
                ],
            }
        ],
        "notes": [
            {
                "key": "n1",
                "kind": "note",
                "title": "A note",
                "body": "A note body",
                "paper": "p1",
                "parent": {"type": "section", "key": "intro"},
                "categories": ["root"],
            }
        ],
    }


def _write_corpus(tmp_path: Path, payload: dict[str, Any]) -> Path:
    figures = tmp_path / "figures"
    figures.mkdir(parents=True, exist_ok=True)
    (figures / "f1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _write_queries(tmp_path: Path, queries: list[dict[str, Any]]) -> Path:
    path = tmp_path / "queries.json"
    path.write_text(json.dumps({"version": "1", "queries": queries}), encoding="utf-8")
    return path


def test_committed_corpus_and_queries_validate_and_cover_required_ground() -> None:
    corpus = load_corpus(DEFAULT_CORPUS_PATH)
    query_set = load_queries(DEFAULT_QUERIES_PATH, corpus=corpus)

    assert corpus.version == "1"
    assert corpus.name == "eule-retrieval-corpus-v1"
    assert len(corpus.papers) == 4
    assert len(corpus.categories) == 4
    assert len(corpus.notes) == 7
    assert {paper.key for paper in corpus.papers} == {
        "attention-is-all-you-need",
        "bert-pretraining",
        "dense-passage-retrieval",
        "colbert",
    }
    assert len(corpus.figure_map()) == 4
    assert all(
        path.is_file() for path in [figure.image_path for _, figure in corpus.figure_map().values()]
    )

    queries = query_set.queries
    assert len(queries) >= 20
    assert {query.result_type for query in queries} == {"paper", "note", "figure"}
    assert {query.category for query in queries} >= {
        "passage",
        "paper",
        "note",
        "figure_caption",
        "figure_visual",
        "filter",
        "multi_hop",
        "relational",
    }
    multi_hop_queries = [query for query in queries if query.category == "multi_hop"]
    relational_queries = [query for query in queries if query.category == "relational"]
    assert len(multi_hop_queries) >= 3
    assert len(relational_queries) >= 2
    assert all(query.expected for query in multi_hop_queries + relational_queries)
    assert any(len(query.expected) >= 2 for query in relational_queries)
    figure_queries = [query for query in queries if query.result_type == "figure"]
    assert any(query.requires_visual for query in figure_queries)
    assert any(not query.requires_visual for query in figure_queries)
    visual_ids = {query.id for query in queries if query.requires_visual}
    assert visual_ids
    assert all(query.result_type == "figure" for query in queries if query.id in visual_ids)
    assert any(
        query.expected[0].section is not None for query in queries if query.result_type == "paper"
    )
    assert any(expected.relevance > 1 for query in queries for expected in query.expected)
    filter_fields = {
        key
        for query in queries
        for key in (
            query.filters.category,
            query.filters.year_from,
            query.filters.year_to,
            query.filters.author,
            query.filters.paper,
            query.filters.section_kind,
        )
        if key is not None
    }
    assert len(filter_fields) >= 5


def test_resolve_queries_maps_stable_keys_to_graph_ids_and_search_filters() -> None:
    corpus = load_corpus(DEFAULT_CORPUS_PATH)
    query_set = load_queries(DEFAULT_QUERIES_PATH, corpus=corpus)
    ids = _synthetic_ids()

    resolved = resolve_queries(query_set, corpus, ids)
    assert len(resolved) == len(query_set.queries)
    by_id = {item.spec.id: item for item in resolved}

    passage = by_id["passage-transformer-scaling"]
    assert passage.targets[0].identity.id == "paper-attention-is-all-you-need"
    assert passage.targets[0].identity.section_id == (
        "section-attention-is-all-you-need-scaled-dot-product-attention"
    )
    assert passage.filters.category is None

    graded = by_id["paper-dense-retrieval"]
    assert [(target.identity.id, target.relevance) for target in graded.targets] == [
        ("paper-dense-passage-retrieval", 3),
        ("paper-colbert", 2),
    ]

    note_query = by_id["note-colbert-late-interaction"]
    assert note_query.targets[0].identity.result_type == "note"
    assert note_query.targets[0].identity.id == "note-note-colbert-late-interaction"

    figure_query = by_id["filter-figure-paper"]
    assert figure_query.filters.paper_id == "paper-attention-is-all-you-need"
    assert figure_query.targets[0].identity.id == "figure-transformer-architecture"

    category_query = by_id["filter-category-transformers"]
    assert category_query.filters.category == "category-transformers"

    note_category_query = by_id["filter-note-category-retrieval"]
    assert note_category_query.filters.category == "category-retrieval"

    year_query = by_id["filter-year-2020"]
    assert year_query.filters.year_from == 2020
    assert year_query.filters.year_to == 2020

    author_query = by_id["filter-author-devlin"]
    assert author_query.filters.author == "Devlin"

    section_query = by_id["filter-section-results"]
    assert section_query.filters.section_kind == "results"
    assert section_query.targets[0].identity.section_id == "section-bert-pretraining-results"

    relational = by_id["relational-transformers-papers"]
    assert relational.spec.category == "relational"
    assert {target.identity.id for target in relational.targets} == {
        "paper-attention-is-all-you-need",
        "paper-bert-pretraining",
    }
    multi_hop = by_id["multi-hop-dpr-inbatch-claim"]
    assert multi_hop.spec.category == "multi_hop"
    assert multi_hop.targets[0].identity.id == "note-note-dpr-inbatch-negatives"


def test_load_corpus_rejects_missing_figure_file_and_invalid_references(tmp_path: Path) -> None:
    payload = _minimal_corpus_payload()
    corpus_path = _write_corpus(tmp_path, payload)
    loaded = load_corpus(corpus_path)
    assert loaded.papers[0].key == "p1"

    (tmp_path / "figures" / "f1.png").unlink()
    with pytest.raises(CorpusValidationError, match="does not exist"):
        load_corpus(corpus_path)

    payload = _minimal_corpus_payload()
    payload["papers"][0]["categories"] = ["missing-category"]
    with pytest.raises(CorpusValidationError, match="unknown"):
        load_corpus(_write_corpus(tmp_path, payload))

    payload = _minimal_corpus_payload()
    payload["categories"][1]["parent"] = "child"
    payload["categories"][0]["parent"] = "child"
    with pytest.raises(CorpusValidationError, match="cycle"):
        load_corpus(_write_corpus(tmp_path, payload))

    payload = _minimal_corpus_payload()
    payload["notes"][0]["parent"] = {"type": "section", "key": "missing-section"}
    with pytest.raises(CorpusValidationError, match="unknown section"):
        load_corpus(_write_corpus(tmp_path, payload))


def test_load_queries_rejects_dangling_expected_targets_and_bad_filters(
    tmp_path: Path,
) -> None:
    corpus = load_corpus(_write_corpus(tmp_path, _minimal_corpus_payload()))

    bad_expected = _write_queries(
        tmp_path,
        [
            {
                "id": "q1",
                "query": "paper one",
                "result_type": "paper",
                "category": "paper",
                "expected": [{"paper": "missing-paper"}],
            }
        ],
    )
    with pytest.raises(CorpusValidationError, match="unknown"):
        load_queries(bad_expected, corpus=corpus)

    bad_filter = _write_queries(
        tmp_path,
        [
            {
                "id": "q1",
                "query": "paper one",
                "result_type": "paper",
                "category": "filter",
                "filters": {"category": "missing-category"},
                "expected": [{"paper": "p1"}],
            }
        ],
    )
    with pytest.raises(CorpusValidationError, match="unknown"):
        load_queries(bad_filter, corpus=corpus)

    bad_relevance = _write_queries(
        tmp_path,
        [
            {
                "id": "q1",
                "query": "paper one",
                "result_type": "paper",
                "category": "paper",
                "expected": [{"paper": "p1", "relevance": 0}],
            }
        ],
    )
    with pytest.raises(CorpusValidationError, match="relevance"):
        load_queries(bad_relevance, corpus=corpus)

    bad_visual = _write_queries(
        tmp_path,
        [
            {
                "id": "q1",
                "query": "paper one",
                "result_type": "paper",
                "category": "paper",
                "requires_visual": True,
                "expected": [{"paper": "p1"}],
            }
        ],
    )
    with pytest.raises(CorpusValidationError, match="requires_visual"):
        load_queries(bad_visual, corpus=corpus)

    duplicate_ids = _write_queries(
        tmp_path,
        [
            {
                "id": "q1",
                "query": "paper one",
                "result_type": "paper",
                "category": "paper",
                "expected": [{"paper": "p1"}],
            },
            {
                "id": "q1",
                "query": "paper one again",
                "result_type": "paper",
                "category": "paper",
                "expected": [{"paper": "p1"}],
            },
        ],
    )
    with pytest.raises(CorpusValidationError, match="duplicate query id"):
        load_queries(duplicate_ids, corpus=corpus)


def test_resolve_queries_detects_unseeded_ids(tmp_path: Path) -> None:
    corpus = load_corpus(_write_corpus(tmp_path, _minimal_corpus_payload()))
    query_set = load_queries(
        _write_queries(
            tmp_path,
            [
                {
                    "id": "q1",
                    "query": "paper one",
                    "result_type": "paper",
                    "category": "paper",
                    "expected": [{"paper": "p1"}],
                }
            ],
        ),
        corpus=corpus,
    )
    with pytest.raises(CorpusValidationError, match="not seeded"):
        resolve_queries(
            query_set,
            corpus,
            CorpusIds(papers={}, sections={}, figures={}, notes={}, categories={}),
        )
