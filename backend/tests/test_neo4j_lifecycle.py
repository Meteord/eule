import hashlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.main import create_app
from app.storage import FilesystemBlobStore, S3BlobStore
from tests.fake_s3 import FakeS3Client
from tests.fakes import FakeNeo4jClient, noop_schema_bootstrap


def _settings(password: str = "test-password") -> Settings:
    return Settings(_env_file=None, neo4j_password=password)


def test_health_returns_503_when_neo4j_is_unavailable() -> None:
    fake = FakeNeo4jClient(ping_error=RuntimeError("connection lost"))
    app = create_app(neo4j_client=fake, schema_bootstrap=noop_schema_bootstrap)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "service_unavailable",
            "message": "Neo4j is unavailable",
            "details": {"service": "neo4j"},
        }
    }
    assert fake.ping_calls == 1
    assert fake.closed is True


def test_startup_fails_fast_when_neo4j_is_unreachable() -> None:
    fake = FakeNeo4jClient(verify_error=RuntimeError("connection refused"))
    app = create_app(neo4j_client=fake, schema_bootstrap=noop_schema_bootstrap)

    with (
        pytest.raises(RuntimeError, match="Could not connect to Neo4j") as exc_info,
        TestClient(app),
    ):
        pass

    assert fake.verify_calls == 1
    assert fake.ping_calls == 0
    assert fake.closed is True
    assert "Check that Neo4j is running" in str(exc_info.value)


def test_startup_error_does_not_include_password() -> None:
    value = "very-sensitive-test-value"
    fake = FakeNeo4jClient(verify_error=RuntimeError("connection refused"))
    app = create_app(
        settings=_settings(value), neo4j_client=fake, schema_bootstrap=noop_schema_bootstrap
    )

    with pytest.raises(RuntimeError) as exc_info, TestClient(app):
        pass

    assert "bolt://localhost:7687" in str(exc_info.value)
    assert value not in str(exc_info.value)


def test_driver_is_closed_on_shutdown() -> None:
    fake = FakeNeo4jClient()
    app = create_app(neo4j_client=fake, schema_bootstrap=noop_schema_bootstrap)

    with TestClient(app) as client:
        assert fake.closed is False
        assert client.get("/api/v1/health").status_code == 200
        assert fake.verify_calls == 1
        assert fake.ping_calls == 1

    assert fake.closed is True


def test_schema_failure_aborts_startup_and_closes_driver() -> None:
    fake = FakeNeo4jClient()

    def failing_schema(_client: object) -> None:
        raise RuntimeError("schema mismatch")

    app = create_app(
        settings=_settings(),
        neo4j_client=fake,
        schema_bootstrap=failing_schema,
    )

    with (
        pytest.raises(RuntimeError, match="Could not apply Neo4j schema") as exc_info,
        TestClient(app),
    ):
        pass

    assert "schema mismatch" in str(exc_info.value)
    assert fake.closed is True
    assert fake.ping_calls == 0


def test_from_settings_creates_driver_with_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_driver(uri: str, **kwargs: Any) -> object:
        captured["uri"] = uri
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("app.graph.driver.GraphDatabase.driver", fake_driver)

    client = Neo4jClient.from_settings(_settings("s3cret"))

    assert captured["uri"] == "bolt://localhost:7687"
    assert captured["auth"] == ("neo4j", "s3cret")
    assert captured["connection_timeout"] > 0
    assert captured["connection_acquisition_timeout"] > 0
    assert isinstance(client, Neo4jClient)


def test_startup_creates_configured_filesystem_blob_store(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        neo4j_password="test-password",  # pragma: allowlist secret
        blob_backend="filesystem",
        blob_dir=tmp_path / "blobs",
    )
    fake = FakeNeo4jClient()
    app = create_app(settings=settings, neo4j_client=fake, schema_bootstrap=noop_schema_bootstrap)

    with TestClient(app):
        store = app.state.blob_store
        assert isinstance(store, FilesystemBlobStore)
        key = store.put_bytes(b"api blob")
        assert store.read_bytes(key) == b"api blob"
        assert (tmp_path / "blobs").is_dir()


def test_startup_creates_configured_s3_blob_store(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_client = FakeS3Client(buckets={"eule-blobs"})
    monkeypatch.setattr("app.storage.s3.boto3.client", lambda *args, **kwargs: fake_client)
    settings = Settings(
        _env_file=None,
        neo4j_password="test-password",  # pragma: allowlist secret
        blob_backend="s3",
        blob_s3_endpoint_url="http://localhost:9000",
        blob_s3_bucket="eule-blobs",
        blob_s3_access_key="access",  # pragma: allowlist secret
        blob_s3_secret_key="secret",  # pragma: allowlist secret
    )
    fake = FakeNeo4jClient()
    app = create_app(settings=settings, neo4j_client=fake, schema_bootstrap=noop_schema_bootstrap)

    with TestClient(app):
        store = app.state.blob_store
        assert isinstance(store, S3BlobStore)
        key = store.put_bytes(b"api blob")
        assert key == hashlib.sha256(b"api blob").hexdigest()
        assert store.read_bytes(key) == b"api blob"


def test_injected_blob_store_is_used(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "injected")
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        blob_store=store,
    )

    with TestClient(app):
        assert app.state.blob_store is store
