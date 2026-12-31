"""Opt-in retrieval evaluation runner (ADR 0009).

Run from ``backend/`` against a configured Neo4j stack and embedding provider::

    uv run python -m evals.runner --output evals/results/baseline.json

The runner seeds the versioned corpus (with the current chunking settings and
embedding spaces), calls the real ``SearchService`` for every query in every
mode, and writes a JSON report with recall@k, MRR and nDCG@10 overall and per
result type. Configuration is recorded alongside the results and never includes
API keys or other secrets.

Online network/service execution is opt-in: unit tests exercise the metric,
corpus and evaluation logic with fakes and never connect to Neo4j or an
embedding provider.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.graph.schema import apply_schema
from app.search.factory import build_embedding_service
from app.search.models import (
    SEARCH_MODES,
    SEARCH_TYPES,
    SearchHit,
    SearchMode,
    SearchRequest,
    SearchResult,
    SearchType,
)
from app.search.registry import EmbeddingSpaceRegistry, parse_embedding_spaces
from app.search.repository import Neo4jSearchRepository
from app.search.retrieval import SearchService
from app.storage import create_blob_store
from evals.corpus import (
    Corpus,
    CorpusIds,
    QuerySet,
    ResolvedQuery,
    load_corpus,
    load_queries,
    resolve_queries,
)
from evals.metrics import (
    QueryMetrics,
    RankedHit,
    evaluate_ranking,
    ranked_hits_from_result,
    summarize_metrics,
)
from evals.seeding import seed_corpus

SCHEMA_VERSION = 1
NDCG_K = 10
EVALS_DIR = Path(__file__).resolve().parent
DEFAULT_CORPUS_PATH = EVALS_DIR / "corpus" / "corpus.json"
DEFAULT_QUERIES_PATH = EVALS_DIR / "corpus" / "queries.json"
REPO_ROOT = EVALS_DIR.parents[1]


class SearchServiceLike(Protocol):
    def search(self, request: SearchRequest) -> SearchResult: ...


@dataclass(frozen=True, slots=True)
class QueryEvaluation:
    query_id: str
    mode: SearchMode
    result_type: SearchType
    category: str
    requires_visual: bool
    query: str
    metrics: QueryMetrics
    ranked: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "mode": self.mode,
            "result_type": self.result_type,
            "category": self.category,
            "requires_visual": self.requires_visual,
            "query": self.query,
            "metrics": {
                "recall_at_k": round(self.metrics.recall_at_k, 6),
                "mrr": round(self.metrics.mrr, 6),
                "ndcg_at_10": round(self.metrics.ndcg_at_10, 6),
            },
            "ranked": list(self.ranked),
        }


def _reverse_key_maps(
    ids: CorpusIds,
) -> tuple[
    dict[str, str],
    dict[tuple[str, str], str],
    dict[str, str],
    dict[str, str],
]:
    paper_keys = {paper_id: key for key, paper_id in ids.papers.items()}
    section_keys = {
        (paper_key, section_id): section_key
        for (paper_key, section_key), section_id in ids.sections.items()
    }
    figure_keys = {figure_id: key for key, (_, figure_id) in ids.figures.items()}
    note_keys = {note_id: key for key, note_id in ids.notes.items()}
    return paper_keys, section_keys, figure_keys, note_keys


def _serialize_hit(
    hit: SearchHit,
    *,
    paper_keys: Mapping[str, str],
    section_keys: Mapping[tuple[str, str], str],
    figure_keys: Mapping[str, str],
    note_keys: Mapping[str, str],
) -> dict[str, Any]:
    entry: dict[str, Any] = {"type": hit.type, "score": round(hit.score, 6)}
    if hit.type == "paper":
        paper_key = paper_keys.get(hit.id, hit.id)
        entry["key"] = paper_key
        if hit.section is not None and hit.section.id is not None:
            entry["section"] = section_keys.get((paper_key, hit.section.id), hit.section.id)
        else:
            entry["section"] = None
    elif hit.type == "note":
        entry["key"] = note_keys.get(hit.id, hit.id)
    else:
        entry["key"] = figure_keys.get(hit.id, hit.id)
    return entry


def _serialize_hits(result: SearchResult, ids: CorpusIds) -> tuple[dict[str, Any], ...]:
    paper_keys, section_keys, figure_keys, note_keys = _reverse_key_maps(ids)
    return tuple(
        _serialize_hit(
            hit,
            paper_keys=paper_keys,
            section_keys=section_keys,
            figure_keys=figure_keys,
            note_keys=note_keys,
        )
        for hit in result.hits
    )


def _normalize_modes(modes: Sequence[str]) -> tuple[SearchMode, ...]:
    selected: list[SearchMode] = []
    for mode in modes:
        if mode not in SEARCH_MODES:
            raise ValueError(f"Unknown search mode: {mode!r}; expected {', '.join(SEARCH_MODES)}")
        if mode not in selected:
            selected.append(mode)
    if not selected:
        raise ValueError("At least one mode is required")
    return tuple(selected)


def evaluate_queries(
    resolved_queries: Sequence[ResolvedQuery],
    *,
    search_service: SearchServiceLike,
    ids: CorpusIds,
    modes: Sequence[str],
    top_k: int = 10,
    k: int = 10,
) -> tuple[QueryEvaluation, ...]:
    """Call the search service for every query and mode and score the results."""

    selected_modes = _normalize_modes(modes)
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer")
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError("k must be a positive integer")
    if top_k < max(k, NDCG_K):
        raise ValueError(
            f"top_k must be at least {max(k, NDCG_K)} for recall@{k} and nDCG@{NDCG_K}"
        )

    evaluations: list[QueryEvaluation] = []
    for resolved in resolved_queries:
        spec = resolved.spec
        for mode in selected_modes:
            result = search_service.search(
                SearchRequest(
                    query=spec.query,
                    mode=mode,
                    types=(spec.result_type,),
                    top_k=top_k,
                    filters=resolved.filters,
                    debug=False,
                )
            )
            hits: tuple[RankedHit, ...] = ranked_hits_from_result(result)
            metrics = evaluate_ranking(hits, resolved.targets, k=k, ndcg_k=NDCG_K)
            evaluations.append(
                QueryEvaluation(
                    query_id=spec.id,
                    mode=mode,
                    result_type=spec.result_type,
                    category=spec.category,
                    requires_visual=spec.requires_visual,
                    query=spec.query,
                    metrics=metrics,
                    ranked=_serialize_hits(result, ids),
                )
            )
    return tuple(evaluations)


def summarize_evaluations(
    evaluations: Sequence[QueryEvaluation],
    *,
    modes: Sequence[str] | None = None,
) -> dict[str, Any]:
    selected_modes = (
        _normalize_modes(modes)
        if modes is not None
        else tuple(mode for mode in SEARCH_MODES if any(item.mode == mode for item in evaluations))
    )
    summary: dict[str, Any] = {}
    for mode in selected_modes:
        mode_evaluations = [item for item in evaluations if item.mode == mode]
        by_result_type: dict[str, Any] = {}
        for result_type in SEARCH_TYPES:
            group = [item.metrics for item in mode_evaluations if item.result_type == result_type]
            by_result_type[result_type] = summarize_metrics(group).to_dict()
        summary[mode] = {
            "overall": summarize_metrics([item.metrics for item in mode_evaluations]).to_dict(),
            "by_result_type": by_result_type,
        }
    return summary


def build_run_config(
    *,
    settings: Settings,
    registry: EmbeddingSpaceRegistry,
    corpus: Corpus,
    query_set: QuerySet,
    top_k: int,
    k: int,
    modes: Sequence[str],
    git_revision: str | None,
    git_dirty: bool | None,
    timestamp: str,
) -> dict[str, Any]:
    """Capture reproducible configuration without secrets or API URLs."""

    return {
        "runner_schema_version": SCHEMA_VERSION,
        "timestamp": timestamp,
        "git_revision": git_revision,
        "git_dirty": git_dirty,
        "spaces": [
            {
                "name": space.name,
                "provider": space.provider,
                "model": space.model,
                "version": space.version,
                "dims": space.dims,
                "modalities": list(space.modalities),
                "embedding_meta": space.meta,
            }
            for space in registry
        ],
        "chunking": {
            "target_tokens": settings.chunk_target_tokens,
            "overlap_tokens": settings.chunk_overlap_tokens,
        },
        "retrieval": {
            "rrf_k": settings.retrieval_rrf_k,
            "overfetch_factor": settings.retrieval_overfetch_factor,
            "default_top_k": settings.retrieval_top_k,
        },
        "evaluation": {
            "top_k": top_k,
            "recall_k": k,
            "ndcg_k": NDCG_K,
            "modes": list(_normalize_modes(modes)),
        },
        "corpus": {
            "name": corpus.name,
            "version": corpus.version,
            "queries_version": query_set.version,
            "papers": len(corpus.papers),
            "queries": len(query_set.queries),
        },
    }


def run_evaluation(
    *,
    corpus: Corpus,
    query_set: QuerySet,
    ids: CorpusIds,
    search_service: SearchServiceLike,
    settings: Settings,
    registry: EmbeddingSpaceRegistry,
    top_k: int = 10,
    k: int = 10,
    modes: Sequence[str] = SEARCH_MODES,
    git_revision: str | None = None,
    git_dirty: bool | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Resolve, evaluate and build the versioned result document."""

    resolved = resolve_queries(query_set, corpus, ids)
    selected_modes = _normalize_modes(modes)
    evaluations = evaluate_queries(
        resolved,
        search_service=search_service,
        ids=ids,
        modes=selected_modes,
        top_k=top_k,
        k=k,
    )
    summary = summarize_evaluations(evaluations, modes=selected_modes)
    config = build_run_config(
        settings=settings,
        registry=registry,
        corpus=corpus,
        query_set=query_set,
        top_k=top_k,
        k=k,
        modes=selected_modes,
        git_revision=git_revision,
        git_dirty=git_dirty,
        timestamp=timestamp or datetime.now(UTC).isoformat(timespec="seconds"),
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "config": config,
        "summary": summary,
        "evaluations": [evaluation.to_dict() for evaluation in evaluations],
    }


def _git_info() -> tuple[str | None, bool | None]:
    try:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None, None
    return (revision or None), bool(status.strip())


def format_comparison(
    current_summary: Mapping[str, Any],
    previous_summary: Mapping[str, Any],
) -> list[str]:
    """Return human-readable metric deltas against an earlier result file."""

    lines: list[str] = []
    for mode, current_mode in current_summary.items():
        previous_mode = previous_summary.get(mode)
        if not isinstance(previous_mode, Mapping):
            continue
        scopes: list[tuple[str, Any, Any]] = [
            ("overall", current_mode.get("overall"), previous_mode.get("overall"))
        ]
        current_types = current_mode.get("by_result_type", {})
        previous_types = previous_mode.get("by_result_type", {})
        if isinstance(current_types, Mapping) and isinstance(previous_types, Mapping):
            for result_type in SEARCH_TYPES:
                if result_type in current_types and result_type in previous_types:
                    scopes.append(
                        (
                            result_type,
                            current_types[result_type],
                            previous_types[result_type],
                        )
                    )
        for scope, current_metrics, previous_metrics in scopes:
            if not isinstance(current_metrics, Mapping) or not isinstance(
                previous_metrics, Mapping
            ):
                continue
            deltas = []
            for metric in ("recall_at_k", "mrr", "ndcg_at_10"):
                current_value = float(current_metrics.get(metric, 0.0))
                previous_value = float(previous_metrics.get(metric, 0.0))
                deltas.append(f"{metric}={current_value - previous_value:+.4f}")
            lines.append(f"{mode}/{scope}: " + " ".join(deltas))
    return lines


def _summary_table(summary: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    for mode, mode_summary in summary.items():
        if not isinstance(mode_summary, Mapping):
            continue
        overall = mode_summary.get("overall", {})
        by_type = mode_summary.get("by_result_type", {})
        if isinstance(overall, Mapping):
            lines.append(
                f"{mode}/overall: recall@k={overall.get('recall_at_k', 0):.3f} "
                f"mrr={overall.get('mrr', 0):.3f} ndcg@10={overall.get('ndcg_at_10', 0):.3f}"
            )
        if isinstance(by_type, Mapping):
            for result_type in SEARCH_TYPES:
                metrics = by_type.get(result_type)
                if isinstance(metrics, Mapping):
                    lines.append(
                        f"{mode}/{result_type}: recall@k={metrics.get('recall_at_k', 0):.3f} "
                        f"mrr={metrics.get('mrr', 0):.3f} "
                        f"ndcg@10={metrics.get('ndcg_at_10', 0):.3f}"
                    )
    return lines


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m evals.runner",
        description="Seed the retrieval evaluation corpus and evaluate search quality.",
    )
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_PATH)
    parser.add_argument("--queries", type=Path, default=DEFAULT_QUERIES_PATH)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write the JSON result document here; omit to print it to stdout.",
    )
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--k", type=int, default=10, help="Recall@k cutoff.")
    parser.add_argument(
        "--modes",
        nargs="+",
        default=list(SEARCH_MODES),
        choices=list(SEARCH_MODES),
    )
    parser.add_argument(
        "--compare",
        type=Path,
        default=None,
        help="Earlier result JSON file to print metric deltas against.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.top_k < max(args.k, NDCG_K):
        _build_parser().error(
            f"--top-k must be at least {max(args.k, NDCG_K)} for recall@{args.k} and nDCG@{NDCG_K}"
        )
    corpus = load_corpus(args.corpus)
    query_set = load_queries(args.queries, corpus=corpus)
    settings = Settings()
    registry = parse_embedding_spaces(settings.embedding_spaces)
    if any(mode in ("semantic", "hybrid") for mode in args.modes) and not registry:
        raise RuntimeError(
            "No embedding spaces configured (EULE_EMBEDDING_SPACES is empty); "
            "configure at least one space for semantic/hybrid evaluation."
        )

    client = Neo4jClient.from_settings(settings)
    try:
        client.verify_connectivity()
        blob_store = create_blob_store(settings)
        apply_schema(client, registry)
        embedding_service = build_embedding_service(
            settings,
            client=client,
            blob_store=blob_store,
        )
        search_service = SearchService(
            repository=Neo4jSearchRepository(client),
            embedding_service=embedding_service,
            rrf_k=settings.retrieval_rrf_k,
            overfetch_factor=settings.retrieval_overfetch_factor,
            default_top_k=settings.retrieval_top_k,
        )
        ids = seed_corpus(
            corpus=corpus,
            client=client,
            blob_store=blob_store,
            embedding_service=embedding_service,
            chunk_target_tokens=settings.chunk_target_tokens,
            chunk_overlap_tokens=settings.chunk_overlap_tokens,
        )
        git_revision, git_dirty = _git_info()
        result = run_evaluation(
            corpus=corpus,
            query_set=query_set,
            ids=ids,
            search_service=search_service,
            settings=settings,
            registry=registry,
            top_k=args.top_k,
            k=args.k,
            modes=args.modes,
            git_revision=git_revision,
            git_dirty=git_dirty,
        )
    finally:
        client.close()

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )
        for line in _summary_table(result["summary"]):
            print(line)
        print(f"Wrote {args.output}")
    else:
        print(json.dumps(result, indent=2))

    if args.compare is not None:
        previous = json.loads(args.compare.read_text(encoding="utf-8"))
        previous_summary = previous.get("summary", {})
        if not isinstance(previous_summary, Mapping):
            raise ValueError("Comparison result file has no summary object")
        print(f"Comparison against {args.compare}:")
        for line in format_comparison(result["summary"], previous_summary):
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
