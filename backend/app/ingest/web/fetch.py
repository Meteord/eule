"""Bounded, address-checked HTTP fetching for user-supplied web pages.

The worker must not become a request proxy for local services or cloud
metadata endpoints. Every request and redirect resolves the hostname, rejects
non-public addresses and connects to a checked address while retaining the
hostname for HTTP ``Host`` and TLS SNI. Response bodies are read to an explicit
byte limit and compression is disabled so the limit applies to the bytes read.
"""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import socket
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urljoin, urlsplit

from app.ingest.http import check_http_status, get_header, validate_http_url
from app.workers.jobs import PermanentJobError, TransientJobError

DEFAULT_MAX_REDIRECTS = 5
DEFAULT_MAX_PAGE_BYTES = 10 * 1024 * 1024
_ALLOWED_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})


class UnsafeUrlError(PermanentJobError):
    """Raised when a URL resolves to a non-public or otherwise unsafe address."""


@dataclass(frozen=True, slots=True)
class WebFetchResponse:
    status_code: int
    headers: Mapping[str, str]
    final_url: str
    body: bytes


class WebFetcher(Protocol):
    def fetch(self, url: str, *, max_bytes: int, timeout: float) -> WebFetchResponse: ...


def is_public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return ip.is_global and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def resolve_public_addresses(host: str, port: int) -> tuple[str, ...]:
    try:
        results = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise TransientJobError(f"Could not resolve host {host!r}: {exc}") from exc
    addresses: list[str] = []
    for family, _, _, _, sockaddr in results:
        address = str(sockaddr[0])
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        if not is_public_address(address):
            raise UnsafeUrlError(f"URL host {host!r} resolves to non-public address {address}")
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise TransientJobError(f"Host {host!r} has no usable addresses")
    return tuple(addresses)


class SafeWebFetcher:
    """Real fetcher with DNS checks applied to the initial URL and redirects."""

    def __init__(
        self,
        *,
        max_redirects: int = DEFAULT_MAX_REDIRECTS,
        resolver: Callable[[str, int], tuple[str, ...]] = resolve_public_addresses,
    ) -> None:
        self._max_redirects = max_redirects
        self._resolver = resolver

    def fetch(self, url: str, *, max_bytes: int, timeout: float) -> WebFetchResponse:
        if max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        current = validate_http_url(url)
        for redirect_count in range(self._max_redirects + 1):
            response = self._request(current, max_bytes=max_bytes, timeout=timeout)
            location = get_header(response.headers, "location")
            if response.status_code in {301, 302, 303, 307, 308} and location:
                if redirect_count >= self._max_redirects:
                    raise PermanentJobError(f"Too many redirects while fetching {url}")
                current = validate_http_url(urljoin(current, location))
                continue
            check_http_status(response.status_code, current)
            content_type = (
                (get_header(response.headers, "content-type") or "")
                .split(";", 1)[0]
                .strip()
                .lower()
            )
            if content_type == "application/pdf":
                raise PermanentJobError(
                    "The URL returned a PDF. Use the paper PDF-URL source for it."
                )
            if content_type and content_type not in _ALLOWED_CONTENT_TYPES:
                raise PermanentJobError(f"Unsupported web page content type: {content_type}")
            return WebFetchResponse(
                status_code=response.status_code,
                headers=response.headers,
                final_url=current,
                body=response.body,
            )
        raise PermanentJobError(f"Too many redirects while fetching {url}")

    def _request(self, url: str, *, max_bytes: int, timeout: float) -> _RawResponse:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addresses = self._resolver(host, port)
        if not addresses:
            raise TransientJobError(f"Host {host!r} has no usable addresses")
        for address in addresses:
            if not is_public_address(address):
                raise UnsafeUrlError(f"URL host {host!r} resolves to non-public address {address}")
        address = addresses[0]
        target = parsed.path or "/"
        if parsed.query:
            target = f"{target}?{parsed.query}"
        connection: http.client.HTTPConnection
        raw_socket = socket.create_connection((address, port), timeout=timeout)
        try:
            if parsed.scheme == "https":
                raw_socket = ssl.create_default_context().wrap_socket(
                    raw_socket, server_hostname=host
                )
                connection = http.client.HTTPSConnection(
                    host, port, timeout=timeout, context=ssl.create_default_context()
                )
            else:
                connection = http.client.HTTPConnection(host, port, timeout=timeout)
            connection.sock = raw_socket
            connection.putrequest("GET", target, skip_host=True, skip_accept_encoding=True)
            connection.putheader("Host", host if port in {80, 443} else f"{host}:{port}")
            connection.putheader("User-Agent", "eule/0.1 (+https://github.com/Meteord/eule)")
            connection.putheader("Accept", "text/html,application/xhtml+xml")
            connection.putheader("Accept-Encoding", "identity")
            connection.endheaders()
            response = connection.getresponse()
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise PermanentJobError(f"Web page exceeded {max_bytes} bytes")
            headers = {str(key): str(value) for key, value in response.getheaders()}
            return _RawResponse(status_code=response.status, headers=headers, body=body)
        except TimeoutError as exc:
            raise TransientJobError(f"Timed out fetching {url}") from exc
        except OSError as exc:
            raise TransientJobError(f"Failed to fetch {url}: {exc}") from exc
        finally:
            with contextlib.suppress(OSError):
                raw_socket.close()


@dataclass(frozen=True, slots=True)
class _RawResponse:
    status_code: int
    headers: Mapping[str, str]
    body: bytes


def decode_html(body: bytes, headers: Mapping[str, str]) -> str:
    """Decode HTML using the response charset or a conservative UTF-8 fallback."""

    content_type = get_header(headers, "content-type") or ""
    charset = "utf-8"
    for part in content_type.split(";")[1:]:
        key, _, value = part.strip().partition("=")
        if key.lower() == "charset" and value.strip():
            charset = value.strip().strip('"').strip("'")
            break
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")
