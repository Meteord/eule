# 0020. Graph-aware retrieval over the curated knowledge graph

- Status: Accepted
- Date: 2026-12-31

## Context

Hybrid search (ADR 0009, issue #38) answers "which passages look like this query". Many research questions are relational or multi-hop instead: which papers build on this one, which notes disagree with a claim, which papers connect two topics, or what evidence supports a note. Flat top-k retrieval misses connected evidence, and the graph expansion already anticipated for related papers was deliberately kept out of search ranking.

Graph RAG systems such as Microsoft GraphRAG and LightRAG build an LLM-extracted entity graph at indexing time. That is expensive, has no good incremental-update story, and would duplicate a graph Eule already curates: typed citations, authors, sections, figures, categories, notes, typed note links and (per ADR 0017) structured claims. The library is small (about a hundred papers), so graph computations are cheap. The literature also shows graph methods help mainly multi-hop and associative questions while plain hybrid search is competitive on single-fact lookup, so graph retrieval must be additive, deterministic where possible, and measured against the evaluation set (ADR 0009, issue #39).

## Decision

**Two-stage retrieval: anchors then walk.** Deterministic hybrid search (ADR 0009) produces anchor nodes for the query. Mentions of a paper title, DOI/arXiv/OpenAlex identifier, author or category in the query resolve directly to graph nodes and join the anchor set. A deterministic walk then expands from anchors over the curated graph. Chunks stay the evidence unit, not walk nodes: the walk operates on `Paper`, `Section`, `Note`, `Figure`, `Category` and `Author`.

**Only the curated graph, including derived edges computed on read.** Explicit edges come from the stored model: `CITES` (forward and backward), `AUTHORED`, `HAS_SECTION`, `HAS_FIGURE`, `PART_OF`, typed note links (`SUPPORTS`, `CONTRADICTS`, `REFINES`, `RELATED_TO`), note `CITES`, `IN_CATEGORY` with descendants, `RATED` as a weak signal and structured claim subject/predicate/value when present. Derived edges are computed per request and never written: co-citation, bibliographic coupling, shared author, shared category, shared claim subject/predicate and vector kNN over paper/note embeddings. No new labels, relationships, indexes or migrations, and no LLM-extracted second graph. At this graph size no GDS plugin, GNN or learned retriever is needed.

**Weighted bounded expansion first.** Expansion starts from weighted anchors, follows at most a small hop count within a node budget, applies per-edge-type weights and decay, and returns nodes ranked by score with the path and reason that produced them. Traversal is cycle-safe, deterministic and explainable. Personalized PageRank is an evaluated variant only if it beats weighted expansion on the evaluation set. Weights and budgets live in configuration with code defaults and are tuned through evals, not taste.

**Where it lives.** The retrieval service is in `backend/app/search/`; all Cypher lives in `backend/app/graph/` or `backend/app/search/` and stays parameterised. The first HTTP surface is `GET /api/v1/papers/{id}/related` (shared citations/categories, note and claim links, vector similarity). `GET /api/v1/search` stays deterministic and unchanged; graph expansion may appear there later only as an explicit `expand=graph` option behind evals. Agent tools use the same walk service (ADR 0022).

**Evaluation.** Multi-hop and relational eval queries record expected nodes, not only expected answers. Anchors-only and anchors-plus-walk are compared per query category; weights or PageRank are adopted only on measured improvement.

## Consequences

- Graph retrieval reuses curated user data with no LLM indexing cost, no stale extracted graph and explainable paths that the UI and agent can show.
- Walk quality depends on graph connectivity: unresolved stubs, unlinked notes and uncategorised papers weaken paths, which is a data-quality signal rather than a modelling problem.
- Derived edges cost a per-request graph computation; that is negligible at the current size and is revisited if the library grows by orders of magnitude.
- The data model and search ranking stay untouched; the related-paper endpoint has a clear graph-native design.
- Structured claim edges activate automatically once claim extraction (ADR 0017) and contradiction surfacing (ADR 0018) exist; no schema change is required.
