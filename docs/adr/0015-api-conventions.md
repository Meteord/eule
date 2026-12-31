# 0015. API conventions

- Status: Accepted
- Date: 2026-12-31

## Context

The Vue SPA, scripts and later external ingestion clients use the same HTTP API. Without conventions, endpoints drift in naming, error shapes and pagination, and retrieval responses become hard to consume. FastAPI provides OpenAPI for free and the frontend is written in TypeScript, so the format should be regular and predictable.

## Decision

- **REST, JSON, base path `/api/v1`.** Resource-oriented URLs with plural nouns; the OpenAPI schema is served by FastAPI at `/api/docs` (Swagger) and `/openapi.json`.
- **IDs** are UUID strings; **timestamps** are ISO-8601 UTC; JSON field names are `snake_case` (matching the Python models, no case conversion layer).
- **Errors** use one envelope: `{"error": {"code": "...", "message": "...", "details": {...}}}` with the matching HTTP status (400, 404, 409, 422, 502 for upstream extraction/embedding failures). Validation errors are mapped into the same envelope.
- **Async work** returns `202` with the created/updated resource including its `status`; progress is read from the resource or `GET /jobs/{id}`.
- **Lists** use `limit`/`offset` with a `total` count (default 20, max 100); search responses are ranked lists with a typed hit structure (`type`, score, snippet, payload) and per-source debug info when requested.
- **Schemas:** Pydantic request/response models in `app/models` or alongside routers, separate from internal graph records and repository types. Search results have one envelope with a discriminated `type` field per hit.
- **Auth:** none in the first iteration; no placeholder headers or tokens.
- **Versioning:** breaking changes go to `/api/v2` or are released as additive changes; `/v1` stays backward compatible once clients exist.

## Consequences

- Frontend and scripts get stable, predictable shapes; TypeScript types can later be generated from OpenAPI.
- Error handling in the SPA is uniform; upstream failures (GROBID, OCR, embeddings) are reported as 502 with details, not unhandled 500s.
- Offset pagination is fine at the current data size; cursor pagination can be added for search later without changing the envelope.
- `snake_case` avoids a mapping layer; TypeScript code uses the same names.
