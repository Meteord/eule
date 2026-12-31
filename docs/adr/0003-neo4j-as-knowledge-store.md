# 0003. Neo4j as the only knowledge store

- Status: Accepted
- Date: 2026-12-31

## Context

The core data is highly connected: papers cite papers, notes hang off papers/sections/notes, categories form a tree, figures belong to papers, users rate and author content. On top of that, retrieval needs full-text search and vector similarity over text passages and figure images. The obvious alternatives:

1. PostgreSQL with relations, `pgvector`, recursive CTEs for graph traversal, `tsvector` for full-text.
2. Neo4j plus a dedicated vector database and/or search engine.
3. Neo4j alone, using its native full-text and vector indexes.

Scale is tiny (two researchers, likely thousands of papers and tens of thousands of chunks). Simplicity of operations matters more than raw performance.

## Decision

Use **Neo4j 5 (community)** as the only knowledge store. Use its **native full-text indexes** (Lucene) and **native vector indexes** for retrieval. Do not add a separate vector database (Qdrant, pgvector, …) or search engine (Elasticsearch, …). Rank fusion between full-text and vector results is implemented in the application layer (ADR 0009).

Operational state that is not knowledge — the job queue — stays in SQLite (ADR 0007). User credentials are not stored yet (ADR 0006).

## Consequences

- One datastore to run, back up and reason about; no consistency issues between a graph and an external vector/search index.
- Retrieval is limited to what Neo4j offers: approximate nearest-neighbour vector indexes with a fixed dimension per index, Lucene query syntax for full-text, no in-engine hybrid scoring or reranking. That is sufficient at this scale; fusion and optional reranking live in Python.
- Every `(label, space)` combination needs its own vector index with a dimension fixed at creation; changing an embedding model means a new space and a backfill (ADR 0009).
- Community edition has no clustering or online backups; sufficient for a local, single-instance deployment. Neo4j-specific Cypher is concentrated in `backend/app/graph/` and `backend/app/search/` so that the rest of the code is storage-agnostic.
- Revisit if corpus size or query volume outgrow a single Neo4j instance, or if Neo4j's vector search quality proves insufficient.
