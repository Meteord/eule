# eule

Eule is a local research knowledge base for papers, notes and figures. See `docs/architecture.md` for the design and `AGENTS.md` for conventions and commands.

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
