"""Streaming PDF downloader with content-type, signature and size checks."""

from __future__ import annotations

from collections.abc import Iterator

from app.ingest.http import (
    HttpClient,
    check_http_status,
    get_header,
    validate_http_url,
)
from app.ingest.validation import (
    PdfTooLargeError,
    PdfValidationError,
    validated_pdf_chunks,
)
from app.storage.blobs import BlobStore
from app.workers.jobs import PermanentJobError, TransientJobError

PDF_CONTENT_TYPES = frozenset({"application/pdf", "application/x-pdf"})


class PdfDownloader:
    """Download a PDF URL into the configured content-addressed blob store."""

    def __init__(
        self,
        *,
        blob_store: BlobStore,
        http: HttpClient,
        max_pdf_bytes: int,
        timeout: float,
        chunk_size: int = 64 * 1024,
    ) -> None:
        if max_pdf_bytes < 1:
            raise ValueError("max_pdf_bytes must be positive")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        self._blob_store = blob_store
        self._http = http
        self._max_pdf_bytes = max_pdf_bytes
        self._timeout = timeout
        self._chunk_size = chunk_size

    def download(self, url: str) -> str:
        try:
            validated_url = validate_http_url(url)
        except ValueError as exc:
            raise PermanentJobError(str(exc)) from exc
        response = self._http.open(
            validated_url,
            headers={"Accept": "application/pdf"},
            timeout=self._timeout,
        )
        try:
            check_http_status(response.status_code, response.final_url or validated_url)
            final_url = response.final_url or validated_url
            try:
                validate_http_url(final_url)
            except ValueError as exc:
                raise PermanentJobError(str(exc)) from exc
            content_type = get_header(response.headers, "content-type")
            media_type = content_type.split(";", 1)[0].strip().lower() if content_type else ""
            if media_type not in PDF_CONTENT_TYPES:
                raise PermanentJobError(
                    f"Downloaded response is not a PDF (content-type: {media_type or 'missing'})"
                )
            content_length = get_header(response.headers, "content-length")
            if content_length is not None:
                try:
                    declared = int(content_length.strip())
                except ValueError:
                    declared = None
                if declared is not None and declared > self._max_pdf_bytes:
                    raise PermanentJobError(
                        f"PDF exceeds maximum size of {self._max_pdf_bytes} bytes"
                    )
            try:
                chunks = validated_pdf_chunks(
                    response.iter_chunks(self._chunk_size),
                    max_bytes=self._max_pdf_bytes,
                )
                return self._blob_store.put_stream(self._validated_iter(chunks))
            except PdfTooLargeError as exc:
                raise PermanentJobError(str(exc)) from exc
            except PdfValidationError as exc:
                raise PermanentJobError(str(exc)) from exc
            except (TimeoutError, ConnectionError) as exc:
                raise TransientJobError(f"Failed to download PDF: {exc}") from exc
        finally:
            response.close()

    def _validated_iter(self, chunks: Iterator[bytes]) -> Iterator[bytes]:
        # BlobStore.put_stream consumes the iterable once; this wrapper keeps
        # the exhaustive iterator local and lets validation errors propagate
        # before any final blob is committed.
        yield from chunks
