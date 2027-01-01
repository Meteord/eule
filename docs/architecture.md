# Eule — Architecture

Eule is a research assistant and research management system for a small team (one or two researchers). It keeps research papers and their metadata in a knowledge graph, extracts structured content (sections, figures, references), and makes it searchable through hybrid text and multimodal figure retrieval. Researchers add notes, annotations, ratings, categories and citation links on top.

This document is the entry point. Decisions with long-term consequences are recorded as ADRs in [`docs/adr/`](adr/index.md) and referenced from the relevant sections.

**Status:** foundation. The first iteration is local-only, unauthenticated and single-user. Topics deliberately left open are collected in [§10](#10-open-questions--follow-up-issues).

## 1. Scope

### First iteration

- Ingest papers through the API: PDF upload, direct URL, DOI/arXiv/OpenAlex identifier (metadata plus an open-access PDF where available).
- Ingest individual HTML web pages as mutable, URL-identified sources, and allow papers to cite web pages, including unfetched citation stubs (ADR 0026).
- Parse PDFs into structured content: GROBID first, Mistral OCR as fallback, PyMuPDF for figures and page assets.
- Knowledge graph in Neo4j: papers, authors, sections, chunks, figures, notes, categories, citation edges, ratings.
- Multi-space embeddings (text and multimodal image) with hybrid retrieval: Neo4j full-text plus vector search fused with Reciprocal Rank Fusion, including finding figures with text queries.
- Vue SPA: search, paper detail, note editor, categories, ingestion status.
- Local development: host processes (`uv`, `pnpm`) and a Podman compose stack for Neo4j, RustFS and GROBID.

### Deferred / out of scope for the first iteration

- Authentication, user management, roles, TLS.
- Zotero integration (source adapter interface only, ADR 0012).
- LLM features beyond the decided design: paper/section summaries and reranking. The LLM provider boundary, graph-aware retrieval and agentic Graph RAG are designed in ADR 0020–0022 and land after the retrieval baseline; evidence-gated claims and contradictions are ADR 0017–0018.
- Containerized API/worker deployment and cloud hosting.
- Graph visualization in the UI.
- Reference-list extraction on the Mistral OCR fallback path.

## 2. Containers and components

```mermaid
flowchart LR
    browser["Researcher browser"]
    web["Vue SPA<br/>Vite dev server"]
    api["FastAPI API"]
    worker["Ingestion worker"]
    neo4j[("Neo4j 5")]
    queue[("SQLite job queue")]
    blobs[("Blob store (RustFS / S3)<br/>PDFs, figure crops")]
    grobid["GROBID"]
    mistral["Mistral OCR API"]
    embed["Embedding provider API"]
    llm["LLM provider API"]

    browser --> web
    web -->|"/api proxy"| api
    api --> neo4j
    api --> blobs
    api -->|"enqueue"| queue
    api -->|"embed queries and notes"| embed
    api -->|"ask: tool-calling loop"| llm
    worker -->|"dequeue"| queue
    worker --> neo4j
    worker --> blobs
    worker --> grobid
    worker -->|"fallback"| mistral
    worker --> embed
```

| Component          | Location                                      | Responsibility                                                                                                                                                                                               |
| ------------------ | --------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `api`              | `backend/app/api/`                            | REST API. Reads and writes Neo4j, enqueues ingestion jobs, embeds queries and notes.                                                                                                                         |
| `worker`           | `backend/app/workers/`, `backend/app/ingest/` | Runs ingestion and embedding jobs: resolve, fetch, parse, structure, embed. Same code base as the API, separate process.                                                                                     |
| `storage`          | `backend/app/storage/`                        | `BlobStore` interface, filesystem and S3 implementations: SHA-256 content keys, streaming I/O with a bounded spool, typed missing/corrupt errors. Filesystem paths and S3 coordinates stay internal.         |
| `web`              | `frontend/`                                   | Vue 3 SPA (Vuetify 3): Vite dev server on the host, or static build served by Caddy in the `frontend` container with same-origin `/api` proxy (ADR 0025).                                                    |
| `neo4j`            | `infra/compose.yaml`                          | The only knowledge store, including full-text and vector indexes.                                                                                                                                            |
| `rustfs`           | `infra/compose.yaml`                          | Local S3-compatible object store (Apache-2.0) for blobs on the `rustfs_data` named volume; `rustfs-init` creates the configured bucket.                                                                      |
| `sqlite`           | file on a host path or `eule_data` volume     | Huey queue and operational ingestion job records (stage, state, attempts, timestamps, last error). Not a system of record.                                                                                   |
| `blobs`            | RustFS/S3 endpoint or local path (config)     | PDFs and extracted figure images, content-addressed by SHA-256 (ADR 0019).                                                                                                                                   |
| `grobid`           | `infra/compose.yaml`                          | Scholarly PDF → TEI XML: header, sections, references, figure captions.                                                                                                                                      |
| Mistral OCR        | external API                                  | Fallback text extraction for scanned or hard PDFs.                                                                                                                                                           |
| Embedding provider | external API                                  | Embeddings for all registered spaces through the registry/provider boundary; provider chosen in configuration (`openai_compatible` HTTP adapter is text-only; image-capable providers are pluggable).        |
| `llm`              | external API (config)                         | API-based chat/tool-calling models behind the provider boundary in `app/llm/` (ADR 0021), implemented with PydanticAI (ADR 0023): queries, tool calls, usage. Used by `/ask`; ingestion-time LLM jobs later. |

Local ports: SPA `5173` (Vite dev proxy or Caddy in the frontend container forwarding `/api` to the API), API `8000`, Neo4j `7687` (bolt) / `7474` (browser), GROBID `8070`, RustFS S3 API `9000` / console `9001`. Container ports are bound to `127.0.0.1` only; the API is unauthenticated and must stay local (ADR 0006, ADR 0014, ADR 0025).

## 3. Data model

Detailed node and relationship shapes and their rationale are in ADR 0004 (graph model) and ADR 0005 (notes and arguments).

```mermaid
flowchart LR
    Author["Author"] -->|"AUTHORED (position)"| Paper["Paper"]
    Paper -->|"HAS_SECTION (order)"| Section["Section"]
    Section -->|"HAS_CHUNK (order)"| Chunk["Chunk"]
    Paper -->|"HAS_FIGURE (order)"| Figure["Figure"]
    Paper -->|"CITES (source)"| Paper
    Paper -->|"IN_CATEGORY"| Category["Category"]
    Category -->|"SUBCATEGORY_OF"| Category
    Note["Note"] -->|"PART_OF"| Paper
    Note -->|"PART_OF"| Section
    Note -->|"PART_OF"| Figure
    Note -->|"PART_OF"| Note
    Note -->|"CITES (source)"| Paper
    Note -->|"SUPPORTS / CONTRADICTS / REFINES / RELATED_TO"| Note
    Note -->|"IN_CATEGORY"| Category
    User["User"] -->|"WROTE"| Note
    User -->|"RATED (relevance)"| Paper
    User -->|"RATED (relevance)"| Note
```

### Node labels

| Label      | Purpose                                                          | Key properties                                                                                                                                                                                                                                                                                     |
| ---------- | ---------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Paper`    | A publication. May be a stub for an unresolved citation.         | `id`, `title`, `abstract`, `year`, `venue`, `manual_fields`, `auto_title`, `auto_venue`, `auto_year`, `auto_abstract`, `doi`, `arxiv_id`, `openalex_id`, `zotero_key`, `external_ids`, `status`, `source`, `pdf_blob`, `pending_source`, `ingest_error`, `created_at`, `updated_at`, `emb_<space>` |
| `Author`   | Paper author.                                                    | `id`, `name`, `orcid`, `openalex_id`                                                                                                                                                                                                                                                               |
| `Section`  | Structural unit of a paper (abstract, introduction, methods, …). | `id`, `title`, `kind`, `order`                                                                                                                                                                                                                                                                     |
| `Chunk`    | Retrieval-sized passage inside exactly one section.              | `id`, `text`, `order`, `token_count`, `char_start`, `char_end`, `emb_<space>`                                                                                                                                                                                                                      |
| `Figure`   | Extracted figure or table image.                                 | `id`, `label`, `caption`, `ocr_text`, `page`, `bbox`, `image_blob`, `order`, `emb_<space>`                                                                                                                                                                                                         |
| `Note`     | Researcher (later also LLM) knowledge atom.                      | `id`, `kind`, `title`, `body`, `created_at`, `updated_at`, `emb_<space>`, optional detachment context `detached_from_type`, `detached_from_id`, `detached_from_label`, `detached_from_snapshot`                                                                                                    |
| `Category` | Topic in a hierarchical taxonomy (e.g. "model training").        | `id`, `name`, `description`                                                                                                                                                                                                                                                                        |
| `User`     | Researcher. First iteration: one seeded local user.              | `id`, `name`, `created_at`                                                                                                                                                                                                                                                                         |

- `Note.kind` ∈ `note | claim | annotation | summary`. Machine-extracted claims carry optional evidence (`evidence_quote`, `evidence_section_id`, resolved span) and structured claim fields (`claim_subject`, `claim_predicate`, `claim_value`) used to surface contradiction candidates; see ADR 0017 and ADR 0018.
- Every note has exactly one `(:Note)-[:PART_OF]->(:Paper|:Section|:Figure|:Note)` parent edge and a `(:User)-[:WROTE]->(:Note)` edge. Reparenting is explicit; self-parent and hierarchy cycles are rejected. A note can only be deleted while it has no child notes (leaf-only delete policy) so user data is never orphaned. When re-ingest retires a note's section or figure anchor, the note moves to the paper and records `detached_from_type` (`section|figure`), `detached_from_id`, `detached_from_label` and `detached_from_snapshot`; subnotes stay attached to their parent note. Re-ingest never clears these properties; an explicit reparenting `PATCH` clears them.
- `Section.kind` is derived from the parser (`abstract`, `introduction`, `methods`, `results`, `discussion`, `references`, `other`). Sections and chunks belong to either a `Paper` or a `WebPage`; web sections keep their heading level and use `other`. Pages have no scholarly authors, figures or citation-list extraction in the first version (ADR 0026).
- `emb_<space>` is a vector property per registered embedding space (see §5), and `embedding_meta` is the compact JSON map recording the producing model per space (`{space: "provider/model@version"}`). Notes are embedded in text spaces; figures in text and image spaces.
- A chunk stores a clean passage, its token count and section-relative character spans `char_start`/`char_end` (zero-based, end-exclusive) into the section's normalized text (paragraph breaks `\n\n`, single spaces inside paragraphs). Chunks never cross a section boundary; consecutive chunks may overlap by the configured token overlap, so `Section` does not duplicate the text. Readers reconstruct a section once by ordering its chunks, skipping duplicated overlap via the spans and restoring normalized whitespace between non-overlapping spans.
- `Paper.status` ∈ `stub | queued | fetching | parsing | embedding | ready | failed`.
- `Paper.pending_source` is a compact JSON document property holding a durable targeted ingest request: `source` (`upload | url | identifier`), optional `value`, `identifier_kind`, `pdf_blob`, upload `metadata` and `previous_status`. It is separate from canonical identifiers, effective/automatic metadata, `pdf_blob` and structure: targeted intake of an upload stores the validated blob and references it from the pending request without setting `pdf_blob`, and a URL or identifier stays in `pending_source` until ingestion succeeds. The pending request is cleared when the upgraded content is committed or on an identity mismatch; ordinary/transient failures keep it so a retry resolves the same input, and a new targeted source replaces it only when no job is active.
- `Paper.manual_fields` lists user-protected metadata fields — a subset of `["title", "venue", "year", "abstract"]`; unknown names are rejected. The top-level fields are the effective values used by reads and full-text indexes. `auto_<field>` holds the last non-empty automatic value for that field. Automatic metadata writes update `auto_*` only with non-empty incoming values and refresh effective fields only when not listed in `manual_fields`; manual fields are never overwritten. `PATCH /api/v1/papers/{id}` sets an effective field and adds it to `manual_fields` for a non-null value, while an explicit `null` removes protection and restores `auto_*` or removes the property when no automatic value exists. The `auto_*` shadow values are internal and not returned by `GET` (ADR 0016).
- Categories form a tree via `(:Category)-[:SUBCATEGORY_OF]->(:Category)` (child → parent). A category has at most one parent; self-parenting is rejected as a validation error and hierarchy cycles are rejected as a conflict (409). Papers and notes join categories through idempotent `IN_CATEGORY` edges. Only leaf categories may be deleted: `DELETE /api/v1/categories/{id}` returns `409 category_has_children` while child categories exist, and deleting a leaf removes its membership and parent edges without ever deleting papers or notes. Category queries and filters include descendants by traversing `SUBCATEGORY_OF`.
- Ratings are `(:User)-[:RATED {relevance, created_at}]->(:Paper|:Note)` edges with integer `relevance` from 1 to 5. There is one edge per user and target: setting a rating merges it and overwrites both `relevance` and `created_at`. Ratings are attributed to the acting user id supplied by the API layer (the seeded local user until authentication exists).

### Identity and deduplication

- Every node has an opaque UUID `id`, never derived from content.
- Papers are matched on identifiers in priority order: DOI → arXiv ID → OpenAlex ID → `zotero_key` (reserved) → fuzzy title + year + first author (only used to suggest, never to auto-merge). DOIs are trimmed, lowercased and stripped of `https://doi.org/`, `http://doi.org/`, `https://dx.doi.org/`, `http://dx.doi.org/` and `doi:` prefixes. arXiv IDs drop URL/`arXiv:` prefixes, `.pdf` and version suffixes; OpenAlex IDs drop URL/`openalex:` prefixes and use their canonical uppercase form.
- Canonical identifiers live in top-level properties (`doi`, `arxiv_id`, `openalex_id`, `zotero_key`) so Neo4j uniqueness constraints can apply. Anything else goes into the `external_ids` map.
- Upsert fills missing canonical identifiers and non-empty metadata, never overwrites a non-empty value with an empty one, and returns whether the paper was created or updated. If provided identifiers resolve to different existing papers, upsert raises an explicit conflict (mapped to 409 at the API) and changes no nodes; conflicting identifiers are never silently merged.
- Parsed references are normalized with the same DOI/arXiv/OpenAlex rules and resolved only by exact canonical identifier or exact stored reference key — never by fuzzy title/author/year matching. Unresolved references become `Paper` stubs (`status = 'stub'`) carrying their available metadata (title, venue, year, canonical identifiers, reference authors and a deterministic `external_ids.citation_reference_key` for idempotency). Stubs are created in the same structure transaction as the parsed `CITES` edges, so a failed write leaves neither a stub nor a partial citation graph; duplicate references collapse to one edge per ordered pair and self-citations are skipped. Ingesting the real paper later upgrades the same node in place, preserving its UUID, citation edges and non-empty fields while advancing its status. If a stub turns out to duplicate an existing paper, a merge routine moves its relationships and deletes the stub. `external_ids` is exposed as a map by repositories and serialized as a compact JSON document property at the Neo4j boundary (Neo4j properties are scalar).
- Targeted intake (`POST /api/v1/papers/{id}/ingest`) targets the user-selected `stub` or `failed` paper directly; it never resolves by title or fuzzy match, and no automatic merge is introduced. Before any resolved or parsed metadata, PDF or structure mutates the target, candidate canonical identifiers are verified against the target's existing values and checked for ownership by another paper; a contradiction or another owner is a permanent identity conflict that fails the job, clears `pending_source` and leaves the target unchanged (a stub remains a stub). A source with no identifiers is accepted because the user explicitly chose the target. Generic intake remains the only create-or-reuse path and returns an explicit `outcome` (`created` or `continued`); exact identifier matches are still its only automatic path to an existing paper.
- Derived content (sections, chunks, figures, `CITES {source: "parsed"}` edges) can always be regenerated. Notes, categories, ratings, manual `CITES {source: "manual"}` edges and manual metadata corrections are user data and are never removed by re-ingest (ADR 0016).
- Re-ingest preserves the UUID of matching sections and figures so attached notes stay anchored. `replace_paper_structure(paper_id, structure)` accepts typed parser-agnostic input (ordered authors, sections with kind/title/order, chunks with text/order/token count/character span, figures with label/caption/OCR/page/bbox/blob/order, and parsed citation inputs) and replaces one paper's derived subgraph in a single transaction, with validation before writing and full rollback on failure. The parser-neutral `ParsedDocument` maps into this input before the single write. Sections match by normalized `(kind, title)` plus occurrence ordinal; figures match first by identical `image_blob` hash, then by normalized label plus occurrence ordinal; matched nodes are updated in place and chunks are always replaced. Unmatched old sections or figures with direct notes are moved to the paper with `detached_from_*` context before deletion; unmatched nodes without notes are deleted normally. Shared `Author` nodes and authors carrying other relationships are never deleted. Citations have one edge per ordered pair; a parsed write never overwrites or duplicates a manual edge, `add_manual_citation` promotes a parsed edge to manual instead of duplicating it, and stale cleanup deletes only the paper's outgoing `source="parsed"` edges (incoming and note citations are untouched). Incoming citations belong to the citing paper and manual provenance wins over parsed.
- Stub merge is an explicit, manual maintenance operation (`PaperMergeRepository.merge_stub(stub_id, target_id)`; no API endpoint, never triggered by ingestion or fuzzy duplicate suggestions). It requires distinct `Paper` nodes with a `stub` source and a non-stub target, runs in one transaction, and returns a deterministic `StubMergeSummary` of moved, deduplicated, dropped, detached and discarded items. Non-empty target metadata wins; empty target metadata fields, canonical identifiers and `pdf_blob` are filled from the stub; a filled field that was manual on the stub becomes manual on the target while existing target `manual_fields` are kept; differing non-empty canonical identifiers (`doi`, `arxiv_id`, `openalex_id`, `zotero_key`) abort with a conflict. The target keeps its derived structure, status, embeddings and source; the stub's derived structure is discarded after notes on stub sections/figures are detached to the target with `detached_from_*` context, and shared `Author` nodes are preserved. Categories move and deduplicate; same-user ratings keep the most recent `created_at` (ties keep the target) and report the discarded rating; notes `PART_OF` the stub are reparented, subnotes follow, and target notes stay untouched; citations (paper incoming/outgoing and note citations) merge to one edge per ordered pair with `manual` over `parsed`, target context winning when both carry context and missing context filled from the other edge, with resulting stub/target self-loops dropped. Any relationship type or property on the stub/target or on the stub's derived nodes outside the explicit allowlist aborts the merge; any failure rolls back the whole transaction (ADR 0016).

### Indexes

- **Constraints:** uniqueness of `id` on every label; uniqueness of `doi`, `arxiv_id`, `openalex_id` on `Paper` (Neo4j ignores nodes that do not have the property).
- **Full-text indexes** (Neo4j Lucene): `Paper` title + abstract (`ft_paper`), `Chunk` text (`ft_chunk`), `Note` title + body (`ft_note`), `Figure` caption + OCR text (`ft_figure`).
- **Vector indexes** (Neo4j, cosine): one per `(label, space)` combination covered by the configured registry — e.g. `vec_chunk_text`, `vec_paper_text`, `vec_note_text`, `vec_figure_text`, `vec_figure_image` (`vec_<label>_<space>`). Dimensions come from the space registry and are fixed at creation: schema setup validates existing indexes and rejects conflicting dimensions/names instead of altering them, and adding a new space only creates its separate indexes and properties (ADR 0009).

Neo4j maintains both index types on write; no separate indexing service exists (ADR 0003).

## 4. Ingestion

### Sources

All sources implement one adapter interface that resolves a request into a paper candidate (metadata plus a way to obtain the PDF). Adapters live in `backend/app/ingest/sources/` (ADR 0012).

- **upload** — PDF sent to the API.
- **url** — direct link to a PDF. A URL returning HTML is rejected here and belongs to the web page source.
- **identifier** — DOI, arXiv or OpenAlex ID; metadata resolved via the corresponding APIs, PDF fetched when an open-access copy exists.
- **zotero** — reserved, not implemented.
- **web page** — one HTML page fetched by the worker. This is not a paper source: `WebPage` stores URL, fetch metadata, raw HTML and extracted sections/chunks. It does not crawl links, execute scripts or fetch cited URLs while parsing. References without a scholarly identifier but with a URL create unfetched `WebPage` stubs cited through `CITES`. Fetching a stub upgrades the same node. URL identity is exact and conservative; redirect/canonical duplicates are never merged automatically (ADR 0026).

Intake (`POST /api/v1/papers/ingest`) persists just enough for a worker to resume: uploads are streamed and validated into the blob store during the request and linked through `Paper.pdf_blob`; direct URL requests store the URL in `Paper.external_ids.source_url`; identifier requests create or reuse the paper with its canonical identifier. Slow metadata lookup and PDF download run in worker-callable adapters (`OpenAlex` for DOI/OpenAlex records including open-access locations, `arXiv` API for arXiv records, direct URL and upload adapters) behind one source adapter interface. Downloads enforce http(s) scheme, content type, PDF signature, timeout and maximum size while streaming into the blob store. If an identifier resolves to no open-access PDF, the worker finalizes the paper as `ready` with metadata and no `pdf_blob` (no separate status; the API reports `has_pdf: false`). Papers with a PDF stay at `fetching` until the later parse/structure stages. Generic intake reports in its response whether it `created` a paper or `continued` an existing one through an exact identifier match.

Targeted intake (`POST /api/v1/papers/{id}/ingest`) accepts the same upload, direct URL and DOI/arXiv/OpenAlex identifier sources for an existing paper whose status is `stub` or `failed`. Read-only assisted lookup (`GET /api/v1/papers/{id}/identifier-candidates`) helps an identifier-less `stub` or `failed` paper find one: it queries OpenAlex through a backend provider adapter with the same timeout, response-size and error conventions, returns bounded candidates with metadata and normalized identifiers (candidates without an identifier are dropped), and never writes to the graph or stores history. The user must choose one candidate identifier and still confirm ingestion; exact title matches are never attached automatically. It validates the request and identifier ownership/contradiction before queueing, rejects `ready` or active-status papers, and returns `409` with the active `job_id` instead of replacing an active job. The request is stored only as `Paper.pending_source` (an upload stores the validated blob and references it there without setting `pdf_blob`), and the worker resolves it first through the existing source adapters. On success the worker commits identifiers, metadata, PDF and structure through the existing automatic-metadata and structure-writer path, records normal `source` provenance and clears the pending request; notes, categories, ratings, manual metadata and citations are preserved. Identifiers from resolved or parsed metadata are verified against the target and other papers before any metadata, PDF or structure mutation; an identity mismatch fails permanently, clears the pending request and leaves the target unchanged (a stub stays a stub). Ordinary/transient source failures keep the pending request so Retry can retry the same input; an explicit new source replaces it when no job is active. No fuzzy title/author lookup or automatic merge is added.

### Pipeline

Each stage is a job step with recorded stage, attempt count and error in the operational job record; the paper's `status` reflects the furthest stage reached (`queued` → `fetching` → `parsing` → `embedding` → `ready`). The structure stage runs while the paper is `parsing` because the paper status vocabulary has no separate structuring value, while the job record exposes the `structure` stage. Jobs are idempotent: re-running a paper replaces its derived subgraph and reuses unchanged blobs. Blobs (the PDF and figure crops) are always stored before graph references point at them.

1. **resolve** — resolve the pending targeted source first when present, otherwise the paper's recorded source; verify candidate identifiers against the target and other owners before any target mutation; for generic intake determine identity, find or create the `Paper` (upsert), merge automatic metadata into `auto_*` without overwriting non-empty fields with empty ones; refresh effective fields only where not listed in `manual_fields` (ADR 0016).
2. **fetch** — download the PDF if necessary, store it in the blob store keyed by SHA-256, record `pdf_blob` (ADR 0019). For targeted intake the resolved PDF is staged until identity verification passes before `pdf_blob` is committed to the target.
3. **parse** — `backend/app/ingest/parsing/` defines the parser-neutral `ParsedDocument` (metadata, ordered sections, figure references, raw references, provenance) and a parser boundary; GROBID is the primary implementation (`GrobidClient` with explicit timeout and response bound, plus TEI mapping). A configurable quality gate reads the stored PDF's text layer locally with PyMuPDF, calls the primary parser, and returns either a `ParsedDocument` or a typed `FallbackDecision` with a specific reason (`pdf_unreadable`, `no_pdf_text_layer`, `timeout`, `transport_error`, `invalid_output`, `missing_body_text`, `short_body_text`). The parse pipeline invokes the Mistral OCR parser only on a fallback decision: pages are rendered with PyMuPDF and sent per page to Mistral with timeout/response bounds and bounded retries/rate-limit handling, Markdown is split into sections by headings (paragraph windows when absent), provenance records the parser/model and no citation edges are invented; missing OCR configuration fails clearly only when fallback is required (ADR 0008). Malformed or incomplete TEI and parser transport/timeout errors are controlled failures. After either parser path, PyMuPDF always handles the shared figure asset stage: cropping GROBID coordinates or detected embedded-image/vector regions, storing deterministic content-addressed PNG crops in the blob store, deduplicating identical crops, and capturing region text as `ocr_text` when available.
4. **structure** — map the parser-neutral `ParsedDocument` into the typed `PaperStructure`: ordered authors, normalized section kinds/titles, structure-aware chunks (configurable target/overlap tokens, clean stored text, token counts and section-relative `char_start`/`char_end` spans), figures with `image_blob`/`ocr_text`, and citation inputs from the citation-resolution hook. The resolver normalizes parsed reference identifiers, links exact identifier/reference-key matches to known papers, skips self-citations, collapses duplicates and plans stubs for unresolved references; it does no fuzzy matching. Write `Author`, `Section`, `Chunk` and `Figure` nodes, create planned citation stubs and write parsed `CITES {source: "parsed"}` edges through the derived structure writer (`replace_paper_structure`) in one transaction. Match old and new sections/figures to preserve UUIDs (ADR 0016), replace chunks, detach notes from unmatched parents to the paper with `detached_from_*` snapshot properties, and never touch manual citations, manual metadata, categories, ratings or notes on matched anchors. The writer validates its input, runs in one transaction and rolls back completely on failure, including any planned citation stubs.
5. **embed** — compute vectors through the registry/provider boundary for every registered space: chunks with paper title and section context, paper title+abstract, figure captions/OCR text (text spaces), figure crops (image spaces), and note title+body. Notes are embedded best-effort by the API after write; an idempotent backfill job repairs missing or stale vectors when a space is added.
6. **finalize** — set `status = 'ready'`. Citations already point at stable paper or stub identities from the structure stage, so a stub later ingested for real keeps its incoming and outgoing edges.

Metadata-only identifier records (no open-access PDF and no previously stored `pdf_blob`) skip fetch, parse and structure; they still embed the paper metadata through configured text spaces and finalize as `ready` without a `pdf_blob`. Parsed document metadata is applied to the existing paper with the automatic/manual field rules so manual corrections are never overwritten and automatic metadata does not create a duplicate paper.

Transient failures retry the same job with bounded exponential backoff; permanent failures stop immediately and set `status = 'failed'` with a useful `ingest_error`. The exception is the embed stage after metadata and structure are complete: a terminal embedding failure records the error on the job (`last_error`) but leaves the paper `ready`, with missing vectors repaired by the embedding backfill job rather than marking structured content failed. The same paper can be retried with `POST /papers/{id}/reingest`. The worker runs a small number of jobs concurrently (2–4); API requests never perform extraction inline (ADR 0007).

### Job runtime

API and worker share a `JobService` backed by SQLite at `EULE_QUEUE_DB_PATH`, which holds both the Huey queue tables and an operational `ingest_jobs` table. Each record carries job id, paper id, current stage (`resolve`, `fetch`, `parse`, `structure`, `embed`, `finalize`), state (`queued`, `running`, `retrying`, `succeeded`, `failed`), attempt count, max attempts, timestamps and last error. This operational state is never written to Neo4j (ADR 0007).

- **Exclusivity:** internal enqueue (`JobService.enqueue_ingestion`) returns the existing active job for a paper instead of creating a second one. A partial unique index enforces one non-terminal job per paper even across API and worker processes.
- **Retries:** the worker executes the Huey task `app.workers.huey.run_ingest_job`. Transient failures (`TransientJobError`, `TimeoutError`, `ConnectionError`) retry with bounded exponential backoff and `next_attempt_at`; permanent failures (`PermanentJobError`, unknown errors) stop immediately with `last_error`. Attempts increment when a run starts, so a crash consumes an attempt and the bound cannot loop forever.
- **Recovery:** a crashed worker leaves a `running` job orphaned. Recovery resets stale running jobs (or marks them failed when attempts are exhausted), reschedules active jobs, and re-enqueues papers whose graph status is still pending (`queued`, `fetching`, `parsing`, `embedding`). Losing the queue database thus only requires re-enqueueing incomplete papers; graph data stays intact.
- **SQLite sharing:** API and worker open short transactions with `BEGIN IMMEDIATE`, WAL mode and a busy timeout, so both processes can read and write the shared file without long lock holds. Connections are per operation.
- **Handler contract:** the worker calls a `JobHandler` with the running job record and updates its stage via the service. The default `IngestionJobHandler` orchestrates resolve, fetch, parse, structure, embed and finalize, recording each stage and classifying stage-specific failures as transient or permanent. Retries re-run the idempotent stages in order (so OCR may run again) within the same job; crash recovery resets the stage to `resolve`, and a new reingest job starts from `resolve`. Per-paper exclusivity comes from the job runtime's single active job record and transactional claim. Embedding backfill jobs share the same runtime and handler dispatch.

**Known gap:** references are only parsed from GROBID output. On the Mistral OCR path citation edges are missing until an LLM-based reference extractor is added.

## 5. Embeddings and retrieval

Retrieval quality is the core value of the product, so retrieval is a first-class module with its own evaluation loop, and the embedding model is an implementation detail that can change without touching callers. Decisions are in ADR 0009 (spaces, chunking, fusion) and ADR 0010 (figure embeddings).

### Embedding spaces

An embedding space is a named vector space with a fixed provider, model, dimension and modality capability. Spaces are declared in configuration and loaded through a registry at startup. Typical first-iteration set:

| Space   | Model type                 | Modalities                  | Applied to                                                        |
| ------- | -------------------------- | --------------------------- | ----------------------------------------------------------------- |
| `text`  | text embedding model       | text → text                 | `Chunk`, `Paper` (title+abstract), `Note`, `Figure` (caption+OCR) |
| `image` | multimodal embedding model | text and image in one space | `Figure` (crop as image; text queries map into the same space)    |

The multimodal model may share a provider and API key with the text model; the spaces remain distinct because they cover different labels and are validated separately.

- Each space maps to property `emb_<space>` on every label it covers and to vector index `vec_<label>_<space>`. Space names are validated identifier fragments. A text-only space covers `Paper`, `Chunk`, `Note` and `Figure` caption/OCR text; an image-capable space (`modalities` contains `image`) covers the `Figure` crop image and accepts text queries in the same vector space (ADR 0010).
- All embedding calls go through the registry and one provider interface with typed inputs (text, image), a document/query task hint and provider batch size. The first real adapter is `openai_compatible` (configuration-driven endpoint/key/model, text-only); image spaces require a different adapter and are rejected by the text-only adapter rather than silently treated as text.
- Each node records which model produced its vector in `embedding_meta`, a compact JSON document map `{space: "provider/model@version"}` (scalar node property, same boundary convention as `external_ids`). Nodes without a vector for a space are skipped by that space's index. Backfill is idempotent: it finds nodes whose vector is missing or whose metadata names a different producing model, batches provider calls and writes only `emb_<space>`/`embedding_meta` without changing user data.
- Notes are embedded best-effort after a successful note write; provider failure is logged and never rejects or rolls back the saved note, and the backfill job repairs the missing vector. The backfill job runs on the shared SQLite/Huey queue (`uv run python -m app.search.backfill` enqueues it; worker executes it).
- **Changing models:** register a new space (e.g. `text_v2`), create its index, run a backfill job that embeds all covered nodes, switch the query configuration, then drop the old space and property. Dimensions are never changed in place.

### Chunking and embedding inputs

- Structure-aware chunking: split within section boundaries on paragraph/sentence units; target 400–700 tokens with 10–15 % overlap; never cross a section boundary; merge tiny trailing fragments. Defaults are 500 target tokens and 75 overlap tokens (`EULE_CHUNK_TARGET_TOKENS`, `EULE_CHUNK_OVERLAP_TOKENS`, overlap must be smaller than target). Each chunk records its token count and section-relative `char_start`/`char_end` span; chunks with overlap are not a canonical copy of the section, so spans drive unique reconstruction and later evidence-quote mapping. OCR Markdown is split on headings when present, otherwise by paragraph windows.
- Chunk embedding input = paper title + section path + chunk text, so a passage is embedded with its context; stored `Chunk.text` stays clean.
- `Paper` vector = title + abstract. `Note` vector = title + body. `Figure` text vector = caption + OCR text. `Figure` image vector = the crop itself.
- The ingestion worker embeds every configured space for the paper, its chunks and its figures (caption/OCR text in text spaces and figure crops in image-capable spaces when a corresponding provider is available). Embedding failures are retried by the worker; after a terminal embedding failure the paper remains `ready` with the specific error visible on the job, missing vectors are repaired by the idempotent backfill job, and re-ingesting rewrites vectors through the same service.

### Search

`GET /api/v1/search` with `q`, `mode` (`hybrid` default, `keyword`, `semantic`), `types` (`paper`, `web_page`, `note`, `figure`) and filters (category including descendants, year range, author, paper, web page, section kind).

1. Embed the query once per applicable space (for figures: the text space for captions/OCR and the multimodal space for image vectors).
2. Run in parallel: full-text queries (Lucene) over the relevant indexes and vector queries (`offset + top_k` candidates per index as the retrieval depth, over-fetching by the configured factor where filters apply); filters are applied in the surrounding Cypher `MATCH`.
3. Fuse candidate lists with Reciprocal Rank Fusion (`score = Σ 1/(k + rank)`, `k = 60`) in the application layer. `keyword` and `semantic` modes are the same pipeline with one source disabled.
4. Hydrate and group hits: chunk hits aggregate under their paper/section keeping the best chunk and score; results are typed (`paper`, `note`, `figure`) with snippet, score and paper context (`id`, `title`, `year`, `venue`; author lists stay on the paper endpoints). Figure hits carry an image reference and caption.
5. `?debug=true` returns per-source ranks and scores for tuning.

**Pagination.** `GET /api/v1/search` accepts an optional `offset` (default `0`, non-negative) alongside `top_k` (page size, 1–100). The retrieval depth is `offset + top_k`; `offset + top_k` must not exceed `500` (`MAX_SEARCH_DEPTH`) and clients exceeding it get the validation error envelope. Each source fetches its ranked prefix of that depth (with the filter over-fetch factor when filters are active) in one prefix query; RRF ranks are always 1-based source ranks over the full prefix, never rebased to the page, and the deterministic tie-break order `(-score, type, id)` is sliced `[offset, offset + top_k)`. Empty pages past the end return `200` with `hits: []`, and `offset` is echoed in the response. `total` is the number of distinct fused hits in the retrieved depth window, not a corpus-wide count; it can grow as the requested depth grows. Because RRF sums contributions from the truncated source prefixes, a hit's score and ordering near a page boundary can gain contributions when a later request uses a deeper prefix, so pagination is deterministic per request/depth window rather than a cross-page transaction snapshot; use filters to narrow deep result sets beyond the bounded maximum depth.

Related papers and notes (shared citations, shared categories, paper-vector similarity) are served by a separate `/papers/{id}/related` endpoint, so graph expansion never distorts search ranking.

### Graph-aware retrieval

Search finds anchors; the knowledge graph is walked from there (ADR 0020). Anchor nodes come from hybrid hits plus mentions of a paper title, DOI/arXiv/OpenAlex identifier, author or category that resolve directly to graph nodes. From anchors, deterministic weighted expansion follows the curated graph — citations forward and backward, authorship, sections and figures, note parents, typed note links, note citations, category membership and structured claim subject/predicate — within a hop and node budget, returning ranked nodes with the score, path and reason. Derived relations (co-citation, bibliographic coupling, shared author/category, shared claim subject, vector kNN) are computed on read and never stored. The walk operates on papers, sections, notes, figures, categories and authors; chunks remain the evidence unit. Ratings act as a weak peer signal between nodes rated by the same user without exposing `User` as a walk node. Weights, decay and budgets live in `EULE_GRAPH_WALK_*` settings with code defaults; the same read-only walk and entity-anchor services are intended for agent tools (ADR 0022). `GET /api/v1/papers/{id}/related` is the first HTTP surface and returns related papers with reasons, computed without graph writes. `GET /api/v1/search` stays deterministic; graph expansion enters it only behind an evaluated `expand=graph` option. No second LLM-extracted knowledge graph and no GDS/GNN dependency at this library size. Neo4j's `neo4j-graphrag-python` retrievers were evaluated as an implementation detail: the one-hop `retrieval_query` pattern is borrowed, but the retrievers were not adopted because they bind to a single index/embedder and bypass the multi-space hybrid search service; the walk service stays independent of the library's result types.

### Agentic Graph RAG

`POST /api/v1/ask` is a separate, single-turn research assistant over the curated graph (ADR 0022). It starts from deterministic anchors and drives read-only, schema-validated tools — `search`, `walk`/`neighbors`, `outline`, `read_section`, `notes_for`, figures, and later claim/conflict lookup — in a bounded loop: collect evidence in a ledger, check whether it suffices, refine with another query or walk, or stop. Rounds, tool calls, context tokens and wall-clock time are capped; on a cap it returns the best-supported partial answer and the gaps. Answers are generated only from the evidence ledger, every statement is cited, and the ADR 0017 retrieval support check marks each cited claim `supported`/`not_supported`. The response carries the evidence and a trace (anchors, tool calls, paths, usage, stop reason). The loop uses the API-based LLM provider boundary (ADR 0021), implemented with PydanticAI behind a thin app wrapper (ADR 0023), and never writes to the graph; answers are not stored as notes automatically. Multi-turn conversations and streaming are additive later changes; query expansion, reranking and a Personalized PageRank walk variant remain evaluated options.

### Finding figures with text

Figures are indexed twice: caption/OCR text in the text space, crop image in the multimodal space. A text query is embedded in both spaces and both candidate lists are fused, so a figure is found either through its wording or through its visual content. Future extensions: query-by-image (upload an image, search the image space) and page-image embeddings.

### Evaluation

`backend/evals/` holds a growing set of queries with expected results (paper/section/figure/note identifiers, optional filters, optional graded relevance) and an opt-in runner that seeds a small versioned public-paper corpus, calls the real retrieval service and computes recall@k, MRR and nDCG@10 per mode (hybrid, keyword, semantic) and result type (paper, web_page, note, figure). Results record the embedding spaces/model/dimensions, chunk settings, RRF `k`, git revision and timestamp without secrets. Run it whenever chunking, indexes, fusion or an embedding model changes; compare against the committed baseline result. The set starts small and hand-curated and grows with real searches that failed. See [Retrieval evaluation](development/retrieval-evaluation.md) for the corpus, metrics, schema and commands.

## 6. API surface

Conventions in ADR 0015. Base path `/api/v1`, JSON, OpenAPI generated by FastAPI.

- **Ingestion**
    - `POST /api/v1/papers/ingest` — multipart PDF (field `file`, optional metadata fields such as `doi`, `arxiv_id`, `openalex_id`, `title`, `venue`, `year`, `abstract`), multipart `url`/`identifier` fields, or JSON `{source: "url" | "identifier", value}`. Validates URLs/identifiers/PDF streams, creates or reuses exactly one Paper (exact identifier matches are the only automatic reuse path), streams uploads into the blob store and enqueues one active ingestion job through `JobService`; returns `202` with `{paper_id, job_id, status, outcome}` where `outcome` is `created` or `continued`. Slow metadata and PDF fetching happen in the worker. Invalid input uses the validation error envelope; oversized uploads return `413` with the same envelope shape.
    - `POST /api/v1/papers/{id}/ingest` — targeted intake into an existing `stub` or `failed` paper with the same PDF upload, URL, identifier fields/JSON or multipart forms. Validates the request and supplied identifier ownership/contradiction before queueing, rejects missing papers (`404`), `ready` or active-status targets (`409 paper_not_eligible`), and active jobs (`409 active_job` with the active `job_id`). Stores the durable `pending_source` (validated upload blob referenced from the pending request rather than `pdf_blob`, or URL/identifier value) and enqueues the same paper ID; returns `202` with `{paper_id, job_id, status}`. Ordinary failures keep the pending source for Retry/reingest, while an explicit new targeted source replaces it when no job is active. Identity mismatches fail the job, clear the pending source and leave the target unchanged.
    - `GET /api/v1/papers/{id}/identifier-candidates` — read-only identifier lookup for an identifier-less `stub` or `failed` paper. Queries OpenAlex by the paper's title, first author and year through a backend adapter and returns `{provider, items: [{title, authors, year, venue, doi, arxiv_id, openalex_id}]}` with at most a small bounded candidate list; candidates without an identifier are filtered out. Rejects missing papers (`404`), papers with an existing canonical identifier (`409 identifier_present`), other statuses (`409 paper_not_eligible`) and missing titles (`422 lookup_metadata_missing`). Provider failures, timeouts and rate limits return retryable `502`/`429` envelopes (`details.retryable`) and never mutate the paper or block manual sources.
    - `POST /api/v1/papers/{id}/reingest` — reuses the paper's active ingestion job if one exists; otherwise enqueues a fresh run, sets the paper to `queued` (clearing `ingest_error`) and returns `202` with `{paper_id, job_id, status}`. A missing paper returns the `404` envelope. Re-ingest resolves a pending targeted source when present and preserves notes, categories, ratings, manual citations and manual metadata through the established metadata and structure writers.
    - `GET /api/v1/jobs/{id}` — operational job record: `{id, paper_id, stage, state, attempt_count, max_attempts, last_error, created_at, updated_at, started_at, finished_at, next_attempt_at}`; `404` envelope if missing. Internal enqueue goes through `JobService.enqueue_ingestion` and reuses an active job for the same paper.
- **Papers**
    - `GET /api/v1/papers` — paginated list envelope `{"items": [...], "limit", "offset", "total"}` with `limit`/`offset` (default 20, max 100); filters `status`, `year` and `category` (a category UUID, including all descendant categories); invalid query parameters return the 422 error envelope. Items include ordered `authors` (`[{id, name, orcid, openalex_id}]` in authored order, `[]` when none), `has_pdf` (`true` when a stored PDF exists), `category_ids` and the acting user's `rating` (`null` when unrated). Internal `pdf_blob` keys and blob storage coordinates are never exposed.
    - `GET /api/v1/papers/{id}` — metadata, abstract, ordered `authors` (`[{id, name, orcid, openalex_id}]` in authored order, `[]` when none), identifiers, status, effective metadata fields, `manual_fields`, `has_pdf`, `category_ids` and the acting user's `rating` (`null` when unrated); 404 envelope if missing. Section outline, figures, references/citations and note count come with their endpoints.
    - `PATCH /api/v1/papers/{id}` — manual metadata corrections for `title`, `venue`, `year`, `abstract`. Omitted fields are unchanged; a non-null value sets the effective field and adds the field to `manual_fields`; an explicit `null` removes it from `manual_fields` and restores the automatic value (or removes the property when none exists). Responses include the effective fields, ordered `authors`, `manual_fields`, `has_pdf`, `category_ids` and `rating`; validation failures and missing papers use the error envelope (ADR 0016). Validation error details omit rejected input values, and unsupported fields including `pdf_blob` are rejected without echoing their names or values.
    - `DELETE /api/v1/papers/{id}` — not implemented yet; semantics for notes and derived data are still to be defined.
    - `GET /api/v1/papers/{id}/related` — graph-related papers from shared citations/categories, note and claim links and vector similarity, with reasons (ADR 0020).
    - Stub merge is an internal maintenance call (`PaperMergeRepository.merge_stub(stub_id, target_id)`), not an HTTP endpoint; matching stays manual and fuzzy candidates are suggestions only.
- **Content**
    - `GET /api/v1/papers/{id}/outline` — ordered section summaries (`id`, `title`, `kind`, `order`, `chunk_count`) and ordered figure anchors (`id`, `label`, `caption`, `page`, `bbox`, `order`, `image_url`).
    - `GET /api/v1/sections/{id}` — section metadata, reconstructed canonical `text` (ordered chunks de-duplicated through their spans with normalized whitespace restored) and the ordered `chunks` with `id`, `order`, `text`, `token_count`, `char_start`, `char_end`.
    - `GET /api/v1/figures/{id}` — figure metadata (`label`, `caption`, `ocr_text`, `page`, `bbox`, `order`) and `image_url` (`null` when no crop exists); `GET /api/v1/figures/{id}/image` streams the PNG crop from the blob store.
    - `GET /api/v1/papers/{id}/pdf` — streams the stored PDF (`application/pdf`) from the blob store.
    - Figure crops and PDFs carry a strong content-hash `ETag`, honor `If-None-Match` (`304`) and single byte-range requests (`206`/`416`), and stream in bounded chunks; responses and errors never expose blob storage coordinates, internal key fields or filesystem paths.
    - `GET /api/v1/papers/{id}/references` and `GET /api/v1/papers/{id}/citations` — paginated outgoing and incoming citation listings (`items`, `limit`, `offset`, `total`) with lightweight paper summary fields (`paper_id`, `title`, `venue`, `year`, `status`, identifiers; no author list), edge provenance `source` (`parsed` or `manual`) and optional `context`.
    - Missing papers, sections, figures, PDFs, images and blobs use the `404` error envelope; corrupt stored blobs return `500 blob_corrupt` and blob storage failures `502 blob_store_error`.
- **Notes**
    - `POST /api/v1/notes` — `201` with `{kind, title, body, parent: {type: paper|section|figure|note, id}, citations: [paper_id], links: [{type: SUPPORTS|CONTRADICTS|REFINES|RELATED_TO, note_id}]}`; `citations` and `links` default to `[]`. Creates the single `PART_OF` parent edge, the `WROTE` edge from the acting user (the seeded local user until auth exists), `CITES {source: "manual"}` edges to the cited papers and directed typed links between notes. Self-links are rejected.
    - `GET /api/v1/notes/{id}` — note fields, parent, direct citation paper ids, outgoing typed links, optional `detached_from_*` reattachment context, `category_ids` and the acting user's `rating` (`null` when unrated); `404` envelope if missing.
    - `PATCH /api/v1/notes/{id}` — partial update of `kind`, `title`, `body` and/or an explicit `parent` reparenting; providing `citations` or `links` replaces the note's full direct citation set or outgoing typed link set. Omitted fields are unchanged; explicit `null` is rejected. Self-parent and hierarchy cycles are rejected (cycle `409`); citations and links must point at existing papers/notes (`404`). Responses include `category_ids` and `rating`.
    - `DELETE /api/v1/notes/{id}` — leaf-only delete policy: returns `204` and removes the note together with its `PART_OF`, `WROTE`, `CITES`, `IN_CATEGORY`, `RATED` and typed-link relationships, or `409` (`note_has_children`) while child notes still point at it. Reparent or delete the children first so no user data is orphaned.
    - `GET /api/v1/notes?parent=<type>:<id>` — lists direct notes whose single `PART_OF` edge points at that parent, where `<type>` is one of `paper`, `section`, `figure` or `note` and `<id>` is the parent UUID (for example `?parent=paper:11111111-1111-1111-1111-111111111111`); paginated with `limit`/`offset` (`items`, `limit`, `offset`, `total`, default 20, max 100). Items include `category_ids` and `rating`. Malformed query shape returns `422`; a missing parent target returns `404`.
    - Missing notes, parent targets, citation papers and linked notes use the `404` envelope; invalid kinds, link types and payloads use `422`; hierarchy cycles and delete-with-children conflicts use `409`.
- **Ratings**
    - `PUT /api/v1/papers/{id}/rating`, `PUT /api/v1/notes/{id}/rating` — body `{"relevance": 1..5}` (integer); returns `200` with `{"relevance", "created_at"}`. A missing paper/note returns `404`; an out-of-range or non-integer relevance returns `422`. One `RATED` edge per acting user and target is merged and updated in place (overwriting `relevance` and `created_at`), attributed to the acting user (the seeded local user until auth exists).
- **Categories**
    - `POST /api/v1/categories` — `201` with `{"id", "name", "description", "parent_id"}`. `name` is required and non-blank; `parent_id` optionally nests the category under an existing category (`404` if missing).
    - `GET /api/v1/categories` — `{"items": [CategoryTreeNode], "total"}` where `items` are root categories and each node is `{"id", "name", "description", "parent_id", "children": [...]}` with nested child categories.
    - `PATCH /api/v1/categories/{id}` — partial update of `name`, `description` (explicit `null` clears it) and/or `parent_id` (explicit `null` moves the category to the root). Omitted fields are unchanged; self-parent returns `422`; reparenting cycles return `409 category_hierarchy_cycle`; missing categories or parent categories return `404`.
    - `DELETE /api/v1/categories/{id}` — leaf-only delete policy: returns `204` and removes the category together with its `SUBCATEGORY_OF` and `IN_CATEGORY` edges (papers and notes are never deleted), or `409 category_has_children` with the child category ids while child categories exist.
    - `POST /api/v1/papers/{id}/categories/{categoryId}` and `POST /api/v1/notes/{id}/categories/{categoryId}` — add membership idempotently and return `204`. `DELETE` on the same paths removes membership idempotently and returns `204`. Missing paper, note or category returns the `404` envelope.
- **Search and ask**
    - `GET /api/v1/search` (§5) — ranked search over papers, notes and figures with `q`, `mode`, `types` and filters; `top_k` (page size, default `EULE_RETRIEVAL_TOP_K`, max 100) and `offset` (default 0) paginate the deterministic fused ranking, bounded by `offset + top_k <= 500`. Each source contributes the ranked prefix of depth `offset + top_k` (over-fetching when filters are active), RRF ranks stay global source ranks, and the fused list is sliced `[offset, offset + top_k)`. The response is `{"query", "mode", "top_k", "offset", "total", "hits"}`; `total` counts distinct hits in the retrieved depth window (not the whole corpus), and empty pages return `hits: []`. Existing `top_k`-only calls are unchanged (`offset` defaults to 0).
    - `POST /api/v1/ask` — `{question, filters?}` returns `{answer, citations, evidence, trace}` from the bounded read-only agent loop (§5, ADR 0022). Validation failures use `422`; LLM upstream failure or timeout returns the `502` envelope.
- **Conflicts**
    - `GET /api/v1/conflicts` — derived contradiction candidates between structured claims (ADR 0018), with filters for paper and within/cross-paper pairs; no stored candidates.
- **Health**
    - `GET /api/v1/health`.

## 7. Users and authentication (deferred)

First iteration: no authentication, API bound to localhost. A single seeded `:User` node (`name: "local"`, id `8a3f6e2c-9b1d-4c7a-8e5f-0a2b4c6d8e1f`) owns notes (`WROTE`) and ratings (`RATED`), so authorship is already modelled as relationships. Future authentication (local accounts with argon2 hashes, HttpOnly cookie sessions, roles `admin`/`researcher`, later OIDC) attaches accounts to `User` nodes without changing graph or API shapes beyond an added auth layer. See ADR 0006.

## 8. Frontend

Vue 3 + Vite + TypeScript, Vuetify 3, Vue Router, `@tanstack/vue-query` (ADR 0013). No Tailwind; no Pinia — server state lives in the query cache, ephemeral UI state in composables.

- `/` **Search** — query input, mode/type/filter controls, result cards for papers, notes and figures (with thumbnails).
- `/papers/:id` **Paper detail** — metadata, abstract, section reader with inline figures, references and citations, related papers, rating, category chips, notes tree.
- **Note editor** (dialog/drawer from a paper, section, figure or note) — Markdown editing with preview, kind selector, citation picker, typed links.
- `/categories` — category tree management and papers per category.
- `/conflicts` — contradiction candidates between structured claims, with both quotes side by side and a confirm action (ADR 0018).
- `/ingest` — upload/URL/identifier form and ingestion status list with errors and retry.
- `/ask` **Research assistant** — question input, answer with citations/evidence and expandable trace (ADR 0022; after the backend endpoint).

Development: the Vite dev server proxies `/api` to `http://localhost:8000`.

## 9. Deployment and operations (local)

Prerequisites for the full containerized stack: Podman with a compose provider (`podman compose`, or `podman-compose`). Host development additionally needs `uv`, Python 3.12+, `pnpm` and Node 22+.

- `infra/compose.yaml` runs the complete stack: `neo4j` (5 community, named volume), `rustfs` (S3-compatible object store, named volume) and `grobid`, the one-shot `rustfs-init` bucket initializer, plus `api` and `worker` built from `backend/Containerfile` and `frontend` built from `frontend/Containerfile` (non-root Caddy on port `8080` serving the SPA and proxying `/api`; ADR 0025). API and worker share the `eule_data` named volume for the SQLite queue database. Both images run as non-root users and define healthchecks (the worker's is disabled in compose). Ports bind to `127.0.0.1`. On SELinux hosts, extra bind mounts need `:Z` relabeling.
- Configuration is environment-based with the `EULE_` prefix, loaded from a root `.env` file (see `.env.example`); secrets are never committed: Neo4j password, RustFS access/secret keys, `EULE_MISTRAL_API_KEY`, embedding provider key, `EULE_LLM_API_KEY`. Compose reads the same root `.env` via `--env-file` and passes it to the API/worker containers while overriding internal service endpoints (`neo4j`, `rustfs`, `grobid`) and container data paths.
- Host development remains supported: start only the dependency services with compose and run API (`uv run fastapi dev`), worker (`uv run huey_consumer ...`) and frontend (`pnpm dev`) on the host using the `localhost` values from `.env`.
- Storage: Neo4j data volume; blob store selected by `EULE_BLOB_BACKEND` — the local stack and `.env.example` use `s3` against RustFS on the `rustfs_data` volume, while `filesystem` remains supported for offline/tests with `EULE_BLOB_DIR` (default `var/blobs`). Both backends share the content-addressed SHA-256 contract: writes hash into a bounded temporary spool before upload, reads verify against the key before streaming, duplicate writes are idempotent, and missing/corrupt blobs raise typed errors (ADR 0019). SQLite queue/job database (`EULE_QUEUE_DB_PATH`, default `var/queue.db`, not backed up) uses WAL mode and short transactions so the API and worker share it; losing it only loses pending jobs and operational job history.
- Backups: `neo4j-admin database dump` through the compose service plus the RustFS data volume (or `EULE_BLOB_DIR` when using the filesystem backend).

Future (out of scope now): TLS and authenticated remote deployment, managed Neo4j, migration tooling and blob garbage collection; any OCI runtime works (ADR 0014, ADR 0025).

### Configuration reference

The environment variable reference lives in [Configuration](operations/configuration.md). Operator how-to pages (local stack, configuration, backups) are under [Operations](operations/index.md).

## 10. Open questions / follow-up issues

- Zotero integration (Web API vs local API), sync direction, `zotero_key` identity (ADR 0012).
- LLM layer: paper/section summaries and LLM reference extraction for the OCR path remain open; claim extraction, evidence gates and the retrieval support check are decided in ADR 0017, contradiction surfacing in ADR 0018, the provider boundary in ADR 0021 and agentic Q&A in ADR 0022.
- Authentication, user management, OIDC (ADR 0006).
- Embedding baseline evaluation: the first text model is documented and measured (`mistral-embed` via `openai_compatible`, 1024 dimensions; see [Configuration](operations/configuration.md#embedding-spaces) and [Retrieval evaluation](development/retrieval-evaluation.md#baseline-status-and-initial-choices)); the model choice remains configuration, not code. The image space remains open at #51.
- Reranking and query expansion (evaluated tune-ups for anchors; ADR 0020–0022).
- Multi-turn `/ask` conversations and the Personalized PageRank walk variant.
- Image-example search and page-image embeddings.
- Figure-to-section association for exact inline figure placement: current outline uses ordered paper-level anchors; options and recommendation are in [ADR 0024](adr/0024-figure-section-association.md).
- Graph visualization UI.
- Cloud deployment and TLS (local containerization is covered by ADR 0025).
- CI pipeline (lint, tests, retrieval evaluation).
- Backup automation.
