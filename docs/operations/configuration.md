---
title: Configuration
description: Environment variables, the root .env file and secrets.
---

# Configuration

Eule is configured through environment variables with the `EULE_` prefix. They are documented in [`.env.example`](https://github.com/Meteord/eule/blob/main/.env.example) at the repository root; copy it to `.env` (untracked) and fill in your values.

```bash
cp .env.example .env
```

- Compose reads the same root `.env` via `--env-file .env`.
- The backend loads the variables in `backend/app/core/config.py` with pydantic-settings.
- **Never commit `.env` or API keys.** The repo runs detect-secrets on every commit and gitleaks over history in CI.

## Reference

| Variable                                                   | Purpose                                                                                                                                                      |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `EULE_NEO4J_URI`, `EULE_NEO4J_USER`, `EULE_NEO4J_PASSWORD` | Neo4j connection (`bolt://localhost:7687` by default). The password is required by `infra/compose.yaml`; compose refuses to start without it.                |
| `EULE_GROBID_URL`                                          | GROBID base URL (default `http://localhost:8070`)                                                                                                            |
| `EULE_MISTRAL_API_KEY`, `EULE_MISTRAL_OCR_MODEL`           | Mistral OCR fallback for scanned or hard PDFs ([ADR 0008](../adr/0008-pdf-extraction-pipeline.md))                                                           |
| `EULE_EMBEDDING_SPACES`                                    | JSON registry of embedding spaces: name → `{provider, model, dims, modalities}` ([ADR 0009](../adr/0009-embedding-spaces-and-hybrid-retrieval.md))           |
| Provider-specific keys                                     | e.g. `EULE_VOYAGE_API_KEY`, `EULE_OPENAI_API_KEY` — whichever providers the registry names                                                                   |
| `EULE_BLOB_DIR`, `EULE_QUEUE_DB_PATH`                      | Local storage paths: blob directory (default `var/blobs`; relative paths resolve against the repository root) and SQLite queue/job database (`var/queue.db`) |
| `EULE_JOB_*`                                               | Job retry and recovery tuning: `MAX_ATTEMPTS` (3), `RETRY_BASE_DELAY_SECONDS` (5), `RETRY_MAX_DELAY_SECONDS` (300), `ORPHAN_AGE_SECONDS` (300)               |
| `EULE_INGEST_*`                                            | Quality-gate thresholds and chunk size/overlap defaults                                                                                                      |
| `EULE_RETRIEVAL_*`                                         | `top_k`, RRF `k` (default 60), per-source limits                                                                                                             |

## Embedding spaces

`EULE_EMBEDDING_SPACES` is a JSON object that declares named vector spaces. Each entry needs a `provider`, `model`, `dims` and `modalities`. Space names must be valid Cypher identifier fragments because they become property and index names (`emb_<space>`, `vec_<label>_<space>`).

```json
{
    "text": { "provider": "...", "model": "...", "dims": 1024, "modalities": ["text"] },
    "image": { "provider": "...", "model": "...", "dims": 1024, "modalities": ["text", "image"] }
}
```

The first set consists of `text` (text → text) and `image` (multimodal, text and images in one space). The `image` space is optional: without an image-capable provider, figures are indexed and searched through caption and OCR text only. Changing models means registering a new space (e.g. `text_v2`), creating its index, running the backfill job and switching queries — never changing dimensions in place.

## Queue database and job runtime

`EULE_QUEUE_DB_PATH` is the SQLite file shared by the API and worker. It holds the Huey queue tables and the operational `ingest_jobs` table with each job's id, paper id, stage, state (`queued`, `running`, `retrying`, `succeeded`, `failed`), attempt count, timestamps and last error. Job state is deliberately kept out of Neo4j and is **not** a system of record ([ADR 0007](../adr/0007-async-ingestion-worker-and-queue.md)): losing this file only loses queued work and job history, while papers, notes and other graph data remain intact.

Both processes open short SQLite transactions with WAL mode and a busy timeout; the database enforces at most one active (non-terminal) ingestion job per paper with a partial unique index. Retrying a request while a job is active returns that job instead of creating a duplicate. Transient failures (`TransientJobError`, `TimeoutError`, `ConnectionError`) retry with exponential backoff up to `EULE_JOB_MAX_ATTEMPTS`; permanent failures (`PermanentJobError` and unknown errors) stop immediately with the error recorded. Recovery resets orphaned running jobs older than `EULE_JOB_ORPHAN_AGE_SECONDS` and re-enqueues papers left in a pending status (`queued`, `fetching`, `parsing`, `embedding`).

## Blob storage

`EULE_BLOB_DIR` is the root directory for PDFs and extracted figure crops ([ADR 0011](../adr/0011-blob-storage.md)). The default is `var/blobs` under the repository root; relative values (including `./var/blobs` in `.env.example`) resolve against the repository root, so the API and worker use the same location regardless of working directory. `~` is expanded; blank values are rejected.

The storage module (`backend/app/storage/`) implements the `BlobStore` interface and owns the directory layout. Callers work only with content keys — the lowercase SHA-256 hex digest of the bytes — and never construct filesystem paths. Files are sharded by key prefix under the root, written through a temporary file and atomically renamed, and verified against their key when read; missing and corrupt blobs raise typed errors. Blobs are immutable and deduplicated: storing identical bytes returns the same key and keeps one file. To switch directories, copy the existing directory to the new location first; changing `EULE_BLOB_DIR` only changes the root the store reads and writes.
