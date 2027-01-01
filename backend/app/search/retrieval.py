"""Hybrid search service: query embedding, source queries and RRF fusion.

``SearchService`` runs the same pipeline for ``keyword``, ``semantic`` and
``hybrid`` modes. Keyword mode disables vector sources and never calls an
embedding provider; semantic mode disables full-text sources; hybrid mode runs
both and fuses their ranked lists in the application layer.

The query is embedded once per applicable embedding space (text spaces for all
searched labels and, when figures are requested, text-accepting image spaces
for figure crop vectors). An embedding failure raises
:class:`QueryEmbeddingError` before any graph query runs so callers can return
the standard 502 envelope instead of silently degrading to keyword search.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from app.search.fusion import fuse_ranked_lists
from app.search.models import (
    DEFAULT_OVERFETCH_FACTOR,
    DEFAULT_RRF_K,
    DEFAULT_SEARCH_TOP_K,
    MAX_SEARCH_DEPTH,
    MAX_SEARCH_TOP_K,
    SEARCH_MODES,
    SEARCH_TYPES,
    RankedCandidateList,
    SearchCandidate,
    SearchRequest,
    SearchResult,
    SearchType,
)
from app.search.registry import EmbeddingSpaceRegistry, EmbeddingSpaceSpec
from app.search.repository import SearchRepositoryProtocol
from app.search.service import EmbeddingService

logger = logging.getLogger(__name__)

MAX_PARALLEL_QUERIES = 8

_LUCENE_SPECIAL_CHARS = frozenset('\\+-!(){}[]^"~*?:/&|')
_LUCENE_RESERVED_WORDS = frozenset({"AND", "OR", "NOT", "TO"})


class QueryEmbeddingError(RuntimeError):
    """Query embedding failed for one applicable space (mapped to HTTP 502)."""

    def __init__(self, space: str, reason: str) -> None:
        self.space = space
        self.reason = reason
        self.details = {"space": space, "reason": reason}
        super().__init__(f"Query embedding failed for space {space!r}: {reason}")


def lucene_query_text(text: str) -> str:
    """Turn user input into literal Lucene search text.

    The query parser must never interpret user input as Lucene syntax: special
    characters are backslash-escaped and boolean/range keywords are lowercased
    so they are searched as ordinary terms. Whitespace separates terms.
    """

    tokens: list[str] = []
    for raw_token in text.split():
        token = raw_token.lower() if raw_token in _LUCENE_RESERVED_WORDS else raw_token
        escaped = "".join(
            f"\\{character}" if character in _LUCENE_SPECIAL_CHARS else character
            for character in token
        )
        if escaped:
            tokens.append(escaped)
    return " ".join(tokens)


def _normalize_types(types: Sequence[str]) -> tuple[SearchType, ...]:
    selected: list[SearchType] = []
    for item in types:
        if item not in SEARCH_TYPES:
            raise ValueError(f"Unknown search type: {item!r}")
        if item not in selected:
            selected.append(item)
    if not selected:
        raise ValueError("types must not be empty")
    return tuple(selected)


class SearchService:
    """Coordinate query embedding, source retrieval and RRF fusion."""

    def __init__(
        self,
        *,
        repository: SearchRepositoryProtocol,
        embedding_service: EmbeddingService,
        rrf_k: int = DEFAULT_RRF_K,
        overfetch_factor: int = DEFAULT_OVERFETCH_FACTOR,
        default_top_k: int = DEFAULT_SEARCH_TOP_K,
    ) -> None:
        for name, value in (
            ("rrf_k", rrf_k),
            ("overfetch_factor", overfetch_factor),
            ("default_top_k", default_top_k),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if default_top_k > MAX_SEARCH_TOP_K:
            raise ValueError(f"default_top_k must be at most {MAX_SEARCH_TOP_K}")
        self._repository = repository
        self._embedding_service = embedding_service
        self._rrf_k = rrf_k
        self._overfetch_factor = overfetch_factor
        self._default_top_k = default_top_k

    @property
    def registry(self) -> EmbeddingSpaceRegistry:
        return self._embedding_service.registry

    @property
    def default_top_k(self) -> int:
        return self._default_top_k

    def _keyword_specs(self, types: Sequence[SearchType]) -> list[tuple[str, str]]:
        specs: list[tuple[str, str]] = []
        if "paper" in types:
            specs.append(("keyword:paper", "Paper"))
            specs.append(("keyword:chunk", "Chunk"))
        if "web_page" in types:
            specs.append(("keyword:web_chunk", "WebChunk"))
        if "note" in types:
            specs.append(("keyword:note", "Note"))
        if "figure" in types:
            specs.append(("keyword:figure", "Figure"))
        return specs

    def _semantic_specs(
        self, types: Sequence[SearchType]
    ) -> tuple[list[tuple[str, EmbeddingSpaceSpec, str]], list[EmbeddingSpaceSpec]]:
        registry = self.registry
        text_spaces = registry.text_spaces()
        image_spaces = tuple(space for space in registry.image_spaces() if space.accepts_text)
        specs: list[tuple[str, EmbeddingSpaceSpec, str]] = []
        if "paper" in types:
            for space in text_spaces:
                specs.append((f"semantic:paper:{space.name}", space, "Paper"))
                specs.append((f"semantic:chunk:{space.name}", space, "Chunk"))
        if "web_page" in types:
            for space in text_spaces:
                specs.append((f"semantic:web_chunk:{space.name}", space, "WebChunk"))
        if "note" in types:
            for space in text_spaces:
                specs.append((f"semantic:note:{space.name}", space, "Note"))
        if "figure" in types:
            for space in text_spaces:
                specs.append((f"semantic:figure:{space.name}", space, "Figure"))
            for space in image_spaces:
                specs.append((f"semantic:figure:{space.name}", space, "Figure"))
        spaces_to_embed: list[EmbeddingSpaceSpec] = []
        seen_names: set[str] = set()
        for _, space, _ in specs:
            if space.name not in seen_names:
                seen_names.add(space.name)
                spaces_to_embed.append(space)
        return specs, spaces_to_embed

    def _embed_query_spaces(
        self,
        query: str,
        spaces: Sequence[EmbeddingSpaceSpec],
    ) -> dict[str, tuple[float, ...]]:
        vectors: dict[str, tuple[float, ...]] = {}
        for space in spaces:
            try:
                vectors[space.name] = self._embedding_service.embed_query(space.name, query)
            except Exception as exc:  # noqa: BLE001 - provider errors map to 502
                logger.warning(
                    "Query embedding failed for space %s: %s",
                    space.name,
                    type(exc).__name__,
                )
                raise QueryEmbeddingError(space.name, str(exc)) from exc
        return vectors

    def _run_sources(
        self,
        tasks: Sequence[tuple[str, Callable[[], tuple[SearchCandidate, ...]]]],
    ) -> list[RankedCandidateList]:
        if not tasks:
            return []
        if len(tasks) == 1:
            source, call = tasks[0]
            return [RankedCandidateList(source=source, candidates=tuple(call()))]
        workers = min(len(tasks), MAX_PARALLEL_QUERIES)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [(source, executor.submit(call)) for source, call in tasks]
            return [
                RankedCandidateList(source=source, candidates=tuple(future.result()))
                for source, future in futures
            ]

    def search(self, request: SearchRequest) -> SearchResult:
        if not isinstance(request.query, str) or not request.query.strip():
            raise ValueError("query must not be blank")
        query = request.query.strip()
        if request.mode not in SEARCH_MODES:
            raise ValueError(f"Unknown search mode: {request.mode!r}")
        types = _normalize_types(request.types)
        top_k = self._default_top_k if request.top_k is None else request.top_k
        if (
            isinstance(top_k, bool)
            or not isinstance(top_k, int)
            or not 1 <= top_k <= MAX_SEARCH_TOP_K
        ):
            raise ValueError(f"top_k must be between 1 and {MAX_SEARCH_TOP_K}")
        offset = request.offset
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        depth = offset + top_k
        if depth > MAX_SEARCH_DEPTH:
            raise ValueError(f"offset + top_k must be at most {MAX_SEARCH_DEPTH}")
        filters = request.filters
        if (
            filters.year_from is not None
            and filters.year_to is not None
            and filters.year_from > filters.year_to
        ):
            raise ValueError("year_from must be less than or equal to year_to")

        keyword_enabled = request.mode in ("keyword", "hybrid")
        semantic_enabled = request.mode in ("semantic", "hybrid")

        keyword_specs = self._keyword_specs(types) if keyword_enabled else []
        semantic_specs: list[tuple[str, EmbeddingSpaceSpec, str]] = []
        spaces_to_embed: list[EmbeddingSpaceSpec] = []
        if semantic_enabled:
            semantic_specs, spaces_to_embed = self._semantic_specs(types)

        # Embed once per applicable space before any graph query; failure raises
        # QueryEmbeddingError and never falls back to keyword results.
        query_vectors = self._embed_query_spaces(query, spaces_to_embed)

        lucene_text = lucene_query_text(query) if keyword_specs else ""
        # Each source contributes a prefix of ``depth`` candidates so RRF ranks
        # stay global source ranks (never page-local) and the requested offset
        # is sliceable from the fused ranking.
        fetch_limit = depth * self._overfetch_factor if filters.active else depth
        tasks: list[tuple[str, Callable[[], tuple[SearchCandidate, ...]]]] = []
        if lucene_text:
            for source, label in keyword_specs:
                tasks.append(
                    (
                        source,
                        partial(
                            self._repository.search_fulltext,
                            label=label,
                            query=lucene_text,
                            limit=depth,
                            fetch_limit=fetch_limit,
                            filters=filters,
                        ),
                    )
                )
        for source, space, label in semantic_specs:
            tasks.append(
                (
                    source,
                    partial(
                        self._repository.search_vector,
                        label=label,
                        space=space,
                        vector=query_vectors[space.name],
                        limit=depth,
                        fetch_limit=fetch_limit,
                        filters=filters,
                    ),
                )
            )

        ranked_lists = self._run_sources(tasks)
        fused = fuse_ranked_lists(
            ranked_lists,
            rrf_k=self._rrf_k,
            debug=request.debug,
        )
        return SearchResult(
            query=query,
            mode=request.mode,
            top_k=top_k,
            offset=offset,
            total=len(fused),
            hits=fused[offset:depth],
        )
