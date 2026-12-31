"""Idempotent embedding backfill for missing or stale vectors.

The backfill job walks every configured space's covered labels and embeds only
nodes that have no vector in the space or whose ``embedding_meta`` names a
different producing model. Provider calls are batched per space/label, writes
go through the embedding store, and user data fields are never changed.
Running the job repeatedly is safe: once a node's vector and metadata match
the registry it is left untouched.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.config import Settings
from app.search.provider import (
    EmbeddingPermanentError,
    EmbeddingTransientError,
)
from app.search.registry import EmbeddingSpaceSpec
from app.search.service import (
    EmbeddingCount,
    EmbeddingService,
)
from app.workers.jobs import (
    JobEnqueueResult,
    JobRecord,
    PermanentJobError,
    TransientJobError,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BackfillSpaceReport:
    space: str
    counts: tuple[EmbeddingCount, ...] = ()
    skipped: int = 0

    @property
    def total_embedded(self) -> int:
        return sum(count.embedded for count in self.counts)


@dataclass(frozen=True, slots=True)
class BackfillReport:
    spaces: tuple[BackfillSpaceReport, ...] = ()

    @property
    def total_embedded(self) -> int:
        return sum(space.total_embedded for space in self.spaces)

    def space_report(self, name: str) -> BackfillSpaceReport | None:
        for report in self.spaces:
            if report.space == name:
                return report
        return None


class EmbeddingBackfillService:
    """Find missing/stale vectors and fill them space by space."""

    def __init__(self, embedding_service: EmbeddingService) -> None:
        self._embedding_service = embedding_service

    def run(self, *, spaces: Sequence[str] | None = None) -> BackfillReport:
        registry = self._embedding_service.registry
        selected: tuple[EmbeddingSpaceSpec, ...]
        if spaces is None:
            selected = registry.spaces
        else:
            requested = list(dict.fromkeys(spaces))
            selected = tuple(registry.require(name) for name in requested)
        reports: list[BackfillSpaceReport] = []
        for space in selected:
            summary = self._embedding_service.embed_space(
                space.name,
                only_missing_or_stale=True,
            )
            report = BackfillSpaceReport(
                space=space.name,
                counts=summary.counts,
                skipped=summary.skipped,
            )
            reports.append(report)
            logger.info(
                "Embedding backfill space=%s embedded=%d skipped=%d",
                space.name,
                report.total_embedded,
                report.skipped,
            )
        return BackfillReport(spaces=tuple(reports))


class EmbeddingBackfillJobHandler:
    """Queue job handler for the idempotent embedding backfill."""

    def __init__(
        self,
        embedding_service: EmbeddingService,
        *,
        spaces: Sequence[str] | None = None,
    ) -> None:
        self._service = EmbeddingBackfillService(embedding_service)
        self._spaces = tuple(spaces) if spaces is not None else None
        self.last_report: BackfillReport | None = None

    def __call__(self, job: JobRecord) -> None:
        logger.info("Starting embedding backfill job %s", job.id)
        try:
            report = self._service.run(spaces=self._spaces)
        except EmbeddingTransientError as exc:
            raise TransientJobError(str(exc)) from exc
        except EmbeddingPermanentError as exc:
            raise PermanentJobError(str(exc)) from exc
        self.last_report = report
        logger.info(
            "Finished embedding backfill job %s: embedded=%d",
            job.id,
            report.total_embedded,
        )


def enqueue_embedding_backfill(settings: Settings | None = None) -> JobEnqueueResult:
    """Enqueue one active embedding backfill job on the shared worker queue."""

    from app.workers.huey import build_job_service

    service = build_job_service(settings)
    return service.enqueue_embedding_backfill()


def main() -> None:
    result = enqueue_embedding_backfill()
    state = "queued" if result.created else "already active"
    print(f"Embedding backfill job {result.job.id} {state}")


if __name__ == "__main__":
    main()
