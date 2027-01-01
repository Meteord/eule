---
title: Frontend
description: Vue 3 + Vuetify SPA layout, API client conventions, testing and quality gates.
---

# Frontend

The SPA lives in `frontend/` and is a **pnpm-only** project. It follows [ADR 0013](../adr/0013-frontend-architecture.md) (Vue 3 + Vuetify, query cache instead of a store) and [ADR 0015](../adr/0015-api-conventions.md) (REST under `/api/v1`, uniform error envelope). See [Architecture §8](../architecture.md#8-frontend) for the planned pages.

## Stack and versions

- Vue 3, Vite 7, TypeScript 5.9, Vuetify 3, Vue Router 4 and `@tanstack/vue-query` 5.
- No Pinia, no Tailwind. Server state belongs in the query cache; ephemeral UI state lives in composables.
- Roboto and Material Design Icons are bundled locally via `@fontsource/roboto` and `@mdi/font` — no CDN.
- Major versions deliberately stay on the ADR 0013 line (Vuetify 3, Router 4, TypeScript 5.9, Vite 7); upstream majors (Vuetify 4, Router 5, TypeScript 7, Vite 8) are a separate upgrade follow-up.

## Layout

```
frontend/
  package.json, pnpm-lock.yaml, vite.config.ts, tsconfig.json, eslint.config.js
  src/
    main.ts                 app entry: Vuetify, router, VueQueryPlugin
    App.vue                 v-app shell + router-view + AppSnackbar
    api/
      client.ts             fetch wrapper, ApiError, query serialization, apiUrl()
      types.ts              hand-written request/response types (snake_case)
      queryKeys.ts          hierarchical query-key factory
      queryClient.ts        createQueryClient() with shared defaults
      hooks/                usePapers, usePaper, useSearch, useCategories, useCreateCategory, ingest mutations
      ingest.ts, jobs.ts, papers.ts  request functions, job polling hook and jobPollInterval
    components/             shared LoadingState, ErrorState, EmptyState, PaperStatusChip
    composables/            useNotifications, useApiMutation
    features/
      shell/                AppShell, AppSnackbar
      ingest/               IngestForm, FileDropZone, JobProgressCard, TargetedIngestDialog, UnresolvedStubSummary, PaperStatusList/Row, validation, job registry
      categories/           category tree flattening and read-only queries
      search/               URL state, infinite offset search hook and search controls/cards
      papers/               paper detail hooks, mutations, URL state and metadata components
      content/              reader, section/figure hooks, citations, related/list paging, images
    pages/                  SearchPage, PaperDetailPage, IngestPage (implemented); CategoriesPage (placeholder); NotFoundPage
    plugins/vuetify.ts      theme palettes and component defaults
    router/                 routes.ts + history router
    styles/main.css         minimal global styles
  tests/
    helpers/                mountWithPlugins, fetch mocking helpers and API fixtures
    unit/                   client, hooks, URL state and useApiMutation specs
    component/              search page, paper detail page, states, AppShell and placeholder specs
```

Routes currently cover `/` (Search), `/papers/:id` (Paper detail), `/ingest` (Ingest), `/categories` (Categories) and a catch-all 404. Shared domain-neutral UI goes in `src/components/`; feature-specific components, hooks and composables live in `src/features/<domain>/`. Server-state hooks for the shared papers/search/categories resources live in `src/api/hooks/` and the resource modules in `src/api/`; feature hooks (reader, notes, related, citations, mutations, content images) live alongside their feature. The ingest feature keeps active job ids in a module-scoped registry (`src/features/ingest/useIngestJobs.ts`), polls them with Vue Query (`useJob`) using `jobPollInterval`, stops on terminal/404 states and invalidates paper queries when a job finishes.

## Running locally

Prerequisites: Node.js 22+ and pnpm 10 (the repository pins pnpm via `packageManager`; `corepack enable` provides it). Start Neo4j, RustFS and GROBID with Podman as described in [Local stack](../operations/local-stack.md) — Podman only, never `docker` — and run the backend API on `:8000`:

```bash
cd backend
uv sync
uv run fastapi dev app/main.py
```

Then start the SPA in another terminal:

```bash
cd frontend
pnpm install
pnpm dev        # http://localhost:5173, proxies /api to http://localhost:8000
```

The Vite dev server uses `strictPort` on `:5173` so a conflict fails loudly instead of moving ports (the docs site uses `:5174`). The SPA always calls relative `/api/v1/...` URLs; the Vite proxy forwards `/api` to the FastAPI app on `:8000`, so no CORS configuration is needed.

| Command           | Purpose                                             |
| ----------------- | --------------------------------------------------- |
| `pnpm dev`        | Vite dev server on `:5173` with `/api` proxy        |
| `pnpm build`      | `vue-tsc --noEmit` then production build in `dist/` |
| `pnpm preview`    | Preview the production build on `:4173`             |
| `pnpm test`       | Run Vitest once (no network; `fetch` is mocked)     |
| `pnpm test:watch` | Vitest watch mode                                   |
| `pnpm typecheck`  | `vue-tsc --noEmit`                                  |
| `pnpm lint`       | ESLint + `prettier . --check`                       |
| `pnpm fix`        | ESLint `--fix` + Prettier `--write`                 |

## API client conventions

- **One client:** always go through `api.get/post/patch/put/delete` from `src/api/client.ts`. It prefixes `API_BASE = '/api/v1'`, always uses relative URLs (never hardcoded `localhost:8000` in client code), sends `Accept: application/json` and `credentials: 'same-origin'`, and serializes query params (skipping `null`/`undefined`, repeating arrays such as `types=paper&types=note`). Encode path segments with `encodeURIComponent`.
- **Bodies:** plain objects are JSON-encoded with `Content-Type: application/json`; `FormData`, `URLSearchParams` and `Blob` bodies pass through untouched so the browser sets the multipart boundary (needed by ingestion uploads). `204` and non-JSON success responses resolve to `undefined`.
- **Errors:** non-2xx responses are parsed as the standard envelope `{"error": {"code", "message", "details"}}` and thrown as `ApiError` (`status`, `code`, `message`, `details`). Proxy/HTML errors fall back to `code: 'http_error'` with a status message instead of raw HTML. Network failures throw `ApiError(0, 'network_error', ...)`; aborts are rethrown so Vue Query cancellation works. Use `formatApiError(error)` for display and `isApiError`/`isNotFound`/`isValidationError` for branching — never render raw stack traces or error responses.
- **Links and media:** use `apiUrl('/papers/x/pdf')` for `href`/`src` URLs (PDF links, figure images), not string concatenation.
- **Types:** hand-written in `src/api/types.ts`, matching the FastAPI Pydantic schemas in `snake_case` (no case-mapping layer). Nullable response fields use `| null`; optional query/request parameters use `?`. Verify fields against `backend/app/api/*.py` when adding endpoints; generating types from OpenAPI is a follow-up.

### Query cache, keys and mutation notifications

`createQueryClient()` in `src/api/queryClient.ts` sets shared defaults: 30 s stale time, no refetch on window focus, two retries for transient failures (none for 4xx `ApiError`s) and no mutation retries. Tests create a fresh client per mount so cache never leaks between tests.

`src/api/queryKeys.ts` is a hierarchical key factory (`queryKeys.papers.list(params)`, `queryKeys.papers.detail(id)`, `queryKeys.search(params)`, `queryKeys.categories.all`/`tree()`) so mutations can invalidate precisely. Keep this shape stable as sibling issues add resources.

Resource hooks return Vue Query results and accept refs/getters for reactive params plus optional query-option overrides:

- `usePapers(params?)`, `usePaper(id)` — `/papers` list and detail; `usePaper` is disabled for an empty id.
- `useSearch(params)` — `/search`; disabled until `q` is non-empty and reactive to filter changes.
- `useCategories()`, `useCreateCategory()` — `/categories` tree and a minimal create mutation; `useCreateCategory` invalidates `queryKeys.categories.all` on success.

Feature hooks added for the search and paper reading flow:

- `src/features/search/`: `useSearchInfiniteQuery` pages `GET /search` with `offset`/`top_k` (10 per page, max depth 500) and deduplicates hits across pages; `SearchResultCard` renders paper, note and figure hits, loads figure thumbnails through the content API, and shows debug source details only when `debug=1`. Search state (query, mode, types, category, years, author, paper id, section kind, debug) is synced to the URL by `useSearchUrlState`. Empty semantic results explain the embedding-space requirement; `502 embedding_error` shows the API message with retry and a keyword-mode switch.
- `src/features/papers/`: `usePaperQuery`, `usePaperOutlineQuery`, `usePaperPdfHeadQuery`, `usePaperRelatedQuery`, `usePaperNotesQuery`, `usePaperRatingMutation` and `usePaperMetadataMutation`. Rating updates cached paper detail and invalidates paper lists; metadata `PATCH` replaces the cached detail, invalidates paper lists and outline, and invalidates all search queries. The metadata dialog sends only changed fields and uses explicit `null` for "Restore automatic". Paper responses use `has_pdf`; internal blob keys are never rendered or used to build URLs. Optional `authors` are rendered when the API provides them.
- `src/features/content/`: section/figure queries, references/citations pagination, PDF `HEAD` availability check, and `useContentImageBlob`/`LazyContentImage`. Binary figure images are fetched from API-provided `/api/v1/...` content URLs as blobs (with object-URL cleanup and readable error envelopes) instead of guessing storage paths. The paper reader follows ADR 0024: outline sections are selected via `?section=`, and ordered paper-level figure anchors open the figure dialog via `?figure=`.

Mutations go through `useApiMutation(options, { successMessage? })` from `src/composables/useApiMutation.ts`, which wraps `useMutation` and wires `onError` to `useNotifications().notifyError` (displaying `formatApiError`) plus an optional success snackbar, then calls any passed `onSuccess`/`onError`. `AppSnackbar.vue` renders the module-level notification state; `useNotifications` is shared ephemeral UI state in a composable, not a store. When adding a mutation, call `useApiMutation` (or a hook built on it) so envelope errors surface as readable snackbar messages instead of unhandled rejections.

Shared page states are `LoadingState`, `ErrorState` (`formatApiError` message plus optional retry) and `EmptyState` in `src/components/`. Search and paper detail render loading, empty, validation/error and retry states; `CategoriesPage` remains a placeholder with the minimal create form that exercises mutation success/error snackbars.

## Testing

Tests use Vitest + jsdom + `@vue/test-utils`:

- `tests/setup.ts` shims `ResizeObserver`, `matchMedia`, `visualViewport` and `window.scrollTo` for Vuetify in jsdom, auto-unmounts wrappers, restores mocks/globals and resets notification state between tests.
- `tests/helpers/mount.ts` mounts with a fresh Vuetify instance, a memory-history router built from `src/router/routes.ts` and a fresh QueryClient with retries disabled for deterministic errors.
- `tests/helpers/fetch.ts` builds mock `Response` objects and error envelopes; tests stub `globalThis.fetch` via `vi.stubGlobal` (or mock hooks). **No network in tests** — never call real APIs or services.
- Import `describe`, `it`, `expect`, `vi` from `vitest` (no test globals); tests live under `tests/unit/` and `tests/component/` and match `tests/**/*.spec.ts`.

## Quality gates

- ESLint flat config (`eslint.config.js`: `@eslint/js` recommended, `typescript-eslint` recommended, `eslint-plugin-vue` essential, `eslint-config-prettier` last) and Prettier matching the docs formatting (`tabWidth: 4`, `printWidth: 160`, no trailing commas, arrow parens avoided).
- `vue-tsc --noEmit`, `vitest run` and the Vite production build. `pnpm build` runs the typecheck before bundling.
- CI's `frontend` job (`.github/workflows/ci.yml`) runs `pnpm install --frozen-lockfile`, `pnpm lint`, `pnpm typecheck`, `pnpm test` and `pnpm build`. Pre-commit excludes `frontend/pnpm-lock.yaml` from detect-secrets alongside the docs lockfile.

## Scope note

The first frontend slice covers the app shell, typed API client, search page and paper reading view, ingest workflow with job polling and retry (#72), notes preview and citations/related lists. It deliberately has **no** `/ask`, `/conflicts` or graph-visualization routes or code. Notes/categories management (#73) is the remaining placeholder page built on this foundation. Auth/login pages and router guards, OpenAPI-generated TypeScript types, SSR and SPA containerization/static serving are out of scope for now.
