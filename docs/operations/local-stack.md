---
title: Local stack
description: Start the full Eule stack (Neo4j, RustFS, GROBID, API, worker, SPA) with Podman and compose, or run host processes for development.
---

# Local stack

Eule runs local with **Podman only** — never `docker` or `docker compose` in commands, scripts or docs. `infra/compose.yaml` can run the complete stack (Neo4j, RustFS, GROBID, API, worker and SPA) or just the three dependency services when you develop on the host (ADR 0025).

## Prerequisites

- Podman with a compose provider (`podman compose`, or `podman-compose`)
- For host development only: `uv`, Python 3.12+, `pnpm` and Node.js 22+
- For editing these docs: `pnpm` and Node.js 22+

## Start everything with compose

From the repository root:

```bash
cp .env.example .env          # then set Neo4j and RustFS credentials in .env
podman compose --env-file .env -f infra/compose.yaml up -d --build
podman compose --env-file .env -f infra/compose.yaml ps
podman compose --env-file .env -f infra/compose.yaml logs -f api worker frontend
podman compose --env-file .env -f infra/compose.yaml down
```

Open the SPA at `http://localhost:5173`. The frontend container (Caddy) serves the built SPA and proxies `/api/*` to the API container, so the SPA uses the same relative `/api` URLs as in development. The API is also published directly on `http://localhost:8000` (`/api/v1/health`, `/api/docs`).

- `api` and `worker` are built from `backend/Containerfile` (multi-stage uv build of `backend/uv.lock`, non-root user, image healthcheck against `/api/v1/health` for the API; compose disables it on the worker) and share the named `eule_data` volume for the SQLite queue database.
- `frontend` is built from `frontend/Containerfile` (pnpm build, served by Caddy as the non-root `caddy` user on port `8080` with a healthcheck) and waits for the API healthcheck.
- The root `.env` is passed into the API and worker containers, but compose overrides the browser/host endpoints with internal service URLs: `EULE_NEO4J_URI=bolt://neo4j:7687`, `EULE_BLOB_S3_ENDPOINT_URL=http://rustfs:9000`, `EULE_GROBID_URL=http://grobid:8070`, `EULE_QUEUE_DB_PATH=/data/queue.db` and `EULE_BLOB_DIR=/data/blobs`. The `localhost` values in `.env` stay correct for host development. If you configure a local embedding server on the host instead of a cloud endpoint, use an address reachable from the container (for example `http://host.containers.internal:<port>/v1` as `EULE_EMBEDDING_API_URL`) or run the backend on the host.
- `rustfs-init` is a one-shot service: it waits for the RustFS healthcheck, creates the bucket configured by `EULE_BLOB_S3_BUCKET` idempotently, then exits successfully. A fresh stack therefore has the bucket ready for the API without manual console steps. `.env.example` selects the `s3` blob backend with RustFS on `http://localhost:9000` and the shared `EULE_BLOB_S3_*` credentials; the compose init service uses the internal `http://rustfs:9000` endpoint.

If `podman compose` is not available, `podman-compose` works. If the compose provider ignores `--env-file`, export the variables from `.env` first. GROBID loads its models on first start, so allow a long warm-up before its healthcheck passes. On SELinux hosts, extra bind mounts need `:Z` relabeling; named volumes such as `neo4j_data` and `eule_data` are labeled by Podman.

## Host development alternative

To iterate on backend or frontend code with reloads, start only the dependency services and run the app processes on the host:

```bash
# Dependencies only (the one-shot rustfs-init runs and exits)
podman compose --env-file .env -f infra/compose.yaml up -d neo4j grobid rustfs rustfs-init

# Backend API on :8000
cd backend
uv sync
uv run fastapi dev app/main.py

# Worker (ingestion, embeddings) in a second terminal
cd backend
uv run huey_consumer app.workers.huey.huey -w 2

# Frontend on :5173, proxies /api to :8000
cd frontend
pnpm install
pnpm dev

# These docs on :5174
cd docs
pnpm install
pnpm dev
```

Host processes use the `localhost` endpoints from `.env` (`bolt://localhost:7687`, `http://localhost:9000`, `http://localhost:8070`) and the host paths `EULE_QUEUE_DB_PATH` / `EULE_BLOB_DIR`. Stop the containerized `api`/`worker`/`frontend` services first with `podman compose ... stop api worker frontend` if they are running, so ports and the queue database do not collide.

## Containers and ports

| Service       | Port(s)                                 | Notes                                                                              |
| ------------- | --------------------------------------- | ---------------------------------------------------------------------------------- |
| `neo4j`       | `127.0.0.1:7474` browser, `7687` bolt   | Data in the `neo4j_data` named volume                                              |
| `grobid`      | `127.0.0.1:8070`                        | `JAVA_OPTS=-Xmx2g`                                                                 |
| `rustfs`      | `127.0.0.1:9000` S3 API, `9001` console | Blob data in the `rustfs_data` named volume; healthcheck `/health/ready`           |
| `rustfs-init` | none                                    | One-shot bucket initialization after RustFS is healthy; exits 0                    |
| `api`         | `127.0.0.1:8000`                        | Built from `backend/Containerfile`; unauthenticated, localhost only                |
| `worker`      | none                                    | Same image as `api`; runs `huey_consumer app.workers.huey.huey -w 2`                    |
| `frontend`    | `127.0.0.1:5173` → Caddy `8080`         | Built from `frontend/Containerfile`; non-root Caddy, serves SPA and proxies `/api` |
| Docs          | `5174` (host)                           | VitePress dev server                                                               |

Storage:

- Local stack blobs live in the `rustfs_data` named volume through the `s3` backend (`EULE_BLOB_BACKEND=s3`). The `filesystem` backend remains available for tests/offline use with `EULE_BLOB_DIR` (default `var/blobs` relative to the repository root), storing PDFs and figure crops content-addressed by SHA-256.
- `EULE_QUEUE_DB_PATH` (host default `./var/queue.db`; `/data/queue.db` in containers on the `eule_data` named volume) — SQLite Huey queue plus operational ingestion job records, shared by API and worker in WAL mode. Not a system of record; losing it only requires re-enqueueing papers still in a pending status (see [Configuration](./configuration.md#queue-database-and-job-runtime) and [Backups](./backups.md)).

## Troubleshooting

- **Neo4j not ready** — the healthcheck uses `cypher-shell` and `EULE_NEO4J_PASSWORD`; check `logs neo4j`. Rootless Podman can run into ownership issues on the data volume.
- **GROBID slow to start** — expected on first start while models load; the healthcheck allows a 60 s start period.
- **RustFS / bucket init fails** — check `logs rustfs` and `logs rustfs-init`. The access/secret keys and bucket must be set in `.env`; compose refuses to start if `EULE_BLOB_S3_ACCESS_KEY`, `EULE_BLOB_S3_SECRET_KEY` or `EULE_BLOB_S3_BUCKET` is missing. `rustfs-init` is safe to rerun; it creates the bucket only when `head-bucket` fails.
- **API cannot reach blobs** — the host API uses `EULE_BLOB_S3_ENDPOINT_URL=http://localhost:9000`; containers use `http://rustfs:9000`. Confirm `podman compose ... ps` shows `rustfs` healthy and `rustfs-init` exited 0.
- **Container build fails** — check `podman compose ... logs api worker frontend` and rebuild with `up -d --build`. Images are built locally from `backend/Containerfile` and `frontend/Containerfile`; the first build downloads base images and dependencies.
- **Port already in use** — check that the SPA (5173) and docs (5174) do not collide; stop old dev servers. RustFS uses 9000/9001; stop conflicting local services if needed.
