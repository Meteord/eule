"""arXiv API source adapter for arXiv records."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from urllib.parse import quote

from app.graph.papers import normalize_arxiv_id, normalize_doi
from app.ingest.http import HttpClient, check_http_status, validate_http_url
from app.ingest.sources.base import (
    PaperMetadata,
    SourceRequest,
    SourceResolution,
)
from app.workers.jobs import PermanentJobError

DEFAULT_ARXIV_API_URL = "https://export.arxiv.org/api/query"
_ATOM_NS = "http://www.w3.org/2005/Atom"
_ARXIV_NS = "http://arxiv.org/schemas/atom"


class ArxivSourceAdapter:
    name = "arxiv"

    def __init__(self, *, api_url: str = DEFAULT_ARXIV_API_URL) -> None:
        self._api_url = api_url

    def resolve(
        self,
        request: SourceRequest,
        *,
        http: HttpClient,
        max_metadata_bytes: int,
        timeout: float,
    ) -> SourceResolution:
        if request.identifier_kind != "arxiv_id":
            raise PermanentJobError("arXiv adapter requires an arXiv identifier")
        if not request.value:
            raise PermanentJobError("arXiv request has no identifier")
        url = f"{self._api_url}?id_list={quote(request.value, safe='')}"
        response = http.open(
            url,
            headers={"Accept": "application/atom+xml"},
            timeout=timeout,
        )
        try:
            check_http_status(response.status_code, response.final_url or url)
            body = response.read_limited(max_metadata_bytes)
        finally:
            response.close()
        try:
            root = ET.fromstring(body)
        except ET.ParseError as exc:
            raise PermanentJobError("arXiv returned invalid Atom XML") from exc
        entry = root.find(f"{{{_ATOM_NS}}}entry")
        if entry is None:
            raise PermanentJobError(f"arXiv record not found: {request.value}")
        title = _text(entry.find(f"{{{_ATOM_NS}}}title"))
        if title and title.lower() == "error":
            raise PermanentJobError(f"arXiv record not found: {request.value}")
        summary = _text(entry.find(f"{{{_ATOM_NS}}}summary"))
        published = _text(entry.find(f"{{{_ATOM_NS}}}published"))
        year = _parse_year(published)
        entry_id = _text(entry.find(f"{{{_ATOM_NS}}}id"))
        arxiv_id = normalize_arxiv_id(entry_id) or normalize_arxiv_id(request.value)
        doi_text = _text(entry.find(f"{{{_ARXIV_NS}}}doi"))
        venue = _text(entry.find(f"{{{_ARXIV_NS}}}journal_ref"))
        pdf_url = _extract_pdf_link(entry, arxiv_id)
        metadata = PaperMetadata(
            title=title,
            venue=venue,
            year=year,
            abstract=summary,
            doi=normalize_doi(doi_text),
            arxiv_id=arxiv_id,
            openalex_id=None,
        )
        return SourceResolution(
            metadata=metadata,
            pdf_url=pdf_url,
            pdf_optional=False,
        )


def _text(element: ET.Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    cleaned = " ".join(element.text.split())
    return cleaned or None


def _parse_year(value: str | None) -> int | None:
    if not value or len(value) < 4 or not value[:4].isdigit():
        return None
    year = int(value[:4])
    return year if year > 0 else None


def _extract_pdf_link(entry: ET.Element, arxiv_id: str | None) -> str | None:
    for link in entry.findall(f"{{{_ATOM_NS}}}link"):
        href = link.get("href")
        if not href:
            continue
        title = (link.get("title") or "").lower()
        content_type = (link.get("type") or "").lower()
        if title == "pdf" or content_type == "application/pdf":
            try:
                return validate_http_url(href)
            except ValueError:
                continue
    if arxiv_id:
        return f"https://arxiv.org/pdf/{arxiv_id}.pdf"
    return None
