from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.graph.papers import PaperStatus, PaperUpsertInput, PendingMetadata, PendingSource
from app.graph.structure import PaperStructure
from app.ingest.handler import IngestionJobHandler
from app.ingest.http import HttpClient
from app.ingest.parsing import (
    DocumentProvenance,
    GrobidResponse,
    MistralOcrResponse,
    ParsedDocument,
    ParsedMetadata,
    ParsedSection,
    ParserTimeoutError,
    build_document_parsing_pipeline,
)
from app.ingest.sources import SourceResolver
from app.search.service import EmbeddingService
from app.storage import BlobStore, FilesystemBlobStore
from app.workers.jobs import JobService, JobStore
from tests.fakes import FakePapersRepository, make_paper_record
from tests.ingest_fakes import (
    FakeGrobidTransport,
    FakeHttpClient,
    FakeHttpResponse,
    FakeMistralOcrTransport,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TEI_FIXTURE = (FIXTURES / "grobid" / "fulltext_article.tei.xml").read_bytes()
BORN_DIGITAL_PDF = (FIXTURES / "pdf" / "born_digital_with_figure.pdf").read_bytes()
OPENALEX_DOI_URL = "https://api.openalex.org/works/doi:10.1000/abc"
OPENALEX_PAYLOAD: dict[str, Any] = {
    "id": "https://openalex.org/W2741809807",
    "doi": "https://doi.org/10.1000/ABC",
    "display_name": "Worker Title",
    "publication_year": 2024,
    "primary_location": {"source": {"display_name": "Worker Venue"}},
    "abstract_inverted_index": {"Worker": [0], "abstract": [1]},
    "best_oa_location": {"pdf_url": None},
    "locations": [],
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


class ScriptedParsingPipeline:
    def __init__(self, outcomes: list[ParsedDocument | BaseException]) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[str] = []

    def parse_stored_pdf(self, pdf_blob: str) -> ParsedDocument:
        self.calls.append(pdf_blob)
        if not self.outcomes:
            raise AssertionError("ScriptedParsingPipeline has no remaining outcomes")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class RecordingStructureWriter:
    def __init__(self, papers: FakePapersRepository) -> None:
        self._papers = papers
        self.calls: list[PaperStructure] = []
        self.latest: dict[str, PaperStructure] = {}

    def replace_paper_structure(self, paper_id: str, structure: PaperStructure) -> None:
        self.calls.append(structure)
        self.latest[paper_id] = structure


def _service(tmp_path: Path, *, max_attempts: int = 3) -> tuple[JobService, FakeClock]:
    clock = FakeClock()
    service = JobService(
        JobStore(tmp_path / "queue.db"),
        FakeScheduler(),
        max_attempts=max_attempts,
        retry_base_delay_seconds=10.0,
        retry_max_delay_seconds=60.0,
        clock=clock,
    )
    return service, clock


def _parsing_pipeline(blob_store: BlobStore):
    settings = Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        ingest_min_text_tokens=5,
        ingest_min_pdf_text_tokens=5,
    )
    return build_document_parsing_pipeline(
        settings=settings,
        blob_store=blob_store,
        transport=FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE)),
        ocr_transport=FakeMistralOcrTransport(
            response=MistralOcrResponse(status_code=200, body=b"{}")
        ),
        ocr_sleep=lambda _: None,
    )


def _handler(
    *,
    repository: FakePapersRepository,
    service: JobService,
    blob_store: BlobStore,
    http: HttpClient | None = None,
    parsing_pipeline: Any = None,
    structure_writer: Any = None,
    embedding_service: EmbeddingService | None = None,
) -> IngestionJobHandler:
    return IngestionJobHandler(
        papers_repository=repository,
        blob_store=blob_store,
        job_service=service,
        http=http or FakeHttpClient(),
        source_resolver=SourceResolver(),
        parsing_pipeline=parsing_pipeline,
        structure_writer=structure_writer,
        embedding_service=embedding_service,
        max_pdf_bytes=1024 * 1024,
        max_metadata_bytes=1024 * 1024,
        timeout=5.0,
    )


def _simple_document() -> ParsedDocument:
    return ParsedDocument(
        metadata=ParsedMetadata(
            title="Parsed Title",
            abstract="Parsed abstract",
            authors=(),
            venue="Parsed Venue",
            year=2025,
        ),
        sections=(
            ParsedSection(
                kind="introduction",
                title="Introduction",
                order=0,
                text="Alpha beta gamma delta epsilon.",
            ),
        ),
        provenance=DocumentProvenance(parser="grobid"),
    )


def _queued_target(
    repository: FakePapersRepository,
    *,
    status: PaperStatus = "stub",
    pending: PendingSource,
    **paper_fields: Any,
):
    created = repository.upsert(
        PaperUpsertInput(
            title=paper_fields.pop("title", "Stub title"),
            venue=paper_fields.pop("venue", None),
            year=paper_fields.pop("year", None),
            abstract=paper_fields.pop("abstract", None),
            doi=paper_fields.pop("doi", None),
            arxiv_id=paper_fields.pop("arxiv_id", None),
            openalex_id=paper_fields.pop("openalex_id", None),
            status=status,
        )
    ).paper
    updated = repository.set_pending_source(
        created.id,
        PendingSource(
            source=pending.source,
            value=pending.value,
            identifier_kind=pending.identifier_kind,
            pdf_blob=pending.pdf_blob,
            metadata=pending.metadata,
            previous_status=(
                pending.previous_status if pending.previous_status is not None else status
            ),
        ),
        status="queued",
    )
    assert updated is not None
    return updated


def test_targeted_upload_matching_identifiers_upgrades_stub_and_keeps_manual_metadata(
    tmp_path: Path,
) -> None:
    service, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    blob_key = blob_store.put_bytes(BORN_DIGITAL_PDF)
    target = _queued_target(
        repository,
        pending=PendingSource(
            source="upload",
            pdf_blob=blob_key,
            previous_status="stub",
        ),
        title="Stub title",
        doi="10.1000/eule.2024.001",
    )
    manual = repository.update_manual_metadata(target.id, {"title": "Manual title"})
    assert manual is not None
    job = service.enqueue_ingestion(target.id).job
    writer = RecordingStructureWriter(repository)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=_parsing_pipeline(blob_store),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    paper = repository.get(target.id)
    assert paper is not None
    assert paper.id == target.id
    assert paper.status == "ready"
    assert paper.pending_source is None
    assert paper.source == "upload"
    assert paper.pdf_blob == blob_key
    assert paper.doi == "10.1000/eule.2024.001"
    assert paper.arxiv_id == "2101.00001"
    assert paper.title == "Manual title"
    assert paper.auto_title == "Fixture Paper on Structured Parsing"
    assert paper.manual_fields == ("title",)
    assert len(writer.calls) == 1


def test_targeted_upload_conflicting_parsed_identifiers_leaves_stub_unchanged(
    tmp_path: Path,
) -> None:
    service, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    target = _queued_target(
        repository,
        pending=PendingSource(
            source="upload",
            pdf_blob=blob_store.put_bytes(BORN_DIGITAL_PDF),
            previous_status="stub",
        ),
        title="Original stub",
        doi="10.1000/different",
    )
    before = repository.get(target.id)
    assert before is not None
    job = service.enqueue_ingestion(target.id).job
    writer = RecordingStructureWriter(repository)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=_parsing_pipeline(blob_store),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "structure"
    assert finished.last_error is not None
    assert "10.1000/eule.2024.001" in finished.last_error
    paper = repository.get(target.id)
    assert paper is not None
    assert paper.status == "stub"
    assert paper.pending_source is None
    assert paper.title == "Original stub"
    assert paper.doi == "10.1000/different"
    assert paper.arxiv_id is None
    assert paper.source is None
    assert paper.pdf_blob is None
    assert writer.calls == []


def test_targeted_upload_identifier_owned_by_another_paper_is_permanent_conflict(
    tmp_path: Path,
) -> None:
    service, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    owner = make_paper_record(paper_id="owner", doi="10.1000/eule.2024.001", status="ready")
    repository = FakePapersRepository([owner])
    target = _queued_target(
        repository,
        pending=PendingSource(
            source="upload",
            pdf_blob=blob_store.put_bytes(BORN_DIGITAL_PDF),
            previous_status="stub",
        ),
        title="Original stub",
    )
    job = service.enqueue_ingestion(target.id).job
    writer = RecordingStructureWriter(repository)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=_parsing_pipeline(blob_store),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "structure"
    paper = repository.get(target.id)
    assert paper is not None
    assert paper.status == "stub"
    assert paper.pending_source is None
    assert paper.doi is None
    assert paper.pdf_blob is None
    assert writer.calls == []
    assert repository.get(owner.id) == owner


def test_targeted_identifier_conflicting_resolved_metadata_fails_at_resolve(
    tmp_path: Path,
) -> None:
    service, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    target = _queued_target(
        repository,
        pending=PendingSource(
            source="identifier",
            identifier_kind="doi",
            value="10.1000/abc",
            previous_status="stub",
        ),
        title="Original stub",
        arxiv_id="2101.99999",
    )
    job = service.enqueue_ingestion(target.id).job
    payload = dict(OPENALEX_PAYLOAD)
    payload["ids"] = {"arxiv": "2101.00002"}
    http = FakeHttpClient(
        {
            OPENALEX_DOI_URL: FakeHttpResponse(
                headers={"content-type": "application/json"},
                body=json.dumps(payload).encode(),
            )
        }
    )
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        http=http,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "resolve"
    assert len(http.calls) == 1
    paper = repository.get(target.id)
    assert paper is not None
    assert paper.status == "stub"
    assert paper.pending_source is None
    assert paper.title == "Original stub"
    assert paper.doi is None
    assert paper.arxiv_id == "2101.99999"
    assert paper.source is None
    assert paper.pdf_blob is None


def test_targeted_upload_without_identifiers_is_allowed(tmp_path: Path) -> None:
    service, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    blob_key = blob_store.put_bytes(BORN_DIGITAL_PDF)
    target = _queued_target(
        repository,
        pending=PendingSource(
            source="upload",
            pdf_blob=blob_key,
            previous_status="stub",
        ),
        title="Stub without ids",
    )
    job = service.enqueue_ingestion(target.id).job
    writer = RecordingStructureWriter(repository)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=ScriptedParsingPipeline([_simple_document()]),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    paper = repository.get(target.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.pending_source is None
    assert paper.source == "upload"
    assert paper.pdf_blob == blob_key
    assert paper.doi is None
    assert paper.arxiv_id is None
    assert paper.openalex_id is None
    assert paper.title == "Parsed Title"
    assert paper.venue == "Parsed Venue"
    assert paper.year == 2025
    assert len(writer.calls) == 1


def test_targeted_identifier_without_pdf_completes_metadata_only(tmp_path: Path) -> None:
    service, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    target = _queued_target(
        repository,
        pending=PendingSource(
            source="identifier",
            identifier_kind="doi",
            value="10.1000/abc",
            previous_status="stub",
        ),
        title="Stub title",
    )
    job = service.enqueue_ingestion(target.id).job
    http = FakeHttpClient(
        {
            OPENALEX_DOI_URL: FakeHttpResponse(
                headers={"content-type": "application/json"},
                body=json.dumps(OPENALEX_PAYLOAD).encode(),
            )
        }
    )
    writer = RecordingStructureWriter(repository)
    pipeline = ScriptedParsingPipeline([])
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        http=http,
        parsing_pipeline=pipeline,
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    assert len(http.calls) == 1
    assert pipeline.calls == []
    assert writer.calls == []
    paper = repository.get(target.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.pending_source is None
    assert paper.source == "identifier"
    assert paper.pdf_blob is None
    assert paper.title == "Worker Title"
    assert paper.venue == "Worker Venue"
    assert paper.year == 2024
    assert paper.abstract == "Worker abstract"
    assert paper.doi == "10.1000/abc"
    assert paper.openalex_id == "W2741809807"


def test_targeted_upload_keeps_pending_source_for_retryable_failure(tmp_path: Path) -> None:
    service, clock = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    blob_key = blob_store.put_bytes(BORN_DIGITAL_PDF)
    target = _queued_target(
        repository,
        pending=PendingSource(
            source="upload",
            pdf_blob=blob_key,
            previous_status="stub",
        ),
        title="Stub title",
        doi="10.1000/stub",
    )
    job = service.enqueue_ingestion(target.id).job
    pipeline = ScriptedParsingPipeline([ParserTimeoutError("parser timed out"), _simple_document()])
    writer = RecordingStructureWriter(repository)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=pipeline,
        structure_writer=writer,
    )

    retrying = service.execute_job(job.id, handler)

    assert retrying is not None
    assert retrying.state == "retrying"
    assert retrying.stage == "parse"
    pending_after_failure = repository.get(target.id)
    assert pending_after_failure is not None
    assert pending_after_failure.pending_source is not None
    assert pending_after_failure.pending_source.source == "upload"
    assert pending_after_failure.pending_source.pdf_blob == blob_key
    assert pending_after_failure.title == "Stub title"
    assert pending_after_failure.doi == "10.1000/stub"
    assert pending_after_failure.pdf_blob is None
    assert pending_after_failure.source is None
    assert writer.calls == []

    clock.advance(10)
    succeeded = service.execute_job(job.id, handler)

    assert succeeded is not None
    assert succeeded.state == "succeeded"
    paper = repository.get(target.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.pending_source is None
    assert paper.pdf_blob == blob_key
    assert paper.source == "upload"
    assert len(writer.calls) == 1


def test_targeted_url_source_failure_retains_pending_url(tmp_path: Path) -> None:
    service, _ = _service(tmp_path, max_attempts=1)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    url = "https://example.org/missing.pdf"
    target = _queued_target(
        repository,
        pending=PendingSource(source="url", value=url, previous_status="stub"),
        title="Stub title",
    )
    job = service.enqueue_ingestion(target.id).job
    http = FakeHttpClient(
        {
            url: FakeHttpResponse(
                status_code=404,
                headers={"content-type": "text/plain"},
                final_url=url,
            )
        }
    )
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        http=http,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "fetch"
    paper = repository.get(target.id)
    assert paper is not None
    assert paper.status == "failed"
    assert paper.pending_source is not None
    assert paper.pending_source.source == "url"
    assert paper.pending_source.value == url
    assert paper.source is None
    assert paper.pdf_blob is None


def test_targeted_upload_pending_metadata_is_applied_only_after_verification(
    tmp_path: Path,
) -> None:
    service, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    target = _queued_target(
        repository,
        pending=PendingSource(
            source="upload",
            pdf_blob=blob_store.put_bytes(BORN_DIGITAL_PDF),
            metadata=PendingMetadata(title="Form title", venue="Form venue", year=2024),
            previous_status="stub",
        ),
        title="Original stub",
    )
    before = repository.get(target.id)
    assert before is not None
    assert before.title == "Original stub"
    job = service.enqueue_ingestion(target.id).job
    writer = RecordingStructureWriter(repository)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=_parsing_pipeline(blob_store),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    paper = repository.get(target.id)
    assert paper is not None
    assert paper.title == "Fixture Paper on Structured Parsing"
    assert paper.auto_venue == "Journal of Test Fixtures"
    assert paper.auto_year == 2024
    assert paper.pending_source is None
