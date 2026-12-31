# 0019. S3-compatible blob storage with RustFS in the local stack

- Status: Accepted
- Date: 2026-12-31
- Supersedes: [ADR 0011](0011-blob-storage.md)
- Amends: [ADR 0014](0014-local-only-deployment-with-podman.md)

## Context

ADR 0011 put blobs in a local filesystem directory behind the `BlobStore` interface and left S3 for later. Blob storage should now be S3-compatible in the local stack so PDFs and figure crops are not tied to one host path, callers stay unchanged, and the same `BlobStore` implementation can later target AWS S3, Cloudflare R2 or another S3-compatible endpoint.

MinIO was the initial candidate for the local S3 service, but its community images are no longer publicly distributed (the community repository was archived and the Docker/Quay images withdrawn in early 2026). The local stack therefore uses **RustFS** (Apache-2.0, single container, S3-compatible API) instead.

## Decision

- **Keep the `BlobStore` contract and content addressing.** Keys remain the lowercase SHA-256 hex digest of the content; blobs are immutable and deduplicated, nodes reference keys only, and callers never see filesystem paths or S3 object coordinates. No caller changes.
- **Add `S3BlobStore`.** It uses boto3 with path-style addressing, a configurable endpoint URL, bucket, region and credentials, and is provider-neutral across S3-compatible services. It preserves streaming writes, idempotent duplicate writes, media-type metadata (`application/octet-stream` plus a `sha256` metadata entry), and typed missing/corrupt errors. Missing buckets and transport/API failures surface as `BlobStoreError` rather than a false not-found result.
- **Bound memory with a temporary spool.** S3 needs the object key before upload and our contract verifies content before exposing a stream, so writes hash chunks into a `SpooledTemporaryFile` (8 MiB in memory, then disk) before an `upload_fileobj` multipart-capable upload, and reads stream the object into the same bounded spool while hashing before returning/streaming it. Large PDFs never load fully into memory; peak temporary disk usage is one object, which is cleared after the operation. Uploads always PUT the same key so re-storing content repairs a corrupt object and leaves one object per digest.
- **Select the backend with configuration.** `EULE_BLOB_BACKEND` is `s3` or `filesystem` (code default `filesystem` for tests/offline use; `.env.example` and the local stack select `s3`). S3 settings (`EULE_BLOB_S3_ENDPOINT_URL`, `EULE_BLOB_S3_BUCKET`, `EULE_BLOB_S3_REGION`, `EULE_BLOB_S3_ACCESS_KEY`, `EULE_BLOB_S3_SECRET_KEY`) are validated at startup with clear errors when missing or invalid. The filesystem implementation remains supported and is still covered by the shared contract tests.
- **Local stack uses pinned RustFS and a one-shot init service.** `infra/compose.yaml` runs `rustfs` (`docker.io/rustfs/rustfs:1.1.0`) on `127.0.0.1:9000` (S3 API) and `127.0.0.1:9001` (console), with the `rustfs_data` named volume, a `/health/ready` healthcheck and env-driven credentials. `rustfs-init` (`docker.io/amazon/aws-cli:2.44.11`) waits for the healthcheck and creates the env-configured bucket idempotently via `head-bucket`/`create-bucket` against the internal endpoint. All ports bind to localhost.
- **Backups include the blob store.** With the S3 backend, back up the RustFS data volume together with the Neo4j dump; with the filesystem backend, copy `EULE_BLOB_DIR`. Restore the matching blob store before relying on graph blob references.

## Consequences

- Local development gains a third dependency container plus a one-shot init container; a fresh `podman compose up -d` creates the bucket without manual console steps.
- Blob storage is now independent of the host filesystem for the S3 backend and can be pointed at any S3-compatible endpoint by configuration. Cross-region replication, migration from an existing filesystem store and garbage collection remain out of scope/follow-ups.
- The spool trades bounded temporary disk I/O for bounded memory on large PDFs; streaming verification reads an object before exposing it, so first-byte latency includes hashing.
- The S3 backend does not use versioning; the same key is overwritten idempotently, and application-level immutability still comes from content addressing.
- RustFS replaces MinIO for the local stack; commands and docs use Podman only. ADR 0011's filesystem-first choice is superseded, while its interface and content-addressed immutable contract remain in force.
