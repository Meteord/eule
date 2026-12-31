import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from botocore.exceptions import EndpointConnectionError

from app.core.config import Settings
from app.storage import (
    BLOB_CONTENT_TYPE,
    DEFAULT_SPOOL_MAX_SIZE,
    BlobNotFoundError,
    BlobStoreError,
    FilesystemBlobStore,
    S3BlobStore,
    create_blob_store,
    create_s3_client,
)
from tests.fake_s3 import FakeS3Client, client_error


def make_store(
    client: FakeS3Client | None = None,
    *,
    bucket: str = "eule-blobs",
    spool_max_size: int = DEFAULT_SPOOL_MAX_SIZE,
) -> tuple[S3BlobStore, FakeS3Client]:
    resolved_client = client or FakeS3Client(buckets={bucket})
    return (
        S3BlobStore(bucket=bucket, client=resolved_client, spool_max_size=spool_max_size),
        resolved_client,
    )


def test_upload_sets_content_type_and_sha256_metadata_without_key_prefix() -> None:
    store, client = make_store()
    data = b"%PDF-1.7 metadata"

    key = store.put_bytes(data)

    stored = client.objects["eule-blobs"][key]
    assert key == hashlib.sha256(data).hexdigest()
    assert stored.data == data
    assert stored.content_type == BLOB_CONTENT_TYPE
    assert stored.metadata == {"sha256": key}
    assert list(client.objects["eule-blobs"]) == [key]


def test_large_upload_uses_bounded_spool() -> None:
    store, client = make_store(spool_max_size=1024)
    data = bytes(range(256)) * 64

    key = store.put_bytes(data)

    assert client.upload_calls[0].key == key
    assert client.upload_calls[0].spool_max_size == 1024
    assert client.upload_calls[0].spool_rolled is True
    assert max(client.upload_calls[0].read_sizes) <= 64 * 1024
    assert store.read_bytes(key) == data


def test_verifying_reads_use_bounded_chunks_and_close_body() -> None:
    store, client = make_store()
    data = bytes(range(256)) * 9000
    key = store.put_bytes(data)
    client.body_read_sizes.clear()

    with store.open(key) as handle:
        assert handle.read() == data

    assert len(client.body_read_sizes) > 1
    assert set(client.body_read_sizes) == {1024 * 1024}
    assert -1 not in client.body_read_sizes


def test_put_stream_rejects_invalid_chunk_type_before_upload() -> None:
    store, client = make_store()
    chunks = cast(Iterator[bytes], [b"ok", "not bytes"])

    with pytest.raises(TypeError, match="bytes-like"):
        store.put_stream(chunks)

    assert client.upload_calls == []
    assert client.objects["eule-blobs"] == {}


def test_invalid_keys_never_call_the_client() -> None:
    store, client = make_store()

    for key in ("", "0" * 63, "A" * 64, "../escape"):
        for operation in (
            lambda key=key: store.exists(key),
            lambda key=key: store.open(key),
            lambda key=key: store.stream(key),
            lambda key=key: store.read_bytes(key),
            lambda key=key: store.delete(key),
        ):
            with pytest.raises(ValueError):
                operation()

    assert client.total_calls == 0


def test_missing_object_maps_to_not_found() -> None:
    store, _ = make_store()
    missing = "a" * 64

    assert store.exists(missing) is False
    with pytest.raises(BlobNotFoundError) as exc_info:
        store.open(missing)
    assert exc_info.value.key == missing
    with pytest.raises(BlobNotFoundError):
        store.read_bytes(missing)


def test_delete_treats_missing_key_as_idempotent_even_when_client_errors() -> None:
    store, client = make_store()
    client.delete_missing_raises = True

    store.delete("b" * 64)

    assert client.delete_calls == [("eule-blobs", "b" * 64)]


def test_missing_bucket_is_a_store_error_not_not_found() -> None:
    client = FakeS3Client(buckets={"other-bucket"})
    store = S3BlobStore(bucket="missing-bucket", client=client)
    key = "c" * 64

    with pytest.raises(BlobStoreError) as exists_error:
        store.exists(key)
    assert exists_error.value.details["operation"] == "head"
    with pytest.raises(BlobStoreError) as exc_info:
        store.open(key)
    assert not isinstance(exc_info.value, BlobNotFoundError)
    assert exc_info.value.details["operation"] == "read"
    assert exc_info.value.details["bucket"] == "missing-bucket"
    with pytest.raises(BlobStoreError):
        store.put_bytes(b"data")


def test_client_errors_are_wrapped_as_store_errors() -> None:
    store, client = make_store()
    key = store.put_bytes(b"content")
    client.fail_head = client_error("HeadObject", "AccessDenied", status=403)

    with pytest.raises(BlobStoreError) as exc_info:
        store.exists(key)

    assert exc_info.value.key == key
    assert exc_info.value.details == {
        "key": key,
        "operation": "head",
        "bucket": "eule-blobs",
    }


def test_transport_errors_are_wrapped_as_store_errors() -> None:
    store, client = make_store()
    client.fail_upload = EndpointConnectionError(endpoint_url="http://127.0.0.1:9000")

    with pytest.raises(BlobStoreError) as exc_info:
        store.put_bytes(b"content")

    assert exc_info.value.details["operation"] == "upload"
    assert "http://127.0.0.1:9000" in str(exc_info.value)


def test_constructor_validates_bucket_and_spool_size() -> None:
    client = FakeS3Client()
    with pytest.raises(ValueError, match="bucket"):
        S3BlobStore(bucket=" ", client=client)
    with pytest.raises(ValueError, match="spool_max_size"):
        S3BlobStore(bucket="eule-blobs", client=client, spool_max_size=0)
    with pytest.raises(ValueError, match="spool_max_size"):
        S3BlobStore(bucket="eule-blobs", client=client, spool_max_size=True)  # type: ignore[arg-type]


def test_create_s3_client_uses_path_style_and_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    sentinel = object()

    def fake_client(service_name: str, **kwargs: Any) -> object:
        captured["service"] = service_name
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr("app.storage.s3.boto3.client", fake_client)

    client = create_s3_client(
        endpoint_url="http://localhost:9000",
        region="eu-central-1",
        access_key="access",
        secret_key="secret",  # pragma: allowlist secret
    )

    assert client is sentinel
    assert captured["service"] == "s3"
    assert captured["endpoint_url"] == "http://localhost:9000"
    assert captured["region_name"] == "eu-central-1"
    assert captured["aws_access_key_id"] == "access"
    assert captured["aws_secret_access_key"] == "secret"  # pragma: allowlist secret
    config = captured["config"]
    assert config.s3 == {"addressing_style": "path"}
    assert config.signature_version == "s3v4"


def test_factory_builds_filesystem_store(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        blob_backend="filesystem",
        blob_dir=tmp_path / "blobs",
    )

    store = create_blob_store(settings)

    assert isinstance(store, FilesystemBlobStore)


def test_factory_builds_s3_store_with_injected_client() -> None:
    settings = Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        blob_backend="s3",
        blob_s3_endpoint_url="http://localhost:9000",
        blob_s3_bucket="eule-blobs",
        blob_s3_region="us-east-1",
        blob_s3_access_key="access",
        blob_s3_secret_key="secret",  # pragma: allowlist secret
    )
    client = FakeS3Client(buckets={"eule-blobs"})

    store = create_blob_store(settings, s3_client=client)
    key = store.put_bytes(b"via factory")

    assert store.read_bytes(key) == b"via factory"
    assert client.objects["eule-blobs"][key].data == b"via factory"


def test_factory_uses_settings_for_real_client(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeS3Client(buckets={"eule-blobs"})
    captured: dict[str, str] = {}

    def fake_create(
        *, endpoint_url: str, region: str, access_key: str, secret_key: str
    ) -> FakeS3Client:
        captured.update(
            endpoint_url=endpoint_url,
            region=region,
            access_key=access_key,
            secret_key=secret_key,
        )
        return client

    monkeypatch.setattr("app.storage.factory.create_s3_client", fake_create)
    settings = Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        blob_backend="s3",
        blob_s3_endpoint_url="http://localhost:9000",
        blob_s3_bucket="eule-blobs",
        blob_s3_region="eu-central-1",
        blob_s3_access_key="access",
        blob_s3_secret_key="secret",  # pragma: allowlist secret
    )

    store = create_blob_store(settings)

    assert captured == {
        "endpoint_url": "http://localhost:9000",
        "region": "eu-central-1",
        "access_key": "access",
        "secret_key": "secret",  # pragma: allowlist secret
    }
    assert store.put_bytes(b"x") == hashlib.sha256(b"x").hexdigest()
