# 0012. Defer Zotero integration; keep the source adapter interface

- Status: Accepted
- Date: 2026-12-31

## Context

Zotero could supply metadata, PDFs, collections, notes and annotations, either via the Zotero Web API (API key) or the local Zotero 7 API. It is a natural source for a research knowledge base. However, the first iteration must validate the graph model, parsing and retrieval, and Zotero adds assumptions about sync direction, deletions, collection mapping and identity that are better decided once the core works.

## Decision

- **No Zotero integration in the first iteration.**
- Ingestion sources share one **source adapter interface** (`backend/app/ingest/sources/`); upload, URL and identifier lookup implement it.
- `Paper.zotero_key` stays reserved in the graph model and is part of the identity priority order (ADR 0004), so an adapter can be added without a migration.
- Papers are ingested with DOI/arXiv/OpenAlex metadata and open-access PDFs.
- The concrete Zotero mode (Web API, local API, both), sync direction and handling of deletions/notes remain a follow-up issue.

## Consequences

- No Zotero annotations/collections until the adapter exists; those are copied as notes/categories when it does.
- The adapter interface needs to be designed now for a non-upload source (metadata + PDF fetch), which the identifier source already exercises.
- Identity handling must stay consistent: a Zotero item's `zotero_key` will be stored alongside DOI/arXiv ids rather than as a second paper.
- Zotero sync semantics (one-way pull vs. updates both ways) are undecided and must be an ADR when the work starts.
