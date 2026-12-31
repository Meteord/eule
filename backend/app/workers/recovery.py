"""Recovery of orphaned jobs and incomplete papers (ADR 0007).

The queue database is not a system of record. If it is lost, or a worker
crashes mid-job, calling :func:`recover_pending_ingestion` requeues active job
records and enqueues papers whose graph status is still pending.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.core.config import DEFAULT_JOB_ORPHAN_AGE_SECONDS
from app.graph.papers import PaperRepositoryProtocol, PaperStatus
from app.workers.jobs import JobRecord, JobRecoveryReport, JobService

PENDING_PAPER_STATUSES: tuple[PaperStatus, ...] = (
    "queued",
    "fetching",
    "parsing",
    "embedding",
)
_RECOVERY_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class PendingRecoveryResult:
    active_jobs: JobRecoveryReport
    pending_paper_ids: tuple[str, ...]
    enqueued: tuple[JobRecord, ...]


def _pending_paper_ids(
    papers_repository: PaperRepositoryProtocol,
    *,
    page_size: int = _RECOVERY_PAGE_SIZE,
) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for status in PENDING_PAPER_STATUSES:
        offset = 0
        while True:
            page = papers_repository.list(status=status, limit=page_size, offset=offset)
            for paper in page.items:
                if paper.id not in seen:
                    seen.add(paper.id)
                    ordered.append(paper.id)
            offset += len(page.items)
            if not page.items or offset >= page.total:
                break
    return ordered


def recover_pending_ingestion(
    job_service: JobService,
    papers_repository: PaperRepositoryProtocol,
    *,
    now: datetime | None = None,
    orphan_age_seconds: float = DEFAULT_JOB_ORPHAN_AGE_SECONDS,
    page_size: int = _RECOVERY_PAGE_SIZE,
) -> PendingRecoveryResult:
    """Recover active jobs and re-enqueue papers left in a pending status.

    Only reads paper status from the graph; existing graph data is untouched.
    """

    active_report = job_service.recover_active_jobs(
        now=now,
        orphan_age_seconds=orphan_age_seconds,
    )
    pending_ids = _pending_paper_ids(papers_repository, page_size=page_size)
    enqueued: list[JobRecord] = []
    for paper_id in pending_ids:
        result = job_service.enqueue_ingestion(paper_id)
        if result.created:
            enqueued.append(result.job)
    return PendingRecoveryResult(
        active_jobs=active_report,
        pending_paper_ids=tuple(pending_ids),
        enqueued=tuple(enqueued),
    )
