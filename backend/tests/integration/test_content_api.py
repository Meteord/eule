from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.schema import apply_schema
from app.graph.structure import (
    CitationInput,
    FigureInput,
    PaperStructure,
    PaperStructureRepository,
    SectionInput,
)
from app.ingest.structure.chunking import ChunkingConfig, chunk_section_text, normalize_section_text
from app.main import create_app
from app.storage.blobs import FilesystemBlobStore

pytestmark = pytest.mark.integration


def test_content_api_outline_sections_figures_pdf_and_missing_blob(
    neo4j_client: Neo4jClient,
    neo4j_settings: Settings,
    tmp_path: Path,
) -> None:
    apply_schema(neo4j_client)
    papers = PapersRepository(neo4j_client)
    structure = PaperStructureRepository(neo4j_client)
    store = FilesystemBlobStore(tmp_path / "blobs")

    paper = papers.upsert(
        PaperUpsertInput(
            title="Content API Paper",
            venue="Test Venue",
            year=2024,
            status="ready",
        )
    ).paper
    pdf_bytes = b"%PDF-1.7\n" + b"content " * 1000
    pdf_key = store.put_bytes(pdf_bytes)
    papers.update_pdf_blob(paper.id, pdf_key)

    image_bytes = b"\x89PNG\r\n\x1a\n" + b"figure-bytes" * 10
    image_key = store.put_bytes(image_bytes)

    first_text = (
        "First section opens with overlapping content. "
        "The second sentence adds detail to the overlap. "
        "A third sentence closes the first paragraph. "
        "The next paragraph begins after a blank line. "
        "Final sentence wraps up the section."
    )
    second_text = "Methods are short. They still produce a chunk."
    first_chunks = chunk_section_text(
        first_text,
        config=ChunkingConfig(target_tokens=12, overlap_tokens=5),
    )
    second_chunks = chunk_section_text(second_text)
    cited_a = papers.upsert(PaperUpsertInput(title="Cited A", status="ready")).paper
    cited_b = papers.upsert(PaperUpsertInput(title="Cited B", status="ready")).paper
    cited_c = papers.upsert(PaperUpsertInput(title="Cited C", status="ready")).paper

    structure.replace_paper_structure(
        paper.id,
        PaperStructure(
            sections=(
                SectionInput(
                    kind="introduction",
                    title="Introduction",
                    order=0,
                    chunks=first_chunks,
                ),
                SectionInput(
                    kind="methods",
                    title="Methods",
                    order=1,
                    chunks=second_chunks,
                ),
            ),
            figures=(
                FigureInput(
                    order=0,
                    label="Fig. 1",
                    caption="Overview",
                    ocr_text="OCR overview",
                    page=2,
                    bbox=(1.0, 2.0, 3.0, 4.0),
                    image_blob=image_key,
                ),
                FigureInput(
                    order=1,
                    label="Fig. 2",
                    caption="No image",
                ),
            ),
            citations=(
                CitationInput(paper_id=cited_a.id, context="Parsed reference A"),
                CitationInput(paper_id=cited_b.id, context="Parsed reference B"),
            ),
        ),
    )
    structure.add_manual_citation(paper.id, cited_b.id, context="Manual reference B")
    structure.add_manual_citation(paper.id, cited_c.id, context="Manual reference C")

    ghost = papers.upsert(PaperUpsertInput(title="Ghost PDF", status="ready")).paper
    papers.update_pdf_blob(ghost.id, "f" * 64)

    with TestClient(
        create_app(settings=neo4j_settings, blob_store=store),
        raise_server_exceptions=False,
    ) as client:
        outline = client.get(f"/api/v1/papers/{paper.id}/outline")
        assert outline.status_code == 200
        outline_body = outline.json()
        assert outline_body["paper_id"] == paper.id
        assert outline_body["title"] == "Content API Paper"
        assert [section["title"] for section in outline_body["sections"]] == [
            "Introduction",
            "Methods",
        ]
        assert [section["kind"] for section in outline_body["sections"]] == [
            "introduction",
            "methods",
        ]
        assert outline_body["sections"][0]["chunk_count"] == len(first_chunks)
        assert [figure["label"] for figure in outline_body["figures"]] == ["Fig. 1", "Fig. 2"]
        figure_one_id = outline_body["figures"][0]["id"]
        figure_two_id = outline_body["figures"][1]["id"]
        assert outline_body["figures"][0]["image_url"] == (f"/api/v1/figures/{figure_one_id}/image")
        assert outline_body["figures"][1]["image_url"] is None
        assert image_key not in outline.text
        assert pdf_key not in outline.text
        assert str(tmp_path) not in outline.text

        section = client.get(f"/api/v1/sections/{outline_body['sections'][0]['id']}")
        assert section.status_code == 200
        section_body = section.json()
        assert section_body["text"] == normalize_section_text(first_text)
        assert section_body["text"].count("First section opens") == 1
        assert len(section_body["chunks"]) == len(first_chunks)
        assert any(
            later["char_start"] < earlier["char_end"]
            for earlier, later in zip(
                section_body["chunks"], section_body["chunks"][1:], strict=False
            )
        )
        assert "".join(chunk["text"] for chunk in section_body["chunks"]) != section_body["text"]
        assert image_key not in section.text

        figure = client.get(f"/api/v1/figures/{figure_one_id}")
        assert figure.status_code == 200
        figure_body = figure.json()
        assert figure_body["caption"] == "Overview"
        assert figure_body["ocr_text"] == "OCR overview"
        assert figure_body["page"] == 2
        assert figure_body["bbox"] == [1.0, 2.0, 3.0, 4.0]
        assert figure_body["image_url"] == f"/api/v1/figures/{figure_one_id}/image"
        assert "image_blob" not in figure_body
        assert image_key not in figure.text
        assert str(tmp_path) not in figure.text

        image = client.get(f"/api/v1/figures/{figure_one_id}/image")
        assert image.status_code == 200
        assert image.headers["content-type"].startswith("image/png")
        assert image.headers["etag"] == f'"{image_key}"'
        assert image.content == image_bytes

        pdf = client.get(f"/api/v1/papers/{paper.id}/pdf")
        assert pdf.status_code == 200
        assert pdf.headers["content-type"].startswith("application/pdf")
        assert pdf.headers["etag"] == f'"{pdf_key}"'
        assert pdf.headers["accept-ranges"] == "bytes"
        assert pdf.content == pdf_bytes

        partial = client.get(
            f"/api/v1/papers/{paper.id}/pdf",
            headers={"Range": "bytes=0-7"},
        )
        assert partial.status_code == 206
        assert partial.headers["content-range"] == f"bytes 0-7/{len(pdf_bytes)}"
        assert partial.content == pdf_bytes[:8]

        cached = client.get(
            f"/api/v1/papers/{paper.id}/pdf",
            headers={"If-None-Match": f'"{pdf_key}"'},
        )
        assert cached.status_code == 304

        missing_image = client.get(f"/api/v1/figures/{figure_two_id}/image")
        assert missing_image.status_code == 404
        assert missing_image.json()["error"]["code"] == "not_found"
        assert missing_image.json()["error"]["details"] == {"figure_id": figure_two_id}

        missing_blob = client.get(f"/api/v1/papers/{ghost.id}/pdf")
        assert missing_blob.status_code == 404
        assert missing_blob.json()["error"] == {
            "code": "not_found",
            "message": "PDF not found",
            "details": {"paper_id": ghost.id},
        }
        assert "f" * 64 not in missing_blob.text
        assert str(tmp_path) not in missing_blob.text

        missing_resources = [
            (client.get("/api/v1/papers/no-such-paper/outline"), "Paper not found", "id"),
            (client.get("/api/v1/sections/no-such-section"), "Section not found", "id"),
            (client.get("/api/v1/figures/no-such-figure"), "Figure not found", "id"),
        ]
        for response, message, detail_key in missing_resources:
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "not_found"
            assert response.json()["error"]["message"] == message
            assert detail_key in response.json()["error"]["details"]

    # Citation provenance and pagination use the same seeded graph.
    with TestClient(
        create_app(settings=neo4j_settings, blob_store=store),
        raise_server_exceptions=False,
    ) as client:
        references = client.get(
            f"/api/v1/papers/{paper.id}/references",
            params={"limit": "2", "offset": "1"},
        )
        assert references.status_code == 200
        ref_body = references.json()
        assert ref_body["limit"] == 2
        assert ref_body["offset"] == 1
        assert ref_body["total"] == 3
        assert [item["title"] for item in ref_body["items"]] == ["Cited B", "Cited C"]
        assert ref_body["items"][0]["source"] == "manual"
        assert ref_body["items"][0]["context"] == "Manual reference B"
        assert ref_body["items"][1]["source"] == "manual"
        assert ref_body["items"][1]["context"] == "Manual reference C"

        all_references = client.get(f"/api/v1/papers/{paper.id}/references").json()
        assert {item["title"]: item["source"] for item in all_references["items"]} == {
            "Cited A": "parsed",
            "Cited B": "manual",
            "Cited C": "manual",
        }
        assert all_references["total"] == 3

        missing_refs = client.get("/api/v1/papers/missing/references")
        assert missing_refs.status_code == 404
        assert missing_refs.json()["error"]["code"] == "not_found"
        assert missing_refs.json()["error"]["details"] == {"id": "missing"}

    # Incoming citations with both parsed and manual provenance.
    citing_parsed = papers.upsert(PaperUpsertInput(title="Citing A", status="ready")).paper
    citing_manual = papers.upsert(PaperUpsertInput(title="Citing B", status="ready")).paper
    structure.replace_paper_structure(
        citing_parsed.id,
        PaperStructure(
            citations=(CitationInput(paper_id=paper.id, context="Parsed incoming"),),
        ),
    )
    structure.add_manual_citation(citing_manual.id, paper.id, context="Manual incoming")
    with TestClient(
        create_app(settings=neo4j_settings, blob_store=store),
        raise_server_exceptions=False,
    ) as client:
        citations = client.get(f"/api/v1/papers/{paper.id}/citations")
        assert citations.status_code == 200
        citation_body = citations.json()
        assert citation_body["total"] == 2
        assert [item["title"] for item in citation_body["items"]] == [
            "Citing A",
            "Citing B",
        ]
        assert [item["source"] for item in citation_body["items"]] == ["parsed", "manual"]
        assert [item["context"] for item in citation_body["items"]] == [
            "Parsed incoming",
            "Manual incoming",
        ]

        paginated = client.get(
            f"/api/v1/papers/{paper.id}/citations",
            params={"limit": "1", "offset": "1"},
        )
        assert paginated.status_code == 200
        assert paginated.json()["total"] == 2
        assert [item["title"] for item in paginated.json()["items"]] == ["Citing B"]

        missing_citations = client.get("/api/v1/papers/missing/citations")
        assert missing_citations.status_code == 404
        assert missing_citations.json()["error"]["code"] == "not_found"
