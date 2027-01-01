---
title: Retrieval evaluation
description: Corpus, metrics and opt-in runner for measuring retrieval quality (ADR 0009, ADR 0010).
---

# Retrieval evaluation

Retrieval quality is the core value of Eule, so chunking, index, fusion and embedding changes are measured against a small versioned corpus instead of judged by eye. The harness lives in `backend/evals/` and follows [ADR 0009](../adr/0009-embedding-spaces-and-hybrid-retrieval.md) and [ADR 0010](../adr/0010-multimodal-figure-retrieval.md).

The set starts small and hand-curated, and should grow whenever a real search fails. It is not a large benchmark and does not run paid API calls in CI.

## Corpus and queries

```
backend/evals/
  corpus/corpus.json       versioned public papers, excerpts, figures, categories and notes
  corpus/queries.json      hand-curated queries with expected targets and optional filters
  corpus/figures/          figure crop PNGs referenced by corpus.json
  metrics.py               pure recall@k, MRR and nDCG@10 functions
  corpus.py                validation, key resolution and filter translation
  seeding.py               idempotent seeding, chunking and embedding through existing services
  runner.py                opt-in CLI and result document builder
```

`corpus.json` (version `eule-retrieval-corpus-v1`) contains four public papers (Attention Is All You Need, BERT, Dense Passage Retrieval, ColBERT) with short section excerpts, metadata, authors, categories, researcher notes and four figure crops. Sources and figure attribution are recorded in the corpus file. The excerpts are realistic enough to exercise chunking and passage matching while keeping the corpus small and reviewable; actual PDFs are not required to run it.

`queries.json` covers:

- **passages** — expected paper plus section key (matches the returned paper hit's best-chunk section context);
- **papers** — expected paper key, with optional graded relevance (`relevance`, default 1);
- **notes** — expected seeded note key;
- **figures** — caption-matching queries and `requires_visual: true` queries that need the multimodal image space, since the caption wording alone does not describe the visual content;
- **filters** — `category` (including descendants), `year_from`/`year_to`, `author`, `paper` and `section_kind`, including note and figure filters.
- **multi_hop** — relational queries whose expected nodes require combining evidence across a note/claim, passage and paper (for example a researcher claim grounded in a paper section);
- **relational** — queries whose expected nodes are linked by shared categories or related notes/papers (graded expected lists with more than one node).

Expected targets store stable corpus keys rather than graph UUIDs, so results remain comparable across runs after reseeding. The runner resolves keys to UUIDs after seeding. Validation rejects dangling keys, missing figure files, duplicate ids, bad relevance grades and invalid filter shapes.

## Metrics

For each query the runner calls the real `SearchService` with `types` set to the query's expected result type (`paper`, `note` or `figure`) and the translated filters, requesting at least `top_k` hits. It reports the macro average across queries:

- **recall@k** — fraction of expected targets found in the top `k` hits (default `k = 10`); a query with multiple expected targets can score partially;
- **MRR** — reciprocal rank of the first relevant hit in the ranked list (0 if none);
- **nDCG@10** — graded nDCG over the top 10 hits with gain `2^relevance - 1`, normalised by the ideal ordering of the expected targets.

A hit matches an expected target when its result type and node id match; a paper target with a section also requires the hit's section context to match that section. Duplicate hits for the same target do not inflate metrics. Summary output is reported per mode (`hybrid`, `keyword`, `semantic`) and per result type (`paper`, `note`, `figure`), alongside an overall row.

All metric functions are pure and unit-tested offline with hand-computed values in `backend/tests/test_evals_metrics.py`.

## Running the evaluation

The runner is **opt-in** and needs:

- a running Neo4j configured through `.env` (`EULE_NEO4J_*`);
- at least one configured embedding space (`EULE_EMBEDDING_SPACES`) and the provider settings it needs (`EULE_EMBEDDING_API_URL`, `EULE_EMBEDDING_API_KEY` for `openai_compatible`). For the documented first text baseline, set in `.env` (API key is your own secret, never committed):

    ```bash
    EULE_EMBEDDING_API_URL=https://api.mistral.ai/v1
    EULE_EMBEDDING_API_KEY=
    EULE_EMBEDDING_SPACES={"text":{"provider":"openai_compatible","model":"mistral-embed","version":"1","dims":1024,"modalities":["text"]}}
    ```

    See [Embedding spaces](../operations/configuration.md#embedding-spaces) for the schema, the empty-registry behavior and the backfill steps.

- a configured blob backend for figure crops (`filesystem` works offline; `s3` uses the local RustFS stack);
- for visual figure queries, an image-capable multimodal space and provider. The built-in `openai_compatible` adapter is text-only, so without an image space figures are evaluated through caption/OCR text only and the visual queries will miss, which is the expected graceful degradation from ADR 0010.

Use a **dedicated Neo4j database/stack** for evaluation or accept that the runner purges and recreates only its own marked corpus. Seeded corpus papers carry `Paper.external_ids.eval_corpus = <corpus name>`. Before seeding, the runner deletes only papers with that marker, their derived sections/chunks/figures and notes anchored under them; if a non-evaluation paper already owns one of the corpus identifiers (DOI/arXiv), it aborts with `EvaluationIsolationError` instead of touching researcher data.

From the repository root, start the local containers and run the baseline:

```bash
cp .env.example .env                       # set Neo4j credentials, blob backend and the baseline embedding spaces above
podman compose --env-file .env -f infra/compose.yaml up -d neo4j rustfs rustfs-init
cd backend
uv run python -m evals.runner --output evals/results/baseline.json
```

GROBID is not needed: the corpus stores metadata, section excerpts and figure crops directly. Seeding still uses the real chunking stage with the current `EULE_CHUNK_TARGET_TOKENS`/`EULE_CHUNK_OVERLAP_TOKENS`, stores crops through the configured `BlobStore`, writes graph data through the existing repositories (preserving notes/categories semantics), computes vectors through `EmbeddingService` for every configured space, waits for Neo4j indexes, and then calls the real search service for every query and mode.

Useful options:

```bash
# Compare a later run against the earlier result file and print metric deltas
uv run python -m evals.runner --output evals/results/chunk-300.json \
  --compare evals/results/baseline.json

# Only keyword mode, or a larger recall cutoff with matching top_k
uv run python -m evals.runner --modes keyword --output evals/results/keyword.json
uv run python -m evals.runner --k 20 --top-k 20 --output evals/results/k20.json
```

`--top-k` must be at least `max(k, 10)` so recall@k and nDCG@10 have enough hits.

## Result schema

Results are written as JSON and are intended to be committed (without secrets) so later ranking changes can be compared against them:

```json
{
    "schema_version": 1,
    "config": {
        "runner_schema_version": 1,
        "timestamp": "2026-12-31T12:00:00+00:00",
        "git_revision": "<git sha>",
        "git_dirty": false,
        "spaces": [
            {
                "name": "text",
                "provider": "openai_compatible",
                "model": "mistral-embed",
                "version": "1",
                "dims": 1024,
                "modalities": ["text"],
                "embedding_meta": "openai_compatible/mistral-embed@1"
            }
        ],
        "chunking": { "target_tokens": 500, "overlap_tokens": 75 },
        "retrieval": { "rrf_k": 60, "overfetch_factor": 4, "default_top_k": 10 },
        "evaluation": {
            "top_k": 10,
            "recall_k": 10,
            "ndcg_k": 10,
            "modes": ["hybrid", "keyword", "semantic"]
        },
        "corpus": {
            "name": "eule-retrieval-corpus-v1",
            "version": "1",
            "queries_version": "1",
            "papers": 4,
            "queries": 39
        }
    },
    "summary": {
        "hybrid": {
            "overall": { "queries": 39, "recall_at_k": 0.0, "mrr": 0.0, "ndcg_at_10": 0.0 },
            "by_result_type": {
                "paper": { "queries": 20, "recall_at_k": 0.0, "mrr": 0.0, "ndcg_at_10": 0.0 },
                "note": { "queries": 10, "recall_at_k": 0.0, "mrr": 0.0, "ndcg_at_10": 0.0 },
                "figure": { "queries": 9, "recall_at_k": 0.0, "mrr": 0.0, "ndcg_at_10": 0.0 }
            }
        }
    },
    "evaluations": [
        {
            "query_id": "passage-transformer-scaling",
            "mode": "hybrid",
            "result_type": "paper",
            "category": "passage",
            "requires_visual": false,
            "query": "...",
            "metrics": { "recall_at_k": 1.0, "mrr": 1.0, "ndcg_at_10": 1.0 },
            "ranked": [
                {
                    "type": "paper",
                    "ref": "attention-is-all-you-need",
                    "section": "scaled-dot-product-attention",
                    "score": 0.032
                }
            ]
        }
    ]
}
```

The numeric placeholders above are illustrative only; real result files contain the measured values. Configuration records model/space identity, dimensions, chunk settings, RRF `k`, git revision, dirty state, timestamp and corpus/query versions. It deliberately excludes API keys, bearer tokens, API URLs and Neo4j credentials.

## Baseline status and initial choices

The first live baseline is committed as `backend/evals/results/baseline.json` (run against the local Podman stack with the `mistral-embed` text space). The model configuration is `text` → `openai_compatible` / `mistral-embed` / version `1` / `dims: 1024` / `text` modality (`embedding_meta: openai_compatible/mistral-embed@1`); the image space remains unconfigured until #51, so figure vectors come from caption/OCR text only.

The recorded configuration defaults are:

- **chunking:** target 500 tokens, overlap 75 tokens (ADR 0009 default; configurable through `EULE_CHUNK_TARGET_TOKENS`/`EULE_CHUNK_OVERLAP_TOKENS`);
- **fusion:** Reciprocal Rank Fusion `k = 60`, over-fetch factor 4, default `top_k = 10`;
- **evaluation:** `top_k = 10`, recall@k cutoff 10, nDCG@10, modes hybrid/keyword/semantic; corpus `eule-retrieval-corpus-v1` (4 papers, 39 queries);
- **embedding spaces:** model-agnostic registry (`EULE_EMBEDDING_SPACES`); the text space provides passages, papers, notes and figure caption/OCR embeddings, and an optional multimodal image space adds figure crop vectors for visual matching. The default empty registry stays supported but makes `hybrid` keyword-only and `semantic` empty, and the runner refuses semantic/hybrid evaluation without spaces.

Baseline summary (macro averages, 39 queries):

| Mode     | Recall@10 | MRR   | nDCG@10 |
| -------- | --------- | ----- | ------- |
| hybrid   | 1.000     | 0.968 | 0.973   |
| keyword  | 0.974     | 0.962 | 0.960   |
| semantic | 0.974     | 0.944 | 0.950   |

Per result type: hybrid paper 1.000/0.975/0.979, note 1.000/1.000/0.992, figure 1.000/0.917/0.937; semantic paper 0.950/0.925/0.932. The hybrid pipeline beats keyword and semantic alone on every headline metric in this corpus. Figure queries are evaluated through caption/OCR text only until an image-capable space exists; re-run the baseline after adding one or changing the model/chunking.

To compare candidates, run the same corpus with alternative configured spaces or `EULE_CHUNK_*` values into separate result files and use `--compare`, recording the metric deltas and trade-offs. A new embedding model should use a new space name and schema setup per ADR 0009.

## Offline tests

Unit tests cover metric math, corpus/query validation, filter/target resolution, result serialization, secret redaction, comparison output and runner orchestration with fakes; they make no network or Neo4j calls:

```bash
cd backend
uv run pytest tests/test_evals_metrics.py tests/test_evals_corpus.py tests/test_evals_runner.py
```

An integration test (`tests/integration/test_evals_runner.py`) seeds the corpus against a disposable Podman Neo4j with the fake embedding provider, checks search execution and scoped purge behaviour, and is skipped when Podman/image is unavailable (same convention as the other integration tests). Real provider runs remain opt-in via the command above.
