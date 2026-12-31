---
title: Configuration
description: Environment variables, the root .env file and secrets.
---

# Configuration

Eule is configured through environment variables with the `EULE_` prefix. They are documented in [`.env.example`](https://github.com/Meteord/eule/blob/main/.env.example) at the repository root; copy it to `.env` (untracked) and fill in your values.

```bash
cp .env.example .env
```

- Compose reads the same root `.env` via `--env-file .env`.
- The backend loads the variables in `backend/app/core/config.py` with pydantic-settings.
- **Never commit `.env` or API keys.** The repo runs detect-secrets on every commit and gitleaks over history in CI.

## Reference

| Variable                                                   | Purpose                                                                                                                                            |
| ---------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `EULE_NEO4J_URI`, `EULE_NEO4J_USER`, `EULE_NEO4J_PASSWORD` | Neo4j connection (`bolt://localhost:7687` by default). The password is required by `infra/compose.yaml`; compose refuses to start without it.      |
| `EULE_GROBID_URL`                                          | GROBID base URL (default `http://localhost:8070`)                                                                                                  |
| `EULE_MISTRAL_API_KEY`, `EULE_MISTRAL_OCR_MODEL`           | Mistral OCR fallback for scanned or hard PDFs ([ADR 0008](../adr/0008-pdf-extraction-pipeline.md))                                                 |
| `EULE_EMBEDDING_SPACES`                                    | JSON registry of embedding spaces: name → `{provider, model, dims, modalities}` ([ADR 0009](../adr/0009-embedding-spaces-and-hybrid-retrieval.md)) |
| Provider-specific keys                                     | e.g. `EULE_VOYAGE_API_KEY`, `EULE_OPENAI_API_KEY` — whichever providers the registry names                                                         |
| `EULE_BLOB_DIR`, `EULE_QUEUE_DB_PATH`                      | Local storage paths: blob directory (PDFs, figure crops) and SQLite queue file                                                                     |
| `EULE_INGEST_*`                                            | Quality-gate thresholds and chunk size/overlap defaults                                                                                            |
| `EULE_RETRIEVAL_*`                                         | `top_k`, RRF `k` (default 60), per-source limits                                                                                                   |

## Embedding spaces

`EULE_EMBEDDING_SPACES` is a JSON object that declares named vector spaces. Each entry needs a `provider`, `model`, `dims` and `modalities`. Space names must be valid Cypher identifier fragments because they become property and index names (`emb_<space>`, `vec_<label>_<space>`).

```json
{
    "text": { "provider": "...", "model": "...", "dims": 1024, "modalities": ["text"] },
    "image": { "provider": "...", "model": "...", "dims": 1024, "modalities": ["text", "image"] }
}
```

The first set consists of `text` (text → text) and `image` (multimodal, text and images in one space). The `image` space is optional: without an image-capable provider, figures are indexed and searched through caption and OCR text only. Changing models means registering a new space (e.g. `text_v2`), creating its index, running the backfill job and switching queries — never changing dimensions in place.
