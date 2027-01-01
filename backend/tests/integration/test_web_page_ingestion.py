from __future__ import annotations

from pathlib import Path

from app.graph.driver import Neo4jClient
from app.graph.web_pages import WebPagesRepository
from app.graph.web_structure import WebPageStructureRepository
from app.ingest.web.fetch import WebFetchResponse
from app.ingest.web_handler import WebPageJobHandler
from app.storage.blobs import FilesystemBlobStore
from app.workers.jobs import JobService, JobStore

HTML_V1 = b"""
<html><head><title>Fixture page</title></head><body>
<h1>Fixture page</h1>
<p>This is enough readable text for the first version of the fixture page to extract correctly.</p>
<h2>Old heading</h2>
<p>The old section contains a paragraph that a researcher may annotate before the page changes.</p>
</body></html>
"""

HTML_V2 = b"""
<html><head><title>Fixture page</title></head><body>
<h1>Fixture page</h1>
<p>This is enough readable text for the updated version of the fixture page
to extract correctly.</p>
<h2>New heading</h2>
<p>The replacement section contains fresh content while the original section
has disappeared from the page.</p>
</body></html>
"""


class _Scheduler:
    def schedule(self, job_id: str, *, eta=None) -> None:  # type: ignore[no-untyped-def]
        del job_id, eta


class _Fetcher:
    def __init__(self) -> None:
        self.body = HTML_V1

    def fetch(self, url: str, *, max_bytes: int, timeout: float) -> WebFetchResponse:
        del max_bytes, timeout
        return WebFetchResponse(
            status_code=200,
            headers={"content-type": "text/html; charset=utf-8"},
            final_url=url,
            body=self.body,
        )


def test_web_page_fetch_update_preserves_matching_section_and_detaches_notes(
    neo4j_client: Neo4jClient, tmp_path: Path
) -> None:
    pages = WebPagesRepository(neo4j_client)
    page, _ = pages.create_or_get("https://example.com/fixture")
    service = JobService(JobStore(tmp_path / "queue.db"), _Scheduler(), max_attempts=2)
    fetcher = _Fetcher()
    handler = WebPageJobHandler(
        pages=pages,
        structure_writer=WebPageStructureRepository(neo4j_client),
        blob_store=FilesystemBlobStore(tmp_path / "blobs"),
        job_service=service,
        fetcher=fetcher,
    )
    first_job = service.enqueue_web_page(page.id).job
    first_result = service.execute_job(first_job.id, handler)
    assert first_result is not None and first_result.state == "succeeded"
    sections_first = pages.content(page.id)
    assert [section.title for section in sections_first] == ["Fixture page", "Old heading"]
    kept_id = sections_first[0].id
    gone_id = sections_first[1].id
    neo4j_client.execute_write(
        "CREATE (n:Note {id: 'page-note', kind: 'note', title: 'Anchored', body: 'Body'})"
        "-[:PART_OF]->(:Section {id: $id})",
        {"id": gone_id},
    )

    fetcher.body = HTML_V2
    second_job = service.enqueue_web_page(page.id, refresh=True).job
    second_result = service.execute_job(second_job.id, handler)
    assert second_result is not None and second_result.state == "succeeded"
    sections_second = pages.content(page.id)
    assert [section.title for section in sections_second] == ["Fixture page", "New heading"]
    assert sections_second[0].id == kept_id
    rows = neo4j_client.query(
        "MATCH (n:Note {id: 'page-note'})-[r:PART_OF]->(parent) "
        "RETURN parent.id AS id, labels(parent) AS labels, n.detached_from_id AS detached",
    )
    assert len(rows) == 1
    assert rows[0]["id"] == page.id
    assert "WebPage" in rows[0]["labels"]
    assert rows[0]["detached"] == gone_id


def test_paper_citation_creates_web_stub_and_upgrade_keeps_edge(
    neo4j_client: Neo4jClient, tmp_path: Path
) -> None:
    from app.graph.papers import PapersRepository, PaperUpsertInput
    from app.graph.structure import (
        PaperStructure,
        PaperStructureRepository,
        WebCitationInput,
        WebPageCitationStub,
    )

    papers = PapersRepository(neo4j_client)
    citing = papers.upsert(PaperUpsertInput(title="Citing paper", status="ready")).paper
    structure = PaperStructureRepository(neo4j_client)
    structure.replace_paper_structure(
        citing.id,
        PaperStructure(
            web_citations=(
                WebCitationInput(
                    page_id="first-stub-id",
                    url="https://example.com/cited",
                    context="See the documentation",
                    stub=WebPageCitationStub(
                        url="https://example.com/cited", title="Documentation"
                    ),
                ),
            )
        ),
    )
    pages = WebPagesRepository(neo4j_client)
    page = pages.get_by_url("https://example.com/cited")
    assert page is not None and page.status == "stub"
    assert pages.find_urls(["https://example.com/cited"]) == {page.url: page.id}
    job_service = JobService(JobStore(tmp_path / "queue.db"), _Scheduler(), max_attempts=2)
    handler = WebPageJobHandler(
        pages=pages,
        structure_writer=WebPageStructureRepository(neo4j_client),
        blob_store=FilesystemBlobStore(tmp_path / "blobs"),
        job_service=job_service,
        fetcher=_Fetcher(),
    )
    job = job_service.enqueue_web_page(page.id).job
    result = job_service.execute_job(job.id, handler)
    assert result is not None and result.state == "succeeded"
    rows = neo4j_client.query(
        "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(w:WebPage) "
        "RETURN w.id AS id, r.source AS source, r.context AS context",
        {"paper_id": citing.id},
    )
    assert rows == [{"id": page.id, "source": "parsed", "context": "See the documentation"}]
