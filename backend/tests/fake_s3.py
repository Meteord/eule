"""In-memory S3 client double for blob store tests."""

from __future__ import annotations

import io
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, BinaryIO

from botocore.exceptions import ClientError


def client_error(
    operation: str,
    code: str,
    *,
    status: int = 400,
    message: str | None = None,
) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": message or code},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        operation,
    )


class FakeBody:
    def __init__(self, data: bytes, read_sizes: list[int]) -> None:
        self._stream = io.BytesIO(data)
        self._read_sizes = read_sizes
        self.closed = False

    def read(self, amount: int = -1) -> bytes:
        self._read_sizes.append(amount)
        return self._stream.read(amount)

    def close(self) -> None:
        self.closed = True
        self._stream.close()


@dataclass
class StoredObject:
    data: bytes
    content_type: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass
class UploadRecord:
    bucket: str
    key: str
    extra_args: dict[str, Any]
    spool_max_size: int | None
    spool_rolled: bool | None
    read_sizes: list[int]


class FakeS3Client:
    """Small stateful S3 double implementing the subset used by S3BlobStore."""

    def __init__(self, *, buckets: set[str] | None = None) -> None:
        self.buckets = set(buckets or {"eule-blobs"})
        self.objects: dict[str, dict[str, StoredObject]] = {bucket: {} for bucket in self.buckets}
        self.upload_calls: list[UploadRecord] = []
        self.head_calls: list[tuple[str, str]] = []
        self.get_calls: list[tuple[str, str]] = []
        self.delete_calls: list[tuple[str, str]] = []
        self.body_read_sizes: list[int] = []
        self.delete_missing_raises = False
        self.fail_upload: Exception | None = None
        self.fail_head: Exception | None = None
        self.fail_get: Exception | None = None
        self.fail_delete: Exception | None = None

    @property
    def total_calls(self) -> int:
        return (
            len(self.upload_calls)
            + len(self.head_calls)
            + len(self.get_calls)
            + len(self.delete_calls)
        )

    def _require_bucket(self, bucket: str, operation: str) -> None:
        if bucket not in self.buckets:
            raise client_error(operation, "NoSuchBucket", status=404)

    def upload_fileobj(
        self,
        Fileobj: BinaryIO,
        Bucket: str,
        Key: str,
        ExtraArgs: Mapping[str, Any] | None = None,
    ) -> None:
        if self.fail_upload is not None:
            raise self.fail_upload
        self._require_bucket(Bucket, "PutObject")
        chunks: list[bytes] = []
        read_sizes: list[int] = []
        while True:
            chunk = Fileobj.read(64 * 1024)
            read_sizes.append(len(chunk))
            if not chunk:
                break
            chunks.append(chunk)
        extra = dict(ExtraArgs or {})
        metadata = {str(k): str(v) for k, v in dict(extra.get("Metadata", {})).items()}
        self.objects[Bucket][Key] = StoredObject(
            data=b"".join(chunks),
            content_type=extra.get("ContentType"),
            metadata=metadata,
        )
        self.upload_calls.append(
            UploadRecord(
                bucket=Bucket,
                key=Key,
                extra_args=extra,
                spool_max_size=getattr(Fileobj, "_max_size", None),
                spool_rolled=getattr(Fileobj, "_rolled", None),
                read_sizes=read_sizes,
            )
        )

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if self.fail_get is not None:
            raise self.fail_get
        self.get_calls.append((Bucket, Key))
        self._require_bucket(Bucket, "GetObject")
        stored = self.objects[Bucket].get(Key)
        if stored is None:
            raise client_error("GetObject", "NoSuchKey", status=404)
        return {
            "Body": FakeBody(stored.data, self.body_read_sizes),
            "ContentLength": len(stored.data),
            "ContentType": stored.content_type,
            "Metadata": dict(stored.metadata),
        }

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if self.fail_head is not None:
            raise self.fail_head
        self.head_calls.append((Bucket, Key))
        self._require_bucket(Bucket, "HeadObject")
        stored = self.objects[Bucket].get(Key)
        if stored is None:
            raise client_error("HeadObject", "404", status=404)
        return {
            "ContentLength": len(stored.data),
            "ContentType": stored.content_type,
            "Metadata": dict(stored.metadata),
        }

    def delete_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if self.fail_delete is not None:
            raise self.fail_delete
        self.delete_calls.append((Bucket, Key))
        self._require_bucket(Bucket, "DeleteObject")
        if Key not in self.objects[Bucket]:
            if self.delete_missing_raises:
                raise client_error("DeleteObject", "NoSuchKey", status=404)
            return {}
        del self.objects[Bucket][Key]
        return {}

    def corrupt(self, key: str, data: bytes, *, bucket: str = "eule-blobs") -> None:
        self.objects[bucket][key] = StoredObject(data=data)
