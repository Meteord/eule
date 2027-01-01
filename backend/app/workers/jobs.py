"""Operational ingestion job records and lifecycle service (ADR 0007).

Job records are operational state, not a system of record: they live in the
same SQLite database as the Huey queue and are never written to Neo4j. Losing
the database only loses pending jobs and their history; incomplete papers can
be re-enqueued from their graph status.

SQLite is shared by the API and worker processes. Every write runs in a short
``BEGIN IMMEDIATE`` transaction with a partial unique index guaranteeing at
most one active (non-terminal) ingestion job per paper. Connections use WAL
mode and a busy timeout so readers and writers in both processes coexist.
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol, cast

from app.core.config import (
    DEFAULT_JOB_MAX_ATTEMPTS,
    DEFAULT_JOB_ORPHAN_AGE_SECONDS,
    DEFAULT_JOB_RETRY_BASE_DELAY_SECONDS,
    DEFAULT_JOB_RETRY_MAX_DELAY_SECONDS,
)

JobState = Literal["queued", "running", "retrying", "succeeded", "failed"]
JobStage = Literal["resolve", "fetch", "extract", "parse", "structure", "embed", "finalize"]
JobKind = Literal["ingestion", "embedding_backfill"]
FailureKind = Literal["transient", "permanent"]
JobTargetType = Literal["paper", "web_page"]

JOB_STATES: tuple[JobState, ...] = (
    "queued",
    "running",
    "retrying",
    "succeeded",
    "failed",
)
ACTIVE_JOB_STATES: tuple[JobState, ...] = ("queued", "running", "retrying")
TERMINAL_JOB_STATES: tuple[JobState, ...] = ("succeeded", "failed")
JOB_STAGES: tuple[JobStage, ...] = (
    "resolve",
    "fetch",
    "extract",
    "parse",
    "structure",
    "embed",
    "finalize",
)
DEFAULT_JOB_STAGE: JobStage = "resolve"
EMBEDDING_BACKFILL_TARGET = "embedding-backfill"
JOB_KINDS: tuple[JobKind, ...] = ("ingestion", "embedding_backfill")

ORPHANED_JOB_ERROR = "Worker stopped before the job completed"
DEFAULT_BUSY_TIMEOUT_SECONDS = 5.0

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS ingest_jobs (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    state TEXT NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    next_attempt_at TEXT,
    job_kind TEXT NOT NULL DEFAULT 'ingestion',
    target_type TEXT NOT NULL DEFAULT 'paper'
)
"""

CREATE_ACTIVE_INDEX_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS ingest_jobs_one_active_per_paper
ON ingest_jobs (paper_id)
WHERE state NOT IN ('succeeded', 'failed')
"""

_SELECT_JOB_SQL = "SELECT * FROM ingest_jobs WHERE id = ?"
_SELECT_ACTIVE_FOR_PAPER_SQL = (
    "SELECT * FROM ingest_jobs "
    "WHERE paper_id = ? AND state NOT IN ('succeeded', 'failed') "
    "ORDER BY created_at ASC, id ASC LIMIT 1"
)
_SELECT_ACTIVE_JOBS_SQL = (
    "SELECT * FROM ingest_jobs WHERE state NOT IN ('succeeded', 'failed') "
    "ORDER BY created_at ASC, id ASC"
)
_INSERT_JOB_SQL = """
INSERT INTO ingest_jobs (
    id, paper_id, stage, state, attempt_count, max_attempts, last_error,
    created_at, updated_at, started_at, finished_at, next_attempt_at, job_kind, target_type
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


class JobError(Exception):
    """Base class for classified ingestion job failures."""


class TransientJobError(JobError):
    """A failure that may succeed on retry (availability, timeouts, throttling)."""


class PermanentJobError(JobError):
    """A failure that will not succeed by retrying (invalid input, bad content)."""


class JobScheduler(Protocol):
    """Schedules a worker task for an existing job, optionally delayed."""

    def schedule(self, job_id: str, *, eta: datetime | None = None) -> None: ...


JobHandler = Callable[["JobRecord"], None]


@dataclass(frozen=True, slots=True)
class JobRecord:
    """Operational state for one ingestion job."""

    id: str
    paper_id: str
    stage: JobStage
    state: JobState
    attempt_count: int
    max_attempts: int
    last_error: str | None
    created_at: str
    updated_at: str
    started_at: str | None
    finished_at: str | None
    next_attempt_at: str | None
    kind: JobKind = "ingestion"
    target_type: JobTargetType = "paper"


@dataclass(frozen=True, slots=True)
class JobEnqueueResult:
    job: JobRecord
    created: bool


@dataclass(frozen=True, slots=True)
class JobRecoveryReport:
    """Outcome of recovering active jobs from the operational store."""

    requeued: tuple[JobRecord, ...]
    scheduled: tuple[JobRecord, ...]
    failed: tuple[JobRecord, ...]


def validate_stage(stage: str) -> JobStage:
    if stage not in JOB_STAGES:
        raise ValueError(f"Unknown job stage: {stage!r}")
    return stage


def validate_paper_id(paper_id: str) -> str:
    if not isinstance(paper_id, str) or not paper_id.strip():
        raise ValueError("paper_id must not be blank")
    return paper_id.strip()


def classify_failure(error: BaseException) -> FailureKind:
    """Classify an exception as transient or permanent.

    Explicit job errors win. Built-in timeout and connection errors are
    transient because external calls commonly surface them directly; unknown
    errors are permanent so a bug is not retried indefinitely.
    """

    if isinstance(error, PermanentJobError):
        return "permanent"
    if isinstance(error, TransientJobError):
        return "transient"
    if isinstance(error, (TimeoutError, ConnectionError)):
        return "transient"
    return "permanent"


def failure_message(error: BaseException) -> str:
    message = str(error).strip()
    return message or type(error).__name__


def retry_delay_seconds(
    attempt_count: int,
    *,
    base_delay_seconds: float,
    max_delay_seconds: float,
) -> float:
    """Exponential backoff after a failed attempt (attempt 1 waits base delay)."""

    if base_delay_seconds <= 0 or max_delay_seconds <= 0:
        return 0.0
    delay = base_delay_seconds
    for _ in range(max(0, attempt_count - 1)):
        delay *= 2
        if delay >= max_delay_seconds:
            return max_delay_seconds
    return min(delay, max_delay_seconds)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("job timestamps must be timezone-aware")
    return value.astimezone(UTC)


def _iso(value: datetime) -> str:
    return _as_utc(value).isoformat()


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _record_from_row(row: sqlite3.Row) -> JobRecord:
    keys = row.keys()
    raw_kind = row["job_kind"] if "job_kind" in keys else "ingestion"
    kind: JobKind = raw_kind if raw_kind in JOB_KINDS else "ingestion"
    return JobRecord(
        id=str(row["id"]),
        paper_id=str(row["paper_id"]),
        stage=cast(JobStage, row["stage"]),
        state=cast(JobState, row["state"]),
        attempt_count=int(row["attempt_count"]),
        max_attempts=int(row["max_attempts"]),
        last_error=row["last_error"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        next_attempt_at=row["next_attempt_at"],
        kind=kind,
        target_type=cast(JobTargetType, row["target_type"] if "target_type" in keys else "paper"),
    )


class JobStore:
    """SQLite persistence for operational job records.

    Connections are opened per operation so API and worker threads/processes
    never share a connection object and all writes stay short and explicit.
    """

    def __init__(
        self,
        path: Path,
        *,
        busy_timeout_seconds: float = DEFAULT_BUSY_TIMEOUT_SECONDS,
    ) -> None:
        if busy_timeout_seconds < 0:
            raise ValueError("busy_timeout_seconds must be non-negative")
        self._path = Path(path)
        self._busy_timeout_seconds = busy_timeout_seconds
        self._initialize()

    @property
    def path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path,
            timeout=self._busy_timeout_seconds,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        timeout_ms = int(self._busy_timeout_seconds * 1000)
        connection.execute(f"PRAGMA busy_timeout = {timeout_ms}")
        return connection

    @contextmanager
    def _read_connection(self) -> Generator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _write_transaction(self) -> Generator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            else:
                connection.execute("COMMIT")
        finally:
            connection.close()

    def _initialize(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            self._enable_wal(connection)
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(CREATE_TABLE_SQL)
                columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(ingest_jobs)").fetchall()
                }
                if "job_kind" not in columns:
                    connection.execute(
                        "ALTER TABLE ingest_jobs "
                        "ADD COLUMN job_kind TEXT NOT NULL DEFAULT 'ingestion'"
                    )
                if "target_type" not in columns:
                    connection.execute(
                        "ALTER TABLE ingest_jobs "
                        "ADD COLUMN target_type TEXT NOT NULL DEFAULT 'paper'"
                    )
                connection.execute(CREATE_ACTIVE_INDEX_SQL)
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            else:
                connection.execute("COMMIT")
        finally:
            connection.close()

    def _enable_wal(self, connection: sqlite3.Connection) -> None:
        # Switching to WAL can briefly contend with the other process opening
        # the same file; retry like Huey's SQLite storage does.
        deadline = time.monotonic() + self._busy_timeout_seconds
        while True:
            try:
                connection.execute("PRAGMA journal_mode = WAL").fetchone()
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)

    def get(self, job_id: str) -> JobRecord | None:
        with self._read_connection() as connection:
            row = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
        return _record_from_row(row) if row is not None else None

    def get_active_for_paper(self, paper_id: str) -> JobRecord | None:
        with self._read_connection() as connection:
            row = connection.execute(_SELECT_ACTIVE_FOR_PAPER_SQL, (paper_id,)).fetchone()
        return _record_from_row(row) if row is not None else None

    def create_or_get_active(
        self,
        paper_id: str,
        *,
        stage: JobStage,
        max_attempts: int,
        now: datetime,
        job_kind: JobKind = "ingestion",
        target_type: JobTargetType = "paper",
    ) -> tuple[JobRecord, bool]:
        now_iso = _iso(now)
        with self._write_transaction() as connection:
            existing = connection.execute(_SELECT_ACTIVE_FOR_PAPER_SQL, (paper_id,)).fetchone()
            if existing is not None:
                return _record_from_row(existing), False
            job_id = str(uuid.uuid4())
            connection.execute(
                _INSERT_JOB_SQL,
                (
                    job_id,
                    paper_id,
                    stage,
                    "queued",
                    0,
                    max_attempts,
                    None,
                    now_iso,
                    now_iso,
                    None,
                    None,
                    None,
                    job_kind,
                    target_type,
                ),
            )
            row = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            assert row is not None
            return _record_from_row(row), True

    def start_attempt(self, job_id: str, *, now: datetime) -> JobRecord | None:
        now_iso = _iso(now)
        with self._write_transaction() as connection:
            row = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            if row is None:
                return None
            state = cast(JobState, row["state"])
            if state not in ("queued", "retrying"):
                return None
            next_attempt_at = row["next_attempt_at"]
            if (
                state == "retrying"
                and next_attempt_at is not None
                and _parse_iso(str(next_attempt_at)) > _as_utc(now)
            ):
                return None
            attempt_count = int(row["attempt_count"]) + 1
            max_attempts = int(row["max_attempts"])
            if attempt_count > max_attempts:
                return None
            started_at = row["started_at"] or now_iso
            connection.execute(
                "UPDATE ingest_jobs SET state = 'running', attempt_count = ?, "
                "updated_at = ?, started_at = ?, next_attempt_at = NULL "
                "WHERE id = ? AND state IN ('queued', 'retrying')",
                (attempt_count, now_iso, started_at, job_id),
            )
            updated = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            return _record_from_row(updated) if updated is not None else None

    def update_stage(self, job_id: str, *, stage: JobStage, now: datetime) -> JobRecord | None:
        now_iso = _iso(now)
        with self._write_transaction() as connection:
            row = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            if row is None:
                return None
            if row["state"] in TERMINAL_JOB_STATES:
                return _record_from_row(row)
            connection.execute(
                "UPDATE ingest_jobs SET stage = ?, updated_at = ? WHERE id = ?",
                (stage, now_iso, job_id),
            )
            updated = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            return _record_from_row(updated) if updated is not None else None

    def mark_succeeded(self, job_id: str, *, now: datetime) -> JobRecord | None:
        now_iso = _iso(now)
        with self._write_transaction() as connection:
            row = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            if row is None or row["state"] != "running":
                return None
            connection.execute(
                "UPDATE ingest_jobs SET state = 'succeeded', last_error = NULL, "
                "updated_at = ?, finished_at = ?, next_attempt_at = NULL "
                "WHERE id = ? AND state = 'running'",
                (now_iso, now_iso, job_id),
            )
            updated = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            return _record_from_row(updated) if updated is not None else None

    def mark_retrying(
        self,
        job_id: str,
        *,
        error: str,
        next_attempt_at: datetime,
        now: datetime,
    ) -> JobRecord | None:
        now_iso = _iso(now)
        with self._write_transaction() as connection:
            row = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            if row is None or row["state"] != "running":
                return None
            connection.execute(
                "UPDATE ingest_jobs SET state = 'retrying', last_error = ?, "
                "updated_at = ?, finished_at = NULL, next_attempt_at = ? "
                "WHERE id = ? AND state = 'running'",
                (error, now_iso, _iso(next_attempt_at), job_id),
            )
            updated = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            return _record_from_row(updated) if updated is not None else None

    def mark_failed(self, job_id: str, *, error: str, now: datetime) -> JobRecord | None:
        now_iso = _iso(now)
        with self._write_transaction() as connection:
            row = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            if row is None or row["state"] != "running":
                return None
            connection.execute(
                "UPDATE ingest_jobs SET state = 'failed', last_error = ?, "
                "updated_at = ?, finished_at = ?, next_attempt_at = NULL "
                "WHERE id = ? AND state = 'running'",
                (error, now_iso, now_iso, job_id),
            )
            updated = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
            return _record_from_row(updated) if updated is not None else None

    def list_active(self) -> list[JobRecord]:
        with self._read_connection() as connection:
            rows = connection.execute(_SELECT_ACTIVE_JOBS_SQL).fetchall()
        return [_record_from_row(row) for row in rows]

    def reset_orphaned_running(
        self,
        *,
        now: datetime,
        stale_before: datetime,
    ) -> tuple[list[JobRecord], list[JobRecord]]:
        """Reset or fail running jobs whose worker is assumed gone.

        Returns ``(requeued, failed)`` records after the transition. An orphaned
        job with attempts left becomes queued for another attempt; one that
        already used all attempts is marked failed instead of looping forever.
        """

        now_iso = _iso(now)
        stale_before_iso = _iso(stale_before)
        requeued: list[JobRecord] = []
        failed: list[JobRecord] = []
        with self._write_transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM ingest_jobs WHERE state = 'running' AND updated_at <= ? "
                "ORDER BY created_at ASC, id ASC",
                (stale_before_iso,),
            ).fetchall()
            for row in rows:
                job_id = str(row["id"])
                if int(row["attempt_count"]) >= int(row["max_attempts"]):
                    connection.execute(
                        "UPDATE ingest_jobs SET state = 'failed', last_error = ?, "
                        "updated_at = ?, finished_at = ?, next_attempt_at = NULL "
                        "WHERE id = ? AND state = 'running'",
                        (ORPHANED_JOB_ERROR, now_iso, now_iso, job_id),
                    )
                    failed_row = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
                    if failed_row is not None:
                        failed.append(_record_from_row(failed_row))
                else:
                    connection.execute(
                        "UPDATE ingest_jobs SET state = 'queued', "
                        "stage = CASE WHEN job_kind = 'embedding_backfill' "
                        "THEN 'embed' ELSE ? END, "
                        "last_error = ?, updated_at = ?, finished_at = NULL, "
                        "next_attempt_at = NULL "
                        "WHERE id = ? AND state = 'running'",
                        (DEFAULT_JOB_STAGE, ORPHANED_JOB_ERROR, now_iso, job_id),
                    )
                    requeued_row = connection.execute(_SELECT_JOB_SQL, (job_id,)).fetchone()
                    if requeued_row is not None:
                        requeued.append(_record_from_row(requeued_row))
        return requeued, failed


class JobService:
    """Shared lifecycle service used by the API and the worker."""

    def __init__(
        self,
        store: JobStore,
        scheduler: JobScheduler,
        *,
        max_attempts: int = DEFAULT_JOB_MAX_ATTEMPTS,
        retry_base_delay_seconds: float = DEFAULT_JOB_RETRY_BASE_DELAY_SECONDS,
        retry_max_delay_seconds: float = DEFAULT_JOB_RETRY_MAX_DELAY_SECONDS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if retry_base_delay_seconds < 0 or retry_max_delay_seconds < 0:
            raise ValueError("retry delays must be non-negative")
        self._store = store
        self._scheduler = scheduler
        self._max_attempts = max_attempts
        self._retry_base_delay_seconds = retry_base_delay_seconds
        self._retry_max_delay_seconds = retry_max_delay_seconds
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def store(self) -> JobStore:
        return self._store

    def _now(self) -> datetime:
        return _as_utc(self._clock())

    def get_job(self, job_id: str) -> JobRecord | None:
        return self._store.get(job_id)

    def get_active_job(self, paper_id: str) -> JobRecord | None:
        return self._store.get_active_for_paper(validate_paper_id(paper_id))

    def enqueue_ingestion(
        self,
        paper_id: str,
        *,
        stage: JobStage = DEFAULT_JOB_STAGE,
    ) -> JobEnqueueResult:
        """Ensure one active ingestion job exists for a paper and schedule it.

        Re-requesting while an active job exists returns that job unchanged
        instead of creating or scheduling a duplicate.
        """

        normalized_paper_id = validate_paper_id(paper_id)
        normalized_stage = validate_stage(stage)
        now = self._now()
        job, created = self._store.create_or_get_active(
            normalized_paper_id,
            stage=normalized_stage,
            max_attempts=self._max_attempts,
            now=now,
        )
        if created:
            self._scheduler.schedule(job.id, eta=None)
        return JobEnqueueResult(job=job, created=created)

    def enqueue_web_page(self, page_id: str, *, refresh: bool = False) -> JobEnqueueResult:
        """Ensure one active fetch/extract job exists for a web page."""

        del refresh  # The worker always re-fetches the stored URL.
        normalized = validate_paper_id(page_id)
        now = self._now()
        job, created = self._store.create_or_get_active(
            normalized,
            stage="fetch",
            max_attempts=self._max_attempts,
            now=now,
            target_type="web_page",
        )
        if created:
            self._scheduler.schedule(job.id, eta=None)
        return JobEnqueueResult(job=job, created=created)

    def enqueue_embedding_backfill(self) -> JobEnqueueResult:
        """Ensure one active embedding backfill job exists and schedule it.

        Backfill jobs share the operational job store and queue. At most one
        active backfill job exists; calling again returns it unchanged.
        """

        now = self._now()
        job, created = self._store.create_or_get_active(
            EMBEDDING_BACKFILL_TARGET,
            stage="embed",
            max_attempts=self._max_attempts,
            now=now,
            job_kind="embedding_backfill",
        )
        if created:
            self._scheduler.schedule(job.id, eta=None)
        return JobEnqueueResult(job=job, created=created)

    def update_stage(self, job_id: str, stage: JobStage) -> JobRecord | None:
        normalized_stage = validate_stage(stage)
        return self._store.update_stage(job_id, stage=normalized_stage, now=self._now())

    def execute_job(self, job_id: str, handler: JobHandler) -> JobRecord | None:
        """Run one attempt of a job with the given stage handler."""

        job = self._store.start_attempt(job_id, now=self._now())
        if job is None:
            return self._store.get(job_id)
        try:
            handler(job)
        except Exception as exc:  # noqa: BLE001 - failures are classified and recorded
            return self._handle_failure(job, exc)
        return self._store.mark_succeeded(job.id, now=self._now())

    def _handle_failure(self, job: JobRecord, error: BaseException) -> JobRecord | None:
        now = self._now()
        message = failure_message(error)
        kind = classify_failure(error)
        if kind == "transient" and job.attempt_count < job.max_attempts:
            delay = retry_delay_seconds(
                job.attempt_count,
                base_delay_seconds=self._retry_base_delay_seconds,
                max_delay_seconds=self._retry_max_delay_seconds,
            )
            next_attempt_at = now + timedelta(seconds=delay)
            updated = self._store.mark_retrying(
                job.id,
                error=message,
                next_attempt_at=next_attempt_at,
                now=now,
            )
            if updated is not None:
                self._scheduler.schedule(job.id, eta=next_attempt_at)
            return updated
        return self._store.mark_failed(job.id, error=message, now=now)

    def recover_active_jobs(
        self,
        *,
        now: datetime | None = None,
        orphan_age_seconds: float = DEFAULT_JOB_ORPHAN_AGE_SECONDS,
    ) -> JobRecoveryReport:
        """Recover active jobs, including ones orphaned by a worker crash.

        Running jobs that have not been updated within ``orphan_age_seconds``
        are reset to queued (or failed when attempts are exhausted). Every
        queued/retrying job is (re)scheduled so a lost Huey task or stale queue
        does not strand it.
        """

        if orphan_age_seconds < 0:
            raise ValueError("orphan_age_seconds must be non-negative")
        resolved_now = _as_utc(now) if now is not None else self._now()
        stale_before = resolved_now - timedelta(seconds=orphan_age_seconds)
        requeued, failed = self._store.reset_orphaned_running(
            now=resolved_now,
            stale_before=stale_before,
        )
        scheduled: list[JobRecord] = []
        for job in self._store.list_active():
            if job.state == "running":
                # A fresh running job belongs to a live worker.
                continue
            eta: datetime | None = None
            if job.state == "retrying" and job.next_attempt_at is not None:
                candidate = _parse_iso(job.next_attempt_at)
                if candidate > resolved_now:
                    eta = candidate
            self._scheduler.schedule(job.id, eta=eta)
            scheduled.append(job)
        return JobRecoveryReport(
            requeued=tuple(requeued),
            scheduled=tuple(scheduled),
            failed=tuple(failed),
        )
