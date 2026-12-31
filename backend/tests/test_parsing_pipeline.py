from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest

from app.core.config import Settings
from app.ingest.parsing import (
    DocumentParsingPipeline,
    DocumentProvenance,
    GrobidResponse,
    MistralOcrResponse,
    ParsedDocument,
    ParserConfigurationError,
    build_document_parsing_pipeline,
    build_mistral_ocr_parser,
)
from app.storage import FilesystemBlobStore
from tests.ingest_fakes import FakeGrobidTransport, FakeMistralOcrTransport

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TEI_FIXTURE = (FIXTURES / "grobid" / "fulltext_article.tei.xml").read_bytes()
BORN_DIGITAL_PDF = (FIXTURES / "pdf" / "born_digital.pdf").read_bytes()
BORN_DIGITAL_WITH_FIGURE = (FIXTURES / "pdf" / "born_digital_with_figure.pdf").read_bytes()
SCANNED_WITH_FIGURE = (FIXTURES / "pdf" / "scanned_with_figure.pdf").read_bytes()


def _ocr_payload(markdown: str) -> bytes:
    return json.dumps({"pages": [{"index": 0, "markdown": markdown}]}).encode("utf-8")


def _settings(
    *,
    mistral_api_key: str | None = "mistral-secret",  # pragma: allowlist secret
    mistral_ocr_model: str | None = "mistral-ocr-test",
    mistral_api_url: str = "https://api.mistral.ai",
    mistral_ocr_timeout_seconds: float = 60.0,
    mistral_ocr_max_response_bytes: int = 20 * 1024 * 1024,
    mistral_ocr_max_retries: int = 3,
    mistral_ocr_max_pages: int = 100,
    ocr_render_dpi: int = 150,
    ingest_min_text_tokens: int = 10,
    ingest_min_pdf_text_tokens: int = 5,
) -> Settings:
    return Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        ingest_min_text_tokens=ingest_min_text_tokens,
        ingest_min_pdf_text_tokens=ingest_min_pdf_text_tokens,
        mistral_api_key=mistral_api_key,
        mistral_ocr_model=mistral_ocr_model,
        mistral_api_url=mistral_api_url,
        mistral_ocr_timeout_seconds=mistral_ocr_timeout_seconds,
        mistral_ocr_max_response_bytes=mistral_ocr_max_response_bytes,
        mistral_ocr_max_retries=mistral_ocr_max_retries,
        mistral_ocr_max_pages=mistral_ocr_max_pages,
        ocr_render_dpi=ocr_render_dpi,
    )


def _pipeline(
    tmp_path: Path,
    *,
    settings: Settings,
    grobid_transport: FakeGrobidTransport,
    ocr_transport: FakeMistralOcrTransport | None = None,
) -> tuple[DocumentParsingPipeline, FilesystemBlobStore]:
    store = FilesystemBlobStore(tmp_path / "blobs")
    pipeline = build_document_parsing_pipeline(
        settings=settings,
        blob_store=store,
        transport=grobid_transport,
        ocr_transport=ocr_transport
        or FakeMistralOcrTransport(response=MistralOcrResponse(status_code=200, body=b"{}")),
        ocr_sleep=lambda _: None,
    )
    return pipeline, store


def test_born_digital_grobid_path_extracts_figures_without_calling_ocr(
    tmp_path: Path,
) -> None:
    grobid_transport = FakeGrobidTransport(
        response=GrobidResponse(status_code=200, body=TEI_FIXTURE)
    )
    ocr_transport = FakeMistralOcrTransport(
        response=MistralOcrResponse(
            status_code=200,
            body=_ocr_payload("# Fallback\n\nShould never be requested."),
        )
    )
    pipeline, store = _pipeline(
        tmp_path,
        settings=_settings(),
        grobid_transport=grobid_transport,
        ocr_transport=ocr_transport,
    )
    blob_key = store.put_bytes(BORN_DIGITAL_WITH_FIGURE)

    document = pipeline.parse_stored_pdf(blob_key)

    assert isinstance(document, ParsedDocument)
    assert document.provenance == DocumentProvenance(parser="grobid", version="0.8.2")
    assert document.metadata.title == "Fixture Paper on Structured Parsing"
    assert len(document.references) == 2
    assert len(document.figures) == 1
    figure = document.figures[0]
    assert figure.image_blob is not None
    assert store.exists(figure.image_blob)
    assert store.read_bytes(figure.image_blob).startswith(b"\x89PNG")
    assert figure.ocr_text == "Figure region text"
    assert len(grobid_transport.calls) == 1
    assert ocr_transport.calls == []


def test_scanned_fallback_produces_sections_and_figure_without_references(
    tmp_path: Path,
) -> None:
    grobid_transport = FakeGrobidTransport(
        response=GrobidResponse(status_code=200, body=TEI_FIXTURE)
    )
    markdown = (
        "# Abstract\n\n"
        "Scanned abstract restored through OCR fallback with enough words.\n\n"
        "## 1 Introduction\n\n"
        "Scanned introduction paragraph restored from the rendered page image.\n"
    )
    ocr_transport = FakeMistralOcrTransport(
        response=MistralOcrResponse(status_code=200, body=_ocr_payload(markdown))
    )
    pipeline, store = _pipeline(
        tmp_path,
        settings=_settings(),
        grobid_transport=grobid_transport,
        ocr_transport=ocr_transport,
    )
    blob_key = store.put_bytes(SCANNED_WITH_FIGURE)

    document = pipeline.parse_stored_pdf(blob_key)

    assert isinstance(document, ParsedDocument)
    assert document.provenance == DocumentProvenance(
        parser="mistral_ocr",
        version="mistral-ocr-test",
    )
    assert document.metadata.abstract == (
        "Scanned abstract restored through OCR fallback with enough words."
    )
    assert [section.title for section in document.sections] == ["Abstract", "1 Introduction"]
    assert [section.kind for section in document.sections] == ["abstract", "introduction"]
    assert document.references == ()
    assert len(document.figures) == 1
    figure = document.figures[0]
    assert figure.order == 0
    assert figure.page == 1
    assert figure.image_blob is not None
    assert store.exists(figure.image_blob)
    assert store.read_bytes(figure.image_blob).startswith(b"\x89PNG")
    assert grobid_transport.calls == []
    assert len(ocr_transport.calls) == 1


def test_grobid_failure_triggers_ocr_fallback(tmp_path: Path) -> None:
    grobid_transport = FakeGrobidTransport(error=TimeoutError("grobid timed out"))
    ocr_transport = FakeMistralOcrTransport(
        response=MistralOcrResponse(
            status_code=200,
            body=_ocr_payload("# 1 Introduction\n\nFallback body text."),
        )
    )
    pipeline, store = _pipeline(
        tmp_path,
        settings=_settings(),
        grobid_transport=grobid_transport,
        ocr_transport=ocr_transport,
    )
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)

    document = pipeline.parse_stored_pdf(blob_key)

    assert document.provenance.parser == "mistral_ocr"
    assert [section.title for section in document.sections] == ["1 Introduction"]
    assert len(grobid_transport.calls) == 1
    assert len(ocr_transport.calls) == 1


def test_missing_ocr_configuration_only_fails_when_fallback_is_required(
    tmp_path: Path,
) -> None:
    settings = _settings(mistral_api_key=None, mistral_ocr_model=None)
    grobid_transport = FakeGrobidTransport(
        response=GrobidResponse(status_code=200, body=TEI_FIXTURE)
    )
    pipeline, store = _pipeline(
        tmp_path,
        settings=settings,
        grobid_transport=grobid_transport,
    )
    born_key = store.put_bytes(BORN_DIGITAL_WITH_FIGURE)
    scanned_key = store.put_bytes(SCANNED_WITH_FIGURE)

    primary = pipeline.parse_stored_pdf(born_key)
    assert primary.provenance.parser == "grobid"

    with pytest.raises(ParserConfigurationError) as exc_info:
        pipeline.parse_stored_pdf(scanned_key)
    message = str(exc_info.value)
    assert "EULE_MISTRAL_API_KEY" in message
    assert "EULE_MISTRAL_OCR_MODEL" in message


def test_partial_missing_ocr_configuration_names_only_missing_variable(
    tmp_path: Path,
) -> None:
    settings = _settings(mistral_ocr_model=None)
    pipeline, store = _pipeline(
        tmp_path,
        settings=settings,
        grobid_transport=FakeGrobidTransport(
            response=GrobidResponse(status_code=200, body=TEI_FIXTURE)
        ),
    )

    with pytest.raises(ParserConfigurationError) as exc_info:
        pipeline.parse_stored_pdf(store.put_bytes(SCANNED_WITH_FIGURE))
    message = str(exc_info.value)
    assert "EULE_MISTRAL_OCR_MODEL" in message
    assert "EULE_MISTRAL_API_KEY" not in message


def test_factory_passes_mistral_ocr_settings_and_uses_fake_transport(
    tmp_path: Path,
) -> None:
    settings = _settings(
        mistral_api_url="https://mistral.example/",
        mistral_ocr_timeout_seconds=7.5,
        mistral_ocr_max_response_bytes=5000,
        mistral_ocr_max_retries=0,
        mistral_ocr_max_pages=3,
        ocr_render_dpi=96,
    )
    transport = FakeMistralOcrTransport(
        response=MistralOcrResponse(
            status_code=200,
            body=_ocr_payload("# Abstract\n\nParser body text."),
        )
    )
    parser = build_mistral_ocr_parser(
        settings=settings,
        transport=transport,
        sleep=lambda _: None,
    )

    document = parser.parse(SCANNED_WITH_FIGURE)

    assert document.provenance.parser == "mistral_ocr"
    assert document.provenance.version == "mistral-ocr-test"
    assert len(transport.calls) == 1
    assert transport.calls[0]["url"] == "https://mistral.example/v1/ocr"
    assert transport.calls[0]["timeout"] == 7.5
    assert transport.calls[0]["max_response_bytes"] == 5000
    headers = cast(dict[str, str], transport.calls[0]["headers"])
    assert headers["Authorization"] == "Bearer mistral-secret"
