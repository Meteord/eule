from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.storage import FilesystemBlobStore
from app.workers.jobs import JobService, JobStore
from tests.fakes import (
    FakeNeo4jClient,
    FakePapersRepository,
    make_paper_record,
    noop_schema_bootstrap,
)

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 3, 1, 10, 0, 0, tzinfo=UTC)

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


@pytest.fixture
def blob_store(tmp_path: Path) -> FilesystemBlobStore:
    return FilesystemBlobStore(tmp_path / "blobs")


@pytest.fixture
def job_service(tmp_path: Path) -> JobService:
    return JobService(
        JobStore(tmp_path / "queue.db"),
        FakeScheduler(),
        max_attempts=3,
        retry_base_delay_seconds=10.0,
        retry_max_delay_seconds=60.0,
        clock=FakeClock(),
    )


def _client(
    repository: FakePapersRepository,
    blob_store: FilesystemBlobStore,
    service: JobService,
    *,
    settings: Settings | None = None,
) -> TestClient:
    app = create_app(
        settings=settings,
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        papers_repository=repository,
        job_service=service,
        blob_store=blob_store,
    )
    return TestClient(app, raise_server_exceptions=False)


def test_upload_streams_pdf_and_creates_one_paper_and_job(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/ingest",
            files={"file": ("paper.pdf", PDF_BYTES, "application/pdf")},
            data={"title": "Uploaded Title", "year": "2024"},
        )

    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"paper_id", "job_id", "status", "outcome"}
    assert body["outcome"] == "created"
    assert body["status"] == "queued"
    assert len(repository.papers) == 1
    paper = repository.papers[body["paper_id"]]
    assert paper.source == "upload"
    assert paper.title == "Uploaded Title"
    assert paper.year == 2024
    assert paper.pdf_blob is not None
    assert blob_store.read_bytes(paper.pdf_blob) == PDF_BYTES
    job = job_service.get_job(body["job_id"])
    assert job is not None
    assert job.paper_id == paper.id
    assert job.state == "queued"
    assert len(job_service.store.list_active()) == 1


def test_upload_with_supplied_identifier_reuses_existing_paper(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    existing = make_paper_record(
        paper_id="existing-doi",
        title="Existing",
        doi="10.1000/existing",
        status="ready",
    )
    repository = FakePapersRepository([existing])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/ingest",
            files={"file": ("paper.pdf", PDF_BYTES, "application/pdf")},
            data={"doi": "https://doi.org/10.1000/EXISTING"},
        )

    assert response.status_code == 202
    body = response.json()
    assert body["paper_id"] == existing.id
    assert body["outcome"] == "continued"
    assert len(repository.papers) == 1
    assert repository.papers[existing.id].pdf_blob is not None
    assert len(job_service.store.list_active()) == 1


@pytest.mark.parametrize(
    "content",
    [b"not a pdf at all", b"<html><body>PDF</body></html>", b"%PD"],
)
def test_upload_non_pdf_returns_422_envelope_and_creates_nothing(
    content: bytes, blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/ingest",
            files={"file": ("paper.pdf", content, "application/pdf")},
        )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"]["errors"]
    assert repository.papers == {}
    assert job_service.store.list_active() == []


def test_oversized_upload_returns_413_envelope_and_creates_nothing(
    blob_store: FilesystemBlobStore, job_service: JobService, tmp_path: Path
) -> None:
    repository = FakePapersRepository()
    settings = Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        blob_dir=tmp_path / "unused",
        queue_db_path=tmp_path / "unused.db",
        ingest_max_pdf_bytes=16,
    )

    with _client(repository, blob_store, job_service, settings=settings) as client:
        response = client.post(
            "/api/v1/papers/ingest",
            files={"file": ("paper.pdf", PDF_BYTES, "application/pdf")},
        )

    assert response.status_code == 413
    body = response.json()
    assert body["error"]["code"] == "payload_too_large"
    assert body["error"]["details"] == {"max_bytes": 16}
    assert repository.papers == {}
    assert job_service.store.list_active() == []


def test_url_request_validates_url_creates_paper_and_enqueues_without_fetching(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()
    paper_url = "https://example.org/papers/paper.pdf"

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/ingest",
            json={"source": "url", "value": paper_url},
        )

    assert response.status_code == 202
    body = response.json()
    with_paper = repository.papers[body["paper_id"]]
    assert with_paper.source == "url"
    assert with_paper.status == "queued"
    assert with_paper.pdf_blob is None
    assert with_paper.external_ids["source_url"] == paper_url
    job = job_service.get_job(body["job_id"])
    assert job is not None
    assert job.paper_id == with_paper.id
    assert job.stage == "resolve"
    assert job.state == "queued"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "ftp://example.org/paper.pdf",
        "file:///etc/passwd",
        "https://user:password@example.org/paper.pdf",  # pragma: allowlist secret
        "not a url",
        "https:///missing-host.pdf",
        "https://example.org:99999/paper.pdf",
    ],
)
def test_invalid_url_returns_standard_422_envelope(
    value: str, blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/ingest",
            json={"source": "url", "value": value},
        )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"]
    assert "details" in body["error"]
    assert repository.papers == {}
    assert job_service.store.list_active() == []


@pytest.mark.parametrize(
    "value",
    ["", "   ", "not-an-identifier", "10.123", "W", "https://example.org/paper.pdf"],
)
def test_invalid_identifier_returns_422_envelope(
    value: str, blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/ingest",
            json={"source": "identifier", "value": value},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert repository.papers == {}
    assert job_service.store.list_active() == []


def test_identifier_request_reuses_existing_paper_and_active_job(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()

    with _client(repository, blob_store, job_service) as client:
        first = client.post(
            "/api/v1/papers/ingest",
            json={"source": "identifier", "value": "https://doi.org/10.1000/ABC"},
        )
        second = client.post(
            "/api/v1/papers/ingest",
            json={"source": "identifier", "value": "doi:10.1000/abc"},
        )

    assert first.status_code == 202
    assert second.status_code == 202
    first_body = first.json()
    second_body = second.json()
    assert first_body["paper_id"] == second_body["paper_id"]
    assert first_body["job_id"] == second_body["job_id"]
    assert first_body["outcome"] == "created"
    assert second_body["outcome"] == "continued"
    assert len(repository.papers) == 1
    paper = repository.papers[first_body["paper_id"]]
    assert paper.doi == "10.1000/abc"
    assert paper.source == "identifier"
    assert paper.status == "queued"
    assert len(job_service.store.list_active()) == 1


def test_existing_arxiv_and_openalex_records_are_reused_not_duplicated(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    arxiv_paper = make_paper_record(
        paper_id="arxiv-existing",
        arxiv_id="2101.00001",
        status="ready",
    )
    openalex_paper = make_paper_record(
        paper_id="openalex-existing",
        openalex_id="W2741809807",
        status="ready",
    )
    repository = FakePapersRepository([arxiv_paper, openalex_paper])

    with _client(repository, blob_store, job_service) as client:
        arxiv_response = client.post(
            "/api/v1/papers/ingest",
            json={"source": "identifier", "value": "https://arxiv.org/abs/2101.00001v2"},
        )
        openalex_response = client.post(
            "/api/v1/papers/ingest",
            json={"source": "identifier", "value": "https://openalex.org/w2741809807"},
        )

    assert arxiv_response.status_code == 202
    assert openalex_response.status_code == 202
    assert arxiv_response.json()["paper_id"] == "arxiv-existing"
    assert openalex_response.json()["paper_id"] == "openalex-existing"
    assert len(repository.papers) == 2
    assert len(job_service.store.list_active()) == 2


def test_multipart_url_and_identifier_fields_are_supported(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()

    with _client(repository, blob_store, job_service) as client:
        url_response = client.post(
            "/api/v1/papers/ingest",
            data={"url": "https://example.org/paper.pdf"},
        )
        id_response = client.post(
            "/api/v1/papers/ingest",
            data={"identifier": "arXiv:2101.00001"},
        )

    assert url_response.status_code == 202
    assert id_response.status_code == 202
    assert repository.papers[url_response.json()["paper_id"]].source == "url"
    id_paper = repository.papers[id_response.json()["paper_id"]]
    assert id_paper.source == "identifier"
    assert id_paper.arxiv_id == "2101.00001"


def test_ingest_validation_and_media_type_errors_use_envelope(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()

    with _client(repository, blob_store, job_service) as client:
        bad_json = client.post(
            "/api/v1/papers/ingest",
            content=b"{not json",
            headers={"content-type": "application/json"},
        )
        missing_file = client.post(
            "/api/v1/papers/ingest",
            data={"source": "url"},
        )
        wrong_media = client.post(
            "/api/v1/papers/ingest",
            content=b"hello",
            headers={"content-type": "text/plain"},
        )

    assert bad_json.status_code == 422
    assert bad_json.json()["error"]["code"] == "validation_error"
    assert missing_file.status_code == 422
    assert missing_file.json()["error"]["code"] == "validation_error"
    assert wrong_media.status_code == 415
    assert wrong_media.json()["error"]["code"] == "unsupported_media_type"
    assert repository.papers == {}
    assert job_service.store.list_active() == []


def test_ingest_conflicting_identifiers_returns_409_envelope(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository(
        [
            make_paper_record(paper_id="p1", doi="10.1000/one", status="ready"),
            make_paper_record(paper_id="p2", arxiv_id="2101.00002", status="ready"),
        ]
    )

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/ingest",
            files={"file": ("paper.pdf", PDF_BYTES, "application/pdf")},
            data={"doi": "10.1000/one", "arxiv_id": "2101.00002"},
        )

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "paper_conflict"
    assert set(body["error"]["details"]["paper_ids"]) == {"p1", "p2"}
    assert len(repository.papers) == 2
    assert job_service.store.list_active() == []


def test_openapi_documents_ingest_endpoint(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    with _client(FakePapersRepository(), blob_store, job_service) as client:
        schema = client.get("/openapi.json").json()

    operation = schema["paths"]["/api/v1/papers/ingest"]["post"]
    assert "202" in operation["responses"]
    assert "multipart/form-data" in operation["requestBody"]["content"]
    assert "application/json" in operation["requestBody"]["content"]
    assert operation["responses"]["202"]["content"]["application/json"]["schema"]


def test_reingesting_after_terminal_failure_creates_new_job_and_requeues(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    failed_paper = make_paper_record(
        paper_id="failed-paper",
        doi="10.1000/retry",
        status="failed",
        source="identifier",
        ingest_error="previous failure",
    )
    repository = FakePapersRepository([failed_paper])
    first_job = job_service.enqueue_ingestion(failed_paper.id).job
    job_service.store.start_attempt(first_job.id, now=datetime(2026, 3, 1, 10, 0, tzinfo=UTC))
    job_service.store.mark_failed(
        first_job.id,
        error="previous failure",
        now=datetime(2026, 3, 1, 10, 1, tzinfo=UTC),
    )

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/ingest",
            json={"source": "identifier", "value": "doi:10.1000/retry"},
        )

    assert response.status_code == 202
    body = response.json()
    assert body["paper_id"] == failed_paper.id
    assert body["job_id"] != first_job.id
    assert body["status"] == "queued"
    assert len(repository.papers) == 1
    paper = repository.papers[failed_paper.id]
    assert paper.status == "queued"
    assert paper.ingest_error is None
    assert len(job_service.store.list_active()) == 1


def test_reingest_missing_paper_returns_404_envelope(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()

    with _client(repository, blob_store, job_service) as client:
        response = client.post("/api/v1/papers/missing-paper/reingest")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Paper not found",
            "details": {"id": "missing-paper"},
        }
    }
    assert repository.papers == {}
    assert job_service.store.list_active() == []


def test_reingest_reuses_active_job_without_resetting_paper_status(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    paper = make_paper_record(
        paper_id="active-paper",
        source="url",
        status="fetching",
        external_ids={"source_url": "https://example.org/paper.pdf"},
    )
    repository = FakePapersRepository([paper])
    existing = job_service.enqueue_ingestion(paper.id)

    with _client(repository, blob_store, job_service) as client:
        response = client.post(f"/api/v1/papers/{paper.id}/reingest")

    assert response.status_code == 202
    body = response.json()
    assert body == {
        "paper_id": paper.id,
        "job_id": existing.job.id,
        "status": "fetching",
    }
    assert len(job_service.store.list_active()) == 1
    assert repository.papers[paper.id].status == "fetching"


def test_reingest_after_terminal_failure_creates_fresh_job_and_clears_error(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    paper = make_paper_record(
        paper_id="failed-paper",
        source="identifier",
        doi="10.1000/retry",
        status="failed",
        ingest_error="upstream returned HTTP 500",
    )
    repository = FakePapersRepository([paper])
    first_job = job_service.enqueue_ingestion(paper.id).job
    job_service.store.start_attempt(first_job.id, now=datetime(2026, 3, 1, 10, 0, tzinfo=UTC))
    job_service.store.mark_failed(
        first_job.id,
        error="upstream returned HTTP 500",
        now=datetime(2026, 3, 1, 10, 1, tzinfo=UTC),
    )

    with _client(repository, blob_store, job_service) as client:
        response = client.post(f"/api/v1/papers/{paper.id}/reingest")

    assert response.status_code == 202
    body = response.json()
    assert body["paper_id"] == paper.id
    assert body["job_id"] != first_job.id
    assert body["status"] == "queued"
    reingested = repository.papers[paper.id]
    assert reingested.status == "queued"
    assert reingested.ingest_error is None
    assert len(job_service.store.list_active()) == 1


def test_reingest_ready_paper_starts_a_fresh_job(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    paper = make_paper_record(
        paper_id="ready-paper",
        source="upload",
        status="ready",
        pdf_blob="a" * 64,
    )
    repository = FakePapersRepository([paper])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(f"/api/v1/papers/{paper.id}/reingest")

    assert response.status_code == 202
    body = response.json()
    assert body["paper_id"] == paper.id
    assert body["status"] == "queued"
    job = job_service.get_job(body["job_id"])
    assert job is not None
    assert job.stage == "resolve"
    assert job.state == "queued"
    assert repository.papers[paper.id].status == "queued"


def test_openapi_documents_reingest_endpoint(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    with _client(FakePapersRepository(), blob_store, job_service) as client:
        schema = client.get("/openapi.json").json()

    operation = schema["paths"]["/api/v1/papers/{paper_id}/reingest"]["post"]
    assert "202" in operation["responses"]
    assert "404" in operation["responses"]
