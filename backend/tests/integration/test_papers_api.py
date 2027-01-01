from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.schema import apply_schema
from app.main import create_app

pytestmark = pytest.mark.integration


@pytest.fixture
def paper_id(neo4j_client: Neo4jClient) -> str:
    apply_schema(neo4j_client)
    repository = PapersRepository(neo4j_client)
    result = repository.upsert(
        PaperUpsertInput(
            title="Automatic title",
            venue="Automatic venue",
            year=2024,
            abstract="Automatic abstract",
            doi="10.1000/api",
            status="ready",
        )
    )
    return result.paper.id


@pytest.fixture
def api_client(neo4j_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings=neo4j_settings), raise_server_exceptions=False) as client:
        yield client


def test_papers_api_integration_happy_path_and_manual_revert(
    paper_id: str, api_client: TestClient
) -> None:
    listed = api_client.get("/api/v1/papers")
    assert listed.status_code == 200
    list_body = listed.json()
    assert list_body["limit"] == 20
    assert list_body["offset"] == 0
    assert list_body["total"] == 1
    assert list_body["items"][0]["id"] == paper_id
    assert list_body["items"][0]["has_pdf"] is False
    assert "pdf_blob" not in list_body["items"][0]

    filtered = api_client.get("/api/v1/papers", params={"status": "ready", "year": "2024"})
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["id"] == paper_id
    empty = api_client.get("/api/v1/papers", params={"status": "stub"})
    assert empty.status_code == 200
    assert empty.json()["total"] == 0
    assert empty.json()["items"] == []

    detail = api_client.get(f"/api/v1/papers/{paper_id}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["title"] == "Automatic title"
    assert detail_body["venue"] == "Automatic venue"
    assert detail_body["year"] == 2024
    assert detail_body["abstract"] == "Automatic abstract"
    assert detail_body["doi"] == "10.1000/api"
    assert detail_body["manual_fields"] == []
    assert detail_body["has_pdf"] is False
    assert "pdf_blob" not in detail_body
    assert not any(key.startswith("auto_") for key in detail_body)

    patched = api_client.patch(f"/api/v1/papers/{paper_id}", json={"title": "Manual title"})
    assert patched.status_code == 200
    patched_body = patched.json()
    assert patched_body["title"] == "Manual title"
    assert patched_body["manual_fields"] == ["title"]
    assert not any(key.startswith("auto_") for key in patched_body)

    persisted = api_client.get(f"/api/v1/papers/{paper_id}")
    assert persisted.status_code == 200
    assert persisted.json()["title"] == "Manual title"
    assert persisted.json()["manual_fields"] == ["title"]

    reverted = api_client.patch(f"/api/v1/papers/{paper_id}", json={"title": None})
    assert reverted.status_code == 200
    reverted_body = reverted.json()
    assert reverted_body["title"] == "Automatic title"
    assert reverted_body["manual_fields"] == []


def test_papers_api_integration_404s(api_client: TestClient) -> None:
    detail = api_client.get("/api/v1/papers/missing-id")
    patch = api_client.patch("/api/v1/papers/missing-id", json={"title": "Manual"})
    invalid_limit = api_client.get("/api/v1/papers", params={"limit": "101"})

    assert detail.status_code == 404
    assert detail.json() == {
        "error": {
            "code": "not_found",
            "message": "Paper not found",
            "details": {"id": "missing-id"},
        }
    }
    assert patch.status_code == 404
    assert patch.json()["error"]["code"] == "not_found"
    assert patch.json()["error"]["details"] == {"id": "missing-id"}
    assert invalid_limit.status_code == 422
    assert invalid_limit.json()["error"]["code"] == "validation_error"
