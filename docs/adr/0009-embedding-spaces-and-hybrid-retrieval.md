# 0009. Embedding spaces, chunking and hybrid retrieval

- Status: Accepted
- Date: 2026-12-31

## Context

Retrieval is the main value of Eule: researchers must find relevant papers, passages, notes and figures from natural language, not only exact keywords. Embedding models are external cloud APIs (local models were ruled out for now), the concrete provider is chosen at implementation time, and models will change. Text passages, notes and figures need different representations, and a figure must be findable through its visual content as well as its caption. A model change must not require a rewrite or downtime.

## Decision

**Embedding spaces.** Embeddings are described by named *spaces* declared in configuration (`EULE_EMBEDDING_SPACES`) and validated by a registry at startup. Each space has a name, provider, model, dimension and modalities. First set: `text` (text → text) and `image` (multimodal, text and image in one space; ADR 0010). Each `(label, space)` gets a vector property `emb_<space>` and a Neo4j vector index `vec_<label>_<space>` whose dimension comes from the registry. All calls go through one provider interface with typed inputs and query/document task hints.

**Model changes.** Register a new space (e.g. `text_v2`), create the index, run a backfill job that embeds all covered nodes, switch the query config, then drop the old space. Nodes record the producing model in `embedding_meta`. No in-place dimension changes.

**Chunking.** Structure-aware: split within sections on paragraph/sentence boundaries, target 400–700 tokens with 10–15 % overlap, never crossing section boundaries, merging tiny fragments. The embedding input for a chunk is paper title + section path + chunk text; stored `Chunk.text` stays clean. Paper vector = title + abstract; note vector = title + body; figure text vector = caption + OCR text.

**Hybrid retrieval.** `mode=hybrid|keyword|semantic`. A query runs full-text queries (Neo4j Lucene) and vector queries (per applicable index, `top_k` each, over-fetching when filters apply) in parallel; filters are applied in Cypher. Candidates are fused in the application layer with Reciprocal Rank Fusion (`Σ 1/(k + rank)`, `k = 60`), deduplicated and grouped (chunk hits collapse to paper/section with best snippet). `keyword`/`semantic` are the same pipeline with one source off. Related-item discovery via citations/categories is a separate endpoint and never part of the search score.

**Evaluation.** `backend/evals/` holds a seed query set with expected papers/sections/figures and a runner computing recall@k, MRR and nDCG@10 per modality. Every change to chunking, indexing, fusion or embedding model is evaluated against it.

## Consequences

- The embedding provider is swappable; changing models is an operational job (backfill) rather than a redesign, and old and new spaces can coexist during cutover.
- More moving parts than a single hardcoded model: registry, index creation per space, backfill job, `embedding_meta`. Space names must be identifier-safe because they become property and index names.
- Each query costs embedding API calls (one per applicable space); results need caching later.
- Retrieval development requires network/API keys; tests use a fake provider with tiny vectors so unit and integration tests stay offline.
- Evaluation set maintenance is ongoing; without it, tuning chunk size or fusion weights is guesswork.
- RRF and reranking live in Python, which is easy to test and change; if result volume grows, candidates can be pre-filtered in Cypher.
