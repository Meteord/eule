"""Conservative URL identity for web page sources.

A web page is identified by the submitted URL after removing only parts that
never select a different representation: fragments, host casing and default
ports. Paths, query strings, redirect targets and canonical links are kept as
observations, never silently substituted (ADR 0026).
"""

from __future__ import annotations

import contextlib
from urllib.parse import urlsplit, urlunsplit

from app.ingest.http import validate_http_url


def normalize_web_url(value: str) -> str:
    """Validate and normalize a page URL for exact identity matching."""

    validated = validate_http_url(value)
    parsed = urlsplit(validated)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    with contextlib.suppress(UnicodeError):
        host = host.encode("idna").decode("ascii")
    port = parsed.port
    netloc = host
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{host}:{port}"
    path = parsed.path or "/"
    return urlunsplit((scheme, netloc, path, parsed.query, ""))
