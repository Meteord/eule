---
title: Search
description: Hybrid full-text and semantic search over papers, notes and figures.
---

# Search

Search is the main way you use Eule. One endpoint searches papers, notes, figures and chunks together:

`GET /api/v1/search`

| Parameter      | Values                                                                                                            |
| -------------- | ----------------------------------------------------------------------------------------------------------------- |
| `q`            | the query text (treated as literal search text, never raw Lucene syntax)                                          |
| `mode`         | `hybrid` (default), `keyword`, `semantic`                                                                         |
| `types`        | subset of `paper`, `note`, `figure` (comma-separated or repeated; default all)                                    |
| `top_k`        | number of fused hits to return per page (default `EULE_RETRIEVAL_TOP_K`, max 100)                                 |
| `offset`       | zero-based offset into the fused ranking (default 0); `offset + top_k` must be at most 500                        |
| `category`     | category id, including all descendant categories                                                                  |
| `year_from`    | minimum paper year (inclusive)                                                                                    |
| `year_to`      | maximum paper year (inclusive)                                                                                    |
| `author`       | case-insensitive author name substring                                                                            |
| `paper_id`     | restrict results to one paper and notes/figures attached to it                                                    |
| `section_kind` | restrict to a section kind: `abstract`, `introduction`, `methods`, `results`, `discussion`, `references`, `other` |
| `debug`        | `true` returns the per-source ranks and scores used for tuning                                                    |

The response is `{"query", "mode", "top_k", "offset", "total", "hits"}`. `top_k`
is the requested page size, `offset` is echoed back, and `total` is the number
of distinct fused hits in the retrieved depth window (`offset + top_k`
candidates per source), not a corpus-wide count; it can grow when a request asks
for a deeper window. Each hit has a discriminated `type` (`paper`, `note`,
`figure`), `id`, fused RRF `score`, `snippet`, typed `payload` (paper context,
section/chunk context for chunk hits, note title/kind, or figure caption/image
URL) and `debug` with each contributing source's rank, raw score and RRF
contribution when `debug=true`. Embedding failures return the standard `502`
error envelope instead of falling back to keyword search.

Pagination keeps existing `top_k`-only calls unchanged (`offset` defaults to
0). For a request, every source returns its ranked prefix of length
`offset + top_k`, so RRF ranks stay global 1-based source ranks (never rebased
to the page), and the deterministic `(-score, type, id)` ordering is sliced
`[offset, offset + top_k)`. The maximum retrieval depth is 500; larger
`offset + top_k` values return `422`, and offsets past the end return `200`
with an empty `hits` list. Empty pages and repeated requests are stable; because
deeper prefixes can add RRF contributions to an already-returned hit, scores
and ordering near a page boundary can shift when a later request uses a deeper
window. Use filters to narrow results beyond the depth limit.

Semantic search needs at least one configured embedding space
(`EULE_EMBEDDING_SPACES`; see
[Configuration](../operations/configuration.md#embedding-spaces)). With the
default empty registry, `mode=keyword` works normally, `mode=hybrid` returns
keyword-only results, and `mode=semantic` returns an empty `200` response with
no hits.

The `/` page of the SPA offers the query input, mode, type and filter controls, and result cards for papers, notes and figures (with thumbnails).

## How a query runs

1. The query is embedded once per applicable embedding space (for figures: the text space for captions and OCR text, and an image-capable multimodal space for figure crop vectors, if configured). Queries and documents use the provider task hint where the provider supports it.
2. Full-text queries (Neo4j Lucene indexes) and vector queries (one per index, `offset + top_k` candidates each) run in parallel; filters are applied in the surrounding Cypher query (with over-fetching when filters are active).
3. Candidate lists are fused with Reciprocal Rank Fusion (`score = Σ 1/(k + rank)`, `k = 60`) in the application layer. `keyword` and `semantic` modes are the same pipeline with one source disabled.
4. Hits are hydrated and grouped: chunk hits collapse under their paper and section, keeping the best chunk and score. The typed results are `paper`, `note` and `figure`, each with snippet, score and context; figure hits carry an image and caption.

## Finding figures with text

Figures are indexed twice: caption plus OCR text in the text space, and the figure crop in the multimodal image space. A text query runs against both and the lists are fused, so a figure is found through its wording as well as its visual content. If no image-capable space (or adapter) is configured, figures are still searchable through caption and OCR text — adding the image space later needs no schema or API change; register the space and run the backfill. Embedding spaces, provider configuration and the `embedding_meta` model marker are described in [Configuration](../operations/configuration.md#embedding-spaces).

## Related papers

`GET /api/v1/papers/{id}/related` returns papers related to one paper through the curated graph, with
explainable reasons: citations forward/backward, co-citation, bibliographic coupling, shared authors or
categories, typed note and claim links, note citations, rating signal and vector similarity. Derived
relations are computed on read and the endpoint writes nothing to the graph. Results are deterministic
and paginated with the standard list envelope:

```json
{
    "items": [
        {
            "id": "…",
            "title": "…",
            "year": 2020,
            "venue": "ACL",
            "score": 0.245,
            "reasons": [
                {
                    "type": "shared_category",
                    "description": "Shares a category with the seed paper: Retrieval",
                    "detail": "Retrieval"
                }
            ]
        }
    ],
    "limit": 10,
    "offset": 0,
    "total": 1
}
```

Query parameters are `limit` (1–100, default 10) and `offset` (default 0). A missing paper returns the
standard `404` error envelope; invalid parameters return `422`. Walk weights, decay, hop and node
budgets are configured with `EULE_GRAPH_WALK_*` settings (see
[Configuration](../operations/configuration.md#reference)). `GET /api/v1/search` ranking is unchanged.

## Retrieval quality

Retrieval quality is evaluated with a seed corpus and query set in `backend/evals/` (expected papers, sections, notes and figures; optional filters and graded relevance). The opt-in runner seeds the corpus and computes recall@k, MRR and nDCG@10 per mode and result type. Any change to chunking, indexes, fusion or embedding models is measured against it. Details are in [ADR 0009](../adr/0009-embedding-spaces-and-hybrid-retrieval.md), [ADR 0010](../adr/0010-multimodal-figure-retrieval.md) and [Retrieval evaluation](../development/retrieval-evaluation.md).
