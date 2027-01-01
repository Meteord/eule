---
title: Development
description: Repository layout, workflow and conventions for contributors and coding agents.
---

# Development

This section is for contributors, maintainers and coding agents working on Eule. The working instructions for agents are in [`AGENTS.md`](https://github.com/Meteord/eule/blob/main/AGENTS.md); the design is in [Architecture](../architecture.md) and the decisions in [Decision records](../adr/index.md).

## Repository layout

```
backend/                 uv project: FastAPI app, worker, tests, evals
  app/api/               routers and request/response schemas
  app/core/              settings (env), security
  app/graph/             Neo4j driver, repositories, schema/index setup — all Cypher
  app/ingest/            source adapters and pipeline stages (to be added)
  app/search/            embedding spaces, providers, retrieval, fusion (to be added)
  app/workers/           queue consumer / job definitions (to be added)
  tests/
  evals/                 retrieval evaluation corpus, metrics and opt-in runner
frontend/                pnpm project: Vue 3 + Vite + TypeScript SPA (Vuetify 3)
  src/api/               typed fetch client, types, query keys, resource hooks
  src/pages/             route components (placeholders for now)
  src/features/          domain components/composables (shell/)
  src/components/        shared loading/error/empty states
  src/composables/       notifications and mutation helpers
  src/router/            route records and history router
  tests/                 Vitest unit/component tests (fetch mocked)
docs/                    this documentation site (architecture.md, adr/, guide/, operations/, development/)
infra/compose.yaml       Podman compose stack: neo4j + rustfs + grobid
.env.example             documented environment variables
.github/                 issue/PR templates, CI, Trivy and Docs workflows
AGENTS.md                working instructions for coding agents
```

## Getting set up

Git hooks are managed with [pre-commit](https://pre-commit.com/) and block direct commits to `main`:

```bash
uv tool install pre-commit   # once per machine, if not installed yet
pre-commit install
pre-commit run --all-files
```

The hooks cover whitespace and file hygiene, YAML checks, secret scanning (detect-secrets), and ruff and ty for `backend/`. CI repeats the hooks, runs gitleaks over history and runs Trivy for vulnerabilities, misconfigurations and secrets.

Backend and frontend commands (`uv sync`, `uv run fastapi dev`, `uv run pytest`, `uv run ruff check .`, `uv run ty check`, `pnpm install`, `pnpm dev`, `pnpm test`, `pnpm lint`, `pnpm typecheck`, `pnpm build`) are listed in [`AGENTS.md`](https://github.com/Meteord/eule/blob/main/AGENTS.md) and [Operations → Local stack](../operations/local-stack.md); see [Frontend](./frontend.md) for the SPA layout, API client and testing conventions. Containers are Podman only — never `docker`. Backend integration tests start disposable Neo4j or RustFS containers with Podman and are skipped when Podman or the required image (`neo4j:5-community`, `rustfs/rustfs:1.1.0`) is unavailable; the API applies the schema and seeds the local user at startup.

## Workflow

1. Work on a branch and open a pull request; `no-commit-to-branch` blocks commits to `main` locally.
2. Keep `pre-commit run --all-files` clean and CI green (pre-commit, gitleaks, Trivy, docs build when `docs/` changes).
3. Reviewers: CodeRabbit reviews pull requests (`.coderabbit.yaml`); Renovate keeps dependencies updated.
4. Significant or expensive-to-reverse decisions get an ADR in `docs/adr/` (template in [ADR 0001](../adr/0001-record-architecture-decisions.md)); accepted ADRs are superseded, never rewritten. Update the index table in `docs/adr/index.md` and `docs/architecture.md` when the design changes.
5. Update these docs when behavior or setup changes — see [Working on these docs](./docs.md).

## Conventions worth knowing

- **Python:** 3.12+, FastAPI, pydantic v2, ruff, ty, pytest; `uv` is the only Python package manager (no pip, poetry or requirements.txt).
- **Configuration:** `EULE_*` environment variables in `backend/app/core/config.py` via pydantic-settings; add new variables to `.env.example` and [Configuration](../operations/configuration.md). Never commit `.env` or API keys.
- **Cypher:** lives in `backend/app/graph/` or `backend/app/search/`, always parameterized, never string-formatted with user input. Embedding space names must be identifier-safe fragments.
- **Derived vs. user data:** re-ingest may replace sections, chunks, figures, authors and parsed citation edges, but must never delete notes, categories, ratings, manual citations or manual metadata fixes ([ADR 0004](../adr/0004-graph-data-model.md)). Cover this in tests when touching ingestion.
- **Embeddings:** go through the embedding space registry (`EULE_EMBEDDING_SPACES`) and the provider interface; never hardcode a model or write ad-hoc vector properties. A new model is a new space plus index plus backfill job ([ADR 0009](../adr/0009-embedding-spaces-and-hybrid-retrieval.md)). Tests use a fake provider.
- **External services:** GROBID via `EULE_GROBID_URL`; Mistral OCR only through the fallback gate; no OCR or embedding API calls from tests.
- **API:** REST under `/api/v1`, Pydantic schemas separate from graph records, error envelope `{"error": {"code", "message", "details"}}`, unauthenticated and bound to localhost ([ADR 0015](../adr/0015-api-conventions.md)).
- **Frontend:** Vue 3 + TypeScript + Vuetify 3 + Vue Router + `@tanstack/vue-query`; no Tailwind, no Pinia. Server state belongs in the query cache, ephemeral UI state in composables. Relative `/api/v1` URLs through the typed client, error envelope handling and the shared states are described in [Frontend](./frontend.md).

The full, authoritative list is [`AGENTS.md`](https://github.com/Meteord/eule/blob/main/AGENTS.md).
