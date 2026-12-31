from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.errors import ApiError
from app.main import create_app
from tests.fakes import FakeNeo4jClient, noop_schema_bootstrap


@pytest.fixture
def fake_neo4j() -> FakeNeo4jClient:
    return FakeNeo4jClient()


@pytest.fixture
def app(fake_neo4j: FakeNeo4jClient) -> FastAPI:
    return create_app(neo4j_client=fake_neo4j, schema_bootstrap=noop_schema_bootstrap)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "neo4j": "ok"}


def test_openapi_schema_and_docs_are_served(client: TestClient) -> None:
    openapi = client.get("/openapi.json")
    docs = client.get("/api/docs")

    assert openapi.status_code == 200
    assert "/api/v1/health" in openapi.json()["paths"]
    assert docs.status_code == 200


def test_not_found_uses_error_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "not_found", "message": "Not Found", "details": {}}
    }


def test_method_not_allowed_uses_error_envelope(client: TestClient) -> None:
    response = client.post("/api/v1/health")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"


def test_validation_errors_use_error_envelope(app: FastAPI) -> None:
    @app.get("/api/v1/_test/validate")
    def validate(limit: int) -> dict[str, int]:
        return {"limit": limit}

    with TestClient(app) as client:
        response = client.get("/api/v1/_test/validate", params={"limit": "not-a-number"})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"] == "Request validation failed"
    assert body["error"]["details"]["errors"]


def test_api_error_uses_error_envelope(app: FastAPI) -> None:
    @app.get("/api/v1/_test/conflict")
    def conflict() -> None:
        raise ApiError(409, "paper_conflict", "Identifiers point to different papers", {"ids": []})

    with TestClient(app) as client:
        response = client.get("/api/v1/_test/conflict")

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "paper_conflict",
            "message": "Identifiers point to different papers",
            "details": {"ids": []},
        }
    }


def test_unhandled_error_does_not_leak_internals(app: FastAPI) -> None:
    @app.get("/api/v1/_test/boom")
    def boom() -> None:
        raise RuntimeError("sensitive internal detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/_test/boom")

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "Internal server error", "details": {}}
    }
    assert "sensitive internal detail" not in response.text
