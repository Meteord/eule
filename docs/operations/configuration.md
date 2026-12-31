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

| Variable                                                                                                                | Purpose                                                                                                                                                                                                                      |
| ----------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `EULE_NEO4J_URI`, `EULE_NEO4J_USER`, `EULE_NEO4J_PASSWORD`                                                              | Neo4j connection (`bolt://localhost:7687` by default). The password is required by `infra/compose.yaml`; compose refuses to start without it.                                                                                |
| `EULE_GROBID_URL`                                                                                                       | GROBID base URL (default `http://localhost:8070`); must be an http/https URL without credentials or query string                                                                                                             |
| `EULE_GROBID_TIMEOUT_SECONDS`, `EULE_GROBID_MAX_RESPONSE_BYTES`                                                         | Explicit GROBID full-text request timeout (default 60 seconds) and maximum accepted TEI response size (default 20 MiB); timeout, transport, HTTP and oversized-response failures become quality-gate fallback reasons        |
| `EULE_INGEST_MIN_TEXT_TOKENS`, `EULE_INGEST_MIN_PDF_TEXT_TOKENS`                                                        | Quality-gate thresholds in whitespace-delimited tokens: minimum parsed body text excluding abstract/references (default 500) and minimum locally extracted PDF text layer before GROBID is called (default 100)              |
| `EULE_MISTRAL_API_KEY`, `EULE_MISTRAL_OCR_MODEL`                                                                        | Mistral OCR fallback for scanned or hard PDFs ([ADR 0008](../adr/0008-pdf-extraction-pipeline.md)); optional, blank disables fallback and missing values fail clearly only when the quality gate requests it                 |
| `EULE_MISTRAL_API_URL`                                                                                                  | Mistral API base URL (default `https://api.mistral.ai`); OCR requests go to `/v1/ocr`                                                                                                                                        |
| `EULE_MISTRAL_OCR_TIMEOUT_SECONDS`, `EULE_MISTRAL_OCR_MAX_RESPONSE_BYTES`                                               | Per-page OCR request timeout (default 60 seconds) and maximum accepted response size (default 20 MiB)                                                                                                                        |
| `EULE_MISTRAL_OCR_MAX_RETRIES`, `EULE_MISTRAL_OCR_RETRY_BASE_DELAY_SECONDS`, `EULE_MISTRAL_OCR_MAX_RETRY_DELAY_SECONDS` | Bounded retries for OCR timeouts, transport errors, 429 rate limits and 5xx responses (default 3 retries, 1s base exponential backoff capped at 30s); `Retry-After` is honored up to the cap                                 |
| `EULE_MISTRAL_OCR_MAX_PAGES`, `EULE_OCR_RENDER_DPI`, `EULE_FIGURE_CROP_DPI`                                             | Page limit before rendering for OCR (default 100), page render DPI for OCR requests (default 150) and crop DPI for stored figure images (default 150)                                                                        |
| `EULE_EMBEDDING_SPACES`                                                                                                 | JSON registry of embedding spaces: name → `{provider, model, dims, modalities}` ([ADR 0009](../adr/0009-embedding-spaces-and-hybrid-retrieval.md))                                                                           |
| Provider-specific keys                                                                                                  | e.g. `EULE_VOYAGE_API_KEY`, `EULE_OPENAI_API_KEY` — whichever providers the registry names                                                                                                                                   |
| `EULE_BLOB_BACKEND`                                                                                                     | Blob storage backend: `s3` (stack-backed; default in `.env.example`) or `filesystem` (offline/tests; code default) ([ADR 0019](../adr/0019-s3-compatible-blob-storage.md))                                                   |
| `EULE_BLOB_S3_ENDPOINT_URL`, `EULE_BLOB_S3_BUCKET`                                                                      | S3-compatible endpoint URL (http/https, no path) and bucket name (3–63 lowercase letters, digits, dots or hyphens); required when `EULE_BLOB_BACKEND=s3`                                                                     |
| `EULE_BLOB_S3_REGION`, `EULE_BLOB_S3_ACCESS_KEY`, `EULE_BLOB_S3_SECRET_KEY`                                             | S3 region (default `us-east-1`) and credentials; credentials are required for `s3` and never logged                                                                                                                          |
| `EULE_BLOB_DIR`, `EULE_QUEUE_DB_PATH`                                                                                   | Filesystem blob directory (default `var/blobs`; relative paths resolve against the repository root) and SQLite queue/job database (`var/queue.db`)                                                                           |
| `EULE_JOB_*`                                                                                                            | Job retry and recovery tuning: `MAX_ATTEMPTS` (3), `RETRY_BASE_DELAY_SECONDS` (5), `RETRY_MAX_DELAY_SECONDS` (300), `ORPHAN_AGE_SECONDS` (300)                                                                               |
| `EULE_INGEST_MAX_PDF_BYTES`                                                                                             | Maximum accepted PDF size in bytes for uploads and URL downloads (default 50 MiB); larger requests fail with the error envelope or a permanent job failure                                                                   |
| `EULE_INGEST_DOWNLOAD_TIMEOUT_SECONDS`                                                                                  | Per-request timeout for source metadata lookups and PDF downloads (default 30 seconds)                                                                                                                                       |
| `EULE_INGEST_MAX_METADATA_BYTES`                                                                                        | Maximum metadata response size accepted from identifier APIs such as OpenAlex and arXiv (default 5 MiB)                                                                                                                      |
| `EULE_CHUNK_TARGET_TOKENS`, `EULE_CHUNK_OVERLAP_TOKENS`                                                                 | Structure-aware section chunking: target whitespace tokens per chunk (default 500) and overlap tokens carried into the next chunk within the same section (default 75); overlap must be non-negative and smaller than target |
| `EULE_RETRIEVAL_*`                                                                                                      | `top_k`, RRF `k` (default 60), per-source limits                                                                                                                                                                             |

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

## Ingestion intake and source resolution

`POST /api/v1/papers/ingest` accepts multipart PDF uploads and JSON `{"source": "url" | "identifier", "value": "..."}` requests. The API validates URLs/identifiers, streams uploads into the configured `BlobStore` with PDF-signature and size checks, creates or reuses the `Paper` through the identity normalization rules and enqueues one job per paper. Direct URL values are persisted in `Paper.external_ids.source_url`; identifiers are stored in their canonical `doi`, `arxiv_id` or `openalex_id` property.

Slow metadata lookups and downloads run in the worker. The OpenAlex adapter resolves DOI/OpenAlex metadata and open-access PDF URLs, the arXiv adapter resolves arXiv records, the URL adapter downloads direct PDF links, and the upload adapter reuses the stored blob. Downloads check the URL scheme, content type, PDF signature, timeout and maximum size while streaming into the blob store. Metadata updates use the automatic/manual field rules so manual corrections survive re-ingestion. If an identifier has no open-access PDF, the worker finalizes the paper as `ready` with metadata and no `pdf_blob` rather than failing it (issue #31 decision; no extra status is introduced).

## PDF parsing and quality gate

The parse stage lives in `backend/app/ingest/parsing/` and consumes a stored PDF blob through a parser-neutral `ParsedDocument` contract. GROBID is called with `EULE_GROBID_URL` at `/api/processFulltextDocument`, an explicit `EULE_GROBID_TIMEOUT_SECONDS` and a bounded response of `EULE_GROBID_MAX_RESPONSE_BYTES`. Before calling GROBID, the gate reads the PDF text layer locally with PyMuPDF; a missing layer returns `no_pdf_text_layer` without contacting GROBID. Malformed or incomplete TEI, HTTP errors, transport failures and timeouts are converted to typed fallback decisions (`timeout`, `transport_error`, `invalid_output`, `missing_body_text`, `short_body_text`, `pdf_unreadable`, `no_pdf_text_layer`). `EULE_INGEST_MIN_PDF_TEXT_TOKENS` gates the local text layer and `EULE_INGEST_MIN_TEXT_TOKENS` gates parsed body text excluding abstract and reference sections; both use whitespace-delimited token counts.

The Mistral OCR fallback is invoked only when the gate returns one of those fallback decisions. It renders each page with PyMuPDF (`EULE_OCR_RENDER_DPI`, bounded by `EULE_MISTRAL_OCR_MAX_PAGES`) and sends the page image to `EULE_MISTRAL_API_URL` + `/v1/ocr` using `EULE_MISTRAL_API_KEY` and `EULE_MISTRAL_OCR_MODEL` as a bearer token. Requests use `EULE_MISTRAL_OCR_TIMEOUT_SECONDS` and `EULE_MISTRAL_OCR_MAX_RESPONSE_BYTES`; timeouts, transport errors, HTTP 429 and 5xx responses retry with bounded exponential backoff, honoring `Retry-After` up to `EULE_MISTRAL_OCR_MAX_RETRY_DELAY_SECONDS`. Missing API key or model fails with `ParserConfigurationError` naming the missing `EULE_` variables only when fallback is actually required, so a configured primary path still parses. Document contents and API keys are never logged or included in error messages. OCR Markdown is split into sections by headings and falls back to paragraph windows when a page has no headings; provenance records `mistral_ocr` and the model, and no citation edges are invented.

After either parser path, the parser-neutral figure asset stage runs with PyMuPDF. It crops parser-supplied GROBID page coordinates, matches caption-only figure references to detected embedded-image/vector regions, or detects regions directly when a parser provides no figure hints. Crops are rendered as PNG at `EULE_FIGURE_CROP_DPI`, stored through the configured `BlobStore` with content-addressed SHA-256 keys, deduplicated within a parse, and ordered deterministically by page and position. Region text from the PDF text layer is stored as `ocr_text` when available. Graph writes for figures and sections belong to the later structure stage.

## Blob storage

PDFs and figure crops go through the `BlobStore` interface in `backend/app/storage/` ([ADR 0019](../adr/0019-s3-compatible-blob-storage.md), superseding the filesystem-first choice in [ADR 0011](../adr/0011-blob-storage.md)). `EULE_BLOB_BACKEND` selects the implementation:

- `s3` — `S3BlobStore` using boto3 with path-style addressing against any S3-compatible endpoint (the local stack runs RustFS; AWS S3, Cloudflare R2 or another compatible endpoint work by changing endpoint/bucket/region/credentials). Required settings: `EULE_BLOB_S3_ENDPOINT_URL`, `EULE_BLOB_S3_BUCKET`, `EULE_BLOB_S3_ACCESS_KEY`, `EULE_BLOB_S3_SECRET_KEY`; `EULE_BLOB_S3_REGION` defaults to `us-east-1`. Missing or blank required values fail startup with a list of the missing `EULE_` variables; malformed URLs, bucket names or a blank region are rejected by settings validation.
- `filesystem` — `FilesystemBlobStore` under `EULE_BLOB_DIR` (default `var/blobs` under the repository root; relative values including `./var/blobs` resolve against the repository root and `~` expands). Blank values are rejected. This is the code default for tests/offline use; `.env.example` and the local stack select `s3`.

Callers work only with content keys — the lowercase SHA-256 hex digest of the bytes — and never construct filesystem paths or S3 object coordinates. Blobs are immutable and deduplicated: storing identical bytes returns the same key and leaves one stored object. The S3 object key is exactly the 64-character digest, with `ContentType: application/octet-stream` and a `sha256` metadata entry; filesystem blobs are sharded by key prefix under the root.

Both implementations preserve the same behavior: writes stream chunks through a bounded temporary spool (8 MiB in memory before spilling to temporary disk) so large PDFs are hashed before an S3 multipart-capable upload without loading the file into memory; reads verify content against the key before streaming and raise typed not-found/corrupt errors; duplicate S3 writes overwrite the same immutable key idempotently, repairing corrupt content; deletes are idempotent. S3 missing-bucket and transport/API errors surface as `BlobStoreError`, not as missing blobs. Startup constructs the configured store on the API process (`app.state.blob_store`); the local stack's one-shot `rustfs-init` service creates the bucket, and the host API uses `http://localhost:9000` while compose services use `http://rustfs:9000` internally.

There is no automatic migration between backends or directories: copy existing objects to the new location/bucket before switching configuration. Changing `EULE_BLOB_DIR` only changes where the filesystem store reads and writes. See [Backups](./backups.md) for matching blob backup/restore with the graph.
