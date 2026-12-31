# 0011. Blob storage on the filesystem behind an interface

- Status: Superseded by [ADR 0019](0019-s3-compatible-blob-storage.md)
- Date: 2026-12-31

## Context

PDFs and extracted figure crops are binary files, sometimes large, and must be stored next to their graph metadata. First iteration runs on one local machine; a cloud deployment later might use object storage. PDFs can be large (tens of MB) and identical PDFs may be uploaded or fetched more than once.

## Decision

- Binary content is stored in a **filesystem directory** (`EULE_BLOB_DIR`) through a small `BlobStore` interface: put bytes → key, open/stream by key, exists, delete. Nothing outside the storage module knows paths.
- Keys are **content-addressed**: SHA-256 of the content (stored with a short path prefix for filesystem friendliness). Nodes reference keys only: `Paper.pdf_blob`, `Figure.image_blob`.
- Blobs are **immutable**; changing content produces a new key. Deduplication is automatic (same bytes → same key).
- The blob directory is on a local volume shared by API and worker (later: a shared volume or S3-compatible bucket).
- No garbage collection in the first iteration; an orphan-cleanup job is a follow-up.
- Backups copy the blob directory together with the Neo4j dump.

## Consequences

- Simple, fast, works offline; no extra service to run locally.
- Not shared across hosts without a shared filesystem; record (Neo4j) and blob (FS) are not transactionally consistent. Writes store the blob first and reference it after, so dangling blobs are possible but dangling references should not be; cleanup handles the former.
- Large PDFs are served through the API (streaming), not exposed as static files, so access rules (later auth) stay in one place.
- Switching to S3 later is a new `BlobStore` implementation and a migration of keys/paths; the interface keeps call sites unchanged.
