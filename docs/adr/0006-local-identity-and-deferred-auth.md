# 0006. Local-only identity and deferred authentication

- Status: Accepted
- Date: 2026-12-31

## Context

The first iteration is used by one or two researchers on a local machine and exists to validate ingestion, the graph model and retrieval. Building login, session handling, user management and CSRF protection now would delay that validation without reducing risk. However, notes and ratings are attributed to a person and should not have to be migrated when real accounts arrive.

## Decision

- **No authentication in the first iteration.** No login page, no password or session code, no user-management API. The API is unauthenticated and binds to localhost only; it must not be exposed on a network interface.
- **One seeded local user:** a `User` node with a fixed UUID and `name = "local"`, created idempotently at startup and used for all notes (`WROTE`) and ratings (`RATED`).
- **No credential storage yet.** No SQLite auth tables, no password hashes. The SQLite file exists only for the job queue (ADR 0007).
- **Deferred design (not built now):** local accounts with argon2 password hashes, HttpOnly cookie sessions, roles `admin`/`researcher`, and later OIDC. Accounts will map onto existing `User` nodes; authentication becomes a middleware/dependency on the API, and the local user can be kept as an offline/migration owner.

## Consequences

- Safe only on a trusted local machine. Any remote exposure requires authentication first; deployment docs and `AGENTS.md` state this.
- Graph shapes and API payloads already carry the user relationship (`WROTE`, `RATED`), so multi-user support is additive.
- Queries and services that filter or attribute by user should take the user id as a parameter (not hardcode "local") so they keep working once multiple users exist.
- The auth work is tracked as a follow-up issue; the seed user code must not grow into ad-hoc authentication.
