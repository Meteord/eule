"""Huey worker runtime backed by the shared SQLite queue database (ADR 0007).

Run the worker from the repository root with::

    cd backend
    uv run huey_consumer app.workers.huey -w 2

The API and worker both build :class:`app.workers.jobs.JobService` on the same
SQLite file. Huey only carries task notifications; ``ingest_jobs`` rows hold
the observable operational state.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from huey import SqliteHuey

from app.core.config import (
    DEFAULT_JOB_MAX_ATTEMPTS,
    DEFAULT_JOB_RETRY_BASE_DELAY_SECONDS,
    DEFAULT_JOB_RETRY_MAX_DELAY_SECONDS,
    Settings,
    resolve_queue_db_path,
)
from app.workers.jobs import JobHandler, JobRecord, JobService, JobStore

HUEY_QUEUE_NAME = "eule"


def create_huey(queue_db_path: Path) -> SqliteHuey:
    """Create the Huey instance for a SQLite queue database path."""

    queue_db_path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteHuey(
        name=HUEY_QUEUE_NAME,
        filename=str(queue_db_path),
        results=False,
        utc=True,
        timeout=5,
        journal_mode="wal",
    )


class HueyJobScheduler:
    """Adapts a Huey task wrapper to the job service scheduler protocol."""

    def __init__(self, task: Any) -> None:
        self._task = task

    def schedule(self, job_id: str, *, eta: datetime | None = None) -> None:
        if eta is None:
            self._task(job_id)
        else:
            self._task.schedule(args=(job_id,), eta=eta)


def _noop_ingest_handler(job: JobRecord) -> None:
    """Placeholder stage handler until pipeline stages are wired in later issues."""

    del job


_handler_lock = threading.Lock()
_ingest_handler: JobHandler | None = None
_embedding_backfill_handler: JobHandler | None = None
_web_page_handler: JobHandler | None = None


def get_ingest_handler() -> JobHandler:
    with _handler_lock:
        return _ingest_handler or _noop_ingest_handler


def set_ingest_handler(handler: JobHandler | None) -> None:
    """Set the stage handler the worker task executes (tests and pipeline wiring)."""

    global _ingest_handler
    with _handler_lock:
        _ingest_handler = handler


def get_web_page_handler() -> JobHandler | None:
    with _handler_lock:
        return _web_page_handler


def set_web_page_handler(handler: JobHandler | None) -> None:
    """Set the handler used for web page fetch/extract jobs (tests and wiring)."""

    global _web_page_handler
    with _handler_lock:
        _web_page_handler = handler


def get_embedding_backfill_handler() -> JobHandler | None:
    with _handler_lock:
        return _embedding_backfill_handler


def set_embedding_backfill_handler(handler: JobHandler | None) -> None:
    """Set the embedding backfill handler the worker task executes."""

    global _embedding_backfill_handler
    with _handler_lock:
        _embedding_backfill_handler = handler


@lru_cache(maxsize=1)
def _default_ingest_runtime() -> tuple[Settings, Any, Any, Any, Any]:
    """Lazily build graph/storage/HTTP resources for the real worker process."""

    from app.graph.driver import Neo4jClient
    from app.graph.papers import PapersRepository
    from app.ingest.http import UrllibHttpClient
    from app.storage import create_blob_store

    settings = Settings()
    client = Neo4jClient.from_settings(settings)
    return (
        settings,
        client,
        PapersRepository(client),
        create_blob_store(settings),
        UrllibHttpClient(),
    )


def _default_handler_for(service: JobService) -> JobHandler:
    from app.ingest.runtime import build_ingestion_handler

    settings, client, papers_repository, blob_store, http = _default_ingest_runtime()
    return build_ingestion_handler(
        settings=settings,
        papers_repository=papers_repository,
        blob_store=blob_store,
        job_service=service,
        http=http,
        graph_client=client,
    )


def _default_embedding_backfill_handler(_service: JobService) -> JobHandler:
    from app.graph.driver import Neo4jClient
    from app.search.backfill import EmbeddingBackfillJobHandler
    from app.search.factory import build_embedding_service
    from app.storage import create_blob_store

    settings = Settings()
    client = Neo4jClient.from_settings(settings)
    blob_store = create_blob_store(settings)
    embedding_service = build_embedding_service(
        settings,
        client=client,
        blob_store=blob_store,
    )
    return EmbeddingBackfillJobHandler(embedding_service)


def _default_web_page_handler_for(service: JobService) -> JobHandler:
    from app.graph.web_pages import WebPagesRepository
    from app.ingest.runtime import build_web_page_handler_runtime

    settings, client, _papers, blob_store, _http = _default_ingest_runtime()
    return build_web_page_handler_runtime(
        settings=settings,
        pages_repository=WebPagesRepository(client),
        blob_store=blob_store,
        job_service=service,
        graph_client=client,
    )


def _resolve_web_page_handler(service: JobService) -> JobHandler:
    with _handler_lock:
        override = _web_page_handler
    if override is not None:
        return override
    return _default_web_page_handler_for(service)


def _resolve_handler(service: JobService) -> JobHandler:
    with _handler_lock:
        override = _ingest_handler
    if override is not None:
        return override
    return _default_handler_for(service)


def _resolve_embedding_backfill_handler(service: JobService) -> JobHandler:
    override = get_embedding_backfill_handler()
    if override is not None:
        return override
    return _default_embedding_backfill_handler(service)


def register_tasks(
    target_huey: SqliteHuey,
    *,
    service_provider: Callable[[], JobService] | None = None,
    handler_provider: Callable[[], JobHandler] | None = None,
    backfill_handler_provider: Callable[[], JobHandler] | None = None,
) -> Any:
    """Register the worker task dispatching ingestion and backfill jobs."""

    @target_huey.task()
    def run_ingest_job(job_id: str) -> None:
        service = service_provider() if service_provider is not None else get_job_service()
        record = service.get_job(job_id)
        if record is not None and record.kind == "embedding_backfill":
            handler = (
                backfill_handler_provider()
                if backfill_handler_provider is not None
                else _resolve_embedding_backfill_handler(service)
            )
        elif record is not None and record.target_type == "web_page":
            handler = _resolve_web_page_handler(service)
        else:
            handler = (
                handler_provider() if handler_provider is not None else _resolve_handler(service)
            )
        service.execute_job(job_id, handler)

    return run_ingest_job


_module_queue_path = resolve_queue_db_path()
huey = create_huey(_module_queue_path)
run_ingest_job = register_tasks(huey)


def build_job_service(
    settings: Settings | None = None,
    *,
    clock: Callable[[], datetime] | None = None,
) -> JobService:
    """Build the shared job service for the configured queue database."""

    if settings is None:
        queue_db_path = resolve_queue_db_path()
        max_attempts = DEFAULT_JOB_MAX_ATTEMPTS
        retry_base = DEFAULT_JOB_RETRY_BASE_DELAY_SECONDS
        retry_max = DEFAULT_JOB_RETRY_MAX_DELAY_SECONDS
    else:
        queue_db_path = settings.queue_db_path
        max_attempts = settings.job_max_attempts
        retry_base = settings.job_retry_base_delay_seconds
        retry_max = settings.job_retry_max_delay_seconds

    if queue_db_path == _module_queue_path:
        task = run_ingest_job
    else:
        queue_huey = create_huey(queue_db_path)
        task = register_tasks(queue_huey)

    return JobService(
        JobStore(queue_db_path),
        HueyJobScheduler(task),
        max_attempts=max_attempts,
        retry_base_delay_seconds=retry_base,
        retry_max_delay_seconds=retry_max,
        clock=clock,
    )


def get_job_service() -> JobService:
    """Return the module-level worker job service."""

    return build_job_service(None)
