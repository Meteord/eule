from __future__ import annotations

import io
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any, cast

import pytest

from app.ingest.parsing import (
    GROBID_FULLTEXT_PATH,
    GrobidClient,
    GrobidHttpStatusError,
    GrobidParser,
    GrobidResponse,
    GrobidResponseTooLargeError,
    GrobidTimeoutError,
    GrobidTransportError,
    ParserInvalidOutputError,
    ParserTimeoutError,
    ParserTransportError,
    UrllibGrobidTransport,
    encode_grobid_multipart,
)
from tests.ingest_fakes import FakeGrobidTransport

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TEI_FIXTURE = (FIXTURES / "grobid" / "fulltext_article.tei.xml").read_bytes()
PDF_BYTES = (FIXTURES / "pdf" / "born_digital.pdf").read_bytes()


def _client(
    transport: FakeGrobidTransport,
    *,
    timeout: float = 12.5,
    max_response_bytes: int = 1024 * 1024,
) -> GrobidClient:
    return GrobidClient(
        base_url="http://grobid.test:8070/",
        transport=transport,
        timeout=timeout,
        max_response_bytes=max_response_bytes,
    )


def test_client_posts_pdf_to_fulltext_endpoint_with_timeout_and_bounds() -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    client = _client(transport, timeout=7.5, max_response_bytes=5000)

    body = client.process_fulltext_document(PDF_BYTES, filename="paper.pdf")

    assert body == TEI_FIXTURE
    assert client.endpoint_url == f"http://grobid.test:8070{GROBID_FULLTEXT_PATH}"
    assert transport.calls == [
        {
            "url": "http://grobid.test:8070/api/processFulltextDocument",
            "pdf": PDF_BYTES,
            "filename": "paper.pdf",
            "form_fields": {"teiCoordinates": "figure"},
            "timeout": 7.5,
            "max_response_bytes": 5000,
        }
    ]


def test_parser_maps_fixture_response_to_document() -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))

    document = GrobidParser(_client(transport)).parse(PDF_BYTES)

    assert document.metadata.title == "Fixture Paper on Structured Parsing"
    assert document.provenance.parser == "grobid"
    assert len(transport.calls) == 1


def test_parser_maps_timeout_to_controlled_failure() -> None:
    transport = FakeGrobidTransport(error=TimeoutError("socket timed out"))

    with pytest.raises(ParserTimeoutError, match="Timed out|timed out"):
        GrobidParser(_client(transport)).parse(PDF_BYTES)


def test_parser_maps_connection_failure_to_controlled_failure() -> None:
    transport = FakeGrobidTransport(error=ConnectionError("refused"))

    with pytest.raises(ParserTransportError, match="refused"):
        GrobidParser(_client(transport)).parse(PDF_BYTES)


@pytest.mark.parametrize("status_code", [400, 404, 429, 500, 503])
def test_http_error_status_is_a_controlled_transport_failure(status_code: int) -> None:
    transport = FakeGrobidTransport(
        response=GrobidResponse(status_code=status_code, body=b"<html>error</html>")
    )

    with pytest.raises(GrobidHttpStatusError, match=f"HTTP {status_code}"):
        _client(transport).process_fulltext_document(PDF_BYTES)
    with pytest.raises(ParserTransportError, match=f"HTTP {status_code}"):
        GrobidParser(_client(transport)).parse(PDF_BYTES)


@pytest.mark.parametrize("tei_bytes", [b"", b"not xml", b"<TEI><broken>"])
def test_malformed_tei_response_is_a_controlled_invalid_output_failure(tei_bytes: bytes) -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=tei_bytes))

    with pytest.raises(ParserInvalidOutputError):
        GrobidParser(_client(transport)).parse(PDF_BYTES)


def test_oversized_response_is_rejected() -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=b"x" * 20))
    client = _client(transport, max_response_bytes=10)

    with pytest.raises(GrobidResponseTooLargeError, match="10"):
        client.process_fulltext_document(PDF_BYTES)
    with pytest.raises(ParserInvalidOutputError, match="10"):
        GrobidParser(client).parse(PDF_BYTES)


def test_client_validates_configuration_and_input() -> None:
    transport = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=b"<TEI/>"))

    with pytest.raises(ValueError, match="Invalid GROBID URL"):
        GrobidClient(
            base_url="ftp://grobid.test",
            transport=transport,
            timeout=1.0,
            max_response_bytes=100,
        )
    with pytest.raises(ValueError, match="timeout"):
        GrobidClient(
            base_url="http://grobid.test", transport=transport, timeout=0, max_response_bytes=100
        )
    with pytest.raises(ValueError, match="max_response_bytes"):
        GrobidClient(
            base_url="http://grobid.test", transport=transport, timeout=1, max_response_bytes=0
        )
    client = _client(transport)
    with pytest.raises(ValueError, match="empty"):
        client.process_fulltext_document(b"")
    with pytest.raises(TypeError):
        client.process_fulltext_document(cast(Any, "not bytes"))


def test_multipart_encoding_includes_pdf_and_grobid_form_fields() -> None:
    body, content_type = encode_grobid_multipart(
        b"%PDF-test",
        filename="bad\r\nname.pdf",
        form_fields={"teiCoordinates": "figure"},
    )

    boundary = content_type.removeprefix("multipart/form-data; boundary=")
    assert content_type.startswith("multipart/form-data; boundary=")
    assert f"--{boundary}\r\n".encode() in body
    assert b'name="teiCoordinates"\r\n\r\nfigure\r\n' in body
    assert b'name="input"; filename="bad__name.pdf"' in body
    assert b"Content-Type: application/pdf\r\n\r\n%PDF-test\r\n" in body
    assert body.endswith(f"--{boundary}--\r\n".encode())


class _FakeOpener:
    def __init__(
        self,
        *,
        result: object | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[object, float]] = []

    def open(self, request: object, timeout: float) -> object:
        self.calls.append((request, timeout))
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


class _FakeUrllibResponse:
    def __init__(self, body: bytes = b"<TEI/>") -> None:
        self._body = body
        self._offset = 0
        self.headers = {"Content-Type": "application/xml"}
        self.status = 200
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        if self._offset >= len(self._body):
            return b""
        end = len(self._body) if size < 0 else self._offset + size
        chunk = self._body[self._offset : end]
        self._offset = end
        return chunk

    def close(self) -> None:
        self.closed = True


def _transport_with_opener(
    monkeypatch: pytest.MonkeyPatch,
    opener: _FakeOpener,
) -> UrllibGrobidTransport:
    monkeypatch.setattr("urllib.request.build_opener", lambda *handlers: opener)
    return UrllibGrobidTransport()


def test_urllib_transport_passes_explicit_timeout_and_bounds_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = _FakeUrllibResponse(b"<TEI/>")
    opener = _FakeOpener(result=response)
    transport = _transport_with_opener(monkeypatch, opener)

    result = transport.post_pdf(
        "http://grobid.test/api/processFulltextDocument",
        pdf=PDF_BYTES,
        filename="paper.pdf",
        form_fields={"teiCoordinates": "figure"},
        timeout=3.25,
        max_response_bytes=1000,
    )

    assert result.status_code == 200
    assert result.body == b"<TEI/>"
    assert result.headers["Content-Type"] == "application/xml"
    assert opener.calls[0][1] == 3.25
    assert response.closed is True


def test_urllib_transport_maps_timeout_connection_and_large_responses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(GrobidTimeoutError, match="Timed out"):
        _transport_with_opener(monkeypatch, _FakeOpener(error=TimeoutError())).post_pdf(
            "http://grobid.test/api/processFulltextDocument",
            pdf=PDF_BYTES,
            filename="paper.pdf",
            form_fields={},
            timeout=1.0,
            max_response_bytes=100,
        )

    url_error = urllib.error.URLError(TimeoutError("timed out"))
    with pytest.raises(GrobidTimeoutError, match="Timed out"):
        _transport_with_opener(monkeypatch, _FakeOpener(error=url_error)).post_pdf(
            "http://grobid.test/api/processFulltextDocument",
            pdf=PDF_BYTES,
            filename="paper.pdf",
            form_fields={},
            timeout=1.0,
            max_response_bytes=100,
        )

    transport_error = urllib.error.URLError("connection refused")
    with pytest.raises(GrobidTransportError, match="connection refused"):
        _transport_with_opener(monkeypatch, _FakeOpener(error=transport_error)).post_pdf(
            "http://grobid.test/api/processFulltextDocument",
            pdf=PDF_BYTES,
            filename="paper.pdf",
            form_fields={},
            timeout=1.0,
            max_response_bytes=100,
        )

    with pytest.raises(GrobidTransportError, match="refused"):
        _transport_with_opener(monkeypatch, _FakeOpener(error=OSError("refused"))).post_pdf(
            "http://grobid.test/api/processFulltextDocument",
            pdf=PDF_BYTES,
            filename="paper.pdf",
            form_fields={},
            timeout=1.0,
            max_response_bytes=100,
        )

    large = _FakeUrllibResponse(b"x" * 200)
    with pytest.raises(GrobidResponseTooLargeError, match="100"):
        _transport_with_opener(monkeypatch, _FakeOpener(result=large)).post_pdf(
            "http://grobid.test/api/processFulltextDocument",
            pdf=PDF_BYTES,
            filename="paper.pdf",
            form_fields={},
            timeout=1.0,
            max_response_bytes=100,
        )


def test_urllib_transport_returns_http_error_response_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = urllib.error.HTTPError(
        "http://grobid.test/api/processFulltextDocument",
        503,
        "Service Unavailable",
        Message(),
        io.BytesIO(b""),
    )
    transport = _transport_with_opener(monkeypatch, _FakeOpener(error=error))

    result = transport.post_pdf(
        "http://grobid.test/api/processFulltextDocument",
        pdf=PDF_BYTES,
        filename="paper.pdf",
        form_fields={},
        timeout=1.0,
        max_response_bytes=100,
    )

    assert result.status_code == 503
