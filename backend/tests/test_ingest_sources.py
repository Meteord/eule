from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.ingest.download import PdfDownloader
from app.ingest.http import StaticHttpResponse, validate_http_url
from app.ingest.identifiers import InvalidIdentifierError, parse_identifier
from app.ingest.sources import (
    ArxivSourceAdapter,
    OpenAlexSourceAdapter,
    SourceRequest,
    UploadSourceAdapter,
    UrlSourceAdapter,
)
from app.ingest.sources.openalex import reconstruct_abstract
from app.ingest.validation import PdfTooLargeError, PdfValidationError, validated_pdf_chunks
from app.storage import FilesystemBlobStore
from app.workers.jobs import (
    JobService,
    JobStore,
    PermanentJobError,
    TransientJobError,
)
from tests.ingest_fakes import FakeHttpClient, FakeHttpResponse

PDF_BYTES = b"%PDF-1.4\n" + b"x" * 200 + b"\n%%EOF\n"
OPENALEX_PDF_URL = "https://oa.example.org/paper.pdf"
OPENALEX_PAYLOAD: dict[str, Any] = {
    "id": "https://openalex.org/W2741809807",
    "doi": "https://doi.org/10.1000/ABC",
    "display_name": "Worker Paper Title",
    "publication_year": 2024,
    "primary_location": {"source": {"display_name": "Journal of Tests"}},
    "abstract_inverted_index": {
        "An": [0],
        "abstract": [1],
        "about": [2],
        "eule": [3],
    },
    "best_oa_location": {"pdf_url": OPENALEX_PDF_URL},
    "locations": [{"pdf_url": OPENALEX_PDF_URL}],
}
ARXIV_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2101.00001v2</id>
    <published>2021-01-01T00:00:00Z</published>
    <title>Arxiv Paper Title</title>
    <summary>Arxiv abstract text.</summary>
    <arxiv:journal_ref>Journal of arXiv</arxiv:journal_ref>
    <arxiv:doi>10.1000/ARXIV</arxiv:doi>
    <link title="pdf" href="https://arxiv.org/pdf/2101.00001v2" type="application/pdf"/>
  </entry>
</feed>
"""


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 4, 1, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        from datetime import timedelta

        self.now = self.now + timedelta(seconds=seconds)


class FakeScheduler:
    def __init__(self) -> None:
        self.calls: list[tuple[str, datetime | None]] = []

    def schedule(self, job_id: str, *, eta: datetime | None = None) -> None:
        self.calls.append((job_id, eta))


def _service(tmp_path: Path) -> tuple[JobService, FakeScheduler, FakeClock]:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = JobService(
        JobStore(tmp_path / "queue.db"),
        scheduler,
        max_attempts=3,
        retry_base_delay_seconds=10.0,
        retry_max_delay_seconds=60.0,
        clock=clock,
    )
    return service, scheduler, clock


@pytest.mark.parametrize(
    ("raw", "kind", "value"),
    [
        ("https://doi.org/10.1000/ABC", "doi", "10.1000/abc"),
        ("doi: 10.1000/AbC ", "doi", "10.1000/abc"),
        ("arXiv:2101.00001v2", "arxiv_id", "2101.00001"),
        ("https://arxiv.org/abs/2101.00001.pdf", "arxiv_id", "2101.00001"),
        ("hep-th/9901001v1", "arxiv_id", "hep-th/9901001"),
        ("https://openalex.org/W2741809807", "openalex_id", "W2741809807"),
        ("openalex:w2741809807", "openalex_id", "W2741809807"),
    ],
)
def test_parse_identifier_normalizes_with_existing_rules(raw: str, kind: str, value: str) -> None:
    parsed = parse_identifier(raw)
    assert parsed.kind == kind
    assert parsed.value == value


@pytest.mark.parametrize("raw", ["", "   ", "not-an-id", "10.12/x"])
def test_parse_identifier_rejects_invalid_values(raw: str) -> None:
    with pytest.raises(InvalidIdentifierError):
        parse_identifier(raw)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/paper.pdf",
        "http://example.org:8000/paper.pdf?download=1",
    ],
)
def test_validate_http_url_accepts_http_and_https(url: str) -> None:
    assert validate_http_url(f"  {url}  ") == url


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.org/paper.pdf",
        "javascript:alert(1)",
        "file:///tmp/paper.pdf",
        "https://user:pass@example.org/paper.pdf",  # pragma: allowlist secret
        "https://example.org/with space.pdf",
        "//example.org/paper.pdf",
    ],
)
def test_validate_http_url_rejects_unsafe_values(url: str) -> None:
    with pytest.raises(ValueError):
        validate_http_url(url)


def test_openalex_adapter_resolves_metadata_and_open_access_pdf() -> None:
    client = FakeHttpClient(
        {
            "https://api.openalex.org/works/doi:10.1000/abc": FakeHttpResponse(
                headers={"content-type": "application/json"},
                body=json.dumps(OPENALEX_PAYLOAD).encode(),
            )
        }
    )

    resolution = OpenAlexSourceAdapter().resolve(
        SourceRequest(source="identifier", identifier_kind="doi", value="10.1000/abc"),
        http=client,
        max_metadata_bytes=1024 * 1024,
        timeout=5.0,
    )

    assert resolution.metadata.title == "Worker Paper Title"
    assert resolution.metadata.venue == "Journal of Tests"
    assert resolution.metadata.year == 2024
    assert resolution.metadata.abstract == "An abstract about eule"
    assert resolution.metadata.doi == "10.1000/abc"
    assert resolution.metadata.openalex_id == "W2741809807"
    assert resolution.pdf_url == OPENALEX_PDF_URL
    assert resolution.pdf_optional is True


def test_openalex_adapter_handles_missing_open_access_pdf() -> None:
    payload: dict[str, Any] = dict(OPENALEX_PAYLOAD)
    payload["best_oa_location"] = {"pdf_url": None}
    payload["locations"] = [{"pdf_url": "ftp://invalid.example.org/paper.pdf"}]
    payload.pop("open_access", None)
    client = FakeHttpClient(
        {
            "https://api.openalex.org/works/W2741809807": FakeHttpResponse(
                headers={"content-type": "application/json"},
                body=json.dumps(payload).encode(),
            )
        }
    )

    resolution = OpenAlexSourceAdapter().resolve(
        SourceRequest(
            source="identifier",
            identifier_kind="openalex_id",
            value="W2741809807",
        ),
        http=client,
        max_metadata_bytes=1024 * 1024,
        timeout=5.0,
    )

    assert resolution.metadata.title == "Worker Paper Title"
    assert resolution.pdf_url is None
    assert resolution.pdf_optional is True


def test_openalex_adapter_error_mapping() -> None:
    url = "https://api.openalex.org/works/W1"
    client = FakeHttpClient({url: FakeHttpResponse(status_code=404)})
    with pytest.raises(PermanentJobError, match="HTTP 404"):
        OpenAlexSourceAdapter().resolve(
            SourceRequest(source="identifier", identifier_kind="openalex_id", value="W1"),
            http=client,
            max_metadata_bytes=1024,
            timeout=5.0,
        )

    client = FakeHttpClient({url: FakeHttpResponse(status_code=503)})
    with pytest.raises(TransientJobError, match="HTTP 503"):
        OpenAlexSourceAdapter().resolve(
            SourceRequest(source="identifier", identifier_kind="openalex_id", value="W1"),
            http=client,
            max_metadata_bytes=1024,
            timeout=5.0,
        )


def test_reconstruct_abstract_orders_words_by_position() -> None:
    assert reconstruct_abstract({"world": [1], "hello": [0]}) == "hello world"
    assert reconstruct_abstract(None) is None
    assert reconstruct_abstract({}) is None


def test_arxiv_adapter_resolves_metadata_and_pdf_link() -> None:
    url = "https://export.arxiv.org/api/query?id_list=2101.00001"
    client = FakeHttpClient(
        {
            url: FakeHttpResponse(
                headers={"content-type": "application/atom+xml"},
                body=ARXIV_XML,
            )
        }
    )

    resolution = ArxivSourceAdapter().resolve(
        SourceRequest(
            source="identifier",
            identifier_kind="arxiv_id",
            value="2101.00001",
        ),
        http=client,
        max_metadata_bytes=1024 * 1024,
        timeout=5.0,
    )

    assert resolution.metadata.title == "Arxiv Paper Title"
    assert resolution.metadata.abstract == "Arxiv abstract text."
    assert resolution.metadata.venue == "Journal of arXiv"
    assert resolution.metadata.year == 2021
    assert resolution.metadata.arxiv_id == "2101.00001"
    assert resolution.metadata.doi == "10.1000/arxiv"
    assert resolution.pdf_url == "https://arxiv.org/pdf/2101.00001v2"
    assert resolution.pdf_optional is False


def test_arxiv_adapter_falls_back_to_constructed_pdf_url() -> None:
    xml_without_link = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2101.00001</id>
    <title>No Link</title>
    <summary>Abstract</summary>
  </entry>
</feed>
"""
    url = "https://export.arxiv.org/api/query?id_list=2101.00001"
    client = FakeHttpClient(
        {
            url: FakeHttpResponse(
                headers={"content-type": "application/atom+xml"},
                body=xml_without_link,
            )
        }
    )
    resolution = ArxivSourceAdapter().resolve(
        SourceRequest(source="identifier", identifier_kind="arxiv_id", value="2101.00001"),
        http=client,
        max_metadata_bytes=1024,
        timeout=5.0,
    )
    assert resolution.pdf_url == "https://arxiv.org/pdf/2101.00001.pdf"


def test_arxiv_adapter_missing_and_invalid_records_are_permanent_errors() -> None:
    url = "https://export.arxiv.org/api/query?id_list=2101.00001"
    empty_feed = b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    for response in (
        FakeHttpResponse(headers={"content-type": "application/atom+xml"}, body=empty_feed),
        FakeHttpResponse(headers={"content-type": "application/atom+xml"}, body=b"<broken"),
    ):
        client = FakeHttpClient({url: response})
        with pytest.raises(PermanentJobError):
            ArxivSourceAdapter().resolve(
                SourceRequest(
                    source="identifier",
                    identifier_kind="arxiv_id",
                    value="2101.00001",
                ),
                http=client,
                max_metadata_bytes=1024,
                timeout=5.0,
            )


def test_upload_and_url_adapters_behave_as_scoped() -> None:
    client = FakeHttpClient()
    upload = UploadSourceAdapter().resolve(
        SourceRequest(source="upload", pdf_blob="a" * 64),
        http=client,
        max_metadata_bytes=1024,
        timeout=5.0,
    )
    assert upload.pdf_blob == "a" * 64
    assert upload.pdf_url is None
    assert client.calls == []

    url = UrlSourceAdapter().resolve(
        SourceRequest(source="url", value="https://example.org/paper.pdf"),
        http=client,
        max_metadata_bytes=1024,
        timeout=5.0,
    )
    assert url.pdf_url == "https://example.org/paper.pdf"
    assert url.pdf_optional is False
    assert client.calls == []

    with pytest.raises(PermanentJobError):
        UploadSourceAdapter().resolve(
            SourceRequest(source="upload"),
            http=client,
            max_metadata_bytes=1024,
            timeout=5.0,
        )
    with pytest.raises(PermanentJobError):
        UrlSourceAdapter().resolve(
            SourceRequest(source="url", value="file:///etc/passwd"),
            http=client,
            max_metadata_bytes=1024,
            timeout=5.0,
        )


def test_validated_pdf_chunks_checks_signature_and_size_incrementally() -> None:
    chunks = list(validated_pdf_chunks([b"%PD", b"F-1.4\n", b"rest"], max_bytes=13))
    assert b"".join(chunks) == b"%PDF-1.4\nrest"

    with pytest.raises(PdfValidationError):
        list(validated_pdf_chunks([b"<html>", b"rest"], max_bytes=100))
    with pytest.raises(PdfValidationError):
        list(validated_pdf_chunks([b"%PD"], max_bytes=100))
    with pytest.raises(PdfTooLargeError):
        list(validated_pdf_chunks([b"%PDF-", b"x" * 20], max_bytes=10))


def test_pdf_downloader_streams_into_blob_store(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    client = FakeHttpClient(
        {
            "https://example.org/paper.pdf": FakeHttpResponse(
                headers={"Content-Type": "application/pdf; charset=binary"},
                final_url="https://example.org/paper.pdf",
                chunks=[b"%PDF-1.4\n", b"part-2", b"part-3"],
            )
        }
    )
    downloader = PdfDownloader(
        blob_store=store,
        http=client,
        max_pdf_bytes=1024,
        timeout=5.0,
        chunk_size=4,
    )

    key = downloader.download("https://example.org/paper.pdf")

    assert store.read_bytes(key) == b"%PDF-1.4\npart-2part-3"
    response = client.responses["https://example.org/paper.pdf"]
    assert response.iterated is True
    assert response.closed is True
    assert client.calls[0][1] == {"Accept": "application/pdf"}


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (
            FakeHttpResponse(
                headers={"content-type": "text/html"},
                body=b"%PDF-1.4\n",
                final_url="https://example.org/paper.pdf",
            ),
            "content-type",
        ),
        (
            FakeHttpResponse(
                headers={"content-type": "application/pdf"},
                body=b"<html>not pdf</html>",
                final_url="https://example.org/paper.pdf",
            ),
            "PDF signature",
        ),
        (
            FakeHttpResponse(
                headers={
                    "content-type": "application/pdf",
                    "content-length": "10000",
                },
                body=b"%PDF-1.4\n",
                final_url="https://example.org/paper.pdf",
            ),
            "maximum size",
        ),
    ],
)
def test_pdf_downloader_rejects_non_pdf_and_oversized_responses(
    response: FakeHttpResponse,
    message: str,
    tmp_path: Path,
) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    client = FakeHttpClient({"https://example.org/paper.pdf": response})
    downloader = PdfDownloader(
        blob_store=store,
        http=client,
        max_pdf_bytes=50,
        timeout=5.0,
    )

    with pytest.raises(PermanentJobError, match=message):
        downloader.download("https://example.org/paper.pdf")
    stored_files = [path for path in (tmp_path / "blobs").rglob("*") if path.is_file()]
    assert stored_files == []
    assert response.closed is True


def test_pdf_downloader_enforces_max_size_while_streaming(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    response = FakeHttpResponse(
        headers={"content-type": "application/pdf"},
        final_url="https://example.org/paper.pdf",
        chunks=[b"%PDF-1.4\n", b"x" * 100],
    )
    client = FakeHttpClient({"https://example.org/paper.pdf": response})
    downloader = PdfDownloader(
        blob_store=store,
        http=client,
        max_pdf_bytes=20,
        timeout=5.0,
    )

    with pytest.raises(PermanentJobError, match="maximum size"):
        downloader.download("https://example.org/paper.pdf")
    assert not any(path.is_file() for path in (tmp_path / "blobs").rglob("*"))


def test_pdf_downloader_status_and_transport_classification(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")

    client = FakeHttpClient({"https://example.org/a.pdf": FakeHttpResponse(status_code=404)})
    with pytest.raises(PermanentJobError, match="HTTP 404"):
        PdfDownloader(blob_store=store, http=client, max_pdf_bytes=100, timeout=5.0).download(
            "https://example.org/a.pdf"
        )

    client = FakeHttpClient({"https://example.org/a.pdf": FakeHttpResponse(status_code=503)})
    with pytest.raises(TransientJobError, match="HTTP 503"):
        PdfDownloader(blob_store=store, http=client, max_pdf_bytes=100, timeout=5.0).download(
            "https://example.org/a.pdf"
        )

    client = FakeHttpClient(
        {
            "https://example.org/a.pdf": FakeHttpResponse(
                headers={"content-type": "application/pdf"},
                error_on_read=TimeoutError("slow"),
            ),
        }
    )
    with pytest.raises(TransientJobError):
        PdfDownloader(blob_store=store, http=client, max_pdf_bytes=100, timeout=5.0).download(
            "https://example.org/a.pdf"
        )


def test_static_http_response_is_bounded() -> None:
    response = StaticHttpResponse(body=b"abcd")
    assert response.read_limited(4) == b"abcd"
    with pytest.raises(PermanentJobError):
        response.read_limited(3)
