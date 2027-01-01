from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.graph.papers import PaperUpsertInput
from app.graph.structure import PaperStructure, StructureValidationError
from app.ingest.handler import IngestionJobHandler
from app.ingest.http import HttpClient
from app.ingest.parsing import (
    DocumentParsingPipeline,
    DocumentProvenance,
    GrobidResponse,
    MistralOcrResponse,
    ParsedDocument,
    ParsedMetadata,
    ParsedReference,
    ParsedSection,
    ParserInvalidOutputError,
    ParserTimeoutError,
    build_document_parsing_pipeline,
)
from app.ingest.sources import SourceResolver
from app.search.backfill import EmbeddingBackfillService
from app.search.provider import (
    EmbeddingPermanentError,
    EmbeddingProviders,
    EmbeddingTransientError,
    ImageInput,
)
from app.search.registry import parse_embedding_spaces
from app.search.service import EmbeddingService
from app.storage import BlobStore, FilesystemBlobStore
from app.workers.jobs import JobService, JobStore
from tests.embedding_fakes import FakeEmbeddingProvider, FakeVectorStore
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
SCANNED_PDF = (FIXTURES / "pdf" / "scanned_with_figure.pdf").read_bytes()
PDF_URL = "https://example.org/paper.pdf"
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
TEXT = {
    "provider": "fake",
    "model": "text-model",
    "version": "1",
    "dims": 4,
    "modalities": ["text"],
}
IMAGE = {
    "provider": "fake",
    "model": "mm-model",
    "version": "2",
    "dims": 4,
    "modalities": ["text", "image"],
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
    def __init__(
        self,
        papers: FakePapersRepository,
        *,
        vector_store: FakeVectorStore | None = None,
        blob_store: BlobStore | None = None,
        error: BaseException | None = None,
    ) -> None:
        self._papers = papers
        self._vector_store = vector_store
        self._blob_store = blob_store
        self._error = error
        self.calls: list[PaperStructure] = []
        self.latest: dict[str, PaperStructure] = {}
        self.chunk_ids: dict[str, list[str]] = {}
        self.figure_ids: dict[str, list[str]] = {}

    def replace_paper_structure(self, paper_id: str, structure: PaperStructure) -> None:
        self.calls.append(structure)
        if self._error is not None:
            raise self._error
        if self._blob_store is not None:
            for figure in structure.figures:
                if figure.image_blob is not None:
                    assert self._blob_store.exists(figure.image_blob)
        self.latest[paper_id] = structure
        if self._vector_store is None:
            return
        vectors = self._vector_store
        for key in [key for key in vectors.vectors if key[0] in ("Chunk", "Figure")]:
            del vectors.vectors[key]
        for key in [key for key in vectors.metas if key[0] in ("Chunk", "Figure")]:
            del vectors.metas[key]
        vectors.chunks.clear()
        vectors.figures.clear()
        paper = self._papers.get(paper_id)
        vectors.add_paper(
            paper_id,
            title=paper.title if paper is not None else None,
            abstract=paper.abstract if paper is not None else None,
        )
        chunk_ids: list[str] = []
        for section in structure.sections:
            for chunk in section.chunks:
                chunk_id = f"{paper_id}:chunk:{section.order}:{chunk.order}"
                chunk_ids.append(chunk_id)
                vectors.add_chunk(
                    chunk_id,
                    text=chunk.text,
                    paper_title=paper.title if paper is not None else None,
                    section_title=section.title,
                )
        figure_ids: list[str] = []
        for figure in structure.figures:
            figure_id = f"{paper_id}:figure:{figure.order}"
            figure_ids.append(figure_id)
            vectors.add_figure(
                figure_id,
                caption=figure.caption,
                ocr_text=figure.ocr_text,
                image_blob=figure.image_blob,
            )
        self.chunk_ids[paper_id] = chunk_ids
        self.figure_ids[paper_id] = figure_ids


def _settings(
    *,
    mistral_api_key: str | None = None,
    mistral_ocr_model: str | None = None,
) -> Settings:
    return Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        ingest_min_text_tokens=5,
        ingest_min_pdf_text_tokens=5,
        mistral_api_key=mistral_api_key,
        mistral_ocr_model=mistral_ocr_model,
    )


def _service(
    tmp_path: Path, *, max_attempts: int = 3
) -> tuple[JobService, FakeScheduler, FakeClock]:
    scheduler = FakeScheduler()
    clock = FakeClock()
    service = JobService(
        JobStore(tmp_path / "queue.db"),
        scheduler,
        max_attempts=max_attempts,
        retry_base_delay_seconds=10.0,
        retry_max_delay_seconds=60.0,
        clock=clock,
    )
    return service, scheduler, clock


def _parsing_pipeline(
    blob_store: BlobStore,
    *,
    grobid_transport: FakeGrobidTransport | None = None,
    ocr_transport: FakeMistralOcrTransport | None = None,
    settings: Settings | None = None,
) -> DocumentParsingPipeline:
    return build_document_parsing_pipeline(
        settings=settings or _settings(),
        blob_store=blob_store,
        transport=grobid_transport
        or FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE)),
        ocr_transport=ocr_transport
        or FakeMistralOcrTransport(response=MistralOcrResponse(status_code=200, body=b"{}")),
        ocr_sleep=lambda _: None,
    )


def _embedding_service(
    vector_store: FakeVectorStore,
    provider: FakeEmbeddingProvider,
    blob_store: BlobStore,
) -> EmbeddingService:
    registry = parse_embedding_spaces({"text": TEXT, "image": IMAGE})
    return EmbeddingService(
        registry=registry,
        providers=EmbeddingProviders({provider.name: provider}),
        store=vector_store,
        blob_store=blob_store,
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
            title="Retried Paper",
            abstract="Retried abstract",
            authors=(),
            venue="Retry Venue",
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
        references=(ParsedReference(order=0, raw="Missing reference", doi="10.1000/missing"),),
        provenance=DocumentProvenance(parser="grobid"),
    )


def test_worker_runs_full_pipeline_for_url_pdf_and_embeds_all_targets(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository(
        [make_paper_record(paper_id="existing-ref", doi="10.1000/ref.001", status="ready")]
    )
    paper = repository.upsert(
        PaperUpsertInput(
            external_ids={"source_url": PDF_URL},
            source="url",
            status="queued",
        )
    ).paper
    job = service.enqueue_ingestion(paper.id).job
    http = FakeHttpClient(
        {
            PDF_URL: FakeHttpResponse(
                headers={"content-type": "application/pdf"},
                final_url=PDF_URL,
                body=BORN_DIGITAL_PDF,
            )
        }
    )
    grobid = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    ocr = FakeMistralOcrTransport(response=MistralOcrResponse(status_code=200, body=b"{}"))
    pipeline = _parsing_pipeline(blob_store, grobid_transport=grobid, ocr_transport=ocr)
    vector_store = FakeVectorStore()
    provider = FakeEmbeddingProvider()
    writer = RecordingStructureWriter(
        repository,
        vector_store=vector_store,
        blob_store=blob_store,
    )
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        http=http,
        parsing_pipeline=pipeline,
        structure_writer=writer,
        embedding_service=_embedding_service(vector_store, provider, blob_store),
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    assert finished.attempt_count == 1
    assert finished.last_error is None
    updated = repository.get(paper.id)
    assert updated is not None
    assert updated.status == "ready"
    assert updated.ingest_error is None
    assert updated.title == "Fixture Paper on Structured Parsing"
    assert updated.venue == "Journal of Test Fixtures"
    assert updated.year == 2024
    assert updated.doi == "10.1000/eule.2024.001"
    assert updated.arxiv_id == "2101.00001"
    assert updated.abstract is not None and "parser-neutral ingestion" in updated.abstract
    assert updated.pdf_blob is not None
    assert blob_store.read_bytes(updated.pdf_blob) == BORN_DIGITAL_PDF
    assert len(grobid.calls) == 1
    assert ocr.calls == []

    assert len(writer.calls) == 1
    structure = writer.latest[paper.id]
    assert [author.name for author in structure.authors] == [
        "Ada Lovelace",
        "Grace Brewster Hopper",
    ]
    assert len(structure.sections) == 6
    assert sum(len(section.chunks) for section in structure.sections) >= 6
    assert len(structure.figures) == 1
    assert structure.figures[0].image_blob is not None
    assert blob_store.exists(structure.figures[0].image_blob)
    citations = {citation.paper_id: citation for citation in structure.citations}
    assert "existing-ref" in citations
    assert any(citation.stub is not None for citation in structure.web_citations)
    assert citations["existing-ref"].stub is None

    assert provider.calls
    assert {call.space for call in provider.calls} == {"text", "image"}
    image_inputs = [
        item for call in provider.calls if call.space == "image" for item in call.inputs
    ]
    assert len(image_inputs) == 1
    assert isinstance(image_inputs[0], ImageInput)
    assert vector_store.vector_for("Paper", "text", paper.id) is not None
    for chunk_id in writer.chunk_ids[paper.id]:
        assert vector_store.vector_for("Chunk", "text", chunk_id) is not None
    figure_id = writer.figure_ids[paper.id][0]
    assert vector_store.vector_for("Figure", "text", figure_id) is not None
    assert vector_store.vector_for("Figure", "image", figure_id) is not None
    assert vector_store.meta_for("Paper", paper.id) == {"text": "fake/text-model@1"}
    assert vector_store.meta_for("Figure", figure_id) == {
        "text": "fake/text-model@1",
        "image": "fake/mm-model@2",
    }


def test_worker_identifier_with_open_access_pdf_runs_full_pipeline(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    created = repository.upsert(
        PaperUpsertInput(doi="10.1000/abc", status="queued", source="identifier")
    ).paper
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
                body=BORN_DIGITAL_PDF,
            ),
        }
    )
    writer = RecordingStructureWriter(repository, blob_store=blob_store)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        http=http,
        parsing_pipeline=_parsing_pipeline(blob_store),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    assert len(http.calls) == 2
    assert len(writer.calls) == 1
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.openalex_id == "W2741809807"
    assert paper.venue == "Journal of Test Fixtures"
    assert paper.pdf_blob is not None
    assert blob_store.read_bytes(paper.pdf_blob) == BORN_DIGITAL_PDF


def test_worker_upload_source_uses_existing_blob_without_network(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    blob_key = blob_store.put_bytes(BORN_DIGITAL_PDF)
    repository = FakePapersRepository()
    created = repository.upsert(PaperUpsertInput(source="upload", status="queued")).paper
    repository.update_pdf_blob(created.id, blob_key)
    job = service.enqueue_ingestion(created.id).job
    http = FakeHttpClient()
    writer = RecordingStructureWriter(repository, blob_store=blob_store)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        http=http,
        parsing_pipeline=_parsing_pipeline(blob_store),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    assert http.calls == []
    assert len(writer.calls) == 1
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.pdf_blob == blob_key


def test_worker_identifier_without_open_access_pdf_finishes_ready_without_structure(
    tmp_path: Path,
) -> None:
    service, _, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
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
    pipeline = ScriptedParsingPipeline([])
    writer = RecordingStructureWriter(repository)
    vector_store = FakeVectorStore()
    vector_store.add_paper(created.id, title="placeholder", abstract=None)
    provider = FakeEmbeddingProvider()
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        http=http,
        parsing_pipeline=pipeline,
        structure_writer=writer,
        embedding_service=_embedding_service(vector_store, provider, blob_store),
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    assert len(http.calls) == 1
    assert pipeline.calls == []
    assert writer.calls == []
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.pdf_blob is None
    assert paper.title == "Manual title"
    assert paper.auto_title == "Worker Title"
    assert paper.manual_fields == ("title",)
    assert paper.venue == "Worker Venue"
    assert paper.year == 2024
    assert paper.abstract == "Worker abstract"
    assert paper.ingest_error is None
    assert vector_store.vector_for("Paper", "text", created.id) is not None
    assert vector_store.vector_for("Chunk", "text", "none") is None
    assert {call.space for call in provider.calls} == {"text"}


def test_worker_scanned_pdf_uses_ocr_fallback_and_reaches_ready(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    blob_key = blob_store.put_bytes(SCANNED_PDF)
    repository = FakePapersRepository()
    created = repository.upsert(PaperUpsertInput(source="upload", status="queued")).paper
    repository.update_pdf_blob(created.id, blob_key)
    job = service.enqueue_ingestion(created.id).job
    grobid = FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE))
    markdown = (
        "# Abstract\n\n"
        "Scanned abstract restored through OCR fallback with enough words.\n\n"
        "## 1 Introduction\n\n"
        "Scanned introduction paragraph restored from the rendered page image.\n"
    )
    ocr = FakeMistralOcrTransport(
        response=MistralOcrResponse(
            status_code=200,
            body=json.dumps({"pages": [{"index": 0, "markdown": markdown}]}).encode(),
        )
    )
    settings = _settings(
        mistral_api_key="mistral-secret",  # pragma: allowlist secret
        mistral_ocr_model="mistral-ocr-test",
    )
    writer = RecordingStructureWriter(repository, blob_store=blob_store)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=_parsing_pipeline(
            blob_store,
            grobid_transport=grobid,
            ocr_transport=ocr,
            settings=settings,
        ),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    assert grobid.calls == []
    assert len(ocr.calls) == 1
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "ready"
    structure = writer.latest[created.id]
    assert [section.title for section in structure.sections] == ["Abstract", "1 Introduction"]
    assert structure.citations == ()
    assert len(structure.figures) == 1
    assert structure.figures[0].image_blob is not None
    assert blob_store.exists(structure.figures[0].image_blob)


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
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=FilesystemBlobStore(tmp_path / "blobs"),
        http=http,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "fetch"
    assert finished.last_error is not None
    assert "not a PDF" in finished.last_error
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "failed"
    assert paper.ingest_error == finished.last_error
    assert paper.pdf_blob is None


def test_worker_transient_fetch_failure_retries_then_succeeds(tmp_path: Path) -> None:
    service, scheduler, clock = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    created = repository.upsert(
        PaperUpsertInput(
            external_ids={"source_url": PDF_URL},
            source="url",
            status="queued",
        )
    ).paper
    job = service.enqueue_ingestion(created.id).job
    http = FakeHttpClient(
        {
            PDF_URL: FakeHttpResponse(
                status_code=503,
                final_url=PDF_URL,
            )
        }
    )
    writer = RecordingStructureWriter(repository, blob_store=blob_store)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        http=http,
        parsing_pipeline=_parsing_pipeline(blob_store),
        structure_writer=writer,
    )

    retrying = service.execute_job(job.id, handler)

    assert retrying is not None
    assert retrying.state == "retrying"
    assert retrying.stage == "fetch"
    assert retrying.attempt_count == 1
    assert retrying.next_attempt_at == "2026-05-01T09:00:10+00:00"
    assert retrying.last_error is not None
    assert "HTTP 503" in retrying.last_error
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "fetching"
    assert paper.ingest_error == retrying.last_error
    assert scheduler.calls[-1] == (job.id, clock.now + timedelta(seconds=10))
    assert writer.calls == []

    http.responses[PDF_URL] = FakeHttpResponse(
        headers={"content-type": "application/pdf"},
        final_url=PDF_URL,
        body=BORN_DIGITAL_PDF,
    )
    clock.advance(10)
    succeeded = service.execute_job(job.id, handler)

    assert succeeded is not None
    assert succeeded.state == "succeeded"
    assert succeeded.stage == "finalize"
    assert succeeded.attempt_count == 2
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.ingest_error is None
    assert paper.pdf_blob is not None
    assert len(writer.calls) == 1


def test_worker_metadata_conflict_fails_permanently_at_resolve(tmp_path: Path) -> None:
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
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=FilesystemBlobStore(tmp_path / "blobs"),
        http=http,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "resolve"
    assert finished.last_error is not None
    paper = repository.get(doi_paper.id)
    assert paper is not None
    assert paper.status == "failed"
    assert paper.ingest_error == finished.last_error
    assert paper.arxiv_id is None


def test_worker_fails_permanently_when_paper_is_missing(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    repository = FakePapersRepository()
    job = service.enqueue_ingestion("missing-paper").job
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=FilesystemBlobStore(tmp_path / "blobs"),
        http=FakeHttpClient(),
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.last_error == "Paper not found: missing-paper"


def test_worker_resolve_failure_marks_paper_failed_at_resolve_stage(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    repository = FakePapersRepository()
    created = repository.upsert(PaperUpsertInput(source="unsupported", status="queued")).paper
    job = service.enqueue_ingestion(created.id).job
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=FilesystemBlobStore(tmp_path / "blobs"),
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "resolve"
    assert finished.last_error == "Unsupported ingestion source: unsupported"
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "failed"
    assert paper.ingest_error == finished.last_error


def test_worker_parse_failure_records_failed_stage_and_error(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    created = repository.upsert(PaperUpsertInput(source="upload", status="queued")).paper
    repository.update_pdf_blob(created.id, blob_store.put_bytes(BORN_DIGITAL_PDF))
    job = service.enqueue_ingestion(created.id).job
    writer = RecordingStructureWriter(repository, blob_store=blob_store)
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=ScriptedParsingPipeline([ParserInvalidOutputError("malformed TEI")]),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "parse"
    assert finished.last_error == "malformed TEI"
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "failed"
    assert paper.ingest_error == "malformed TEI"
    assert writer.calls == []


def test_worker_parse_transient_failure_retries_without_duplicate_content(tmp_path: Path) -> None:
    service, scheduler, clock = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    created = repository.upsert(PaperUpsertInput(source="upload", status="queued")).paper
    repository.update_pdf_blob(created.id, blob_store.put_bytes(BORN_DIGITAL_PDF))
    job = service.enqueue_ingestion(created.id).job
    pipeline = ScriptedParsingPipeline([ParserTimeoutError("parser timed out"), _simple_document()])
    writer = RecordingStructureWriter(repository, blob_store=blob_store)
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
    assert retrying.attempt_count == 1
    assert retrying.last_error == "parser timed out"
    assert scheduler.calls[-1] == (job.id, clock.now + timedelta(seconds=10))
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "parsing"
    assert paper.ingest_error == "parser timed out"
    assert writer.calls == []

    clock.advance(10)
    succeeded = service.execute_job(job.id, handler)

    assert succeeded is not None
    assert succeeded.state == "succeeded"
    assert succeeded.stage == "finalize"
    assert succeeded.attempt_count == 2
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.ingest_error is None
    assert len(pipeline.calls) == 2
    assert len(writer.calls) == 1
    structure = writer.latest[created.id]
    assert len(structure.sections) == 1
    assert len(structure.sections[0].chunks) == 1
    assert len(structure.citations) == 1
    assert structure.citations[0].stub is not None


def test_worker_structure_failure_marks_paper_failed_at_structure_stage(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    created = repository.upsert(PaperUpsertInput(source="upload", status="queued")).paper
    repository.update_pdf_blob(created.id, blob_store.put_bytes(BORN_DIGITAL_PDF))
    job = service.enqueue_ingestion(created.id).job
    writer = RecordingStructureWriter(
        repository,
        blob_store=blob_store,
        error=StructureValidationError("invalid structure"),
    )
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=ScriptedParsingPipeline([_simple_document()]),
        structure_writer=writer,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "structure"
    assert finished.last_error == "invalid structure"
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "failed"
    assert paper.ingest_error == "invalid structure"
    assert len(writer.calls) == 1


@pytest.mark.parametrize(
    "embed_error",
    [
        EmbeddingTransientError("embedding service unavailable"),
        EmbeddingPermanentError("embedding model rejected input"),
    ],
)
def test_worker_embedding_failure_keeps_structured_paper_ready_and_backfill_repairs(
    tmp_path: Path, embed_error: BaseException
) -> None:
    service, _, _ = _service(tmp_path, max_attempts=1)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    created = repository.upsert(PaperUpsertInput(source="upload", status="queued")).paper
    repository.update_pdf_blob(created.id, blob_store.put_bytes(BORN_DIGITAL_PDF))
    job = service.enqueue_ingestion(created.id).job
    vector_store = FakeVectorStore()
    provider = FakeEmbeddingProvider(errors=[embed_error])
    embedding_service = _embedding_service(vector_store, provider, blob_store)
    writer = RecordingStructureWriter(
        repository,
        vector_store=vector_store,
        blob_store=blob_store,
    )
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=_parsing_pipeline(blob_store),
        structure_writer=writer,
        embedding_service=embedding_service,
    )

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "failed"
    assert finished.stage == "embed"
    assert finished.last_error == str(embed_error)
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.ingest_error is None
    assert len(writer.calls) == 1
    figure_id = writer.figure_ids[created.id][0]
    assert vector_store.vector_for("Paper", "text", created.id) is None
    assert vector_store.vector_for("Figure", "image", figure_id) is None

    report = EmbeddingBackfillService(embedding_service).run()

    assert report.total_embedded > 0
    assert vector_store.vector_for("Paper", "text", created.id) is not None
    for chunk_id in writer.chunk_ids[created.id]:
        assert vector_store.vector_for("Chunk", "text", chunk_id) is not None
    assert vector_store.vector_for("Figure", "text", figure_id) is not None
    assert vector_store.vector_for("Figure", "image", figure_id) is not None


def test_worker_transient_embedding_failure_retries_then_succeeds(tmp_path: Path) -> None:
    service, _, clock = _service(tmp_path)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    repository = FakePapersRepository()
    created = repository.upsert(PaperUpsertInput(source="upload", status="queued")).paper
    repository.update_pdf_blob(created.id, blob_store.put_bytes(BORN_DIGITAL_PDF))
    job = service.enqueue_ingestion(created.id).job
    vector_store = FakeVectorStore()
    provider = FakeEmbeddingProvider(errors=[EmbeddingTransientError("temporary outage")])
    writer = RecordingStructureWriter(
        repository,
        vector_store=vector_store,
        blob_store=blob_store,
    )
    handler = _handler(
        repository=repository,
        service=service,
        blob_store=blob_store,
        parsing_pipeline=_parsing_pipeline(blob_store),
        structure_writer=writer,
        embedding_service=_embedding_service(vector_store, provider, blob_store),
    )

    retrying = service.execute_job(job.id, handler)

    assert retrying is not None
    assert retrying.state == "retrying"
    assert retrying.stage == "embed"
    assert retrying.attempt_count == 1
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "embedding"
    assert paper.ingest_error == "temporary outage"

    clock.advance(10)
    succeeded = service.execute_job(job.id, handler)

    assert succeeded is not None
    assert succeeded.state == "succeeded"
    assert succeeded.stage == "finalize"
    assert succeeded.attempt_count == 2
    paper = repository.get(created.id)
    assert paper is not None
    assert paper.status == "ready"
    assert paper.ingest_error is None
    assert len(writer.calls) == 2
    structure = writer.latest[created.id]
    assert len(structure.sections) == 6
    figure_id = writer.figure_ids[created.id][0]
    assert vector_store.vector_for("Figure", "image", figure_id) is not None
