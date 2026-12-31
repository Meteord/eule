"""Robust GROBID TEI XML to parser-neutral :class:`ParsedDocument` mapping.

The mapper validates the minimum TEI envelope (``TEI`` root with
``teiHeader`` and ``text/body``) and turns missing optional fields into empty
values. Malformed XML or a structurally incomplete envelope raises
:class:`TeiParseError`, which the GROBID parser turns into a controlled
``invalid_output`` failure.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence

from app.ingest.parsing.models import (
    DocumentProvenance,
    ParsedAuthor,
    ParsedDocument,
    ParsedFigure,
    ParsedMetadata,
    ParsedReference,
    ParsedSection,
    SectionKind,
)

TEI_NAMESPACE = "http://www.tei-c.org/ns/1.0"

_SECTION_KIND_PATTERNS: tuple[tuple[SectionKind, re.Pattern[str]], ...] = (
    ("abstract", re.compile(r"\babstract\b|\bsummary\b")),
    ("introduction", re.compile(r"\bintroduction\b|\bbackground\b")),
    (
        "methods",
        re.compile(
            r"\bmethods?\b|\bmethodolog|\bmaterials and methods\b"
            r"|\bexperiment|\bapproach\b|\bimplementation\b"
        ),
    ),
    ("results", re.compile(r"\bresults?\b|\bevaluation\b|\bfindings?\b")),
    ("discussion", re.compile(r"\bdiscussion\b|\bconclusions?\b|\bconcluding\b|\blimitations?\b")),
    ("references", re.compile(r"\breferences?\b|\bbibliography\b|\bworks cited\b")),
)
_SECTION_NUMBER_PREFIX = re.compile(r"^(?:[0-9]+(?:\.[0-9]+)*|[ivxlcdm]+)[.)]?\s+", re.IGNORECASE)
_YEAR_PATTERN = re.compile(r"\b(1[0-9]{3}|2[0-9]{3})\b")


class TeiParseError(ValueError):
    """The GROBID response is malformed or structurally incomplete TEI."""


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _namespace(tag: object) -> str:
    if not isinstance(tag, str) or not tag.startswith("{"):
        return ""
    return tag[1:].partition("}")[0]


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if _local_name(child.tag) == name]


def _first_child(element: ET.Element, name: str) -> ET.Element | None:
    for child in element:
        if _local_name(child.tag) == name:
            return child
    return None


def _descendants(element: ET.Element, name: str) -> list[ET.Element]:
    return [node for node in element.iter() if _local_name(node.tag) == name]


def _first_descendant(element: ET.Element, name: str) -> ET.Element | None:
    for node in element.iter():
        if _local_name(node.tag) == name:
            return node
    return None


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _element_text(element: ET.Element, *, skip: frozenset[str] = frozenset()) -> str:
    parts: list[str] = []

    def walk(node: ET.Element) -> None:
        if node.text:
            parts.append(node.text)
        for child in node:
            if _local_name(child.tag) not in skip:
                walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(element)
    return _collapse("".join(parts))


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = _collapse(value)
    return cleaned or None


def _optional_text(element: ET.Element | None, *, skip: frozenset[str] = frozenset()) -> str | None:
    if element is None:
        return None
    return _clean_optional(_element_text(element, skip=skip))


def infer_section_kind(title: str) -> SectionKind:
    """Map a section heading to the architecture section-kind vocabulary."""

    normalized = _collapse(title).casefold()
    normalized = _SECTION_NUMBER_PREFIX.sub("", normalized)
    for kind, pattern in _SECTION_KIND_PATTERNS:
        if pattern.search(normalized):
            return kind
    return "other"


def _paragraph_texts(container: ET.Element) -> str:
    paragraphs: list[str] = []
    for child in container:
        local = _local_name(child.tag)
        if local in {"p", "ab"}:
            text = _element_text(child, skip=frozenset({"figure", "head"}))
        elif local == "list":
            text = _element_text(child)
        else:
            continue
        if text:
            paragraphs.append(text)
    return "\n\n".join(paragraphs)


def _div_text(div: ET.Element) -> str:
    text = _paragraph_texts(div)
    if text:
        return text
    if _children(div, "div"):
        return ""
    return _element_text(div, skip=frozenset({"head", "figure"}))


def _collect_div_sections(
    div: ET.Element,
    sections: list[tuple[SectionKind, str, str]],
) -> None:
    title = _optional_text(_first_child(div, "head")) or ""
    text = _div_text(div)
    if text:
        normalized_title = title or "Body"
        sections.append((infer_section_kind(normalized_title), normalized_title, text))
    for child in _children(div, "div"):
        _collect_div_sections(child, sections)


def _body_sections(body: ET.Element) -> list[ParsedSection]:
    collected: list[tuple[SectionKind, str, str]] = []
    direct_paragraphs: list[str] = []
    for child in body:
        local = _local_name(child.tag)
        if local == "div":
            _collect_div_sections(child, collected)
        elif local in {"p", "ab"}:
            text = _element_text(child, skip=frozenset({"figure", "head"}))
            if text:
                direct_paragraphs.append(text)
    if direct_paragraphs:
        collected.append(("other", "Body", "\n\n".join(direct_paragraphs)))
    return [
        ParsedSection(kind=kind, title=title, order=order, text=text)
        for order, (kind, title, text) in enumerate(collected)
    ]


def _abstract_text(header: ET.Element) -> str | None:
    abstract = _first_descendant(header, "abstract")
    if abstract is None:
        return None
    paragraphs: list[str] = []
    for node in _descendants(abstract, "p"):
        text = _element_text(node)
        if text:
            paragraphs.append(text)
    if paragraphs:
        return "\n\n".join(paragraphs)
    return _optional_text(abstract, skip=frozenset({"head"}))


def _metadata_title(header: ET.Element) -> str | None:
    title_stmt = _first_descendant(header, "titleStmt")
    titles = _descendants(title_stmt, "title") if title_stmt is not None else []
    for title in titles:
        if (title.get("type") or "").strip().casefold() == "main":
            text = _optional_text(title)
            if text:
                return text
    for title in titles:
        text = _optional_text(title)
        if text:
            return text
    analytic_title = _first_descendant(header, "analytic")
    if analytic_title is not None:
        analytic = _first_child(analytic_title, "title")
        return _optional_text(analytic)
    return None


def _author_name(author: ET.Element) -> str | None:
    pers_name = _first_descendant(author, "persName")
    if pers_name is not None:
        forenames = [
            text for node in _descendants(pers_name, "forename") if (text := _element_text(node))
        ]
        surname = _optional_text(_first_descendant(pers_name, "surname"))
        pieces = [*forenames, surname] if surname else forenames
        if pieces:
            return _collapse(" ".join(pieces)) or None
        return _optional_text(pers_name)
    org_name = _first_descendant(author, "orgName")
    if org_name is not None:
        return _optional_text(org_name)
    return _optional_text(author, skip=frozenset({"idno"}))


def _author_orcid(author: ET.Element) -> str | None:
    for idno in _descendants(author, "idno"):
        kind = (idno.get("type") or "").strip().casefold()
        if kind == "orcid" or "orcid" in kind:
            value = _optional_text(idno) or _clean_optional(idno.get("value"))
            if value:
                return value
    return None


def _parse_author(author: ET.Element) -> ParsedAuthor | None:
    name = _author_name(author)
    if name is None:
        return None
    return ParsedAuthor(name=name, orcid=_author_orcid(author))


def _parse_authors(elements: Iterable[ET.Element]) -> tuple[ParsedAuthor, ...]:
    authors: list[ParsedAuthor] = []
    seen: set[tuple[str, str | None]] = set()
    for element in elements:
        author = _parse_author(element)
        if author is None:
            continue
        key = (author.name.casefold(), author.orcid)
        if key in seen:
            continue
        seen.add(key)
        authors.append(author)
    return tuple(authors)


def _metadata_authors(header: ET.Element) -> tuple[ParsedAuthor, ...]:
    title_stmt = _first_descendant(header, "titleStmt")
    title_authors = _descendants(title_stmt, "author") if title_stmt is not None else []
    authors = _parse_authors(title_authors)
    if authors:
        return authors
    return _parse_authors(_descendants(header, "author"))


def _metadata_venue(header: ET.Element) -> str | None:
    source_desc = _first_descendant(header, "sourceDesc")
    candidates = _descendants(source_desc, "monogr") if source_desc is not None else []
    for monogr in candidates:
        title = _first_child(monogr, "title")
        text = _optional_text(title)
        if text:
            return text
    for monogr in _descendants(header, "monogr"):
        text = _optional_text(_first_child(monogr, "title"))
        if text:
            return text
    return None


def _year_from_date(date: ET.Element) -> int | None:
    for raw in (date.get("when"), _element_text(date)):
        if not raw:
            continue
        match = _YEAR_PATTERN.search(raw)
        if match:
            return int(match.group(1))
    return None


def _metadata_year(header: ET.Element) -> int | None:
    preferred = [
        date
        for date in _descendants(header, "date")
        if "publication" in (date.get("type") or "").casefold()
        or "published" in (date.get("type") or "").casefold()
    ]
    for date in [*preferred, *_descendants(header, "date")]:
        year = _year_from_date(date)
        if year is not None:
            return year
    return None


def _extract_identifiers(container: ET.Element) -> tuple[str | None, str | None]:
    doi: str | None = None
    arxiv_id: str | None = None
    for idno in _descendants(container, "idno"):
        kind = (idno.get("type") or "").strip().casefold()
        value = _optional_text(idno) or _clean_optional(idno.get("value"))
        if not value:
            continue
        if (kind in {"doi", "doi.org"} or kind.startswith("doi")) and doi is None:
            doi = value
        elif "arxiv" in kind and arxiv_id is None:
            arxiv_id = value
    return doi, arxiv_id


def _app_version(root: ET.Element) -> str | None:
    for application in _descendants(root, "application"):
        ident = (application.get("ident") or "").casefold()
        text = _optional_text(application) or ""
        if "grobid" in ident or "grobid" in text.casefold():
            version = _clean_optional(application.get("version"))
            if version:
                return version
    return None


def _parse_coords(
    raw: str | None,
) -> tuple[int | None, tuple[float, float, float, float] | None]:
    if not raw or not raw.strip():
        return None, None
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) != 5:
        return None, None
    try:
        page_value = float(parts[0])
        x, y, width, height = (float(part) for part in parts[1:])
    except ValueError:
        return None, None
    if not all(math.isfinite(value) for value in (page_value, x, y, width, height)):
        return None, None
    if not page_value.is_integer() or page_value < 1:
        return None, None
    if width <= 0 or height <= 0:
        return None, None
    page = int(page_value)
    return page, (x, y, x + width, y + height)


def _figure_texts(figure: ET.Element) -> tuple[str | None, str | None]:
    label = _optional_text(_first_descendant(figure, "head"))
    if label is None:
        label = _optional_text(_first_descendant(figure, "label"))
    description = _first_descendant(figure, "figDesc")
    if description is not None:
        paragraphs = _paragraph_texts(description)
        caption = paragraphs or _optional_text(description)
    else:
        caption = None
    return label, caption


def _parse_figures(body: ET.Element) -> tuple[ParsedFigure, ...]:
    figures: list[ParsedFigure] = []
    for node in body.iter():
        if _local_name(node.tag) != "figure":
            continue
        label, caption = _figure_texts(node)
        page, bbox = _parse_coords(node.get("coords"))
        if label is None and caption is None and page is None and bbox is None:
            continue
        figures.append(
            ParsedFigure(
                order=len(figures),
                label=label,
                caption=caption,
                page=page,
                bbox=bbox,
            )
        )
    return tuple(figures)


def _reference_raw(bibl: ET.Element) -> str | None:
    for note in _descendants(bibl, "note"):
        if (note.get("type") or "").strip().casefold() == "raw_reference":
            raw = _optional_text(note)
            if raw:
                return raw
    return _optional_text(bibl)


def _reference_title_and_venue(bibl: ET.Element) -> tuple[str | None, str | None]:
    analytic = _first_child(bibl, "analytic")
    monogr = _first_child(bibl, "monogr")
    if analytic is not None:
        title = _optional_text(_first_descendant(analytic, "title"))
        venue = _optional_text(_first_descendant(monogr, "title")) if monogr is not None else None
        return title, venue
    if monogr is not None:
        return _optional_text(_first_descendant(monogr, "title")), None
    return None, None


def _reference_authors(bibl: ET.Element) -> tuple[str, ...]:
    analytic = _first_child(bibl, "analytic")
    monogr = _first_child(bibl, "monogr")
    containers = [analytic, monogr] if analytic is not None else [monogr]
    for container in containers:
        if container is None:
            continue
        authors = _parse_authors(_descendants(container, "author"))
        if authors:
            return tuple(author.name for author in authors)
    return ()


def _reference_year(bibl: ET.Element) -> int | None:
    analytic = _first_child(bibl, "analytic")
    monogr = _first_child(bibl, "monogr")
    for container in (analytic, monogr):
        if container is None:
            continue
        for date in _descendants(container, "date"):
            year = _year_from_date(date)
            if year is not None:
                return year
    for date in _descendants(bibl, "date"):
        year = _year_from_date(date)
        if year is not None:
            return year
    return None


def _scope_value(scope: ET.Element) -> str | None:
    text = _optional_text(scope)
    if text:
        return text
    start = _clean_optional(scope.get("from"))
    end = _clean_optional(scope.get("to"))
    if start and end:
        return f"{start}-{end}"
    return start or end


def _reference_scopes(bibl: ET.Element) -> tuple[str | None, str | None, str | None]:
    volume = issue = pages = None
    for scope in _descendants(bibl, "biblScope"):
        unit = (scope.get("unit") or scope.get("type") or "").strip().casefold()
        value = _scope_value(scope)
        if not value:
            continue
        if "volume" in unit or unit == "vol":
            volume = volume or value
        elif "issue" in unit or unit in {"number", "num"}:
            issue = issue or value
        elif "page" in unit:
            pages = pages or value
    return volume, issue, pages


def _reference_url(bibl: ET.Element) -> str | None:
    for ptr in _descendants(bibl, "ptr"):
        target = _clean_optional(ptr.get("target"))
        if target:
            return target
    for idno in _descendants(bibl, "idno"):
        if (idno.get("type") or "").strip().casefold() == "url":
            value = _optional_text(idno) or _clean_optional(idno.get("value"))
            if value:
                return value
    return None


def _parse_reference(bibl: ET.Element, order: int) -> ParsedReference | None:
    raw = _reference_raw(bibl)
    title, venue = _reference_title_and_venue(bibl)
    authors = _reference_authors(bibl)
    year = _reference_year(bibl)
    volume, issue, pages = _reference_scopes(bibl)
    doi, arxiv_id = _extract_identifiers(bibl)
    url = _reference_url(bibl)
    if not any((raw, title, authors, year, venue, volume, issue, pages, doi, arxiv_id, url)):
        return None
    return ParsedReference(
        order=order,
        raw=raw or "",
        title=title,
        authors=authors,
        year=year,
        venue=venue,
        volume=volume,
        issue=issue,
        pages=pages,
        doi=doi,
        arxiv_id=arxiv_id,
        url=url,
    )


def _parse_references(root: ET.Element) -> tuple[ParsedReference, ...]:
    back = _first_descendant(root, "back")
    if back is None:
        return ()
    references: list[ParsedReference] = []
    for bibl in back.iter():
        if _local_name(bibl.tag) != "biblStruct":
            continue
        reference = _parse_reference(bibl, len(references))
        if reference is not None:
            references.append(reference)
    return tuple(references)


def _merge_abstract_section(
    sections: Sequence[ParsedSection], abstract: str | None
) -> tuple[tuple[ParsedSection, ...], str | None]:
    existing_abstract = next((section for section in sections if section.kind == "abstract"), None)
    merged_abstract = abstract or (
        existing_abstract.text if existing_abstract is not None else None
    )
    if abstract is None and merged_abstract is None:
        return tuple(sections), None
    body_sections = list(sections)
    if existing_abstract is None and merged_abstract is not None:
        body_sections.insert(
            0,
            ParsedSection(kind="abstract", title="Abstract", order=0, text=merged_abstract),
        )
    ordered = tuple(
        ParsedSection(kind=section.kind, title=section.title, order=order, text=section.text)
        for order, section in enumerate(body_sections)
    )
    return ordered, merged_abstract


def parse_grobid_tei(tei_xml: bytes | str) -> ParsedDocument:
    """Map a GROBID TEI XML response into a parser-neutral document."""

    if isinstance(tei_xml, str):
        data = tei_xml.encode("utf-8")
    elif isinstance(tei_xml, (bytes, bytearray, memoryview)):
        data = bytes(tei_xml)
    else:
        raise TeiParseError("GROBID TEI output must be bytes or text")
    if not data.strip():
        raise TeiParseError("GROBID returned empty TEI output")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise TeiParseError(f"Malformed TEI XML: {exc}") from exc

    if _local_name(root.tag) != "TEI":
        raise TeiParseError("Root element is not TEI")
    namespace = _namespace(root.tag)
    if namespace not in {"", TEI_NAMESPACE}:
        raise TeiParseError(f"Unsupported TEI namespace: {namespace}")
    header = _first_child(root, "teiHeader")
    text = _first_child(root, "text")
    body = _first_child(text, "body") if text is not None else None
    if header is None:
        raise TeiParseError("TEI document is missing teiHeader")
    if text is None or body is None:
        raise TeiParseError("TEI document is missing text/body")

    abstract = _abstract_text(header)
    sections, merged_abstract = _merge_abstract_section(_body_sections(body), abstract)
    metadata = ParsedMetadata(
        title=_metadata_title(header),
        abstract=merged_abstract,
        authors=_metadata_authors(header),
        venue=_metadata_venue(header),
        year=_metadata_year(header),
        doi=_extract_identifiers(header)[0],
        arxiv_id=_extract_identifiers(header)[1],
    )
    version = _app_version(root)
    provenance = DocumentProvenance(parser="grobid", version=version)
    return ParsedDocument(
        metadata=metadata,
        sections=sections,
        figures=_parse_figures(body),
        references=_parse_references(root),
        provenance=provenance,
    )
