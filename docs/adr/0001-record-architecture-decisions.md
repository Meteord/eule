# 0001. Record architecture decisions

- Status: Accepted
- Date: 2026-12-31

## Context

Eule is built incrementally by a very small team, partly with coding agents. Decisions that are expensive to reverse (data model, storage, retrieval design, deployment shape) need to stay findable and their rationale must survive in the repository, not only in chat history or people's heads.

## Decision

We record decisions that are expensive to reverse, that shape the work of everyone on the project, or that we would otherwise re-litigate, as Architecture Decision Records in `docs/adr/`.

- One file per decision: `NNNN-short-title.md`, numbered sequentially.
- Light MADR-style template: title, status, date, context, decision, consequences. A few sentences per section are enough.
- Accepted ADRs are not rewritten. A later decision that changes one supersedes it: the new ADR references the old one, and the old one's status becomes `Superseded by ADR-NNNN`.
- Every ADR is listed in `docs/adr/README.md`.
- `docs/architecture.md` is the living overview that links to ADRs; it is updated when the design changes.
- Small, easily reversible choices (library helper, naming, formatting) are not ADRs.

## Consequences

- Rationale stays discoverable for new contributors and agents; `AGENTS.md` points to the docs.
- Slight overhead per significant decision; the index and architecture doc need occasional housekeeping.
- Open or undecided topics are not ADRs; they are listed under "Open questions" in `docs/architecture.md` until a decision is made.
