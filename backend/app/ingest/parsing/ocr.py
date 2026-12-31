"""Mistral OCR fallback adapter behind the parser boundary (ADR 0008).

The adapter renders each PDF page locally with PyMuPDF and sends the page image
to Mistral's OCR endpoint only after the quality gate requested fallback. HTTP
access is behind :class:`MistralOcrTransport` with explicit timeouts, bounded
responses, retries for transient errors/rate limits and no logging of document
contents or API keys. Tests inject a fake transport and never call Mistral.
"""

from __future__ import annotations

import base64
import contextlib
import json
import math
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import pymupdf

from app.ingest.http import get_header, validate_http_url
from app.ingest.parsing.models import (
    DocumentProvenance,
    ParsedDocument,
    ParsedMetadata,
    ParserName,
)
from app.ingest.parsing.parser import (
    ParserInvalidOutputError,
    ParserTimeoutError,
    ParserTransportError,
)
from app.ingest.parsing.sections import (
    DEFAULT_PARAGRAPH_WINDOW_TOKENS,
    OcrPageMarkdown,
    markdown_pages_to_sections,
)

MISTRAL_OCR_PATH = "/v1/ocr"
DEFAULT_OCR_IMAGE_MIME_TYPE = "image/png"
_OCR_HTTP_CHUNK_SIZE = 64 * 1024
_ALLOWED_IMAGE_MIME_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})
_MIME_TYPE_PATTERN = re.compile(r"\A[a-z]+/[a-z0-9.+-]+\Z")


class MistralOcrError(Exception):
    """Base error for the Mistral OCR adapter."""


class MistralOcrTimeoutError(MistralOcrError):
    """A Mistral OCR request timed out."""


class MistralOcrTransportError(MistralOcrError):
    """The Mistral OCR endpoint could not be reached or rejected the request."""


class MistralOcrHttpStatusError(MistralOcrTransportError):
    """Mistral OCR answered with a non-success HTTP status."""

    def __init__(
        self,
        status_code: int,
        url: str,
        *,
        retry_after: float | None = None,
    ) -> None:
        self.status_code = status_code
        self.url = url
        self.retry_after = retry_after
        super().__init__(f"Mistral OCR returned HTTP {status_code} for {url}")


class MistralOcrResponseTooLargeError(MistralOcrError):
    """Mistral OCR's response exceeded the configured maximum size."""

    def __init__(self, max_response_bytes: int) -> None:
        self.max_response_bytes = max_response_bytes
        super().__init__(f"Mistral OCR response exceeded {max_response_bytes} bytes")


class MistralOcrInvalidResponseError(MistralOcrError):
    """Mistral OCR returned a malformed or incomplete JSON response."""


@dataclass(frozen=True, slots=True)
class MistralOcrResponse:
    """Bounded HTTP response returned by a :class:`MistralOcrTransport`."""

    status_code: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


class MistralOcrTransport(Protocol):
    """Injected HTTP transport used by :class:`MistralOcrClient`."""

    def post_ocr(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout: float,
        max_response_bytes: int,
    ) -> MistralOcrResponse: ...


class _ValidatedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        validate_http_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _response_headers(response: object) -> dict[str, str]:
    raw_headers = getattr(response, "headers", None)
    items = raw_headers.items() if raw_headers is not None else []
    return {str(key): str(value) for key, value in items}


def _read_bounded(stream: Any, max_response_bytes: int, url: str) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        try:
            chunk = stream.read(_OCR_HTTP_CHUNK_SIZE)
        except TimeoutError as exc:
            raise MistralOcrTimeoutError(
                f"Timed out reading Mistral OCR response for {url}"
            ) from exc
        if not chunk:
            break
        total += len(chunk)
        if total > max_response_bytes:
            raise MistralOcrResponseTooLargeError(max_response_bytes)
        chunks.append(bytes(chunk))
    return b"".join(chunks)


class UrllibMistralOcrTransport:
    """Mistral OCR transport using urllib with explicit timeout and bounds."""

    def __init__(self, *, user_agent: str = "eule/0.1 (+https://github.com/Meteord/eule)") -> None:
        self._user_agent = user_agent
        self._opener = urllib.request.build_opener(_ValidatedRedirectHandler())

    def post_ocr(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout: float,
        max_response_bytes: int,
    ) -> MistralOcrResponse:
        validated = validate_http_url(url)
        request_headers = {"User-Agent": self._user_agent, **dict(headers)}
        request = urllib.request.Request(
            validated,
            data=body,
            method="POST",
            headers=request_headers,
        )
        try:
            response = self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            response_headers = _response_headers(exc)
            with contextlib.suppress(OSError):
                exc.close()
            return MistralOcrResponse(
                status_code=exc.code,
                body=b"",
                headers=response_headers,
            )
        except TimeoutError as exc:
            raise MistralOcrTimeoutError(f"Timed out requesting {validated}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise MistralOcrTimeoutError(f"Timed out requesting {validated}") from exc
            raise MistralOcrTransportError(f"Failed to request {validated}: {exc.reason}") from exc
        except OSError as exc:
            raise MistralOcrTransportError(f"Failed to request {validated}: {exc}") from exc

        try:
            status = getattr(response, "status", None)
            if status is None:
                status = getattr(response, "code", 200)
            return MistralOcrResponse(
                status_code=int(status),
                body=_read_bounded(response, max_response_bytes, validated),
                headers=_response_headers(response),
            )
        finally:
            with contextlib.suppress(OSError):
                response.close()


def _parse_retry_after(headers: Mapping[str, str]) -> float | None:
    value = get_header(headers, "retry-after")
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    if seconds < 0 or not math.isfinite(seconds):
        return None
    return seconds


class MistralOcrClient:
    """Bounded, retrying client for Mistral's OCR endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        transport: MistralOcrTransport,
        timeout: float,
        max_response_bytes: int,
        max_retries: int = 3,
        retry_base_delay_seconds: float = 1.0,
        max_retry_delay_seconds: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        try:
            validated = validate_http_url(base_url)
        except ValueError as exc:
            raise ValueError(f"Invalid Mistral OCR API URL: {exc}") from exc
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("api_key must not be empty")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model must not be empty")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if isinstance(max_response_bytes, bool) or max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        if isinstance(max_retries, bool) or max_retries < 0:
            raise ValueError("max_retries must not be negative")
        if retry_base_delay_seconds < 0 or max_retry_delay_seconds < 0:
            raise ValueError("retry delays must not be negative")
        self._base_url = validated.rstrip("/")
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._transport = transport
        self._timeout = timeout
        self._max_response_bytes = max_response_bytes
        self._max_retries = max_retries
        self._retry_base_delay_seconds = retry_base_delay_seconds
        self._max_retry_delay_seconds = max_retry_delay_seconds
        self._sleep = sleep

    @property
    def endpoint_url(self) -> str:
        return f"{self._base_url}{MISTRAL_OCR_PATH}"

    @property
    def model(self) -> str:
        return self._model

    def ocr_image(
        self,
        image_bytes: bytes,
        *,
        mime_type: str = DEFAULT_OCR_IMAGE_MIME_TYPE,
    ) -> bytes:
        if not isinstance(image_bytes, (bytes, bytearray, memoryview)):
            raise TypeError("image_bytes must be bytes-like")
        image = bytes(image_bytes)
        if not image:
            raise ValueError("image_bytes must not be empty")
        if (
            not isinstance(mime_type, str)
            or _MIME_TYPE_PATTERN.fullmatch(mime_type) is None
            or mime_type not in _ALLOWED_IMAGE_MIME_TYPES
        ):
            raise ValueError("mime_type must be image/png, image/jpeg or image/webp")

        encoded_image = base64.b64encode(image).decode("ascii")
        payload = json.dumps(
            {
                "model": self._model,
                "document": {
                    "type": "image_url",
                    "image_url": f"data:{mime_type};base64,{encoded_image}",
                },
                "include_image_base64": False,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Content-Length": str(len(payload)),
        }
        url = self.endpoint_url
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            retry_after: float | None = None
            try:
                response = self._transport.post_ocr(
                    url,
                    headers=headers,
                    body=payload,
                    timeout=self._timeout,
                    max_response_bytes=self._max_response_bytes,
                )
            except MistralOcrResponseTooLargeError:
                raise
            except (MistralOcrTimeoutError, MistralOcrTransportError) as exc:
                error: MistralOcrError = exc
            except TimeoutError:
                error = MistralOcrTimeoutError(f"Timed out requesting {url}")
            except (ConnectionError, OSError) as exc:
                error = MistralOcrTransportError(f"Failed to request {url}: {exc}")
            else:
                status = response.status_code
                if 200 <= status < 300:
                    body = bytes(response.body)
                    if len(body) > self._max_response_bytes:
                        raise MistralOcrResponseTooLargeError(self._max_response_bytes)
                    return body
                retry_after = _parse_retry_after(response.headers)
                if status == 429 or status >= 500:
                    error = MistralOcrHttpStatusError(status, url, retry_after=retry_after)
                else:
                    raise MistralOcrHttpStatusError(status, url)
            if attempt + 1 >= attempts:
                raise error
            if retry_after is not None:
                delay = min(self._max_retry_delay_seconds, retry_after)
            else:
                delay = min(
                    self._max_retry_delay_seconds,
                    self._retry_base_delay_seconds * (2**attempt),
                )
            self._sleep(delay)
        raise MistralOcrTransportError(f"Mistral OCR request failed for {url}")


def parse_mistral_ocr_page_response(payload: bytes) -> str:
    """Validate Mistral's single-page JSON response and return its Markdown."""

    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise MistralOcrInvalidResponseError("Mistral OCR response must be bytes")
    data_bytes = bytes(payload)
    if not data_bytes.strip():
        raise MistralOcrInvalidResponseError("Mistral OCR returned an empty response")
    try:
        parsed = json.loads(data_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MistralOcrInvalidResponseError(f"Malformed Mistral OCR JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise MistralOcrInvalidResponseError("Mistral OCR response must be a JSON object")
    pages = parsed.get("pages")
    if not isinstance(pages, list) or not pages:
        raise MistralOcrInvalidResponseError("Mistral OCR response is missing pages")
    if len(pages) != 1:
        raise MistralOcrInvalidResponseError("Mistral OCR response must contain exactly one page")
    page = pages[0]
    if not isinstance(page, dict):
        raise MistralOcrInvalidResponseError("Mistral OCR page must be a JSON object")
    index = page.get("index")
    if isinstance(index, bool) or not isinstance(index, int) or index != 0:
        raise MistralOcrInvalidResponseError("Mistral OCR page index must be 0")
    markdown = page.get("markdown")
    if not isinstance(markdown, str):
        raise MistralOcrInvalidResponseError("Mistral OCR page is missing markdown text")
    return markdown


class OcrPageRenderError(ValueError):
    """The PDF could not be rendered into OCR page images."""


@dataclass(frozen=True, slots=True)
class RenderedPage:
    """One rendered PDF page in document order."""

    page: int
    image_bytes: bytes
    mime_type: str = DEFAULT_OCR_IMAGE_MIME_TYPE


class OcrPageRenderer(Protocol):
    """Interface for rendering PDF pages before OCR, injectable in tests."""

    def render(
        self,
        pdf_bytes: bytes,
        *,
        max_pages: int,
        dpi: int,
    ) -> tuple[RenderedPage, ...]: ...


class PyMuPdfOcrPageRenderer:
    """Render each PDF page to PNG bytes with PyMuPDF."""

    def render(
        self,
        pdf_bytes: bytes,
        *,
        max_pages: int,
        dpi: int,
    ) -> tuple[RenderedPage, ...]:
        if not isinstance(pdf_bytes, (bytes, bytearray, memoryview)):
            raise TypeError("pdf_bytes must be bytes-like")
        if isinstance(max_pages, bool) or max_pages < 1:
            raise ValueError("max_pages must be a positive integer")
        if isinstance(dpi, bool) or dpi < 1:
            raise ValueError("dpi must be a positive integer")
        data = bytes(pdf_bytes)
        if not data:
            raise OcrPageRenderError("PDF is empty")
        try:
            with pymupdf.open(stream=data, filetype="pdf") as document:
                page_count = document.page_count
                if page_count < 1:
                    raise OcrPageRenderError("PDF has no pages")
                if page_count > max_pages:
                    raise OcrPageRenderError(f"PDF has {page_count} pages (maximum {max_pages})")
                matrix = pymupdf.Matrix(dpi / 72, dpi / 72)
                rendered: list[RenderedPage] = []
                for index, page in enumerate(document, start=1):
                    pixmap = page.get_pixmap(matrix=matrix, alpha=False)
                    rendered.append(
                        RenderedPage(
                            page=index,
                            image_bytes=pixmap.tobytes("png"),
                            mime_type="image/png",
                        )
                    )
                return tuple(rendered)
        except OcrPageRenderError:
            raise
        except Exception as exc:  # noqa: BLE001 - PyMuPDF raises RuntimeError/ValueError subtypes
            raise OcrPageRenderError(f"Could not render PDF pages: {exc}") from exc


class MistralOcrParser:
    """Fallback document parser backed by :class:`MistralOcrClient`."""

    name: ParserName = "mistral_ocr"

    def __init__(
        self,
        client: MistralOcrClient,
        *,
        page_renderer: OcrPageRenderer | None = None,
        max_pages: int = 100,
        render_dpi: int = 150,
        paragraph_window_tokens: int = DEFAULT_PARAGRAPH_WINDOW_TOKENS,
    ) -> None:
        if isinstance(max_pages, bool) or max_pages < 1:
            raise ValueError("max_pages must be a positive integer")
        if isinstance(render_dpi, bool) or render_dpi < 1:
            raise ValueError("render_dpi must be a positive integer")
        if isinstance(paragraph_window_tokens, bool) or paragraph_window_tokens < 1:
            raise ValueError("paragraph_window_tokens must be a positive integer")
        self._client = client
        self._page_renderer = page_renderer or PyMuPdfOcrPageRenderer()
        self._max_pages = max_pages
        self._render_dpi = render_dpi
        self._paragraph_window_tokens = paragraph_window_tokens

    def parse(self, pdf_bytes: bytes) -> ParsedDocument:
        if not isinstance(pdf_bytes, (bytes, bytearray, memoryview)):
            raise TypeError("pdf_bytes must be bytes-like")
        data = bytes(pdf_bytes)
        if not data:
            raise ParserInvalidOutputError("PDF is empty")
        try:
            rendered_pages = self._page_renderer.render(
                data,
                max_pages=self._max_pages,
                dpi=self._render_dpi,
            )
        except OcrPageRenderError as exc:
            raise ParserInvalidOutputError(str(exc)) from exc
        if not rendered_pages:
            raise ParserInvalidOutputError("PDF rendered no pages")

        markdown_pages: list[OcrPageMarkdown] = []
        for rendered in rendered_pages:
            try:
                payload = self._client.ocr_image(
                    rendered.image_bytes,
                    mime_type=rendered.mime_type,
                )
            except MistralOcrTimeoutError as exc:
                raise ParserTimeoutError(
                    f"Mistral OCR timed out on page {rendered.page}: {exc}"
                ) from exc
            except MistralOcrTransportError as exc:
                raise ParserTransportError(
                    f"Mistral OCR failed on page {rendered.page}: {exc}"
                ) from exc
            except MistralOcrResponseTooLargeError as exc:
                raise ParserInvalidOutputError(
                    f"Mistral OCR response too large on page {rendered.page}: {exc}"
                ) from exc
            try:
                markdown = parse_mistral_ocr_page_response(payload)
            except MistralOcrInvalidResponseError as exc:
                raise ParserInvalidOutputError(
                    f"Mistral OCR invalid output on page {rendered.page}: {exc}"
                ) from exc
            markdown_pages.append(OcrPageMarkdown(page=rendered.page, markdown=markdown))

        sections = markdown_pages_to_sections(
            markdown_pages,
            paragraph_window_tokens=self._paragraph_window_tokens,
        )
        if not sections:
            raise ParserInvalidOutputError("Mistral OCR returned no usable text")
        abstract = next((section.text for section in sections if section.kind == "abstract"), None)
        return ParsedDocument(
            metadata=ParsedMetadata(abstract=abstract),
            sections=sections,
            figures=(),
            references=(),
            provenance=DocumentProvenance(parser="mistral_ocr", version=self._client.model),
        )
