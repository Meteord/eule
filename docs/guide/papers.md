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

An unresolved citation creates a **stub** paper (`status = 'stub'`) with whatever metadata the reference provided. Ingesting the real paper later upgrades the same node in place. If a stub turns out to duplicate an existing paper, a merge routine moves its relationships and deletes the stub.

## Status lifecycle

A paper's `status` reflects the furthest ingestion stage reached:

`stub` → `queued` → `fetching` → `parsing` → `embedding` → `ready`

Failures set `status = 'failed'` and store the reason in `ingest_error`. A failed or partial paper can be retried with `POST /api/v1/papers/{id}/reingest`.

## Structure

- **Sections** split a paper into structural units: `abstract`, `introduction`, `methods`, `results`, `discussion`, `references`, `other`. A section's text is the ordered concatenation of its chunks.
- **Chunks** are retrieval-sized passages inside exactly one section (target 400–700 tokens, 10–15 % overlap, never crossing a section boundary). Chunks are what semantic and full-text search match on; hits are grouped back under their paper.
- **Figures** are extracted images (including tables) with label, caption, OCR text, page, bounding box and a blob reference for the crop. Figures appear inline in the section reader and as search results with thumbnail and caption.

## Citations and related papers

Reference lists parsed by GROBID become `CITES` edges to papers (or stubs). On the Mistral OCR path, reference extraction is a known gap until an LLM-based extractor is added.

Given a paper, `GET /api/v1/papers/{id}/related` suggests related papers and notes from shared citations, shared categories and paper-vector similarity. Related items are a separate endpoint so they never distort search ranking.

## Editing metadata

`PATCH /api/v1/papers/{id}` lets you correct title, venue, year and abstract by hand. Manual corrections survive re-ingestion; derived content (sections, chunks, figures, parsed citation edges) is replaced. See [ADR 0004](../adr/0004-graph-data-model.md).
