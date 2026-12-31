"""Common source adapter contract (ADR 0012).

Every ingestion source resolves a :class:`SourceRequest` into metadata and a
way to obtain the PDF: either an already-stored blob (upload) or a URL the
worker downloads in the fetch stage. Adapters may perform slow HTTP calls here
because they run inside the worker, never in the API request path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from app.ingest.http import HttpClient
from app.ingest.identifiers import IdentifierKind

SourceKind = Literal["upload", "url", "identifier"]


@dataclass(frozen=True, slots=True)
class SourceRequest:
    """What the worker needs to resolve one paper's ingestion source."""

    source: SourceKind
    value: str | None = None
    identifier_kind: IdentifierKind | None = None
    pdf_blob: str | None = None


@dataclass(frozen=True, slots=True)
class PaperMetadata:
    """Automatic metadata returned by a source adapter."""

    title: str | None = None
    venue: str | None = None
    year: int | None = None
    abstract: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None

    def has_metadata(self) -> bool:
        return any(
            value is not None
            for value in (
                self.title,
                self.venue,
                self.year,
                self.abstract,
                self.doi,
                self.arxiv_id,
                self.openalex_id,
            )
        )


@dataclass(frozen=True, slots=True)
class SourceResolution:
    """Resolved metadata plus the PDF location or existing blob key."""

    metadata: PaperMetadata
    pdf_url: str | None = None
    pdf_blob: str | None = None
    # Identifier records may legitimately have no open-access PDF. When no PDF
    # is available the worker finalizes the paper as ready with metadata only.
    pdf_optional: bool = False


class SourceAdapter(Protocol):
    """One source adapter behind the shared ingestion interface."""

    name: str

    def resolve(
        self,
        request: SourceRequest,
        *,
        http: HttpClient,
        max_metadata_bytes: int,
        timeout: float,
    ) -> SourceResolution: ...
