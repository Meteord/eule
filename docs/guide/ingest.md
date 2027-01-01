---
title: Adding papers
description: Ingest papers from PDFs, URLs or identifiers and follow their progress.
---

# Adding papers

Papers enter Eule through the ingestion endpoint:

- `POST /api/v1/papers/ingest` — multipart PDF upload, or JSON `{ "source": "...", "value": "..." }`; reports `outcome: created | continued`
- `POST /api/v1/papers/{id}/ingest` — ingest a source into an existing `stub` or `failed` paper ([Papers](./papers.md#ingesting-a-source-into-an-existing-stub))
- `POST /api/v1/papers/{id}/reingest` — retry or refresh an existing paper
- `GET /api/v1/jobs/{id}` — job status and error

The request returns `202` with the paper id and its current status; extraction never runs inside the HTTP request. Generic intake reports whether it created a paper or continued an existing one through an exact identifier match. `POST /api/v1/papers/{id}/reingest` reuses the paper's active job if one exists; otherwise it sets the paper to `queued` (clearing `ingest_error`), queues a fresh run and returns `202` with `{paper_id, job_id, status}`. A missing paper returns the standard `404` error envelope. Targeted intake stores its source as a pending request on the paper and rejects active jobs with the active `job_id`; see [Papers](./papers.md#ingesting-a-source-into-an-existing-stub).

The `/ingest` page in the SPA supports PDF upload (file picker or drag-and-drop with optional metadata), direct PDF URL and DOI/arXiv/OpenAlex identifier intake. It validates inputs client-side, renders server validation errors (`422`, `413` with the server's size limit, `409` conflicts) inline, and links a successful submission to the paper detail page while polling the job's stage, attempts and last error until it reaches a terminal state. Ready records without a PDF are badged **Metadata only** so metadata-only identifier records stay distinguishable from full papers. Failed and ready papers offer retry/re-ingest (ready papers ask for confirmation); re-ingestion replaces derived content while preserving notes, categories, ratings and manual metadata. A stub's detail page offers **Ingest this paper** and a failed paper's detail page offers **Change source**; both open the shared source dialog described in [Papers](./papers.md#ingesting-a-source-into-an-existing-stub). Eligible stub and failed rows in the References and Citations tabs offer the same action for the row's paper while keeping the current tab and page offset. The library list is filterable by status and year and paginated via the API. Job stage detail is tracked in the browser session from the job id returned by ingest/reingest; after a full page reload, active papers still update through the status list, while stage/attempt detail resumes on the next retry or submission.

## Sources

| Source       | Input                                                                                                                            |
| ------------ | -------------------------------------------------------------------------------------------------------------------------------- |
| `upload`     | A PDF file sent to the API                                                                                                       |
| `url`        | A direct link to a PDF                                                                                                           |
| `identifier` | A DOI, arXiv or OpenAlex ID; metadata is resolved via the corresponding APIs and the PDF fetched when an open-access copy exists |
| `zotero`     | Reserved for a later integration ([ADR 0012](../adr/0012-defer-zotero-integration.md))                                           |

## The pipeline

Each stage is a recorded job step; the paper's `status` reflects the furthest stage reached: `queued` → `fetching` → `parsing` (parse and structure) → `embedding` → `ready`, with `failed` for permanent failures. Blobs are stored before graph references are written.

1. **Resolve** — determine identity, find or create the paper, merge metadata without overwriting non-empty fields with empty ones.
2. **Fetch** — download the PDF if needed and store it in the blob store keyed by SHA-256.
3. **Parse** — inspect the PDF text layer locally with PyMuPDF, then run [GROBID](https://github.com/kermitt2/grobid) through a parser-neutral document contract. If the PDF is unreadable or lacks a usable text layer, GROBID times out, errors or returns malformed/short output, the quality gate returns a typed fallback decision and the Mistral OCR fallback runs: pages are rendered locally and sent to Mistral, headings/paragraph windows become normalized sections, and no citation edges are invented on this path. Missing OCR key/model fails clearly only when fallback is actually needed. PyMuPDF also handles the shared figure-asset stage on both paths, cropping GROBID coordinates or detected figure regions and storing content-addressed PNG crops in the blob store. Parsing thresholds, GROBID settings and Mistral OCR/figure settings are configuration ([Configuration](../operations/configuration.md)).
4. **Structure** — the parser-neutral document is mapped to the structure input: ordered authors, normalized section kinds and titles, figures with image blobs/OCR text, and chunks split within section boundaries on sentence/paragraph units with configurable target/overlap tokens. Chunk text stays clean and each chunk stores its token count and section-relative character span, so overlapping chunks reconstruct the section once. The citation resolver normalizes parsed reference identifiers, links exact matches to known papers (never fuzzy title matches), skips self-citations, collapses duplicate references and plans stubs for unresolved references. The derived structure writer then replaces the paper's authors, sections, chunks, figures, parsed citation edges and any planned citation stubs in one transaction. It matches existing sections by normalized `(kind, title)` plus occurrence and figures by `image_blob` hash then normalized label plus occurrence, so matching nodes keep their UUIDs; chunks are always replaced. Unmatched nodes with notes are removed only after moving those notes to the paper with `detached_from_*` context. Parsed citations never overwrite or duplicate manual edges, and stale cleanup removes only the paper's outgoing parsed edges.
5. **Embed** — compute vectors for every registered embedding space through the provider boundary: chunks with paper title + section context, paper title + abstract, note title + body, figure caption/OCR text and figure crops in image spaces. Each node stores `emb_<space>` and the producing model in `embedding_meta`; missing or stale vectors are repaired by the idempotent backfill job on the shared queue. Note writes embed best-effort without ever failing the save.
6. **Finalize** — mark the paper `ready`; citations already point at stable paper or stub identities, so later ingestion of a stub keeps its edges.

Metadata-only identifier records (no open-access PDF) skip fetch, parse and structure and finalize as `ready` with metadata and no `pdf_blob`. They can still be embedded through configured text spaces from their title and abstract.

Failures set `status = 'failed'` and `ingest_error`; the paper can be retried with re-ingest. The embed stage is the documented exception: if metadata and structure are already complete, a terminal embedding failure records the error on the job (`last_error`) but leaves the paper `ready`; the missing vectors are repaired by the embedding backfill job (`uv run python -m app.search.backfill`), not by failing the paper. Jobs are idempotent: re-ingesting replaces derived content and reuses blobs by content hash, while notes, categories, ratings, manual citations and manual metadata corrections stay untouched. Matching sections and figures keep their IDs so attached notes remain anchored; notes on sections or figures that disappear are moved to the paper with `detached_from_type`, `detached_from_id`, `detached_from_label` and `detached_from_snapshot` context ([ADR 0016](../adr/0016-reingest-preservation-and-stub-merge.md)). The structure write is atomic: invalid input or an error mid-write leaves the previous graph unchanged, including no newly planned citation stubs or edges.

## Jobs and retries

Each paper has at most one active ingestion job. Asking to ingest a paper while its job is still queued, running or waiting to retry returns that existing job instead of starting a second one. `GET /api/v1/jobs/{id}` returns the operational record: `id`, `paper_id`, `stage`, `state`, `attempt_count`, `max_attempts`, timestamps (`created_at`, `updated_at`, `started_at`, `finished_at`, `next_attempt_at`) and `last_error`. Job state lives in the SQLite queue database, not in Neo4j ([ADR 0007](../adr/0007-async-ingestion-worker-and-queue.md)).

- Transient failures (temporary upstream/network problems) retry with bounded exponential backoff within the same job; `state` is `retrying` and `next_attempt_at` shows when the next attempt is due. Retries re-run the idempotent stages in order (so OCR may run again); the paper stays at the furthest pending status reached with the error visible in `ingest_error` until a retry succeeds.
- Permanent failures stop immediately with `state = 'failed'` and the error recorded in `last_error`, and set the paper to `failed` with `ingest_error` — except a terminal embedding failure after successful structure, where the job records the error but the paper remains `ready` and the embedding backfill repairs missing vectors.
- If the worker process crashes while a job is running, recovery resets the orphaned job and re-enqueues papers left in a pending status. Losing the queue database only requires re-enqueueing incomplete papers; graph data is untouched.

## Good to know

- Scanned or unusual PDFs take the Mistral OCR fallback; that sends the rendered pages to the Mistral API. Normal papers stay local at GROBID.
- Citation edges are only extracted on the GROBID path for now. OCR-parsed papers get them once an LLM reference extractor is added.
- Unresolved references become stub papers (`status = 'stub'`) with available metadata and a deterministic reference key, so re-ingestion links to the same stub instead of duplicating it. Only exact identifier matches link automatically; matching a stub to an existing paper is an explicit maintenance merge, never automatic and fuzzy candidates are suggestions only ([Papers](./papers.md#identity-and-duplicates)).
- Parsing details are in [ADR 0008](../adr/0008-pdf-extraction-pipeline.md); storage layout is in [Operations → Local stack](../operations/local-stack.md).
