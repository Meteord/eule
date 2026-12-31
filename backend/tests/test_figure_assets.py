from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pymupdf
import pytest

from app.ingest.parsing import (
    ParsedDocument,
    ParsedFigure,
    PdfAssetError,
    PdfFigureAssetExtractor,
    parse_grobid_tei,
)
from app.storage import BlobStore, FilesystemBlobStore

FIXTURES = Path(__file__).resolve().parent / "fixtures"
BORN_DIGITAL_WITH_FIGURE = (FIXTURES / "pdf" / "born_digital_with_figure.pdf").read_bytes()
SCANNED_WITH_FIGURE = (FIXTURES / "pdf" / "scanned_with_figure.pdf").read_bytes()
DUPLICATE_FIGURES = (FIXTURES / "pdf" / "duplicate_figures.pdf").read_bytes()
TEI_FIXTURE = (FIXTURES / "grobid" / "fulltext_article.tei.xml").read_bytes()


class _CountingBlobStore:
    def __init__(self, inner: FilesystemBlobStore) -> None:
        self.inner = inner
        self.put_calls = 0

    def put_bytes(self, data: bytes) -> str:
        self.put_calls += 1
        return self.inner.put_bytes(data)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def test_grobid_coordinates_crop_fixture_figure_and_fill_blob(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    document = parse_grobid_tei(TEI_FIXTURE)
    extractor = PdfFigureAssetExtractor(blob_store=store, crop_dpi=150)

    enriched = extractor.extract(BORN_DIGITAL_WITH_FIGURE, document)

    assert len(enriched.figures) == 1
    figure = enriched.figures[0]
    assert figure.order == 0
    assert figure.label == "Figure 1"
    assert figure.caption == "A pipeline diagram showing the quality gate and parser boundary."
    assert figure.page == 2
    assert figure.bbox == (10.5, 20.5, 110.5, 70.5)
    assert figure.ocr_text == "Figure region text"
    assert figure.image_blob is not None
    assert len(figure.image_blob) == 64
    assert store.exists(figure.image_blob)
    blob = store.read_bytes(figure.image_blob)
    assert blob.startswith(b"\x89PNG\r\n\x1a\n")
    pixmap = pymupdf.Pixmap(blob)
    assert pixmap.width >= 200
    assert pixmap.height >= 100

    second = extractor.extract(BORN_DIGITAL_WITH_FIGURE, document)
    assert second.figures[0].image_blob == figure.image_blob


def test_scanned_no_text_pdf_detects_and_crops_embedded_figure_region(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    extractor = PdfFigureAssetExtractor(blob_store=store)
    document = ParsedDocument()

    enriched = extractor.extract(SCANNED_WITH_FIGURE, document)

    assert len(enriched.figures) == 1
    figure = enriched.figures[0]
    assert figure.order == 0
    assert figure.page == 1
    assert figure.bbox == (72.0, 300.0, 372.0, 500.0)
    assert figure.label is None
    assert figure.caption is None
    assert figure.ocr_text is None
    assert figure.image_blob is not None
    assert store.read_bytes(figure.image_blob).startswith(b"\x89PNG")

    again = extractor.extract(SCANNED_WITH_FIGURE, document)
    assert again.figures[0].image_blob == figure.image_blob


def test_identical_crops_are_stored_once_and_ordered_deterministically(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    counting = _CountingBlobStore(store)
    extractor = PdfFigureAssetExtractor(blob_store=cast(BlobStore, counting))
    document = ParsedDocument()

    first = extractor.extract(DUPLICATE_FIGURES, document)

    assert [figure.order for figure in first.figures] == [0, 1]
    assert [figure.bbox for figure in first.figures] == [
        (72.0, 96.0, 192.0, 156.0),
        (72.0, 288.0, 192.0, 348.0),
    ]
    assert first.figures[0].image_blob == first.figures[1].image_blob
    assert first.figures[0].image_blob is not None
    assert counting.put_calls == 1

    second = extractor.extract(DUPLICATE_FIGURES, document)
    assert [figure.image_blob for figure in second.figures] == [
        figure.image_blob for figure in first.figures
    ]
    assert counting.put_calls == 2


def test_unlocated_parser_figures_match_detected_regions_in_deterministic_order(
    tmp_path: Path,
) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    extractor = PdfFigureAssetExtractor(blob_store=store)
    document = ParsedDocument(
        figures=(
            ParsedFigure(order=0, label="Figure B", caption="Second caption"),
            ParsedFigure(order=1, label="Figure A", caption="First caption"),
        )
    )

    enriched = extractor.extract(DUPLICATE_FIGURES, document)

    assert [figure.order for figure in enriched.figures] == [0, 1]
    assert [figure.label for figure in enriched.figures] == ["Figure B", "Figure A"]
    assert [figure.caption for figure in enriched.figures] == [
        "Second caption",
        "First caption",
    ]
    assert [figure.bbox for figure in enriched.figures] == [
        (72.0, 96.0, 192.0, 156.0),
        (72.0, 288.0, 192.0, 348.0),
    ]
    assert all(figure.image_blob is not None for figure in enriched.figures)


def test_parser_figures_are_sorted_by_page_and_position(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    extractor = PdfFigureAssetExtractor(blob_store=store)
    document = ParsedDocument(
        figures=(
            ParsedFigure(
                order=0,
                label="Lower",
                page=1,
                bbox=(72.0, 288.0, 192.0, 348.0),
            ),
            ParsedFigure(
                order=1,
                label="Upper",
                page=1,
                bbox=(72.0, 96.0, 192.0, 156.0),
            ),
        )
    )

    enriched = extractor.extract(DUPLICATE_FIGURES, document)

    assert [figure.order for figure in enriched.figures] == [0, 1]
    assert [figure.label for figure in enriched.figures] == ["Upper", "Lower"]
    assert enriched.figures[0].image_blob == enriched.figures[1].image_blob


def test_duplicate_parser_figure_locations_store_one_blob(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    counting = _CountingBlobStore(store)
    extractor = PdfFigureAssetExtractor(blob_store=cast(BlobStore, counting))
    bbox = (72.0, 96.0, 192.0, 156.0)
    document = ParsedDocument(
        figures=(
            ParsedFigure(order=0, label="First", page=1, bbox=bbox),
            ParsedFigure(order=1, label="Second", page=1, bbox=bbox),
        )
    )

    enriched = extractor.extract(DUPLICATE_FIGURES, document)

    assert len(enriched.figures) == 2
    assert enriched.figures[0].image_blob == enriched.figures[1].image_blob
    assert counting.put_calls == 1


def test_invalid_pdf_and_invalid_dpi_are_rejected(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    with pytest.raises(ValueError, match="crop_dpi"):
        PdfFigureAssetExtractor(blob_store=store, crop_dpi=0)
    extractor = PdfFigureAssetExtractor(blob_store=store)
    with pytest.raises(PdfAssetError, match="empty"):
        extractor.extract(b"", ParsedDocument())
    with pytest.raises(PdfAssetError, match="open PDF"):
        extractor.extract(b"not a pdf", ParsedDocument())
