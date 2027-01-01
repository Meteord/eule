"""Resolve a Paper's persisted intake source to an adapter and request."""

from __future__ import annotations

from dataclasses import dataclass

from app.graph.papers import PaperRecord, PendingSource
from app.ingest.http import HttpClient, validate_http_url
from app.ingest.sources.arxiv import ArxivSourceAdapter
from app.ingest.sources.base import (
    SourceAdapter,
    SourceRequest,
    SourceResolution,
)
from app.ingest.sources.openalex import OpenAlexSourceAdapter
from app.ingest.sources.upload import UploadSourceAdapter
from app.ingest.sources.url import UrlSourceAdapter
from app.workers.jobs import PermanentJobError

SOURCE_URL_EXTERNAL_ID = "source_url"


@dataclass(frozen=True, slots=True)
class ResolvedSource:
    adapter: SourceAdapter
    request: SourceRequest


class SourceResolver:
    """Routes a persisted paper to the upload, URL, OpenAlex or arXiv adapter."""

    def __init__(
        self,
        *,
        upload: SourceAdapter | None = None,
        url: SourceAdapter | None = None,
        openalex: SourceAdapter | None = None,
        arxiv: SourceAdapter | None = None,
    ) -> None:
        self._upload = upload or UploadSourceAdapter()
        self._url = url or UrlSourceAdapter()
        self._openalex = openalex or OpenAlexSourceAdapter()
        self._arxiv = arxiv or ArxivSourceAdapter()

    def for_pending_source(self, pending_source: PendingSource) -> ResolvedSource:
        if pending_source.source == "upload":
            return ResolvedSource(
                adapter=self._upload,
                request=SourceRequest(
                    source="upload",
                    pdf_blob=pending_source.pdf_blob,
                ),
            )
        if pending_source.source == "url":
            if not isinstance(pending_source.value, str) or not pending_source.value.strip():
                raise PermanentJobError("Pending URL source is missing its URL")
            try:
                normalized_url = validate_http_url(pending_source.value)
            except ValueError as exc:
                raise PermanentJobError(str(exc)) from exc
            return ResolvedSource(
                adapter=self._url,
                request=SourceRequest(source="url", value=normalized_url),
            )
        kind = pending_source.identifier_kind
        value = pending_source.value
        if kind not in ("doi", "arxiv_id", "openalex_id") or not value:
            raise PermanentJobError("Pending identifier source is incomplete")
        adapter = self._arxiv if kind == "arxiv_id" else self._openalex
        return ResolvedSource(
            adapter=adapter,
            request=SourceRequest(
                source="identifier",
                identifier_kind=kind,
                value=value,
            ),
        )

    def for_paper(self, paper: PaperRecord) -> ResolvedSource:
        if paper.pending_source is not None:
            return self.for_pending_source(paper.pending_source)
        source_url = paper.external_ids.get(SOURCE_URL_EXTERNAL_ID)
        if paper.source == "upload":
            return ResolvedSource(
                adapter=self._upload,
                request=SourceRequest(
                    source="upload",
                    pdf_blob=paper.pdf_blob,
                ),
            )
        if paper.source == "url":
            if not isinstance(source_url, str) or not source_url.strip():
                raise PermanentJobError("URL paper is missing its source URL")
            try:
                normalized_url = validate_http_url(source_url)
            except ValueError as exc:
                raise PermanentJobError(str(exc)) from exc
            return ResolvedSource(
                adapter=self._url,
                request=SourceRequest(source="url", value=normalized_url),
            )
        if paper.source == "identifier" or paper.source is None:
            if paper.doi:
                return ResolvedSource(
                    adapter=self._openalex,
                    request=SourceRequest(
                        source="identifier",
                        identifier_kind="doi",
                        value=paper.doi,
                    ),
                )
            if paper.arxiv_id:
                return ResolvedSource(
                    adapter=self._arxiv,
                    request=SourceRequest(
                        source="identifier",
                        identifier_kind="arxiv_id",
                        value=paper.arxiv_id,
                    ),
                )
            if paper.openalex_id:
                return ResolvedSource(
                    adapter=self._openalex,
                    request=SourceRequest(
                        source="identifier",
                        identifier_kind="openalex_id",
                        value=paper.openalex_id,
                    ),
                )
            if paper.pdf_blob and paper.source is None:
                return ResolvedSource(
                    adapter=self._upload,
                    request=SourceRequest(source="upload", pdf_blob=paper.pdf_blob),
                )
            if isinstance(source_url, str) and source_url.strip():
                try:
                    normalized_url = validate_http_url(source_url)
                except ValueError as exc:
                    raise PermanentJobError(str(exc)) from exc
                return ResolvedSource(
                    adapter=self._url,
                    request=SourceRequest(source="url", value=normalized_url),
                )
            raise PermanentJobError("Paper has no ingestion source or identifier")
        raise PermanentJobError(f"Unsupported ingestion source: {paper.source}")

    def resolve(
        self,
        paper: PaperRecord,
        *,
        http: HttpClient,
        max_metadata_bytes: int,
        timeout: float,
    ) -> SourceResolution:
        resolved = self.for_paper(paper)
        return resolved.adapter.resolve(
            resolved.request,
            http=http,
            max_metadata_bytes=max_metadata_bytes,
            timeout=timeout,
        )
