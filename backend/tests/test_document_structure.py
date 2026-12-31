from __future__ import annotations

from typing import Any, cast

import pytest

from app.graph.structure import ChunkInput, CitationInput, PaperStructure
from app.ingest.parsing.models import (
    ParsedAuthor,
    ParsedDocument,
    ParsedFigure,
    ParsedMetadata,
    ParsedReference,
    ParsedSection,
)
from app.ingest.structure import (
    ChunkingConfig,
    build_paper_structure,
    chunk_section_text,
    map_parsed_document,
    normalize_section_text,
    reconstruct_section_text,
    write_parsed_document_structure,
)


def test_normalize_section_text_collapses_whitespace_and_keeps_paragraphs() -> None:
    assert normalize_section_text("  One   two \r\n\r\n three\tfour \r\n") == (
        "One two\n\nthree four"
    )


@pytest.mark.parametrize(
    ("target_tokens", "overlap_tokens", "message"),
    [
        (0, 0, "target_tokens"),
        (10, -1, "overlap_tokens"),
        (10, 10, "less than target_tokens"),
        (10, 11, "less than target_tokens"),
    ],
)
def test_chunking_config_rejects_invalid_values(
    target_tokens: int, overlap_tokens: int, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        ChunkingConfig(target_tokens=target_tokens, overlap_tokens=overlap_tokens)


def _assert_valid_chunks(chunks: tuple[ChunkInput, ...], normalized: str) -> None:
    assert [chunk.order for chunk in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        assert 0 <= chunk.char_start < chunk.char_end <= len(normalized)
        assert chunk.text == normalized[chunk.char_start : chunk.char_end]
        assert chunk.text == chunk.text.strip()
        assert chunk.token_count == len(chunk.text.split())
        assert chunk.token_count > 0


def test_chunking_respects_target_overlap_and_reconstructs_once() -> None:
    text = (
        "Alpha beta gamma. Delta epsilon zeta. Eta theta iota. Kappa lambda mu. "
        "Nu xi omicron. Pi rho sigma. Tau upsilon phi. Chi psi omega."
    )
    normalized = normalize_section_text(text)
    config = ChunkingConfig(target_tokens=10, overlap_tokens=2)

    chunks = chunk_section_text(text, config=config)

    assert len(chunks) > 2
    _assert_valid_chunks(chunks, normalized)
    assert all(chunk.token_count <= config.target_tokens for chunk in chunks)
    overlaps = [
        chunks[index - 1].char_end - chunks[index].char_start for index in range(1, len(chunks))
    ]
    assert all(overlap > 0 for overlap in overlaps)
    assert reconstruct_section_text(chunks) == normalized


def test_overlap_is_exact_suffix_and_prefix_text() -> None:
    text = "Alpha beta gamma. Delta epsilon zeta. Eta theta iota. Kappa lambda mu."
    normalized = normalize_section_text(text)
    config = ChunkingConfig(target_tokens=9, overlap_tokens=2)

    chunks = chunk_section_text(text, config=config)

    _assert_valid_chunks(chunks, normalized)
    assert len(chunks) >= 2
    for previous, current in zip(chunks, chunks[1:], strict=False):
        overlap = previous.char_end - current.char_start
        assert overlap > 0
        assert previous.text[-overlap:] == current.text[:overlap]
        assert current.char_start < previous.char_end
    assert reconstruct_section_text(chunks) == normalized


def test_zero_overlap_reconstructs_normalized_paragraph_gaps() -> None:
    text = "One two three four.\n\nFive six seven eight."
    normalized = normalize_section_text(text)
    config = ChunkingConfig(target_tokens=4, overlap_tokens=0)

    chunks = chunk_section_text(text, config=config)

    _assert_valid_chunks(chunks, normalized)
    assert len(chunks) == 2
    assert chunks[1].char_start - chunks[0].char_end == 2
    assert normalized[chunks[0].char_end : chunks[1].char_start] == "\n\n"
    assert reconstruct_section_text(chunks) == normalized


def test_tiny_trailing_fragment_is_merged_into_previous_chunk() -> None:
    text = (
        "one two three four five six seven eight. "
        "nine ten eleven twelve thirteen fourteen fifteen sixteen. seventeen."
    )
    normalized = normalize_section_text(text)
    config = ChunkingConfig(target_tokens=10, overlap_tokens=2)

    chunks = chunk_section_text(text, config=config)

    _assert_valid_chunks(chunks, normalized)
    assert len(chunks) == 2
    assert chunks[-1].text.endswith("seventeen.")
    assert reconstruct_section_text(chunks) == normalized


def test_chunking_splits_long_sentences_on_token_boundaries() -> None:
    text = " ".join(f"word{index}" for index in range(1, 12)) + "."
    normalized = normalize_section_text(text)
    config = ChunkingConfig(target_tokens=5, overlap_tokens=1)

    chunks = chunk_section_text(text, config=config)

    assert len(chunks) >= 3
    _assert_valid_chunks(chunks, normalized)
    assert all(chunk.token_count <= config.target_tokens for chunk in chunks)
    assert reconstruct_section_text(chunks) == normalized


def test_map_parsed_document_maps_authors_sections_figures_and_citations() -> None:
    introduction = "Alpha beta gamma. Delta epsilon zeta.\n\nEta theta iota."
    methods = "One two three. Four five six. Seven eight nine."
    document = ParsedDocument(
        metadata=ParsedMetadata(
            title="A paper title",
            abstract="Abstract text",
            authors=(
                ParsedAuthor(name="  Ada   Lovelace ", orcid="0000-0002-1825-0097"),
                ParsedAuthor(name="   "),
                ParsedAuthor(name="Grace Hopper"),
            ),
            venue="Venue",
            year=2024,
        ),
        sections=(
            ParsedSection(
                kind="introduction", title="  Introduction  ", order=0, text=introduction
            ),
            ParsedSection(kind="other", title=" Empty ", order=1, text="  \n\n  "),
            ParsedSection(kind=cast(Any, "unknown"), title="  Background  ", order=2, text=methods),
        ),
        figures=(
            ParsedFigure(
                order=0,
                label="Figure 1",
                caption="A caption",
                page=2,
                bbox=(1.0, 2.0, 3.0, 4.0),
                ocr_text="Region text",
                image_blob="blob-hash",
            ),
            ParsedFigure(order=1, label="Figure 2"),
        ),
        references=(ParsedReference(order=0, raw="Doe, J. (2020)."),),
    )
    config = ChunkingConfig(target_tokens=6, overlap_tokens=1)

    structure = map_parsed_document(
        document,
        chunking=config,
        citations=(CitationInput(paper_id="cited-paper", context="See cited"),),
    )

    assert [author.name for author in structure.authors] == ["Ada Lovelace", "Grace Hopper"]
    assert structure.authors[0].orcid == "0000-0002-1825-0097"
    assert [(section.kind, section.title, section.order) for section in structure.sections] == [
        ("introduction", "Introduction", 0),
        ("introduction", "Background", 2),
    ]
    for section, source_text in zip(structure.sections, (introduction, methods), strict=True):
        normalized = normalize_section_text(source_text)
        assert len(section.chunks) > 1
        _assert_valid_chunks(section.chunks, normalized)
        assert reconstruct_section_text(section.chunks) == normalized
        assert all("A paper title" not in chunk.text for chunk in section.chunks)
    assert all(chunk.char_start == 0 for chunk in structure.sections[0].chunks[:1])
    assert all(
        chunk.char_start >= structure.sections[0].chunks[0].char_start
        for chunk in structure.sections[1].chunks
    )
    assert structure.figures[0].label == "Figure 1"
    assert structure.figures[0].caption == "A caption"
    assert structure.figures[0].page == 2
    assert structure.figures[0].bbox == (1.0, 2.0, 3.0, 4.0)
    assert structure.figures[0].ocr_text == "Region text"
    assert structure.figures[0].image_blob == "blob-hash"
    assert structure.figures[1].label == "Figure 2"
    assert structure.citations == (CitationInput(paper_id="cited-paper", context="See cited"),)


def test_sections_do_not_cross_chunk_boundaries() -> None:
    document = ParsedDocument(
        sections=(
            ParsedSection(
                kind="introduction",
                title="Introduction",
                order=0,
                text="Shared words one. Shared words two. Shared words three.",
            ),
            ParsedSection(
                kind="methods",
                title="Methods",
                order=1,
                text="Shared words four. Shared words five. Shared words six.",
            ),
        )
    )

    structure = map_parsed_document(
        document,
        chunking=ChunkingConfig(target_tokens=5, overlap_tokens=1),
    )

    first_chunks = structure.sections[0].chunks
    second_chunks = structure.sections[1].chunks
    assert len(first_chunks) > 1
    assert len(second_chunks) > 1
    first_text = reconstruct_section_text(first_chunks)
    second_text = reconstruct_section_text(second_chunks)
    assert first_text == normalize_section_text(document.sections[0].text)
    assert second_text == normalize_section_text(document.sections[1].text)
    assert all(chunk.char_end <= len(first_text) for chunk in first_chunks)
    assert all(chunk.char_end <= len(second_text) for chunk in second_chunks)
    assert all("four" not in chunk.text for chunk in first_chunks)
    assert all("one" not in chunk.text for chunk in second_chunks)


def test_map_rejects_non_document_value() -> None:
    with pytest.raises(TypeError, match="ParsedDocument"):
        map_parsed_document(cast(Any, object()))


class _RecordingResolver:
    def __init__(
        self,
        events: list[tuple[str, Any]],
        citations: tuple[CitationInput, ...] = (),
        *,
        failure: Exception | None = None,
    ) -> None:
        self.events = events
        self.citations = citations
        self.failure = failure
        self.calls: list[tuple[str, ParsedDocument]] = []

    def resolve_citations(
        self,
        paper_id: str,
        document: ParsedDocument,
    ) -> tuple[CitationInput, ...]:
        self.events.append(("resolve", paper_id))
        self.calls.append((paper_id, document))
        if self.failure is not None:
            raise self.failure
        return self.citations


class _RecordingWriter:
    def __init__(self, events: list[tuple[str, Any]]) -> None:
        self.events = events
        self.calls: list[tuple[str, PaperStructure]] = []

    def replace_paper_structure(self, paper_id: str, structure: PaperStructure) -> None:
        self.events.append(("write", paper_id))
        self.calls.append((paper_id, structure))


def test_citation_hook_runs_before_single_structure_write() -> None:
    events: list[tuple[str, Any]] = []
    document = ParsedDocument(
        sections=(
            ParsedSection(kind="introduction", title="Introduction", order=0, text="Hello world."),
        ),
        references=(ParsedReference(order=0, raw="Doe, J. (2020)."),),
    )
    resolver = _RecordingResolver(
        events,
        citations=(CitationInput(paper_id="cited-paper", context="See "),),
    )
    writer = _RecordingWriter(events)

    structure = write_parsed_document_structure(
        writer,
        "paper-1",
        document,
        chunking=ChunkingConfig(target_tokens=20, overlap_tokens=2),
        citation_resolver=resolver,
    )

    assert [event[0] for event in events] == ["resolve", "write"]
    assert resolver.calls == [("paper-1", document)]
    assert len(writer.calls) == 1
    assert writer.calls[0][0] == "paper-1"
    assert writer.calls[0][1] is structure
    assert structure.citations == (CitationInput(paper_id="cited-paper", context="See"),)


def test_citation_hook_failure_prevents_structure_write() -> None:
    events: list[tuple[str, Any]] = []
    writer = _RecordingWriter(events)
    resolver = _RecordingResolver(events, failure=RuntimeError("resolution failed"))

    with pytest.raises(RuntimeError, match="resolution failed"):
        write_parsed_document_structure(
            writer,
            "paper-1",
            ParsedDocument(),
            citation_resolver=resolver,
        )

    assert [event[0] for event in events] == ["resolve"]
    assert writer.calls == []


def test_without_citation_hook_citations_are_empty() -> None:
    document = ParsedDocument(
        references=(ParsedReference(order=0, raw="Doe, J. (2020)."),),
    )

    structure = build_paper_structure("paper-1", document)

    assert structure.citations == ()
