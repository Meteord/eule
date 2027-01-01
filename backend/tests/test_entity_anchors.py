from __future__ import annotations

import pytest

from app.search.anchors import (
    EntityAnchorService,
    normalize_entity_text,
    resolve_entity_mentions,
)
from tests.graph_fakes import FakeGraphRepository, make_graph_node


def _repository() -> FakeGraphRepository:
    repository = FakeGraphRepository()
    repository.set_candidates(
        papers=[
            {
                "id": "p1",
                "title": "Attention Is All You Need",
                "doi": "10.1234/ABC",
                "arxiv_id": "1706.03762",
                "openalex_id": "W1111111",
            },
            {
                "id": "p2",
                "title": "BERT: Pre-training of Deep Bidirectional Transformers",
                "doi": "10.1234/bert",
                "arxiv_id": "1810.04805v2",
                "openalex_id": "W2222222",
            },
            {
                "id": "p3",
                "title": "Attention Is All You Need!",
                "doi": None,
                "arxiv_id": None,
                "openalex_id": None,
            },
        ],
        authors=[
            make_graph_node("Author", "a1", label="Alice Smith"),
            make_graph_node("Author", "a2", label="Alice  Smith"),
            make_graph_node("Author", "a3", label="Bob Jones"),
        ],
        categories=[
            make_graph_node("Category", "c1", label="Transformers"),
            make_graph_node("Category", "c2", label="transformers"),
            make_graph_node("Category", "c3", label="Natural Language Processing"),
            make_graph_node("Category", "c4", label="Information Retrieval"),
        ],
    )
    return repository


def test_normalize_entity_text_ignores_case_punctuation_and_whitespace() -> None:
    assert normalize_entity_text("  BERT: Pre-training\tTransformers! ") == (
        "bert pre training transformers"
    )


def test_resolve_mentions_matches_identifiers_titles_authors_and_categories() -> None:
    service = EntityAnchorService(repository=_repository())

    anchors = service.resolve_mentions(
        [
            "https://doi.org/10.1234/ABC",
            "arxiv:1706.03762v7",
            "https://openalex.org/w2222222",
            "BERT Pre-training of Deep Bidirectional Transformers",
            "bob   jones",
            "natural language processing",
        ]
    )
    by_key = {(anchor.node.type, anchor.node.id): anchor for anchor in anchors}

    assert set(by_key) == {
        ("Paper", "p1"),
        ("Paper", "p2"),
        ("Author", "a3"),
        ("Category", "c3"),
    }
    assert by_key[("Paper", "p1")].matched_by in {"doi", "arxiv_id"}
    assert by_key[("Paper", "p2")].matched_by in {"arxiv_id", "openalex_id", "doi"}
    assert by_key[("Author", "a3")].matched_by == "author_name"
    assert by_key[("Category", "c3")].matched_by == "category_name"
    assert all(anchor.node.id in {"p1", "p2", "a3", "c3"} for anchor in anchors)
    assert all(anchor.weight == 1.0 for anchor in anchors)


@pytest.mark.parametrize(
    "mention",
    [
        "Attention Is All You Need",  # duplicate title (p1 and p3)
        "Alice Smith",  # duplicate author
        "Transformers",  # duplicate category
        "Missing Paper",
        "   ",
    ],
)
def test_resolve_mentions_drops_ambiguous_and_unknown_mentions(mention: str) -> None:
    service = EntityAnchorService(repository=_repository())
    assert service.resolve_mentions([mention]) == ()


def test_resolve_text_extracts_identifiers_and_known_entities_only() -> None:
    service = EntityAnchorService(repository=_repository())
    text = (
        "Compare arXiv:1706.03762v7 (https://doi.org/10.1234/bert) from Bob Jones "
        "in Natural Language Processing with Unknown Person and Missing Paper."
    )

    anchors = service.resolve_text(text)
    by_key = {(anchor.node.type, anchor.node.id): anchor for anchor in anchors}

    assert set(by_key) == {
        ("Paper", "p1"),
        ("Paper", "p2"),
        ("Author", "a3"),
        ("Category", "c3"),
    }
    assert by_key[("Paper", "p1")].matched_by == "arxiv_id"
    assert by_key[("Paper", "p2")].matched_by == "doi"
    assert by_key[("Author", "a3")].matched_by == "author_name"
    assert by_key[("Category", "c3")].matched_by == "category_name"
    assert resolve_entity_mentions(text, service=service) == anchors
    assert service.resolve_text("") == ()
    assert service.resolve_text("only unknown mentions") == ()


def test_resolve_text_deduplicates_same_node_and_builds_walk_seeds() -> None:
    service = EntityAnchorService(repository=_repository(), anchor_weight=0.7)
    anchors = service.resolve_text("10.1234/abc; arXiv:1706.03762; https://openalex.org/W1111111")

    assert len(anchors) == 1
    anchor = anchors[0]
    assert anchor.node.key == ("Paper", "p1")
    assert anchor.weight == 0.7
    seed = anchor.to_seed()
    assert seed.weight == 0.7
    assert seed.reason.startswith("entity:")
    assert seed.node_type == "Paper" and seed.node_id == "p1"
    assert anchor.to_seed(weight=0.4).weight == 0.4
