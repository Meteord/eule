# 0004. Graph data model

- Status: Accepted
- Date: 2026-12-31

## Context

We need to store papers, their extracted structure, figures, researcher notes and the relations between all of them. The structure extracted from PDFs can change when parsers improve, while notes, categories and ratings are irreplaceable user data. Papers can be known only as references before they are ingested.

## Decision

**Labels and key properties**

- `Paper` — `id`, `title`, `abstract`, `year`, `venue`, `type`, `doi`, `arxiv_id`, `openalex_id`, `zotero_key` (reserved), `external_ids` (map for other schemes), `status`, `source`, `pdf_blob`, `ingest_error`, timestamps, `embedding_meta`, `emb_<space>`.
- `Author` — `id`, `name`, `orcid`, `openalex_id`.
- `Section` — `id`, `title`, `kind`, `order`. Section text is the ordered concatenation of its chunks.
- `Chunk` — `id`, `text`, `order`, `token_count`, `embedding_meta`, `emb_<space>`.
- `Figure` — `id`, `label`, `caption`, `ocr_text`, `page`, `bbox`, `image_blob`, `order`, `embedding_meta`, `emb_<space>`.
- `Note` — `id`, `kind` (`note|claim|annotation|summary`), `title`, `body` (Markdown), timestamps, `embedding_meta`, `emb_<space>`. Details in ADR 0005.
- `Category` — `id`, `name`, `description`.
- `User` — `id`, `name`, `created_at` (ADR 0006).

**Relationships**

- `(:Author)-[:AUTHORED {position}]->(:Paper)`
- `(:Paper)-[:HAS_SECTION {order}]->(:Section)`, `(:Section)-[:HAS_CHUNK {order}]->(:Chunk)`
- `(:Paper)-[:HAS_FIGURE {order}]->(:Figure)`
- `(:Paper)-[:CITES {source, context?}]->(:Paper)`
- `(:Note)-[:PART_OF]->(:Paper|:Section|:Figure|:Note)`, `(:Note)-[:CITES {source}]->(:Paper)`, argument links between notes (ADR 0005)
- `(:Paper|:Note)-[:IN_CATEGORY]->(:Category)`, `(:Category)-[:SUBCATEGORY_OF]->(:Category)`
- `(:User)-[:WROTE]->(:Note)`, `(:User)-[:RATED {relevance}]->(:Paper|:Note)`

**Rules**

- All node ids are opaque UUIDs, never derived from content or metadata.
- Canonical identifiers (`doi`, `arxiv_id`, `openalex_id`, `zotero_key`) are top-level nullable properties with uniqueness constraints so deduplication can rely on the database; remaining identifiers live in `external_ids`. `Paper.status` ∈ `stub|queued|fetching|parsing|embedding|ready|failed`.
- **Identity priority:** DOI (normalized lowercase) → arXiv ID → OpenAlex ID → `zotero_key` → fuzzy title+year+author (suggestion only, never auto-merge).
- **Stubs:** an unresolved reference becomes a `Paper` with `status='stub'` and the reference metadata. Ingesting that paper later upgrades the same node. A stub found to duplicate an existing paper is merged by moving relationships and deleting the stub.
- **Derived vs. user data:** sections, chunks, figures, authors and content-derived `CITES` edges are derived and may be replaced on re-ingest. Notes, categories, ratings, manual `CITES` edges and manual metadata corrections are user data and are never removed by re-ingest.
- **Indexes:** uniqueness constraints on ids and on identifier properties; full-text indexes on `Paper(title, abstract)`, `Chunk(text)`, `Note(title, body)`, `Figure(caption, ocr_text)`; vector indexes per `(label, space)` (ADR 0009). Schema and index creation is idempotent and runs at startup/migration.

## Consequences

- Rich graph queries (subnotes inheriting citation context, shared-topic similarity, category trees) are natural; retrieval needs joins only for display context.
- Re-ingest logic must strictly separate derived from user data; tests should cover that re-ingesting a paper keeps notes, categories and ratings.
- Stub merging is a manual/maintenance operation that needs a tested repository function.
- Schema changes need migration scripts; graph migrations are kept small and explicit.
