from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, BinaryIO, cast

import pytest
from fastapi.testclient import TestClient

from app.graph.content import (
    ChunkRecord,
    CitationPage,
    CitationRecord,
    FigureRecord,
    OutlineFigureRecord,
    OutlineSectionRecord,
    PaperOutlineRecord,
    SectionRecord,
)
from app.graph.papers import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    PaperRecord,
)
from app.graph.structure import CitationSource
from app.ingest.structure.chunking import ChunkingConfig, chunk_section_text, normalize_section_text
from app.main import create_app
from app.storage.blobs import BlobStore, FilesystemBlobStore
from tests.fakes import (
    FakeNeo4jClient,
    FakePapersRepository,
    make_paper_record,
    noop_schema_bootstrap,
)

PDF_ID = "11111111-1111-1111-1111-111111111111"
CITED_ID = "22222222-2222-2222-2222-222222222222"
CITING_ID = "33333333-3333-3333-3333-333333333333"


class FakeContentRepository:
    """In-memory content repository with deterministic ordering and pagination."""

    def __init__(
        self,
        *,
        paper_ids: Iterable[str] = (),
        outlines: Iterable[PaperOutlineRecord] = (),
        sections: Iterable[SectionRecord] = (),
        figures: Iterable[FigureRecord] = (),
        references: Mapping[str, Iterable[CitationRecord]] | None = None,
        citations: Mapping[str, Iterable[CitationRecord]] | None = None,
    ) -> None:
        self.paper_ids = set(paper_ids) | {outline.paper_id for outline in outlines}
        self.outlines = {outline.paper_id: outline for outline in outlines}
        self.sections = {section.id: section for section in sections}
        self.figures = {figure.id: figure for figure in figures}
        self.references = {paper_id: tuple(items) for paper_id, items in (references or {}).items()}
        self.citations = {paper_id: tuple(items) for paper_id, items in (citations or {}).items()}
        self.reference_calls: list[dict[str, Any]] = []
        self.citation_calls: list[dict[str, Any]] = []

    def get_outline(self, paper_id: str) -> PaperOutlineRecord | None:
        return self.outlines.get(paper_id)

    def get_section(self, section_id: str) -> SectionRecord | None:
        return self.sections.get(section_id)

    def get_figure(self, figure_id: str) -> FigureRecord | None:
        return self.figures.get(figure_id)

    def list_references(
        self,
        paper_id: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> CitationPage | None:
        self.reference_calls.append({"paper_id": paper_id, "limit": limit, "offset": offset})
        if paper_id not in self.paper_ids:
            return None
        return self._page(self.references.get(paper_id, ()), limit=limit, offset=offset)

    def list_citations(
        self,
        paper_id: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> CitationPage | None:
        self.citation_calls.append({"paper_id": paper_id, "limit": limit, "offset": offset})
        if paper_id not in self.paper_ids:
            return None
        return self._page(self.citations.get(paper_id, ()), limit=limit, offset=offset)

    @staticmethod
    def _page(
        items: tuple[CitationRecord, ...],
        *,
        limit: int,
        offset: int,
    ) -> CitationPage:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be non-negative")
        return CitationPage(
            items=items[offset : offset + limit],
            limit=limit,
            offset=offset,
            total=len(items),
        )


def _client(
    *,
    content: FakeContentRepository,
    papers: FakePapersRepository | None = None,
    blob_store: BlobStore | None = None,
) -> TestClient:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        papers_repository=papers or FakePapersRepository(),
        content_repository=content,
        blob_store=blob_store,
    )
    return TestClient(app, raise_server_exceptions=False)


def _citation(
    paper_id: str,
    *,
    title: str,
    source: CitationSource = "parsed",
    context: str | None = None,
    year: int | None = 2024,
) -> CitationRecord:
    return CitationRecord(
        paper_id=paper_id,
        title=title,
        venue="Venue",
        year=year,
        status="ready",
        doi=f"10.1000/{paper_id}",
        arxiv_id=None,
        openalex_id=None,
        source=source,
        context=context,
    )


def test_outline_returns_ordered_sections_and_figure_anchors() -> None:
    outline = PaperOutlineRecord(
        paper_id=PDF_ID,
        title="A Paper",
        sections=(
            OutlineSectionRecord(
                id="sec-1", title="Abstract", kind="abstract", order=0, chunk_count=1
            ),
            OutlineSectionRecord(
                id="sec-2", title="Introduction", kind="introduction", order=1, chunk_count=2
            ),
        ),
        figures=(
            OutlineFigureRecord(
                id="fig-1",
                label="Fig. 1",
                caption="Overview",
                page=2,
                bbox=(1.0, 2.0, 3.0, 4.0),
                order=0,
                image_blob="a" * 64,
            ),
            OutlineFigureRecord(
                id="fig-2",
                label=None,
                caption="No image",
                page=None,
                bbox=None,
                order=1,
                image_blob=None,
            ),
        ),
    )
    repository = FakeContentRepository(outlines=[outline])

    with _client(content=repository) as client:
        response = client.get(f"/api/v1/papers/{PDF_ID}/outline")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "paper_id": PDF_ID,
        "title": "A Paper",
        "sections": [
            {
                "id": "sec-1",
                "title": "Abstract",
                "kind": "abstract",
                "order": 0,
                "chunk_count": 1,
            },
            {
                "id": "sec-2",
                "title": "Introduction",
                "kind": "introduction",
                "order": 1,
                "chunk_count": 2,
            },
        ],
        "figures": [
            {
                "id": "fig-1",
                "label": "Fig. 1",
                "caption": "Overview",
                "page": 2,
                "bbox": [1.0, 2.0, 3.0, 4.0],
                "order": 0,
                "image_url": "/api/v1/figures/fig-1/image",
            },
            {
                "id": "fig-2",
                "label": None,
                "caption": "No image",
                "page": None,
                "bbox": None,
                "order": 1,
                "image_url": None,
            },
        ],
    }
    assert "image_blob" not in body["figures"][0]
    assert "a" * 64 not in response.text


def test_outline_missing_paper_returns_404_envelope() -> None:
    with _client(content=FakeContentRepository()) as client:
        response = client.get("/api/v1/papers/missing/outline")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Paper not found",
            "details": {"id": "missing"},
        }
    }


def test_section_returns_reconstructed_text_without_duplicated_overlap() -> None:
    text = (
        "Intro sentence one has several words. "
        "Intro sentence two continues the paragraph with more words. "
        "Intro sentence three closes the first paragraph. "
        "Second paragraph explains the method in detail. "
        "Second paragraph ends with a final sentence."
    )
    raw_chunks = chunk_section_text(text, config=ChunkingConfig(target_tokens=12, overlap_tokens=5))
    assert len(raw_chunks) >= 2
    assert any(
        later.char_start < earlier.char_end
        for earlier, later in zip(raw_chunks, raw_chunks[1:], strict=False)
    )
    chunks = tuple(
        ChunkRecord(
            id=f"chunk-{index}",
            text=chunk.text,
            order=chunk.order,
            token_count=chunk.token_count,
            char_start=chunk.char_start,
            char_end=chunk.char_end,
        )
        for index, chunk in enumerate(raw_chunks)
    )
    section = SectionRecord(
        id="sec-1",
        paper_id=PDF_ID,
        title="Introduction",
        kind="introduction",
        order=1,
        chunks=chunks,
    )
    repository = FakeContentRepository(sections=[section])

    with _client(content=repository) as client:
        response = client.get("/api/v1/sections/sec-1")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "sec-1"
    assert body["paper_id"] == PDF_ID
    assert body["title"] == "Introduction"
    assert body["kind"] == "introduction"
    assert body["order"] == 1
    assert body["text"] == normalize_section_text(text)
    assert body["text"].count("Intro sentence one") == 1
    assert len(body["chunks"]) == len(chunks)
    assert body["chunks"][0] == {
        "id": "chunk-0",
        "order": 0,
        "text": chunks[0].text,
        "token_count": chunks[0].token_count,
        "char_start": chunks[0].char_start,
        "char_end": chunks[0].char_end,
    }
    assert "".join(chunk["text"] for chunk in body["chunks"]) != body["text"]


def test_section_missing_returns_404_envelope() -> None:
    with _client(content=FakeContentRepository()) as client:
        response = client.get("/api/v1/sections/missing")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Section not found",
            "details": {"id": "missing"},
        }
    }


def test_section_with_invalid_spans_returns_500_envelope() -> None:
    section = SectionRecord(
        id="sec-bad",
        paper_id=PDF_ID,
        title="Broken",
        kind="other",
        order=0,
        chunks=(
            ChunkRecord(
                id="c1",
                text="abcd",
                order=0,
                token_count=1,
                char_start=0,
                char_end=4,
            ),
            ChunkRecord(
                id="c2",
                text="wxyz",
                order=1,
                token_count=1,
                char_start=10,
                char_end=14,
            ),
        ),
    )
    repository = FakeContentRepository(sections=[section])

    with _client(content=repository) as client:
        response = client.get("/api/v1/sections/sec-bad")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "invalid_section_chunks"
    assert response.json()["error"]["details"] == {"id": "sec-bad"}


def test_figure_metadata_returns_caption_ocr_and_image_url_without_blob_key() -> None:
    figure = FigureRecord(
        id="fig-1",
        paper_id=PDF_ID,
        label="Fig. 1",
        caption="A caption",
        ocr_text="OCR text",
        page=3,
        bbox=(10.5, 20.0, 30.25, 40.0),
        order=2,
        image_blob="b" * 64,
    )
    repository = FakeContentRepository(figures=[figure])

    with _client(content=repository) as client:
        response = client.get("/api/v1/figures/fig-1")

    assert response.status_code == 200
    assert response.json() == {
        "id": "fig-1",
        "paper_id": PDF_ID,
        "label": "Fig. 1",
        "caption": "A caption",
        "ocr_text": "OCR text",
        "page": 3,
        "bbox": [10.5, 20.0, 30.25, 40.0],
        "order": 2,
        "image_url": "/api/v1/figures/fig-1/image",
    }
    assert "image_blob" not in response.json()
    assert "b" * 64 not in response.text


def test_figure_missing_returns_404_envelope() -> None:
    with _client(content=FakeContentRepository()) as client:
        response = client.get("/api/v1/figures/missing")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Figure not found",
            "details": {"id": "missing"},
        }
    }


def test_citation_lists_include_provenance_and_paginate(tmp_path: Path) -> None:
    references = (
        _citation(CITED_ID, title="Alpha", source="parsed", context="Section 2"),
        _citation("p3", title="Beta", source="manual"),
        _citation("p4", title="Gamma", source="parsed"),
    )
    citations = (
        _citation(CITING_ID, title="Citing A", source="manual", context="Earlier work"),
        _citation("p5", title="Citing B", source="parsed"),
    )
    repository = FakeContentRepository(
        paper_ids=[PDF_ID], references={PDF_ID: references}, citations={PDF_ID: citations}
    )

    with _client(content=repository) as client:
        ref_page = client.get(
            f"/api/v1/papers/{PDF_ID}/references",
            params={"limit": "2", "offset": "1"},
        )
        incoming_page = client.get(
            f"/api/v1/papers/{PDF_ID}/citations",
            params={"limit": "1", "offset": "0"},
        )

    assert ref_page.status_code == 200
    ref_body = ref_page.json()
    assert ref_body["limit"] == 2
    assert ref_body["offset"] == 1
    assert ref_body["total"] == 3
    assert [item["paper_id"] for item in ref_body["items"]] == ["p3", "p4"]
    assert ref_body["items"][0] == {
        "paper_id": "p3",
        "title": "Beta",
        "venue": "Venue",
        "year": 2024,
        "status": "ready",
        "doi": "10.1000/p3",
        "arxiv_id": None,
        "openalex_id": None,
        "source": "manual",
        "context": None,
    }
    assert ref_body["items"][1]["source"] == "parsed"

    assert incoming_page.status_code == 200
    incoming_body = incoming_page.json()
    assert incoming_body["limit"] == 1
    assert incoming_body["offset"] == 0
    assert incoming_body["total"] == 2
    assert incoming_body["items"][0]["paper_id"] == CITING_ID
    assert incoming_body["items"][0]["source"] == "manual"
    assert incoming_body["items"][0]["context"] == "Earlier work"

    assert repository.reference_calls == [{"paper_id": PDF_ID, "limit": 2, "offset": 1}]
    assert repository.citation_calls == [{"paper_id": PDF_ID, "limit": 1, "offset": 0}]


@pytest.mark.parametrize("endpoint", ["references", "citations"])
def test_citation_lists_missing_paper_and_invalid_pagination(endpoint: str) -> None:
    repository = FakeContentRepository(paper_ids=[PDF_ID])

    with _client(content=repository) as client:
        missing = client.get(f"/api/v1/papers/missing/{endpoint}")
        bad_limit = client.get(
            f"/api/v1/papers/{PDF_ID}/{endpoint}",
            params={"limit": "101"},
        )
        bad_offset = client.get(
            f"/api/v1/papers/{PDF_ID}/{endpoint}",
            params={"offset": "-1"},
        )

    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    assert missing.json()["error"]["details"] == {"id": "missing"}

    assert bad_limit.status_code == 422
    assert bad_limit.json()["error"]["code"] == "validation_error"
    assert bad_offset.status_code == 422
    assert bad_offset.json()["error"]["code"] == "validation_error"
    expected_call = [{"paper_id": "missing", "limit": 20, "offset": 0}]
    if endpoint == "references":
        assert repository.reference_calls == expected_call
        assert repository.citation_calls == []
    else:
        assert repository.citation_calls == expected_call
        assert repository.reference_calls == []


def _blob_app(
    tmp_path: Path,
    *,
    paper: PaperRecord | None = None,
    figures: Iterable[FigureRecord] = (),
    store: BlobStore | None = None,
) -> tuple[TestClient, FilesystemBlobStore]:
    filesystem_store = FilesystemBlobStore(tmp_path / "blobs")
    blob_store = store or filesystem_store
    papers = FakePapersRepository([paper] if paper is not None else [])
    content = FakeContentRepository(figures=figures)
    return _client(content=content, papers=papers, blob_store=blob_store), filesystem_store


def test_pdf_streams_with_content_type_etag_range_and_conditional_get(tmp_path: Path) -> None:
    pdf_bytes = b"%PDF-1.7\n" + bytes(range(256)) * 300
    store = FilesystemBlobStore(tmp_path / "blobs")
    key = store.put_bytes(pdf_bytes)
    paper = make_paper_record(paper_id=PDF_ID, pdf_blob=key, status="ready")
    client, _ = _blob_app(tmp_path, paper=paper, store=store)

    with client:
        full = client.get(f"/api/v1/papers/{PDF_ID}/pdf")
        partial = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=0-15"},
        )
        suffix = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=-10"},
        )
        conditional = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"If-None-Match": f'"{key}"'},
        )
        not_modified = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"If-None-Match": '"other"'},
        )
        invalid_range = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": f"bytes={len(pdf_bytes)}-"},
        )

    assert full.status_code == 200
    assert full.headers["content-type"].startswith("application/pdf")
    assert full.headers["etag"] == f'"{key}"'
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["content-length"] == str(len(pdf_bytes))
    assert full.content == pdf_bytes

    assert partial.status_code == 206
    assert partial.headers["content-range"] == f"bytes 0-15/{len(pdf_bytes)}"
    assert partial.headers["content-length"] == "16"
    assert partial.headers["etag"] == f'"{key}"'
    assert partial.content == pdf_bytes[:16]

    assert suffix.status_code == 206
    assert (
        suffix.headers["content-range"]
        == f"bytes {len(pdf_bytes) - 10}-{len(pdf_bytes) - 1}/{len(pdf_bytes)}"
    )
    assert suffix.content == pdf_bytes[-10:]

    assert conditional.status_code == 304
    assert conditional.headers["etag"] == f'"{key}"'
    assert conditional.content == b""

    assert not_modified.status_code == 200
    assert not_modified.content == pdf_bytes

    assert invalid_range.status_code == 416
    assert invalid_range.headers["content-range"] == f"bytes */{len(pdf_bytes)}"
    assert invalid_range.json()["error"]["code"] == "range_not_satisfiable"
    assert invalid_range.json()["error"]["details"] == {"size": len(pdf_bytes)}
    assert str(tmp_path) not in invalid_range.text


def test_figure_image_streams_png_with_strong_etag(tmp_path: Path) -> None:
    image_bytes = b"\x89PNG\r\n\x1a\n" + b"image-data" * 100
    store = FilesystemBlobStore(tmp_path / "blobs")
    key = store.put_bytes(image_bytes)
    figure = FigureRecord(
        id="fig-1",
        paper_id=PDF_ID,
        label="Fig. 1",
        caption="Caption",
        ocr_text="OCR",
        page=1,
        bbox=(0.0, 0.0, 10.0, 10.0),
        order=0,
        image_blob=key,
    )
    client, _ = _blob_app(tmp_path, figures=[figure], store=store)

    with client:
        response = client.get("/api/v1/figures/fig-1/image")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert response.headers["etag"] == f'"{key}"'
    assert response.headers["accept-ranges"] == "bytes"
    assert response.content == image_bytes
    assert str(tmp_path) not in response.headers.get("content-disposition", "")


class _TrackingHandle:
    def __init__(self, handle: BinaryIO, reads: list[int]) -> None:
        self._handle = handle
        self._reads = reads
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        assert size != -1, "streaming must always pass an explicit bounded read size"
        self._reads.append(size)
        return self._handle.read(size)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._handle.seek(offset, whence)

    def tell(self) -> int:
        return self._handle.tell()

    def close(self) -> None:
        self.closed = True
        self._handle.close()


class _TrackingBlobStore:
    def __init__(self, inner: FilesystemBlobStore) -> None:
        self._inner = inner
        self.reads: list[int] = []
        self.handles: list[_TrackingHandle] = []

    def open(self, key: str) -> BinaryIO:
        handle = _TrackingHandle(self._inner.open(key), self.reads)
        self.handles.append(handle)
        return cast(BinaryIO, handle)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def test_pdf_streaming_uses_bounded_reads_and_closes_handle(tmp_path: Path) -> None:
    pdf_bytes = b"%PDF-1.7\n" + b"x" * 150_000
    store = FilesystemBlobStore(tmp_path / "blobs")
    key = store.put_bytes(pdf_bytes)
    tracking = _TrackingBlobStore(store)
    paper = make_paper_record(paper_id=PDF_ID, pdf_blob=key, status="ready")
    client, _ = _blob_app(tmp_path, paper=paper, store=cast(BlobStore, tracking))

    with client:
        response = client.get(f"/api/v1/papers/{PDF_ID}/pdf")

    assert response.status_code == 200
    assert response.content == pdf_bytes
    assert tracking.reads
    assert all(0 < size <= 64 * 1024 for size in tracking.reads)
    assert sum(tracking.reads) >= len(pdf_bytes)
    assert len(tracking.handles) == 1
    assert tracking.handles[0].closed


def test_missing_or_unavailable_blobs_return_404_envelopes(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    missing_key = "a" * 64
    with_pdf = make_paper_record(
        paper_id="paper-with-bad-pdf", pdf_blob=missing_key, status="ready"
    )
    without_pdf = make_paper_record(paper_id="paper-no-pdf", pdf_blob=None, status="ready")
    figure_missing_blob = FigureRecord(
        id="fig-missing",
        paper_id="paper-with-bad-pdf",
        label=None,
        caption=None,
        ocr_text=None,
        page=None,
        bbox=None,
        order=0,
        image_blob=missing_key,
    )
    figure_without_image = FigureRecord(
        id="fig-no-image",
        paper_id="paper-with-bad-pdf",
        label=None,
        caption=None,
        ocr_text=None,
        page=None,
        bbox=None,
        order=1,
        image_blob=None,
    )
    papers = FakePapersRepository([with_pdf, without_pdf])
    content = FakeContentRepository(figures=[figure_missing_blob, figure_without_image])
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        papers_repository=papers,
        content_repository=content,
        blob_store=store,
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        missing_pdf_blob = client.get("/api/v1/papers/paper-with-bad-pdf/pdf")
        no_pdf = client.get("/api/v1/papers/paper-no-pdf/pdf")
        missing_paper = client.get("/api/v1/papers/no-such-paper/pdf")
        missing_figure_blob = client.get("/api/v1/figures/fig-missing/image")
        no_figure_image = client.get("/api/v1/figures/fig-no-image/image")
        missing_figure = client.get("/api/v1/figures/no-such-figure/image")

    for response in (
        missing_pdf_blob,
        no_pdf,
        missing_paper,
        missing_figure_blob,
        no_figure_image,
        missing_figure,
    ):
        assert response.status_code == 404
        assert set(response.json()) == {"error"}
        assert response.json()["error"]["code"] == "not_found"
        assert response.json()["error"]["details"]
        assert missing_key not in response.text
        assert str(tmp_path) not in response.text

    assert missing_pdf_blob.json()["error"] == {
        "code": "not_found",
        "message": "PDF not found",
        "details": {"paper_id": "paper-with-bad-pdf"},
    }
    assert no_pdf.json()["error"] == {
        "code": "not_found",
        "message": "PDF not available",
        "details": {"paper_id": "paper-no-pdf"},
    }
    assert missing_paper.json()["error"]["details"] == {"id": "no-such-paper"}
    assert missing_figure_blob.json()["error"] == {
        "code": "not_found",
        "message": "Figure image not found",
        "details": {"figure_id": "fig-missing"},
    }
    assert no_figure_image.json()["error"] == {
        "code": "not_found",
        "message": "Figure image not available",
        "details": {"figure_id": "fig-no-image"},
    }


def test_corrupt_pdf_returns_500_envelope_without_paths(tmp_path: Path) -> None:
    pdf_bytes = b"%PDF-1.7 corruptible"
    store = FilesystemBlobStore(tmp_path / "blobs")
    key = store.put_bytes(pdf_bytes)
    stored_path = tmp_path / "blobs" / key[:2] / key[2:4] / key
    stored_path.write_bytes(b"tampered")
    paper = make_paper_record(paper_id=PDF_ID, pdf_blob=key, status="ready")
    client, _ = _blob_app(tmp_path, paper=paper, store=store)

    with client:
        response = client.get(f"/api/v1/papers/{PDF_ID}/pdf")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "blob_corrupt"
    assert response.json()["error"]["details"] == {"paper_id": PDF_ID}
    assert str(tmp_path) not in response.text
    assert key not in response.text


def test_head_pdf_returns_headers_closes_handle_and_does_not_stream(tmp_path: Path) -> None:
    pdf_bytes = b"%PDF-1.7\n" + b"head-check" * 1000
    store = FilesystemBlobStore(tmp_path / "blobs")
    key = store.put_bytes(pdf_bytes)
    tracking = _TrackingBlobStore(store)
    paper = make_paper_record(paper_id=PDF_ID, pdf_blob=key, status="ready")
    client, _ = _blob_app(tmp_path, paper=paper, store=cast(BlobStore, tracking))

    with client:
        full = client.head(f"/api/v1/papers/{PDF_ID}/pdf")
        partial = client.head(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=0-9"},
        )

    assert full.status_code == 200
    assert full.headers["content-type"].startswith("application/pdf")
    assert full.headers["etag"] == f'"{key}"'
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["content-length"] == str(len(pdf_bytes))
    assert full.content == b""

    assert partial.status_code == 206
    assert partial.headers["content-range"] == f"bytes 0-9/{len(pdf_bytes)}"
    assert partial.headers["content-length"] == "10"
    assert partial.content == b""

    assert tracking.reads == []
    assert len(tracking.handles) == 2
    assert all(handle.closed for handle in tracking.handles)


def test_range_edge_cases_and_if_range_handling(tmp_path: Path) -> None:
    pdf_bytes = b"%PDF-1.7\n" + bytes(range(256)) * 300
    store = FilesystemBlobStore(tmp_path / "blobs")
    key = store.put_bytes(pdf_bytes)
    paper = make_paper_record(paper_id=PDF_ID, pdf_blob=key, status="ready")
    client, _ = _blob_app(tmp_path, paper=paper, store=store)

    with client:
        invalid_headers = [
            "bytes=0-1,4-5",
            "items=0-1",
            "bytes=5",
            "bytes=9-2",
            "bytes=-0",
        ]
        invalid = [
            client.get(f"/api/v1/papers/{PDF_ID}/pdf", headers={"Range": header})
            for header in invalid_headers
        ]
        clamped = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=10-999999999"},
        )
        oversized_suffix = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=-999999999"},
        )
        if_range_match = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=0-9", "If-Range": f'"{key}"'},
        )
        if_range_stale = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=0-9", "If-Range": '"stale"'},
        )
        if_range_weak = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=0-9", "If-Range": f'W/"{key}"'},
        )
        if_range_date = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=0-9", "If-Range": "Wed, 21 Oct 2015 07:28:00 GMT"},
        )

    for response in invalid:
        assert response.status_code == 416
        assert response.headers["content-range"] == f"bytes */{len(pdf_bytes)}"
        assert response.json()["error"]["code"] == "range_not_satisfiable"

    assert clamped.status_code == 206
    assert clamped.headers["content-range"] == f"bytes 10-{len(pdf_bytes) - 1}/{len(pdf_bytes)}"
    assert clamped.content == pdf_bytes[10:]

    assert oversized_suffix.status_code == 206
    assert (
        oversized_suffix.headers["content-range"]
        == f"bytes 0-{len(pdf_bytes) - 1}/{len(pdf_bytes)}"
    )
    assert oversized_suffix.content == pdf_bytes

    assert if_range_match.status_code == 206
    assert if_range_match.content == pdf_bytes[:10]

    for response in (if_range_stale, if_range_weak, if_range_date):
        assert response.status_code == 200
        assert response.headers["content-length"] == str(len(pdf_bytes))
        assert response.content == pdf_bytes


def test_empty_pdf_streams_empty_and_rejects_range(tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path / "blobs")
    key = store.put_bytes(b"")
    paper = make_paper_record(paper_id=PDF_ID, pdf_blob=key, status="ready")
    client, _ = _blob_app(tmp_path, paper=paper, store=store)

    with client:
        full = client.get(f"/api/v1/papers/{PDF_ID}/pdf")
        partial = client.get(
            f"/api/v1/papers/{PDF_ID}/pdf",
            headers={"Range": "bytes=0-0"},
        )
        head = client.head(f"/api/v1/papers/{PDF_ID}/pdf")

    assert full.status_code == 200
    assert full.headers["content-length"] == "0"
    assert full.content == b""
    assert head.status_code == 200
    assert head.headers["content-length"] == "0"
    assert head.content == b""
    assert partial.status_code == 416
    assert partial.headers["content-range"] == "bytes */0"
    assert partial.json()["error"]["details"] == {"size": 0}
