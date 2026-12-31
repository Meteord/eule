from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_app
from app.workers.jobs import JobRecord, JobService, JobStore, TransientJobError
from tests.fakes import FakeNeo4jClient, noop_schema_bootstrap


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 2, 1, 9, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class FakeScheduler:
    def __init__(self) -> None:
        self.calls: list[tuple[str, datetime | None]] = []

    def schedule(self, job_id: str, *, eta: datetime | None = None) -> None:
        self.calls.append((job_id, eta))


def _make_service(path: Path, *, clock: FakeClock, scheduler: FakeScheduler) -> JobService:
    return JobService(
        JobStore(path),
        scheduler,
        max_attempts=3,
        retry_base_delay_seconds=10.0,
        retry_max_delay_seconds=60.0,
        clock=clock,
    )


def _client(service: JobService) -> TestClient:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        job_service=service,
    )
    return TestClient(app, raise_server_exceptions=False)


def _assert_job_shape(body: dict[str, Any]) -> None:
    assert set(body) == {
        "id",
        "paper_id",
        "stage",
        "state",
        "attempt_count",
        "max_attempts",
        "last_error",
        "created_at",
        "updated_at",
        "started_at",
        "finished_at",
        "next_attempt_at",
    }


def test_get_job_returns_operational_fields_and_404_envelope(tmp_path: Path) -> None:
    clock = FakeClock()
    scheduler = FakeScheduler()
    service = _make_service(tmp_path / "queue.db", clock=clock, scheduler=scheduler)
    clock.advance(1)
    job = service.enqueue_ingestion("paper-1").job

    with _client(service) as client:
        response = client.get(f"/api/v1/jobs/{job.id}")
        missing = client.get("/api/v1/jobs/does-not-exist")

    assert response.status_code == 200
    body = response.json()
    _assert_job_shape(body)
    assert body["id"] == job.id
    assert body["paper_id"] == "paper-1"
    assert body["stage"] == "resolve"
    assert body["state"] == "queued"
    assert body["attempt_count"] == 0
    assert body["max_attempts"] == 3
    assert body["last_error"] is None
    assert body["created_at"] == "2026-02-01T09:00:01+00:00"
    assert body["updated_at"] == body["created_at"]
    assert body["started_at"] is None
    assert body["finished_at"] is None
    assert body["next_attempt_at"] is None

    assert missing.status_code == 404
    assert missing.json() == {
        "error": {
            "code": "not_found",
            "message": "Job not found",
            "details": {"id": "does-not-exist"},
        }
    }


def test_job_survives_api_restart_and_transitions_are_observable(tmp_path: Path) -> None:
    path = tmp_path / "queue.db"
    clock = FakeClock()
    scheduler1 = FakeScheduler()
    service1 = _make_service(path, clock=clock, scheduler=scheduler1)
    clock.advance(1)
    job = service1.enqueue_ingestion("paper-1").job

    def transient_failure(_: JobRecord) -> None:
        raise TransientJobError("network timeout")

    with _client(service1) as client:
        queued = client.get(f"/api/v1/jobs/{job.id}")
        failed = service1.execute_job(job.id, transient_failure)
        assert failed is not None
        retrying = client.get(f"/api/v1/jobs/{job.id}")

    assert queued.status_code == 200
    assert queued.json()["state"] == "queued"
    assert retrying.status_code == 200
    retrying_body = retrying.json()
    assert retrying_body["state"] == "retrying"
    assert retrying_body["attempt_count"] == 1
    assert retrying_body["last_error"] == "network timeout"
    assert retrying_body["next_attempt_at"] == "2026-02-01T09:00:11+00:00"
    assert retrying_body["finished_at"] is None

    # Restart API and worker with fresh service/store objects on the same file.
    clock.advance(10)
    scheduler2 = FakeScheduler()
    service2 = _make_service(path, clock=clock, scheduler=scheduler2)

    def succeed(current: JobRecord) -> None:
        service2.update_stage(current.id, "embed")

    with _client(service2) as client:
        survived = client.get(f"/api/v1/jobs/{job.id}")
        finished = service2.execute_job(job.id, succeed)
        assert finished is not None
        succeeded = client.get(f"/api/v1/jobs/{job.id}")

    assert survived.status_code == 200
    assert survived.json() == retrying_body
    assert scheduler2.calls == []
    assert succeeded.status_code == 200
    succeeded_body = succeeded.json()
    assert succeeded_body["state"] == "succeeded"
    assert succeeded_body["stage"] == "embed"
    assert succeeded_body["attempt_count"] == 2
    assert succeeded_body["last_error"] is None
    assert succeeded_body["started_at"] == "2026-02-01T09:00:01+00:00"
    assert succeeded_body["finished_at"] == "2026-02-01T09:00:11+00:00"
    assert succeeded_body["next_attempt_at"] is None


def test_duplicate_active_jobs_are_prevented_through_job_service(tmp_path: Path) -> None:
    clock = FakeClock()
    scheduler = FakeScheduler()
    service = _make_service(tmp_path / "queue.db", clock=clock, scheduler=scheduler)

    first = service.enqueue_ingestion("paper-1")
    second = service.enqueue_ingestion("paper-1")

    assert first.created is True
    assert second.created is False
    assert second.job.id == first.job.id
    assert scheduler.calls == [(first.job.id, None)]

    with _client(service) as client:
        response = client.get(f"/api/v1/jobs/{first.job.id}")

    assert response.status_code == 200
    assert response.json()["paper_id"] == "paper-1"


def test_openapi_exposes_only_job_get_endpoint(tmp_path: Path) -> None:
    clock = FakeClock()
    service = _make_service(
        tmp_path / "queue.db",
        clock=clock,
        scheduler=FakeScheduler(),
    )

    with _client(service) as client:
        schema = client.get("/openapi.json").json()

    assert set(schema["paths"]["/api/v1/jobs/{job_id}"]) == {"get"}
