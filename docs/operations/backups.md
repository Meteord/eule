---
title: Backups
description: What to back up for Eule and how to restore it.
---

# Backups

Eule keeps state in two places plus its configuration. Back them up together:

| What                      | Where                                    | Notes                                                                                  |
| ------------------------- | ---------------------------------------- | -------------------------------------------------------------------------------------- |
| Neo4j database            | `neo4j_data` volume in the compose stack | The system of record: papers, sections, figures, notes, categories, ratings, citations |
| Blob directory            | `EULE_BLOB_DIR` (default `var/blobs`)    | PDFs and figure crops, content-addressed by SHA-256                                    |
| Configuration and secrets | root `.env`                              | Contains passwords and API keys; store securely, never in the repo                     |

`EULE_QUEUE_DB_PATH` (the SQLite queue/job database) is **not** a system of record. It holds Huey queue tasks and operational job records; losing it loses queued work and job history, but graph data remains intact. Recovery (`recover_pending_ingestion`) re-enqueues papers whose graph status is still pending and recovers active jobs without touching Neo4j data. Do not back it up expecting to restore job history; restart the worker and API on a clean database instead.

## Taking a backup

1. Dump the Neo4j database with `neo4j-admin database dump` inside the `neo4j` service, writing the dump to a path in the container, then copy it out (for example with `podman cp`). The service must be stopped or the dump taken from a consistent state; for a small local database, stopping the stack first is the simplest safe option.
2. Copy the blob directory (`EULE_BLOB_DIR`) to the same backup location.
3. Keep the dump and blob copy together as one backup set, and keep `.env` separately and securely.

Blobs are immutable and content-addressed: identical content is stored once, and changes produce new keys. The graph and the blob directory are not written transactionally — a backup taken while the worker is running can contain blobs that no node references (harmless), so stop writes or accept that and clean orphans later. See [ADR 0011](../adr/0011-blob-storage.md).

## Restoring

1. Start the Neo4j container and load the dump with `neo4j-admin database load` into an empty database.
2. Restore the blob directory to the same path configured in `EULE_BLOB_DIR` (the keys in the graph are content hashes; paths are resolved by the blob store).
3. Restore `.env` with the same Neo4j password and provider keys.

Backup automation is still a follow-up topic ([Architecture §10](../architecture.md#10-open-questions--follow-up-issues)).
