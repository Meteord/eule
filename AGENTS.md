# AGENTS.md

Eule is a research knowledge base for one or two researchers. Papers and metadata live in a Neo4j knowledge graph; PDFs are parsed into sections, chunks, figures and citation edges (GROBID, with Mistral OCR fallback); researchers add notes, annotations, categories and ratings; retrieval is hybrid full-text + vector search over text and figure embeddings.

**Read first:** `docs/architecture.md` (overview, data model, ingestion and retrieval flows) and the ADRs in `docs/adr/` relevant to your change. Decisions live there, not in this file. This file covers how to work in the repo.

## Repository layout

Current:

```
backend/                 uv project: FastAPI app, worker, tests, evals
  app/api/               routers and request/response schemas
  app/core/              settings (env), security
  app/graph/             Neo4j driver, repositories, schema/index setup — all Cypher
  app/storage/           BlobStore interface, filesystem and S3 implementations
  app/ingest/            source adapters and pipeline stages (to be added)
  app/search/            embedding spaces, providers, retrieval, fusion (to be added)
  app/workers/           queue consumer / job definitions (to be added)
  tests/
  evals/                 retrieval evaluation queries and runner (to be added)
frontend/                pnpm project: Vue 3 + Vite + TypeScript SPA (Vuetify 3)
  src/api/               typed fetch client, types, query keys, resource hooks
  src/pages/             route components (search, paper detail, ingest; categories placeholder)
  src/features/          domain components/hooks/composables (shell, ingest, search, papers, content, categories)
  src/components/        shared loading/error/empty states, PaperStatusChip
  src/composables/       notifications and mutation helpers
  src/router/            route records and history router
  tests/                 Vitest unit/component tests (fetch mocked)
docs/                    VitePress documentation site (pnpm project, English only)
  architecture.md        living architecture document (served at /architecture)
  adr/                   ADRs (index: docs/adr/index.md, served at /adr/)
  guide/                 user guide
  operations/            local stack, configuration (canonical env reference), backups
  development/           contributor guide and notes on the docs site
  .vitepress/            VitePress config, theme; cache and build output are gitignored
infra/compose.yaml       Podman compose stack: neo4j + rustfs + grobid + api + worker + frontend (Containerfiles)
.env.example             documented environment variables (copy to .env)
.github/                 issue/PR templates, CI, Trivy and Docs workflows
.opencode/agents/        project-local OpenCode issue workflow subagents (planner, implementer, reviewer, fixer)
.coderabbit.yaml         CodeRabbit pull request review configuration
.pre-commit-config.yaml  git hooks: secret scan, hygiene, YAML, ruff, ty
.secrets.baseline        detect-secrets baseline
.yamllint.yml            yamllint configuration
renovate.json            dependency updates (Renovate)
AGENTS.md, README.md, LICENSE
```

## Commands

**Git hooks** (once per clone; use for every change):

```bash
uv tool install pre-commit   # only if pre-commit is not installed yet
pre-commit install
pre-commit run --all-files
```

Hooks run on `git commit`. `no-commit-to-branch` blocks direct commits to `main`; work on a branch. CI repeats the hooks and runs a gitleaks secret scan.

**OpenCode issue workflow subagents:** project-local subagents live in `.opencode/agents/` using OpenCode V2 agent frontmatter (`mode: subagent`, `permissions` rules, prompt in the Markdown body):

- `issue-planner` — reads an issue, dependencies and the codebase and posts/updates a detailed `## Implementation plan` comment on the issue without editing files.
- `issue-implementer` — implements the issue on its own branch in an isolated worktree, runs checks and opens (or updates) a PR with `Closes #<issue>` without merging.
- `pr-reviewer` — reviews a PR and its linked issue/plan, runs tests, and posts a `## Review` verdict and findings without editing files, committing or merging.
- `review-fixer` — fixes review findings and failing checks on the existing PR branch, pushes commits and posts `## Review fixes` without merging.

Work through dependent issues sequentially and merge with a merge commit only after required CI checks pass and review findings are resolved. Keep orchestration outside the subagents: spawn them with the subagent tool by name, passing the issue or PR number and, when applicable, the dedicated worktree path.

**Containers — Podman only.** Never use `docker` / `docker compose` in commands, scripts or docs. Run from the repository root:

```bash
podman compose --env-file .env -f infra/compose.yaml up -d --build   # full stack; SPA on :5173
podman compose --env-file .env -f infra/compose.yaml up -d neo4j grobid rustfs rustfs-init   # deps only for host dev
podman compose --env-file .env -f infra/compose.yaml ps
podman compose --env-file .env -f infra/compose.yaml logs -f api worker frontend
podman compose --env-file .env -f infra/compose.yaml down
```

The full stack builds `backend/Containerfile` (API + worker) and `frontend/Containerfile` (pnpm build served by Caddy with `/api` proxy) and passes the root `.env` to the containers while overriding internal service URLs. See `docs/operations/local-stack.md`.

(If `podman compose` is not available, `podman-compose` works; if the compose provider ignores `--env-file`, export the variables from `.env` first.)

**Backend**:

```bash
cd backend
uv sync                          # install/refresh env from uv.lock
uv add <package>                 # runtime dependency — never pip install
uv add --dev <package>
uv run fastapi dev app/main.py   # API on :8000
uv run huey_consumer app.workers.huey -w 2   # worker (module path per scaffolding)
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run ty check
```

Graph integration tests start a disposable Neo4j container with Podman and skip when Podman or the image is unavailable; pull `docker.io/library/neo4j:5-community` before running them. The API applies the Neo4j schema and seeds the local user at startup.

**Frontend** (pnpm project in `frontend/`, Node 22+):

```bash
cd frontend
pnpm install
pnpm dev             # Vite on :5173, proxies /api to :8000
pnpm test            # Vitest; fetch is mocked — no network
pnpm lint            # ESLint + prettier --check
pnpm typecheck       # vue-tsc --noEmit
pnpm build           # typecheck + vite build
pnpm fix             # eslint --fix + prettier --write
```

**Docs** (VitePress site in `docs/`, pnpm only):

```bash
cd docs
pnpm install
pnpm dev          # http://localhost:5174/eule/
pnpm build        # static site in .vitepress/dist; fails on dead links
pnpm check:links  # after build: validates internal links and #anchors
pnpm lint         # prettier --check; pnpm fix to format
```

Local ports: SPA 5173, docs 5174, API 8000, Neo4j 7687 bolt / 7474 browser, GROBID 8070, RustFS 9000 S3 API / 9001 console.

## Conventions

- **Python / uv:** Python 3.12+, FastAPI, pydantic v2, ruff, ty, pytest. `uv` is the only Python package manager; no pip, poetry, requirements.txt.
- **Configuration:** environment variables prefixed `EULE_`, loaded in `backend/app/core/config.py` via pydantic-settings. Add new variables to `.env.example` and `docs/operations/configuration.md` (the canonical reference). Never commit `.env` or API keys.
- **Cypher:** all Cypher lives in `backend/app/graph/` or `backend/app/search/`. Always parameterized (`$param`), never string-formatted with user input. Space names in `emb_<space>` / `vec_<label>_<space>` must be validated identifier fragments.
- **Derived vs. user data:** re-ingest may replace sections, chunks, figures, authors and parsed citation edges. It must never delete notes, categories, ratings, manual citations or manual metadata fixes (ADR 0004, mechanisms in ADR 0016). Preserve matching section/figure IDs, detach notes from unmatched parents with `detached_from_*` context, and keep manual metadata/citation precedence. Cover this in tests when touching ingestion.
- **Embeddings and retrieval:** go through the embedding space registry (`EULE_EMBEDDING_SPACES`) and the provider interface in `backend/app/search/`. Never hardcode a model or write ad-hoc vector properties; a new model is a new space plus index plus backfill job (ADR 0009). Tests use a fake provider — no network in tests.
- **External services:** GROBID via `EULE_GROBID_URL`; Mistral OCR only through the fallback gate (ADR 0008). Do not call OCR/embedding APIs from tests; use fixtures/fakes.
- **API:** REST under `/api/v1` (ADR 0015). Pydantic schemas are separate from graph records. Use the error envelope `{"error": {"code", "message", "details"}}`. There is no authentication yet: the API is unauthenticated and must bind to localhost only — never `0.0.0.0`, never expose it (ADR 0006).
- **Frontend:** Vue 3 + TypeScript + Vuetify 3 + Vue Router + `@tanstack/vue-query`. No Tailwind, no Pinia. Server state belongs in the query cache; ephemeral UI state in composables. Relative `/api/v1` URLs go through the typed client in `frontend/src/api/` (Vite proxies `/api` to `:8000` in dev), which parses the ADR 0015 error envelope into `ApiError`/`formatApiError`. Shared states live in `frontend/src/components/`; mutations use `useApiMutation`/`useNotifications` so envelope messages surface in the snackbar. Flat ESLint + Prettier match docs formatting (`tabWidth: 4`, `printWidth: 160`, no trailing commas); tests mock `fetch` (no network).
- **Users:** one seeded local `User` node. Services take a user id parameter instead of hardcoding "local", so multi-user auth stays additive (ADR 0006).
- **ADR process:** significant or expensive-to-reverse decision → new ADR in `docs/adr/` using the template in ADR 0001 (title, status, date, context, decision, consequences), next number, add to `docs/adr/index.md`. Never rewrite an accepted ADR; supersede it. Update `docs/architecture.md` when the design changes. Small, reversible choices are not ADRs. The ADR sidebar is generated from the files.
- **Docs site:** the Markdown files in `docs/` are both the repository docs and the VitePress pages (English only). New pages go in `guide/`, `operations/` or `development/` and get an entry in the matching sidebar in `docs/.vitepress/config.mts`. Use relative links ending in `.md`; fenced `mermaid` blocks render as diagrams. `docs/architecture.md`, ADRs and this file stay canonical — operations pages hold how-to and link back rather than duplicating.
- **Open topics:** unresolved questions go under "Open questions" in `docs/architecture.md` (or become issues); do not invent decisions for them silently.

## Where things go

| Change | Location |
|---|---|
| New ingestion source | `backend/app/ingest/sources/` (implement the source adapter interface) |
| New blob storage backend | `backend/app/storage/` (implement the `BlobStore` interface; keep paths internal) |
| New pipeline stage or extraction logic | `backend/app/ingest/`, enqueued via worker |
| New search mode or fusion logic | `backend/app/search/`, plus an eval case if ranking changes |
| New graph label, relationship or property | ADR 0004/0005 + `backend/app/graph/` + API schemas |
| New embedding model or modality | ADR 0009/0010 + space registry config + backfill job |
| New API endpoint | `backend/app/api/`, schema under `/api/v1` |
| New page or feature | `frontend/src/pages/` or `frontend/src/features/` + router + API hook |
| New shared frontend UI component | `frontend/src/components/` |
| New user/operator/contributor docs page | `docs/guide/`, `docs/operations/` or `docs/development/` + sidebar in `docs/.vitepress/config.mts` |
| New dependency service | `infra/compose.yaml` (Podman), `.env.example`, ADR if it changes architecture |

## Definition of done

- `pre-commit run --all-files` is clean, and CI is green.
- Affected tests pass; `ruff check`/`ruff format`/`ty check` (backend) and `pnpm lint`/type check (frontend) are clean.
- Docs changes: `pnpm build` and `pnpm check:links` pass in `docs/` (CI also checks Prettier formatting via `pnpm lint`) and new pages are in a sidebar.
- Behavior, setup or configuration changes are reflected in the docs pages under `docs/`.
- Retrieval-affecting changes: evaluation run recorded (recall@k, MRR, nDCG@10) per ADR 0009.
- `docs/architecture.md` updated when design changed; new ADR added and indexed when a decision was made.
- No secrets in the repo; `.env.example` updated for new variables.
- `infra/compose.yaml` still parses and works with Podman (`podman compose ... config`).
