from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.graph.papers import PaperUpsertInput
from app.ingest.handler import IngestionJobHandler
from app.ingest.http import HttpClient
from app.ingest.sources import SourceResolver
from app.storage import FilesystemBlobStore
from app.workers.jobs import JobService, JobStore
from tests.fakes import FakePapersRepository
from tests.ingest_fakes import FakeHttpClient, FakeHttpResponse

PDF_BYTES = b"%PDF-1.4\n" + b"x" * 100 + b"\n%%EOF\n"
OPENALEX_DOI_URL = "https://api.openalex.org/works/doi:10.1000/abc"
OPENALEX_PDF_URL = "https://oa.example.org/paper.pdf"
OPENALEX_PAYLOAD: dict[str, Any] = {
    "id": "https://openalex.org/W2741809807",
    "doi": "https://doi.org/10.1000/ABC",
    "display_name": "Worker Title",
    "publication_year": 2024,
    "primary_location": {"source": {"display_name": "Worker Venue"}},
    "abstract_inverted_index": {"Worker": [0], "abstract": [1]},
    "best_oa_location": {"pdf_url": OPENALEX_PDF_URL},
    "locations": [{"pdf_url": OPENALEX_PDF_URL}],
}


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 5, 1, 9, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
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


def _handler(
    tmp_path: Path,
    *,
    repository: FakePapersRepository,
    service: JobService,
    http: HttpClient,
) -> IngestionJobHandler:
    return IngestionJobHandler(
        papers_repository=repository,
        blob_store=FilesystemBlobStore(tmp_path / "blobs"),
        job_service=service,
        http=http,
        source_resolver=SourceResolver(),
        max_pdf_bytes=1024,
        max_metadata_bytes=1024 * 1024,
        timeout=5.0,
    )


def test_worker_fetches_metadata_and_pdf_preserving_manual_fields(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    repository = FakePapersRepository()
    created = repository.upsert(
        PaperUpsertInput(
            doi="10.1000/abc",
            title="Stub title",
            status="queued",
            source="identifier",
        )
    ).paper
    manual = repository.update_manual_metadata(created.id, {"title": "Manual title"})
    assert manual is not None
    job = service.enqueue_ingestion(created.id).job
    http = FakeHttpClient(
        {
            OPENALEX_DOI_URL: FakeHttpResponse(
                headers={"content-type": "application/json"},
                body=json.dumps(OPENALEX_PAYLOAD).encode(),
            ),
            OPENALEX_PDF_URL: FakeHttpResponse(
                headers={"content-type": "application/pdf"},
                final_url=OPENALEX_PDF_URL,
                body=PDF_BYTES,
            ),
        }
    )
    handler = _handler(tmp_path, repository=repository, service=service, http=http)

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "fetch"
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.title == "Manual title"
    assert paper.auto_title == "Worker Title"
    assert paper.manual_fields == ("title",)
    assert paper.venue == "Worker Venue"
    assert paper.year == 2024
    assert paper.abstract == "Worker abstract"
    assert paper.openalex_id == "W2741809807"
    assert paper.status == "fetching"
    assert paper.ingest_error is None
    assert paper.pdf_blob is not None
    store = FilesystemBlobStore(tmp_path / "blobs")
    assert store.read_bytes(paper.pdf_blob) == PDF_BYTES
    assert len(repository.papers) == 1


def test_worker_finalizes_identifier_without_open_access_pdf_as_ready(
    tmp_path: Path,
) -> None:
    service, _, _ = _service(tmp_path)
    repository = FakePapersRepository()
    created = repository.upsert(
        PaperUpsertInput(doi="10.1000/abc", status="queued", source="identifier")
    ).paper
    job = service.enqueue_ingestion(created.id).job
    payload: dict[str, Any] = dict(OPENALEX_PAYLOAD)
    payload["best_oa_location"] = {"pdf_url": None}
    payload["locations"] = []
    payload.pop("open_access", None)
    http = FakeHttpClient(
        {
            OPENALEX_DOI_URL: FakeHttpResponse(
                headers={"content-type": "application/json"},
                body=json.dumps(payload).encode(),
            )
        }
    )
    handler = _handler(tmp_path, repository=repository, service=service, http=http)

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.pdf_blob is None
    assert paper.title == "Worker Title"
    assert paper.venue == "Worker Venue"
    assert paper.year == 2024
    assert paper.abstract == "Worker abstract"
    assert paper.ingest_error is None
    assert len(http.calls) == 1


def test_worker_url_non_pdf_fails_job_and_records_clear_error(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    repository = FakePapersRepository()
    created = repository.upsert(
        PaperUpsertInput(
            external_ids={"source_url": "https://example.org/not-a-pdf"},
            source="url",
            status="queued",
        )
    ).paper
    job = service.enqueue_ingestion(created.id).job
    http = FakeHttpClient(
        {
            "https://example.org/not-a-pdf": FakeHttpResponse(
                headers={"content-type": "text/html"},
                body=b"<html>not a pdf</html>",
                final_url="https://example.org/not-a-pdf",
            )
        }
    )
    handler = _handler(tmp_path, repository=repository, service=service, http=http)

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.last_error is not None
    assert "not a PDF" in finished.last_error
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "failed"
    assert paper.ingest_error == finished.last_error
    assert paper.pdf_blob is None


def test_worker_transient_fetch_failure_retries_then_succeeds(tmp_path: Path) -> None:
    service, scheduler, clock = _service(tmp_path)
    repository = FakePapersRepository()
    created = repository.upsert(
        PaperUpsertInput(
            external_ids={"source_url": "https://example.org/paper.pdf"},
            source="url",
            status="queued",
        )
    ).paper
    job = service.enqueue_ingestion(created.id).job
    http = FakeHttpClient(
        {
            "https://example.org/paper.pdf": FakeHttpResponse(
                status_code=503,
                final_url="https://example.org/paper.pdf",
            )
        }
    )
    handler = _handler(tmp_path, repository=repository, service=service, http=http)

    retrying = service.execute_job(job.id, handler)

    assert retrying is not None
    assert retrying.state == "retrying"
    assert retrying.attempt_count == 1
    assert retrying.next_attempt_at == "2026-05-01T09:00:10+00:00"
    assert retrying.last_error is not None
    assert "HTTP 503" in retrying.last_error
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "fetching"
    assert paper.ingest_error == retrying.last_error
    assert scheduler.calls[-1] == (job.id, clock.now + timedelta(seconds=10))

    http.responses["https://example.org/paper.pdf"] = FakeHttpResponse(
        headers={"content-type": "application/pdf"},
        final_url="https://example.org/paper.pdf",
        body=PDF_BYTES,
    )
    clock.advance(10)
    succeeded = service.execute_job(job.id, handler)

    assert succeeded is not None
    assert succeeded.state == "succeeded"
    assert succeeded.attempt_count == 2
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "fetching"
    assert paper.ingest_error is None
    assert paper.pdf_blob is not None


def test_worker_upload_source_uses_existing_blob_without_network(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    store = FilesystemBlobStore(tmp_path / "blobs")
    blob_key = store.put_bytes(PDF_BYTES)
    repository = FakePapersRepository()
    created = repository.upsert(
        PaperUpsertInput(source="upload", status="queued"),
    ).paper
    updated = repository.update_pdf_blob(created.id, blob_key)
    assert updated is not None
    job = service.enqueue_ingestion(created.id).job
    http = FakeHttpClient()
    handler = _handler(tmp_path, repository=repository, service=service, http=http)

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "fetch"
    assert http.calls == []
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.pdf_blob == blob_key
    assert paper.status == "fetching"


def test_worker_metadata_conflict_fails_permanently(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    repository = FakePapersRepository()
    doi_paper = repository.upsert(
        PaperUpsertInput(
            doi="10.1000/one",
            source="identifier",
            status="queued",
        )
    ).paper
    repository.upsert(PaperUpsertInput(arxiv_id="2101.00002", status="ready"))
    job = service.enqueue_ingestion(doi_paper.id).job
    payload: dict[str, Any] = dict(OPENALEX_PAYLOAD)
    payload["doi"] = "https://doi.org/10.1000/one"
    payload["ids"] = {"arxiv": "2101.00002"}
    payload.pop("locations", None)
    payload["best_oa_location"] = {"pdf_url": None}
    http = FakeHttpClient(
        {
            OPENALEX_DOI_URL: FakeHttpResponse(
                headers={"content-type": "application/json"},
                body=json.dumps(payload).encode(),
            ),
        }
    )
    handler = _handler(tmp_path, repository=repository, service=service, http=http)

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.last_error is not None
    paper = repository.get(doi_paper.id)
    assert paper is not None
    assert paper.status == "failed"
    assert paper.arxiv_id is None


def test_worker_fails_permanently_when_paper_is_missing(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    repository = FakePapersRepository()
    job = service.enqueue_ingestion("missing-paper").job
    handler = _handler(
        tmp_path,
        repository=repository,
        service=service,
        http=FakeHttpClient(),
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.last_error == "Paper not found: missing-paper"
