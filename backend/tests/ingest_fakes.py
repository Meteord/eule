"""Fake HTTP transport for ingestion source and downloader tests (no network)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

from app.ingest.http import DEFAULT_HTTP_CHUNK_SIZE
from app.ingest.parsing.grobid import GrobidResponse
from app.ingest.parsing.ocr import MistralOcrResponse, RenderedPage


class FakeHttpResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        headers: Mapping[str, str] | None = None,
        final_url: str = "",
        body: bytes = b"",
        chunks: list[bytes] | None = None,
        error_on_read: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        self.headers = dict(headers or {})
        self.final_url = final_url
        self._chunks = list(chunks) if chunks is not None else None
        self._body = body
        self._error_on_read = error_on_read
        self.iterated = False
        self.closed = False

    def iter_chunks(self, chunk_size: int = DEFAULT_HTTP_CHUNK_SIZE) -> Iterator[bytes]:
        self.iterated = True
        if self._error_on_read is not None:
            raise self._error_on_read
        if self._chunks is not None:
            yield from self._chunks
            return
        for offset in range(0, len(self._body), chunk_size):
            yield self._body[offset : offset + chunk_size]

    def read_limited(self, max_bytes: int) -> bytes:
        self.iterated = True
        if self._error_on_read is not None:
            raise self._error_on_read
        data = b"".join(self._chunks) if self._chunks is not None else self._body
        if len(data) > max_bytes:
            from app.workers.jobs import PermanentJobError

            raise PermanentJobError(f"HTTP response exceeded {max_bytes} bytes")
        return data

    def close(self) -> None:
        self.closed = True


class FakeHttpClient:
    def __init__(self, responses: Mapping[str, FakeHttpResponse] | None = None) -> None:
        self.responses = dict(responses or {})
        self.calls: list[tuple[str, dict[str, str], float]] = []

    def open(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = 30.0,
    ) -> FakeHttpResponse:
        self.calls.append((url, dict(headers or {}), timeout))
        if url not in self.responses:
            raise AssertionError(f"Unexpected HTTP request in test: {url}")
        return self.responses[url]


class FakeGrobidTransport:
    """Injected GROBID transport; never opens a network connection."""

    def __init__(
        self,
        *,
        response: GrobidResponse | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, object]] = []

    def post_pdf(
        self,
        url: str,
        *,
        pdf: bytes,
        filename: str,
        form_fields: Mapping[str, str],
        timeout: float,
        max_response_bytes: int,
    ) -> GrobidResponse:
        self.calls.append(
            {
                "url": url,
                "pdf": pdf,
                "filename": filename,
                "form_fields": dict(form_fields),
                "timeout": timeout,
                "max_response_bytes": max_response_bytes,
            }
        )
        if self.error is not None:
            raise self.error
        if self.response is None:
            raise AssertionError("FakeGrobidTransport has neither response nor error")
        return self.response


class FakeMistralOcrTransport:
    """Injected Mistral OCR transport; never opens a network connection."""

    def __init__(
        self,
        *,
        response: MistralOcrResponse | None = None,
        error: BaseException | None = None,
        script: list[MistralOcrResponse | BaseException] | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self._script = list(script) if script is not None else None
        self.calls: list[dict[str, object]] = []

    def post_ocr(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout: float,
        max_response_bytes: int,
    ) -> MistralOcrResponse:
        self.calls.append(
            {
                "url": url,
                "headers": dict(headers),
                "body": body,
                "timeout": timeout,
                "max_response_bytes": max_response_bytes,
            }
        )
        if self._script is not None:
            if not self._script:
                raise AssertionError("FakeMistralOcrTransport script is exhausted")
            item = self._script.pop(0)
        elif self.error is not None:
            item = self.error
        elif self.response is not None:
            item = self.response
        else:
            raise AssertionError("FakeMistralOcrTransport has neither response nor error")
        if isinstance(item, BaseException):
            raise item
        return item


class FakeOcrPageRenderer:
    """Injected page renderer for OCR tests."""

    def __init__(
        self,
        *,
        pages: list[RenderedPage] | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.pages = list(pages or [])
        self.error = error
        self.calls: list[dict[str, object]] = []

    def render(
        self,
        pdf_bytes: bytes,
        *,
        max_pages: int,
        dpi: int,
    ) -> tuple[RenderedPage, ...]:
        self.calls.append(
            {
                "pdf_bytes": pdf_bytes,
                "max_pages": max_pages,
                "dpi": dpi,
            }
        )
        if self.error is not None:
            raise self.error
        return tuple(self.pages)
