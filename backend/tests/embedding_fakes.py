"""Offline test doubles for embedding providers and vector persistence."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.search.provider import (
    EmbeddingInput,
    TextInput,
    input_modality,
)
from app.search.registry import EmbeddingSpaceSpec, EmbeddingTask, Modality
from app.search.store import (
    ChunkVectorTarget,
    FigureVectorTarget,
    NoteVectorTarget,
    PaperVectorTarget,
    decode_embedding_meta,
)


@dataclass(frozen=True, slots=True)
class ProviderCall:
    space: str
    task: EmbeddingTask
    inputs: tuple[EmbeddingInput, ...]
    modalities: tuple[Modality, ...]


def deterministic_vector(space: EmbeddingSpaceSpec, item: EmbeddingInput) -> tuple[float, ...]:
    """Deterministic finite vector derived from input content and space name."""

    digest = hashlib.sha256()
    digest.update(space.name.encode("utf-8"))
    if isinstance(item, TextInput):
        digest.update(b"text\x00")
        digest.update(item.text.encode("utf-8"))
    else:
        digest.update(b"image\x00")
        digest.update(item.mime_type.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(item.data)
    raw = digest.digest()
    values: list[float] = []
    for index in range(space.dims):
        byte = raw[index % len(raw)]
        values.append(round(((byte / 255.0) * 2.0) - 1.0, 6))
    return tuple(values)


class FakeEmbeddingProvider:
    """Configurable in-memory provider recording calls for assertions."""

    def __init__(
        self,
        *,
        name: str = "fake",
        modalities: Sequence[Modality] = ("text", "image"),
        max_batch_size: int = 8,
        errors: Sequence[BaseException] = (),
        response_dimensions: int | None = None,
    ) -> None:
        self._name = name
        self._modalities = frozenset(modalities)
        self._max_batch_size = max_batch_size
        self._errors = list(errors)
        self._response_dimensions = response_dimensions
        self.calls: list[ProviderCall] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def max_batch_size(self) -> int:
        return self._max_batch_size

    def supports(self, modality: Modality) -> bool:
        return modality in self._modalities

    def fail_with(self, error: BaseException) -> None:
        self._errors.append(error)

    def embed_batch(
        self,
        space: EmbeddingSpaceSpec,
        inputs: Sequence[EmbeddingInput],
        *,
        task: EmbeddingTask = "document",
    ) -> tuple[tuple[float, ...], ...]:
        if self._errors:
            raise self._errors.pop(0)
        self.calls.append(
            ProviderCall(
                space=space.name,
                task=task,
                inputs=tuple(inputs),
                modalities=tuple(input_modality(item) for item in inputs),
            )
        )
        dimensions = self._response_dimensions or space.dims
        vectors: list[tuple[float, ...]] = []
        for item in inputs:
            base = deterministic_vector(space, item)
            if dimensions <= len(base):
                vectors.append(tuple(base[:dimensions]))
            else:
                vectors.append(tuple(base) + (0.0,) * (dimensions - len(base)))
        return tuple(vectors)


@dataclass
class FakeNode:
    node_id: str
    fields: dict[str, Any] = field(default_factory=dict)


class FakeVectorStore:
    """In-memory vector store mirroring the Neo4j target queries."""

    def __init__(self) -> None:
        self.papers: dict[str, FakeNode] = {}
        self.chunks: dict[str, FakeNode] = {}
        self.notes: dict[str, FakeNode] = {}
        self.figures: dict[str, FakeNode] = {}
        self.vectors: dict[tuple[str, str, str], tuple[float, ...]] = {}
        self.metas: dict[tuple[str, str], dict[str, str]] = {}
        self.write_calls: list[tuple[str, str, tuple[str, ...]]] = []
        self.ignore_missing_nodes = False

    def _nodes_for(self, label: str) -> dict[str, FakeNode]:
        if label == "Paper":
            return self.papers
        if label == "Chunk":
            return self.chunks
        if label == "Note":
            return self.notes
        if label == "Figure":
            return self.figures
        raise AssertionError(f"Unknown label {label}")

    def add_paper(
        self,
        paper_id: str,
        *,
        title: str | None = "Paper title",
        abstract: str | None = "Paper abstract",
        vectors: Mapping[str, Sequence[float]] | None = None,
        meta: Mapping[str, str] | None = None,
    ) -> None:
        self.papers[paper_id] = FakeNode(paper_id, {"title": title, "abstract": abstract})
        self._seed_state("Paper", paper_id, vectors, meta)

    def add_chunk(
        self,
        chunk_id: str,
        *,
        text: str = "Chunk text",
        paper_title: str | None = "Paper title",
        section_title: str | None = "Methods",
        vectors: Mapping[str, Sequence[float]] | None = None,
        meta: Mapping[str, str] | None = None,
    ) -> None:
        self.chunks[chunk_id] = FakeNode(
            chunk_id,
            {
                "text": text,
                "paper_title": paper_title,
                "section_title": section_title,
            },
        )
        self._seed_state("Chunk", chunk_id, vectors, meta)

    def add_note(
        self,
        note_id: str,
        *,
        title: str = "Note title",
        body: str = "Note body",
        vectors: Mapping[str, Sequence[float]] | None = None,
        meta: Mapping[str, str] | None = None,
    ) -> None:
        self.notes[note_id] = FakeNode(note_id, {"title": title, "body": body})
        self._seed_state("Note", note_id, vectors, meta)

    def add_figure(
        self,
        figure_id: str,
        *,
        caption: str | None = "Figure caption",
        ocr_text: str | None = "Figure OCR",
        image_blob: str | None = "blob-key",
        vectors: Mapping[str, Sequence[float]] | None = None,
        meta: Mapping[str, str] | None = None,
    ) -> None:
        self.figures[figure_id] = FakeNode(
            figure_id,
            {"caption": caption, "ocr_text": ocr_text, "image_blob": image_blob},
        )
        self._seed_state("Figure", figure_id, vectors, meta)

    def _seed_state(
        self,
        label: str,
        node_id: str,
        vectors: Mapping[str, Sequence[float]] | None,
        meta: Mapping[str, str] | None,
    ) -> None:
        for space_name, vector in (vectors or {}).items():
            self.vectors[(label, space_name, node_id)] = tuple(float(v) for v in vector)
        if meta is not None:
            self.metas[(label, node_id)] = dict(meta)

    def set_vector(
        self,
        label: str,
        space_name: str,
        node_id: str,
        vector: Sequence[float],
    ) -> None:
        self.vectors[(label, space_name, node_id)] = tuple(float(v) for v in vector)

    def set_meta(self, label: str, node_id: str, meta: Mapping[str, str]) -> None:
        self.metas[(label, node_id)] = dict(meta)

    def vector_for(self, label: str, space_name: str, node_id: str) -> tuple[float, ...] | None:
        return self.vectors.get((label, space_name, node_id))

    def meta_for(self, label: str, node_id: str) -> dict[str, str]:
        return dict(self.metas.get((label, node_id), {}))

    def _state(
        self, label: str, node_id: str, space: EmbeddingSpaceSpec
    ) -> tuple[bool, dict[str, str]]:
        has_vector = (label, space.name, node_id) in self.vectors
        return has_vector, decode_embedding_meta(self.metas.get((label, node_id)))

    def paper_targets(
        self, space: EmbeddingSpaceSpec, *, paper_id: str | None = None
    ) -> tuple[PaperVectorTarget, ...]:
        targets: list[PaperVectorTarget] = []
        for node_id in sorted(self.papers):
            if paper_id is not None and node_id != paper_id:
                continue
            fields = self.papers[node_id].fields
            has_vector, meta = self._state("Paper", node_id, space)
            targets.append(
                PaperVectorTarget(
                    paper_id=node_id,
                    title=fields.get("title"),
                    abstract=fields.get("abstract"),
                    has_vector=has_vector,
                    embedding_meta=meta,
                )
            )
        return tuple(targets)

    def chunk_targets(
        self, space: EmbeddingSpaceSpec, *, paper_id: str | None = None
    ) -> tuple[ChunkVectorTarget, ...]:
        del paper_id  # Paper grouping is not modeled in the fake.
        targets: list[ChunkVectorTarget] = []
        for node_id in sorted(self.chunks):
            fields = self.chunks[node_id].fields
            has_vector, meta = self._state("Chunk", node_id, space)
            targets.append(
                ChunkVectorTarget(
                    chunk_id=node_id,
                    text=str(fields.get("text") or ""),
                    section_title=fields.get("section_title"),
                    paper_title=fields.get("paper_title"),
                    has_vector=has_vector,
                    embedding_meta=meta,
                )
            )
        return tuple(targets)

    def note_targets(
        self, space: EmbeddingSpaceSpec, *, note_id: str | None = None
    ) -> tuple[NoteVectorTarget, ...]:
        targets: list[NoteVectorTarget] = []
        for node_id in sorted(self.notes):
            if note_id is not None and node_id != note_id:
                continue
            fields = self.notes[node_id].fields
            has_vector, meta = self._state("Note", node_id, space)
            targets.append(
                NoteVectorTarget(
                    note_id=node_id,
                    title=str(fields.get("title") or ""),
                    body=str(fields.get("body") or ""),
                    has_vector=has_vector,
                    embedding_meta=meta,
                )
            )
        return tuple(targets)

    def figure_targets(
        self, space: EmbeddingSpaceSpec, *, paper_id: str | None = None
    ) -> tuple[FigureVectorTarget, ...]:
        del paper_id
        targets: list[FigureVectorTarget] = []
        for node_id in sorted(self.figures):
            fields = self.figures[node_id].fields
            has_vector, meta = self._state("Figure", node_id, space)
            targets.append(
                FigureVectorTarget(
                    figure_id=node_id,
                    caption=fields.get("caption"),
                    ocr_text=fields.get("ocr_text"),
                    image_blob=fields.get("image_blob"),
                    has_vector=has_vector,
                    embedding_meta=meta,
                )
            )
        return tuple(targets)

    def write_vectors(
        self,
        label: str,
        space: EmbeddingSpaceSpec,
        vectors: Mapping[str, Sequence[float]],
    ) -> int:
        if label not in space.covered_labels:
            raise ValueError(f"Space {space.name!r} does not cover label {label!r}")
        nodes = self._nodes_for(label)
        written = 0
        ids = tuple(vectors.keys())
        for node_id, vector in vectors.items():
            if node_id not in nodes:
                if self.ignore_missing_nodes:
                    continue
                continue
            values = tuple(float(value) for value in vector)
            if len(values) != space.dims:
                raise ValueError("wrong vector dimensions")
            self.vectors[(label, space.name, node_id)] = values
            meta = self.metas.setdefault((label, node_id), {})
            meta[space.name] = space.meta
            written += 1
        self.write_calls.append((label, space.name, ids))
        return written
