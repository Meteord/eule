"""Embedding service for papers, chunks, notes and figures (ADR 0009, ADR 0010).

Inputs are composed from node fields with their surrounding context:

- ``Chunk``: paper title + section title + chunk text (stored ``Chunk.text`` stays clean).
- ``Paper``: title + abstract.
- ``Note``: title + body.
- ``Figure`` text: caption + OCR text; ``Figure`` image: the stored crop bytes.

All provider calls go through the registry and provider boundary with
document/query task hints and provider-sized batching. Vectors and the
producing-model metadata are written through :mod:`app.search.store`; user data
fields are never modified here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeVar

from app.search.provider import (
    EmbeddingConfigurationError,
    EmbeddingInput,
    EmbeddingProvider,
    EmbeddingProviders,
    ImageInput,
    TextInput,
    iter_embedding_batches,
)
from app.search.registry import (
    EmbeddingSpaceRegistry,
    EmbeddingSpaceSpec,
)
from app.search.store import (
    ChunkVectorTarget,
    FigureVectorTarget,
    NoteVectorTarget,
    PaperVectorTarget,
    VectorStoreProtocol,
    VectorTarget,
    is_vector_current,
)
from app.storage.blobs import BlobStore

_TargetT = TypeVar("_TargetT", bound=VectorTarget)

FIGURE_CROP_MIME_TYPE = "image/png"


def compose_embedding_text(*parts: str | None) -> str:
    """Join non-empty context parts with paragraph breaks."""

    cleaned = [part.strip() for part in parts if isinstance(part, str) and part.strip()]
    return "\n\n".join(cleaned)


def chunk_embedding_text(
    *,
    paper_title: str | None,
    section_title: str | None,
    chunk_text: str,
) -> str:
    """Embedding input for a chunk: paper title + section context + clean text."""

    return compose_embedding_text(paper_title, section_title, chunk_text)


def paper_embedding_text(*, title: str | None, abstract: str | None) -> str:
    return compose_embedding_text(title, abstract)


def note_embedding_text(*, title: str | None, body: str | None) -> str:
    return compose_embedding_text(title, body)


def figure_text_embedding_text(*, caption: str | None, ocr_text: str | None) -> str:
    return compose_embedding_text(caption, ocr_text)


@dataclass(frozen=True, slots=True)
class EmbeddingCount:
    label: str
    space: str
    embedded: int


@dataclass(frozen=True, slots=True)
class EmbeddingSummary:
    """Counts of vectors written by one service operation."""

    counts: tuple[EmbeddingCount, ...] = ()
    skipped: int = 0

    @property
    def total_embedded(self) -> int:
        return sum(count.embedded for count in self.counts)

    def embedded_for(self, label: str, space: str) -> int:
        return sum(
            count.embedded for count in self.counts if count.label == label and count.space == space
        )


class _SummaryBuilder:
    def __init__(self) -> None:
        self._counts: dict[tuple[str, str], int] = {}
        self._skipped = 0

    def add(self, label: str, space: str, count: int) -> None:
        if count <= 0:
            return
        key = (label, space)
        self._counts[key] = self._counts.get(key, 0) + count

    def skip(self, count: int = 1) -> None:
        self._skipped += count

    def build(self) -> EmbeddingSummary:
        counts = tuple(
            EmbeddingCount(label=label, space=space, embedded=count)
            for (label, space), count in sorted(self._counts.items())
        )
        return EmbeddingSummary(counts=counts, skipped=self._skipped)


class EmbeddingService:
    """Compute and persist embeddings for all covered graph nodes."""

    def __init__(
        self,
        *,
        registry: EmbeddingSpaceRegistry,
        providers: EmbeddingProviders | None = None,
        store: VectorStoreProtocol,
        blob_store: BlobStore | None = None,
        batch_size: int | None = None,
    ) -> None:
        if batch_size is not None and (
            isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1
        ):
            raise ValueError("batch_size must be a positive integer")
        self._registry = registry
        self._providers = providers or EmbeddingProviders({})
        self._store = store
        self._blob_store = blob_store
        self._batch_size = batch_size

    @property
    def registry(self) -> EmbeddingSpaceRegistry:
        return self._registry

    @property
    def store(self) -> VectorStoreProtocol:
        return self._store

    @property
    def blob_store(self) -> BlobStore | None:
        return self._blob_store

    def _provider_for(self, space: EmbeddingSpaceSpec) -> EmbeddingProvider:
        return self._providers.for_space(space)

    def _embed_items(
        self,
        *,
        space: EmbeddingSpaceSpec,
        label: str,
        items: Sequence[tuple[str, EmbeddingInput]],
        builder: _SummaryBuilder,
    ) -> int:
        if not items:
            return 0
        provider = self._provider_for(space)
        node_ids = [node_id for node_id, _ in items]
        inputs = [input_item for _, input_item in items]
        written = 0
        for start, vectors in iter_embedding_batches(
            provider,
            space,
            inputs,
            task="document",
            batch_size=self._batch_size,
        ):
            batch_ids = node_ids[start : start + len(vectors)]
            batch_vectors = {
                node_id: vector for node_id, vector in zip(batch_ids, vectors, strict=True)
            }
            written += self._store.write_vectors(label, space, batch_vectors)
        builder.add(label, space.name, written)
        return written

    def embed_query(self, space_name: str, text: str) -> tuple[float, ...]:
        """Embed one query text into the named space with the query task hint."""

        space = self._registry.require(space_name)
        if not space.accepts_text:
            raise EmbeddingConfigurationError(
                f"Embedding space {space.name!r} does not accept text queries"
            )
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("query text must not be blank")
        provider = self._provider_for(space)
        vectors = list(
            iter_embedding_batches(
                provider,
                space,
                [TextInput(cleaned)],
                task="query",
                batch_size=self._batch_size,
            )
        )
        if len(vectors) != 1 or len(vectors[0][1]) != 1:
            raise EmbeddingConfigurationError(
                f"Embedding provider did not return one query vector for space {space.name!r}"
            )
        return vectors[0][1][0]

    def embed_note(
        self,
        note_id: str,
        *,
        title: str | None,
        body: str | None,
    ) -> EmbeddingSummary:
        """Embed a note's title and body into all configured text spaces."""

        text = note_embedding_text(title=title, body=body)
        builder = _SummaryBuilder()
        if not text:
            return builder.build()
        for space in self._registry.text_spaces():
            self._embed_items(
                space=space,
                label="Note",
                items=[(note_id, TextInput(text))],
                builder=builder,
            )
        return builder.build()

    def _embed_paper_targets(
        self,
        space: EmbeddingSpaceSpec,
        targets: Sequence[PaperVectorTarget],
        builder: _SummaryBuilder,
    ) -> None:
        items: list[tuple[str, EmbeddingInput]] = []
        for target in targets:
            text = paper_embedding_text(title=target.title, abstract=target.abstract)
            if not text:
                builder.skip()
                continue
            items.append((target.paper_id, TextInput(text)))
        self._embed_items(space=space, label="Paper", items=items, builder=builder)

    def _embed_chunk_targets(
        self,
        space: EmbeddingSpaceSpec,
        targets: Sequence[ChunkVectorTarget],
        builder: _SummaryBuilder,
    ) -> None:
        items: list[tuple[str, EmbeddingInput]] = []
        for target in targets:
            text = chunk_embedding_text(
                paper_title=target.paper_title,
                section_title=target.section_title,
                chunk_text=target.text,
            )
            if not text:
                builder.skip()
                continue
            items.append((target.chunk_id, TextInput(text)))
        self._embed_items(space=space, label="Chunk", items=items, builder=builder)

    def _embed_note_targets(
        self,
        space: EmbeddingSpaceSpec,
        targets: Sequence[NoteVectorTarget],
        builder: _SummaryBuilder,
    ) -> None:
        items: list[tuple[str, EmbeddingInput]] = []
        for target in targets:
            text = note_embedding_text(title=target.title, body=target.body)
            if not text:
                builder.skip()
                continue
            items.append((target.note_id, TextInput(text)))
        self._embed_items(space=space, label="Note", items=items, builder=builder)

    def _embed_figure_text_targets(
        self,
        space: EmbeddingSpaceSpec,
        targets: Sequence[FigureVectorTarget],
        builder: _SummaryBuilder,
    ) -> None:
        items: list[tuple[str, EmbeddingInput]] = []
        for target in targets:
            text = figure_text_embedding_text(caption=target.caption, ocr_text=target.ocr_text)
            if not text:
                builder.skip()
                continue
            items.append((target.figure_id, TextInput(text)))
        self._embed_items(space=space, label="Figure", items=items, builder=builder)

    def _embed_figure_image_targets(
        self,
        space: EmbeddingSpaceSpec,
        targets: Sequence[FigureVectorTarget],
        builder: _SummaryBuilder,
    ) -> None:
        if self._blob_store is None:
            if targets:
                raise EmbeddingConfigurationError(
                    f"Image space {space.name!r} requires a blob store to read figure crops"
                )
            return
        items: list[tuple[str, EmbeddingInput]] = []
        for target in targets:
            if target.image_blob is None:
                builder.skip()
                continue
            data = self._blob_store.read_bytes(target.image_blob)
            if not data:
                builder.skip()
                continue
            items.append((target.figure_id, ImageInput(data=data, mime_type=FIGURE_CROP_MIME_TYPE)))
        self._embed_items(space=space, label="Figure", items=items, builder=builder)

    def _filter_targets(
        self,
        targets: Sequence[_TargetT],
        space: EmbeddingSpaceSpec,
        *,
        only_missing_or_stale: bool,
    ) -> tuple[_TargetT, ...]:
        if not only_missing_or_stale:
            return tuple(targets)
        return tuple(target for target in targets if not is_vector_current(target, space))

    def embed_space(
        self,
        space_name: str,
        *,
        only_missing_or_stale: bool = False,
    ) -> EmbeddingSummary:
        """Embed one space's covered targets; optionally only missing/stale vectors."""

        space = self._registry.require(space_name)
        builder = _SummaryBuilder()
        if space.is_image_space:
            targets = self._filter_targets(
                self._store.figure_targets(space),
                space,
                only_missing_or_stale=only_missing_or_stale,
            )
            self._embed_figure_image_targets(space, targets, builder)
            return builder.build()
        if not space.is_text_space:
            # A space with neither text-only nor image capability cannot be embedded.
            return builder.build()
        paper_targets = self._filter_targets(
            self._store.paper_targets(space),
            space,
            only_missing_or_stale=only_missing_or_stale,
        )
        self._embed_paper_targets(space, paper_targets, builder)
        chunk_targets = self._filter_targets(
            self._store.chunk_targets(space),
            space,
            only_missing_or_stale=only_missing_or_stale,
        )
        self._embed_chunk_targets(space, chunk_targets, builder)
        note_targets = self._filter_targets(
            self._store.note_targets(space),
            space,
            only_missing_or_stale=only_missing_or_stale,
        )
        self._embed_note_targets(space, note_targets, builder)
        figure_targets = self._filter_targets(
            self._store.figure_targets(space),
            space,
            only_missing_or_stale=only_missing_or_stale,
        )
        self._embed_figure_text_targets(space, figure_targets, builder)
        return builder.build()

    def embed_paper(self, paper_id: str) -> EmbeddingSummary:
        """Embed a paper's title and abstract into all text spaces."""

        builder = _SummaryBuilder()
        for space in self._registry.text_spaces():
            targets = self._store.paper_targets(space, paper_id=paper_id)
            self._embed_paper_targets(space, targets, builder)
        return builder.build()

    def embed_web_page_chunks(self, page_id: str) -> EmbeddingSummary:
        """Embed one web page's chunks using its title as owner context."""

        builder = _SummaryBuilder()
        targets_method = getattr(self._store, "web_page_chunk_targets", None)
        if targets_method is None:
            return builder.build()
        for space in self._registry.text_spaces():
            targets = targets_method(space, page_id=page_id)
            self._embed_chunk_targets(space, targets, builder)
        return builder.build()

    def embed_chunks(self, paper_id: str | None = None) -> EmbeddingSummary:
        """Embed chunks (for one paper or all) with title and section context."""

        builder = _SummaryBuilder()
        for space in self._registry.text_spaces():
            targets = self._store.chunk_targets(space, paper_id=paper_id)
            self._embed_chunk_targets(space, targets, builder)
        return builder.build()

    def embed_figures(self, paper_id: str | None = None) -> EmbeddingSummary:
        """Embed figure captions/OCR text and figure image crops."""

        builder = _SummaryBuilder()
        for space in self._registry.text_spaces():
            targets = self._store.figure_targets(space, paper_id=paper_id)
            self._embed_figure_text_targets(space, targets, builder)
        for space in self._registry.image_spaces():
            targets = self._store.figure_targets(space, paper_id=paper_id)
            self._embed_figure_image_targets(space, targets, builder)
        return builder.build()

    def embed_notes(self, note_ids: Sequence[str] | None = None) -> EmbeddingSummary:
        """Embed notes' title and body into text spaces (backfill helper)."""

        builder = _SummaryBuilder()
        ids: tuple[str | None, ...] = tuple(note_ids) if note_ids is not None else (None,)
        for space in self._registry.text_spaces():
            targets: list[NoteVectorTarget] = []
            for note_id in ids:
                targets.extend(self._store.note_targets(space, note_id=note_id))
            self._embed_note_targets(space, targets, builder)
        return builder.build()

    def embed_paper_content(self, paper_id: str) -> EmbeddingSummary:
        """Embed a paper's metadata, chunks and figures (pipeline stage helper)."""

        summaries = (
            self.embed_paper(paper_id),
            self.embed_chunks(paper_id),
            self.embed_figures(paper_id),
        )
        return _combine_summaries(summaries)


def _combine_summaries(summaries: Sequence[EmbeddingSummary]) -> EmbeddingSummary:
    builder = _SummaryBuilder()
    for summary in summaries:
        for count in summary.counts:
            builder.add(count.label, count.space, count.embedded)
        builder.skip(summary.skipped)
    return builder.build()
