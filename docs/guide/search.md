---
title: Search
description: Hybrid full-text and semantic search over papers, notes and figures.
---

# Search

Search is the main way you use Eule. One endpoint searches papers, notes, figures and chunks together:

`GET /api/v1/search`

| Parameter | Values                                                                    |
| --------- | ------------------------------------------------------------------------- |
| `q`       | the query text                                                            |
| `mode`    | `hybrid` (default), `keyword`, `semantic`                                 |
| `types`   | `paper`, `note`, `figure`                                                 |
| filters   | category (including descendants), year range, author, paper, section kind |
| `debug`   | `true` returns the per-source ranks and scores used for tuning            |

The `/` page of the SPA offers the query input, mode, type and filter controls, and result cards for papers, notes and figures (with thumbnails).

## How a query runs

1. The query is embedded once per applicable embedding space (for figures: the text space for captions and OCR text, and an image-capable multimodal space for figure crop vectors, if configured). Queries and documents use the provider task hint where the provider supports it.
2. Full-text queries (Neo4j Lucene indexes) and vector queries (one per index, `top_k` each) run in parallel; filters are applied in the surrounding Cypher query.
3. Candidate lists are fused with Reciprocal Rank Fusion (`score = Σ 1/(k + rank)`, `k = 60`) in the application layer. `keyword` and `semantic` modes are the same pipeline with one source disabled.
4. Hits are hydrated and grouped: chunk hits collapse under their paper and section, keeping the best chunk and score. The typed results are `paper`, `note` and `figure`, each with snippet, score and context; figure hits carry an image and caption.

## Finding figures with text

Figures are indexed twice: caption plus OCR text in the text space, and the figure crop in the multimodal image space. A text query runs against both and the lists are fused, so a figure is found through its wording as well as its visual content. If no image-capable space (or adapter) is configured, figures are still searchable through caption and OCR text — adding the image space later needs no schema or API change; register the space and run the backfill. Embedding spaces, provider configuration and the `embedding_meta` model marker are described in [Configuration](../operations/configuration.md#embedding-spaces).

## Retrieval quality

Retrieval quality is evaluated with a seed query set in `backend/evals/` (expected papers, sections and figures; optional filters and graded relevance). The runner computes recall@k, MRR and nDCG@10 per modality. Any change to chunking, indexes, fusion or embedding models is measured against it. Details are in [ADR 0009](../adr/0009-embedding-spaces-and-hybrid-retrieval.md) and [ADR 0010](../adr/0010-multimodal-figure-retrieval.md).
