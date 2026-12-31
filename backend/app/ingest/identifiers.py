"""Identifier parsing for ingestion requests using the paper identity rules."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.graph.papers import normalize_arxiv_id, normalize_doi, normalize_openalex_id

IdentifierKind = Literal["doi", "arxiv_id", "openalex_id"]

_DOI_PATTERN = re.compile(r"^10\.\d{4,9}/\S+$")
_ARXIV_NEW_PATTERN = re.compile(r"^\d{4}\.\d{4,5}$")
_ARXIV_OLD_PATTERN = re.compile(r"^[a-z]+(-[a-z]+)?(\.[a-z]{2})?/\d{7}$")
_OPENALEX_PATTERN = re.compile(r"^W\d+$")


class InvalidIdentifierError(ValueError):
    """Raised when an identifier cannot be classified as DOI, arXiv or OpenAlex."""


@dataclass(frozen=True, slots=True)
class ParsedIdentifier:
    kind: IdentifierKind
    value: str


def parse_identifier(raw: str) -> ParsedIdentifier:
    """Classify and normalize a DOI, arXiv or OpenAlex identifier.

    Normalization delegates to the existing paper identity helpers so API
    intake and repository upserts agree on canonical values.
    """

    if not isinstance(raw, str):
        raise InvalidIdentifierError("Identifier must be a string")
    text = raw.strip()
    if not text:
        raise InvalidIdentifierError("Identifier must not be blank")
    lowered = text.lower()

    doi_candidate = normalize_doi(text)
    looks_like_doi = (
        lowered.startswith("doi:")
        or lowered.startswith("https://doi.org/")
        or lowered.startswith("http://doi.org/")
        or lowered.startswith("https://dx.doi.org/")
        or lowered.startswith("http://dx.doi.org/")
        or lowered.startswith("10.")
    )
    if looks_like_doi and doi_candidate is not None and _DOI_PATTERN.fullmatch(doi_candidate):
        return ParsedIdentifier(kind="doi", value=doi_candidate)

    arxiv_candidate = normalize_arxiv_id(text)
    looks_like_arxiv = (
        lowered.startswith("arxiv:")
        or "arxiv.org/" in lowered
        or _ARXIV_NEW_PATTERN.fullmatch(arxiv_candidate or "")
        or _ARXIV_OLD_PATTERN.fullmatch(arxiv_candidate or "")
    )
    if (
        looks_like_arxiv
        and arxiv_candidate is not None
        and (
            _ARXIV_NEW_PATTERN.fullmatch(arxiv_candidate)
            or _ARXIV_OLD_PATTERN.fullmatch(arxiv_candidate)
        )
    ):
        return ParsedIdentifier(kind="arxiv_id", value=arxiv_candidate)

    openalex_candidate = normalize_openalex_id(text)
    looks_like_openalex = (
        lowered.startswith("openalex:")
        or "openalex.org/" in lowered
        or (openalex_candidate is not None and _OPENALEX_PATTERN.fullmatch(openalex_candidate))
    )
    if looks_like_openalex and openalex_candidate is not None:
        return ParsedIdentifier(kind="openalex_id", value=openalex_candidate)

    raise InvalidIdentifierError("Identifier must be a DOI, arXiv ID or OpenAlex work ID")
