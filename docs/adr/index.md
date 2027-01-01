# Architecture Decision Records

Decisions are recorded following [ADR 0001](0001-record-architecture-decisions.md). Accepted ADRs are superseded, not rewritten.

| #                                                     | Title                                                                    | Status                                                   |
| ----------------------------------------------------- | ------------------------------------------------------------------------ | -------------------------------------------------------- |
| [0001](0001-record-architecture-decisions.md)         | Record architecture decisions                                            | Accepted                                                 |
| [0002](0002-monorepo-and-stack.md)                    | Monorepo layout and core stack                                           | Accepted                                                 |
| [0003](0003-neo4j-as-knowledge-store.md)              | Neo4j as the only knowledge store                                        | Accepted                                                 |
| [0004](0004-graph-data-model.md)                      | Graph data model                                                         | Accepted                                                 |
| [0005](0005-notes-and-argument-model.md)              | Notes and argument model                                                 | Accepted                                                 |
| [0006](0006-local-identity-and-deferred-auth.md)      | Local-only identity and deferred authentication                          | Accepted                                                 |
| [0007](0007-async-ingestion-worker-and-queue.md)      | Asynchronous ingestion via worker process and SQLite queue               | Accepted                                                 |
| [0008](0008-pdf-extraction-pipeline.md)               | PDF extraction: GROBID primary, Mistral OCR fallback, PyMuPDF for assets | Accepted                                                 |
| [0009](0009-embedding-spaces-and-hybrid-retrieval.md) | Embedding spaces, chunking and hybrid retrieval                          | Accepted                                                 |
| [0010](0010-multimodal-figure-retrieval.md)           | Multimodal figure embeddings and text-to-figure retrieval                | Accepted                                                 |
| [0011](0011-blob-storage.md)                          | Blob storage on the filesystem behind an interface                       | Superseded by [0019](0019-s3-compatible-blob-storage.md) |
| [0012](0012-defer-zotero-integration.md)              | Defer Zotero integration; keep the source adapter interface              | Accepted                                                 |
| [0013](0013-frontend-architecture.md)                 | Frontend: Vue 3 SPA with Vuetify, query cache instead of a store         | Accepted                                                 |
| [0014](0014-local-only-deployment-with-podman.md)     | Local-only deployment with Podman                                        | Superseded by [0025](0025-containerized-local-stack.md)  |
| [0015](0015-api-conventions.md)                       | API conventions                                                          | Accepted                                                 |
| [0016](0016-reingest-preservation-and-stub-merge.md)  | Re-ingest preservation and stub merge                                    | Accepted                                                 |
| [0017](0017-evidence-gated-claims.md)                 | Evidence-gated claims                                                    | Accepted                                                 |
| [0018](0018-contradiction-surfacing.md)               | Contradiction surfacing                                                  | Accepted                                                 |
| [0019](0019-s3-compatible-blob-storage.md)            | S3-compatible blob storage with RustFS in the local stack                | Accepted                                                 |
| [0020](0020-graph-aware-retrieval.md)                 | Graph-aware retrieval over the curated knowledge graph                   | Accepted                                                 |
| [0021](0021-llm-provider-boundary.md)                 | LLM provider boundary for API-based models                               | Accepted                                                 |
| [0022](0022-agentic-graph-rag.md)                     | Agentic Graph RAG: bounded, read-only graph exploration                  | Accepted                                                 |
| [0023](0023-pydantic-ai-llm-layer.md)                 | Use PydanticAI for the LLM layer and agent runtime                       | Accepted                                                 |
| [0024](0024-figure-section-association.md)            | Figure-to-section association for inline placement                       | Accepted                                                 |
| [0025](0025-containerized-local-stack.md)             | Containerize the full local stack                                        | Accepted                                                 |
| [0026](0026-web-page-sources-and-citations.md)        | Web page sources and citations                                           | Accepted                                                 |
| [0027](0027-reference-entries-mentions-and-claims.md) | Reference entries, citation mentions and evidence-linked claims          | Accepted                                                 |

## Adding a decision

1. Copy the structure of an existing ADR: title, status, date, context, decision, consequences.
2. Use the next free number: `NNNN-short-kebab-title.md`.
3. Add a row to the table above.
4. If the decision replaces an earlier one, mark the old one `Superseded by ADR-NNNN` and link both ways.
5. Update `docs/architecture.md` where the design is described.
