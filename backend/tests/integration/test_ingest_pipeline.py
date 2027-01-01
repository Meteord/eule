from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.graph.categories import CategoriesRepository, CategoryCreateInput
from app.graph.driver import Neo4jClient
from app.graph.notes import NoteCreateInput, NoteParent, NotesRepository
from app.graph.papers import PapersRepository, PaperUpsertInput, PendingSource
from app.graph.ratings import RatingsRepository
from app.graph.schema import LOCAL_USER_ID, apply_schema
from app.graph.structure import PaperStructureRepository
from app.ingest.handler import IngestionJobHandler
from app.ingest.parsing import (
    GrobidResponse,
    MistralOcrResponse,
    build_document_parsing_pipeline,
)
from app.ingest.sources import SourceResolver
from app.ingest.structure.chunking import ChunkingConfig
from app.ingest.structure.citations import ReferenceCitationResolver
from app.search.provider import EmbeddingProviders
from app.search.registry import parse_embedding_spaces
from app.search.service import EmbeddingService
from app.search.store import Neo4jVectorStore, decode_embedding_meta
from app.storage import FilesystemBlobStore
from app.workers.jobs import JobService, JobStore
from tests.embedding_fakes import FakeEmbeddingProvider
from tests.ingest_fakes import (
    FakeGrobidTransport,
    FakeHttpClient,
    FakeMistralOcrTransport,
)

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TEI_FIXTURE = (FIXTURES / "grobid" / "fulltext_article.tei.xml").read_bytes()
BORN_DIGITAL_PDF = (FIXTURES / "pdf" / "born_digital_with_figure.pdf").read_bytes()
TEXT: dict[str, Any] = {
    "provider": "fake",
    "model": "text-model",
    "version": "1",
    "dims": 4,
    "modalities": ["text"],
}
IMAGE: dict[str, Any] = {
    "provider": "fake",
    "model": "mm-model",
    "version": "2",
    "dims": 4,
    "modalities": ["text", "image"],
}


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 6, 1, 9, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class FakeScheduler:
    def __init__(self) -> None:
        self.calls: list[tuple[str, datetime | None]] = []

    def schedule(self, job_id: str, *, eta: datetime | None = None) -> None:
        self.calls.append((job_id, eta))


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        neo4j_password="secret",  # pragma: allowlist secret
        ingest_min_text_tokens=5,
        ingest_min_pdf_text_tokens=5,
        chunk_target_tokens=30,
        chunk_overlap_tokens=5,
    )


def _rows(client: Neo4jClient, statement: str, parameters: dict[str, Any] | None = None):
    return [dict(row) for row in client.query(statement, parameters or {})]


def test_ingestion_pipeline_reaches_ready_and_reingest_preserves_user_data(
    neo4j_client: Neo4jClient, tmp_path: Path
) -> None:
    registry = parse_embedding_spaces({"text": TEXT, "image": IMAGE})
    apply_schema(neo4j_client, registry)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    papers = PapersRepository(neo4j_client)
    structure = PaperStructureRepository(neo4j_client)
    notes = NotesRepository(neo4j_client)
    categories = CategoriesRepository(neo4j_client)
    ratings = RatingsRepository(neo4j_client)
    vector_store = Neo4jVectorStore(neo4j_client)
    provider = FakeEmbeddingProvider()
    embedding_service = EmbeddingService(
        registry=registry,
        providers=EmbeddingProviders({provider.name: provider}),
        store=vector_store,
        blob_store=blob_store,
    )
    settings = _settings()
    pipeline = build_document_parsing_pipeline(
        settings=settings,
        blob_store=blob_store,
        transport=FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE)),
        ocr_transport=FakeMistralOcrTransport(
            response=MistralOcrResponse(status_code=200, body=b"{}")
        ),
        ocr_sleep=lambda _: None,
    )
    clock = FakeClock()
    service = JobService(
        JobStore(tmp_path / "queue.db"),
        FakeScheduler(),
        max_attempts=3,
        retry_base_delay_seconds=10.0,
        retry_max_delay_seconds=60.0,
        clock=clock,
    )
    handler = IngestionJobHandler(
        papers_repository=papers,
        blob_store=blob_store,
        job_service=service,
        http=FakeHttpClient(),
        source_resolver=SourceResolver(),
        parsing_pipeline=pipeline,
        structure_writer=structure,
        citation_resolver=ReferenceCitationResolver(papers),
        embedding_service=embedding_service,
        chunking_config=ChunkingConfig(target_tokens=30, overlap_tokens=5),
        max_pdf_bytes=1024 * 1024,
        max_metadata_bytes=1024 * 1024,
        timeout=5.0,
    )

    existing_ref = papers.upsert(
        PaperUpsertInput(title="Existing reference", doi="10.1000/ref.001", status="ready")
    ).paper
    extra_manual = papers.upsert(
        PaperUpsertInput(title="Extra manual target", doi="10.1000/extra", status="ready")
    ).paper
    paper = papers.upsert(PaperUpsertInput(title="Upload", source="upload", status="queued")).paper
    pdf_key = blob_store.put_bytes(BORN_DIGITAL_PDF)
    papers.update_pdf_blob(paper.id, pdf_key)
    manual = papers.update_manual_metadata(paper.id, {"title": "Manual title"})
    assert manual is not None

    first_job = service.enqueue_ingestion(paper.id).job
    finished = service.execute_job(first_job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    first_paper = papers.get(paper.id)
    assert first_paper is not None
    assert first_paper.status == "ready"
    assert first_paper.title == "Manual title"
    assert first_paper.auto_title == "Fixture Paper on Structured Parsing"
    assert first_paper.manual_fields == ("title",)
    assert first_paper.doi == "10.1000/eule.2024.001"
    assert first_paper.arxiv_id == "2101.00001"
    assert first_paper.pdf_blob == pdf_key
    assert first_paper.ingest_error is None

    sections = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $paper_id})-[:HAS_SECTION]->(s:Section) "
        "RETURN s.id AS id, s.title AS title, s.order AS order ORDER BY s.order",
        {"paper_id": paper.id},
    )
    assert len(sections) == 6
    section_ids = {row["title"]: row["id"] for row in sections}
    intro_id = section_ids["1 Introduction"]
    figures = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $paper_id})-[:HAS_FIGURE]->(f:Figure) "
        "RETURN f.id AS id, f.image_blob AS image_blob, f.caption AS caption",
        {"paper_id": paper.id},
    )
    assert len(figures) == 1
    figure_id = figures[0]["id"]
    assert figures[0]["image_blob"] is not None
    assert blob_store.exists(figures[0]["image_blob"])
    chunk_count = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $paper_id})-[:HAS_SECTION]->(:Section)-[:HAS_CHUNK]->(c:Chunk) "
        "RETURN count(c) AS count",
        {"paper_id": paper.id},
    )[0]["count"]
    assert chunk_count >= 6

    first_stub_ids = {
        row["id"]
        for row in _rows(
            neo4j_client,
            "MATCH (w:WebPage {status: 'stub'}) RETURN w.id AS id",
        )
    }
    assert len(first_stub_ids) == 1

    paper_vector = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $id}) RETURN p.emb_text AS emb_text, "
        "p.emb_image AS emb_image, p.embedding_meta AS meta",
        {"id": paper.id},
    )[0]
    assert len(paper_vector["emb_text"]) == 4
    assert decode_embedding_meta(paper_vector["meta"]) == {"text": "fake/text-model@1"}
    figure_vector = _rows(
        neo4j_client,
        "MATCH (f:Figure {id: $id}) RETURN f.emb_text AS text_vector, "
        "f.emb_image AS image_vector, f.embedding_meta AS meta",
        {"id": figure_id},
    )[0]
    assert len(figure_vector["text_vector"]) == 4
    assert len(figure_vector["image_vector"]) == 4
    assert decode_embedding_meta(figure_vector["meta"]) == {
        "text": "fake/text-model@1",
        "image": "fake/mm-model@2",
    }

    category = categories.create(CategoryCreateInput(name="Preserved topic"))
    categories.add_membership("paper", paper.id, category.id)
    ratings.set_rating("paper", paper.id, 5, user_id=LOCAL_USER_ID)
    paper_note = notes.create(
        NoteCreateInput(
            kind="note",
            title="Paper note",
            body="Paper body",
            parent=NoteParent(type="paper", id=paper.id),
            citations=(extra_manual.id,),
        ),
        user_id=LOCAL_USER_ID,
    )
    section_note = notes.create(
        NoteCreateInput(
            kind="claim",
            title="Section note",
            body="Section body",
            parent=NoteParent(type="section", id=intro_id),
        ),
        user_id=LOCAL_USER_ID,
    )
    figure_note = notes.create(
        NoteCreateInput(
            kind="annotation",
            title="Figure note",
            body="Figure body",
            parent=NoteParent(type="figure", id=figure_id),
        ),
        user_id=LOCAL_USER_ID,
    )
    assert structure.add_manual_citation(paper.id, existing_ref.id, context="manual context")
    assert structure.add_manual_citation(paper.id, extra_manual.id, context="extra manual")

    edges_before = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $id})-[r:CITES]->(t:Paper) "
        "RETURN t.id AS target_id, r.source AS source, r.context AS context "
        "ORDER BY t.id",
        {"id": paper.id},
    )
    assert len(edges_before) == 2
    blob_files_before = sorted(
        path.relative_to(tmp_path / "blobs")
        for path in (tmp_path / "blobs").rglob("*")
        if path.is_file()
    )

    papers.update_status(paper.id, "queued")
    second_job = service.enqueue_ingestion(paper.id).job
    second_finished = service.execute_job(second_job.id, handler)

    assert second_finished is not None
    assert second_finished.state == "succeeded"
    assert second_finished.stage == "finalize"
    assert second_job.id != first_job.id
    reingested = papers.get(paper.id)
    assert reingested is not None
    assert reingested.status == "ready"
    assert reingested.ingest_error is None
    assert reingested.title == "Manual title"
    assert reingested.auto_title == "Fixture Paper on Structured Parsing"
    assert reingested.manual_fields == ("title",)
    assert reingested.doi == "10.1000/eule.2024.001"
    assert reingested.pdf_blob == pdf_key

    sections_after = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $paper_id})-[:HAS_SECTION]->(s:Section) "
        "RETURN s.id AS id, s.title AS title, s.order AS order ORDER BY s.order",
        {"paper_id": paper.id},
    )
    assert [(row["title"], row["order"]) for row in sections_after] == [
        (row["title"], row["order"]) for row in sections
    ]
    assert {row["title"]: row["id"] for row in sections_after} == section_ids
    figures_after = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $paper_id})-[:HAS_FIGURE]->(f:Figure) "
        "RETURN f.id AS id, f.image_blob AS image_blob",
        {"paper_id": paper.id},
    )
    assert len(figures_after) == 1
    assert figures_after[0]["id"] == figure_id
    assert figures_after[0]["image_blob"] == figures[0]["image_blob"]
    chunk_ids_after = {
        row["id"]
        for row in _rows(
            neo4j_client,
            "MATCH (p:Paper {id: $paper_id})-[:HAS_SECTION]->(:Section)-[:HAS_CHUNK]->(c:Chunk) "
            "RETURN c.id AS id",
            {"paper_id": paper.id},
        )
    }
    assert len(chunk_ids_after) == chunk_count

    stub_ids_after = {
        row["id"]
        for row in _rows(
            neo4j_client,
            "MATCH (w:WebPage {status: 'stub'}) RETURN w.id AS id",
        )
    }
    assert stub_ids_after == first_stub_ids
    edges_after = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $id})-[r:CITES]->(t:Paper) "
        "RETURN t.id AS target_id, r.source AS source, r.context AS context "
        "ORDER BY t.id",
        {"id": paper.id},
    )
    assert edges_after == edges_before
    by_target = {row["target_id"]: row for row in edges_after}
    assert by_target[existing_ref.id] == {
        "target_id": existing_ref.id,
        "source": "manual",
        "context": "manual context",
    }
    assert by_target[extra_manual.id] == {
        "target_id": extra_manual.id,
        "source": "manual",
        "context": "extra manual",
    }
    assert sum(1 for row in edges_after if row["source"] == "parsed") == 0
    web_edges = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $id})-[r:CITES]->(w:WebPage) RETURN w.url AS url, r.source AS source",
        {"id": paper.id},
    )
    assert web_edges == [{"url": "https://example.org/books/documents", "source": "parsed"}]
    author_count = _rows(
        neo4j_client,
        "MATCH (:Author)-[:AUTHORED]->(:Paper {id: $id}) RETURN count(*) AS count",
        {"id": paper.id},
    )[0]["count"]
    assert author_count == 2

    for note_id, expected_parent_type, expected_parent_id in (
        (paper_note.id, "Paper", paper.id),
        (section_note.id, "Section", intro_id),
        (figure_note.id, "Figure", figure_id),
    ):
        rows = _rows(
            neo4j_client,
            "MATCH (n:Note {id: $id})-[:PART_OF]->(parent) "
            "RETURN parent.id AS parent_id, labels(parent) AS labels",
            {"id": note_id},
        )
        assert len(rows) == 1
        assert rows[0]["parent_id"] == expected_parent_id
        assert expected_parent_type in rows[0]["labels"]
    assert categories.category_ids_for_target("paper", paper.id) == (category.id,)
    rating = ratings.get_rating("paper", paper.id, user_id=LOCAL_USER_ID)
    assert rating is not None and rating.relevance == 5
    note_citation_edges = _rows(
        neo4j_client,
        "MATCH (n:Note {id: $id})-[:CITES]->(t:Paper) RETURN t.id AS target_id",
        {"id": paper_note.id},
    )
    assert [row["target_id"] for row in note_citation_edges] == [extra_manual.id]

    blob_files_after = sorted(
        path.relative_to(tmp_path / "blobs")
        for path in (tmp_path / "blobs").rglob("*")
        if path.is_file()
    )
    assert blob_files_after == blob_files_before

    chunk_vector_rows = _rows(
        neo4j_client,
        "MATCH (c:Chunk) RETURN c.id AS id, c.emb_text AS vector",
    )
    assert {row["id"] for row in chunk_vector_rows} == chunk_ids_after
    assert all(len(row["vector"]) == 4 for row in chunk_vector_rows)
    figure_vector_after = _rows(
        neo4j_client,
        "MATCH (f:Figure {id: $id}) RETURN f.emb_text AS text_vector, f.emb_image AS image_vector",
        {"id": figure_id},
    )[0]
    assert len(figure_vector_after["text_vector"]) == 4
    assert len(figure_vector_after["image_vector"]) == 4


def test_targeted_ingest_upgrades_stub_and_preserves_user_data(
    neo4j_client: Neo4jClient, tmp_path: Path
) -> None:
    apply_schema(neo4j_client)
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    papers = PapersRepository(neo4j_client)
    structure = PaperStructureRepository(neo4j_client)
    notes = NotesRepository(neo4j_client)
    categories = CategoriesRepository(neo4j_client)
    ratings = RatingsRepository(neo4j_client)
    settings = _settings()
    pipeline = build_document_parsing_pipeline(
        settings=settings,
        blob_store=blob_store,
        transport=FakeGrobidTransport(response=GrobidResponse(status_code=200, body=TEI_FIXTURE)),
        ocr_transport=FakeMistralOcrTransport(
            response=MistralOcrResponse(status_code=200, body=b"{}")
        ),
        ocr_sleep=lambda _: None,
    )
    service = JobService(
        JobStore(tmp_path / "queue.db"),
        FakeScheduler(),
        max_attempts=3,
        retry_base_delay_seconds=10.0,
        retry_max_delay_seconds=60.0,
        clock=FakeClock(),
    )
    handler = IngestionJobHandler(
        papers_repository=papers,
        blob_store=blob_store,
        job_service=service,
        http=FakeHttpClient(),
        source_resolver=SourceResolver(),
        parsing_pipeline=pipeline,
        structure_writer=structure,
        citation_resolver=ReferenceCitationResolver(papers),
        chunking_config=ChunkingConfig(target_tokens=30, overlap_tokens=5),
        max_pdf_bytes=1024 * 1024,
        max_metadata_bytes=1024 * 1024,
        timeout=5.0,
    )

    existing_ref = papers.upsert(
        PaperUpsertInput(title="Existing reference", doi="10.1000/ref.001", status="ready")
    ).paper
    citing_paper = papers.upsert(PaperUpsertInput(title="Citing paper", status="ready")).paper
    stub = papers.upsert(
        PaperUpsertInput(
            title="Stub title",
            doi="10.1000/eule.2024.001",
            status="stub",
        )
    ).paper
    manual = papers.update_manual_metadata(stub.id, {"title": "Manual stub title"})
    assert manual is not None
    category = categories.create(CategoryCreateInput(name="Preserved targeted topic"))
    categories.add_membership("paper", stub.id, category.id)
    ratings.set_rating("paper", stub.id, 5, user_id=LOCAL_USER_ID)
    note = notes.create(
        NoteCreateInput(
            kind="note",
            title="Stub note",
            body="Stub note body",
            parent=NoteParent(type="paper", id=stub.id),
            citations=(existing_ref.id,),
        ),
        user_id=LOCAL_USER_ID,
    )
    assert structure.add_manual_citation(stub.id, existing_ref.id, context="stub outgoing manual")
    assert structure.add_manual_citation(
        citing_paper.id, stub.id, context="incoming citation to stub"
    )

    blob_key = blob_store.put_bytes(BORN_DIGITAL_PDF)
    pending = PendingSource(
        source="upload",
        pdf_blob=blob_key,
        previous_status="stub",
    )
    queued = papers.set_pending_source(stub.id, pending, status="queued")
    assert queued is not None
    assert queued.pending_source is not None
    assert queued.pending_source.source == "upload"
    job = service.enqueue_ingestion(stub.id).job

    finished = service.execute_job(job.id, handler)

    assert finished is not None
    assert finished.state == "succeeded"
    assert finished.stage == "finalize"
    upgraded = papers.get(stub.id)
    assert upgraded is not None
    assert upgraded.id == stub.id
    assert upgraded.status == "ready"
    assert upgraded.pending_source is None
    assert upgraded.source == "upload"
    assert upgraded.pdf_blob == blob_key
    assert upgraded.title == "Manual stub title"
    assert upgraded.auto_title == "Fixture Paper on Structured Parsing"
    assert upgraded.manual_fields == ("title",)
    assert upgraded.doi == "10.1000/eule.2024.001"
    assert upgraded.arxiv_id == "2101.00001"

    section_rows = _rows(
        neo4j_client,
        "MATCH (p:Paper {id: $paper_id})-[:HAS_SECTION]->(s:Section) RETURN count(s) AS count",
        {"paper_id": stub.id},
    )
    assert section_rows[0]["count"] == 6
    assert categories.category_ids_for_target("paper", stub.id) == (category.id,)
    rating = ratings.get_rating("paper", stub.id, user_id=LOCAL_USER_ID)
    assert rating is not None and rating.relevance == 5
    note_rows = _rows(
        neo4j_client,
        "MATCH (n:Note {id: $note_id})-[:PART_OF]->(parent) "
        "RETURN parent.id AS parent_id, labels(parent) AS labels",
        {"note_id": note.id},
    )
    assert len(note_rows) == 1
    assert note_rows[0]["parent_id"] == stub.id
    assert "Paper" in note_rows[0]["labels"]
    note_citations = _rows(
        neo4j_client,
        "MATCH (n:Note {id: $note_id})-[:CITES]->(t:Paper) RETURN t.id AS target_id",
        {"note_id": note.id},
    )
    assert [row["target_id"] for row in note_citations] == [existing_ref.id]

    outgoing = {
        (row["target_id"], row["source"], row["context"])
        for row in _rows(
            neo4j_client,
            "MATCH (p:Paper {id: $id})-[r:CITES]->(t:Paper) "
            "RETURN t.id AS target_id, r.source AS source, r.context AS context",
            {"id": stub.id},
        )
    }
    assert (
        existing_ref.id,
        "manual",
        "stub outgoing manual",
    ) in outgoing
    incoming = {
        (row["source_id"], row["source"], row["context"])
        for row in _rows(
            neo4j_client,
            "MATCH (s:Paper)-[r:CITES]->(p:Paper {id: $id}) "
            "RETURN s.id AS source_id, r.source AS source, r.context AS context",
            {"id": stub.id},
        )
    }
    assert (
        citing_paper.id,
        "manual",
        "incoming citation to stub",
    ) in incoming
