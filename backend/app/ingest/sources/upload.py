"""Upload source adapter: the PDF was streamed into the blob store at intake."""

from __future__ import annotations

from app.ingest.http import HttpClient
from app.ingest.sources.base import (
    PaperMetadata,
    SourceRequest,
    SourceResolution,
)
from app.workers.jobs import PermanentJobError


class UploadSourceAdapter:
    name = "upload"

    def resolve(
        self,
        request: SourceRequest,
        *,
        http: HttpClient,
        max_metadata_bytes: int,
        timeout: float,
    ) -> SourceResolution:
        del http, max_metadata_bytes, timeout
        if not request.pdf_blob:
            raise PermanentJobError("Uploaded paper has no stored PDF blob")
        return SourceResolution(
            metadata=PaperMetadata(),
            pdf_blob=request.pdf_blob,
            pdf_optional=False,
        )
