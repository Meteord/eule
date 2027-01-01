"""Resolve parsed references into citation inputs and planned stubs.

References are matched against known papers using the canonical paper
identifier rules only (DOI, arXiv ID, OpenAlex ID). Title/author/year
similarity is never used to auto-link or merge papers. Unresolved references
become planned ``PaperStubInput`` values carried by ``CitationInput`` and are
created inside the structure writer transaction, so a failed write leaves no
stub or citation edge behind. Exact reference keys make unresolved references
idempotent across re-ingestion, including references without identifiers.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Sequence
from typing import Protocol

from app.graph.papers import (
    PaperRecord,
    PaperStubInput,
    normalize_arxiv_id,
    normalize_doi,
    normalize_openalex_id,
)
from app.graph.structure import CitationInput, WebCitationInput, WebPageCitationStub
from app.ingest.parsing.models import ParsedDocument, ParsedReference
from app.web.urls import normalize_web_url

_DOI_IN_TEXT = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+", re.IGNORECASE)
_ARXIV_ID_FRAGMENT = r"(?:\d{4}\.\d{4,5}|[a-z]+(?:-[a-z]+)?(?:\.[a-z]{2})?/\d{7})"
_ARXIV_IN_TEXT = re.compile(
    r"(?:https?://(?:export\.)?arxiv\.org/(?:abs|pdf)/|arxiv:\s*)"
    r"(" + _ARXIV_ID_FRAGMENT + r")(?:v\d+)?(?:\.pdf)?",
    re.IGNORECASE,
)
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"]+", re.IGNORECASE)
_OPENALEX_IN_TEXT = re.compile(
    r"(?:https?://(?:api\.)?openalex\.org/|openalex:\s*)(W\d+)",
    re.IGNORECASE,
)


class ReferencePaperLookup(Protocol):
    """Read-only paper lookup used by the citation resolver."""

    def find_references(
        self, references: Sequence[PaperStubInput]
    ) -> tuple[PaperRecord | None, ...]: ...


def _collapse(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _key_text(value: str) -> str:
    return " ".join(value.split()).casefold()


def _clean_doi_text(text: str) -> str | None:
    match = _DOI_IN_TEXT.search(text)
    if match is None:
        return None
    candidate = match.group(0).rstrip(".,;:!?\"'<>]}")
    while candidate.endswith(")") and candidate.count(")") > candidate.count("("):
        candidate = candidate[:-1]
    return normalize_doi(candidate)


def extract_reference_identifiers(
    reference: ParsedReference,
) -> tuple[str | None, str | None, str | None]:
    """Return normalized ``(doi, arxiv_id, openalex_id)`` for a reference.

    Structured fields are normalized with the shared paper identity rules.
    URLs and raw reference text are scanned for the same identifier kinds so
    parsers that only expose a DOI/arXiv URL still resolve correctly.
    """

    doi = normalize_doi(reference.doi)
    arxiv_id = normalize_arxiv_id(reference.arxiv_id)
    openalex_id: str | None = None

    for raw_text in (reference.url, reference.raw):
        text = _collapse(raw_text)
        if text is None:
            continue
        if doi is None:
            doi = _clean_doi_text(text)
        if arxiv_id is None:
            arxiv_match = _ARXIV_IN_TEXT.search(text)
            if arxiv_match is not None:
                arxiv_id = normalize_arxiv_id(arxiv_match.group(1))
        if openalex_id is None:
            openalex_match = _OPENALEX_IN_TEXT.search(text)
            if openalex_match is not None:
                openalex_id = normalize_openalex_id(openalex_match.group(1))
    return doi, arxiv_id, openalex_id


def reference_web_url(reference: ParsedReference) -> str | None:
    """Return a normalized page URL only when no scholarly identifier is present."""

    doi, arxiv_id, openalex_id = extract_reference_identifiers(reference)
    if any((doi, arxiv_id, openalex_id)):
        return None
    candidate = _collapse(reference.url)
    if candidate is None:
        raw = _collapse(reference.raw)
        match = _URL_IN_TEXT.search(raw) if raw is not None else None
        candidate = match.group(0).rstrip(".,;:!?\"'<>]}") if match is not None else None
    if candidate is None:
        return None
    try:
        return normalize_web_url(candidate)
    except ValueError:
        return None


def _reference_key(
    *,
    doi: str | None,
    arxiv_id: str | None,
    openalex_id: str | None,
    title: str | None,
    venue: str | None,
    year: int | None,
    authors: tuple[str, ...],
    raw: str | None,
    url: str | None,
) -> str | None:
    if doi is not None:
        return f"doi:{doi}"
    if arxiv_id is not None:
        return f"arxiv:{arxiv_id}"
    if openalex_id is not None:
        return f"openalex:{openalex_id}"

    parts: list[str] = []
    if title is not None:
        parts.extend(("title", _key_text(title)))
        if year is not None:
            parts.extend(("year", str(year)))
        if authors:
            parts.extend(("author", _key_text(authors[0])))
        if venue is not None:
            parts.extend(("venue", _key_text(venue)))
    elif raw is not None:
        parts.extend(("raw", _key_text(raw)))
        if year is not None:
            parts.extend(("year", str(year)))
        if authors:
            parts.extend(("author", _key_text(authors[0])))
        if venue is not None:
            parts.extend(("venue", _key_text(venue)))
    elif url is not None:
        parts.extend(("url", url))
        if year is not None:
            parts.extend(("year", str(year)))
        if authors:
            parts.extend(("author", _key_text(authors[0])))
        if venue is not None:
            parts.extend(("venue", _key_text(venue)))
    else:
        if year is not None:
            parts.extend(("year", str(year)))
        if authors:
            parts.extend(("author", _key_text(authors[0])))
        if venue is not None:
            parts.extend(("venue", _key_text(venue)))
    if not parts:
        return None
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return f"meta:{digest}"


def build_reference_stub(reference: ParsedReference) -> PaperStubInput | None:
    """Build normalized stub metadata for one parsed reference.

    Returns ``None`` when the reference carries no usable fields at all.
    """

    doi, arxiv_id, openalex_id = extract_reference_identifiers(reference)
    title = _collapse(reference.title)
    venue = _collapse(reference.venue)
    raw = _collapse(reference.raw)
    url = _collapse(reference.url)
    year = (
        reference.year
        if isinstance(reference.year, int)
        and not isinstance(reference.year, bool)
        and reference.year > 0
        else None
    )
    authors = tuple(name for item in reference.authors if (name := _collapse(item)) is not None)
    if not any((doi, arxiv_id, openalex_id, title, venue, year, authors, raw, url)):
        return None

    external_ids: dict[str, object] = {}
    if raw is not None:
        external_ids["reference_raw"] = raw
    if url is not None:
        external_ids["reference_url"] = url
    for field_name in ("volume", "issue", "pages"):
        value = _collapse(getattr(reference, field_name, None))
        if value is not None:
            external_ids[f"reference_{field_name}"] = value
    reference_key = _reference_key(
        doi=doi,
        arxiv_id=arxiv_id,
        openalex_id=openalex_id,
        title=title,
        venue=venue,
        year=year,
        authors=authors,
        raw=raw,
        url=url,
    )
    return PaperStubInput(
        title=title,
        venue=venue,
        year=year,
        doi=doi,
        arxiv_id=arxiv_id,
        openalex_id=openalex_id,
        authors=authors,
        external_ids=external_ids or None,
        reference_key=reference_key,
    )


def _merge_stub_metadata(primary: PaperStubInput, secondary: PaperStubInput) -> PaperStubInput:
    external_ids = {
        **(secondary.external_ids or {}),
        **(primary.external_ids or {}),
    }
    return PaperStubInput(
        title=primary.title or secondary.title,
        venue=primary.venue or secondary.venue,
        year=primary.year if primary.year is not None else secondary.year,
        doi=primary.doi or secondary.doi,
        arxiv_id=primary.arxiv_id or secondary.arxiv_id,
        openalex_id=primary.openalex_id or secondary.openalex_id,
        authors=primary.authors or secondary.authors,
        external_ids=external_ids or None,
        reference_key=primary.reference_key or secondary.reference_key,
    )


class ReferenceCitationResolver:
    """Graph-backed implementation of the #34 citation resolver hook."""

    def __init__(self, papers_repository: ReferencePaperLookup) -> None:
        self._papers = papers_repository

    def resolve_citations(
        self,
        paper_id: str,
        document: ParsedDocument,
    ) -> tuple[CitationInput, ...]:
        if not isinstance(document, ParsedDocument):
            raise TypeError("document must be a ParsedDocument")
        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        normalized_paper_id = paper_id.strip()

        planned: list[tuple[PaperStubInput, str | None]] = []
        index_by_key: dict[str, int] = {}
        for reference in sorted(document.references, key=lambda item: item.order):
            if reference_web_url(reference) is not None:
                continue
            stub = build_reference_stub(reference)
            if stub is None:
                continue
            context = _collapse(reference.raw)
            key = stub.reference_key
            assert key is not None
            if key in index_by_key:
                index = index_by_key[key]
                existing_stub, existing_context = planned[index]
                planned[index] = (
                    _merge_stub_metadata(existing_stub, stub),
                    existing_context if existing_context is not None else context,
                )
                continue
            index_by_key[key] = len(planned)
            planned.append((stub, context))

        if not planned:
            return ()
        lookups = self._papers.find_references([stub for stub, _ in planned])
        if len(lookups) != len(planned):
            raise RuntimeError("reference lookup returned an unexpected result count")

        citations: dict[str, CitationInput] = {}
        for (stub, context), existing in zip(planned, lookups, strict=True):
            if existing is not None:
                target_id = existing.id
                citation_stub: PaperStubInput | None = None
            else:
                target_id = str(uuid.uuid4())
                citation_stub = stub
            if target_id == normalized_paper_id:
                continue
            current = citations.get(target_id)
            if current is not None:
                if current.context is None and context is not None:
                    citations[target_id] = CitationInput(
                        paper_id=target_id,
                        context=context,
                        stub=current.stub,
                    )
                continue
            citations[target_id] = CitationInput(
                paper_id=target_id,
                context=context,
                stub=citation_stub,
            )
        return tuple(citations.values())

    def resolve_web_citations(
        self,
        paper_id: str,
        document: ParsedDocument,
    ) -> tuple[WebCitationInput, ...]:
        """Resolve URL-only references to web page stubs without network access.

        Existing pages are matched by exact normalized URL inside the structure
        transaction. The generated page id is used only when no page exists yet,
        so re-ingesting the citing paper upgrades the same stub later.
        """

        if not isinstance(paper_id, str) or not paper_id.strip():
            raise ValueError("paper_id must not be blank")
        if not isinstance(document, ParsedDocument):
            raise TypeError("document must be a ParsedDocument")
        planned: dict[str, WebCitationInput] = {}
        for reference in sorted(document.references, key=lambda item: item.order):
            url = reference_web_url(reference)
            if url is None:
                continue
            context = _collapse(reference.raw)
            title = _collapse(reference.title)
            site_name = _collapse(reference.venue)
            author = _collapse(reference.authors[0]) if reference.authors else None
            current = planned.get(url)
            if current is None:
                planned[url] = WebCitationInput(
                    page_id=str(uuid.uuid4()),
                    url=url,
                    context=context,
                    stub=WebPageCitationStub(
                        url=url, title=title, site_name=site_name, author=author
                    ),
                )
                continue
            if current.context is None and context is not None:
                planned[url] = WebCitationInput(
                    page_id=current.page_id,
                    url=url,
                    context=context,
                    stub=current.stub,
                )
        return tuple(planned.values())
