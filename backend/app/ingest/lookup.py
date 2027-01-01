"""Read-only identifier candidate lookup for stubs and failed papers.

The lookup uses an external metadata provider (OpenAlex) to help a researcher
find an identifier for a paper that has none. It never writes to the graph and
its provider boundary follows the same timeout, response-size and error
conventions as the ingestion source adapters.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from app.graph.papers import normalize_arxiv_id, normalize_doi, normalize_openalex_id
from app.ingest.http import HttpClient
from app.workers.jobs import PermanentJobError, TransientJobError

DEFAULT_OPENALEX_BASE_URL = "https://api.openalex.org"
DEFAULT_LOOKUP_MAX_RESULTS = 5
_OPENALEX_SELECT_FIELDS = (
    "id,doi,display_name,publication_year,authorships,primary_location,ids,locations"
)


class LookupProviderError(Exception):
    """A provider lookup failure mapped to the API error envelope."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "lookup_provider_error",
        status_code: int = 502,
        retryable: bool = True,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class LookupQuery:
    """Paper metadata sent to an identifier lookup provider."""

    title: str
    authors: tuple[str, ...] = ()
    year: int | None = None


@dataclass(frozen=True, slots=True)
class LookupCandidate:
    """One identifiable work returned by a lookup provider."""

    title: str | None = None
    authors: tuple[str, ...] = ()
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None

    def has_identifier(self) -> bool:
        return any((self.doi, self.arxiv_id, self.openalex_id))


class IdentifierLookupProvider:
    """Provider interface for identifier candidate lookup."""

    name = "provider"

    def search(
        self,
        query: LookupQuery,
        *,
        http: HttpClient,
        max_metadata_bytes: int,
        timeout: float,
    ) -> list[LookupCandidate]:
        raise NotImplementedError


class OpenAlexLookupProvider(IdentifierLookupProvider):
    """Query OpenAlex works by title, first author and publication year."""

    name = "openalex"

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_OPENALEX_BASE_URL,
        max_results: int = DEFAULT_LOOKUP_MAX_RESULTS,
    ) -> None:
        if max_results < 1:
            raise ValueError("max_results must be positive")
        self._base_url = base_url.rstrip("/")
        self._max_results = max_results

    def search(
        self,
        query: LookupQuery,
        *,
        http: HttpClient,
        max_metadata_bytes: int,
        timeout: float,
    ) -> list[LookupCandidate]:
        url = self.build_url(query)
        try:
            response = http.open(
                url,
                headers={"Accept": "application/json"},
                timeout=timeout,
            )
        except TransientJobError as exc:
            message = str(exc)
            code = "lookup_timeout" if "Timed out" in message else "lookup_provider_error"
            user_message = (
                "OpenAlex lookup timed out. Try again."
                if code == "lookup_timeout"
                else "OpenAlex lookup failed. Try again."
            )
            raise LookupProviderError(user_message, code=code) from exc
        except PermanentJobError as exc:
            raise LookupProviderError("OpenAlex lookup failed. Try again.") from exc
        try:
            status_code = response.status_code
            if status_code == 429:
                raise LookupProviderError(
                    "OpenAlex rate limit reached. Try again in a moment.",
                    code="lookup_rate_limited",
                    status_code=429,
                )
            if not 200 <= status_code < 300:
                raise LookupProviderError(
                    "OpenAlex lookup failed. Try again later."
                    if status_code >= 500 or status_code in (408, 425)
                    else "OpenAlex rejected the lookup request.",
                )
            try:
                body = response.read_limited(max_metadata_bytes)
            except PermanentJobError as exc:
                raise LookupProviderError(
                    "OpenAlex returned a response that is too large to use."
                ) from exc
        finally:
            response.close()
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LookupProviderError("OpenAlex returned invalid JSON.") from exc
        if not isinstance(payload, Mapping):
            raise LookupProviderError("OpenAlex returned an unexpected response shape.")
        results = payload.get("results")
        if not isinstance(results, list):
            raise LookupProviderError("OpenAlex returned an unexpected response shape.")
        return self._candidates(results)

    def build_url(self, query: LookupQuery) -> str:
        params: list[tuple[str, str]] = [("search", query.title)]
        filters: list[str] = []
        if query.year is not None:
            filters.append(f"publication_year:{query.year}")
        if query.authors:
            author = _filter_value(query.authors[0])
            if author:
                filters.append(f"raw_author_name.search:{author}")
        if filters:
            params.append(("filter", ",".join(filters)))
        params.extend(
            [
                ("per-page", str(self._max_results)),
                ("select", _OPENALEX_SELECT_FIELDS),
            ]
        )
        return f"{self._base_url}/works?{urlencode(params)}"

    def _candidates(self, results: list[object]) -> list[LookupCandidate]:
        candidates: list[LookupCandidate] = []
        seen: set[tuple[str | None, str | None, str | None]] = set()
        for result in results:
            if not isinstance(result, Mapping):
                continue
            candidate = _candidate_from_work(result)
            if not candidate.has_identifier():
                continue
            key = (candidate.doi, candidate.arxiv_id, candidate.openalex_id)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(candidate)
            if len(candidates) >= self._max_results:
                break
        return candidates


def _candidate_from_work(work: Mapping[str, Any]) -> LookupCandidate:
    identifiers = work.get("ids")
    ids = identifiers if isinstance(identifiers, Mapping) else {}
    doi = normalize_doi(_string(work.get("doi"))) or normalize_doi(_string(ids.get("doi")))
    openalex_id = normalize_openalex_id(_string(work.get("id"))) or normalize_openalex_id(
        _string(ids.get("openalex"))
    )
    return LookupCandidate(
        title=_clean(_string(work.get("display_name")) or _string(work.get("title"))),
        authors=_authors(work.get("authorships")),
        year=_year(work.get("publication_year")),
        venue=_venue(work.get("primary_location")) or _venue(work.get("host_venue")),
        doi=doi,
        arxiv_id=_extract_arxiv_id(ids, work.get("locations")),
        openalex_id=openalex_id,
    )


def _authors(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    authors: list[str] = []
    for authorship in raw:
        if not isinstance(authorship, Mapping):
            continue
        author = authorship.get("author")
        display_name = _string(author.get("display_name")) if isinstance(author, Mapping) else None
        name = _clean(display_name or _string(authorship.get("raw_author_name")))
        if name and name not in authors:
            authors.append(name)
    return tuple(authors)


def _venue(raw: object) -> str | None:
    if not isinstance(raw, Mapping):
        return None
    source = raw.get("source")
    if isinstance(source, Mapping):
        name = _clean(_string(source.get("display_name")))
        if name:
            return name
    return _clean(_string(raw.get("display_name")))


def _extract_arxiv_id(
    ids: Mapping[str, Any],
    locations: object,
) -> str | None:
    for key, value in ids.items():
        if "arxiv" in str(key).lower() and isinstance(value, str):
            normalized = normalize_arxiv_id(value)
            if normalized:
                return normalized
    if isinstance(locations, list):
        for location in locations:
            if not isinstance(location, Mapping):
                continue
            for key in ("landing_page_url", "pdf_url"):
                value = location.get(key)
                if not isinstance(value, str) or "arxiv.org/" not in value.lower():
                    continue
                normalized = normalize_arxiv_id(value)
                if normalized:
                    return normalized
    return None


def _filter_value(value: str) -> str:
    cleaned = "".join(" " if character in {",", '"', ":"} else character for character in value)
    return " ".join(cleaned.split())


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _string(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _year(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    return None
