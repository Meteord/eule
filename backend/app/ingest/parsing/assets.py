"""PyMuPDF figure-region extraction and content-addressed crop storage (ADR 0008, 0010).

This stage is parser-neutral: it consumes a :class:`ParsedDocument` from any
parser (GROBID coordinates, OCR markdown or no figure hints at all) and fills
``ParsedFigure.image_blob`` with a crop stored in the configured
:class:`BlobStore`. Detected regions are deterministic and crop bytes are
hashed by the blob store, so re-ingestion reuses matching figure blobs.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import replace

import pymupdf

from app.ingest.parsing.models import ParsedDocument, ParsedFigure
from app.ingest.parsing.sections import collapse_text
from app.storage.blobs import BlobStore

DEFAULT_FIGURE_CROP_DPI = 150
_MIN_REGION_SIZE_POINTS = 20.0
_MIN_REGION_AREA_POINTS = 400.0
_DRAWING_CLUSTER_TOLERANCE_POINTS = 6.0


class PdfAssetError(ValueError):
    """The PDF could not be opened for figure asset extraction."""


class _Region:
    __slots__ = ("page", "rect")

    def __init__(self, page: int, rect: pymupdf.Rect) -> None:
        self.page = page
        self.rect = pymupdf.Rect(rect)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.rect.x0, self.rect.y0, self.rect.x1, self.rect.y1)


def _clamp_rect(raw: object, page_rect: pymupdf.Rect) -> pymupdf.Rect | None:
    if isinstance(raw, pymupdf.Rect):
        x0, y0, x1, y1 = raw.x0, raw.y0, raw.x1, raw.y1
    elif isinstance(raw, (tuple, list)) and len(raw) == 4:
        try:
            x0, y0, x1, y1 = (float(value) for value in raw)
        except (TypeError, ValueError):
            return None
    else:
        return None
    if not all(math.isfinite(value) for value in (x0, y0, x1, y1)):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    left = max(x0, page_rect.x0)
    top = max(y0, page_rect.y0)
    right = min(x1, page_rect.x1)
    bottom = min(y1, page_rect.y1)
    if right <= left or bottom <= top:
        return None
    rect = pymupdf.Rect(left, top, right, bottom)
    if rect.width < 1.0 or rect.height < 1.0:
        return None
    return rect


def _intersection_area(first: pymupdf.Rect, second: pymupdf.Rect) -> float:
    left = max(first.x0, second.x0)
    top = max(first.y0, second.y0)
    right = min(first.x1, second.x1)
    bottom = min(first.y1, second.y1)
    if right <= left or bottom <= top:
        return 0.0
    return (right - left) * (bottom - top)


def _mostly_overlaps(first: pymupdf.Rect, second: pymupdf.Rect) -> bool:
    smaller = min(first.get_area(), second.get_area())
    if smaller <= 0:
        return False
    return _intersection_area(first, second) / smaller >= 0.6


def _union_rect(first: pymupdf.Rect, second: pymupdf.Rect) -> pymupdf.Rect:
    return pymupdf.Rect(
        min(first.x0, second.x0),
        min(first.y0, second.y0),
        max(first.x1, second.x1),
        max(first.y1, second.y1),
    )


def _expanded(rect: pymupdf.Rect, amount: float) -> pymupdf.Rect:
    return pymupdf.Rect(
        rect.x0 - amount,
        rect.y0 - amount,
        rect.x1 + amount,
        rect.y1 + amount,
    )


def _cluster_rects(rects: Sequence[pymupdf.Rect]) -> list[pymupdf.Rect]:
    clusters: list[pymupdf.Rect] = []
    ordered = sorted(rects, key=lambda rect: (rect.y0, rect.x0, rect.y1, rect.x1))
    changed = True
    for rect in ordered:
        merged = False
        for index, cluster in enumerate(clusters):
            if _expanded(cluster, _DRAWING_CLUSTER_TOLERANCE_POINTS).intersects(rect):
                clusters[index] = _union_rect(cluster, rect)
                merged = True
                changed = True
                break
        if not merged:
            clusters.append(pymupdf.Rect(rect))
    while changed:
        changed = False
        merged_clusters: list[pymupdf.Rect] = []
        for cluster in clusters:
            for index, existing in enumerate(merged_clusters):
                if _expanded(existing, _DRAWING_CLUSTER_TOLERANCE_POINTS).intersects(cluster):
                    merged_clusters[index] = _union_rect(existing, cluster)
                    changed = True
                    break
            else:
                merged_clusters.append(cluster)
        clusters = merged_clusters
    return clusters


def _is_candidate(rect: pymupdf.Rect, page_rect: pymupdf.Rect, *, from_image: bool) -> bool:
    if rect.width < _MIN_REGION_SIZE_POINTS or rect.height < _MIN_REGION_SIZE_POINTS:
        return False
    if rect.get_area() < _MIN_REGION_AREA_POINTS:
        return False
    return not (
        not from_image
        and rect.width >= page_rect.width * 0.98
        and rect.height >= page_rect.height * 0.98
    )


def _detect_page_regions(page: pymupdf.Page, page_number: int) -> list[_Region]:
    page_rect = page.rect
    regions: list[_Region] = []

    try:
        image_info = page.get_image_info(xrefs=True)
    except Exception:  # noqa: BLE001 - malformed image streams should not abort parsing
        image_info = []
    for info in image_info:
        if not isinstance(info, dict):
            continue
        rect = _clamp_rect(info.get("bbox"), page_rect)
        if rect is None or not _is_candidate(rect, page_rect, from_image=True):
            continue
        if any(_mostly_overlaps(rect, existing.rect) for existing in regions):
            continue
        regions.append(_Region(page_number, rect))

    try:
        drawings = page.get_drawings()
    except Exception:  # noqa: BLE001 - malformed vector streams should not abort parsing
        drawings = []
    drawing_rects: list[pymupdf.Rect] = []
    for drawing in drawings:
        if not isinstance(drawing, dict):
            continue
        rect = _clamp_rect(drawing.get("rect"), page_rect)
        if rect is not None:
            drawing_rects.append(rect)
    for cluster in _cluster_rects(drawing_rects):
        rect = _clamp_rect(cluster, page_rect)
        if rect is None or not _is_candidate(rect, page_rect, from_image=False):
            continue
        if any(_mostly_overlaps(rect, existing.rect) for existing in regions):
            continue
        regions.append(_Region(page_number, rect))

    regions.sort(
        key=lambda region: (region.rect.y0, region.rect.x0, region.rect.y1, region.rect.x1)
    )
    return regions


def _crop_region(page: pymupdf.Page, rect: pymupdf.Rect, dpi: int) -> bytes:
    scale = dpi / 72
    pixmap = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale),
        clip=rect,
        alpha=False,
    )
    return pixmap.tobytes("png")


def _extract_region_text(page: pymupdf.Page, rect: pymupdf.Rect) -> str | None:
    try:
        text = page.get_text("text", clip=rect)
    except Exception:  # noqa: BLE001 - text layer extraction is best-effort
        return None
    cleaned = collapse_text(text)
    return cleaned or None


class PdfFigureAssetExtractor:
    """Locate/crop figure regions and store content-addressed crops in a blob store."""

    def __init__(self, *, blob_store: BlobStore, crop_dpi: int = DEFAULT_FIGURE_CROP_DPI) -> None:
        if isinstance(crop_dpi, bool) or not isinstance(crop_dpi, int) or crop_dpi < 1:
            raise ValueError("crop_dpi must be a positive integer")
        self._blob_store = blob_store
        self._crop_dpi = crop_dpi

    def extract(self, pdf_bytes: bytes, document: ParsedDocument) -> ParsedDocument:
        data = bytes(pdf_bytes)
        if not data:
            raise PdfAssetError("PDF is empty")
        try:
            pdf = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:  # noqa: BLE001 - PyMuPDF raises RuntimeError/ValueError subtypes
            raise PdfAssetError(f"Could not open PDF for asset extraction: {exc}") from exc
        with pdf:
            detected: list[_Region] | None = None
            placed: list[tuple[int, int, ParsedFigure]] = []
            located_indexes: set[int] = set()
            for index, figure in enumerate(document.figures):
                page_number = figure.page
                if page_number is None or not 1 <= page_number <= pdf.page_count:
                    continue
                if figure.bbox is None:
                    continue
                page = pdf[page_number - 1]
                rect = _clamp_rect(figure.bbox, page.rect)
                if rect is None:
                    continue
                placed.append(
                    (
                        index,
                        page_number,
                        replace(
                            figure,
                            page=page_number,
                            bbox=(rect.x0, rect.y0, rect.x1, rect.y1),
                        ),
                    )
                )
                located_indexes.add(index)

            unlocated = [
                (index, figure)
                for index, figure in enumerate(document.figures)
                if index not in located_indexes
            ]
            if unlocated or not document.figures:
                detected = self._detect_regions(pdf)
                if unlocated:
                    used: set[tuple[int, tuple[float, float, float, float]]] = set()
                    placed_regions = [
                        (page_number, pymupdf.Rect(figure.bbox))
                        for _, page_number, figure in placed
                        if figure.bbox is not None
                    ]
                    available = [
                        region
                        for region in detected
                        if not any(
                            region.page == placed_page
                            and _mostly_overlaps(region.rect, placed_rect)
                            for placed_page, placed_rect in placed_regions
                        )
                    ]
                    for index, figure in unlocated:
                        match = next(
                            (
                                region
                                for region in available
                                if (region.page, region.bbox) not in used
                                and (figure.page is None or region.page == figure.page)
                            ),
                            None,
                        )
                        if match is None:
                            placed.append((index, figure.page or 1, figure))
                            continue
                        used.add((match.page, match.bbox))
                        placed.append(
                            (
                                index,
                                match.page,
                                replace(
                                    figure,
                                    page=match.page,
                                    bbox=match.bbox,
                                ),
                            )
                        )

            if not document.figures:
                detected = detected or []
                for order, region in enumerate(detected):
                    placed.append(
                        (
                            order,
                            region.page,
                            ParsedFigure(order=order, page=region.page, bbox=region.bbox),
                        )
                    )

            placed.sort(
                key=lambda item: (
                    item[1],
                    item[2].bbox[1] if item[2].bbox is not None else math.inf,
                    item[2].bbox[0] if item[2].bbox is not None else math.inf,
                    item[0],
                )
            )

            crop_cache: dict[bytes, str] = {}
            figures: list[ParsedFigure] = []
            for order, (_, page_number, figure) in enumerate(placed):
                image_blob = figure.image_blob
                ocr_text = figure.ocr_text
                bbox = figure.bbox
                page = pdf[page_number - 1] if 1 <= page_number <= pdf.page_count else None
                if page is not None and bbox is not None:
                    rect = _clamp_rect(bbox, page.rect)
                    if rect is not None:
                        crop = _crop_region(page, rect, self._crop_dpi)
                        image_blob = crop_cache.get(crop)
                        if image_blob is None:
                            image_blob = self._blob_store.put_bytes(crop)
                            crop_cache[crop] = image_blob
                        if ocr_text is None:
                            ocr_text = _extract_region_text(page, rect)
                figures.append(
                    replace(
                        figure,
                        order=order,
                        ocr_text=ocr_text,
                        image_blob=image_blob,
                    )
                )
            return replace(document, figures=tuple(figures))

    def _detect_regions(self, pdf: pymupdf.Document) -> list[_Region]:
        regions: list[_Region] = []
        for page_number in range(1, pdf.page_count + 1):
            regions.extend(_detect_page_regions(pdf[page_number - 1], page_number))
        return regions
