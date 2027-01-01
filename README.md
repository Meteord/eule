<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/public/eule-dark.svg">
    <img src="docs/public/eule.svg" alt="Eule owl logo" width="120" height="120">
  </picture>
</p>

<h1 align="center">Eule</h1>

<p align="center">
  A local research knowledge base for papers, notes and figures.
</p>

<p align="center">
  <a href="https://meteord.github.io/eule/"><strong>Documentation</strong></a>
  ·
  <a href="https://meteord.github.io/eule/guide/">User guide</a>
  ·
  <a href="https://meteord.github.io/eule/architecture">Architecture</a>
  ·
  <a href="https://meteord.github.io/eule/adr/">Decision records</a>
</p>

Eule stores papers and their metadata in a Neo4j knowledge graph, parses PDFs into sections, chunks and figures, and lets you add notes, annotations, categories and ratings. Everything is searchable through hybrid full-text and vector retrieval, including figures by both caption and visual content. See the [documentation site](https://meteord.github.io/eule/) for the user guide, operations and architecture.

> **Status:** foundation. The architecture and ADRs are in place; the backend API and tests exist, and the frontend is scaffolded with the app shell and placeholder pages. Feature pages are in progress. See [AGENTS.md](AGENTS.md) for conventions and commands.

## Documentation

The docs site is built with VitePress from `docs/` and deployed to GitHub Pages from `main` at <https://meteord.github.io/eule/>. Preview it locally with pnpm:

```bash
cd docs
pnpm install
pnpm dev        # http://localhost:5174/eule/
```

`pnpm build`, `pnpm check:links` and `pnpm lint` run the same checks as CI. See [docs/development/docs.md](docs/development/docs.md) for how the site is laid out.

## Quick start

Start the complete local stack (Neo4j, RustFS, GROBID, API, worker and SPA) with Podman:

```bash
cp .env.example .env          # set Neo4j and RustFS credentials in .env
podman compose --env-file .env -f infra/compose.yaml up -d --build
```

Open `http://localhost:5173`. See [docs/operations/local-stack.md](docs/operations/local-stack.md) for host development and troubleshooting.

## Frontend

The SPA lives in `frontend/` (Vue 3, Vite, TypeScript, Vuetify 3, Vue Router, `@tanstack/vue-query`; no Pinia or Tailwind). With the dependency stack running (see [docs/operations/local-stack.md](docs/operations/local-stack.md)), you can develop on the host:

```bash
cd frontend
pnpm install
pnpm dev        # http://localhost:5173, proxies /api to http://localhost:8000
pnpm test
pnpm lint
pnpm typecheck
pnpm build
```

See [docs/development/frontend.md](docs/development/frontend.md) for the layout, API client conventions and testing setup.

## Development setup

Git hooks are managed with [pre-commit](https://pre-commit.com/). Install them once per clone:

```bash
uv tool install pre-commit
pre-commit install
```

Run all hooks manually with:

```bash
pre-commit run --all-files
```

The hooks cover whitespace and YAML checks, secret scanning, and ruff and ty for `backend/`. Direct commits to `main` are blocked locally; work on a branch and open a pull request. CI repeats the checks, runs a gitleaks secret scan, and runs Trivy for vulnerabilities, misconfigurations and secrets.

Dependency updates are handled by Renovate (`renovate.json`). The Renovate GitHub App must be installed on the repository for it to run.

Pull requests are reviewed by CodeRabbit, configured in `.coderabbit.yaml`. The CodeRabbit GitHub App must be installed on the repository for reviews to run.
