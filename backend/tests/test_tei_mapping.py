from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from app.ingest.parsing import (
    DocumentProvenance,
    ParsedAuthor,
    ParsedSection,
    TeiParseError,
    infer_section_kind,
    parse_grobid_tei,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TEI_FIXTURE = FIXTURES / "grobid" / "fulltext_article.tei.xml"
MINIMAL_TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <teiHeader><fileDesc><titleStmt><title>Minimal</title></titleStmt></fileDesc></teiHeader>
  <text><body>%s</body></text>
</TEI>
"""


def test_maps_representative_grobid_fixture_to_parser_neutral_document() -> None:
    document = parse_grobid_tei(TEI_FIXTURE.read_bytes())

    assert document.provenance == DocumentProvenance(parser="grobid", version="0.8.2")
    assert document.metadata.title == "Fixture Paper on Structured Parsing"
    assert document.metadata.abstract == (
        "This fixture describes a parser-neutral ingestion document.\n\n"
        "It exercises metadata, sections, figures and references."
    )
    assert document.metadata.authors == (
        ParsedAuthor(name="Ada Lovelace", orcid="https://orcid.org/0000-0002-1825-0097"),
        ParsedAuthor(name="Grace Brewster Hopper"),
    )
    assert document.metadata.venue == "Journal of Test Fixtures"
    assert document.metadata.year == 2024
    assert document.metadata.doi == "10.1000/eule.2024.001"
    assert document.metadata.arxiv_id == "2101.00001v2"

    assert [section.order for section in document.sections] == [0, 1, 2, 3, 4, 5]
    assert document.sections[0].kind == "abstract"
    assert document.sections[0].title == "Abstract"
    assert document.sections[0].text == document.metadata.abstract
    assert document.sections[1] == ParsedSection(
        kind="introduction",
        title="1 Introduction",
        order=1,
        text=(
            "Research papers arrive as PDF files with varied layouts and inconsistent text layers."
            "\n\n"
            "A parser-neutral document model keeps every downstream stage independent of the "
            "extraction tool."
        ),
    )
    assert [section.kind for section in document.sections[1:]] == [
        "introduction",
        "methods",
        "other",
        "results",
        "discussion",
    ]
    assert [section.title for section in document.sections[2:4]] == [
        "2 Methods",
        "2.1 Data Collection",
    ]

    assert len(document.figures) == 1
    figure = document.figures[0]
    assert figure.order == 0
    assert figure.label == "Figure 1"
    assert figure.caption == "A pipeline diagram showing the quality gate and parser boundary."
    assert figure.page == 2
    assert figure.bbox == (10.5, 20.5, 110.5, 70.5)

    # Header sourceDesc is the paper's own record, not a reference.
    assert len(document.references) == 2
    first = document.references[0]
    assert first.order == 0
    assert first.raw == (
        "Turing, A. (2020). A Structured Parsing Reference. Journal of References, 12(3), 40-55."
    )
    assert first.title == "A Structured Parsing Reference"
    assert first.authors == ("Alan Turing",)
    assert first.year == 2020
    assert first.venue == "Journal of References"
    assert first.volume == "12"
    assert first.issue == "3"
    assert first.pages == "40-55"
    assert first.doi == "10.1000/ref.001"
    assert first.arxiv_id is None
    assert first.url is None

    second = document.references[1]
    assert second.order == 1
    assert "A Book About Documents" in second.raw
    assert second.title == "A Book About Documents"
    assert second.authors == ("Katherine Johnson",)
    assert second.year == 1962
    assert second.venue is None
    assert second.url == "https://example.org/books/documents"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Abstract", "abstract"),
        ("1. Introduction", "introduction"),
        ("Background", "introduction"),
        ("2 Materials and Methods", "methods"),
        ("Experiments", "methods"),
        ("Evaluation", "results"),
        ("Results", "results"),
        ("4 Discussion and Conclusion", "discussion"),
        ("Bibliography", "references"),
        ("References", "references"),
        ("Related Work", "other"),
        ("2.1 Data Collection", "other"),
    ],
)
def test_section_kind_inference(title: str, expected: str) -> None:
    assert infer_section_kind(title) == expected


def test_minimal_valid_tei_with_empty_body_maps_to_empty_document() -> None:
    document = parse_grobid_tei(MINIMAL_TEI % "")

    assert document.metadata.title == "Minimal"
    assert document.metadata.abstract is None
    assert document.sections == ()
    assert document.figures == ()
    assert document.references == ()
    assert document.provenance.parser == "grobid"
    assert document.provenance.version is None


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"", "empty"),
        (b"   ", "empty"),
        (b"<TEI xmlns='http://www.tei-c.org/ns/1.0'><unclosed>", "Malformed TEI XML"),
        (b"<article/>", "not TEI"),
        (
            b"<TEI xmlns='urn:wrong'><teiHeader/><text><body/></text></TEI>",
            "Unsupported TEI namespace",
        ),
        (b"<TEI><text><body/></text></TEI>", "missing teiHeader"),
        (b"<TEI><teiHeader/><text/></TEI>", "missing text/body"),
    ],
)
def test_malformed_or_incomplete_tei_is_a_controlled_parse_failure(
    raw: bytes, message: str
) -> None:
    with pytest.raises(TeiParseError, match=message):
        parse_grobid_tei(raw)


def test_non_text_tei_input_is_rejected() -> None:
    with pytest.raises(TeiParseError, match="bytes or text"):
        parse_grobid_tei(cast(Any, 123))


def test_invalid_figure_coordinates_are_ignored_without_losing_caption() -> None:
    raw = MINIMAL_TEI % (
        "<div><head>Results</head><p>Body text.</p></div>"
        '<figure coords="not,a,valid,box,here"><head>Figure 1</head>'
        "<figDesc>Caption only.</figDesc></figure>"
        '<figure coords="0,1,2,3,4"><head>Figure 2</head></figure>'
    )

    document = parse_grobid_tei(raw)

    assert len(document.figures) == 2
    assert document.figures[0].label == "Figure 1"
    assert document.figures[0].caption == "Caption only."
    assert document.figures[0].page is None
    assert document.figures[0].bbox is None
    assert document.figures[1].page is None
    assert document.figures[1].bbox is None


def test_abstract_only_tei_uses_body_abstract_when_header_has_none() -> None:
    raw = MINIMAL_TEI % (
        "<div><head>Abstract</head><p>Single abstract paragraph.</p></div>"
        "<div><head>Introduction</head><p>Main text.</p></div>"
    )

    document = parse_grobid_tei(raw)

    assert document.metadata.abstract == "Single abstract paragraph."
    assert [section.kind for section in document.sections] == ["abstract", "introduction"]
    assert [section.order for section in document.sections] == [0, 1]
