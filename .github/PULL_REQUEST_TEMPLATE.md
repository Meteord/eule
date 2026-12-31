<!--
Keep this short; N/A is fine where a section does not apply.
The project conventions and definition of done live in AGENTS.md.
-->

## Summary

<!-- What changed and why. Link related issues, e.g. "Closes #123". -->

## Type of change

- [ ] Bug fix
- [ ] Feature
- [ ] Documentation or ADR
- [ ] Infrastructure or tooling
- [ ] Refactor

## Testing

<!--
Commands run and their results.
Retrieval-affecting changes: record recall@k, MRR and nDCG@10.
UI changes: add screenshots or a recording.
-->

## Checklist

- [ ] Tests added or updated where it makes sense (or N/A)
- [ ] Backend: `ruff check`, `ruff format --check` and `ty check` are clean (or N/A)
- [ ] Frontend: `pnpm lint`, type check and tests are clean (or N/A)
- [ ] `docs/architecture.md` updated and ADR added/indexed if the design changed
- [ ] Retrieval-affecting changes include recorded evaluation numbers (or N/A)
- [ ] No secrets or `.env` committed; `.env.example` updated for new variables
- [ ] `infra/compose.yaml` still validates with Podman (or N/A)
