# 0014. Local-only deployment with Podman

- Status: Superseded by [0025](0025-containerized-local-stack.md)
- Date: 2026-12-31

## Context

The first iteration runs on the researchers' own machines. Later it may be deployed to a server or cloud, possibly with the same containers. The brief requires Podman rather than Docker. Keeping everything containerised now (API, worker, frontend, reverse proxy) would add build and runtime complexity before the code exists.

## Decision

- **First iteration is local-only.** API, worker and frontend run as host processes via `uv run` and `pnpm`; only the two dependency services run in containers.
- **Container runtime is Podman.** `infra/compose.yaml` defines `neo4j` (5 community, named volume) and `grobid`. Commands are `podman compose --env-file .env -f infra/compose.yaml up -d` (or `podman-compose`); no `docker` commands or `Dockerfile` names anywhere. Future container files are `Containerfile`, and the cloud path targets any OCI runtime.
- All published ports bind to `127.0.0.1`. SELinux hosts need `:Z` on bind mounts (named volumes are labelled by Podman).
- **Configuration** comes from environment variables with the `EULE_` prefix. A single root `.env` (untracked) feeds both compose (`--env-file .env`) and the backend settings; `.env.example` documents it. Secrets never enter the repository.
- **Dependencies (first stack):** `neo4j`, `grobid`. SQLite and blobs are plain host paths.
- **Future path (not built now):** `Containerfile`s for API and worker, static frontend served by Caddy (TLS, same-origin `/api`), S3-compatible blob storage, managed Neo4j, and deployment to any container host.

## Consequences

- Fast iteration and debugging on the host; no API image build during early work.
- Development and future production differ (host Python/Node vs. containers); Dockerfiles/Containerfiles must be added before cloud deployment and tested then.
- Rootless Podman quirks are possible (Neo4j data volume ownership, image pulls); the compose file stays minimal and notes them.
- Backups are manual: `neo4j-admin database dump` in the Neo4j container plus a copy of the blob directory.
- No TLS and no authentication locally; exposure beyond localhost is out of scope until ADR 0006 is revisited.
