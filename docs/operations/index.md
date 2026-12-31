---
title: Operations
description: Running Eule locally — stack, configuration and backups.
---

# Operations

Everything needed to run Eule on your own machine: the local dependency stack, configuration and backups. The design rationale is in [Architecture §9](../architecture.md#9-deployment-and-operations-local) and [ADR 0014](../adr/0014-local-only-deployment-with-podman.md).

::: danger Local only
The first iteration has no authentication and no TLS. The API is unauthenticated and must bind to `localhost` only — never `0.0.0.0`, never a network interface. All services bind to `127.0.0.1`. Do not expose Eule beyond your machine until authentication exists ([ADR 0006](../adr/0006-local-identity-and-deferred-auth.md)).
:::

## What runs where

| Component          | Runs as                                 | Purpose                                                                                                     |
| ------------------ | --------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `neo4j`            | Podman container (`infra/compose.yaml`) | The knowledge store: graph, full-text indexes, vector indexes                                               |
| `rustfs`           | Podman container (`infra/compose.yaml`) | S3-compatible blob store for PDFs and figure crops (`rustfs_data` volume); `rustfs-init` creates the bucket |
| `grobid`           | Podman container (`infra/compose.yaml`) | Primary scholarly PDF parser                                                                                |
| API                | Host process (`uv run fastapi dev`)     | REST API under `/api/v1`                                                                                    |
| Worker             | Host process (`huey_consumer`)          | Ingestion and embedding jobs from the SQLite queue                                                          |
| SPA                | Host process (`pnpm dev`)               | Vue 3 frontend, proxies `/api` to the API                                                                   |
| Docs site          | Host process (`pnpm dev` in `docs/`)    | This VitePress site                                                                                         |
| Mistral OCR        | External API                            | Fallback text extraction for scanned or hard PDFs                                                           |
| Embedding provider | External API                            | Vectors for all registered embedding spaces                                                                 |

Ports: docs `5174`, SPA `5173`, API `8000`, Neo4j `7687` (bolt) / `7474` (browser), GROBID `8070`, RustFS S3 API `9000` / console `9001` (all container ports bound to `127.0.0.1`).

## Sections

- [Local stack](./local-stack.md) — prerequisites, starting the containers, running the host processes.
- [Configuration](./configuration.md) — the `EULE_*` environment variables and secrets.
- [Backups](./backups.md) — what to back up and how.
