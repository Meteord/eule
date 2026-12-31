"""OpenAlex source adapter for DOI and OpenAlex work identifiers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from app.graph.papers import normalize_arxiv_id, normalize_doi, normalize_openalex_id
from app.ingest.http import HttpClient, check_http_status, validate_http_url
from app.ingest.identifiers import IdentifierKind
from app.ingest.sources.base import (
    PaperMetadata,
    SourceRequest,
    SourceResolution,
)
from app.workers.jobs import PermanentJobError

DEFAULT_OPENALEX_BASE_URL = "https://api.openalex.org"


class OpenAlexSourceAdapter:
    name = "openalex"

    def __init__(self, *, base_url: str = DEFAULT_OPENALEX_BASE_URL) -> None:
        self._base_url = base_url.rstrip("/")

    def resolve(
        self,
        request: SourceRequest,
        *,
        http: HttpClient,
        max_metadata_bytes: int,
        timeout: float,
    ) -> SourceResolution:
        if request.identifier_kind not in ("doi", "openalex_id"):
            raise PermanentJobError("OpenAlex adapter requires a DOI or OpenAlex identifier")
        if not request.value:
            raise PermanentJobError("OpenAlex request has no identifier")
        url = self._work_url(request.identifier_kind, request.value)
        response = http.open(
            url,
            headers={"Accept": "application/json"},
            timeout=timeout,
        )
        try:
            check_http_status(response.status_code, response.final_url or url)
            body = response.read_limited(max_metadata_bytes)
        finally:
            response.close()
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PermanentJobError("OpenAlex returned invalid JSON") from exc
        if not isinstance(payload, Mapping):
            raise PermanentJobError("OpenAlex returned an unexpected response shape")
        return self._resolution(payload, request)

    def _work_url(self, kind: IdentifierKind, value: str) -> str:
        if kind == "doi":
            encoded = quote(value, safe="/")
            return f"{self._base_url}/works/doi:{encoded}"
        encoded = quote(value, safe="")
        return f"{self._base_url}/works/{encoded}"

    def _resolution(self, payload: Mapping[str, Any], request: SourceRequest) -> SourceResolution:
        doi = normalize_doi(_string(payload.get("doi")))
        if doi is None and request.identifier_kind == "doi":
            doi = normalize_doi(request.value)
        openalex_id = normalize_openalex_id(_string(payload.get("id")))
        if openalex_id is None and request.identifier_kind == "openalex_id":
            openalex_id = normalize_openalex_id(request.value)
        arxiv_id = _extract_arxiv_id(payload)
        title = _clean(_string(payload.get("display_name")) or _string(payload.get("title")))
        venue = _extract_venue(payload)
        year = _year(payload.get("publication_year"))
        abstract = reconstruct_abstract(payload.get("abstract_inverted_index"))
        metadata = PaperMetadata(
            title=title,
            venue=venue,
            year=year,
            abstract=abstract,
            doi=doi,
            arxiv_id=arxiv_id,
            openalex_id=openalex_id,
        )
        return SourceResolution(
            metadata=metadata,
            pdf_url=select_openalex_pdf_url(payload),
            pdf_optional=True,
        )


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _string(value: object) -> str | None:
    if isinstance(value, str):
        return value
    return None


def _year(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    return None


def _extract_venue(payload: Mapping[str, Any]) -> str | None:
    primary = payload.get("primary_location")
    if isinstance(primary, Mapping):
        source = primary.get("source")
        if isinstance(source, Mapping):
            name = _clean(_string(source.get("display_name")))
            if name:
                return name
    host_venue = payload.get("host_venue")
    if isinstance(host_venue, Mapping):
        name = _clean(_string(host_venue.get("display_name")))
        if name:
            return name
    return None


def _extract_arxiv_id(payload: Mapping[str, Any]) -> str | None:
    ids = payload.get("ids")
    if isinstance(ids, Mapping):
        for key, value in ids.items():
            if "arxiv" in str(key).lower() and isinstance(value, str):
                normalized = normalize_arxiv_id(value)
                if normalized:
                    return normalized
    locations = payload.get("locations")
    if isinstance(locations, list):
        for location in locations:
            if not isinstance(location, Mapping):
                continue
            for key in ("landing_page_url", "pdf_url"):
                value = location.get(key)
                if not isinstance(value, str):
                    continue
                lowered = value.lower()
                if "arxiv.org/" in lowered:
                    normalized = normalize_arxiv_id(value)
                    if normalized:
                        return normalized
    return None


def reconstruct_abstract(raw: object) -> str | None:
    """Rebuild an OpenAlex abstract from its inverted-index representation."""

    if not isinstance(raw, Mapping) or not raw:
        return None
    positions: list[tuple[int, str]] = []
    for word, indexes in raw.items():
        if not isinstance(word, str) or not isinstance(indexes, list):
            continue
        for index in indexes:
            if isinstance(index, int) and not isinstance(index, bool) and index >= 0:
                positions.append((index, word))
    if not positions:
        return None
    positions.sort(key=lambda item: (item[0], item[1]))
    max_index = positions[-1][0]
    words = [""] * (max_index + 1)
    for index, word in positions:
        if not words[index]:
            words[index] = word
    abstract = " ".join(word for word in words if word)
    return abstract or None


def select_openalex_pdf_url(payload: Mapping[str, Any]) -> str | None:
    """Pick the first valid open-access PDF URL from an OpenAlex work."""

    candidates: list[object] = []

    def add_location(location: object) -> None:
        if not isinstance(location, Mapping):
            return
        candidates.append(location.get("pdf_url"))

    add_location(payload.get("best_oa_location"))
    locations = payload.get("locations")
    if isinstance(locations, list):
        for location in locations:
            add_location(location)
    add_location(payload.get("primary_location"))
    open_access = payload.get("open_access")
    if isinstance(open_access, Mapping):
        candidates.append(open_access.get("oa_url"))

    for candidate in candidates:
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        try:
            return validate_http_url(candidate)
        except ValueError:
            continue
    return None
