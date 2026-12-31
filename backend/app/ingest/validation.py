"""Streaming PDF validation shared by uploads and URL downloads."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

PDF_SIGNATURE = b"%PDF-"
DEFAULT_UPLOAD_CHUNK_SIZE = 64 * 1024


class PdfValidationError(ValueError):
    """The stream is not a PDF (missing signature or invalid content)."""


class PdfTooLargeError(PdfValidationError):
    """The stream exceeds the configured maximum PDF size."""

    def __init__(self, *, max_bytes: int, observed_bytes: int | None = None) -> None:
        details = f"PDF exceeds maximum size of {max_bytes} bytes"
        if observed_bytes is not None:
            details += f" (received at least {observed_bytes} bytes)"
        super().__init__(details)
        self.max_bytes = max_bytes
        self.observed_bytes = observed_bytes


def validated_pdf_chunks(
    chunks: Iterable[bytes],
    *,
    max_bytes: int,
    allow_leading_whitespace: bool = True,
) -> Iterator[bytes]:
    """Yield PDF chunks after checking signature and maximum size.

    The first bytes are buffered only until the ``%PDF-`` signature can be
    checked; the rest of the stream is forwarded incrementally, so large PDFs
    are never loaded into memory. ``max_bytes`` is enforced on every chunk.
    """

    if (
        isinstance(max_bytes, bool)
        or not isinstance(max_bytes, int)
        or max_bytes < len(PDF_SIGNATURE)
    ):
        raise ValueError("max_bytes must be an integer at least as large as the PDF signature")
    total = 0
    pending = bytearray()
    signature_checked = False
    for chunk in chunks:
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise TypeError("PDF chunks must be bytes-like")
        if not chunk:
            continue
        data = bytes(chunk)
        total += len(data)
        if total > max_bytes:
            raise PdfTooLargeError(max_bytes=max_bytes, observed_bytes=total)
        if signature_checked:
            yield data
            continue
        pending.extend(data)
        if len(pending) < len(PDF_SIGNATURE):
            continue
        prefix = bytes(pending[: len(PDF_SIGNATURE)])
        if allow_leading_whitespace:
            stripped = bytes(pending).lstrip()
            if len(stripped) < len(PDF_SIGNATURE):
                if total >= max_bytes:
                    raise PdfValidationError("Stream does not start with a PDF signature")
                continue
            prefix = stripped[: len(PDF_SIGNATURE)]
        if prefix != PDF_SIGNATURE:
            raise PdfValidationError("Stream does not start with a PDF signature (%PDF-)")
        signature_checked = True
        yield bytes(pending)
        pending.clear()
    if not signature_checked:
        if len(bytes(pending).lstrip()) < len(PDF_SIGNATURE):
            raise PdfValidationError("Stream is too short to be a PDF")
        raise PdfValidationError("Stream does not start with a PDF signature (%PDF-)")
