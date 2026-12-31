import math
from dataclasses import replace
from typing import Any, cast

import pytest

from app.graph.structure import (
    AuthorInput,
    ChunkInput,
    CitationInput,
    FigureInput,
    PaperStructure,
    SectionInput,
    StructureRepository,
    StructureTargetNotFoundError,
    StructureValidationError,
    _match_figures,
    _match_sections,
    _OldFigure,
    _OldSection,
    normalize_figure_label,
    normalize_paper_structure,
    normalize_section_key,
)
from tests.fakes import FakeNeo4jClient


def _valid_structure() -> PaperStructure:
    return PaperStructure(
        authors=(AuthorInput(name="Ada Lovelace"),),
        sections=(
            SectionInput(
                kind="methods",
                title="Methods",
                order=0,
                chunks=(
                    ChunkInput(
                        text="Methods text", order=0, token_count=5, char_start=0, char_end=12
                    ),
                ),
            ),
        ),
        figures=(FigureInput(order=0, label="Fig. 1", caption="A figure"),),
        citations=(CitationInput(paper_id="cited-paper"),),
    )


def test_normalize_sorts_cleans_and_deduplicates_structure() -> None:
    structure = PaperStructure(
        authors=(
            AuthorInput(
                name="  Ada Lovelace  ",
                orcid="https://orcid.org/0000-0002-1825-0097",
                openalex_id="https://openalex.org/W123",
            ),
            AuthorInput(name="Grace Hopper"),
        ),
        sections=(
            SectionInput(
                kind="results",
                title=" Results ",
                order=2,
                chunks=(
                    ChunkInput(text="Second", order=1, token_count=3, char_start=0, char_end=6),
                    ChunkInput(text="First", order=0, token_count=2, char_start=0, char_end=5),
                ),
            ),
            SectionInput(kind="introduction", title="Intro", order=1),
        ),
        figures=(
            FigureInput(
                order=2,
                label="  Fig. 2 ",
                caption="  Caption  ",
                ocr_text="",
                page=3,
                bbox=cast(Any, [1, 2.5, 3, 4]),
                image_blob=" hash-b ",
            ),
            FigureInput(order=1, label=""),
        ),
        citations=(
            CitationInput(paper_id=" cited-a ", context=" first "),
            CitationInput(paper_id="cited-b"),
            CitationInput(paper_id="cited-a", context="second"),
        ),
    )

    normalized = normalize_paper_structure(structure)

    assert normalized.authors == (
        AuthorInput(
            name="Ada Lovelace",
            orcid="0000-0002-1825-0097",
            openalex_id="W123",
        ),
        AuthorInput(name="Grace Hopper"),
    )
    assert [section.order for section in normalized.sections] == [1, 2]
    results = normalized.sections[1]
    assert results.title == "Results"
    assert [chunk.text for chunk in results.chunks] == ["First", "Second"]
    assert [chunk.order for chunk in results.chunks] == [0, 1]
    assert [(chunk.char_start, chunk.char_end) for chunk in results.chunks] == [(0, 5), (0, 6)]
    assert [figure.order for figure in normalized.figures] == [1, 2]
    assert normalized.figures[0].label is None
    assert normalized.figures[1] == FigureInput(
        order=2,
        label="Fig. 2",
        caption="Caption",
        ocr_text=None,
        page=3,
        bbox=(1.0, 2.5, 3.0, 4.0),
        image_blob="hash-b",
    )
    assert normalized.citations == (
        CitationInput(paper_id="cited-a", context="first"),
        CitationInput(paper_id="cited-b"),
    )


def test_normalize_keys_are_case_and_whitespace_insensitive() -> None:
    assert normalize_section_key(" METHODS ", "  Materials\t and Methods ") == (
        "methods",
        "materials and methods",
    )
    assert normalize_section_key("Methods", "Methods") == normalize_section_key(
        "methods", "  methods  "
    )
    assert normalize_figure_label("  Fig.   1 ") == "fig. 1"
    assert normalize_figure_label("   ") is None
    assert normalize_figure_label(None) is None


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda s: replace(s, authors=("bad",)), "authors\\[0\\] must be AuthorInput"),
        (lambda s: replace(s, sections=("bad",)), "sections\\[0\\] must be SectionInput"),
        (lambda s: replace(s, figures=("bad",)), "figures\\[0\\] must be FigureInput"),
        (lambda s: replace(s, citations=("bad",)), "citations\\[0\\] must be CitationInput"),
        (
            lambda s: replace(s, authors=(AuthorInput(name="   "),)),
            "authors.name must not be blank",
        ),
        (
            lambda s: replace(
                s,
                authors=(
                    AuthorInput(name="Ada", orcid="0000-0001"),
                    AuthorInput(name="Ada Again", orcid="https://orcid.org/0000-0001"),
                ),
            ),
            "Duplicate author",
        ),
        (
            lambda s: replace(
                s,
                sections=(SectionInput(kind=cast(Any, "bogus"), title="X", order=0),),
            ),
            "Unknown section kind",
        ),
        (
            lambda s: replace(
                s,
                sections=(SectionInput(kind="methods", title="  ", order=0),),
            ),
            "sections\\[0\\].title must not be blank",
        ),
        (
            lambda s: replace(
                s,
                sections=(
                    SectionInput(kind="methods", title="A", order=0),
                    SectionInput(kind="results", title="B", order=0),
                ),
            ),
            "Duplicate section order",
        ),
        (
            lambda s: replace(
                s,
                sections=(SectionInput(kind="methods", title="A", order=-1),),
            ),
            "sections\\[0\\].order must be a non-negative integer",
        ),
        (
            lambda s: replace(
                s,
                sections=(
                    SectionInput(
                        kind="methods",
                        title="A",
                        order=0,
                        chunks=(
                            ChunkInput(
                                text="   ", order=0, token_count=0, char_start=0, char_end=3
                            ),
                        ),
                    ),
                ),
            ),
            "text must not be blank",
        ),
        (
            lambda s: replace(
                s,
                sections=(
                    SectionInput(
                        kind="methods",
                        title="A",
                        order=0,
                        chunks=(
                            ChunkInput(
                                text="x",
                                order=0,
                                token_count=-1,
                                char_start=0,
                                char_end=1,
                            ),
                        ),
                    ),
                ),
            ),
            "token_count must be a non-negative integer",
        ),
        (
            lambda s: replace(
                s,
                sections=(
                    SectionInput(
                        kind="methods",
                        title="A",
                        order=0,
                        chunks=(
                            ChunkInput(text="a", order=0, token_count=1, char_start=0, char_end=1),
                            ChunkInput(text="b", order=0, token_count=1, char_start=0, char_end=1),
                        ),
                    ),
                ),
            ),
            "Duplicate chunk order",
        ),
        (
            lambda s: replace(
                s,
                sections=(
                    SectionInput(
                        kind="methods",
                        title="A",
                        order=0,
                        chunks=(
                            ChunkInput(
                                text="x",
                                order=0,
                                token_count=1,
                                char_start=-1,
                                char_end=1,
                            ),
                        ),
                    ),
                ),
            ),
            "char_start must be a non-negative integer",
        ),
        (
            lambda s: replace(
                s,
                sections=(
                    SectionInput(
                        kind="methods",
                        title="A",
                        order=0,
                        chunks=(
                            ChunkInput(
                                text="x",
                                order=0,
                                token_count=1,
                                char_start=1,
                                char_end=1,
                            ),
                        ),
                    ),
                ),
            ),
            "char_end must be greater than char_start",
        ),
        (
            lambda s: replace(
                s,
                sections=(
                    SectionInput(
                        kind="methods",
                        title="A",
                        order=0,
                        chunks=(
                            ChunkInput(
                                text="xy",
                                order=0,
                                token_count=1,
                                char_start=0,
                                char_end=1,
                            ),
                        ),
                    ),
                ),
            ),
            "character span must match text length",
        ),
        (
            lambda s: replace(
                s,
                figures=(FigureInput(order=0, page=0),),
            ),
            "figures.page must be a positive integer",
        ),
        (
            lambda s: replace(
                s,
                figures=(FigureInput(order=0, bbox=cast(Any, (1, 2, 3))),),
            ),
            "figures.bbox must be a sequence of four finite numbers",
        ),
        (
            lambda s: replace(
                s,
                figures=(FigureInput(order=0, bbox=(1, 2, 3, math.nan)),),
            ),
            "figures.bbox must be a sequence of four finite numbers",
        ),
        (
            lambda s: replace(
                s,
                figures=(FigureInput(order=0), FigureInput(order=0)),
            ),
            "Duplicate figure order",
        ),
        (
            lambda s: replace(
                s,
                citations=(CitationInput(paper_id="  "),),
            ),
            "citations\\[0\\].paper_id must not be blank",
        ),
        (
            lambda s: replace(s, authors=cast(Any, "not-a-sequence")),
            "authors must be a sequence",
        ),
    ],
)
def test_normalize_rejects_invalid_structure(
    mutate: Any,
    message: str,
) -> None:
    with pytest.raises(StructureValidationError, match=message):
        normalize_paper_structure(mutate(_valid_structure()))


def test_normalize_rejects_non_structure_value() -> None:
    with pytest.raises(StructureValidationError, match="PaperStructure"):
        normalize_paper_structure(cast(Any, object()))


def test_replace_rejects_self_citation_before_writing() -> None:
    repository = StructureRepository(FakeNeo4jClient())
    structure = PaperStructure(citations=(CitationInput(paper_id="same-paper"),))

    with pytest.raises(StructureValidationError, match="cannot cite itself"):
        repository.replace_paper_structure("same-paper", structure)


def test_missing_paper_raises_target_not_found() -> None:
    client = FakeNeo4jClient()
    repository = StructureRepository(client)

    with pytest.raises(StructureTargetNotFoundError) as exc_info:
        repository.replace_paper_structure("missing-paper", PaperStructure())

    assert exc_info.value.target == "paper"
    assert exc_info.value.target_id == "missing-paper"
    assert exc_info.value.details == {"target": "paper", "id": "missing-paper"}


def test_section_matching_uses_normalized_key_and_occurrence() -> None:
    old = (
        _OldSection(id="old-1", title="Methods", kind="methods", order=0),
        _OldSection(id="old-2", title="Other", kind="other", order=1),
        _OldSection(id="old-3", title="Other", kind="other", order=2),
        _OldSection(id="old-4", title="Removed", kind="discussion", order=3),
    )
    new = (
        SectionInput(kind="other", title="  OTHER ", order=10),
        SectionInput(kind="methods", title="methods", order=11),
        SectionInput(kind="other", title="Other", order=12),
        SectionInput(kind="other", title="Other", order=13),
    )

    matches, unmatched = _match_sections(old, new)

    assert [(section.title, old_id) for section, old_id in matches] == [
        ("  OTHER ", "old-2"),
        ("methods", "old-1"),
        ("Other", "old-3"),
        ("Other", None),
    ]
    assert [section.id for section in unmatched] == ["old-4"]


def test_figure_matching_prefers_blob_then_label_occurrence() -> None:
    old = (
        _OldFigure(
            id="blob-old",
            label="Old label",
            caption=None,
            ocr_text=None,
            image_blob="hash-a",
            order=0,
        ),
        _OldFigure(
            id="chart-1",
            label="Chart",
            caption=None,
            ocr_text=None,
            image_blob=None,
            order=1,
        ),
        _OldFigure(
            id="chart-2",
            label="chart",
            caption=None,
            ocr_text=None,
            image_blob="hash-b",
            order=2,
        ),
        _OldFigure(
            id="unlabeled",
            label=None,
            caption="No label",
            ocr_text=None,
            image_blob=None,
            order=3,
        ),
    )
    new = (
        FigureInput(order=0, label="Renamed", image_blob="hash-a"),
        FigureInput(order=1, label="  CHART "),
        FigureInput(order=2, label="Chart", image_blob="other-hash"),
        FigureInput(order=3),
    )

    matches, unmatched = _match_figures(old, new)

    assert [(figure.order, old_id) for figure, old_id in matches] == [
        (0, "blob-old"),
        (1, "chart-1"),
        (2, "chart-2"),
        (3, None),
    ]
    assert [figure.id for figure in unmatched] == ["unlabeled"]
