"""Deterministic, script-free HTML to structured text extraction.

The extractor keeps headings and readable body blocks and drops site chrome and
executable content. It never executes scripts, follows links or downloads page
assets. A version is stored with each result so content can be reprocessed when
extraction changes (ADR 0026).
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin

EXTRACTOR_VERSION = "html-v1"
MIN_CONTENT_WORDS = 20

_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_SKIP_TAGS = {
    "script",
    "style",
    "noscript",
    "nav",
    "footer",
    "header",
    "aside",
    "form",
    "svg",
    "template",
}
_BLOCK_TAGS = {"p", "li", "blockquote", "pre", "figcaption", "dt", "dd"}
_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


class EmptyContentError(ValueError):
    """Raised when a document has no usable readable body."""


@dataclass(frozen=True, slots=True)
class ExtractedSection:
    title: str
    level: int | None
    order: int
    text: str


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    title: str | None
    description: str | None
    site_name: str | None
    author: str | None
    published_at: str | None
    canonical_url: str | None
    language: str | None
    sections: tuple[ExtractedSection, ...]


class _Extractor(HTMLParser):
    def __init__(self, *, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self._base_url = base_url
        self._skip_depth = 0
        self._heading_level: int | None = None
        self._heading_parts: list[str] = []
        self._block_parts: list[str] = []
        self._blocks: list[tuple[int | None, str, str]] = []
        self._section_title: str | None = None
        self._section_level: int | None = None
        self._title_parts: list[str] = []
        self._in_title = False
        self.meta: dict[str, str] = {}
        self.canonical_url: str | None = None
        self.language: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key.lower(): (value or "") for key, value in attrs}
        if tag == "html":
            self.language = attributes.get("lang", "").strip() or None
            return
        if tag == "meta":
            self._meta(attributes)
            return
        if tag == "link":
            rel = attributes.get("rel", "").lower().split()
            href = attributes.get("href", "").strip()
            if "canonical" in rel and href:
                self.canonical_url = urljoin(self._base_url, href)
            return
        if tag == "base" and attributes.get("href"):
            self._base_url = urljoin(self._base_url, attributes["href"])
            return
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = True
            return
        if tag in _HEADINGS:
            self._flush_block()
            self._flush_heading()
            self._heading_level = _HEADINGS[tag]
            return
        if tag == "br":
            self._append_text(" ")
        elif tag in _BLOCK_TAGS or tag == "tr":
            self._flush_block()

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = False
        elif tag in _HEADINGS and self._heading_level is not None:
            self._flush_heading()
            self._heading_level = None
        elif tag in _BLOCK_TAGS or tag in {"div", "section", "article", "main"} or tag == "tr":
            self._flush_block()

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._heading_level is not None:
            self._heading_parts.append(data)
            return
        self._append_text(data)

    def close(self) -> None:
        super().close()
        self._flush_block()
        self._flush_heading()

    def _meta(self, attributes: dict[str, str]) -> None:
        key = (attributes.get("property") or attributes.get("name") or "").lower().strip()
        value = (attributes.get("content") or "").strip()
        if key and value and key not in self.meta:
            self.meta[key] = value

    def _append_text(self, data: str) -> None:
        self._block_parts.append(data)

    def _flush_block(self) -> None:
        text = " ".join("".join(self._block_parts).split())
        self._block_parts = []
        if text:
            self._blocks.append((self._section_level, self._section_title or "", text))

    def _flush_heading(self) -> None:
        title = " ".join("".join(self._heading_parts).split())
        self._heading_parts = []
        if not title:
            return
        self._flush_block()
        self._section_level = self._heading_level
        self._section_title = title

    def result(self) -> ExtractedPage:
        title = (
            self.meta.get("og:title")
            or self.meta.get("twitter:title")
            or " ".join("".join(self._title_parts).split())
            or self._first_heading()
        )
        sections: list[ExtractedSection] = []
        for level, heading, text in self._blocks:
            if (
                sections
                and sections[-1].title == (heading or title or "Body")
                and sections[-1].level == level
            ):
                previous = sections[-1]
                sections[-1] = ExtractedSection(
                    title=previous.title,
                    level=previous.level,
                    order=previous.order,
                    text=f"{previous.text}\n\n{text}",
                )
            else:
                sections.append(
                    ExtractedSection(
                        title=heading or title or "Body",
                        level=level,
                        order=len(sections),
                        text=text,
                    )
                )
        return ExtractedPage(
            title=title or None,
            description=self.meta.get("og:description") or self.meta.get("description"),
            site_name=self.meta.get("og:site_name"),
            author=self.meta.get("author")
            or self.meta.get("article:author")
            or self.meta.get("byl"),
            published_at=self.meta.get("article:published_time")
            or self.meta.get("date")
            or self.meta.get("dcterms.date"),
            canonical_url=self.canonical_url,
            language=self.language,
            sections=tuple(sections),
        )

    def _first_heading(self) -> str | None:
        for level, heading, _ in self._blocks:
            if level is not None and heading:
                return heading
        return None


def extract_page(html: str, *, base_url: str) -> ExtractedPage:
    """Extract readable sections and declarative metadata from one HTML page."""

    if not isinstance(html, str):
        raise TypeError("html must be a string")
    parser = _Extractor(base_url=base_url)
    parser.feed(html)
    parser.close()
    page = parser.result()
    word_count = sum(len(section.text.split()) for section in page.sections)
    if word_count < MIN_CONTENT_WORDS:
        raise EmptyContentError(
            "The page did not contain enough readable text; it may require JavaScript, "
            "authentication or a different extractor"
        )
    return page
