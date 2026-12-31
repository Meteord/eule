# 0013. Frontend: Vue 3 SPA with Vuetify, query cache instead of a store

- Status: Accepted
- Date: 2026-12-31

## Context

The frontend is a small, API-driven research UI: search, paper detail, note editor, categories, ingestion status. Constraints from the brief: Vue + Vite, a standard UI component library rather than utility CSS, no Pinia, and (later) same-origin authentication. The first iteration has no login pages and runs only locally.

## Decision

- **Stack:** Vue 3, Vite, TypeScript, **Vuetify 3** as the component library (data tables, forms, trees, dialogs; Material Design, no Tailwind), Vue Router, `@tanstack/vue-query`.
- **State:** no Pinia. Server state lives in the vue-query cache (queries, invalidation after mutations); ephemeral UI state lives in composables (`use*` functions) local to features. Anything that must survive navigation goes into the route or the query cache.
- **API access:** one typed client module wrapping `fetch` against `/api/v1`, with query hooks per resource. The Vite dev server proxies `/api` to `http://localhost:8000`, so the SPA uses relative URLs.
- **Structure:** `src/pages` (route components), `src/features/*` (components + composables + hooks per domain), `src/api` (client and types), `src/router`. Static SPA build (`pnpm build`) served by any static server/reverse proxy later.
- **First pages:** `/` search (papers, notes, figures with thumbnails), `/papers/:id` paper detail (sections, inline figures, citations/references, notes tree, rating, categories), note editor (dialog/drawer with Markdown preview, kind, parent, citations, typed links), `/categories`, `/ingest`.
- **Auth later:** same-origin cookie-based auth; pages will be guarded by a router hook. No auth code or login page now.

## Consequences

- No global store to keep in sync; every screen derives from query cache + local composables. Cross-page UI state must be designed deliberately (route params, query keys).
- Vuetify theming replaces utility CSS; component look is Material by default and can be themed centrally.
- Frontend types are hand-written first; generating TypeScript types from the FastAPI OpenAPI schema is a follow-up.
- Without Pinia, real-time updates (e.g. ingestion status polling) are handled by query refetching; fine at this scale.
