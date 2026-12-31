import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.main import create_app

pytestmark = pytest.mark.integration


def test_client_round_trip(neo4j_settings: Settings) -> None:
    client = Neo4jClient.from_settings(neo4j_settings)
    try:
        client.verify_connectivity()
        client.ping()
        rows = client.query("RETURN 1 AS one")
    finally:
        client.close()

    assert rows[0]["one"] == 1


def test_health_with_live_neo4j(neo4j_settings: Settings) -> None:
    app = create_app(settings=neo4j_settings)

    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "neo4j": "ok"}
