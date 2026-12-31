# 0007. Asynchronous ingestion via worker process and SQLite queue

- Status: Accepted
- Date: 2026-12-31

## Context

Ingesting a paper involves slow, failure-prone external steps: metadata lookups, PDF download, GROBID parsing (seconds), optional Mistral OCR (seconds to minutes), and embedding calls. These must not run inside an HTTP request. Jobs need retries, per-stage visibility and idempotency. The infrastructure should stay small: no Redis, Celery or RabbitMQ for two users on one machine.

## Decision

- A **separate worker process** consumes jobs from a queue and runs the ingestion pipeline (ADR 0008 / architecture §4). The API only validates the request, creates or finds the `Paper`, enqueues a job and returns `202`.
- The queue is **Huey with SQLite** file storage (`EULE_QUEUE_DB_PATH`). No additional service, no broker.
- The worker runs with low concurrency (2–4). Ingestion stages are separate, idempotent job steps: resolve, fetch, parse, structure, embed, finalize. A retry of a stage must be safe.
- **Status is visible:** `Paper.status` reflects the furthest stage reached, `Paper.ingest_error` holds the last error, and `GET /api/v1/jobs/{id}` exposes job state.
- **Idempotency rules:** re-ingest replaces the paper's derived subgraph (sections, chunks, figures, parsed citations) and reuses blobs by hash; notes, categories, ratings and manual metadata are never touched. Identical PDF content is stored once (ADR 0011).
- Backfill jobs (embedding new spaces, repairing missing vectors) use the same queue.

## Consequences

- SQLite serialises writers, which caps worker concurrency; fine at this scale. The queue file is a local path shared by API and worker (same machine).
- The queue is not a system of record; losing it only loses pending jobs, which can be re-enqueued from paper status.
- The API and worker share the same Python code base and dependency set; they are started as two processes (`fastapi dev` / `huey_consumer`) and later packaged in one image with different commands.
- No distributed workers, priorities or scheduled jobs beyond what Huey provides; revisit only if ingestion volume or multi-host deployment demands it.
