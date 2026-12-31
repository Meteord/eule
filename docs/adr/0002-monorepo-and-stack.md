# 0002. Monorepo layout and core stack

- Status: Accepted
- Date: 2026-12-31

## Context

One small application with a Python backend, a Vue frontend and a few infrastructure files. A team of one or two researchers plus coding agents needs one repository, unambiguous tooling, and as few competing tools as possible. Requirements from the project brief: small Python FastAPI service, `uv` for Python, Vue with Vite, a standard UI component library (no Tailwind), no Pinia, Podman rather than Docker.

## Decision

Single repository with three top-level areas (created as the project is scaffolded):

```
backend/    FastAPI service, worker, tests, evals (uv project)
frontend/   Vue 3 SPA (pnpm project)
infra/      compose.yaml for local dependencies, later Containerfiles/scripts
docs/       architecture.md, adr/
AGENTS.md   working instructions for coding agents
```

**Backend:** Python 3.12+, FastAPI, pydantic v2, `uv` as the only Python tool (no pip, poetry, requirements.txt), `ruff` for lint and format, `pytest` for tests. Layering: `app/api` (routers, request/response schemas), `app/core` (settings, security), `app/graph` (Neo4j driver and repositories, all Cypher), `app/ingest` (source adapters, pipeline), `app/search` (embedding spaces, retrieval), `app/workers` (queue consumer), `evals/` (retrieval evaluation).

**Frontend:** Vue 3, Vite, TypeScript, Vuetify 3 as the UI component library, Vue Router, `@tanstack/vue-query`, `pnpm` as package manager. No Tailwind, no Pinia (see ADR 0013).

**Infra:** Podman with a compose provider, `infra/compose.yaml` (see ADR 0014). No Docker-specific commands or file names.

## Consequences

- One checkout, one place for docs, issues and CI.
- Two package managers (`uv`, `pnpm`) with lockfiles; no shared package between backend and frontend. Frontend types can later be generated from the OpenAPI schema.
- No frontend/backend type sharing now; API changes are caught by the OpenAPI schema and tests.
- Adding a library means using `uv add` or `pnpm add`; ad-hoc installation is not allowed.
