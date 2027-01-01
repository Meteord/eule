from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.categories import CategoriesRepository, CategoryCreateInput
from app.graph.driver import Neo4jClient
from app.graph.notes import NoteCreateInput, NoteParent, NotesRepository
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.schema import LOCAL_USER_ID, apply_schema
from app.graph.structure import (
    AuthorInput,
    ChunkInput,
    FigureInput,
    PaperStructure,
    PaperStructureRepository,
    SectionInput,
)
from app.main import create_app
from app.search.provider import EmbeddingProviders, EmbeddingTransientError, TextInput
from app.search.registry import parse_embedding_spaces, spaces_to_config
from app.search.service import EmbeddingService
from app.search.store import Neo4jVectorStore
from tests.embedding_fakes import (
    FakeEmbeddingProvider,
    deterministic_vector,
)

pytestmark = pytest.mark.integration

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


@dataclass(frozen=True)
class SearchApiContext:
    client: TestClient
    neo4j_client: Neo4jClient
    provider: FakeEmbeddingProvider
    parent_category: str
    child_category: str
    other_category: str
    papers: dict[str, str]
    sections: dict[str, str]
    chunks: dict[str, str]
    figures: dict[str, str]
    notes: dict[str, str]


def _chunk_inputs(texts: list[str]) -> tuple[ChunkInput, ...]:
    offset = 0
    chunks: list[ChunkInput] = []
    for order, text in enumerate(texts):
        chunks.append(
            ChunkInput(
                text=text,
                order=order,
                token_count=len(text.split()),
                char_start=offset,
                char_end=offset + len(text),
            )
        )
        offset += len(text)
    return tuple(chunks)


def _chunk_ids(neo4j_client: Neo4jClient, paper_id: str) -> dict[str, str]:
    rows = neo4j_client.query(
        "MATCH (p:Paper {id: $id})-[:HAS_SECTION]->(:Section)-[:HAS_CHUNK]->(c:Chunk) "
        "RETURN c.text AS text, c.id AS id",
        {"id": paper_id},
    )
    return {str(row["text"]): str(row["id"]) for row in rows}


def _section_ids(neo4j_client: Neo4jClient, paper_id: str) -> dict[str, str]:
    rows = neo4j_client.query(
        "MATCH (p:Paper {id: $id})-[:HAS_SECTION]->(s:Section) RETURN s.kind AS kind, s.id AS id",
        {"id": paper_id},
    )
    return {str(row["kind"]): str(row["id"]) for row in rows}


def _figure_ids(neo4j_client: Neo4jClient, paper_id: str) -> dict[str, str]:
    rows = neo4j_client.query(
        "MATCH (p:Paper {id: $id})-[:HAS_FIGURE]->(f:Figure) "
        "RETURN f.caption AS caption, f.id AS id",
        {"id": paper_id},
    )
    return {str(row["caption"]): str(row["id"]) for row in rows}


@pytest.fixture
def search_context(
    neo4j_client: Neo4jClient,
    neo4j_settings: Settings,
) -> Iterator[SearchApiContext]:
    registry = parse_embedding_spaces({"text": TEXT, "image": IMAGE})
    settings = neo4j_settings.model_copy(update={"embedding_spaces": spaces_to_config(registry)})
    apply_schema(neo4j_client, registry)
    store = Neo4jVectorStore(neo4j_client)
    provider = FakeEmbeddingProvider()
    embedding_service = EmbeddingService(
        registry=registry,
        providers=EmbeddingProviders({"fake": provider}),
        store=store,
    )
    papers_repo = PapersRepository(neo4j_client)
    structure_repo = PaperStructureRepository(neo4j_client)
    notes_repo = NotesRepository(neo4j_client)
    categories_repo = CategoriesRepository(neo4j_client)

    parent_category = categories_repo.create(CategoryCreateInput(name="Machine Learning"))
    child_category = categories_repo.create(
        CategoryCreateInput(name="Retrieval", parent_id=parent_category.id)
    )
    other_category = categories_repo.create(CategoryCreateInput(name="Other"))

    p1 = papers_repo.upsert(
        PaperUpsertInput(
            title="Attention Mechanisms in Practice",
            abstract="A study of hybrid retrieval and transformers",
            year=2023,
            venue="NeurIPS",
            status="ready",
        )
    ).paper
    p2 = papers_repo.upsert(
        PaperUpsertInput(
            title="Unrelated Database Survey",
            abstract="A survey of database systems",
            year=2018,
            venue="SIGMOD",
            status="ready",
        )
    ).paper
    p3 = papers_repo.upsert(
        PaperUpsertInput(
            title="Attention in Other Domain",
            abstract="attention methods applied elsewhere",
            year=2024,
            venue="ICML",
            status="ready",
        )
    ).paper

    structure_repo.replace_paper_structure(
        p1.id,
        PaperStructure(
            authors=(AuthorInput("Alice Smith"), AuthorInput("Bob Jones")),
            sections=(
                SectionInput(
                    kind="methods",
                    title="Methods",
                    order=0,
                    chunks=_chunk_inputs(
                        [
                            "attention mechanisms with hybrid retrieval",
                            "attention mechanism details in methods",
                        ]
                    ),
                ),
                SectionInput(
                    kind="results",
                    title="Results",
                    order=1,
                    chunks=_chunk_inputs(["attention improves search results"]),
                ),
            ),
            figures=(
                FigureInput(
                    order=0,
                    label="Fig. 1",
                    caption="attention architecture diagram",
                    ocr_text="query key value",
                    page=2,
                    image_blob="blob-f1",
                ),
            ),
        ),
    )
    structure_repo.replace_paper_structure(
        p2.id,
        PaperStructure(
            authors=(AuthorInput("Carol White"),),
            sections=(
                SectionInput(
                    kind="methods",
                    title="Methods",
                    order=0,
                    chunks=_chunk_inputs(["attention baseline experiment"]),
                ),
            ),
            figures=(
                FigureInput(
                    order=0,
                    label="Fig. 1",
                    caption="dataset overview chart",
                    ocr_text="rows and columns",
                    page=5,
                    image_blob="blob-f2",
                ),
            ),
        ),
    )
    structure_repo.replace_paper_structure(
        p3.id,
        PaperStructure(
            authors=(AuthorInput("Alice Smith"),),
            sections=(
                SectionInput(
                    kind="introduction",
                    title="Introduction",
                    order=0,
                    chunks=_chunk_inputs(["attention introduction passage"]),
                ),
            ),
            figures=(
                FigureInput(
                    order=0,
                    label="Fig. 1",
                    caption="unrelated visual",
                    ocr_text="unrelated ocr",
                    page=1,
                    image_blob="blob-f3",
                ),
            ),
        ),
    )

    categories_repo.add_membership("paper", p1.id, child_category.id)
    categories_repo.add_membership("paper", p2.id, parent_category.id)
    categories_repo.add_membership("paper", p3.id, other_category.id)

    p1_sections = _section_ids(neo4j_client, p1.id)
    p2_sections = _section_ids(neo4j_client, p2.id)
    note1 = notes_repo.create(
        NoteCreateInput(
            kind="claim",
            title="Attention note",
            body="Claim about attention and retrieval",
            parent=NoteParent(type="section", id=p1_sections["methods"]),
        ),
        user_id=LOCAL_USER_ID,
    )
    note2 = notes_repo.create(
        NoteCreateInput(
            kind="note",
            title="Baseline note",
            body="attention baseline details",
            parent=NoteParent(type="section", id=p2_sections["methods"]),
        ),
        user_id=LOCAL_USER_ID,
    )
    categories_repo.add_membership("note", note1.id, child_category.id)
    categories_repo.add_membership("note", note2.id, parent_category.id)

    p1_chunks = _chunk_ids(neo4j_client, p1.id)
    p2_chunks = _chunk_ids(neo4j_client, p2.id)
    p3_chunks = _chunk_ids(neo4j_client, p3.id)
    p1_figures = _figure_ids(neo4j_client, p1.id)
    p2_figures = _figure_ids(neo4j_client, p2.id)
    p3_figures = _figure_ids(neo4j_client, p3.id)

    text_space = registry.require("text")
    image_space = registry.require("image")

    query_text_vector = deterministic_vector(text_space, TextInput("attention"))
    query_image_vector = deterministic_vector(image_space, TextInput("attention"))
    store.write_vectors(
        "Paper",
        text_space,
        {p1.id: query_text_vector, p2.id: query_text_vector, p3.id: query_text_vector},
    )
    store.write_vectors(
        "Chunk",
        text_space,
        {
            chunk_id: query_text_vector
            for chunk_id in (
                *p1_chunks.values(),
                *p2_chunks.values(),
                *p3_chunks.values(),
            )
        },
    )
    store.write_vectors(
        "Note",
        text_space,
        {note1.id: query_text_vector, note2.id: query_text_vector},
    )
    store.write_vectors(
        "Figure",
        text_space,
        {
            figure_id: query_text_vector
            for figure_id in (
                *p1_figures.values(),
                *p2_figures.values(),
                *p3_figures.values(),
            )
        },
    )
    # Figure 2 (dataset chart) has no matching caption/OCR word but matches the
    # query in the multimodal image space; figure 1 matches through wording.
    store.write_vectors(
        "Figure",
        image_space,
        {p2_figures["dataset overview chart"]: query_image_vector},
    )

    chunks = {
        "attention mechanisms with hybrid retrieval": p1_chunks[
            "attention mechanisms with hybrid retrieval"
        ],
        "attention mechanism details in methods": p1_chunks[
            "attention mechanism details in methods"
        ],
        "attention improves search results": p1_chunks["attention improves search results"],
        "attention baseline experiment": p2_chunks["attention baseline experiment"],
        "attention introduction passage": p3_chunks["attention introduction passage"],
    }
    figures = {
        "attention": p1_figures["attention architecture diagram"],
        "dataset": p2_figures["dataset overview chart"],
        "unrelated": p3_figures["unrelated visual"],
    }
    notes = {"p1": note1.id, "p2": note2.id}

    neo4j_client.query("CALL db.awaitIndexes(30)")

    with TestClient(
        create_app(settings=settings, embedding_service=embedding_service),
        raise_server_exceptions=False,
    ) as client:
        yield SearchApiContext(
            client=client,
            neo4j_client=neo4j_client,
            provider=provider,
            parent_category=parent_category.id,
            child_category=child_category.id,
            other_category=other_category.id,
            papers={"p1": p1.id, "p2": p2.id, "p3": p3.id},
            sections={"methods": p1_sections["methods"]},
            chunks=chunks,
            figures=figures,
            notes=notes,
        )


def _search(context: SearchApiContext, **params: Any) -> dict[str, Any]:
    response = context.client.get("/api/v1/search", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_hybrid_search_dedupes_papers_and_returns_typed_hits_with_debug(
    search_context: SearchApiContext,
) -> None:
    context = search_context
    body = _search(
        context,
        q="attention",
        mode="hybrid",
        top_k=50,
        debug="true",
    )

    hits = body["hits"]
    paper_hits = [hit for hit in hits if hit["type"] == "paper"]
    note_hits = [hit for hit in hits if hit["type"] == "note"]
    figure_hits = [hit for hit in hits if hit["type"] == "figure"]
    assert len(paper_hits) == len({hit["id"] for hit in paper_hits})
    assert {hit["id"] for hit in paper_hits} == set(context.papers.values())
    assert {hit["id"] for hit in note_hits} == set(context.notes.values())
    assert {hit["id"] for hit in figure_hits} == set(context.figures.values())

    p1_hit = next(hit for hit in paper_hits if hit["id"] == context.papers["p1"])
    assert p1_hit["payload"]["paper"]["id"] == context.papers["p1"]
    assert p1_hit["payload"]["paper"]["title"] == "Attention Mechanisms in Practice"
    assert p1_hit["payload"]["section"] is not None
    assert p1_hit["payload"]["section"]["kind"] in {"methods", "results"}
    assert p1_hit["payload"]["chunk_id"] in context.chunks.values()
    assert p1_hit["snippet"] is not None
    assert "attention" in p1_hit["snippet"].lower()

    p1_sources = {entry["source"]: entry for entry in p1_hit["debug"]["sources"]}
    assert {
        "keyword:paper",
        "keyword:chunk",
        "semantic:paper:text",
        "semantic:chunk:text",
    } <= set(p1_sources)
    for entry in p1_sources.values():
        assert entry["rank"] >= 1
        assert entry["score"] >= 0
        assert entry["rrf_score"] == pytest.approx(1 / (60 + entry["rank"]))

    note_hit = next(hit for hit in note_hits if hit["id"] == context.notes["p1"])
    assert note_hit["payload"]["title"] == "Attention note"
    assert note_hit["payload"]["kind"] == "claim"
    assert note_hit["payload"]["paper"]["id"] == context.papers["p1"]
    assert "attention" in note_hit["snippet"].lower()
    assert {entry["source"] for entry in note_hit["debug"]["sources"]} >= {
        "keyword:note",
        "semantic:note:text",
    }

    figure_hit = next(hit for hit in figure_hits if hit["id"] == context.figures["attention"])
    assert figure_hit["payload"]["image_url"] == (
        f"/api/v1/figures/{context.figures['attention']}/image"
    )
    assert figure_hit["payload"]["caption"] == "attention architecture diagram"
    assert figure_hit["payload"]["paper"]["id"] == context.papers["p1"]
    assert {entry["source"] for entry in figure_hit["debug"]["sources"]} >= {
        "keyword:figure",
        "semantic:figure:text",
    }


def test_text_query_finds_figures_through_caption_and_image_vectors(
    search_context: SearchApiContext,
) -> None:
    context = search_context
    hybrid = _search(
        context,
        q="attention",
        mode="hybrid",
        types="figure",
        top_k=50,
        debug="true",
    )
    figure_hits = {hit["id"]: hit for hit in hybrid["hits"]}
    assert set(figure_hits) == set(context.figures.values())
    assert len(hybrid["hits"]) == 3

    caption_figure = figure_hits[context.figures["attention"]]
    caption_sources = {entry["source"] for entry in caption_figure["debug"]["sources"]}
    assert "keyword:figure" in caption_sources
    assert "semantic:figure:text" in caption_sources

    image_figure = figure_hits[context.figures["dataset"]]
    image_sources = {entry["source"] for entry in image_figure["debug"]["sources"]}
    assert "semantic:figure:image" in image_sources
    assert "keyword:figure" not in image_sources
    assert image_figure["payload"]["caption"] == "dataset overview chart"

    keyword = _search(context, q="attention", mode="keyword", types="figure", top_k=50)
    assert {hit["id"] for hit in keyword["hits"]} == {context.figures["attention"]}

    semantic = _search(
        context,
        q="attention",
        mode="semantic",
        types="figure",
        top_k=50,
        debug="true",
    )
    semantic_hits = {hit["id"]: hit for hit in semantic["hits"]}
    assert set(semantic_hits) == set(context.figures.values())
    semantic_image_sources = {
        entry["source"] for entry in semantic_hits[context.figures["dataset"]]["debug"]["sources"]
    }
    assert "semantic:figure:image" in semantic_image_sources


def test_filters_apply_consistently_in_all_modes(
    search_context: SearchApiContext,
) -> None:
    context = search_context
    modes = ("keyword", "semantic", "hybrid")

    # paper_id filter applies to the result and to note/figure paper context.
    for mode in modes:
        body = _search(
            context,
            q="attention",
            mode=mode,
            top_k=50,
            paper_id=context.papers["p1"],
        )
        assert body["hits"]
        for hit in body["hits"]:
            if hit["type"] == "paper":
                assert hit["id"] == context.papers["p1"]
            else:
                assert hit["payload"]["paper"]["id"] == context.papers["p1"]

    # Category filter includes descendants: parent includes p1 (child) and p2.
    for mode in modes:
        body = _search(
            context,
            q="attention",
            mode=mode,
            top_k=50,
            category=context.parent_category,
        )
        hit_ids = {hit["id"] for hit in body["hits"]}
        assert hit_ids
        assert context.papers["p3"] not in hit_ids
        assert context.figures["unrelated"] not in hit_ids
        assert context.papers["p1"] in hit_ids
        for hit in body["hits"]:
            if hit["type"] == "paper":
                assert hit["id"] in {context.papers["p1"], context.papers["p2"]}
            else:
                assert hit["payload"]["paper"]["id"] in {
                    context.papers["p1"],
                    context.papers["p2"],
                }

    # Child category excludes the paper attached to the parent itself.
    for mode in modes:
        body = _search(
            context,
            q="attention",
            mode=mode,
            top_k=50,
            category=context.child_category,
        )
        assert body["hits"]
        for hit in body["hits"]:
            if hit["type"] == "paper":
                assert hit["id"] == context.papers["p1"]
            else:
                assert hit["payload"]["paper"]["id"] == context.papers["p1"]

    # Year range filters paper metadata and note/figure paper context.
    for mode in modes:
        body = _search(
            context,
            q="attention",
            mode=mode,
            top_k=50,
            year_from=2022,
            year_to=2023,
        )
        assert body["hits"]
        for hit in body["hits"]:
            if hit["type"] == "paper":
                assert hit["id"] == context.papers["p1"]
            else:
                assert hit["payload"]["paper"]["year"] == 2023

    # Author filter is a case-insensitive substring match on paper authors.
    for mode in modes:
        body = _search(
            context,
            q="attention",
            mode=mode,
            top_k=50,
            author="ALICE",
        )
        hit_ids = {hit["id"] for hit in body["hits"]}
        assert hit_ids
        assert context.papers["p2"] not in hit_ids
        assert context.notes["p2"] not in hit_ids
        assert context.figures["dataset"] not in hit_ids
        assert context.papers["p1"] in hit_ids
        assert context.papers["p3"] in hit_ids

    # Section kind restricts chunks, papers with such a section, notes on such
    # a section and figures of such papers.
    for mode in modes:
        body = _search(
            context,
            q="attention",
            mode=mode,
            top_k=50,
            section_kind="methods",
        )
        hit_ids = {hit["id"] for hit in body["hits"]}
        assert hit_ids
        assert context.papers["p3"] not in hit_ids
        assert context.figures["unrelated"] not in hit_ids
        assert context.papers["p1"] in hit_ids
        assert context.papers["p2"] in hit_ids
        p1_hit = next(
            hit
            for hit in body["hits"]
            if hit["type"] == "paper" and hit["id"] == context.papers["p1"]
        )
        assert p1_hit["payload"]["section"]["kind"] == "methods"


def test_types_filter_and_top_k(search_context: SearchApiContext) -> None:
    context = search_context
    for types in ("paper", "note", "figure"):
        body = _search(
            context,
            q="attention",
            mode="keyword",
            types=types,
            top_k=50,
        )
        assert body["hits"]
        assert {hit["type"] for hit in body["hits"]} == {types}

    limited = _search(context, q="attention", mode="hybrid", top_k=1)
    assert len(limited["hits"]) == 1
    assert limited["total"] > 1


def test_search_pagination_slices_deterministic_ranking(
    search_context: SearchApiContext,
) -> None:
    context = search_context
    full = _search(context, q="attention", mode="hybrid", top_k=50)
    assert len(full["hits"]) >= 3
    assert full["offset"] == 0

    page = _search(context, q="attention", mode="hybrid", top_k=48, offset=2)
    assert page["offset"] == 2
    assert page["total"] == full["total"]
    assert page["hits"] == full["hits"][2:]

    empty = _search(context, q="attention", mode="hybrid", top_k=10, offset=100)
    assert empty["offset"] == 100
    assert empty["total"] == full["total"]
    assert empty["hits"] == []

    response = context.client.get(
        "/api/v1/search",
        params={"q": "attention", "mode": "hybrid", "top_k": 10, "offset": 491},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_special_lucene_syntax_is_treated_as_search_text(
    search_context: SearchApiContext,
) -> None:
    context = search_context
    for query in ("attention OR title:foo*", "attention: *", 'attention "quoted" -word', "*"):
        response = context.client.get(
            "/api/v1/search",
            params={"q": query, "mode": "keyword", "top_k": 10},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert isinstance(body["hits"], list)
    matched = _search(context, q="attention OR title:foo*", mode="keyword", top_k=10)
    assert context.papers["p1"] in {hit["id"] for hit in matched["hits"] if hit["type"] == "paper"}


def test_query_embedding_failure_returns_502_over_neo4j(
    search_context: SearchApiContext,
) -> None:
    context = search_context
    context.provider.fail_with(EmbeddingTransientError("provider down"))

    response = context.client.get(
        "/api/v1/search",
        params={"q": "attention", "mode": "hybrid"},
    )

    assert response.status_code == 502
    body = response.json()
    assert body["error"]["code"] == "embedding_error"
    assert body["error"]["details"]["space"] == "text"
    assert "provider down" in body["error"]["message"]

    keyword = context.client.get(
        "/api/v1/search",
        params={"q": "attention", "mode": "keyword", "top_k": 10},
    )
    assert keyword.status_code == 200
    assert keyword.json()["hits"]
