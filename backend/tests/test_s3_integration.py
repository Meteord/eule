"""Opt-in integration test against a disposable RustFS container (Podman)."""

import hashlib
import secrets
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator
from typing import Any, cast

import pytest
from botocore.exceptions import ClientError

from app.core.config import Settings
from app.storage import (
    BlobCorruptError,
    BlobNotFoundError,
    S3BlobStore,
    create_blob_store,
    create_s3_client,
)

RUSTFS_IMAGE = "docker.io/rustfs/rustfs:1.1.0"
READY_TIMEOUT_SECONDS = 90.0
BUCKET = "eule-test-blobs"


def _free_localhost_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _podman(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["podman", *args],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture(scope="module")
def rustfs_endpoint() -> Iterator[tuple[str, str, str]]:
    if shutil.which("podman") is None:
        pytest.skip("Podman is not available; skipping RustFS integration test")

    image_check = _podman("image", "exists", RUSTFS_IMAGE)
    if image_check.returncode != 0:
        pytest.skip(
            f"RustFS image {RUSTFS_IMAGE} is not available locally; "
            "pull it with podman before running integration tests"
        )

    access_key = "eule-test-access"
    secret_key = f"eule-test-{secrets.token_hex(12)}"
    port = _free_localhost_port()
    container_name = f"eule-test-rustfs-{uuid.uuid4().hex[:12]}"
    result = _podman(
        "run",
        "--rm",
        "-d",
        "--name",
        container_name,
        "--publish",
        f"127.0.0.1:{port}:9000",
        "--tmpfs",
        "/data:rw,mode=1777",
        "--env",
        f"RUSTFS_ACCESS_KEY={access_key}",
        "--env",
        f"RUSTFS_SECRET_KEY={secret_key}",
        "--env",
        "RUSTFS_ADDRESS=:9000",
        "--env",
        "RUSTFS_CONSOLE_ENABLE=false",
        "--env",
        "RUSTFS_OBS_LOGGER_LEVEL=error",
        RUSTFS_IMAGE,
        "/data",
    )
    if result.returncode != 0:
        pytest.skip(f"Could not start disposable RustFS container: {result.stderr.strip()}")

    endpoint = f"http://127.0.0.1:{port}"
    client = cast(
        Any,
        create_s3_client(
            endpoint_url=endpoint,
            region="us-east-1",
            access_key=access_key,
            secret_key=secret_key,
        ),
    )
    try:
        deadline = time.monotonic() + READY_TIMEOUT_SECONDS
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            state = _podman("inspect", "--format", "{{.State.Running}}", container_name)
            if state.returncode != 0 or state.stdout.strip() != "true":
                logs = _podman("logs", container_name)
                pytest.fail(
                    f"Disposable RustFS container stopped unexpectedly:\n"
                    f"{logs.stdout}\n{logs.stderr}"
                )
            try:
                client.list_buckets()
                break
            except Exception as exc:  # noqa: BLE001 - RustFS returns various startup errors
                last_error = exc
            time.sleep(0.5)
        else:
            logs = _podman("logs", container_name)
            pytest.fail(
                f"Disposable RustFS did not become ready within "
                f"{READY_TIMEOUT_SECONDS:.0f}s: {last_error}\n{logs.stdout}\n{logs.stderr}"
            )
        try:
            client.create_bucket(Bucket=BUCKET)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                raise
        yield endpoint, access_key, secret_key
    finally:
        _podman("rm", "-f", container_name)


@pytest.mark.integration
def test_s3_blob_store_round_trip_against_rustfs(
    rustfs_endpoint: tuple[str, str, str],
) -> None:
    endpoint, access_key, secret_key = rustfs_endpoint
    settings = Settings(
        _env_file=None,
        neo4j_password="unused",  # pragma: allowlist secret
        blob_backend="s3",
        blob_s3_endpoint_url=endpoint,
        blob_s3_bucket=BUCKET,
        blob_s3_region="us-east-1",
        blob_s3_access_key=access_key,
        blob_s3_secret_key=secret_key,
    )
    store = create_blob_store(settings)
    assert isinstance(store, S3BlobStore)

    payload = b"%PDF-1.7 streamed content " * 1000
    chunks = [payload[offset : offset + 4096] for offset in range(0, len(payload), 4096)]

    def source() -> Iterator[bytes]:
        yield from chunks

    key = store.put_stream(source())
    assert key == hashlib.sha256(payload).hexdigest()
    assert store.exists(key) is True
    assert store.read_bytes(key) == payload
    assert b"".join(store.stream(key, chunk_size=4096)) == payload
    assert store.put_bytes(payload) == key

    tampered = b"tampered object"
    client = cast(
        Any,
        create_s3_client(
            endpoint_url=endpoint,
            region="us-east-1",
            access_key=access_key,
            secret_key=secret_key,
        ),
    )
    client.put_object(Bucket=BUCKET, Key=key, Body=tampered)
    with pytest.raises(BlobCorruptError) as corrupt_error:
        store.read_bytes(key)
    assert corrupt_error.value.actual_digest == hashlib.sha256(tampered).hexdigest()

    assert store.put_bytes(payload) == key
    assert store.read_bytes(key) == payload
    store.delete(key)
    assert store.exists(key) is False
    with pytest.raises(BlobNotFoundError):
        store.read_bytes(key)
