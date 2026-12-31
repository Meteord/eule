# eule

Eule is a local research knowledge base for papers, notes and figures. See the [documentation](https://meteord.github.io/eule/) for the user guide, operations and architecture; `AGENTS.md` covers conventions and commands.

## Documentation

The docs site is built with VitePress from `docs/` and deployed to GitHub Pages from `main`. Preview it locally with pnpm:

```bash
cd docs
pnpm install
pnpm dev        # http://localhost:5174/eule/
```

`pnpm build`, `pnpm check:links` and `pnpm lint` run the same checks as CI. See `docs/development/docs.md` for how the site is laid out.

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
