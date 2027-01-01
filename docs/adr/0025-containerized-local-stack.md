# 0025. Containerize the full local stack

- Status: Accepted
- Date: 2027-01-01
- Supersedes: [0014](0014-local-only-deployment-with-podman.md)

## Context

ADR 0014 kept the API, worker and frontend as host processes while only Neo4j, RustFS and GROBID ran in Podman. Starting everything therefore required `uv`, Python, Node and pnpm on the host, several terminals and version drift between machines, even though the backend has a frozen `uv.lock` and the frontend has a production Vite build. A single `podman compose up` keeps the local-only security model while making a copied checkout reproducible. Host development with fast reloads should remain possible.

## Decision

- **Backend image.** `backend/Containerfile` is a multi-stage uv build with a frozen lockfile, no dev dependencies, a non-root runtime user, an image `HEALTHCHECK` against `/api/v1/health` and `uvicorn app.main:app` as the default command. The same image runs the worker by overriding the command with `huey_consumer app.workers.huey.huey -w 2`; compose disables the image healthcheck for the worker because it does not serve HTTP.
- **Frontend image.** `frontend/Containerfile` builds the Vite SPA with pnpm and serves the static output with Caddy. The runtime stage runs as the unprivileged `caddy` user with writable `/config` and `/data` directories, listens on unprivileged port `8080` and defines an image `HEALTHCHECK`. Caddy also reverse-proxies `/api/*` to `api:8000` so the browser keeps same-origin `/api` URLs and SPA routes fall back to `index.html`.
- **One compose stack.** `infra/compose.yaml` contains `neo4j`, `grobid`, `rustfs`, `rustfs-init`, `api`, `worker` and `frontend`. API and worker read the root `.env` through `env_file` but override service endpoints for the compose network (`bolt://neo4j:7687`, `http://rustfs:9000`, `http://grobid:8070`) and use the named `eule_data` volume for `/data` (shared SQLite queue database and filesystem blob fallback). `depends_on` waits for healthy Neo4j/RustFS/GROBID and successful bucket initialization.
- **Localhost only.** Published ports bind to `127.0.0.1`: SPA on `5173` → Caddy `8080`, API on `8000`, plus the existing dependency ports. There is still no authentication or TLS (ADR 0006).
- **Host development stays supported.** Developers can start only the dependency services with compose and run API, worker and Vite on the host against the `localhost` URLs in `.env`.
- **Podman and Containerfiles only.** No Docker commands or `Dockerfile` names; images use pinned tags and local tags (`eule-backend:local`, `eule-frontend:local`) rather than a remote registry.

## Consequences

- A fresh checkout runs the complete local product with `.env` plus one `podman compose ... up -d --build`; no host Python, uv, Node or pnpm is needed for the containerized path.
- Image builds add a few minutes to the first start and after dependency or lockfile changes; cached layers keep rebuilds fast. Host development remains available for iteration.
- The same Containerfiles can later be reused for a server deployment, but TLS, authentication, backups/automation and managed services remain out of scope.
- `eule_data` holds only operational state (queue and job records, filesystem blob fallback when selected); graph and S3 blob data stay in their existing named volumes.
