"""Parser-neutral section-kind inference and Markdown section splitting.

GROBID TEI headings and Mistral OCR Markdown headings both map into the
architecture's fixed section-kind vocabulary. This module keeps the heading
normalization independent of either parser format.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.ingest.parsing.models import ParsedSection, SectionKind

SECTION_KIND_PATTERNS: tuple[tuple[SectionKind, re.Pattern[str]], ...] = (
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
_ATX_HEADING = re.compile(r"^\s{0,3}(#{1,6})[ \t]+(.+?)[ \t]*$")
_CLOSING_HASHES = re.compile(r"[ \t]+#+[ \t]*$")
_FENCE = re.compile(r"^\s{0,3}(```+|~~~+)")

DEFAULT_PARAGRAPH_WINDOW_TOKENS = 500


def collapse_text(text: str) -> str:
    """Collapse all whitespace runs to single spaces."""

    return " ".join(text.split())


def infer_section_kind(title: str) -> SectionKind:
    """Map a section heading to the architecture section-kind vocabulary."""

    normalized = collapse_text(title).casefold()
    normalized = _SECTION_NUMBER_PREFIX.sub("", normalized)
    for kind, pattern in SECTION_KIND_PATTERNS:
        if pattern.search(normalized):
            return kind
    return "other"


@dataclass(frozen=True, slots=True)
class OcrPageMarkdown:
    """One OCR-returned page of Markdown in document order."""

    page: int
    markdown: str


@dataclass(frozen=True, slots=True)
class _MarkdownSection:
    title: str | None
    text: str


def _normalize_markdown_block(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    paragraphs: list[str] = []
    current: list[str] = []
    for line in lines:
        if line.strip():
            current.append(line)
        elif current:
            paragraphs.append("\n".join(current).strip())
            current = []
    if current:
        paragraphs.append("\n".join(current).strip())
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph)


def _split_page_by_headings(markdown: str) -> tuple[bool, list[_MarkdownSection]]:
    sections: list[_MarkdownSection] = []
    current_title: str | None = None
    current_lines: list[str] = []
    in_fence = False
    fence_marker = ""
    has_heading = False

    def flush() -> None:
        text = _normalize_markdown_block("\n".join(current_lines))
        if text:
            sections.append(_MarkdownSection(title=current_title, text=text))

    for line in markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        fence_match = _FENCE.match(line)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            current_lines.append(line)
            continue
        if not in_fence:
            heading_match = _ATX_HEADING.match(line)
            if heading_match:
                flush()
                has_heading = True
                heading = _CLOSING_HASHES.sub("", heading_match.group(2)).strip()
                current_title = collapse_text(heading) or None
                current_lines = []
                continue
        current_lines.append(line)
    flush()
    return has_heading, sections


def _paragraph_windows(markdown: str, *, window_tokens: int) -> list[str]:
    normalized = _normalize_markdown_block(markdown)
    if not normalized:
        return []
    paragraphs = [paragraph.strip() for paragraph in re.split(r"\n\s*\n", normalized) if paragraph]
    windows: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for paragraph in paragraphs:
        tokens = len(paragraph.split())
        if current and current_tokens + tokens > window_tokens:
            windows.append("\n\n".join(current))
            current = []
            current_tokens = 0
        current.append(paragraph)
        current_tokens += tokens
    if current:
        windows.append("\n\n".join(current))
    return windows


def markdown_pages_to_sections(
    pages: Sequence[OcrPageMarkdown],
    *,
    paragraph_window_tokens: int = DEFAULT_PARAGRAPH_WINDOW_TOKENS,
) -> tuple[ParsedSection, ...]:
    """Split OCR Markdown pages into ordered normalized sections.

    Headings become section boundaries; a page without headings falls back to
    paragraph windows. Pages without any text produce no sections.
    """

    if isinstance(paragraph_window_tokens, bool) or paragraph_window_tokens < 1:
        raise ValueError("paragraph_window_tokens must be a positive integer")
    collected: list[tuple[SectionKind, str, str]] = []
    for page in pages:
        has_headings, heading_sections = _split_page_by_headings(page.markdown)
        if has_headings:
            for section in heading_sections:
                title = section.title or f"Page {page.page}"
                collected.append((infer_section_kind(title), title, section.text))
            continue
        normalized = _normalize_markdown_block(page.markdown)
        if not normalized:
            continue
        windows = _paragraph_windows(page.markdown, window_tokens=paragraph_window_tokens)
        for index, window in enumerate(windows, start=1):
            title = f"Page {page.page}" if len(windows) == 1 else f"Page {page.page} ({index})"
            collected.append((infer_section_kind(title), title, window))
    return tuple(
        ParsedSection(kind=kind, title=title, order=order, text=text)
        for order, (kind, title, text) in enumerate(collected)
    )
