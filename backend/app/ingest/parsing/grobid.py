"""GROBID HTTP adapter behind the parser boundary (ADR 0008).

The adapter sends the PDF to GROBID's full-text endpoint with explicit
timeouts and a bounded response size. Network, HTTP, timeout and TEI
validation failures are translated into typed errors so the quality gate can
return a deterministic fallback decision instead of leaking exceptions.

HTTP access is behind :class:`GrobidTransport`; tests inject a fake transport
and never contact a real GROBID service.
"""

from __future__ import annotations

import contextlib
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.ingest.http import validate_http_url
from app.ingest.parsing.models import ParsedDocument, ParserName
from app.ingest.parsing.parser import (
    ParserInvalidOutputError,
    ParserTimeoutError,
    ParserTransportError,
)
from app.ingest.parsing.tei import TeiParseError, parse_grobid_tei

GROBID_FULLTEXT_PATH = "/api/processFulltextDocument"
DEFAULT_GROBID_FILENAME = "document.pdf"
GROBID_HTTP_CHUNK_SIZE = 64 * 1024


class GrobidError(Exception):
    """Base error for the GROBID adapter."""


class GrobidTimeoutError(GrobidError):
    """The GROBID request timed out."""


class GrobidTransportError(GrobidError):
    """The GROBID service could not be reached over the network."""


class GrobidHttpStatusError(GrobidError):
    """GROBID answered with a non-success HTTP status."""

    def __init__(self, status_code: int, url: str) -> None:
        self.status_code = status_code
        self.url = url
        super().__init__(f"GROBID returned HTTP {status_code} for {url}")


class GrobidResponseTooLargeError(GrobidError):
    """GROBID's response exceeded the configured maximum size."""

    def __init__(self, max_response_bytes: int) -> None:
        self.max_response_bytes = max_response_bytes
        super().__init__(f"GROBID response exceeded {max_response_bytes} bytes")


@dataclass(frozen=True, slots=True)
class GrobidResponse:
    """Bounded HTTP response returned by a :class:`GrobidTransport`."""

    status_code: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


class GrobidTransport(Protocol):
    """Injected HTTP transport used by :class:`GrobidClient`."""

    def post_pdf(
        self,
        url: str,
        *,
        pdf: bytes,
        filename: str,
        form_fields: Mapping[str, str],
        timeout: float,
        max_response_bytes: int,
    ) -> GrobidResponse: ...


def _safe_filename(filename: str) -> str:
    cleaned = "".join(
        character if character.isascii() and (character.isalnum() or character in "._-") else "_"
        for character in filename
    )
    return cleaned or DEFAULT_GROBID_FILENAME


def encode_grobid_multipart(
    pdf: bytes,
    *,
    filename: str = DEFAULT_GROBID_FILENAME,
    form_fields: Mapping[str, str] | None = None,
) -> tuple[bytes, str]:
    """Encode the multipart form expected by GROBID's full-text endpoint."""

    boundary = f"----eule-grobid-{uuid.uuid4().hex}"
    parts: list[bytes] = []
    for name, value in (form_fields or {}).items():
        parts.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            ).encode()
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="input"; '
            f'filename="{_safe_filename(filename)}"\r\n'
            "Content-Type: application/pdf\r\n"
            "\r\n"
        ).encode()
    )
    parts.append(pdf)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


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
            chunk = stream.read(GROBID_HTTP_CHUNK_SIZE)
        except TimeoutError as exc:
            raise GrobidTimeoutError(f"Timed out reading GROBID response for {url}") from exc
        if not chunk:
            break
        total += len(chunk)
        if total > max_response_bytes:
            raise GrobidResponseTooLargeError(max_response_bytes)
        chunks.append(bytes(chunk))
    return b"".join(chunks)


class UrllibGrobidTransport:
    """GROBID transport using urllib with explicit timeout and bounds."""

    def __init__(self, *, user_agent: str = "eule/0.1 (+https://github.com/Meteord/eule)") -> None:
        self._user_agent = user_agent
        self._opener = urllib.request.build_opener(_ValidatedRedirectHandler())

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
        validated = validate_http_url(url)
        body, content_type = encode_grobid_multipart(
            pdf,
            filename=filename,
            form_fields=form_fields,
        )
        request = urllib.request.Request(
            validated,
            data=body,
            method="POST",
            headers={
                "User-Agent": self._user_agent,
                "Accept": "application/xml, text/xml",
                "Content-Type": content_type,
                "Content-Length": str(len(body)),
            },
        )
        try:
            response = self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            try:
                error_body = _read_bounded(exc, max_response_bytes, validated)
            except (GrobidTimeoutError, GrobidResponseTooLargeError):
                error_body = b""
            finally:
                with contextlib.suppress(OSError):
                    exc.close()
            return GrobidResponse(
                status_code=exc.code,
                body=error_body,
                headers=_response_headers(exc),
            )
        except TimeoutError as exc:
            raise GrobidTimeoutError(f"Timed out requesting {validated}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise GrobidTimeoutError(f"Timed out requesting {validated}") from exc
            raise GrobidTransportError(f"Failed to request {validated}: {exc.reason}") from exc
        except OSError as exc:
            raise GrobidTransportError(f"Failed to request {validated}: {exc}") from exc

        try:
            status = getattr(response, "status", None)
            if status is None:
                status = getattr(response, "code", 200)
            return GrobidResponse(
                status_code=int(status),
                body=_read_bounded(response, max_response_bytes, validated),
                headers=_response_headers(response),
            )
        finally:
            with contextlib.suppress(OSError):
                response.close()


class GrobidClient:
    """HTTP client for GROBID's full-text document endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        transport: GrobidTransport,
        timeout: float,
        max_response_bytes: int,
    ) -> None:
        try:
            validated = validate_http_url(base_url)
        except ValueError as exc:
            raise ValueError(f"Invalid GROBID URL: {exc}") from exc
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        self._base_url = validated.rstrip("/")
        self._transport = transport
        self._timeout = timeout
        self._max_response_bytes = max_response_bytes

    @property
    def endpoint_url(self) -> str:
        return f"{self._base_url}{GROBID_FULLTEXT_PATH}"

    def process_fulltext_document(
        self,
        pdf_bytes: bytes,
        *,
        filename: str = DEFAULT_GROBID_FILENAME,
    ) -> bytes:
        if not isinstance(pdf_bytes, (bytes, bytearray, memoryview)):
            raise TypeError("pdf_bytes must be bytes-like")
        pdf = bytes(pdf_bytes)
        if not pdf:
            raise ValueError("pdf_bytes must not be empty")
        try:
            response = self._transport.post_pdf(
                self.endpoint_url,
                pdf=pdf,
                filename=filename,
                form_fields={"teiCoordinates": "figure"},
                timeout=self._timeout,
                max_response_bytes=self._max_response_bytes,
            )
        except GrobidError:
            raise
        except TimeoutError as exc:
            raise GrobidTimeoutError(f"Timed out requesting {self.endpoint_url}") from exc
        except (ConnectionError, OSError) as exc:
            raise GrobidTransportError(f"Failed to request {self.endpoint_url}: {exc}") from exc
        if not 200 <= response.status_code < 300:
            raise GrobidHttpStatusError(response.status_code, self.endpoint_url)
        body = bytes(response.body)
        if len(body) > self._max_response_bytes:
            raise GrobidResponseTooLargeError(self._max_response_bytes)
        return body


class GrobidParser:
    """Document parser implementation backed by :class:`GrobidClient`."""

    name: ParserName = "grobid"

    def __init__(self, client: GrobidClient) -> None:
        self._client = client

    def parse(self, pdf_bytes: bytes) -> ParsedDocument:
        try:
            tei_bytes = self._client.process_fulltext_document(pdf_bytes)
        except GrobidTimeoutError as exc:
            raise ParserTimeoutError(str(exc)) from exc
        except (GrobidTransportError, GrobidHttpStatusError) as exc:
            raise ParserTransportError(str(exc)) from exc
        except GrobidResponseTooLargeError as exc:
            raise ParserInvalidOutputError(str(exc)) from exc
        try:
            return parse_grobid_tei(tei_bytes)
        except TeiParseError as exc:
            raise ParserInvalidOutputError(str(exc)) from exc
