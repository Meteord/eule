"""Blob storage module (ADR 0011, ADR 0019).

Callers interact only with content keys and the :class:`BlobStore` interface;
filesystem paths stay private to the filesystem implementation, and S3 object
coordinates stay private to the S3 implementation.
"""

from app.storage.blobs import (
    DEFAULT_READ_CHUNK_SIZE,
    BlobCorruptError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreError,
    FilesystemBlobStore,
    InvalidBlobKeyError,
    validate_blob_key,
)
from app.storage.factory import create_blob_store
from app.storage.s3 import (
    BLOB_CONTENT_TYPE,
    DEFAULT_SPOOL_MAX_SIZE,
    S3BlobStore,
    S3Client,
    create_s3_client,
)

__all__ = [
    "DEFAULT_READ_CHUNK_SIZE",
    "BlobCorruptError",
    "BlobNotFoundError",
    "BlobStore",
    "BLOB_CONTENT_TYPE",
    "DEFAULT_SPOOL_MAX_SIZE",
    "BlobStoreError",
    "FilesystemBlobStore",
    "InvalidBlobKeyError",
    "S3BlobStore",
    "S3Client",
    "create_blob_store",
    "create_s3_client",
    "validate_blob_key",
]
