"""Build the configured parser pipeline from application settings (ADR 0008)."""

from __future__ import annotations

import time
from collections.abc import Callable

from app.core.config import Settings
from app.ingest.parsing.assets import PdfFigureAssetExtractor
from app.ingest.parsing.grobid import (
    GrobidClient,
    GrobidParser,
    GrobidTransport,
    UrllibGrobidTransport,
)
from app.ingest.parsing.ocr import (
    MistralOcrClient,
    MistralOcrParser,
    MistralOcrTransport,
    OcrPageRenderer,
    UrllibMistralOcrTransport,
)
from app.ingest.parsing.parser import ParserConfigurationError
from app.ingest.parsing.pdf_text import PdfTextLayerExtractor
from app.ingest.parsing.pipeline import DocumentParsingPipeline
from app.ingest.parsing.quality import DocumentQualityGate
from app.storage.blobs import BlobStore


def build_document_quality_gate(
    *,
    settings: Settings,
    blob_store: BlobStore,
    transport: GrobidTransport | None = None,
    pdf_text_extractor: PdfTextLayerExtractor | None = None,
) -> DocumentQualityGate:
    """Construct the GROBID parser and quality gate from ``EULE_*`` settings."""

    client = GrobidClient(
        base_url=settings.grobid_url,
        transport=transport or UrllibGrobidTransport(),
        timeout=settings.grobid_timeout_seconds,
        max_response_bytes=settings.grobid_max_response_bytes,
    )
    return DocumentQualityGate(
        blob_store=blob_store,
        parser=GrobidParser(client),
        min_text_tokens=settings.ingest_min_text_tokens,
        min_pdf_text_tokens=settings.ingest_min_pdf_text_tokens,
        pdf_text_extractor=pdf_text_extractor,
    )


def build_mistral_ocr_parser(
    *,
    settings: Settings,
    transport: MistralOcrTransport | None = None,
    page_renderer: OcrPageRenderer | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> MistralOcrParser:
    """Construct the Mistral OCR fallback parser from ``EULE_*`` settings."""

    missing: list[str] = []
    if settings.mistral_api_key is None:
        missing.append("EULE_MISTRAL_API_KEY")
    if settings.mistral_ocr_model is None:
        missing.append("EULE_MISTRAL_OCR_MODEL")
    if missing:
        raise ParserConfigurationError(
            "Mistral OCR fallback requires configuration: " + ", ".join(missing)
        )
    assert settings.mistral_api_key is not None
    assert settings.mistral_ocr_model is not None
    client = MistralOcrClient(
        base_url=settings.mistral_api_url,
        api_key=settings.mistral_api_key.get_secret_value(),
        model=settings.mistral_ocr_model,
        transport=transport or UrllibMistralOcrTransport(),
        timeout=settings.mistral_ocr_timeout_seconds,
        max_response_bytes=settings.mistral_ocr_max_response_bytes,
        max_retries=settings.mistral_ocr_max_retries,
        retry_base_delay_seconds=settings.mistral_ocr_retry_base_delay_seconds,
        max_retry_delay_seconds=settings.mistral_ocr_max_retry_delay_seconds,
        sleep=sleep,
    )
    return MistralOcrParser(
        client,
        page_renderer=page_renderer,
        max_pages=settings.mistral_ocr_max_pages,
        render_dpi=settings.ocr_render_dpi,
    )


def build_document_parsing_pipeline(
    *,
    settings: Settings,
    blob_store: BlobStore,
    transport: GrobidTransport | None = None,
    ocr_transport: MistralOcrTransport | None = None,
    pdf_text_extractor: PdfTextLayerExtractor | None = None,
    ocr_page_renderer: OcrPageRenderer | None = None,
    ocr_sleep: Callable[[float], None] = time.sleep,
) -> DocumentParsingPipeline:
    """Construct the primary/fallback document pipeline with figure assets."""

    gate = build_document_quality_gate(
        settings=settings,
        blob_store=blob_store,
        transport=transport,
        pdf_text_extractor=pdf_text_extractor,
    )

    def fallback_factory() -> MistralOcrParser:
        return build_mistral_ocr_parser(
            settings=settings,
            transport=ocr_transport,
            page_renderer=ocr_page_renderer,
            sleep=ocr_sleep,
        )

    return DocumentParsingPipeline(
        blob_store=blob_store,
        quality_gate=gate,
        fallback_parser_factory=fallback_factory,
        asset_extractor=PdfFigureAssetExtractor(
            blob_store=blob_store,
            crop_dpi=settings.figure_crop_dpi,
        ),
    )
