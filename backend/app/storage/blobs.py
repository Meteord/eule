"""Content-addressed blob storage behind a small interface (ADR 0011, ADR 0019).

Keys are lowercase SHA-256 hex digests of the content. The filesystem
implementation shards keys into two two-character directory levels and stages
writes in a temporary file under the blob root before replacing the final path
atomically. Callers never pass or receive filesystem paths.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, BinaryIO, Protocol, runtime_checkable

DEFAULT_READ_CHUNK_SIZE = 64 * 1024
_VERIFY_CHUNK_SIZE = 1024 * 1024
_KEY_PATTERN = re.compile(r"\A[0-9a-f]{64}\Z")


class BlobStoreError(Exception):
    """Base class for blob store failures."""

    def __init__(
        self,
        message: str,
        *,
        key: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.key = key
        self.details = dict(details or {})
        if key is not None and "key" not in self.details:
            self.details["key"] = key
        super().__init__(message)


class InvalidBlobKeyError(BlobStoreError, ValueError):
    """Raised when a blob key is not a full lowercase SHA-256 hex digest."""

    def __init__(self, key: object) -> None:
        super().__init__(
            f"Invalid blob key: {key!r}",
            key=str(key),
            details={"invalid_key": repr(key)},
        )


class BlobNotFoundError(BlobStoreError, LookupError):
    """Raised when a key has no stored blob."""

    def __init__(self, key: str) -> None:
        super().__init__(f"Blob not found: {key}", key=key)


class BlobCorruptError(BlobStoreError, RuntimeError):
    """Raised when stored content does not match its content-addressed key."""

    def __init__(self, key: str, *, actual_digest: str | None = None) -> None:
        details: dict[str, Any] = {}
        if actual_digest is not None:
            details["actual_sha256"] = actual_digest
        super().__init__(
            f"Blob content does not match key: {key}",
            key=key,
            details=details,
        )
        self.actual_digest = actual_digest


def validate_blob_key(key: str) -> str:
    """Validate a content key before any path is constructed."""

    if not isinstance(key, str) or _KEY_PATTERN.fullmatch(key) is None:
        raise InvalidBlobKeyError(key)
    return key


@runtime_checkable
class BlobStore(Protocol):
    """Storage interface for immutable content-addressed binary blobs."""

    def put_bytes(self, data: bytes) -> str:
        """Store ``data`` and return its SHA-256 key."""
        ...

    def put_stream(self, chunks: Iterable[bytes]) -> str:
        """Consume a byte-chunk stream, store it and return its SHA-256 key."""
        ...

    def open(self, key: str) -> BinaryIO:
        """Open a verified blob for streaming reads; the caller must close it."""
        ...

    def stream(self, key: str, *, chunk_size: int = DEFAULT_READ_CHUNK_SIZE) -> Iterator[bytes]:
        """Yield a verified blob's content in chunks of at most ``chunk_size``."""
        ...

    def read_bytes(self, key: str) -> bytes:
        """Read a whole blob into memory (for small blobs such as figure crops)."""
        ...

    def exists(self, key: str) -> bool:
        """Return whether a blob is stored for ``key``."""
        ...

    def delete(self, key: str) -> None:
        """Delete a blob if present."""
        ...


class FilesystemBlobStore:
    """Filesystem implementation of :class:`BlobStore` (ADR 0011).

    Blobs live under ``root`` at ``<key[:2]>/<key[2:4]>/<key>``. Writes are
    streamed to a unique temporary file under ``root`` (the same filesystem as
    every shard), fsynced and atomically renamed to the final path. Identical
    content hashes to the same key and replaces the same immutable blob, so
    duplicate and concurrent writes leave exactly one complete file.
    """

    def __init__(self, root: Path) -> None:
        self._root = Path(root)

    def put_bytes(self, data: bytes) -> str:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("Blob content must be bytes-like")
        return self.put_stream((bytes(data),))

    def put_stream(self, chunks: Iterable[bytes]) -> str:
        self._root.mkdir(parents=True, exist_ok=True)
        file_descriptor, temporary_name = tempfile.mkstemp(prefix=".tmp-", dir=self._root)
        temporary_path = Path(temporary_name)
        digest = hashlib.sha256()
        try:
            with os.fdopen(file_descriptor, "wb") as handle:
                for chunk in chunks:
                    if not isinstance(chunk, (bytes, bytearray, memoryview)):
                        raise TypeError("Blob chunks must be bytes-like")
                    if not chunk:
                        continue
                    digest.update(chunk)
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            key = digest.hexdigest()
            destination = self._path_for(key)
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(temporary_path, destination)
        except BaseException:
            temporary_path.unlink(missing_ok=True)
            raise
        return key

    def open(self, key: str) -> BinaryIO:
        path = self._path_for(key)
        try:
            handle = path.open("rb")
        except FileNotFoundError as exc:
            raise BlobNotFoundError(key) from exc
        try:
            digest = hashlib.sha256()
            while chunk := handle.read(_VERIFY_CHUNK_SIZE):
                digest.update(chunk)
            actual_digest = digest.hexdigest()
            if actual_digest != key:
                raise BlobCorruptError(key, actual_digest=actual_digest)
            handle.seek(0)
        except BaseException:
            handle.close()
            raise
        return handle

    def stream(self, key: str, *, chunk_size: int = DEFAULT_READ_CHUNK_SIZE) -> Iterator[bytes]:
        if not isinstance(chunk_size, int) or isinstance(chunk_size, bool) or chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer")
        handle = self.open(key)

        def _iter_chunks() -> Iterator[bytes]:
            try:
                while chunk := handle.read(chunk_size):
                    yield chunk
            finally:
                handle.close()

        return _iter_chunks()

    def read_bytes(self, key: str) -> bytes:
        with self.open(key) as handle:
            return handle.read()

    def exists(self, key: str) -> bool:
        path = self._path_for(key)
        return path.is_file()

    def delete(self, key: str) -> None:
        path = self._path_for(key)
        try:
            path.unlink()
        except FileNotFoundError:
            return

    def _path_for(self, key: str) -> Path:
        validate_blob_key(key)
        return self._root / key[:2] / key[2:4] / key
