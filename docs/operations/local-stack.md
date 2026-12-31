---
title: Local stack
description: Start Neo4j and GROBID with Podman and run the host processes.
---

# Local stack

Eule runs local: Neo4j and GROBID as Podman containers, everything else as host processes. **Use Podman only** — never `docker` or `docker compose` in commands, scripts or docs.

## Prerequisites

- Podman with a compose provider (`podman compose`, or `podman-compose`)
- `uv` (Python package manager)
- Python 3.12+
- `pnpm` and Node.js LTS (for the SPA and these docs)

## Start the containers

From the repository root:

```bash
cp .env.example .env          # then set EULE_NEO4J_PASSWORD in .env
podman compose --env-file .env -f infra/compose.yaml up -d
podman compose --env-file .env -f infra/compose.yaml ps
podman compose --env-file .env -f infra/compose.yaml logs -f neo4j grobid
podman compose --env-file .env -f infra/compose.yaml down
```

If `podman compose` is not available, `podman-compose` works. If the compose provider ignores `--env-file`, export the variables from `.env` first.

GROBID loads its models on first start, so allow a long warm-up before the healthcheck passes. On SELinux hosts, bind mounts need `:Z` relabeling; named volumes such as `neo4j_data` are labeled by Podman.

## Run the host processes

From the repository root (see [AGENTS.md](https://github.com/Meteord/eule/blob/main/AGENTS.md)). The frontend and worker commands describe the target layout; the backend API and its tests exist already.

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

| Service  | Port(s)                               | Notes                                 |
| -------- | ------------------------------------- | ------------------------------------- |
| `neo4j`  | `127.0.0.1:7474` browser, `7687` bolt | Data in the `neo4j_data` named volume |
| `grobid` | `127.0.0.1:8070`                      | `JAVA_OPTS=-Xmx2g`                    |
| API      | `8000`                                | Unauthenticated, localhost only       |
| SPA      | `5173`                                | Vite dev server                       |
| Docs     | `5174`                                | VitePress dev server                  |

Local storage on the host:

- `EULE_BLOB_DIR` (default `var/blobs` relative to the repository root) — PDFs and figure crops, content-addressed by SHA-256
- `EULE_QUEUE_DB_PATH` (default `./var/queue.db`) — SQLite Huey queue plus operational ingestion job records, shared by API and worker in WAL mode. Not a system of record; losing it only requires re-enqueueing papers still in a pending status (see [Configuration](./configuration.md#queue-database-and-job-runtime) and [Backups](./backups.md))

## Troubleshooting

- **Neo4j not ready** — the healthcheck uses `cypher-shell` and `EULE_NEO4J_PASSWORD`; check `logs neo4j`. Rootless Podman can run into ownership issues on the data volume.
- **GROBID slow to start** — expected on first start while models load; the healthcheck allows a 60 s start period.
- **Port already in use** — check that the SPA (5173) and docs (5174) do not collide; stop old dev servers.
