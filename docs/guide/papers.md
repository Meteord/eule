---
title: Papers
description: How Eule represents papers, their structure, figures and citations.
---

# Papers

A **Paper** is a publication plus everything Eule knows about it: metadata, abstract, identifiers, sections, chunks, figures and citation links. Each paper has a `/papers/:id` page in the SPA with its metadata, abstract, section reader with inline figures, references and citations, related papers, rating, category chips and notes tree.

## Identity and duplicates

Every paper has an opaque UUID. Papers are matched across sources by identifier, in priority order:

1. DOI (normalized lowercase)
2. arXiv ID
3. OpenAlex ID
4. `zotero_key` (reserved for a later integration)
5. Fuzzy title + year + first author — only used to suggest a match, never to auto-merge

An unresolved citation creates a **stub** paper (`status = 'stub'`) with whatever metadata the reference provided. Ingesting the real paper later upgrades the same node in place. If a stub turns out to duplicate an existing paper, an explicit merge moves its user relationships and deletes the stub; fuzzy title/author matches are suggestions only and never merge automatically. Merging is an internal maintenance operation (`PaperMergeRepository.merge_stub(stub_id, target_id)`), not an API endpoint.

A merge runs in one transaction and returns a deterministic summary of moved, deduplicated, dropped, detached and discarded items. It requires two distinct `Paper` nodes: the source must be a stub and the target must be a non-stub paper. Non-empty target metadata always wins; empty target fields, canonical identifiers and `pdf_blob` are filled from the stub. If a filled field was manual on the stub, the target field becomes manual too, and existing target `manual_fields` are never overwritten. If both papers carry different non-empty values for the same canonical identifier (`doi`, `arxiv_id`, `openalex_id` or `zotero_key`), the merge aborts with a conflict instead of losing one. The target keeps its derived structure, status, embeddings and source; the stub's derived structure is discarded after detaching its notes, and shared authors are preserved.

Categories move and deduplicate. Ratings move to the target; if the same user rated both papers, the most recent `created_at` wins and ties keep the target's rating, with the discarded rating reported in the summary. Notes on the stub paper are reparented to the target (subnotes follow); notes on stub sections or figures are detached to the target with the same `detached_from_*` context as re-ingest; notes already on the target stay untouched. Citations retarget stub endpoints to the target and merge colliding edges into one, with manual provenance winning over parsed, existing target context winning when both carry context, missing context filled from the other edge, and resulting stub/target self-loops dropped. Any relationship type or property outside the documented rules aborts the merge rather than being silently dropped, and any failure rolls back the whole transaction. See [ADR 0016](../adr/0016-reingest-preservation-and-stub-merge.md).

## Ingesting a source into an existing stub

A stub or failed paper can be upgraded in place with a targeted request to `POST /api/v1/papers/{id}/ingest`. It accepts the same source kinds as generic intake: a PDF upload, a direct PDF URL, or a DOI, arXiv ID or OpenAlex ID (JSON or multipart forms). The user-selected paper is always the target — nothing is matched by title or fuzzy metadata, and no automatic merge happens.

- **Eligibility:** the target must exist and have status `stub` or `failed`. `ready` papers and papers in an active status are rejected. An active ingestion job is never replaced; the conflict response carries the active `job_id` so the client can follow that job instead.
- **Identifier checks before queueing:** a supplied identifier is accepted when it matches the target's existing value or fills an empty identifier field, and is rejected with a conflict naming the owning paper when another paper already owns it. A different existing value of the same canonical identifier is also a conflict. Nothing on the target changes when validation fails.
- **Pending source:** the request is stored durably on the paper in `pending_source`, separate from canonical identifiers, metadata, `pdf_blob` and structure. An upload streams into the blob store and the pending request references that blob without setting `pdf_blob`; a URL or identifier stays in the pending request. The paper's `source` and identifiers are not rewritten as part of intake.
- **Worker verification and commit:** the worker resolves the pending request first through the existing source adapters. Before applying resolved or parsed metadata, a PDF or structure, it checks every candidate canonical identifier against the target's existing identifiers and for ownership by another paper. Only after verification does it apply the existing automatic metadata rules (manual fields stay protected), commit identifiers, PDF, source provenance and structure, and clear the pending request. Notes, categories, ratings, manual metadata and incoming/outgoing citation edges stay attached to the same paper ID. A source with no identifiers is allowed because you explicitly chose the target.
- **Failures and retry:** an identity contradiction or another owner is a permanent identity conflict: the job fails, the pending source is cleared so a retry cannot repeat the wrong attachment, and the target stays unchanged (a stub remains a stub). Ordinary or retryable source failures keep the pending source so `POST /api/v1/papers/{id}/reingest` or Retry resolves the same input; sending a new targeted source replaces it when no job is active.
- **Assisted identifier lookup:** `GET /api/v1/papers/{id}/identifier-candidates` is a read-only lookup for an identifier-less `stub` or `failed` paper. It sends the paper's title, first author and year to OpenAlex through the backend (using `EULE_INGEST_DOWNLOAD_TIMEOUT_SECONDS` and `EULE_INGEST_MAX_METADATA_BYTES`) and returns a small list of candidates with title, authors, year, venue and normalized DOI/arXiv/OpenAlex identifiers. Candidates with no canonical identifier are never returned or selectable. Papers that already have an identifier, `ready` papers, papers without a title and missing papers return the standard error envelope; no lookup history is stored and the paper, its metadata and jobs are untouched. Provider timeouts, rate limits and failures return retryable errors (`429` or `502` with `details.retryable`) without blocking manual upload, URL or identifier paths. The dialog's **Look up this paper** action lets the user choose one identifier when a candidate carries several, fills the identifier field without submitting anything, and still requires the explicit **Ingest this paper** / **Change source** confirmation. Empty results offer editing the stub metadata and looking up again; retryable errors offer **Retry**. An exact title match is never attached automatically.

Generic intake (`POST /api/v1/papers/ingest`) reports in its response whether it `created` a paper or `continued` an existing one; exact identifier matches remain its only automatic path to an existing paper. See [Architecture §3 and §4](../architecture.md) and [ADR 0004](../adr/0004-graph-data-model.md), [ADR 0016](../adr/0016-reingest-preservation-and-stub-merge.md).

In the SPA, a stub's detail page offers **Ingest this paper** and a failed paper offers **Change source**; eligible stub and failed rows in the `/ingest` library list offer the same actions directly on the row. Both paths open the shared source dialog, which shows the target paper and its identifiers, offers PDF upload, URL and identifier sources, prefills an existing identifier without submitting it, and states that notes, categories, ratings and citations stay attached. For an identifier-less stub or failed paper, the identifier source also offers **Look up this paper** to search OpenAlex candidates; choosing an identifier only fills the field and never submits, and empty results or provider errors offer metadata editing or retry while manual sources stay available. The dialog surfaces inline validation errors, identifier conflicts with links to the owning paper, identity mismatches, active-job conflicts and ordinary ingestion failures. Progress is shown on the page or row until ingestion reaches a terminal state, then the upgraded content renders in place without changing the paper ID. When generic intake finds an exact identifier match it reports **Continued existing paper** with a link to that paper; title matches are never suggested or attached automatically.

Eligible stub and failed rows in a paper's **References** and **Citations** tabs offer the same **Ingest** / **Change source** action for the row's paper. Opening it loads the full paper details for the dialog without leaving the current tab or page offset. Submitting registers the job with the shared tracker, shows queued/in-progress state and failures in the row, and refreshes the visible citation lists so the row's status chip and available action update when the job finishes; conflicts and identity mismatches keep the row unchanged. Ready rows, active-status rows and rows with an active job do not offer the action.

## Status lifecycle

A paper's `status` reflects the furthest ingestion stage reached:

`stub` → `queued` → `fetching` → `parsing` → `embedding` → `ready`

The parse and structure stages both run while the paper is `parsing`; the operational job record exposes the finer stage names (`parse`, `structure`). Metadata-only identifier papers (no PDF) skip parse and structure and go straight to `ready` with no stored PDF (`has_pdf` is `false` in the API).

Permanent failures set `status = 'failed'` and store the reason in `ingest_error`. A terminal embedding failure after successful structure or metadata-only resolution keeps the paper `ready` and records the specific error on the job; the missing vectors are repaired by the embedding backfill job. A failed or partial paper can be retried with `POST /api/v1/papers/{id}/reingest`, which reuses an active job if present or queues a fresh run; re-ingest preserves notes, categories, ratings, manual citations and manual metadata.

## Structure

- **Sections** split a paper into structural units: `abstract`, `introduction`, `methods`, `results`, `discussion`, `references`, `other`. A section's text is the ordered concatenation of its chunks. Re-ingest matches sections by normalized `(kind, title)` plus occurrence ordinal, keeping a matching section's UUID and updating `title`, `kind`, `order` and chunks in place.
- **Chunks** are retrieval-sized passages inside exactly one section (target 400–700 tokens, 10–15 % overlap, never crossing a section boundary). Chunks are what semantic and full-text search match on; hits are grouped back under their paper. Chunks carry no user data and are always replaced on re-ingest. In the paper reader, sections with chunks offer a **Text / Chunks** toggle that lists each chunk with its position, token count, character span and overlap with the previous chunk.
- **Figures** are extracted images (including tables) with label, caption, OCR text, page, bounding box and a blob reference for the crop. Figures appear inline in the section reader and as search results with thumbnail and caption. Re-ingest matches figures first by identical `image_blob` content hash, then by normalized label plus occurrence ordinal, keeping the UUID and updating properties in place. Unlabeled figures that match neither rule are unmatched.

## Reading content

The read-side content API serves everything needed to render a paper:

- `GET /api/v1/papers/{id}/outline` lists ordered sections and figure anchors (`image_url` is `null` when a figure has no crop).
- `GET /api/v1/sections/{id}` returns the reconstructed canonical section `text` without duplicated chunk overlap plus the ordered chunks and their character spans.
- `GET /api/v1/figures/{id}` returns caption, OCR text, page, bounding box and `image_url`; `GET /api/v1/figures/{id}/image` streams the PNG crop.
- `GET /api/v1/papers/{id}/pdf` streams the stored PDF with a strong content-hash `ETag`, `If-None-Match` caching, `HEAD` metadata requests and single byte-range requests (with `If-Range` validation).
- `GET /api/v1/papers/{id}/references` and `GET /api/v1/papers/{id}/citations` list outgoing and incoming citations with lightweight paper summaries (no author list), `parsed` or `manual` provenance and `limit`/`offset` pagination.

Paper metadata and streamed blob responses never expose storage keys, blob directories or filesystem paths; paper responses report PDF availability as `has_pdf` instead of an internal blob key. Missing papers, sections, figures and blobs return the standard `404` error envelope.

## Citations and related papers

Reference lists parsed by GROBID become `CITES` edges to papers (or stubs). There is one edge per ordered paper pair with `source` `"parsed"` or `"manual"`. Parsed writes never overwrite or duplicate a manual edge; manually adding a citation that is already parsed promotes the existing edge to manual. Stale cleanup removes only the paper's outgoing parsed edges, leaving manual, incoming and note citations untouched. On the Mistral OCR path, reference extraction is a known gap until an LLM-based extractor is added.

Given a paper, `GET /api/v1/papers/{id}/related` suggests related papers and notes from shared citations, shared categories and paper-vector similarity. Related items are a separate endpoint so they never distort search ranking.

## Reading and editing metadata

`GET /api/v1/papers` returns a paginated list envelope (`items`, `limit`, `offset`, `total`, default limit 20, max 100) and supports `status`, `year` and `category` filters. The `category` filter takes a category UUID and includes all descendant categories in the taxonomy tree. `GET /api/v1/papers/{id}` returns the paper's effective metadata fields, identifiers, status, `has_pdf`, `manual_fields`, ordered `authors` and `category_ids`, plus your `rating` (or `null`). Each author has `{id, name, orcid, openalex_id}` (the identifiers may be `null`), listed in authored order with `[]` when the paper has no authors. List items include the same `authors`, `has_pdf`, `category_ids` and `rating`. The internal `auto_*` shadow values and the internal `pdf_blob` storage key are not returned.

`PATCH /api/v1/papers/{id}` lets you correct `title`, `venue`, `year` and `abstract` by hand. Omitted fields stay unchanged; a non-null value becomes the effective value and is added to `manual_fields`; an explicit `null` removes the field from `manual_fields` and immediately restores the last automatic value (or removes the property when no automatic value exists). Values must be non-empty (send `null` to revert). Only those four fields are editable, and `manual_fields` accepts no other names; unsupported fields such as `pdf_blob` are rejected with a validation error that does not echo the submitted value. The response carries the same ordered `authors` list and `has_pdf` flag as paper reads.

Manual fields are not overwritten by ingestion or re-ingestion. Manual citations are marked separately from parsed ones and are preserved when references are re-parsed. Derived content (authors, sections, chunks, figures and parsed citation edges) is replaced atomically by the structure writer; validation failures or errors roll back the whole write. Shared authors still connected to other papers (or carrying other relationships) are kept. See [ADR 0004](../adr/0004-graph-data-model.md) and [ADR 0016](../adr/0016-reingest-preservation-and-stub-merge.md).
