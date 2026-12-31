"""Bounded HTTP client for source adapters and PDF downloads.

The client validates URLs before requesting, rejects redirects to non-http(s)
schemes, applies a per-request timeout and exposes response bodies as bounded
streams. Source code never relies on ambient network access in tests: callers
inject an :class:`HttpClient` implementation.
"""

from __future__ import annotations

import contextlib
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

from app.workers.jobs import PermanentJobError, TransientJobError

DEFAULT_HTTP_CHUNK_SIZE = 64 * 1024
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_TRANSIENT_STATUS_CODES = frozenset({408, 425, 429})
DEFAULT_USER_AGENT = "eule/0.1 (+https://github.com/Meteord/eule)"


def validate_http_url(value: str) -> str:
    """Validate a direct HTTP(S) URL and return it trimmed.

    Rejects non-http(s) schemes, embedded credentials, missing hosts, invalid
    ports and whitespace/control characters. Relative or scheme-less values are
    not accepted.
    """

    if not isinstance(value, str):
        raise ValueError("URL must be a string")
    url = value.strip()
    if not url:
        raise ValueError("URL must not be blank")
    if any(character.isspace() or ord(character) < 32 for character in url):
        raise ValueError("URL must not contain whitespace or control characters")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        raise ValueError("URL scheme must be http or https")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URL must not contain credentials")
    if not parsed.hostname:
        raise ValueError("URL must include a host")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("URL has an invalid port") from exc
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("URL has an invalid port")
    return url


def check_http_status(status_code: int, url: str) -> None:
    """Map a non-success HTTP status to the job failure classification."""

    if 200 <= status_code < 300:
        return
    if status_code in _TRANSIENT_STATUS_CODES or status_code >= 500:
        raise TransientJobError(f"Upstream returned HTTP {status_code} for {url}")
    raise PermanentJobError(f"Upstream returned HTTP {status_code} for {url}")


def get_header(headers: Mapping[str, str], name: str) -> str | None:
    """Case-insensitive header lookup for response mappings."""

    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


class HttpResponse(Protocol):
    """Streaming HTTP response returned by :class:`HttpClient`."""

    @property
    def status_code(self) -> int: ...

    @property
    def headers(self) -> Mapping[str, str]: ...

    @property
    def final_url(self) -> str: ...

    def iter_chunks(self, chunk_size: int = DEFAULT_HTTP_CHUNK_SIZE) -> Iterator[bytes]: ...

    def read_limited(self, max_bytes: int) -> bytes: ...

    def close(self) -> None: ...


class HttpClient(Protocol):
    """HTTP client interface used by adapters and the PDF downloader."""

    def open(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse: ...


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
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


class UrllibResponse:
    """Adapter around urllib's file-like response with bounded reads."""

    def __init__(self, response: Any, *, url: str, status_code: int) -> None:
        self._response: Any = response
        self._status_code = status_code
        raw_headers = getattr(response, "headers", None)
        items = raw_headers.items() if raw_headers is not None else []
        self._headers: dict[str, str] = {str(key): str(value) for key, value in items}
        geturl = getattr(response, "geturl", None)
        self._final_url = str(geturl()) if callable(geturl) else url

    @property
    def status_code(self) -> int:
        return self._status_code

    @property
    def headers(self) -> Mapping[str, str]:
        return self._headers

    @property
    def final_url(self) -> str:
        return self._final_url

    def iter_chunks(self, chunk_size: int = DEFAULT_HTTP_CHUNK_SIZE) -> Iterator[bytes]:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        while True:
            chunk = self._response.read(chunk_size)
            if not chunk:
                break
            yield bytes(chunk)

    def read_limited(self, max_bytes: int) -> bytes:
        if max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        chunks: list[bytes] = []
        total = 0
        for chunk in self.iter_chunks():
            total += len(chunk)
            if total > max_bytes:
                raise PermanentJobError(f"HTTP response exceeded {max_bytes} bytes")
            chunks.append(chunk)
        return b"".join(chunks)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._response.close()


class UrllibHttpClient:
    """Real HTTP client using urllib with validated redirects and timeouts."""

    def __init__(self, *, user_agent: str = DEFAULT_USER_AGENT) -> None:
        self._user_agent = user_agent
        self._opener = urllib.request.build_opener(_SafeRedirectHandler())

    def open(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse:
        try:
            validated = validate_http_url(url)
        except ValueError as exc:
            raise PermanentJobError(str(exc)) from exc
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        request_headers = {"User-Agent": self._user_agent}
        if headers:
            request_headers.update(headers)
        request = urllib.request.Request(validated, headers=request_headers)
        try:
            response = self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            return UrllibResponse(exc, url=validated, status_code=exc.code)
        except TimeoutError as exc:
            raise TransientJobError(f"Timed out requesting {validated}") from exc
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, TimeoutError):
                raise TransientJobError(f"Timed out requesting {validated}") from exc
            raise TransientJobError(f"Failed to request {validated}: {reason}") from exc
        except OSError as exc:
            raise TransientJobError(f"Failed to request {validated}: {exc}") from exc
        status = getattr(response, "status", None)
        if status is None:
            status = getattr(response, "code", 200)
        return UrllibResponse(response, url=validated, status_code=int(status))


@dataclass(frozen=True, slots=True)
class StaticHttpResponse:
    """In-memory response for tests and simple fixtures."""

    status_code: int = 200
    headers: Mapping[str, str] | None = None
    final_url: str = ""
    body: bytes = b""

    def iter_chunks(self, chunk_size: int = DEFAULT_HTTP_CHUNK_SIZE) -> Iterator[bytes]:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        for offset in range(0, len(self.body), chunk_size):
            yield self.body[offset : offset + chunk_size]

    def read_limited(self, max_bytes: int) -> bytes:
        if len(self.body) > max_bytes:
            raise PermanentJobError(f"HTTP response exceeded {max_bytes} bytes")
        return self.body

    def close(self) -> None:
        pass
