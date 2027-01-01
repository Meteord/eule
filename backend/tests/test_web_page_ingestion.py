from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from app.graph.structure import (
    PaperStructure,
    WebCitationInput,
    WebPageCitationStub,
    normalize_paper_structure,
)
from app.graph.web_pages import WebPageRecord, WebPageSectionRecord
from app.ingest.parsing.models import ParsedDocument, ParsedReference
from app.ingest.structure.citations import ReferenceCitationResolver, reference_web_url
from app.ingest.web.extract import EmptyContentError, extract_page
from app.ingest.web.fetch import SafeWebFetcher, UnsafeUrlError, WebFetchResponse
from app.ingest.web_handler import WebPageJobHandler
from app.search.fusion import fuse_ranked_lists
from app.search.models import RankedCandidateList, SearchCandidate
from app.storage.blobs import FilesystemBlobStore
from app.web.urls import normalize_web_url
from app.workers.jobs import JobService, JobStore

ARTICLE = """
<html lang="en"><head>
<title>Fallback title</title>
<meta property="og:title" content="A useful article">
<meta name="description" content="Short description">
<link rel="canonical" href="/articles/useful">
</head><body>
<nav>Home About Contact</nav>
<script>should never appear()</script>
<h1>A useful article</h1>
<p>This is the first paragraph with enough words to count as readable
content for the test corpus.</p>
<h2>Details</h2>
<p>Here is a second paragraph explaining more details and ensuring
extraction keeps both headings and body text.</p>
</body></html>
"""


def test_normalize_web_url_removes_only_nonselecting_parts() -> None:
    assert normalize_web_url("HTTPS://Example.COM:443/a?x=1#frag") == "https://example.com/a?x=1"
    assert normalize_web_url("http://example.com") == "http://example.com/"
    assert normalize_web_url("https://example.com:8443/p") == "https://example.com:8443/p"


def test_extract_page_keeps_headings_and_drops_chrome() -> None:
    page = extract_page(ARTICLE, base_url="https://example.com/source")
    assert page.title == "A useful article"
    assert page.description == "Short description"
    assert page.canonical_url == "https://example.com/articles/useful"
    assert [section.title for section in page.sections] == ["A useful article", "Details"]
    text = "\n".join(section.text for section in page.sections)
    assert "first paragraph" in text
    assert "second paragraph" in text
    assert "Home About" not in text
    assert "should never appear" not in text


def test_extract_page_rejects_javascript_shells() -> None:
    with pytest.raises(EmptyContentError):
        extract_page(
            "<html><body><div id='app'></div><script>render()</script></body></html>",
            base_url="https://example.com",
        )


def test_fetcher_refuses_non_public_dns_before_connecting() -> None:
    fetcher = SafeWebFetcher(resolver=lambda host, port: ("127.0.0.1",))
    with pytest.raises(UnsafeUrlError):
        fetcher.fetch("https://example.com/", max_bytes=1000, timeout=1)


def test_reference_without_scholarly_identifier_becomes_web_citation() -> None:
    reference = ParsedReference(
        order=0,
        raw="Example documentation, https://example.com/docs/guide.",
        title="Example documentation",
        url="https://example.com/docs/guide",
        venue="Example Project",
    )
    assert reference_web_url(reference) == "https://example.com/docs/guide"
    resolver = ReferenceCitationResolver(_NoPaperMatches())
    document = ParsedDocument(references=(reference,))
    assert resolver.resolve_citations("paper", document) == ()
    citations = resolver.resolve_web_citations("paper", document)
    assert len(citations) == 1
    assert citations[0].url == "https://example.com/docs/guide"
    assert citations[0].stub is not None
    assert citations[0].stub.title == "Example documentation"


def test_reference_with_doi_stays_a_paper_even_with_url() -> None:
    reference = ParsedReference(
        order=0,
        raw="A paper https://example.com/paper",
        url="https://example.com/paper",
        doi="10.1000/example",
    )
    assert reference_web_url(reference) is None


@dataclass
class _NoPaperMatches:
    def find_references(self, references):  # type: ignore[no-untyped-def]
        return tuple(None for _ in references)


class _Scheduler:
    def schedule(self, job_id: str, *, eta=None) -> None:  # type: ignore[no-untyped-def]
        del job_id, eta


class _Pages:
    def __init__(self, record: WebPageRecord) -> None:
        self.record = record
        self.sections: tuple[WebPageSectionRecord, ...] = ()

    def get(self, page_id: str) -> WebPageRecord | None:
        return self.record if self.record.id == page_id else None

    def get_by_url(self, url: str):  # type: ignore[no-untyped-def]
        return self.record if self.record.url == url else None

    def create_or_get(self, url: str, *, queued: bool = True):  # type: ignore[no-untyped-def]
        return self.record, False

    def update_status(self, page_id: str, status):  # type: ignore[no-untyped-def]
        self.record = replace(self.record, status=status)
        return self.record

    def record_fetch_started(self, page_id: str):  # type: ignore[no-untyped-def]
        return self.update_status(page_id, "fetching")

    def record_fetch_success(self, page_id: str, **values):  # type: ignore[no-untyped-def]
        self.record = replace(self.record, **values, status="ready")
        return self.record

    def record_failure(self, page_id: str, message: str):  # type: ignore[no-untyped-def]
        self.record = replace(
            self.record,
            ingest_error=message,
            status="ready" if self.record.raw_html_blob else "failed",
        )
        return self.record

    def content(self, page_id: str):  # type: ignore[no-untyped-def]
        return self.sections

    def find_urls(self, urls: list[str]):  # type: ignore[no-untyped-def]
        return {}


class _Structure:
    def __init__(self) -> None:
        self.sections = ()

    def replace_web_page_structure(self, page_id, sections) -> None:  # type: ignore[no-untyped-def]
        del page_id
        self.sections = tuple(sections)


class _Fetcher:
    def fetch(self, url: str, *, max_bytes: int, timeout: float) -> WebFetchResponse:
        del max_bytes, timeout
        return WebFetchResponse(
            status_code=200,
            headers={"content-type": "text/html; charset=utf-8"},
            final_url=url,
            body=ARTICLE.encode(),
        )


def test_web_page_job_commits_structure_and_raw_html(tmp_path: Path) -> None:
    page = WebPageRecord(id="page-1", url="https://example.com/article", status="queued")
    pages = _Pages(page)
    structure = _Structure()
    jobs = JobService(JobStore(tmp_path / "queue.db"), _Scheduler(), max_attempts=2)
    enqueued = jobs.enqueue_web_page(page.id)
    handler = WebPageJobHandler(
        pages=pages,
        structure_writer=structure,
        blob_store=FilesystemBlobStore(tmp_path / "blobs"),
        job_service=jobs,
        fetcher=_Fetcher(),
    )
    result = jobs.execute_job(enqueued.job.id, handler)
    assert result is not None and result.state == "succeeded"
    assert pages.record.status == "ready"
    assert pages.record.title == "A useful article"
    assert pages.record.raw_html_blob is not None
    assert [section.title for section in structure.sections] == ["A useful article", "Details"]


def test_failed_refresh_keeps_previous_content() -> None:
    page = WebPageRecord(
        id="page-1",
        url="https://example.com/article",
        status="ready",
        raw_html_blob="a" * 64,
    )
    pages = _Pages(page)
    pages.record_failure(page.id, "not found")
    assert pages.record.status == "ready"
    assert pages.record.raw_html_blob == "a" * 64
    assert pages.record.ingest_error == "not found"


def test_web_chunk_candidates_group_under_web_page() -> None:
    candidate = SearchCandidate(
        kind="web_chunk",
        node_id="chunk-1",
        score=3.0,
        chunk_id="chunk-1",
        text="readable passage",
        section_id="section-1",
        section_title="Details",
        section_kind="other",
        web_page_id="page-1",
        web_page_title="Article",
        web_page_url="https://example.com/article",
    )
    hits = fuse_ranked_lists(
        [RankedCandidateList(source="keyword:web_chunk", candidates=(candidate,))]
    )
    assert len(hits) == 1
    assert hits[0].type == "web_page"
    assert hits[0].id == "page-1"
    assert hits[0].web_page is not None and hits[0].web_page.url == "https://example.com/article"
    assert hits[0].snippet == "readable passage"


def test_structure_accepts_web_citations_and_normalizes_urls() -> None:
    structure = normalize_paper_structure(
        PaperStructure(
            web_citations=(
                WebCitationInput(
                    page_id="page-1",
                    url="HTTPS://Example.COM:443/docs#part",
                    stub=WebPageCitationStub(url="https://example.com/docs", title="Docs"),
                ),
            )
        )
    )
    assert structure.web_citations[0].url == "https://example.com/docs"
