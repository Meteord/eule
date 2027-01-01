---
title: Local stack
description: Start Neo4j, RustFS and GROBID with Podman and run the host processes.
---

# Local stack

Eule runs local: Neo4j, RustFS (the S3-compatible blob store) and GROBID as Podman containers, everything else as host processes. **Use Podman only** — never `docker` or `docker compose` in commands, scripts or docs.

## Prerequisites

- Podman with a compose provider (`podman compose`, or `podman-compose`)
- `uv` (Python package manager)
- Python 3.12+
- `pnpm` and Node.js LTS (for the SPA and these docs)

## Start the containers

From the repository root:

```bash
cp .env.example .env          # then set Neo4j and RustFS credentials in .env
podman compose --env-file .env -f infra/compose.yaml up -d
podman compose --env-file .env -f infra/compose.yaml ps
podman compose --env-file .env -f infra/compose.yaml logs -f neo4j grobid rustfs
podman compose --env-file .env -f infra/compose.yaml logs rustfs-init
podman compose --env-file .env -f infra/compose.yaml down
```

`rustfs-init` is a one-shot service: it waits for the RustFS healthcheck, creates the bucket configured by `EULE_BLOB_S3_BUCKET` idempotently, then exits successfully. A fresh stack therefore has the bucket ready for the API without manual console steps. `.env.example` selects the `s3` blob backend with RustFS on `http://localhost:9000` and the shared `EULE_BLOB_S3_*` credentials; the compose init service uses the internal `http://rustfs:9000` endpoint.

If `podman compose` is not available, `podman-compose` works. If the compose provider ignores `--env-file`, export the variables from `.env` first.

GROBID loads its models on first start, so allow a long warm-up before the healthcheck passes. On SELinux hosts, bind mounts need `:Z` relabeling; named volumes such as `neo4j_data` are labeled by Podman.

## Run the host processes

From the repository root (see [AGENTS.md](https://github.com/Meteord/eule/blob/main/AGENTS.md)). The backend API and frontend exist already; see [Frontend](../development/frontend.md) for the SPA commands and conventions.

```bash
# Backend API on :8000
cd backend
uv sync
uv run fastapi dev app/main.py

# Worker (ingestion, embeddings) in a second terminal
cd backend
uv run huey_consumer app.workers.huey -w 2

# Frontend on :5173, proxies /api to :8000
cd frontend
pnpm install
pnpm dev

# These docs on :5174
cd docs
pnpm install
pnpm dev
```

## Containers and ports

| Service       | Port(s)                                 | Notes                                                                    |
| ------------- | --------------------------------------- | ------------------------------------------------------------------------ |
| `neo4j`       | `127.0.0.1:7474` browser, `7687` bolt   | Data in the `neo4j_data` named volume                                    |
| `grobid`      | `127.0.0.1:8070`                        | `JAVA_OPTS=-Xmx2g`                                                       |
| `rustfs`      | `127.0.0.1:9000` S3 API, `9001` console | Blob data in the `rustfs_data` named volume; healthcheck `/health/ready` |
| `rustfs-init` | none                                    | One-shot bucket initialization after RustFS is healthy; exits 0          |
| API           | `8000`                                  | Unauthenticated, localhost only                                          |
| SPA           | `5173`                                  | Vite dev server                                                          |
| Docs          | `5174`                                  | VitePress dev server                                                     |

Storage:

- Local stack blobs live in the `rustfs_data` named volume through the `s3` backend (`EULE_BLOB_BACKEND=s3`). The `filesystem` backend remains available for tests/offline use with `EULE_BLOB_DIR` (default `var/blobs` relative to the repository root), storing PDFs and figure crops content-addressed by SHA-256.
- `EULE_QUEUE_DB_PATH` (default `./var/queue.db`) — SQLite Huey queue plus operational ingestion job records, shared by API and worker in WAL mode. Not a system of record; losing it only requires re-enqueueing papers still in a pending status (see [Configuration](./configuration.md#queue-database-and-job-runtime) and [Backups](./backups.md))

## Troubleshooting

- **Neo4j not ready** — the healthcheck uses `cypher-shell` and `EULE_NEO4J_PASSWORD`; check `logs neo4j`. Rootless Podman can run into ownership issues on the data volume.
- **GROBID slow to start** — expected on first start while models load; the healthcheck allows a 60 s start period.
- **RustFS / bucket init fails** — check `logs rustfs` and `logs rustfs-init`. The access/secret keys and bucket must be set in `.env`; compose refuses to start if `EULE_BLOB_S3_ACCESS_KEY`, `EULE_BLOB_S3_SECRET_KEY` or `EULE_BLOB_S3_BUCKET` is missing. `rustfs-init` is safe to rerun; it creates the bucket only when `head-bucket` fails.
- **API cannot reach blobs** — the host API uses `EULE_BLOB_S3_ENDPOINT_URL=http://localhost:9000`; containers use `http://rustfs:9000`. Confirm `podman compose ... ps` shows `rustfs` healthy and `rustfs-init` exited 0.
- **Port already in use** — check that the SPA (5173) and docs (5174) do not collide; stop old dev servers. RustFS uses 9000/9001; stop conflicting local services if needed.
