"""Direct URL source adapter: resolves to a PDF download location."""

from __future__ import annotations

from app.ingest.http import HttpClient, validate_http_url
from app.ingest.sources.base import (
    PaperMetadata,
    SourceRequest,
    SourceResolution,
)
from app.workers.jobs import PermanentJobError


class UrlSourceAdapter:
    name = "url"

    def resolve(
        self,
        request: SourceRequest,
        *,
        http: HttpClient,
        max_metadata_bytes: int,
        timeout: float,
    ) -> SourceResolution:
        del http, max_metadata_bytes, timeout
        if not request.value:
            raise PermanentJobError("URL ingestion request has no URL")
        try:
            url = validate_http_url(request.value)
        except ValueError as exc:
            raise PermanentJobError(str(exc)) from exc
        return SourceResolution(
            metadata=PaperMetadata(),
            pdf_url=url,
            pdf_optional=False,
        )
