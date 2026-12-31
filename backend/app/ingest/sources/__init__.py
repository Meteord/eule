"""Source adapters for uploads, direct URLs and identifier resolution."""

from app.ingest.sources.arxiv import ArxivSourceAdapter
from app.ingest.sources.base import (
    PaperMetadata,
    SourceAdapter,
    SourceKind,
    SourceRequest,
    SourceResolution,
)
from app.ingest.sources.openalex import OpenAlexSourceAdapter
from app.ingest.sources.resolve import SourceResolver
from app.ingest.sources.upload import UploadSourceAdapter
from app.ingest.sources.url import UrlSourceAdapter

__all__ = [
    "ArxivSourceAdapter",
    "OpenAlexSourceAdapter",
    "PaperMetadata",
    "SourceAdapter",
    "SourceKind",
    "SourceRequest",
    "SourceResolution",
    "SourceResolver",
    "UploadSourceAdapter",
    "UrlSourceAdapter",
]
