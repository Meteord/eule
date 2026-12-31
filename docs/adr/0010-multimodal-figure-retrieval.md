# 0010. Multimodal figure embeddings and text-to-figure retrieval

- Status: Accepted
- Date: 2026-12-31

## Context

Figures, tables and diagrams are extracted as images and should be findable by text. Text in a figure (labels, axis text) is partly captured by captions; the visual content is not. A text-only index over captions misses figures whose meaning is pictorial, and OCR only covers text that appears in the image. The project explicitly wants multidimensional / multimodal embeddings for images.

## Decision

- Every extracted `Figure` gets **two representations**:
    1. **Text representation:** `caption + OCR text` embedded in the `text` space (same as chunks).
    2. **Image representation:** the figure crop embedded in an image-capable multimodal embedding space (`image`), which accepts both images and text queries in the same vector space.
- Figure crops are produced by PyMuPDF (from GROBID coordinates or OCR-path image regions), stored as blobs (ADR 0011) and served by `GET /api/v1/figures/{id}/image`.
- A text search is embedded in both the text space and the multimodal space; both candidate lists are fused with the same RRF logic as other results (ADR 0009). A figure hit returns the image, caption, paper and page context.
- **Graceful degradation:** if the registry has no image-capable space configured (or the provider lacks image support), figures are indexed and searched through caption/OCR text only. No schema or API change is needed to add the image space later; it is a new space plus a backfill of figure crops.
- **Future, enabled by the same layout:** query-by-image (upload an image, embed it in the image space), additional figure-level spaces (e.g. page images, chart-specific models) as new named spaces.

## Consequences

- Figures become first-class retrieval results, not just attachment metadata; multimodal queries work through the regular search endpoint.
- Embedding figures costs extra API calls and requires a provider that supports images; tests use the fake provider with an image modality stub.
- Crop quality matters: bad coordinates or multi-panel figures hurt image embeddings. Page/bbox data is kept on `Figure` so crops can be regenerated without re-parsing the paper.
- Vector dimension and index setup for the image space follow ADR 0009 rules (one index per label × space).
- "Multidimensional" is implemented as multiple named spaces (text, image, later others), not as Matryoshka truncation or multi-vector/ColBERT representations; those can be added as new space types if needed.
