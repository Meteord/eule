from __future__ import annotations

import pytest

from app.search.related import RelatedPapersService
from app.search.walk import GraphWalkService, WalkConfig
from tests.graph_fakes import FakeGraphRepository, make_graph_node


def _repository() -> FakeGraphRepository:
    repository = FakeGraphRepository()
    p1 = repository.add_node(
        make_graph_node("Paper", "p1", label="Seed Paper", paper_year=2024, paper_venue="NeurIPS")
    )
    p2 = repository.add_node(
        make_graph_node("Paper", "p2", label="Citing Paper", paper_year=2023, paper_venue="ICML")
    )
    p3 = repository.add_node(
        make_graph_node("Paper", "p3", label="Vector Neighbor", paper_year=2022)
    )
    repository.add_node(make_graph_node("Paper", "p4", label="Claim Linked", paper_year=2021))
    p5 = repository.add_node(make_graph_node("Paper", "p5", label="Same Category", paper_year=2020))
    repository.add_node(
        make_graph_node("Paper", "p6", label="Note Linked", paper_year=2021, paper_venue="SIGIR")
    )
    p7 = repository.add_node(make_graph_node("Paper", "p7", label="Same Rater", paper_year=2019))
    n1 = repository.add_node(
        make_graph_node(
            "Note",
            "n1",
            label="Seed note",
            paper_id="p1",
            paper_title="Seed Paper",
            paper_year=2024,
            paper_venue="NeurIPS",
            claim_subject="attention",
            claim_predicate="improves",
            claim_value="scaling",
        )
    )
    n2 = repository.add_node(
        make_graph_node(
            "Note",
            "n2",
            label="Linked note",
            paper_id="p6",
            paper_title="Note Linked",
            paper_year=2021,
            paper_venue="SIGIR",
        )
    )
    n3 = repository.add_node(
        make_graph_node(
            "Note",
            "n3",
            label="Claim note",
            paper_id="p4",
            paper_title="Claim Linked",
            paper_year=2021,
            claim_subject="attention",
            claim_predicate="improves",
            claim_value="regularization",
        )
    )
    repository.set_paper_notes("p1", [n1])
    repository.add_edge(p1, p2, "CITES_FORWARD")
    repository.add_edge(p1, p3, "VECTOR_KNN", factor=0.8, detail="similarity 0.800")
    repository.add_edge(p1, p5, "SHARED_CATEGORY", detail="Retrieval")
    repository.add_edge(p1, p7, "RATED", factor=0.8, detail="same user rating")
    repository.add_edge(n1, n2, "NOTE_SUPPORTS")
    repository.add_edge(
        n1,
        n3,
        "SHARED_CLAIM_SUBJECT",
        detail="subject: attention (different value)",
    )
    return repository


def _service(repository: FakeGraphRepository) -> RelatedPapersService:
    walk = GraphWalkService(
        repository=repository,
        config=WalkConfig(max_hops=3, node_budget=50),
    )
    return RelatedPapersService(repository=repository, walk_service=walk)


def test_related_ranks_papers_with_reasons_and_metadata() -> None:
    repository = _repository()
    service = _service(repository)

    page = service.related("p1")
    assert page is not None
    assert (page.limit, page.offset, page.total) == (10, 0, 6)
    assert [item.paper_id for item in page.items] == ["p2", "p6", "p4", "p3", "p5", "p7"]
    scores = [item.score for item in page.items]
    assert scores == sorted(scores, reverse=True)
    assert page.items[0].score == pytest.approx(0.7)
    assert page.items[1].score == pytest.approx(0.8 * 0.9 * 0.7)
    assert page.items[2].score == pytest.approx(0.8 * 0.65 * 0.7)
    assert page.items[3].score == pytest.approx(0.8 * 0.45 * 0.7)
    assert page.items[4].score == pytest.approx(0.3 * 0.7)
    assert page.items[5].score == pytest.approx(0.8 * 0.15 * 0.7)

    p2 = page.items[0]
    assert (p2.title, p2.year, p2.venue) == ("Citing Paper", 2023, "ICML")
    assert [reason.type for reason in p2.reasons] == ["citation"]
    assert p2.reasons[0].description == "Seed paper cites this paper"

    p6 = page.items[1]
    assert (p6.title, p6.year, p6.venue) == ("Note Linked", 2021, "SIGIR")
    assert [reason.type for reason in p6.reasons] == ["note_link"]
    assert p6.reasons[0].description == "Linked note (SUPPORTS)"

    p4 = page.items[2]
    assert [reason.type for reason in p4.reasons] == ["claim_link"]
    assert p4.reasons[0].detail == "subject: attention (different value)"

    p3 = page.items[3]
    assert [reason.type for reason in p3.reasons] == ["vector_similarity"]
    assert "similarity 0.800" in p3.reasons[0].description

    p5 = page.items[4]
    assert [reason.type for reason in p5.reasons] == ["shared_category"]
    assert "Retrieval" in p5.reasons[0].description

    p7 = page.items[5]
    assert [reason.type for reason in p7.reasons] == ["rating"]


def test_related_pagination_determinism_and_missing_paper() -> None:
    repository = _repository()
    service = _service(repository)

    first = service.related("p1")
    second = service.related("p1")
    assert first == second

    page = service.related("p1", limit=2, offset=1)
    assert page is not None
    assert [item.paper_id for item in page.items] == ["p6", "p4"]
    assert (page.limit, page.offset, page.total) == (2, 1, 6)
    empty = service.related("p1", limit=2, offset=99)
    assert empty is not None
    assert empty.items == ()
    assert empty.total == 6

    assert service.related("missing") is None
    assert service.related("   ") is None
    with pytest.raises(ValueError, match="limit"):
        service.related("p1", limit=0)
    with pytest.raises(ValueError, match="limit"):
        service.related("p1", limit=101)
    with pytest.raises(ValueError, match="offset"):
        service.related("p1", offset=-1)


def test_related_combines_reasons_reaching_same_paper_via_multiple_nodes() -> None:
    repository = FakeGraphRepository()
    p1 = repository.add_node(make_graph_node("Paper", "p1", label="Seed"))
    p2 = repository.add_node(make_graph_node("Paper", "p2", label="Target"))
    n1 = repository.add_node(make_graph_node("Note", "n1", paper_id="p1", paper_title="Seed"))
    n2 = repository.add_node(
        make_graph_node("Note", "n2", paper_id="p2", paper_title="Target", paper_year=2020)
    )
    repository.set_paper_notes("p1", [n1])
    repository.add_edge(p1, p2, "CITES_FORWARD")
    repository.add_edge(n1, n2, "NOTE_CONTRADICTS")
    service = _service(repository)

    page = service.related("p1")
    assert page is not None
    assert len(page.items) == 1
    item = page.items[0]
    assert item.paper_id == "p2"
    assert item.score == pytest.approx(0.7)
    assert {reason.type for reason in item.reasons} == {"citation", "note_link"}
    assert [reason.description for reason in item.reasons] == [
        "Seed paper cites this paper",
        "Linked note (CONTRADICTS)",
    ]
