"""S3-compatible blob storage behind the :class:`BlobStore` interface (ADR 0019).

Objects are addressed by their lowercase SHA-256 content key, addressed with
path-style requests so local S3-compatible services (RustFS locally) and cloud
S3 endpoints behave the same. Writes and reads stage through a bounded
``SpooledTemporaryFile``: memory stays bounded at ``spool_max_size`` while large
PDFs spill to a temporary file, because the content key is only known after
hashing (upload) and the object must be verified before being exposed (read).
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, BinaryIO, Protocol, cast

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.storage.blobs import (
    DEFAULT_READ_CHUNK_SIZE,
    BlobCorruptError,
    BlobNotFoundError,
    BlobStoreError,
    validate_blob_key,
)

DEFAULT_SPOOL_MAX_SIZE = 8 * 1024 * 1024
BLOB_CONTENT_TYPE = "application/octet-stream"
_VERIFY_CHUNK_SIZE = 1024 * 1024


class S3ObjectBody(Protocol):
    """Minimal streaming body returned by ``get_object``."""

    def read(self, amount: int = ..., /) -> bytes: ...
    def close(self) -> None: ...


class S3Client(Protocol):
    """Subset of the boto3 S3 client used by :class:`S3BlobStore`."""

    def upload_fileobj(
        self,
        Fileobj: BinaryIO,
        Bucket: str,
        Key: str,
        ExtraArgs: Mapping[str, Any] | None = None,
    ) -> Any: ...

    def get_object(self, *, Bucket: str, Key: str) -> Mapping[str, Any]: ...

    def head_object(self, *, Bucket: str, Key: str) -> Mapping[str, Any]: ...

    def delete_object(self, *, Bucket: str, Key: str) -> Mapping[str, Any]: ...


def create_s3_client(
    *,
    endpoint_url: str,
    region: str,
    access_key: str,
    secret_key: str,
) -> S3Client:
    """Build a path-style S3 client for any S3-compatible endpoint."""

    client = boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name=region,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    return cast(S3Client, client)


def _is_not_found(exc: ClientError) -> bool:
    response = exc.response or {}
    error = response.get("Error", {})
    code = str(error.get("Code", ""))
    if code == "NoSuchBucket":
        return False
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in {"NoSuchKey", "NotFound", "404"} or status == 404


class S3BlobStore:
    """S3-compatible implementation of :class:`BlobStore` (ADR 0019).

    The object key is the lowercase SHA-256 hex digest of the content; no
    prefix or filesystem-style sharding leaks through the interface. Duplicate
    writes overwrite the same immutable key idempotently, so re-storing content
    repairs a corrupt object and leaves exactly one object per digest.
    """

    def __init__(
        self,
        *,
        bucket: str,
        client: S3Client,
        spool_max_size: int = DEFAULT_SPOOL_MAX_SIZE,
    ) -> None:
        bucket = bucket.strip()
        if not bucket:
            raise ValueError("bucket must not be empty")
        if (
            isinstance(spool_max_size, bool)
            or not isinstance(spool_max_size, int)
            or spool_max_size <= 0
        ):
            raise ValueError("spool_max_size must be a positive integer")
        self._bucket = bucket
        self._client = client
        self._spool_max_size = spool_max_size

    def put_bytes(self, data: bytes) -> str:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("Blob content must be bytes-like")
        return self.put_stream((bytes(data),))

    def put_stream(self, chunks: Iterable[bytes]) -> str:
        with self._new_spool() as spool:
            digest = hashlib.sha256()
            for chunk in chunks:
                if not isinstance(chunk, (bytes, bytearray, memoryview)):
                    raise TypeError("Blob chunks must be bytes-like")
                if not chunk:
                    continue
                digest.update(chunk)
                spool.write(chunk)
            key = digest.hexdigest()
            spool.seek(0)
            try:
                self._client.upload_fileobj(
                    spool,
                    self._bucket,
                    key,
                    ExtraArgs={
                        "ContentType": BLOB_CONTENT_TYPE,
                        "Metadata": {"sha256": key},
                    },
                )
            except (ClientError, BotoCoreError) as exc:
                raise self._store_error("upload", key, exc) from exc
        return key

    def open(self, key: str) -> BinaryIO:
        validate_blob_key(key)
        spool = self._new_spool()
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=key)
            body = cast(S3ObjectBody, response["Body"])
            digest = hashlib.sha256()
            try:
                while chunk := body.read(_VERIFY_CHUNK_SIZE):
                    digest.update(chunk)
                    spool.write(chunk)
            finally:
                body.close()
            actual_digest = digest.hexdigest()
            if actual_digest != key:
                raise BlobCorruptError(key, actual_digest=actual_digest)
            spool.seek(0)
            return spool
        except BaseException as exc:
            spool.close()
            if isinstance(exc, ClientError) and _is_not_found(exc):
                raise BlobNotFoundError(key) from exc
            if isinstance(exc, (ClientError, BotoCoreError)):
                raise self._store_error("read", key, exc) from exc
            raise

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
        validate_blob_key(key)
        try:
            self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as exc:
            if _is_not_found(exc):
                return False
            raise self._store_error("head", key, exc) from exc
        except BotoCoreError as exc:
            raise self._store_error("head", key, exc) from exc
        return True

    def delete(self, key: str) -> None:
        validate_blob_key(key)
        try:
            self._client.delete_object(Bucket=self._bucket, Key=key)
        except ClientError as exc:
            if _is_not_found(exc):
                return
            raise self._store_error("delete", key, exc) from exc
        except BotoCoreError as exc:
            raise self._store_error("delete", key, exc) from exc

    def _new_spool(self) -> BinaryIO:
        return cast(
            BinaryIO,
            tempfile.SpooledTemporaryFile(max_size=self._spool_max_size, mode="w+b"),
        )

    def _store_error(self, operation: str, key: str, exc: Exception) -> BlobStoreError:
        return BlobStoreError(
            f"Failed to {operation} blob {key} in bucket {self._bucket}: {exc}",
            key=key,
            details={"operation": operation, "bucket": self._bucket},
        )
