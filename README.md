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

> **Status:** foundation. The architecture and ADRs are in place; the backend foundation is being built and the frontend is not yet scaffolded. See [AGENTS.md](AGENTS.md) for conventions and commands.

## Documentation

The docs site is built with VitePress from `docs/` and deployed to GitHub Pages from `main` at <https://meteord.github.io/eule/>. Preview it locally with pnpm:

```bash
cd docs
pnpm install
pnpm dev        # http://localhost:5174/eule/
```

`pnpm build`, `pnpm check:links` and `pnpm lint` run the same checks as CI. See [docs/development/docs.md](docs/development/docs.md) for how the site is laid out.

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

The hooks cover whitespace and YAML checks, secret scanning, and ruff for `backend/` once it exists. Direct commits to `main` are blocked locally; work on a branch and open a pull request. CI repeats the checks, runs a gitleaks secret scan, and runs Trivy for vulnerabilities, misconfigurations and secrets.

Dependency updates are handled by Renovate (`renovate.json`). The Renovate GitHub App must be installed on the repository for it to run.

Pull requests are reviewed by CodeRabbit, configured in `.coderabbit.yaml`. The CodeRabbit GitHub App must be installed on the repository for reviews to run.
