import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.main import create_app

pytestmark = pytest.mark.integration


def test_client_round_trip(neo4j_client: Neo4jClient) -> None:
    neo4j_client.verify_connectivity()
    neo4j_client.ping()
    rows = neo4j_client.query("RETURN 1 AS one")

    assert rows[0]["one"] == 1


def test_health_with_live_neo4j(neo4j_client: Neo4jClient, neo4j_settings: Settings) -> None:
    app = create_app(settings=neo4j_settings)

    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "neo4j": "ok"}
