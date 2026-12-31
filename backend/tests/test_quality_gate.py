from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Settings
from app.ingest.parsing import (
    DocumentProvenance,
    DocumentQualityGate,
    FallbackDecision,
    GrobidClient,
    GrobidParser,
    GrobidResponse,
    ParsedDocument,
    ParsedMetadata,
    ParsedSection,
    ParserName,
    PdfTextLayerError,
    PyMuPdfTextLayerExtractor,
    build_document_quality_gate,
    document_body_token_count,
)
from app.storage import BlobNotFoundError, FilesystemBlobStore
from tests.ingest_fakes import FakeGrobidTransport

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TEI_FIXTURE = (FIXTURES / "grobid" / "fulltext_article.tei.xml").read_bytes()
BORN_DIGITAL_PDF = (FIXTURES / "pdf" / "born_digital.pdf").read_bytes()
NO_TEXT_PDF = (FIXTURES / "pdf" / "no_text_layer.pdf").read_bytes()


def _gate(
    tmp_path: Path,
    *,
    transport: FakeGrobidTransport,
    min_text_tokens: int = 20,
    min_pdf_text_tokens: int = 5,
) -> tuple[DocumentQualityGate, FilesystemBlobStore]:
    store = FilesystemBlobStore(tmp_path / "blobs")
    client = GrobidClient(
        base_url="http://grobid.test:8070",
        transport=transport,
        timeout=5.0,
        max_response_bytes=1024 * 1024,
    )
    gate = DocumentQualityGate(
        blob_store=store,
        parser=GrobidParser(client),
        min_text_tokens=min_text_tokens,
        min_pdf_text_tokens=min_pdf_text_tokens,
    )
    return gate, store


def _fallback(outcome: object) -> FallbackDecision:
    assert isinstance(outcome, FallbackDecision)
    return outcome


def test_stored_pdf_yields_normalized_document(tmp_path: Path) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    gate, store = _gate(tmp_path, transport=transport)
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)

    outcome = gate.parse_stored_pdf(blob_key)

    assert isinstance(outcome, ParsedDocument)
    assert outcome.metadata.title == "Fixture Paper on Structured Parsing"
    assert outcome.provenance.parser == "grobid"
    assert len(transport.calls) == 1
    assert transport.calls[0]["pdf"] == BORN_DIGITAL_PDF


def test_pdf_without_usable_text_layer_falls_back_without_calling_grobid(
    tmp_path: Path,
) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    gate, store = _gate(tmp_path, transport=transport)
    blob_key = store.put_bytes(NO_TEXT_PDF)

    decision = _fallback(gate.parse_stored_pdf(blob_key))

    assert decision.reason == "no_pdf_text_layer"
    assert decision.parser == "grobid"
    assert "0 tokens" in decision.detail
    assert transport.calls == []


def test_unreadable_pdf_is_a_controlled_fallback(tmp_path: Path) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    gate, store = _gate(tmp_path, transport=transport)
    blob_key = store.put_bytes(b"not a pdf")

    decision = _fallback(gate.parse_stored_pdf(blob_key))

    assert decision.reason == "pdf_unreadable"
    assert transport.calls == []


def test_pdf_text_layer_threshold_is_configurable(tmp_path: Path) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    gate, store = _gate(tmp_path, transport=transport, min_pdf_text_tokens=100)
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)

    decision = _fallback(gate.parse_stored_pdf(blob_key))

    assert decision.reason == "no_pdf_text_layer"
    assert "minimum 100" in decision.detail
    assert transport.calls == []


@pytest.mark.parametrize(
    ("error", "expected_reason"),
    [
        (TimeoutError("socket timed out"), "timeout"),
        (ConnectionError("connection refused"), "transport_error"),
    ],
)
def test_grobid_transport_failures_become_typed_fallbacks(
    tmp_path: Path,
    error: BaseException,
    expected_reason: str,
) -> None:
    transport = FakeGrobidTransport(error=error)
    gate, store = _gate(tmp_path, transport=transport)
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)

    decision = _fallback(gate.parse_stored_pdf(blob_key))

    assert decision.reason == expected_reason
    assert decision.detail


def test_grobid_http_error_becomes_transport_fallback(tmp_path: Path) -> None:
    transport = FakeGrobidTransport(
        response=GrobidResponse(status_code=503, body=b"<html>unavailable</html>")
    )
    gate, store = _gate(tmp_path, transport=transport)
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)

    decision = _fallback(gate.parse_stored_pdf(blob_key))

    assert decision.reason == "transport_error"
    assert "HTTP 503" in decision.detail


def test_malformed_grobid_tei_becomes_invalid_output_fallback(tmp_path: Path) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=b"<TEI><bad"))
    gate, store = _gate(tmp_path, transport=transport)
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)

    decision = _fallback(gate.parse_stored_pdf(blob_key))

    assert decision.reason == "invalid_output"


def test_valid_tei_without_body_text_is_missing_body_text(tmp_path: Path) -> None:
    abstract_only = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <teiHeader>
    <fileDesc>
      <titleStmt><title>Abstract only</title></titleStmt>
      <profileDesc><abstract><p>abstract words repeated here many times</p></abstract></profileDesc>
    </fileDesc>
  </teiHeader>
  <text><body></body></text>
</TEI>
"""
    transport = FakeGrobidTransport(
        response=GrobidResponse(status_code=200, body=abstract_only.encode())
    )
    gate, store = _gate(tmp_path, transport=transport)
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)

    decision = _fallback(gate.parse_stored_pdf(blob_key))

    assert decision.reason == "missing_body_text"
    assert len(transport.calls) == 1


def test_short_body_text_uses_configured_threshold(tmp_path: Path) -> None:
    short_body = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <teiHeader><fileDesc><titleStmt><title>Short</title></titleStmt></fileDesc></teiHeader>
  <text><body><div><head>Introduction</head><p>Only three body words</p></div></body></text>
</TEI>
"""
    transport = FakeGrobidTransport(
        response=GrobidResponse(status_code=200, body=short_body.encode())
    )
    gate, store = _gate(tmp_path, transport=transport, min_text_tokens=20)
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)

    decision = _fallback(gate.parse_stored_pdf(blob_key))

    assert decision.reason == "short_body_text"
    assert "4 tokens" in decision.detail
    assert "minimum 20" in decision.detail


def test_same_document_passes_with_lower_body_threshold(tmp_path: Path) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    gate, store = _gate(tmp_path, transport=transport, min_text_tokens=10)
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)

    outcome = gate.parse_stored_pdf(blob_key)

    assert isinstance(outcome, ParsedDocument)


def test_body_token_count_excludes_abstract_and_references() -> None:
    document = ParsedDocument(
        sections=(
            ParsedSection(kind="abstract", title="Abstract", order=0, text="one two three"),
            ParsedSection(kind="methods", title="Methods", order=1, text="four five six"),
            ParsedSection(kind="references", title="References", order=2, text="seven eight"),
        )
    )

    assert document_body_token_count(document) == 3


def test_missing_blob_propagates_storage_error_instead_of_fallback(tmp_path: Path) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    gate, _ = _gate(tmp_path, transport=transport)

    with pytest.raises(BlobNotFoundError):
        gate.parse_stored_pdf("0" * 64)


@pytest.mark.parametrize("threshold", [0, -1])
def test_gate_rejects_invalid_thresholds(tmp_path: Path, threshold: int) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    store = FilesystemBlobStore(tmp_path / "blobs")
    client = GrobidClient(
        base_url="http://grobid.test:8070",
        transport=transport,
        timeout=5.0,
        max_response_bytes=1024,
    )
    with pytest.raises(ValueError, match="positive integer"):
        DocumentQualityGate(
            blob_store=store,
            parser=GrobidParser(client),
            min_text_tokens=threshold,
            min_pdf_text_tokens=5,
        )
    with pytest.raises(ValueError, match="positive integer"):
        DocumentQualityGate(
            blob_store=store,
            parser=GrobidParser(client),
            min_text_tokens=5,
            min_pdf_text_tokens=threshold,
        )


def test_pymupdf_text_layer_extractor_handles_fixtures() -> None:
    extractor = PyMuPdfTextLayerExtractor()

    born = extractor.extract(BORN_DIGITAL_PDF)
    assert born.page_count == 1
    assert "Born digital fixture paper" in born.text
    assert born.token_count >= 10

    blank = extractor.extract(NO_TEXT_PDF)
    assert blank.page_count == 1
    assert blank.text == ""
    assert blank.token_count == 0

    with pytest.raises(PdfTextLayerError):
        extractor.extract(b"not a pdf")
    with pytest.raises(PdfTextLayerError, match="empty"):
        extractor.extract(b"")


def test_gate_consumes_any_parser_through_parser_neutral_contract(tmp_path: Path) -> None:
    class FakeParser:
        name: ParserName = "mistral_ocr"

        def __init__(self) -> None:
            self.calls = 0

        def parse(self, pdf_bytes: bytes) -> ParsedDocument:
            assert pdf_bytes == BORN_DIGITAL_PDF
            self.calls += 1
            return ParsedDocument(
                metadata=ParsedMetadata(title="Fallback shaped document"),
                sections=(
                    ParsedSection(
                        kind="methods",
                        title="Methods",
                        order=0,
                        text="parser neutral body text with enough words",
                    ),
                ),
                provenance=DocumentProvenance(parser="mistral_ocr"),
            )

    parser = FakeParser()
    store = FilesystemBlobStore(tmp_path / "blobs")
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)
    gate = DocumentQualityGate(
        blob_store=store,
        parser=parser,
        min_text_tokens=5,
        min_pdf_text_tokens=5,
    )

    outcome = gate.parse_stored_pdf(blob_key)

    assert isinstance(outcome, ParsedDocument)
    assert outcome.metadata.title == "Fallback shaped document"
    assert outcome.provenance == DocumentProvenance(parser="mistral_ocr")
    assert parser.calls == 1


def test_factory_uses_configured_grobid_and_quality_settings(tmp_path: Path) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    store = FilesystemBlobStore(tmp_path / "blobs")
    blob_key = store.put_bytes(BORN_DIGITAL_PDF)
    settings = Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        grobid_url="http://grobid.example:8070/",
        grobid_timeout_seconds=2.5,
        grobid_max_response_bytes=123456,
        ingest_min_text_tokens=7,
        ingest_min_pdf_text_tokens=3,
    )

    gate = build_document_quality_gate(
        settings=settings,
        blob_store=store,
        transport=transport,
    )
    outcome = gate.parse_stored_pdf(blob_key)

    assert isinstance(outcome, ParsedDocument)
    assert transport.calls[0]["url"] == "http://grobid.example:8070/api/processFulltextDocument"
    assert transport.calls[0]["timeout"] == 2.5
    assert transport.calls[0]["max_response_bytes"] == 123456
