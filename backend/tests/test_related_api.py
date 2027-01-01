from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.search.related import RelatedPapersService
from app.search.walk import GraphWalkService, WalkConfig
from tests.fakes import FakeNeo4jClient, noop_schema_bootstrap
from tests.graph_fakes import FakeGraphRepository, make_graph_node


def _client() -> TestClient:
    repository = FakeGraphRepository()
    p1 = repository.add_node(
        make_graph_node("Paper", "p1", label="Seed Paper", paper_year=2024, paper_venue="NeurIPS")
    )
    p2 = repository.add_node(
        make_graph_node("Paper", "p2", label="Related Paper", paper_year=2022, paper_venue="ICML")
    )
    p3 = repository.add_node(
        make_graph_node("Paper", "p3", label="Other Paper", paper_year=2021, paper_venue="SIGIR")
    )
    repository.add_edge(p1, p2, "CITES_FORWARD")
    repository.add_edge(p2, p3, "CO_CITATION", detail="shared citing papers: 1")
    walk = GraphWalkService(
        repository=repository,
        config=WalkConfig(max_hops=2, node_budget=10),
    )
    service = RelatedPapersService(repository=repository, walk_service=walk)
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        related_papers_service=service,
    )
    return TestClient(app, raise_server_exceptions=False)


def test_related_endpoint_returns_paginated_items_with_reasons() -> None:
    with _client() as client:
        response = client.get("/api/v1/papers/p1/related")
        paged = client.get("/api/v1/papers/p1/related", params={"limit": 1, "offset": 1})
        missing = client.get("/api/v1/papers/missing/related")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "items": [
            {
                "id": "p2",
                "title": "Related Paper",
                "year": 2022,
                "venue": "ICML",
                "score": pytest.approx(0.7),
                "reasons": [
                    {
                        "type": "citation",
                        "description": "Seed paper cites this paper",
                        "detail": None,
                    }
                ],
            },
            {
                "id": "p3",
                "title": "Other Paper",
                "year": 2021,
                "venue": "SIGIR",
                "score": pytest.approx(0.7 * 0.5 * 0.7),
                "reasons": [
                    {
                        "type": "co_citation",
                        "description": "Co-cited with the seed paper (shared citing papers: 1)",
                        "detail": "shared citing papers: 1",
                    }
                ],
            },
        ],
        "limit": 10,
        "offset": 0,
        "total": 2,
    }
    assert paged.status_code == 200
    assert paged.json() == {
        "items": body["items"][1:],
        "limit": 1,
        "offset": 1,
        "total": 2,
    }
    assert missing.status_code == 404
    assert missing.json() == {
        "error": {
            "code": "not_found",
            "message": "Paper not found",
            "details": {"id": "missing"},
        }
    }


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 101}, {"offset": -1}],
)
def test_related_endpoint_validation_uses_error_envelope(params: dict[str, int]) -> None:
    with _client() as client:
        response = client.get("/api/v1/papers/p1/related", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert response.json()["error"]["details"]["errors"]
