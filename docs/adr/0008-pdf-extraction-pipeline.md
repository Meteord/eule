# 0008. PDF extraction: GROBID primary, Mistral OCR fallback, PyMuPDF for assets

- Status: Accepted
- Date: 2026-12-31

## Context

Papers must become structured content: section hierarchy with text, figure captions, figure images, and a reference list that becomes `CITES` edges. Most papers are born-digital with a text layer; some are scanned or badly encoded. GROBID is the established tool for scholarly PDFs (TEI with header, body sections, figure captions, references) but adds a Java service and can fail or produce thin output on unusual files. Mistral OCR is a strong general document OCR API, returns Markdown per page, and needs no local service, but is a paid external call and does not give scholarly structure. PyMuPDF is a fast local library for rendering pages, reading the text layer and extracting/cropping images.

## Decision

One parser interface with two implementations, selected by a **quality gate**:

1. **Primary — GROBID** (compose service, `EULE_GROBID_URL`): extract header metadata, section hierarchy and text, figure captions with page/coordinates, and the reference list. Persist as `Section`, `Chunk`, `Figure`, and `CITES` edges/stubs.
2. **Fallback — Mistral OCR** (`EULE_MISTRAL_API_KEY`, `EULE_MISTRAL_OCR_MODEL`): triggered when GROBID errors or times out, returns no usable body text below a configurable token threshold, the PDF has no text layer, or GROBID output fails validation. Pages are rendered to images with PyMuPDF, sent to Mistral OCR, and the returned Markdown per page is split into sections on headings (paragraph windows when there are none).
3. **PyMuPDF always** handles embedded-image extraction, page rendering and figure crops (from GROBID coordinates, or from image regions found in the OCR path). Figure crops go into the blob store; caption/OCR text and image vectors are indexed per ADR 0010.

All extraction runs in the worker, never in a request. The quality gate, model names and URL are configuration. Parser outputs are stored via the common graph model so downstream stages do not know which parser produced them.

## Consequences

- Good structure on normal papers without per-paper cost, with a safety net for scanned or odd documents. PDF content is sent to Mistral only on the fallback path; this is accepted (cloud OCR was requested).
- GROBID adds a Java container (roughly 2–4 GB memory); it stays local and can be restarted independently.
- Known gap: the reference list is parsed only from GROBID. Papers handled by Mistral OCR get no citation edges until an LLM reference extractor is added (follow-up issue).
- Gate thresholds need tuning against real papers; extraction results are fixtures in tests and docs.
- Parser or model changes alter derived content and should be followed by re-ingest (safe, see ADR 0004) and, if retrieval changes, an evaluation run (ADR 0009).
