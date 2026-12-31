"""Structure-aware section chunking with section-relative character spans.

Chunks stay within one section, prefer sentence and paragraph boundaries and
carry a configurable token target and overlap. Stored chunk text is a clean
slice of the normalized section text (no title/section-path embedding prefix);
``char_start`` and ``char_end`` are zero-based, end-exclusive offsets into that
normalized text. Sections are normalized by collapsing whitespace inside
paragraphs and separating paragraphs with ``\\n\\n`` so spans can reconstruct a
section exactly without duplicating overlap.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.config import DEFAULT_CHUNK_OVERLAP_TOKENS, DEFAULT_CHUNK_TARGET_TOKENS
from app.graph.structure import ChunkInput

_TOKEN_PATTERN = re.compile(r"\S+")
_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n+")
_TRAILING_SENTENCE_PUNCTUATION = "\"')]}\u00bb\u201d\u2019"


@dataclass(frozen=True, slots=True)
class _Token:
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    """Token target and overlap for structure-aware section chunking."""

    target_tokens: int = DEFAULT_CHUNK_TARGET_TOKENS
    overlap_tokens: int = DEFAULT_CHUNK_OVERLAP_TOKENS

    def __post_init__(self) -> None:
        if (
            isinstance(self.target_tokens, bool)
            or not isinstance(self.target_tokens, int)
            or self.target_tokens < 1
        ):
            raise ValueError("target_tokens must be a positive integer")
        if (
            isinstance(self.overlap_tokens, bool)
            or not isinstance(self.overlap_tokens, int)
            or self.overlap_tokens < 0
        ):
            raise ValueError("overlap_tokens must be a non-negative integer")
        if self.overlap_tokens >= self.target_tokens:
            raise ValueError("overlap_tokens must be less than target_tokens")


DEFAULT_CHUNKING_CONFIG = ChunkingConfig()


def normalize_section_text(text: str) -> str:
    """Normalize section text for chunking and span indexing.

    Line endings are normalized, whitespace inside each paragraph collapses to
    single spaces and paragraphs are separated by ``\\n\\n``. Leading and
    trailing blank space is removed.
    """

    if not isinstance(text, str):
        raise TypeError("section text must be a string")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs: list[str] = []
    for block in _PARAGRAPH_BREAK.split(normalized):
        collapsed = " ".join(block.split())
        if collapsed:
            paragraphs.append(collapsed)
    return "\n\n".join(paragraphs)


def _tokenize(canonical: str) -> tuple[_Token, ...]:
    return tuple(_Token(match.start(), match.end()) for match in _TOKEN_PATTERN.finditer(canonical))


def _ends_sentence(token_text: str) -> bool:
    stripped = token_text.rstrip(_TRAILING_SENTENCE_PUNCTUATION)
    return stripped.endswith((".", "!", "?"))


def _build_units(
    canonical: str,
    tokens: Sequence[_Token],
    target_tokens: int,
) -> list[tuple[int, int]]:
    """Group tokens into sentence/paragraph units, splitting oversized units."""

    if not tokens:
        return []
    sentence_units: list[tuple[int, int]] = []
    unit_start = 0
    for index in range(len(tokens) - 1):
        token = tokens[index]
        next_token = tokens[index + 1]
        separator = canonical[token.end : next_token.start]
        paragraph_break = "\n" in separator
        sentence_break = _ends_sentence(canonical[token.start : token.end])
        if paragraph_break or sentence_break:
            sentence_units.append((unit_start, index + 1))
            unit_start = index + 1
    sentence_units.append((unit_start, len(tokens)))

    units: list[tuple[int, int]] = []
    for start, end in sentence_units:
        length = end - start
        if length <= target_tokens:
            units.append((start, end))
            continue
        piece_count = (length + target_tokens - 1) // target_tokens
        base_size, remainder = divmod(length, piece_count)
        piece_start = start
        for piece_index in range(piece_count):
            piece_size = base_size + (1 if piece_index < remainder else 0)
            piece_end = piece_start + piece_size
            units.append((piece_start, piece_end))
            piece_start = piece_end
    return units


def chunk_section_text(
    text: str,
    *,
    config: ChunkingConfig | None = None,
) -> tuple[ChunkInput, ...]:
    """Split one section's text into ordered chunks without crossing its bounds."""

    chunking = config or DEFAULT_CHUNKING_CONFIG
    canonical = normalize_section_text(text)
    tokens = _tokenize(canonical)
    if not tokens:
        return ()

    units = _build_units(canonical, tokens, chunking.target_tokens)
    chunk_ranges: list[tuple[int, int, int]] = []
    cursor = 0
    unit_index = 0
    while cursor < len(tokens):
        start_cursor = cursor
        is_first = not chunk_ranges
        new_token_budget = (
            chunking.target_tokens if is_first else chunking.target_tokens - chunking.overlap_tokens
        )
        unit_start, unit_end = units[unit_index]
        if unit_start != cursor:
            raise ValueError("chunk units are not contiguous")
        new_end = unit_end
        unit_index += 1
        while unit_index < len(units) and units[unit_index][0] == new_end:
            candidate_end = units[unit_index][1]
            if candidate_end - start_cursor <= new_token_budget:
                new_end = candidate_end
                unit_index += 1
            else:
                break

        new_tokens = new_end - start_cursor
        if is_first:
            overlap_actual = 0
            chunk_start = start_cursor
        else:
            previous_start, previous_end, _ = chunk_ranges[-1]
            overlap_actual = min(
                chunking.overlap_tokens,
                previous_end - previous_start,
                chunking.target_tokens - new_tokens,
            )
            overlap_actual = max(0, overlap_actual)
            chunk_start = start_cursor - overlap_actual
        chunk_ranges.append((chunk_start, new_end, new_tokens))
        cursor = new_end

    # Merge a trailing fragment smaller than 20% of the target into its predecessor.
    min_trailing_tokens = max(1, chunking.target_tokens // 5)
    if len(chunk_ranges) >= 2 and chunk_ranges[-1][2] < min_trailing_tokens:
        previous_start = chunk_ranges[-2][0]
        last_end = chunk_ranges[-1][1]
        chunk_ranges[-2] = (previous_start, last_end, last_end - previous_start)
        chunk_ranges.pop()

    chunks: list[ChunkInput] = []
    for order, (start_token, end_token, _) in enumerate(chunk_ranges):
        char_start = tokens[start_token].start
        char_end = tokens[end_token - 1].end
        chunks.append(
            ChunkInput(
                text=canonical[char_start:char_end],
                order=order,
                token_count=end_token - start_token,
                char_start=char_start,
                char_end=char_end,
            )
        )
    return tuple(chunks)


def reconstruct_section_text(chunks: Sequence[ChunkInput]) -> str:
    """Reconstruct normalized section text from spanned chunks once, deduplicating overlap.

    Chunk spans are expected to come from :func:`chunk_section_text`; when two
    non-overlapping spans are separated by normalized whitespace, a one-character
    gap is a space and a two-character gap is a paragraph break.
    """

    ordered = sorted(chunks, key=lambda chunk: chunk.order)
    if not ordered:
        return ""
    result = ""
    covered_end = 0
    for chunk in ordered:
        if chunk.char_start < 0 or chunk.char_end <= chunk.char_start:
            raise ValueError("chunk has an invalid character span")
        if chunk.char_end - chunk.char_start != len(chunk.text):
            raise ValueError("chunk text length does not match its character span")
        if chunk.char_start > covered_end:
            gap = chunk.char_start - covered_end
            if gap == 1:
                result += " "
            elif gap == 2:
                result += "\n\n"
            else:
                raise ValueError("chunk spans leave an unsupported whitespace gap")
        if chunk.char_end <= covered_end:
            if chunk.text != result[chunk.char_start : chunk.char_end]:
                raise ValueError("overlapping chunk text does not match earlier chunks")
            continue
        overlap = covered_end - chunk.char_start if chunk.char_start < covered_end else 0
        if overlap > len(chunk.text):
            raise ValueError("overlap exceeds chunk text length")
        if overlap and chunk.text[:overlap] != result[chunk.char_start : covered_end]:
            raise ValueError("overlapping chunk text does not match earlier chunks")
        result += chunk.text[overlap:]
        covered_end = chunk.char_end
        if len(result) != covered_end:
            raise ValueError("chunk spans are not contiguous with the reconstructed text")
    return result
