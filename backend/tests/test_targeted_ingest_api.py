from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.papers import PaperRecord, PaperStatus, PendingSource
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


def _stub(
    *,
    paper_id: str = "stub-1",
    title: str | None = "Stub paper",
    doi: str | None = "10.1000/stub",
    arxiv_id: str | None = None,
    openalex_id: str | None = None,
    status: PaperStatus = "stub",
    source: str | None = None,
    ingest_error: str | None = None,
    pending_source: PendingSource | None = None,
) -> PaperRecord:
    return make_paper_record(
        paper_id=paper_id,
        title=title,
        doi=doi,
        arxiv_id=arxiv_id,
        openalex_id=openalex_id,
        status=status,
        source=source,
        ingest_error=ingest_error,
        pending_source=pending_source,
    )


def test_targeted_upload_stores_pending_blob_without_mutating_identity_or_pdf(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository([_stub()])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/stub-1/ingest",
            files={"file": ("paper.pdf", PDF_BYTES, "application/pdf")},
        )

    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"paper_id", "job_id", "status"}
    assert body["paper_id"] == "stub-1"
    assert body["status"] == "queued"
    paper = repository.papers["stub-1"]
    assert paper.status == "queued"
    assert paper.source is None
    assert paper.doi == "10.1000/stub"
    assert paper.title == "Stub paper"
    assert paper.pdf_blob is None
    assert paper.pending_source is not None
    assert paper.pending_source.source == "upload"
    assert paper.pending_source.pdf_blob is not None
    assert paper.pending_source.previous_status == "stub"
    assert blob_store.read_bytes(paper.pending_source.pdf_blob) == PDF_BYTES
    job = job_service.get_job(body["job_id"])
    assert job is not None
    assert job.paper_id == "stub-1"
    assert job.state == "queued"


def test_targeted_upload_keeps_supplied_metadata_pending(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository([_stub(paper_id="empty-stub", doi=None, title="Stub title")])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/empty-stub/ingest",
            files={"file": ("paper.pdf", PDF_BYTES, "application/pdf")},
            data={
                "title": "Uploaded title",
                "venue": "Uploaded venue",
                "year": "2024",
                "doi": "https://doi.org/10.1000/ABC",
            },
        )

    assert response.status_code == 202
    paper = repository.papers["empty-stub"]
    assert paper.title == "Stub title"
    assert paper.doi is None
    assert paper.auto_title is None
    assert paper.pdf_blob is None
    assert paper.pending_source is not None
    assert paper.pending_source.metadata is not None
    assert paper.pending_source.metadata.title == "Uploaded title"
    assert paper.pending_source.metadata.venue == "Uploaded venue"
    assert paper.pending_source.metadata.year == 2024
    assert paper.pending_source.metadata.doi == "10.1000/abc"


def test_targeted_url_queues_pending_url_on_failed_paper(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    failed = _stub(
        paper_id="failed-1",
        status="failed",
        source="identifier",
        ingest_error="previous error",
    )
    repository = FakePapersRepository([failed])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/failed-1/ingest",
            json={"source": "url", "value": "  https://example.org/paper.pdf  "},
        )

    assert response.status_code == 202
    paper = repository.papers["failed-1"]
    assert paper.status == "queued"
    assert paper.ingest_error is None
    assert paper.source == "identifier"
    assert paper.pdf_blob is None
    assert "source_url" not in paper.external_ids
    assert paper.pending_source is not None
    assert paper.pending_source.source == "url"
    assert paper.pending_source.value == "https://example.org/paper.pdf"
    assert paper.pending_source.previous_status == "failed"


@pytest.mark.parametrize(
    ("raw", "kind", "normalized"),
    [
        ("https://doi.org/10.1000/ABC", "doi", "10.1000/abc"),
        ("arXiv:2101.00001v2", "arxiv_id", "2101.00001"),
        ("https://openalex.org/w2741809807", "openalex_id", "W2741809807"),
    ],
)
def test_targeted_identifier_queues_normalized_pending_without_writing_identity(
    raw: str,
    kind: str,
    normalized: str,
    blob_store: FilesystemBlobStore,
    job_service: JobService,
) -> None:
    repository = FakePapersRepository(
        [_stub(paper_id="stub-ids", doi=None, arxiv_id=None, openalex_id=None)]
    )

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/stub-ids/ingest",
            json={"source": "identifier", "value": raw},
        )

    assert response.status_code == 202
    paper = repository.papers["stub-ids"]
    assert paper.status == "queued"
    assert paper.source is None
    assert paper.doi is None
    assert paper.arxiv_id is None
    assert paper.openalex_id is None
    assert paper.pending_source is not None
    assert paper.pending_source.source == "identifier"
    assert paper.pending_source.identifier_kind == kind
    assert paper.pending_source.value == normalized


def test_targeted_ingest_missing_paper_returns_404(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    repository = FakePapersRepository()

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/missing/ingest",
            json={"source": "url", "value": "https://example.org/paper.pdf"},
        )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert job_service.store.list_active() == []


@pytest.mark.parametrize("status", ["ready", "queued", "fetching", "parsing", "embedding"])
def test_targeted_ingest_rejects_non_eligible_target_status(
    status: PaperStatus,
    blob_store: FilesystemBlobStore,
    job_service: JobService,
) -> None:
    paper = _stub(paper_id="target", status=status)
    repository = FakePapersRepository([paper])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/target/ingest",
            json={"source": "url", "value": "https://example.org/paper.pdf"},
        )

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "paper_not_eligible"
    assert body["error"]["details"]["paper_id"] == "target"
    assert body["error"]["details"]["status"] == status
    unchanged = repository.papers["target"]
    assert unchanged == paper
    assert job_service.store.list_active() == []


def test_targeted_ingest_active_job_conflict_returns_active_job_id_and_keeps_source(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    old_pending = PendingSource(
        source="url",
        value="https://old.example.org/paper.pdf",
        previous_status="failed",
    )
    paper = _stub(
        paper_id="active-paper",
        status="queued",
        pending_source=old_pending,
    )
    repository = FakePapersRepository([paper])
    active = job_service.enqueue_ingestion(paper.id).job

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/active-paper/ingest",
            json={"source": "url", "value": "https://new.example.org/paper.pdf"},
        )

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "active_job"
    assert body["error"]["details"]["job_id"] == active.id
    assert body["error"]["details"]["paper_id"] == paper.id
    assert repository.papers[paper.id].pending_source == old_pending
    assert len(job_service.store.list_active()) == 1


def test_targeted_ingest_supplied_identifier_owned_by_another_paper_conflicts(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    target = _stub(paper_id="target", doi=None)
    owner = make_paper_record(
        paper_id="owner",
        title="Owner",
        doi="10.1000/owned",
        status="ready",
    )
    repository = FakePapersRepository([target, owner])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/target/ingest",
            json={"source": "identifier", "value": "https://doi.org/10.1000/OWNED"},
        )

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "paper_conflict"
    assert body["error"]["details"]["paper_id"] == "owner"
    assert body["error"]["details"]["paper_ids"] == ["owner"]
    assert repository.papers["target"] == target
    assert job_service.store.list_active() == []


def test_targeted_ingest_supplied_identifier_matching_target_is_allowed(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    target = _stub(paper_id="target", doi="10.1000/same")
    repository = FakePapersRepository([target])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/target/ingest",
            json={"source": "identifier", "value": "DOI:10.1000/SAME"},
        )

    assert response.status_code == 202
    paper = repository.papers["target"]
    assert paper.doi == "10.1000/same"
    assert paper.pending_source is not None
    assert paper.pending_source.identifier_kind == "doi"
    assert paper.pending_source.value == "10.1000/same"


def test_targeted_ingest_different_existing_identifier_is_conflict(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    target = _stub(paper_id="target", doi="10.1000/existing")
    repository = FakePapersRepository([target])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/target/ingest",
            json={"source": "identifier", "value": "10.1000/other"},
        )

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "paper_conflict"
    assert body["error"]["details"]["paper_id"] == "target"
    assert body["error"]["details"]["contradictions"]["doi"] == {
        "existing": "10.1000/existing",
        "candidate": "10.1000/other",
    }
    assert repository.papers["target"] == target
    assert job_service.store.list_active() == []


def test_targeted_upload_identifier_owned_by_another_paper_context_before_blob(
    blob_store: FilesystemBlobStore, job_service: JobService, tmp_path: Path
) -> None:
    target = _stub(paper_id="target", doi=None)
    owner = make_paper_record(paper_id="owner", doi="10.1000/owned", status="ready")
    repository = FakePapersRepository([target, owner])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/target/ingest",
            files={"file": ("paper.pdf", PDF_BYTES, "application/pdf")},
            data={"doi": "10.1000/owned"},
        )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "paper_conflict"
    assert repository.papers["target"] == target
    assert job_service.store.list_active() == []
    blob_root = tmp_path / "blobs"
    assert not (blob_root.exists() and any(path.is_file() for path in blob_root.rglob("*")))


def test_targeted_ingest_explicit_new_source_replaces_pending_when_no_active_job(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    old_pending = PendingSource(
        source="url",
        value="https://old.example.org/paper.pdf",
        previous_status="stub",
    )
    target = _stub(
        paper_id="replaceable",
        status="failed",
        pending_source=old_pending,
        ingest_error="old failure",
    )
    repository = FakePapersRepository([target])

    with _client(repository, blob_store, job_service) as client:
        response = client.post(
            "/api/v1/papers/replaceable/ingest",
            json={"source": "url", "value": "https://new.example.org/paper.pdf"},
        )

    assert response.status_code == 202
    paper = repository.papers["replaceable"]
    assert paper.pending_source is not None
    assert paper.pending_source.source == "url"
    assert paper.pending_source.value == "https://new.example.org/paper.pdf"
    assert paper.pending_source.previous_status == "failed"
    assert paper.status == "queued"
    assert paper.ingest_error is None
    assert len(job_service.store.list_active()) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"source": "url", "value": "not a url"},
        {"source": "url", "value": "file:///etc/passwd"},
        {"source": "identifier", "value": "not-an-identifier"},
        {"source": "identifier", "value": "10.123"},
        {"source": "unknown", "value": "x"},
    ],
)
def test_targeted_ingest_invalid_json_request_returns_422_without_changes(
    payload: dict[str, str],
    blob_store: FilesystemBlobStore,
    job_service: JobService,
) -> None:
    target = _stub(paper_id="target")
    repository = FakePapersRepository([target])

    with _client(repository, blob_store, job_service) as client:
        response = client.post("/api/v1/papers/target/ingest", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert repository.papers["target"] == target
    assert job_service.store.list_active() == []


def test_targeted_ingest_invalid_pdf_and_oversized_upload_leave_target_unchanged(
    blob_store: FilesystemBlobStore, job_service: JobService, tmp_path: Path
) -> None:
    target = _stub(paper_id="target")
    repository = FakePapersRepository([target])

    with _client(repository, blob_store, job_service) as client:
        invalid = client.post(
            "/api/v1/papers/target/ingest",
            files={"file": ("paper.pdf", b"not a pdf", "application/pdf")},
        )

    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"
    assert repository.papers["target"] == target

    settings = Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        blob_dir=tmp_path / "unused",
        queue_db_path=tmp_path / "unused.db",
        ingest_max_pdf_bytes=16,
    )
    with _client(repository, blob_store, job_service, settings=settings) as client:
        oversized = client.post(
            "/api/v1/papers/target/ingest",
            files={"file": ("paper.pdf", PDF_BYTES, "application/pdf")},
        )

    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "payload_too_large"
    assert repository.papers["target"] == target
    assert job_service.store.list_active() == []


def test_targeted_ingest_openapi_documents_endpoint(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    with _client(FakePapersRepository(), blob_store, job_service) as client:
        schema = client.get("/openapi.json").json()

    operation = schema["paths"]["/api/v1/papers/{paper_id}/ingest"]["post"]
    assert "202" in operation["responses"]
    assert "404" in operation["responses"]
    assert "409" in operation["responses"]
    assert "multipart/form-data" in operation["requestBody"]["content"]
    assert "application/json" in operation["requestBody"]["content"]


def test_targeted_ingest_multipart_url_and_identifier_fields(
    blob_store: FilesystemBlobStore, job_service: JobService
) -> None:
    url_target = _stub(paper_id="url-target", doi=None)
    id_target = _stub(paper_id="id-target", doi=None)
    repository = FakePapersRepository([url_target, id_target])

    with _client(repository, blob_store, job_service) as client:
        url_response = client.post(
            "/api/v1/papers/url-target/ingest",
            data={"url": "https://example.org/paper.pdf"},
        )
        id_response = client.post(
            "/api/v1/papers/id-target/ingest",
            data={"identifier": "arXiv:2101.00001"},
        )

    assert url_response.status_code == 202
    assert id_response.status_code == 202
    url_paper = repository.papers["url-target"]
    assert url_paper.pending_source is not None
    assert url_paper.pending_source.source == "url"
    assert url_paper.pending_source.value == "https://example.org/paper.pdf"
    id_paper = repository.papers["id-target"]
    assert id_paper.pending_source is not None
    assert id_paper.pending_source.source == "identifier"
    assert id_paper.pending_source.identifier_kind == "arxiv_id"
    assert id_paper.pending_source.value == "2101.00001"
