import hashlib
import threading
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO, cast

import pytest

from app.storage import (
    BlobCorruptError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreError,
    FilesystemBlobStore,
    InvalidBlobKeyError,
    validate_blob_key,
)

VALID_KEY = "0" * 64


def _blob_files(root: Path) -> list[Path]:
    return sorted(
        path for path in root.rglob("*") if path.is_file() and not path.name.startswith(".tmp-")
    )


def _temp_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob(".tmp-*") if path.is_file())


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "blobs"


@pytest.fixture
def store(root: Path) -> FilesystemBlobStore:
    return FilesystemBlobStore(root)


def test_put_bytes_returns_sha256_key_and_shards_path(
    store: FilesystemBlobStore, root: Path
) -> None:
    data = b"%PDF-1.7 sample content"
    expected = hashlib.sha256(data).hexdigest()

    key = store.put_bytes(data)

    assert key == expected
    assert store.exists(key) is True
    assert store.read_bytes(key) == data
    files = _blob_files(root)
    assert files == [root / key[:2] / key[2:4] / key]
    assert isinstance(store, BlobStore)


def test_identical_bytes_produce_one_blob(store: FilesystemBlobStore, root: Path) -> None:
    data = b"identical content"

    first = store.put_bytes(data)
    second = store.put_bytes(data)
    third = store.put_stream([data[:4], data[4:]])

    assert first == second == third
    assert _blob_files(root) == [root / first[:2] / first[2:4] / first]
    assert _temp_files(root) == []
    assert store.read_bytes(first) == data


def test_put_stream_consumes_chunks_and_ignores_empty_chunks(
    store: FilesystemBlobStore, root: Path
) -> None:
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

    key = store.put_stream(source())

    expected_key = hashlib.sha256(b"first second third fourth").hexdigest()
    assert key == expected_key
    assert consumed == [b"first ", b"", b"second ", b"third", b" fourth"]
    assert store.read_bytes(key) == b"first second third fourth"
    assert _temp_files(root) == []


def test_empty_blob_round_trips(store: FilesystemBlobStore) -> None:
    key = store.put_stream([])

    assert key == hashlib.sha256(b"").hexdigest()
    assert store.exists(key) is True
    assert list(store.stream(key)) == []
    assert store.read_bytes(key) == b""


def test_stream_yields_chunks_without_unbounded_reads(
    store: FilesystemBlobStore, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = bytes(range(256)) * 300
    key = store.put_bytes(data)
    read_sizes: list[int] = []
    original_open = Path.open

    class TrackingHandle:
        def __init__(self, handle: BinaryIO) -> None:
            self._handle = handle

        def read(self, size: int = -1) -> bytes:
            assert size != -1, "streaming reads must always pass a chunk size"
            read_sizes.append(size)
            return self._handle.read(size)

        def seek(self, offset: int) -> int:
            return self._handle.seek(offset)

        def close(self) -> None:
            self._handle.close()

        def __enter__(self) -> "TrackingHandle":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def tracking_open(path: Path, mode: str = "r") -> TrackingHandle:
        assert mode == "rb" and path.is_relative_to(root)
        return TrackingHandle(original_open(path, "rb"))

    monkeypatch.setattr(Path, "open", tracking_open)

    received = b"".join(store.stream(key, chunk_size=257))

    assert received == data
    assert set(read_sizes) == {257, 1024 * 1024}
    assert read_sizes.count(257) == (len(data) + 256) // 257 + 1


def test_stream_reads_verifies_then_yields_requested_chunk_size(
    store: FilesystemBlobStore,
) -> None:
    data = b"abcdefghij"
    key = store.put_bytes(data)

    chunks = list(store.stream(key, chunk_size=3))

    assert chunks == [b"abc", b"def", b"ghi", b"j"]
    with pytest.raises(ValueError):
        store.stream(key, chunk_size=0)
    with pytest.raises(ValueError):
        store.stream(key, chunk_size=-1)


def test_missing_blob_operations(store: FilesystemBlobStore) -> None:
    assert store.exists(VALID_KEY) is False
    store.delete(VALID_KEY)
    with pytest.raises(BlobNotFoundError) as exc_info:
        store.open(VALID_KEY)
    with pytest.raises(BlobNotFoundError):
        store.read_bytes(VALID_KEY)
    with pytest.raises(BlobNotFoundError):
        store.stream(VALID_KEY)
    assert isinstance(exc_info.value, BlobStoreError)
    assert isinstance(exc_info.value, LookupError)
    assert exc_info.value.key == VALID_KEY


def test_delete_removes_blob_and_is_idempotent(store: FilesystemBlobStore, root: Path) -> None:
    key = store.put_bytes(b"temporary")
    assert store.exists(key) is True

    store.delete(key)
    store.delete(key)

    assert store.exists(key) is False
    assert _blob_files(root) == []
    with pytest.raises(BlobNotFoundError):
        store.read_bytes(key)


def test_corrupt_blob_raises_typed_error_and_can_be_repaired(
    store: FilesystemBlobStore, root: Path
) -> None:
    data = b"original content"
    key = store.put_bytes(data)
    stored_path = _blob_files(root)[0]
    tampered = b"tampered content"
    stored_path.write_bytes(tampered)
    actual_digest = hashlib.sha256(tampered).hexdigest()

    with pytest.raises(BlobCorruptError) as open_error:
        store.open(key)
    assert open_error.value.key == key
    assert open_error.value.actual_digest == actual_digest
    assert open_error.value.details["actual_sha256"] == actual_digest
    assert isinstance(open_error.value, BlobStoreError)
    assert isinstance(open_error.value, RuntimeError)
    with pytest.raises(BlobCorruptError):
        store.read_bytes(key)
    with pytest.raises(BlobCorruptError):
        store.stream(key)
    assert store.exists(key) is True

    assert store.put_bytes(data) == key
    assert store.read_bytes(key) == data


def test_interrupted_write_leaves_no_partial_blob_or_temp_file(
    store: FilesystemBlobStore, root: Path
) -> None:
    existing_key = store.put_bytes(b"existing")

    def failing_chunks() -> Iterator[bytes]:
        yield b"partial "
        raise RuntimeError("upload interrupted")

    with pytest.raises(RuntimeError, match="upload interrupted"):
        store.put_stream(failing_chunks())

    assert [path.name for path in _blob_files(root)] == [existing_key]
    assert _temp_files(root) == []
    assert store.read_bytes(existing_key) == b"existing"
    expected_partial = hashlib.sha256(b"partial ").hexdigest()
    assert store.exists(expected_partial) is False


def test_invalid_chunk_type_cleans_up_temp_file(store: FilesystemBlobStore, root: Path) -> None:
    chunks = cast(Iterable[bytes], [b"ok", "not bytes"])

    with pytest.raises(TypeError, match="bytes-like"):
        store.put_stream(chunks)

    assert _blob_files(root) == []
    assert _temp_files(root) == []


def test_blob_is_not_visible_until_write_completes(store: FilesystemBlobStore, root: Path) -> None:
    started = threading.Event()
    release = threading.Event()

    def slow_chunks() -> Iterator[bytes]:
        yield b"hello "
        started.set()
        release.wait(timeout=5)
        yield b"world"

    expected_key = hashlib.sha256(b"hello world").hexdigest()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(store.put_stream, slow_chunks())
        try:
            assert started.wait(timeout=5)
            assert store.exists(expected_key) is False
            with pytest.raises(BlobNotFoundError):
                store.read_bytes(expected_key)
            assert _blob_files(root) == []
        finally:
            release.set()
        key = future.result(timeout=5)

    assert key == expected_key
    assert store.read_bytes(key) == b"hello world"
    assert _temp_files(root) == []


def test_concurrent_writes_of_same_content_produce_one_blob(
    store: FilesystemBlobStore, root: Path
) -> None:
    payload = b"concurrent content " * 1024
    expected_key = hashlib.sha256(payload).hexdigest()
    workers = 8
    barrier = threading.Barrier(workers)

    def write(_: int) -> str:
        barrier.wait(timeout=5)

        def chunks() -> Iterator[bytes]:
            for offset in range(0, len(payload), 1024):
                yield payload[offset : offset + 1024]

        return store.put_stream(chunks())

    with ThreadPoolExecutor(max_workers=workers) as pool:
        keys = list(pool.map(write, range(workers)))

    assert keys == [expected_key] * workers
    assert _blob_files(root) == [root / expected_key[:2] / expected_key[2:4] / expected_key]
    assert _temp_files(root) == []
    assert store.read_bytes(expected_key) == payload


def test_concurrent_writes_of_different_content_keep_all_blobs(
    store: FilesystemBlobStore, root: Path
) -> None:
    payloads = [f"payload-{index}".encode() for index in range(12)]
    workers = 6
    keys: list[str] = []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(payloads), workers):
            batch = payloads[start : start + workers]
            barrier = threading.Barrier(len(batch))

            def write(payload: bytes, barrier: threading.Barrier = barrier) -> str:
                barrier.wait(timeout=5)
                return store.put_stream([payload[:3], payload[3:]])

            keys.extend(pool.map(write, batch))

    assert keys == [hashlib.sha256(payload).hexdigest() for payload in payloads]
    assert len(_blob_files(root)) == len(payloads)
    for payload, key in zip(payloads, keys, strict=True):
        assert store.read_bytes(key) == payload
    assert _temp_files(root) == []


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        ".",
        "..",
        "../secret",
        "../../etc/passwd",
        "0" * 63,
        "0" * 65,
        "A" * 64,
        "g" * 64,
        "0" * 31 + "/" + "0" * 32,
        "0" * 32 + "/" + "0" * 32,
        "0" * 30 + "/../" + "0" * 28,
        "0" * 64 + "\x00",
        " " + "0" * 64,
        "0" * 64 + " ",
    ],
)
def test_invalid_keys_are_rejected_before_path_resolution(
    store: FilesystemBlobStore, tmp_path: Path, bad_key: str
) -> None:
    secret = tmp_path / "secret"
    secret.write_bytes(b"sentinel")

    with pytest.raises(InvalidBlobKeyError) as exc_info:
        validate_blob_key(bad_key)
    assert isinstance(exc_info.value, BlobStoreError)
    assert isinstance(exc_info.value, ValueError)

    for operation in (
        lambda: store.exists(bad_key),
        lambda: store.open(bad_key),
        lambda: store.stream(bad_key),
        lambda: store.read_bytes(bad_key),
        lambda: store.delete(bad_key),
    ):
        with pytest.raises(InvalidBlobKeyError):
            operation()

    assert secret.read_bytes() == b"sentinel"


def test_validate_blob_key_rejects_non_string_values() -> None:
    with pytest.raises(InvalidBlobKeyError):
        validate_blob_key(cast(str, None))


def test_validate_blob_key_accepts_lowercase_sha256() -> None:
    assert validate_blob_key(VALID_KEY) == VALID_KEY
