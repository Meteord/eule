from __future__ import annotations

import base64
import io
import json
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any, cast

import pytest

from app.ingest.parsing import (
    MISTRAL_OCR_PATH,
    DocumentProvenance,
    MistralOcrClient,
    MistralOcrHttpStatusError,
    MistralOcrInvalidResponseError,
    MistralOcrParser,
    MistralOcrResponse,
    MistralOcrResponseTooLargeError,
    MistralOcrTimeoutError,
    MistralOcrTransportError,
    OcrPageMarkdown,
    OcrPageRenderError,
    ParserInvalidOutputError,
    ParserTimeoutError,
    ParserTransportError,
    PyMuPdfOcrPageRenderer,
    RenderedPage,
    UrllibMistralOcrTransport,
    parse_mistral_ocr_page_response,
)
from tests.ingest_fakes import FakeMistralOcrTransport, FakeOcrPageRenderer

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SCANNED_PDF = (FIXTURES / "pdf" / "scanned_with_figure.pdf").read_bytes()
TWO_PAGE_PDF = (FIXTURES / "pdf" / "born_digital_with_figure.pdf").read_bytes()


def _ocr_payload(markdown: str) -> bytes:
    return json.dumps({"pages": [{"index": 0, "markdown": markdown}]}).encode("utf-8")


def _http_response(
    body: bytes | None = None,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> MistralOcrResponse:
    return MistralOcrResponse(
        status_code=status_code,
        body=_ocr_payload("# Methods\n\nMethods body text.") if body is None else body,
        headers=headers or {},
    )


def _client(
    transport: FakeMistralOcrTransport,
    *,
    timeout: float = 12.5,
    max_response_bytes: int = 1024 * 1024,
    max_retries: int = 0,
    retry_base_delay_seconds: float = 0.5,
    max_retry_delay_seconds: float = 10.0,
    sleep: list[float] | None = None,
) -> MistralOcrClient:
    def record(delay: float) -> None:
        if sleep is not None:
            sleep.append(delay)

    return MistralOcrClient(
        base_url="https://mistral.test/",
        api_key="test-api-key",  # pragma: allowlist secret
        model="mistral-ocr-test",
        transport=transport,
        timeout=timeout,
        max_response_bytes=max_response_bytes,
        max_retries=max_retries,
        retry_base_delay_seconds=retry_base_delay_seconds,
        max_retry_delay_seconds=max_retry_delay_seconds,
        sleep=record,
    )


def _parser(
    transport: FakeMistralOcrTransport,
    renderer: FakeOcrPageRenderer,
    *,
    max_retries: int = 0,
    timeout: float = 12.5,
    max_response_bytes: int = 1024 * 1024,
    max_pages: int = 100,
) -> MistralOcrParser:
    client = _client(
        transport,
        timeout=timeout,
        max_response_bytes=max_response_bytes,
        max_retries=max_retries,
    )
    return MistralOcrParser(
        client,
        page_renderer=renderer,
        max_pages=max_pages,
        render_dpi=144,
        paragraph_window_tokens=100,
    )


def test_client_posts_rendered_image_with_auth_model_timeout_and_bounds() -> None:
    payload = _ocr_payload("# Methods\n\nText.")
    transport = FakeMistralOcrTransport(response=_http_response(payload))
    client = _client(transport, timeout=7.5, max_response_bytes=5000)
    image = b"\x89PNG-page-image"

    body = client.ocr_image(image)

    assert body == payload
    assert client.endpoint_url == f"https://mistral.test{MISTRAL_OCR_PATH}"
    assert len(transport.calls) == 1
    call = transport.calls[0]
    assert call["url"] == "https://mistral.test/v1/ocr"
    assert call["timeout"] == 7.5
    assert call["max_response_bytes"] == 5000
    headers = cast(dict[str, str], call["headers"])
    assert headers["Authorization"] == "Bearer test-api-key"
    assert headers["Content-Type"] == "application/json"
    request = json.loads(cast(bytes, call["body"]))
    assert request == {
        "model": "mistral-ocr-test",
        "document": {
            "type": "image_url",
            "image_url": "data:image/png;base64," + base64.b64encode(image).decode("ascii"),
        },
        "include_image_base64": False,
    }


def test_parser_maps_pages_to_sections_provenance_and_no_references() -> None:
    transport = FakeMistralOcrTransport(
        script=[
            _http_response(
                _ocr_payload(
                    "# Abstract\n\nAbstract words here.\n\n## 1 Introduction\n\nIntroduction words."
                )
            ),
            _http_response(_ocr_payload("# 2 Methods\n\nMethods body words.")),
        ]
    )
    renderer = FakeOcrPageRenderer(
        pages=[
            RenderedPage(page=1, image_bytes=b"page-one"),
            RenderedPage(page=2, image_bytes=b"page-two"),
        ]
    )
    parser = _parser(transport, renderer, max_pages=10)

    document = parser.parse(b"%PDF-fixture")

    assert document.provenance == DocumentProvenance(
        parser="mistral_ocr",
        version="mistral-ocr-test",
    )
    assert document.metadata.abstract == "Abstract words here."
    assert [section.title for section in document.sections] == [
        "Abstract",
        "1 Introduction",
        "2 Methods",
    ]
    assert [section.kind for section in document.sections] == [
        "abstract",
        "introduction",
        "methods",
    ]
    assert [section.order for section in document.sections] == [0, 1, 2]
    assert document.references == ()
    assert document.figures == ()
    assert renderer.calls == [{"pdf_bytes": b"%PDF-fixture", "max_pages": 10, "dpi": 144}]
    assert len(transport.calls) == 2
    first_request = json.loads(cast(bytes, transport.calls[0]["body"]))
    second_request = json.loads(cast(bytes, transport.calls[1]["body"]))
    assert base64.b64encode(b"page-one").decode() in first_request["document"]["image_url"]
    assert base64.b64encode(b"page-two").decode() in second_request["document"]["image_url"]


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"not json",
        b"[]",
        b"{}",
        b'{"pages": []}',
        b'{"pages": [{"index": 0, "markdown": "a"}, {"index": 1, "markdown": "b"}]}',
        b'{"pages": [{"index": 1, "markdown": "a"}]}',
        b'{"pages": [{"index": 0, "markdown": 5}]}',
        b'{"pages": ["not an object"]}',
    ],
)
def test_malformed_ocr_responses_are_controlled_invalid_output(payload: bytes) -> None:
    transport = FakeMistralOcrTransport(response=_http_response(payload))
    renderer = FakeOcrPageRenderer(pages=[RenderedPage(page=1, image_bytes=b"page")])
    parser = _parser(transport, renderer)

    with pytest.raises(ParserInvalidOutputError, match="page 1"):
        parser.parse(b"%PDF-fixture")
    assert len(transport.calls) == 1


def test_parse_response_accepts_valid_page_and_rejects_non_bytes() -> None:
    assert parse_mistral_ocr_page_response(_ocr_payload("# Heading\n\nBody")) == "# Heading\n\nBody"
    with pytest.raises(MistralOcrInvalidResponseError):
        parse_mistral_ocr_page_response(cast(Any, "not bytes"))


def test_empty_ocr_markdown_is_invalid_output() -> None:
    transport = FakeMistralOcrTransport(response=_http_response(_ocr_payload("   \n")))
    renderer = FakeOcrPageRenderer(pages=[RenderedPage(page=1, image_bytes=b"page")])

    with pytest.raises(ParserInvalidOutputError, match="no usable text"):
        _parser(transport, renderer).parse(b"%PDF-fixture")


def test_oversized_response_is_rejected() -> None:
    payload = _ocr_payload("# Methods\n\n" + "word " * 20)
    transport = FakeMistralOcrTransport(response=_http_response(payload))
    client = _client(transport, max_response_bytes=20)

    with pytest.raises(MistralOcrResponseTooLargeError, match="20"):
        client.ocr_image(b"image")

    renderer = FakeOcrPageRenderer(pages=[RenderedPage(page=1, image_bytes=b"image")])
    with pytest.raises(ParserInvalidOutputError, match="too large"):
        _parser(transport, renderer, max_response_bytes=20).parse(b"%PDF-fixture")


def test_timeout_and_transport_failures_map_to_typed_parser_errors() -> None:
    renderer = FakeOcrPageRenderer(pages=[RenderedPage(page=1, image_bytes=b"image")])

    timeout_transport = FakeMistralOcrTransport(error=TimeoutError("socket timed out"))
    with pytest.raises(ParserTimeoutError, match="page 1"):
        _parser(timeout_transport, renderer).parse(b"%PDF-fixture")

    refused_transport = FakeMistralOcrTransport(error=ConnectionError("refused"))
    with pytest.raises(ParserTransportError, match="page 1"):
        _parser(refused_transport, renderer).parse(b"%PDF-fixture")


def test_retries_rate_limit_with_retry_after_then_succeeds() -> None:
    success = _ocr_payload("# Methods\n\nText.")
    transport = FakeMistralOcrTransport(
        script=[
            _http_response(status_code=429, headers={"Retry-After": "2"}),
            _http_response(success),
        ]
    )
    sleeps: list[float] = []
    client = _client(transport, max_retries=2, retry_base_delay_seconds=0.5, sleep=sleeps)

    assert client.ocr_image(b"image") == success
    assert len(transport.calls) == 2
    assert sleeps == [2.0]


def test_retries_transient_status_with_exponential_backoff_and_cap() -> None:
    success = _ocr_payload("# Methods\n\nText.")
    transport = FakeMistralOcrTransport(
        script=[
            _http_response(status_code=503),
            _http_response(status_code=502),
            _http_response(success),
        ]
    )
    sleeps: list[float] = []
    client = _client(
        transport,
        max_retries=3,
        retry_base_delay_seconds=0.5,
        max_retry_delay_seconds=0.75,
        sleep=sleeps,
    )

    assert client.ocr_image(b"image") == success
    assert sleeps == [0.5, 0.75]


def test_retry_exhaustion_raises_last_error() -> None:
    transport = FakeMistralOcrTransport(
        script=[_http_response(status_code=503), _http_response(status_code=500)]
    )
    sleeps: list[float] = []
    client = _client(transport, max_retries=1, retry_base_delay_seconds=1.0, sleep=sleeps)

    with pytest.raises(MistralOcrHttpStatusError, match="HTTP 500"):
        client.ocr_image(b"image")
    assert len(transport.calls) == 2
    assert sleeps == [1.0]


def test_timeout_is_retried_then_succeeds() -> None:
    success = _ocr_payload("# Methods\n\nText.")
    transport = FakeMistralOcrTransport(script=[TimeoutError("timed out"), _http_response(success)])
    sleeps: list[float] = []
    client = _client(transport, max_retries=1, retry_base_delay_seconds=0.25, sleep=sleeps)

    assert client.ocr_image(b"image") == success
    assert len(transport.calls) == 2
    assert sleeps == [0.25]


def test_client_errors_do_not_include_api_key_or_document_contents() -> None:
    secret_key = "super-secret-mistral-key"  # pragma: allowlist secret
    secret_body = "document contents must not appear"  # pragma: allowlist secret
    transport = FakeMistralOcrTransport(
        response=_http_response(secret_body.encode(), status_code=401)
    )
    client = MistralOcrClient(
        base_url="https://mistral.test",
        api_key=secret_key,
        model="mistral-ocr-test",
        transport=transport,
        timeout=5.0,
        max_response_bytes=1024,
        max_retries=2,
        sleep=lambda _: None,
    )

    with pytest.raises(MistralOcrHttpStatusError) as exc_info:
        client.ocr_image(b"secret-document-bytes")
    message = str(exc_info.value)
    assert secret_key not in message
    assert secret_body not in message
    assert "secret-document-bytes" not in message
    assert len(transport.calls) == 1


def test_non_retryable_status_is_not_retried() -> None:
    transport = FakeMistralOcrTransport(script=[_http_response(status_code=401)])
    sleeps: list[float] = []
    client = _client(transport, max_retries=3, sleep=sleeps)

    with pytest.raises(MistralOcrHttpStatusError, match="HTTP 401"):
        client.ocr_image(b"image")
    assert len(transport.calls) == 1
    assert sleeps == []


def test_client_validates_configuration_and_input() -> None:
    transport = FakeMistralOcrTransport(response=_http_response())
    with pytest.raises(ValueError, match="Invalid Mistral OCR API URL"):
        MistralOcrClient(
            base_url="ftp://mistral.test",
            api_key="key",  # pragma: allowlist secret
            model="model",
            transport=transport,
            timeout=1.0,
            max_response_bytes=100,
        )
    with pytest.raises(ValueError, match="api_key"):
        MistralOcrClient(
            base_url="https://mistral.test",
            api_key=" ",
            model="model",
            transport=transport,
            timeout=1.0,
            max_response_bytes=100,
        )
    with pytest.raises(ValueError, match="model"):
        MistralOcrClient(
            base_url="https://mistral.test",
            api_key="key",  # pragma: allowlist secret
            model="",
            transport=transport,
            timeout=1.0,
            max_response_bytes=100,
        )
    with pytest.raises(ValueError, match="timeout"):
        MistralOcrClient(
            base_url="https://mistral.test",
            api_key="key",  # pragma: allowlist secret
            model="model",
            transport=transport,
            timeout=0,
            max_response_bytes=100,
        )
    with pytest.raises(ValueError, match="max_response_bytes"):
        MistralOcrClient(
            base_url="https://mistral.test",
            api_key="key",  # pragma: allowlist secret
            model="model",
            transport=transport,
            timeout=1.0,
            max_response_bytes=0,
        )
    with pytest.raises(ValueError, match="max_retries"):
        MistralOcrClient(
            base_url="https://mistral.test",
            api_key="key",  # pragma: allowlist secret
            model="model",
            transport=transport,
            timeout=1.0,
            max_response_bytes=100,
            max_retries=-1,
        )
    client = _client(transport)
    with pytest.raises(ValueError, match="empty"):
        client.ocr_image(b"")
    with pytest.raises(TypeError):
        client.ocr_image(cast(Any, "not bytes"))
    with pytest.raises(ValueError, match="mime_type"):
        client.ocr_image(b"image", mime_type="text/plain")


def test_renderer_errors_and_empty_pages_are_controlled_invalid_output() -> None:
    transport = FakeMistralOcrTransport(response=_http_response())
    failing_renderer = FakeOcrPageRenderer(error=OcrPageRenderError("bad pdf"))
    with pytest.raises(ParserInvalidOutputError, match="bad pdf"):
        _parser(transport, failing_renderer).parse(b"%PDF-fixture")
    assert transport.calls == []

    empty_renderer = FakeOcrPageRenderer(pages=[])
    with pytest.raises(ParserInvalidOutputError, match="no pages"):
        _parser(transport, empty_renderer).parse(b"%PDF-fixture")


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"max_pages": 0}, "max_pages"),
        ({"render_dpi": 0}, "render_dpi"),
        ({"paragraph_window_tokens": 0}, "paragraph_window_tokens"),
    ],
)
def test_parser_validates_constructor_options(kwargs: dict[str, int], message: str) -> None:
    client = _client(FakeMistralOcrTransport(response=_http_response()))
    with pytest.raises(ValueError, match=message):
        MistralOcrParser(client, **cast(Any, kwargs))


def test_pymupdf_page_renderer_renders_fixtures_and_enforces_bounds() -> None:
    renderer = PyMuPdfOcrPageRenderer()

    pages = renderer.render(SCANNED_PDF, max_pages=2, dpi=72)
    assert len(pages) == 1
    assert pages[0].page == 1
    assert pages[0].mime_type == "image/png"
    assert pages[0].image_bytes.startswith(b"\x89PNG")

    with pytest.raises(OcrPageRenderError, match="maximum 1"):
        renderer.render(TWO_PAGE_PDF, max_pages=1, dpi=72)
    with pytest.raises(OcrPageRenderError, match="empty"):
        renderer.render(b"", max_pages=1, dpi=72)
    with pytest.raises(OcrPageRenderError):
        renderer.render(b"not a pdf", max_pages=1, dpi=72)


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
    def __init__(self, body: bytes = b"{}", *, status: int = 200) -> None:
        self._body = body
        self._offset = 0
        self.headers = {"Content-Type": "application/json"}
        self.status = status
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
) -> UrllibMistralOcrTransport:
    monkeypatch.setattr("urllib.request.build_opener", lambda *handlers: opener)
    return UrllibMistralOcrTransport()


def test_urllib_transport_passes_headers_timeout_and_bounds_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = _FakeUrllibResponse(b'{"pages":[]}')
    opener = _FakeOpener(result=response)
    transport = _transport_with_opener(monkeypatch, opener)

    result = transport.post_ocr(
        "https://mistral.test/v1/ocr",
        headers={"Authorization": "Bearer key", "Content-Type": "application/json"},
        body=b'{"model":"m"}',
        timeout=4.25,
        max_response_bytes=1000,
    )

    assert result.status_code == 200
    assert result.body == b'{"pages":[]}'
    assert result.headers["Content-Type"] == "application/json"
    assert opener.calls[0][1] == 4.25
    request = cast(Any, opener.calls[0][0])
    assert request.full_url == "https://mistral.test/v1/ocr"
    assert request.data == b'{"model":"m"}'
    assert request.get_header("Authorization") == "Bearer key"
    assert response.closed is True


def test_urllib_transport_maps_timeouts_transport_and_large_responses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(MistralOcrTimeoutError, match="Timed out"):
        _transport_with_opener(monkeypatch, _FakeOpener(error=TimeoutError())).post_ocr(
            "https://mistral.test/v1/ocr",
            headers={},
            body=b"{}",
            timeout=1.0,
            max_response_bytes=100,
        )

    url_error = urllib.error.URLError(TimeoutError("timed out"))
    with pytest.raises(MistralOcrTimeoutError, match="Timed out"):
        _transport_with_opener(monkeypatch, _FakeOpener(error=url_error)).post_ocr(
            "https://mistral.test/v1/ocr",
            headers={},
            body=b"{}",
            timeout=1.0,
            max_response_bytes=100,
        )

    transport_error = urllib.error.URLError("connection refused")
    with pytest.raises(MistralOcrTransportError, match="connection refused"):
        _transport_with_opener(monkeypatch, _FakeOpener(error=transport_error)).post_ocr(
            "https://mistral.test/v1/ocr",
            headers={},
            body=b"{}",
            timeout=1.0,
            max_response_bytes=100,
        )

    with pytest.raises(MistralOcrTransportError, match="refused"):
        _transport_with_opener(monkeypatch, _FakeOpener(error=OSError("refused"))).post_ocr(
            "https://mistral.test/v1/ocr",
            headers={},
            body=b"{}",
            timeout=1.0,
            max_response_bytes=100,
        )

    large = _FakeUrllibResponse(b"x" * 200)
    with pytest.raises(MistralOcrResponseTooLargeError, match="100"):
        _transport_with_opener(monkeypatch, _FakeOpener(result=large)).post_ocr(
            "https://mistral.test/v1/ocr",
            headers={},
            body=b"{}",
            timeout=1.0,
            max_response_bytes=100,
        )


def test_urllib_transport_returns_http_error_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error_headers = Message()
    error_headers["Retry-After"] = "2"
    error = urllib.error.HTTPError(
        "https://mistral.test/v1/ocr",
        429,
        "Too Many Requests",
        error_headers,
        io.BytesIO(b"error body"),
    )
    transport = _transport_with_opener(monkeypatch, _FakeOpener(error=error))

    result = transport.post_ocr(
        "https://mistral.test/v1/ocr",
        headers={},
        body=b"{}",
        timeout=1.0,
        max_response_bytes=100,
    )

    assert result.status_code == 429
    assert result.headers["Retry-After"] == "2"
    assert result.body == b""


def test_ocr_page_markdown_is_exported_for_mapping_tests() -> None:
    page = OcrPageMarkdown(page=1, markdown="# Heading\n\nBody")
    assert page.page == 1
