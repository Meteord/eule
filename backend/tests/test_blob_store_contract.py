"""Shared BlobStore contract for the filesystem and S3 implementations."""

import hashlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from app.storage import (
    BlobCorruptError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreError,
    FilesystemBlobStore,
    InvalidBlobKeyError,
    S3BlobStore,
)
from tests.fake_s3 import FakeS3Client

VALID_KEY = "0" * 64


@dataclass
class StoreHarness:
    name: str
    store: BlobStore
    corrupt: Callable[[str, bytes], None]
    object_count: Callable[[], int]


@pytest.fixture(params=["filesystem", "s3"])
def harness(request: pytest.FixtureRequest, tmp_path: Path) -> StoreHarness:
    if request.param == "filesystem":
        root = tmp_path / "blobs"
        store = FilesystemBlobStore(root)
        blob_files = lambda: [  # noqa: E731
            path for path in root.rglob("*") if path.is_file() and not path.name.startswith(".tmp-")
        ]

        def corrupt_file(key: str, data: bytes) -> None:
            (root / key[:2] / key[2:4] / key).write_bytes(data)

        harness = StoreHarness(
            name="filesystem",
            store=store,
            corrupt=corrupt_file,
            object_count=lambda: len(blob_files()),
        )
    else:
        client = FakeS3Client(buckets={"eule-blobs"})
        store = S3BlobStore(bucket="eule-blobs", client=client)
        harness = StoreHarness(
            name="s3",
            store=store,
            corrupt=client.corrupt,
            object_count=lambda: len(client.objects["eule-blobs"]),
        )
    assert isinstance(harness.store, BlobStore)
    return harness


def test_put_bytes_round_trips_and_returns_sha256_key(harness: StoreHarness) -> None:
    data = b"%PDF-1.7 contract content"
    key = harness.store.put_bytes(data)

    assert key == hashlib.sha256(data).hexdigest()
    assert harness.store.exists(key) is True
    assert harness.store.read_bytes(key) == data
    assert b"".join(harness.store.stream(key)) == data
    with harness.store.open(key) as handle:
        assert handle.read() == data


def test_put_stream_consumes_chunks_and_ignores_empty_chunks(harness: StoreHarness) -> None:
    chunks: list[bytes | bytearray | memoryview] = [
        b"first ",
        b"",
        b"second ",
        bytearray(b"third"),
        memoryview(b" fourth"),
    ]
    consumed: list[bytes] = []

    def source() -> Iterator[bytes]:
        for chunk in chunks:
            data = bytes(chunk)
            consumed.append(data)
            yield data

    key = harness.store.put_stream(source())

    assert key == hashlib.sha256(b"first second third fourth").hexdigest()
    assert consumed == [b"first ", b"", b"second ", b"third", b" fourth"]
    assert harness.store.read_bytes(key) == b"first second third fourth"


def test_identical_bytes_deduplicate_to_one_object(harness: StoreHarness) -> None:
    data = b"identical content"

    first = harness.store.put_bytes(data)
    second = harness.store.put_bytes(data)
    third = harness.store.put_stream([data[:4], data[4:]])

    assert first == second == third
    assert harness.object_count() == 1
    assert harness.store.read_bytes(first) == data


def test_empty_blob_round_trips(harness: StoreHarness) -> None:
    key = harness.store.put_stream([])

    assert key == hashlib.sha256(b"").hexdigest()
    assert harness.store.exists(key) is True
    assert list(harness.store.stream(key)) == []
    assert harness.store.read_bytes(key) == b""


def test_stream_yields_requested_chunk_size(harness: StoreHarness) -> None:
    data = b"abcdefghij"
    key = harness.store.put_bytes(data)

    assert list(harness.store.stream(key, chunk_size=3)) == [b"abc", b"def", b"ghi", b"j"]
    for bad_size in (0, -1, True):
        with pytest.raises(ValueError):
            harness.store.stream(key, chunk_size=bad_size)


def test_missing_blob_operations(harness: StoreHarness) -> None:
    assert harness.store.exists(VALID_KEY) is False
    harness.store.delete(VALID_KEY)
    with pytest.raises(BlobNotFoundError) as exc_info:
        harness.store.open(VALID_KEY)
    with pytest.raises(BlobNotFoundError):
        harness.store.read_bytes(VALID_KEY)
    with pytest.raises(BlobNotFoundError):
        harness.store.stream(VALID_KEY)
    assert isinstance(exc_info.value, BlobStoreError)
    assert isinstance(exc_info.value, LookupError)
    assert exc_info.value.key == VALID_KEY


def test_delete_removes_blob_and_is_idempotent(harness: StoreHarness) -> None:
    key = harness.store.put_bytes(b"temporary")
    assert harness.store.exists(key) is True

    harness.store.delete(key)
    harness.store.delete(key)

    assert harness.store.exists(key) is False
    assert harness.object_count() == 0
    with pytest.raises(BlobNotFoundError):
        harness.store.read_bytes(key)


def test_corrupt_blob_raises_typed_error_and_can_be_repaired(harness: StoreHarness) -> None:
    data = b"original content"
    key = harness.store.put_bytes(data)
    tampered = b"tampered content"
    actual_digest = hashlib.sha256(tampered).hexdigest()
    harness.corrupt(key, tampered)

    with pytest.raises(BlobCorruptError) as open_error:
        harness.store.open(key)
    assert open_error.value.key == key
    assert open_error.value.actual_digest == actual_digest
    assert open_error.value.details["actual_sha256"] == actual_digest
    assert isinstance(open_error.value, BlobStoreError)
    assert isinstance(open_error.value, RuntimeError)
    with pytest.raises(BlobCorruptError):
        harness.store.read_bytes(key)
    with pytest.raises(BlobCorruptError):
        harness.store.stream(key)
    assert harness.store.exists(key) is True

    assert harness.store.put_bytes(data) == key
    assert harness.store.read_bytes(key) == data


def test_interrupted_write_leaves_no_blob(harness: StoreHarness) -> None:
    existing_key = harness.store.put_bytes(b"existing")

    def failing_chunks() -> Iterator[bytes]:
        yield b"partial "
        raise RuntimeError("upload interrupted")

    with pytest.raises(RuntimeError, match="upload interrupted"):
        harness.store.put_stream(failing_chunks())
    assert harness.object_count() == 1
    assert harness.store.read_bytes(existing_key) == b"existing"
    assert harness.store.exists(hashlib.sha256(b"partial ").hexdigest()) is False


def test_invalid_chunk_type_is_rejected(harness: StoreHarness) -> None:
    chunks = cast(Iterable[bytes], [b"ok", "not bytes"])

    with pytest.raises(TypeError, match="bytes-like"):
        harness.store.put_stream(chunks)

    assert harness.object_count() == 0


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        ".",
        "..",
        "../secret",
        "0" * 63,
        "0" * 65,
        "A" * 64,
        "g" * 64,
        "0" * 32 + "/" + "0" * 32,
        "0" * 64 + "\x00",
        " " + "0" * 64,
    ],
)
def test_invalid_keys_are_rejected(harness: StoreHarness, bad_key: str) -> None:
    for operation in (
        lambda: harness.store.exists(bad_key),
        lambda: harness.store.open(bad_key),
        lambda: harness.store.stream(bad_key),
        lambda: harness.store.read_bytes(bad_key),
        lambda: harness.store.delete(bad_key),
    ):
        with pytest.raises(InvalidBlobKeyError):
            operation()
