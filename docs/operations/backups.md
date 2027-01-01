---
title: Backups
description: What to back up for Eule and how to restore it.
---

# Backups

Eule keeps state in its dependency services plus its configuration. Back them up together:

| What                                | Where                                     | Notes                                                                                  |
| ----------------------------------- | ----------------------------------------- | -------------------------------------------------------------------------------------- |
| Neo4j database                      | `neo4j_data` volume in the compose stack  | The system of record: papers, sections, figures, notes, categories, ratings, citations |
| Blob store (S3 backend)             | `rustfs_data` volume in the compose stack | PDFs and figure crops, content-addressed by SHA-256 (ADR 0019)                         |
| Blob directory (filesystem backend) | `EULE_BLOB_DIR` (default `var/blobs`)     | Only when `EULE_BLOB_BACKEND=filesystem`; same content-addressed blobs                 |
| Configuration and secrets           | root `.env`                               | Contains passwords and API keys; store securely, never in the repo                     |

`EULE_QUEUE_DB_PATH` (the SQLite queue/job database; on the `eule_data` named volume in the compose stack) is **not** a system of record. It holds Huey queue tasks and operational job records; losing it loses queued work and job history, but graph data remains intact. Recovery (`recover_pending_ingestion`) re-enqueues papers whose graph status is still pending and recovers active jobs without touching Neo4j data. Do not back it up expecting to restore job history; restart the worker and API on a clean database instead.

## Taking a backup

1. Dump the Neo4j database with `neo4j-admin database dump` inside the `neo4j` service, writing the dump to a path in the container, then copy it out (for example with `podman cp`). The service must be stopped or the dump taken from a consistent state; for a small local database, stopping the stack first is the simplest safe option.
2. Back up the blobs to the same backup location:
    - **S3 backend (default local stack):** stop the `rustfs` service, then export the `rustfs_data` named volume (find its compose-prefixed name with `podman volume ls` and export it with `podman volume export <volume> --output rustfs-data.tar`). Alternatively copy `/data` out of a stopped `rustfs` container with `podman cp`. Never use the RustFS console/API for a live inconsistent copy.
    - **Filesystem backend:** copy the blob directory (`EULE_BLOB_DIR`) with the normal filesystem tools.
3. Keep the dump and blob backup together as one backup set, and keep `.env` separately and securely. Blobs in the S3 bucket are referenced by content keys in Neo4j, so restore both from the same point in time.

Blobs are immutable and content-addressed: identical content is stored once and changes produce new keys. The graph and blob store are not written transactionally — a backup taken while the worker is running can contain blobs that no node references (harmless), so stop writes or accept that and clean orphans later. See [ADR 0019](../adr/0019-s3-compatible-blob-storage.md); ADR 0011's filesystem layout remains the contract for the filesystem backend.

## Restoring

1. Start the Neo4j container and load the dump with `neo4j-admin database load` into an empty database.
2. Restore the matching blob store before relying on blob references:
    - **S3 backend:** recreate/empty the `rustfs_data` volume and import the saved archive with `podman volume import <volume> rustfs-data.tar` while the stack is stopped, then start RustFS and confirm the bucket exists (the one-shot `rustfs-init` service creates it idempotently if needed). The keys in the graph are content hashes, not object paths, so restored objects are found by the S3 backend automatically.
    - **Filesystem backend:** restore the blob directory to the same path configured in `EULE_BLOB_DIR`; paths are resolved by the blob store.
3. Restore `.env` with the same Neo4j password, RustFS/S3 credentials and provider keys.

Backup automation is still a follow-up topic ([Architecture §10](../architecture.md#10-open-questions--follow-up-issues)).
