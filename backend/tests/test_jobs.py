import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from app.graph.papers import PaperStatus
from app.workers.jobs import (
    DEFAULT_JOB_STAGE,
    ORPHANED_JOB_ERROR,
    JobRecord,
    JobService,
    JobStage,
    JobStore,
    PermanentJobError,
    TransientJobError,
    classify_failure,
    retry_delay_seconds,
)
from app.workers.recovery import recover_pending_ingestion
from tests.fakes import FakePapersRepository, make_paper_record


class FakeClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class FakeScheduler:
    def __init__(self) -> None:
        self.calls: list[tuple[str, datetime | None]] = []
        self._lock = threading.Lock()

    def schedule(self, job_id: str, *, eta: datetime | None = None) -> None:
        with self._lock:
            self.calls.append((job_id, eta))


def _make_service(
    path: Path,
    *,
    scheduler: FakeScheduler | None = None,
    clock: FakeClock | None = None,
    max_attempts: int = 3,
    retry_base: float = 10.0,
    retry_max: float = 60.0,
) -> JobService:
    return JobService(
        JobStore(path),
        scheduler or FakeScheduler(),
        max_attempts=max_attempts,
        retry_base_delay_seconds=retry_base,
        retry_max_delay_seconds=retry_max,
        clock=clock or FakeClock(),
    )


def test_enqueue_creates_queued_job_and_schedules_once(tmp_path: Path) -> None:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = _make_service(tmp_path / "queue.db", scheduler=scheduler, clock=clock)

    result = service.enqueue_ingestion("paper-1")

    job = result.job
    assert result.created is True
    assert job.id
    assert job.paper_id == "paper-1"
    assert job.stage == DEFAULT_JOB_STAGE == "resolve"
    assert job.state == "queued"
    assert job.attempt_count == 0
    assert job.max_attempts == 3
    assert job.last_error is None
    assert job.created_at == "2026-01-01T12:00:00+00:00"
    assert job.updated_at == job.created_at
    assert job.started_at is None
    assert job.finished_at is None
    assert job.next_attempt_at is None
    assert scheduler.calls == [(job.id, None)]
    assert service.get_job(job.id) == job


def test_duplicate_active_job_returns_existing_in_every_active_state(tmp_path: Path) -> None:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = _make_service(tmp_path / "queue.db", scheduler=scheduler, clock=clock)

    first = service.enqueue_ingestion("paper-1")
    second = service.enqueue_ingestion("paper-1")

    assert first.created is True
    assert second.created is False
    assert second.job == first.job
    assert len(scheduler.calls) == 1

    def fail_transient(_: JobRecord) -> None:
        raise TransientJobError("temporary")

    retrying = service.execute_job(first.job.id, fail_transient)
    assert retrying is not None
    assert retrying.state == "retrying"
    while_retrying = service.enqueue_ingestion("paper-1")
    assert while_retrying.created is False
    assert while_retrying.job.id == first.job.id
    assert len(scheduler.calls) == 2

    clock.advance(10)
    running = service.store.start_attempt(first.job.id, now=clock())
    assert running is not None
    while_running = service.enqueue_ingestion("paper-1")
    assert while_running.created is False
    assert while_running.job.id == first.job.id
    assert len(scheduler.calls) == 2

    failed = service.store.mark_failed(first.job.id, error="broken", now=clock())
    assert failed is not None
    assert failed.state == "failed"
    terminal = service.enqueue_ingestion("paper-1")
    assert terminal.created is True
    assert terminal.job.id != first.job.id
    assert len(scheduler.calls) == 3


def test_enqueue_validates_inputs(tmp_path: Path) -> None:
    service = _make_service(tmp_path / "queue.db")

    for paper_id in ("", "   "):
        with pytest.raises(ValueError, match="paper_id"):
            service.enqueue_ingestion(paper_id)
    with pytest.raises(ValueError, match="Unknown job stage"):
        service.enqueue_ingestion("paper-1", stage=cast(JobStage, "unknown"))
    assert service.get_job("missing") is None


def test_job_persists_across_store_and_service_instances(tmp_path: Path) -> None:
    path = tmp_path / "queue.db"
    clock = FakeClock()
    service = _make_service(path, clock=clock)
    job = service.enqueue_ingestion("paper-1").job

    restarted_store = JobStore(path)
    restarted = _make_service(path, clock=clock)

    assert restarted_store.get(job.id) == job
    assert restarted.get_job(job.id) == job

    clock.advance(5)
    updated = restarted.update_stage(job.id, "fetch")
    assert updated is not None
    assert updated.stage == "fetch"
    assert updated.updated_at == "2026-01-01T12:00:05+00:00"
    assert JobStore(path).get(job.id) == updated


def test_execute_success_advances_state_and_stage(tmp_path: Path) -> None:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = _make_service(tmp_path / "queue.db", scheduler=scheduler, clock=clock)
    job = service.enqueue_ingestion("paper-1").job
    seen: list[JobRecord] = []
    handler_calls = 0

    def handler(current: JobRecord) -> None:
        nonlocal handler_calls
        handler_calls += 1
        seen.append(current)
        clock.advance(2)
        service.update_stage(current.id, "embed")

    clock.advance(1)
    finished = service.execute_job(job.id, handler)

    assert handler_calls == 1
    assert seen[0].state == "running"
    assert seen[0].attempt_count == 1
    assert seen[0].stage == "resolve"
    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "embed"
    assert finished.attempt_count == 1
    assert finished.last_error is None
    assert finished.started_at == "2026-01-01T12:00:01+00:00"
    assert finished.finished_at == "2026-01-01T12:00:03+00:00"
    assert finished.next_attempt_at is None
    assert scheduler.calls == [(job.id, None)]

    # A duplicate/stale task for a terminal job is a no-op.
    again = service.execute_job(job.id, handler)
    assert again == finished
    assert handler_calls == 1


def test_transient_failure_retries_with_exponential_backoff_then_succeeds(
    tmp_path: Path,
) -> None:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = _make_service(
        tmp_path / "queue.db",
        scheduler=scheduler,
        clock=clock,
        max_attempts=3,
        retry_base=10.0,
        retry_max=25.0,
    )
    job = service.enqueue_ingestion("paper-1").job
    calls = 0

    def flaky(_: JobRecord) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TransientJobError("upstream unavailable")

    clock.advance(1)
    retrying = service.execute_job(job.id, flaky)

    assert retrying is not None
    assert retrying.state == "retrying"
    assert retrying.attempt_count == 1
    assert retrying.last_error == "upstream unavailable"
    assert retrying.finished_at is None
    assert retrying.next_attempt_at == "2026-01-01T12:00:11+00:00"
    assert scheduler.calls[-1] == (job.id, clock.now + timedelta(seconds=10))

    # The retry task is early: it must not consume an attempt.
    early = service.execute_job(job.id, flaky)
    assert early is not None
    assert early.state == "retrying"
    assert calls == 1

    clock.advance(10)
    succeeded = service.execute_job(job.id, flaky)

    assert succeeded is not None
    assert succeeded.state == "succeeded"
    assert succeeded.attempt_count == 2
    assert succeeded.last_error is None
    assert succeeded.next_attempt_at is None
    assert succeeded.finished_at == "2026-01-01T12:00:11+00:00"
    assert calls == 2
    assert len(scheduler.calls) == 2


def test_transient_failures_backoff_is_capped_and_bounded(tmp_path: Path) -> None:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = _make_service(
        tmp_path / "queue.db",
        scheduler=scheduler,
        clock=clock,
        max_attempts=3,
        retry_base=10.0,
        retry_max=15.0,
    )
    job = service.enqueue_ingestion("paper-1").job
    calls = 0

    def always_transient(_: JobRecord) -> None:
        nonlocal calls
        calls += 1
        raise TransientJobError("still down")

    first = service.execute_job(job.id, always_transient)
    assert first is not None
    assert first.next_attempt_at == "2026-01-01T12:00:10+00:00"

    clock.advance(10)
    second = service.execute_job(job.id, always_transient)
    assert second is not None
    assert second.state == "retrying"
    assert second.attempt_count == 2
    assert second.next_attempt_at == "2026-01-01T12:00:25+00:00"

    clock.advance(15)
    third = service.execute_job(job.id, always_transient)
    assert third is not None
    assert third.state == "failed"
    assert third.attempt_count == 3
    assert third.last_error == "still down"
    assert third.finished_at == "2026-01-01T12:00:25+00:00"
    assert third.next_attempt_at is None
    assert calls == 3
    assert len(scheduler.calls) == 3

    no_more = service.execute_job(job.id, always_transient)
    assert no_more == third
    assert calls == 3


def test_permanent_failure_stops_immediately_with_error_recorded(tmp_path: Path) -> None:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = _make_service(tmp_path / "queue.db", scheduler=scheduler, clock=clock)
    job = service.enqueue_ingestion("paper-1").job
    calls = 0

    def bad_pdf(_: JobRecord) -> None:
        nonlocal calls
        calls += 1
        raise PermanentJobError("PDF is encrypted")

    clock.advance(1)
    failed = service.execute_job(job.id, bad_pdf)

    assert failed is not None
    assert failed.state == "failed"
    assert failed.attempt_count == 1
    assert failed.last_error == "PDF is encrypted"
    assert failed.finished_at == "2026-01-01T12:00:01+00:00"
    assert failed.next_attempt_at is None
    assert calls == 1
    assert scheduler.calls == [(job.id, None)]

    retried = service.execute_job(job.id, bad_pdf)
    assert retried == failed
    assert calls == 1


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TransientJobError("503"), "transient"),
        (TimeoutError("slow"), "transient"),
        (ConnectionError("reset"), "transient"),
        (PermanentJobError("bad"), "permanent"),
        (ValueError("invalid"), "permanent"),
        (RuntimeError("bug"), "permanent"),
    ],
)
def test_classify_failure(error: BaseException, expected: str) -> None:
    assert classify_failure(error) == expected


def test_retry_delay_seconds_is_bounded_exponential_backoff() -> None:
    assert retry_delay_seconds(1, base_delay_seconds=5, max_delay_seconds=60) == 5
    assert retry_delay_seconds(2, base_delay_seconds=5, max_delay_seconds=60) == 10
    assert retry_delay_seconds(3, base_delay_seconds=5, max_delay_seconds=60) == 20
    assert retry_delay_seconds(4, base_delay_seconds=5, max_delay_seconds=25) == 25
    assert retry_delay_seconds(1, base_delay_seconds=0, max_delay_seconds=25) == 0


def test_update_stage_validation_and_terminal_record(tmp_path: Path) -> None:
    clock = FakeClock()
    service = _make_service(tmp_path / "queue.db", clock=clock)
    job = service.enqueue_ingestion("paper-1").job

    with pytest.raises(ValueError, match="Unknown job stage"):
        service.update_stage(job.id, cast(JobStage, "nope"))

    succeeded = service.execute_job(job.id, lambda _: None)
    assert succeeded is not None
    after_terminal = service.update_stage(job.id, "finalize")
    assert after_terminal == succeeded
    assert service.update_stage("missing", "fetch") is None


def test_duplicate_active_jobs_are_prevented_under_concurrency(tmp_path: Path) -> None:
    path = tmp_path / "queue.db"
    JobStore(path)
    scheduler = FakeScheduler()
    clock = FakeClock()
    workers = 8
    barrier = threading.Barrier(workers)

    def enqueue(_: int) -> tuple[str, bool]:
        service = _make_service(path, scheduler=scheduler, clock=clock)
        barrier.wait(timeout=5)
        result = service.enqueue_ingestion("paper-1")
        return result.job.id, result.created

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(enqueue, range(workers)))

    job_ids = {job_id for job_id, _ in results}
    assert len(job_ids) == 1
    assert sum(1 for _, created in results if created) == 1
    assert len(scheduler.calls) == 1
    assert len(JobStore(path).list_active()) == 1


def test_queue_database_uses_wal_mode(tmp_path: Path) -> None:
    path = tmp_path / "queue.db"
    JobStore(path)

    with sqlite3.connect(path) as connection:
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]

    assert str(journal_mode).lower() == "wal"


def test_recovery_requeues_orphaned_running_job(tmp_path: Path) -> None:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = _make_service(
        tmp_path / "queue.db",
        scheduler=scheduler,
        clock=clock,
        max_attempts=2,
    )
    job = service.enqueue_ingestion("paper-1").job
    service.update_stage(job.id, "parse")
    running = service.store.start_attempt(job.id, now=clock())
    assert running is not None
    assert running.state == "running"
    scheduler.calls.clear()

    # Still fresh: default orphan age leaves it alone.
    fresh = service.recover_active_jobs(now=clock() + timedelta(seconds=10))
    assert fresh.requeued == ()
    assert fresh.scheduled == ()
    still_running = service.get_job(job.id)
    assert still_running is not None
    assert still_running.state == "running"

    clock.advance(300)
    report = service.recover_active_jobs(now=clock(), orphan_age_seconds=300)

    assert len(report.requeued) == 1
    requeued = report.requeued[0]
    assert requeued.state == "queued"
    assert requeued.stage == "resolve"
    assert requeued.attempt_count == 1
    assert requeued.last_error == ORPHANED_JOB_ERROR
    assert report.failed == ()
    assert [record.id for record in report.scheduled] == [job.id]
    assert scheduler.calls == [(job.id, None)]

    clock.advance(1)
    finished = service.execute_job(job.id, lambda _: None)
    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.attempt_count == 2


def test_recovery_fails_orphaned_job_without_attempts_left(tmp_path: Path) -> None:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = _make_service(
        tmp_path / "queue.db",
        scheduler=scheduler,
        clock=clock,
        max_attempts=1,
    )
    job = service.enqueue_ingestion("paper-1").job
    service.store.start_attempt(job.id, now=clock())
    scheduler.calls.clear()
    clock.advance(1)

    report = service.recover_active_jobs(now=clock(), orphan_age_seconds=0)

    assert report.requeued == ()
    assert report.scheduled == ()
    assert len(report.failed) == 1
    failed = report.failed[0]
    assert failed.state == "failed"
    assert failed.attempt_count == 1
    assert failed.last_error == ORPHANED_JOB_ERROR
    assert failed.finished_at == clock().isoformat()
    assert scheduler.calls == []


def test_recovery_reschedules_queued_and_retrying_jobs(tmp_path: Path) -> None:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = _make_service(
        tmp_path / "queue.db",
        scheduler=scheduler,
        clock=clock,
        max_attempts=3,
        retry_base=30.0,
    )
    queued = service.enqueue_ingestion("paper-queued").job
    retrying_job = service.enqueue_ingestion("paper-retrying").job

    def fail_transient(_: JobRecord) -> None:
        raise TransientJobError("retry later")

    retrying = service.execute_job(retrying_job.id, fail_transient)
    assert retrying is not None
    eta = clock.now + timedelta(seconds=30)
    scheduler.calls.clear()

    clock.advance(5)
    report = service.recover_active_jobs(now=clock(), orphan_age_seconds=0)

    scheduled = {record.id: record for record in report.scheduled}
    assert set(scheduled) == {queued.id, retrying_job.id}
    assert dict(scheduler.calls) == {queued.id: None, retrying_job.id: eta}


def test_queue_loss_recovery_enqueues_only_pending_papers(tmp_path: Path) -> None:
    path = tmp_path / "queue.db"
    pending_statuses: list[PaperStatus] = ["queued", "fetching", "parsing", "embedding"]
    papers = [
        make_paper_record(paper_id=f"p-{status}", status=status) for status in pending_statuses
    ] + [
        make_paper_record(paper_id="p-ready", status="ready"),
        make_paper_record(paper_id="p-stub", status="stub"),
        make_paper_record(paper_id="p-failed", status="failed"),
    ]
    repository = FakePapersRepository(papers)
    graph_snapshot = dict(repository.papers)

    old_service = _make_service(path)
    old_service.enqueue_ingestion("p-old")

    # Simulate losing the queue database (including SQLite sidecar files).
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()

    scheduler = FakeScheduler()
    clock = FakeClock()
    new_service = _make_service(path, scheduler=scheduler, clock=clock)
    assert new_service.store.list_active() == []

    report = recover_pending_ingestion(
        new_service,
        repository,
        now=clock(),
        orphan_age_seconds=0,
        page_size=1,
    )

    assert set(report.pending_paper_ids) == {f"p-{status}" for status in pending_statuses}
    assert {job.paper_id for job in report.enqueued} == {
        f"p-{status}" for status in pending_statuses
    }
    assert all(job.state == "queued" for job in report.enqueued)
    assert len(scheduler.calls) == len(pending_statuses)
    assert set(job_id for job_id, _ in scheduler.calls) == {job.id for job in report.enqueued}
    assert repository.papers == graph_snapshot


def test_recovery_does_not_duplicate_active_jobs(tmp_path: Path) -> None:
    clock = FakeClock()
    scheduler = FakeScheduler()
    service = _make_service(tmp_path / "queue.db", scheduler=scheduler, clock=clock)
    repository = FakePapersRepository([make_paper_record(paper_id="p1", status="parsing")])

    existing = service.enqueue_ingestion("p1").job
    scheduler.calls.clear()

    report = recover_pending_ingestion(service, repository, now=clock(), orphan_age_seconds=0)

    assert report.enqueued == ()
    assert [record.id for record in report.active_jobs.scheduled] == [existing.id]
    assert len(scheduler.calls) == 1
    assert len(JobStore(tmp_path / "queue.db").list_active()) == 1


def test_huey_task_round_trip_runs_job_through_worker_handler(tmp_path: Path) -> None:
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("EULE_QUEUE_DB_PATH", str(tmp_path / "module-queue.db"))
    try:
        from app.workers import huey as huey_module
    finally:
        monkeypatch.undo()

    queue_path = tmp_path / "queue.db"
    handler_calls: list[str] = []

    def handler(job: JobRecord) -> None:
        handler_calls.append(job.id)

    # Producer acts like the API: registers the task and enqueues into SQLite.
    producer = huey_module.create_huey(queue_path)
    producer_task = huey_module.register_tasks(producer)
    clock = FakeClock()
    service = JobService(
        JobStore(queue_path),
        huey_module.HueyJobScheduler(producer_task),
        clock=clock,
    )
    job = service.enqueue_ingestion("paper-1").job
    assert len(producer.storage.enqueued_items()) == 1

    # Consumer acts like the worker: same queue, its own Huey instance.
    consumer = huey_module.create_huey(queue_path)
    huey_module.register_tasks(
        consumer,
        service_provider=lambda: service,
        handler_provider=lambda: handler,
    )
    raw_tasks = consumer.storage.enqueued_items()
    task = consumer.deserialize_task(raw_tasks[0])
    consumer.execute(task)

    assert handler_calls == [job.id]
    finished = service.get_job(job.id)
    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.attempt_count == 1


def test_huey_scheduler_passes_eta_for_retry(tmp_path: Path) -> None:
    from app.workers import huey as huey_module

    queue_path = tmp_path / "queue.db"
    huey_instance = huey_module.create_huey(queue_path)
    task = huey_module.register_tasks(huey_instance)
    scheduler = huey_module.HueyJobScheduler(task)
    clock = FakeClock()
    service = JobService(JobStore(queue_path), scheduler, clock=clock, retry_base_delay_seconds=7)
    job = service.enqueue_ingestion("paper-1").job

    def fail(_: JobRecord) -> None:
        raise TransientJobError("later")

    updated = service.execute_job(job.id, fail)
    assert updated is not None
    assert updated.state == "retrying"
    assert updated.next_attempt_at == (clock() + timedelta(seconds=7)).isoformat()

    # Huey carries the retry as a task with an eta; its consumer moves it to
    # the schedule table until the backoff has elapsed.
    raw_tasks = list(huey_instance.storage.enqueued_items())
    assert len(raw_tasks) == 2
    tasks = [huey_instance.deserialize_task(raw) for raw in raw_tasks]
    etas = [task.eta.replace(tzinfo=UTC) for task in tasks if task.eta is not None]
    assert etas == [clock() + timedelta(seconds=7)]
    assert all(task.args == (job.id,) for task in tasks)


def test_build_job_service_uses_configured_queue_path_and_retry_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_QUEUE_DB_PATH", str(tmp_path / "module-queue.db"))
    from app.core.config import Settings
    from app.workers import huey as huey_module

    queue_path = tmp_path / "settings-queue.db"
    clock = FakeClock()
    settings = Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        queue_db_path=queue_path,
        job_max_attempts=5,
        job_retry_base_delay_seconds=3.0,
        job_retry_max_delay_seconds=20.0,
    )
    service = huey_module.build_job_service(settings, clock=clock)
    job = service.enqueue_ingestion("paper-1").job

    assert queue_path.exists()
    assert job.max_attempts == 5
    assert service.store.path == queue_path

    def fail(_: JobRecord) -> None:
        raise TransientJobError("retry")

    retrying = service.execute_job(job.id, fail)
    assert retrying is not None
    assert retrying.next_attempt_at == (clock() + timedelta(seconds=3)).isoformat()


def test_enqueue_embedding_backfill_is_exclusive_and_uses_queue(tmp_path: Path) -> None:
    clock = FakeClock()
    scheduler = FakeScheduler()
    service = _make_service(tmp_path / "queue.db", scheduler=scheduler, clock=clock)

    first = service.enqueue_embedding_backfill()
    second = service.enqueue_embedding_backfill()

    assert first.created is True
    assert second.created is False
    assert second.job.id == first.job.id
    job = first.job
    assert job.kind == "embedding_backfill"
    assert job.paper_id == "embedding-backfill"
    assert job.stage == "embed"
    assert job.state == "queued"
    assert scheduler.calls == [(job.id, None)]
    assert service.get_job(job.id) == job


def test_recovery_preserves_backfill_stage_after_orphan(tmp_path: Path) -> None:
    clock = FakeClock()
    scheduler = FakeScheduler()
    service = _make_service(
        tmp_path / "queue.db",
        scheduler=scheduler,
        clock=clock,
        max_attempts=2,
    )
    job = service.enqueue_embedding_backfill().job
    running = service.store.start_attempt(job.id, now=clock())
    assert running is not None
    assert running.kind == "embedding_backfill"
    scheduler.calls.clear()
    clock.advance(400)

    report = service.recover_active_jobs(now=clock(), orphan_age_seconds=300)

    assert len(report.requeued) == 1
    requeued = report.requeued[0]
    assert requeued.kind == "embedding_backfill"
    assert requeued.stage == "embed"
    assert requeued.state == "queued"
    assert scheduler.calls == [(job.id, None)]


def test_huey_task_dispatches_embedding_backfill_job_to_backfill_handler(
    tmp_path: Path,
) -> None:
    from app.workers import huey as huey_module

    queue_path = tmp_path / "queue.db"
    ingestion_calls: list[str] = []
    backfill_calls: list[str] = []

    def ingestion_handler(job: JobRecord) -> None:
        ingestion_calls.append(job.id)

    def backfill_handler(job: JobRecord) -> None:
        backfill_calls.append(job.id)

    producer = huey_module.create_huey(queue_path)
    producer_task = huey_module.register_tasks(producer)
    clock = FakeClock()
    service = JobService(
        JobStore(queue_path),
        huey_module.HueyJobScheduler(producer_task),
        clock=clock,
    )
    job = service.enqueue_embedding_backfill().job

    consumer = huey_module.create_huey(queue_path)
    huey_module.register_tasks(
        consumer,
        service_provider=lambda: service,
        handler_provider=lambda: ingestion_handler,
        backfill_handler_provider=lambda: backfill_handler,
    )
    raw_tasks = consumer.storage.enqueued_items()
    task = consumer.deserialize_task(raw_tasks[0])
    consumer.execute(task)

    assert backfill_calls == [job.id]
    assert ingestion_calls == []
    finished = service.get_job(job.id)
    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.kind == "embedding_backfill"
