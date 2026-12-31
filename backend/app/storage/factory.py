"""Build the configured blob store implementation (ADR 0019)."""

from __future__ import annotations

from app.core.config import Settings
from app.storage.blobs import BlobStore, FilesystemBlobStore
from app.storage.s3 import S3BlobStore, S3Client, create_s3_client


def create_blob_store(
    settings: Settings,
    *,
    s3_client: S3Client | None = None,
) -> BlobStore:
    """Return the blob store selected by ``settings.blob_backend``."""

    if settings.blob_backend == "filesystem":
        return FilesystemBlobStore(settings.blob_dir)

    endpoint_url = settings.blob_s3_endpoint_url
    bucket = settings.blob_s3_bucket
    access_key = settings.blob_s3_access_key
    secret_key = settings.blob_s3_secret_key
    if endpoint_url is None or bucket is None or access_key is None or secret_key is None:
        raise ValueError(
            "S3 blob backend requires EULE_BLOB_S3_ENDPOINT_URL, EULE_BLOB_S3_BUCKET, "
            "EULE_BLOB_S3_ACCESS_KEY and EULE_BLOB_S3_SECRET_KEY"
        )

    client = s3_client or create_s3_client(
        endpoint_url=endpoint_url,
        region=settings.blob_s3_region,
        access_key=access_key.get_secret_value(),
        secret_key=secret_key.get_secret_value(),
    )
    return S3BlobStore(bucket=bucket, client=client)
