from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

import pytest

from app.graph.categories import CategoriesRepository, CategoryCreateInput
from app.graph.driver import GraphClient, GraphTransaction, Neo4jClient
from app.graph.notes import NoteCreateInput, NoteParent, NotesRepository
from app.graph.papers import PaperRecord, PapersRepository, PaperUpsertInput
from app.graph.ratings import RatingsRepository
from app.graph.schema import LOCAL_USER_ID, apply_schema
from app.graph.structure import (
    AuthorInput,
    ChunkInput,
    CitationInput,
    FigureInput,
    PaperStructure,
    PaperStructureRepository,
    SectionInput,
    StructureTargetNotFoundError,
    StructureValidationError,
)
from app.ingest.parsing.models import (
    ParsedAuthor,
    ParsedDocument,
    ParsedFigure,
    ParsedMetadata,
    ParsedSection,
)
from app.ingest.structure import (
    ChunkingConfig,
    normalize_section_text,
    reconstruct_section_text,
    write_parsed_document_structure,
)

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Repos:
    papers: PapersRepository
    notes: NotesRepository
    categories: CategoriesRepository
    ratings: RatingsRepository
    structure: PaperStructureRepository


@pytest.fixture
def repos(neo4j_client: Neo4jClient) -> Repos:
    apply_schema(neo4j_client)
    return Repos(
        papers=PapersRepository(neo4j_client),
        notes=NotesRepository(neo4j_client),
        categories=CategoriesRepository(neo4j_client),
        ratings=RatingsRepository(neo4j_client),
        structure=PaperStructureRepository(neo4j_client),
    )


def _make_paper(papers: PapersRepository, title: str, **kwargs: Any) -> PaperRecord:
    return papers.upsert(PaperUpsertInput(title=title, **kwargs)).paper


def _make_note(
    notes: NotesRepository,
    parent: NoteParent,
    *,
    title: str = "Note",
    citations: tuple[str, ...] = (),
) -> str:
    return notes.create(
        NoteCreateInput(
            kind="note",
            title=title,
            body="Body",
            parent=parent,
            citations=citations,
        ),
        user_id=LOCAL_USER_ID,
    ).id


def _author_edges(client: Neo4jClient, paper_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in client.query(
            "MATCH (a:Author)-[r:AUTHORED]->(p:Paper {id: $paper_id}) "
            "RETURN a.id AS id, a.name AS name, a.orcid AS orcid, "
            "a.openalex_id AS openalex_id, r.position AS position "
            "ORDER BY r.position",
            {"paper_id": paper_id},
        )
    ]


def _section_rows(client: Neo4jClient, paper_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in client.query(
            "MATCH (p:Paper {id: $paper_id})-[r:HAS_SECTION]->(s:Section) "
            "RETURN s.id AS id, s.title AS title, s.kind AS kind, s.order AS order, "
            "r.order AS edge_order ORDER BY r.order, s.id",
            {"paper_id": paper_id},
        )
    ]


def _chunk_rows(client: Neo4jClient, section_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in client.query(
            "MATCH (s:Section {id: $section_id})-[r:HAS_CHUNK]->(c:Chunk) "
            "RETURN c.id AS id, c.text AS text, c.order AS order, "
            "c.token_count AS token_count, c.char_start AS char_start, "
            "c.char_end AS char_end, r.order AS edge_order "
            "ORDER BY r.order, c.id",
            {"section_id": section_id},
        )
    ]


def _figure_rows(client: Neo4jClient, paper_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in client.query(
            "MATCH (p:Paper {id: $paper_id})-[r:HAS_FIGURE]->(f:Figure) "
            "RETURN f.id AS id, f.label AS label, f.caption AS caption, "
            "f.ocr_text AS ocr_text, f.page AS page, f.bbox AS bbox, "
            "f.image_blob AS image_blob, f.order AS order, r.order AS edge_order "
            "ORDER BY r.order, f.id",
            {"paper_id": paper_id},
        )
    ]


def _citation_rows(client: Neo4jClient, paper_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in client.query(
            "MATCH (p:Paper {id: $paper_id})-[r:CITES]->(t:Paper) "
            "RETURN t.id AS target_id, r.source AS source, r.context AS context "
            "ORDER BY t.id",
            {"paper_id": paper_id},
        )
    ]


def _note_rows(client: Neo4jClient, note_id: str) -> dict[str, Any]:
    rows = client.query(
        "MATCH (n:Note {id: $id}) OPTIONAL MATCH (n)-[:PART_OF]->(p) "
        "RETURN p.id AS parent_id, labels(p) AS parent_labels, "
        "n.detached_from_type AS detached_from_type, "
        "n.detached_from_id AS detached_from_id, "
        "n.detached_from_label AS detached_from_label, "
        "n.detached_from_snapshot AS detached_from_snapshot",
        {"id": note_id},
    )
    return dict(rows[0])


def _node_exists(client: Neo4jClient, label: str, node_id: str) -> bool:
    rows = client.query(
        f"MATCH (n:{label} {{id: $id}}) RETURN count(n) > 0 AS exists",
        {"id": node_id},
    )
    return bool(rows[0]["exists"])


def _canonical(value: Any) -> Any:
    if isinstance(value, Mapping):
        return tuple(sorted((str(key), _canonical(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_canonical(item) for item in value)
    return value


def _graph_snapshot(client: Neo4jClient) -> tuple[Any, ...]:
    nodes = client.query("MATCH (n) RETURN labels(n) AS labels, properties(n) AS props")
    relationships = client.query(
        "MATCH (a)-[r]->(b) RETURN type(r) AS type, properties(r) AS props, "
        "labels(a) AS a_labels, a.id AS a_id, labels(b) AS b_labels, b.id AS b_id"
    )
    node_rows = sorted(
        (
            tuple(sorted(str(label) for label in row["labels"])),
            _canonical(row["props"].get("id")),
            _canonical(row["props"]),
        )
        for row in nodes
    )
    relation_rows = sorted(
        (
            str(row["type"]),
            tuple(sorted(str(label) for label in row["a_labels"])),
            str(row["a_id"]),
            tuple(sorted(str(label) for label in row["b_labels"])),
            str(row["b_id"]),
            _canonical(row["props"]),
        )
        for row in relationships
    )
    return (tuple(node_rows), tuple(relation_rows))


def test_first_write_matches_structure(neo4j_client: Neo4jClient, repos: Repos) -> None:
    paper = _make_paper(repos.papers, "Paper A")
    cited = _make_paper(repos.papers, "Cited paper")
    structure = PaperStructure(
        authors=(
            AuthorInput(name="Ada Lovelace", orcid="0000-0002-1825-0097"),
            AuthorInput(name="Grace Hopper", openalex_id="W123"),
            AuthorInput(name="Bob"),
        ),
        sections=(
            SectionInput(
                kind="introduction",
                title="Introduction",
                order=0,
                chunks=(
                    ChunkInput(text="Intro one", order=0, token_count=4, char_start=0, char_end=9),
                    ChunkInput(text="Intro two", order=1, token_count=5, char_start=0, char_end=9),
                ),
            ),
            SectionInput(
                kind="methods",
                title="Methods",
                order=1,
                chunks=(
                    ChunkInput(
                        text="Method text", order=0, token_count=2, char_start=0, char_end=11
                    ),
                ),
            ),
        ),
        figures=(
            FigureInput(
                order=0,
                label="Fig. 1",
                caption="Overview",
                ocr_text="OCR overview",
                page=2,
                bbox=(1, 2, 3, 4),
                image_blob="blob-a",
            ),
            FigureInput(
                order=1,
                caption="Scanned chart",
                ocr_text="Scanned OCR",
                image_blob="blob-b",
            ),
        ),
        citations=(CitationInput(paper_id=cited.id, context="See cited"),),
    )

    repos.structure.replace_paper_structure(paper.id, structure)

    authors = _author_edges(neo4j_client, paper.id)
    assert [(row["name"], row["position"]) for row in authors] == [
        ("Ada Lovelace", 0),
        ("Grace Hopper", 1),
        ("Bob", 2),
    ]
    assert authors[0]["orcid"] == "0000-0002-1825-0097"
    assert authors[1]["openalex_id"] == "W123"

    sections = _section_rows(neo4j_client, paper.id)
    assert [(row["kind"], row["title"], row["order"], row["edge_order"]) for row in sections] == [
        ("introduction", "Introduction", 0, 0),
        ("methods", "Methods", 1, 1),
    ]
    intro_chunks = _chunk_rows(neo4j_client, sections[0]["id"])
    assert [
        (row["text"], row["order"], row["token_count"], row["edge_order"]) for row in intro_chunks
    ] == [
        ("Intro one", 0, 4, 0),
        ("Intro two", 1, 5, 1),
    ]
    assert [(row["char_start"], row["char_end"]) for row in intro_chunks] == [(0, 9), (0, 9)]
    methods_chunks = _chunk_rows(neo4j_client, sections[1]["id"])
    assert [(row["text"], row["order"], row["token_count"]) for row in methods_chunks] == [
        ("Method text", 0, 2)
    ]
    assert (methods_chunks[0]["char_start"], methods_chunks[0]["char_end"]) == (0, 11)

    figures = _figure_rows(neo4j_client, paper.id)
    assert len(figures) == 2
    assert figures[0]["label"] == "Fig. 1"
    assert figures[0]["caption"] == "Overview"
    assert figures[0]["ocr_text"] == "OCR overview"
    assert figures[0]["page"] == 2
    assert figures[0]["bbox"] == [1.0, 2.0, 3.0, 4.0]
    assert figures[0]["image_blob"] == "blob-a"
    assert figures[0]["order"] == figures[0]["edge_order"] == 0
    assert figures[1]["label"] is None
    assert figures[1]["caption"] == "Scanned chart"
    assert figures[1]["image_blob"] == "blob-b"
    assert figures[1]["order"] == figures[1]["edge_order"] == 1

    assert _citation_rows(neo4j_client, paper.id) == [
        {"target_id": cited.id, "source": "parsed", "context": "See cited"}
    ]


class _FixedCitationResolver:
    def __init__(self, citation: CitationInput) -> None:
        self._citation = citation

    def resolve_citations(
        self,
        paper_id: str,
        document: ParsedDocument,
    ) -> tuple[CitationInput, ...]:
        return (self._citation,)


def test_mapped_document_writes_spans_and_reingest_preserves_user_data(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    paper = _make_paper(repos.papers, "Auto title", year=2020, abstract="Auto abstract")
    cited = _make_paper(repos.papers, "Cited")
    manual_target = _make_paper(repos.papers, "Manual target")
    document = ParsedDocument(
        metadata=ParsedMetadata(
            title="Parsed title",
            abstract="Parsed abstract",
            authors=(ParsedAuthor(name="Ada Lovelace", orcid="0000-0002-1825-0097"),),
        ),
        sections=(
            ParsedSection(
                kind="introduction",
                title="  Introduction  ",
                order=0,
                text="Alpha beta gamma. Delta epsilon zeta. Eta theta iota. Kappa lambda mu.",
            ),
            ParsedSection(
                kind="methods",
                title="  Methods  ",
                order=1,
                text="One two three. Four five six. Seven eight nine.",
            ),
        ),
        figures=(
            ParsedFigure(
                order=0,
                label="Fig. 1",
                caption="Mapped caption",
                page=2,
                bbox=(1.0, 2.0, 3.0, 4.0),
                ocr_text="Mapped OCR",
                image_blob="mapped-blob",
            ),
        ),
    )
    resolver = _FixedCitationResolver(
        CitationInput(paper_id=cited.id, context="See cited"),
    )
    config = ChunkingConfig(target_tokens=6, overlap_tokens=1)

    structure = write_parsed_document_structure(
        repos.structure,
        paper.id,
        document,
        chunking=config,
        citation_resolver=resolver,
    )

    assert [(author.name, author.orcid) for author in structure.authors] == [
        ("Ada Lovelace", "0000-0002-1825-0097")
    ]
    sections = _section_rows(neo4j_client, paper.id)
    assert [(row["kind"], row["title"], row["order"]) for row in sections] == [
        ("introduction", "Introduction", 0),
        ("methods", "Methods", 1),
    ]
    section_ids = {row["title"]: row["id"] for row in sections}
    for title, parsed_section in zip(("Introduction", "Methods"), document.sections, strict=True):
        rows = _chunk_rows(neo4j_client, section_ids[title])
        assert len(rows) > 1
        chunks = tuple(
            ChunkInput(
                text=row["text"],
                order=row["order"],
                token_count=row["token_count"],
                char_start=row["char_start"],
                char_end=row["char_end"],
            )
            for row in rows
        )
        normalized = normalize_section_text(parsed_section.text)
        assert reconstruct_section_text(chunks) == normalized
        for row in rows:
            assert 0 <= row["char_start"] < row["char_end"] <= len(normalized)
            assert row["text"] == normalized[row["char_start"] : row["char_end"]]
            assert row["token_count"] == len(row["text"].split())
            assert row["edge_order"] == row["order"]

    figures = _figure_rows(neo4j_client, paper.id)
    assert len(figures) == 1
    assert figures[0]["label"] == "Fig. 1"
    assert figures[0]["caption"] == "Mapped caption"
    assert figures[0]["ocr_text"] == "Mapped OCR"
    assert figures[0]["page"] == 2
    assert figures[0]["bbox"] == [1.0, 2.0, 3.0, 4.0]
    assert figures[0]["image_blob"] == "mapped-blob"
    assert _citation_rows(neo4j_client, paper.id) == [
        {"target_id": cited.id, "source": "parsed", "context": "See cited"}
    ]

    old_section_id = section_ids["Methods"]
    old_figure_id = figures[0]["id"]
    category = repos.categories.create(CategoryCreateInput(name="Mapped topic"))
    repos.categories.add_membership("paper", paper.id, category.id)
    repos.ratings.set_rating("paper", paper.id, 4, user_id=LOCAL_USER_ID)
    manual_paper = repos.papers.update_manual_metadata(paper.id, {"title": "Manual title"})
    assert manual_paper is not None
    section_note = _make_note(
        repos.notes,
        NoteParent(type="section", id=old_section_id),
        title="Section note",
    )
    figure_note = _make_note(
        repos.notes,
        NoteParent(type="figure", id=old_figure_id),
        title="Figure note",
    )
    repos.categories.add_membership("note", section_note, category.id)
    repos.ratings.set_rating("note", section_note, 5, user_id=LOCAL_USER_ID)
    assert repos.structure.add_manual_citation(paper.id, manual_target.id, context="manual context")

    write_parsed_document_structure(
        repos.structure,
        paper.id,
        document,
        chunking=config,
        citation_resolver=resolver,
    )

    reingested_sections = {row["title"]: row for row in _section_rows(neo4j_client, paper.id)}
    assert reingested_sections["Methods"]["id"] == old_section_id
    reingested_figures = _figure_rows(neo4j_client, paper.id)
    assert [row["id"] for row in reingested_figures] == [old_figure_id]
    for note_id, expected_parent, expected_labels in (
        (section_note, old_section_id, ["Section"]),
        (figure_note, old_figure_id, ["Figure"]),
    ):
        state = _note_rows(neo4j_client, note_id)
        assert state["parent_id"] == expected_parent
        assert state["parent_labels"] == expected_labels
        assert state["detached_from_type"] is None
        assert state["detached_from_id"] is None
        assert state["detached_from_label"] is None
        assert state["detached_from_snapshot"] is None

    current_paper = repos.papers.get(paper.id)
    assert current_paper is not None
    assert current_paper.title == "Manual title"
    assert current_paper.manual_fields == ("title",)
    assert repos.categories.category_ids_for_target("paper", paper.id) == (category.id,)
    assert repos.categories.category_ids_for_target("note", section_note) == (category.id,)
    paper_rating = repos.ratings.get_rating("paper", paper.id, user_id=LOCAL_USER_ID)
    note_rating = repos.ratings.get_rating("note", section_note, user_id=LOCAL_USER_ID)
    assert paper_rating is not None and paper_rating.relevance == 4
    assert note_rating is not None and note_rating.relevance == 5
    edges = {row["target_id"]: row for row in _citation_rows(neo4j_client, paper.id)}
    assert edges[cited.id] == {
        "target_id": cited.id,
        "source": "parsed",
        "context": "See cited",
    }
    assert edges[manual_target.id] == {
        "target_id": manual_target.id,
        "source": "manual",
        "context": "manual context",
    }


def test_reingest_preserves_user_data_and_applies_matching_and_detachment(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    paper = _make_paper(repos.papers, "Auto title", year=2020, abstract="Auto abstract")
    cited = _make_paper(repos.papers, "Cited")
    stale_cited = _make_paper(repos.papers, "Stale cited")
    manual_target = _make_paper(repos.papers, "Manual target")
    incoming = _make_paper(repos.papers, "Incoming")
    cited_by_note = _make_paper(repos.papers, "Cited by note")

    old_structure = PaperStructure(
        authors=(AuthorInput(name="Ada Lovelace"),),
        sections=(
            SectionInput(
                kind="abstract",
                title="Abstract",
                order=0,
                chunks=(
                    ChunkInput(
                        text="Abstract text", order=0, token_count=2, char_start=0, char_end=13
                    ),
                ),
            ),
            SectionInput(
                kind="methods",
                title="Methods",
                order=1,
                chunks=(
                    ChunkInput(
                        text="Old method", order=0, token_count=2, char_start=0, char_end=10
                    ),
                ),
            ),
            SectionInput(
                kind="discussion",
                title="Removed section",
                order=2,
                chunks=(
                    ChunkInput(text="Gone text", order=0, token_count=2, char_start=0, char_end=9),
                ),
            ),
        ),
        figures=(
            FigureInput(
                order=0,
                label="Fig. 1",
                caption="Old caption",
                image_blob="keep-blob",
            ),
            FigureInput(
                order=1,
                label="Fig. 2",
                caption="Removed caption",
                ocr_text="Removed OCR",
                image_blob="remove-blob",
            ),
        ),
        citations=(
            CitationInput(paper_id=cited.id, context="old context"),
            CitationInput(paper_id=stale_cited.id),
        ),
    )
    repos.structure.replace_paper_structure(paper.id, old_structure)

    old_sections = {row["title"]: row["id"] for row in _section_rows(neo4j_client, paper.id)}
    old_figures = {row["image_blob"]: row["id"] for row in _figure_rows(neo4j_client, paper.id)}
    old_methods_chunk_id = _chunk_rows(neo4j_client, old_sections["Methods"])[0]["id"]

    # User data: manual metadata, category, rating, notes at every level.
    manual_paper = repos.papers.update_manual_metadata(
        paper.id, {"title": "Manual title", "venue": "Manual venue"}
    )
    assert manual_paper is not None
    category = repos.categories.create(CategoryCreateInput(name="Topic"))
    repos.categories.add_membership("paper", paper.id, category.id)
    repos.ratings.set_rating("paper", paper.id, 4, user_id=LOCAL_USER_ID)

    paper_note = _make_note(
        repos.notes,
        NoteParent(type="paper", id=paper.id),
        title="Paper note",
        citations=(cited_by_note.id,),
    )
    section_note = _make_note(
        repos.notes,
        NoteParent(type="section", id=old_sections["Methods"]),
        title="Section note",
    )
    removed_section_note = _make_note(
        repos.notes,
        NoteParent(type="section", id=old_sections["Removed section"]),
        title="Removed section note",
    )
    removed_section_subnote = _make_note(
        repos.notes,
        NoteParent(type="note", id=removed_section_note),
        title="Removed section subnote",
    )
    figure_note = _make_note(
        repos.notes,
        NoteParent(type="figure", id=old_figures["keep-blob"]),
        title="Figure note",
    )
    removed_figure_note = _make_note(
        repos.notes,
        NoteParent(type="figure", id=old_figures["remove-blob"]),
        title="Removed figure note",
    )
    removed_figure_subnote = _make_note(
        repos.notes,
        NoteParent(type="note", id=removed_figure_note),
        title="Removed figure subnote",
    )
    repos.categories.add_membership("note", paper_note, category.id)
    repos.ratings.set_rating("note", paper_note, 5, user_id=LOCAL_USER_ID)
    assert repos.structure.add_manual_citation(paper.id, manual_target.id, context="manual context")
    repos.structure.replace_paper_structure(
        incoming.id,
        PaperStructure(citations=(CitationInput(paper_id=paper.id),)),
    )

    new_structure = PaperStructure(
        authors=(AuthorInput(name="Ada Lovelace"),),
        sections=(
            SectionInput(
                kind="abstract",
                title="Abstract",
                order=0,
                chunks=(
                    ChunkInput(
                        text="New abstract text", order=0, token_count=4, char_start=0, char_end=17
                    ),
                ),
            ),
            SectionInput(
                kind="methods",
                title="METHODS",
                order=1,
                chunks=(
                    ChunkInput(
                        text="New method one", order=0, token_count=2, char_start=0, char_end=14
                    ),
                    ChunkInput(
                        text="New method two", order=1, token_count=2, char_start=0, char_end=14
                    ),
                ),
            ),
            SectionInput(
                kind="results",
                title="Results",
                order=2,
                chunks=(
                    ChunkInput(
                        text="Results text", order=0, token_count=2, char_start=0, char_end=12
                    ),
                ),
            ),
        ),
        figures=(
            FigureInput(
                order=0,
                label="Fig. 1 revised",
                caption="New caption",
                page=3,
                image_blob="keep-blob",
            ),
            FigureInput(
                order=1,
                label="Fig. 3",
                caption="Brand new figure",
                image_blob="new-blob",
            ),
        ),
        citations=(CitationInput(paper_id=cited.id, context="new context"),),
    )
    repos.structure.replace_paper_structure(paper.id, new_structure)

    # Manual metadata is untouched, including auto shadows.
    current_paper = repos.papers.get(paper.id)
    assert current_paper is not None
    assert current_paper.title == "Manual title"
    assert current_paper.venue == "Manual venue"
    assert current_paper.year == 2020
    assert current_paper.abstract == "Auto abstract"
    assert current_paper.manual_fields == ("title", "venue")
    assert current_paper.auto_title == "Auto title"
    assert current_paper.auto_venue is None

    # Categories and ratings on paper and note survive.
    assert repos.categories.category_ids_for_target("paper", paper.id) == (category.id,)
    assert repos.categories.category_ids_for_target("note", paper_note) == (category.id,)
    paper_rating = repos.ratings.get_rating("paper", paper.id, user_id=LOCAL_USER_ID)
    note_rating = repos.ratings.get_rating("note", paper_note, user_id=LOCAL_USER_ID)
    assert paper_rating is not None and paper_rating.relevance == 4
    assert note_rating is not None and note_rating.relevance == 5

    # Matched nodes keep UUIDs; chunks are replaced; changed props are applied.
    new_sections = {row["title"]: row for row in _section_rows(neo4j_client, paper.id)}
    assert set(new_sections) == {"Abstract", "METHODS", "Results"}
    assert new_sections["Abstract"]["id"] == old_sections["Abstract"]
    assert new_sections["METHODS"]["id"] == old_sections["Methods"]
    assert new_sections["Results"]["id"] not in {
        old_sections["Abstract"],
        old_sections["Methods"],
        old_sections["Removed section"],
    }
    assert not _node_exists(neo4j_client, "Section", old_sections["Removed section"])
    assert not _node_exists(neo4j_client, "Chunk", old_methods_chunk_id)
    methods_chunks = _chunk_rows(neo4j_client, old_sections["Methods"])
    assert [row["text"] for row in methods_chunks] == [
        "New method one",
        "New method two",
    ]

    new_figures = {row["image_blob"]: row for row in _figure_rows(neo4j_client, paper.id)}
    assert set(new_figures) == {"keep-blob", "new-blob"}
    assert new_figures["keep-blob"]["id"] == old_figures["keep-blob"]
    assert new_figures["keep-blob"]["label"] == "Fig. 1 revised"
    assert new_figures["keep-blob"]["caption"] == "New caption"
    assert new_figures["keep-blob"]["page"] == 3
    assert new_figures["keep-blob"]["ocr_text"] is None
    assert not _node_exists(neo4j_client, "Figure", old_figures["remove-blob"])

    # Notes on paper and matched anchors stay attached, with no detachment data.
    for note_id, expected_parent, expected_labels in (
        (paper_note, paper.id, ["Paper"]),
        (section_note, old_sections["Methods"], ["Section"]),
        (figure_note, old_figures["keep-blob"], ["Figure"]),
    ):
        state = _note_rows(neo4j_client, note_id)
        assert state["parent_id"] == expected_parent
        assert state["parent_labels"] == expected_labels
        assert state["detached_from_type"] is None
        assert state["detached_from_id"] is None
        assert state["detached_from_label"] is None
        assert state["detached_from_snapshot"] is None

    # Notes on removed anchors detach to the paper with snapshot context; subnotes follow.
    removed_section_state = _note_rows(neo4j_client, removed_section_note)
    assert removed_section_state["parent_id"] == paper.id
    assert removed_section_state["parent_labels"] == ["Paper"]
    assert removed_section_state["detached_from_type"] == "section"
    assert removed_section_state["detached_from_id"] == old_sections["Removed section"]
    assert removed_section_state["detached_from_label"] == "Removed section"
    assert removed_section_state["detached_from_snapshot"] == "discussion: Removed section"
    subnote_state = _note_rows(neo4j_client, removed_section_subnote)
    assert subnote_state["parent_id"] == removed_section_note
    assert subnote_state["parent_labels"] == ["Note"]
    assert subnote_state["detached_from_type"] is None

    removed_figure_state = _note_rows(neo4j_client, removed_figure_note)
    assert removed_figure_state["parent_id"] == paper.id
    assert removed_figure_state["parent_labels"] == ["Paper"]
    assert removed_figure_state["detached_from_type"] == "figure"
    assert removed_figure_state["detached_from_id"] == old_figures["remove-blob"]
    assert removed_figure_state["detached_from_label"] == "Fig. 2"
    assert removed_figure_state["detached_from_snapshot"] == "Removed caption"
    figure_subnote_state = _note_rows(neo4j_client, removed_figure_subnote)
    assert figure_subnote_state["parent_id"] == removed_figure_note
    assert figure_subnote_state["parent_labels"] == ["Note"]
    assert figure_subnote_state["detached_from_type"] is None

    # Notes' own citations/categories/ratings stay intact.
    note_record = repos.notes.get(paper_note)
    assert note_record is not None
    assert note_record.citations == (cited_by_note.id,)

    # Citation rules: parsed updated, stale parsed removed, manual and incoming untouched.
    outgoing = _citation_rows(neo4j_client, paper.id)
    assert outgoing == sorted(
        [
            {"target_id": cited.id, "source": "parsed", "context": "new context"},
            {
                "target_id": manual_target.id,
                "source": "manual",
                "context": "manual context",
            },
        ],
        key=lambda row: row["target_id"],
    )
    assert _citation_rows(neo4j_client, incoming.id) == [
        {"target_id": paper.id, "source": "parsed", "context": None}
    ]
    note_citation_rows = neo4j_client.query(
        "MATCH (n:Note {id: $id})-[r:CITES]->(p:Paper) "
        "RETURN p.id AS target_id, r.source AS source",
        {"id": paper_note},
    )
    assert [dict(row) for row in note_citation_rows] == [
        {"target_id": cited_by_note.id, "source": "manual"}
    ]

    # Re-ingest never clears detachment context on already detached notes.
    repos.structure.replace_paper_structure(paper.id, new_structure)
    assert _note_rows(neo4j_client, removed_section_note) == removed_section_state
    assert _note_rows(neo4j_client, removed_figure_note) == removed_figure_state


def test_idempotent_rerun_has_no_duplicates_or_note_detachment(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    paper = _make_paper(repos.papers, "Paper")
    cited = _make_paper(repos.papers, "Cited")
    structure = PaperStructure(
        authors=(AuthorInput(name="Ada Lovelace"), AuthorInput(name="Grace Hopper")),
        sections=(
            SectionInput(
                kind="introduction",
                title="Introduction",
                order=0,
                chunks=(
                    ChunkInput(text="Intro", order=0, token_count=2, char_start=0, char_end=5),
                ),
            ),
            SectionInput(
                kind="methods",
                title="Methods",
                order=1,
                chunks=(
                    ChunkInput(text="Methods", order=0, token_count=2, char_start=0, char_end=7),
                ),
            ),
        ),
        figures=(
            FigureInput(order=0, label="Fig. 1", caption="Caption", image_blob="blob-1"),
            FigureInput(order=1, label="Fig. 2", caption="Caption 2"),
        ),
        citations=(CitationInput(paper_id=cited.id),),
    )

    repos.structure.replace_paper_structure(paper.id, structure)
    first_sections = _section_rows(neo4j_client, paper.id)
    first_figures = _figure_rows(neo4j_client, paper.id)
    first_authors = _author_edges(neo4j_client, paper.id)
    section_note = _make_note(
        repos.notes,
        NoteParent(type="section", id=first_sections[0]["id"]),
        title="Section note",
    )
    figure_note = _make_note(
        repos.notes,
        NoteParent(type="figure", id=first_figures[0]["id"]),
        title="Figure note",
    )
    counts_before = neo4j_client.query("MATCH (n) RETURN count(n) AS count")[0]["count"]

    repos.structure.replace_paper_structure(paper.id, structure)
    repos.structure.replace_paper_structure(paper.id, structure)

    assert [row["id"] for row in _section_rows(neo4j_client, paper.id)] == [
        row["id"] for row in first_sections
    ]
    assert [row["id"] for row in _figure_rows(neo4j_client, paper.id)] == [
        row["id"] for row in first_figures
    ]
    assert [row["id"] for row in _author_edges(neo4j_client, paper.id)] == [
        row["id"] for row in first_authors
    ]
    assert neo4j_client.query("MATCH (n) RETURN count(n) AS count")[0]["count"] == counts_before
    assert len(_chunk_rows(neo4j_client, first_sections[0]["id"])) == 1
    assert len(_chunk_rows(neo4j_client, first_sections[1]["id"])) == 1
    assert len(_citation_rows(neo4j_client, paper.id)) == 1

    for note_id, expected_parent in (
        (section_note, first_sections[0]["id"]),
        (figure_note, first_figures[0]["id"]),
    ):
        state = _note_rows(neo4j_client, note_id)
        assert state["parent_id"] == expected_parent
        assert state["detached_from_type"] is None
        assert state["detached_from_id"] is None
        assert state["detached_from_label"] is None
        assert state["detached_from_snapshot"] is None


def test_identity_matching_edge_cases(neo4j_client: Neo4jClient, repos: Repos) -> None:
    paper = _make_paper(repos.papers, "Paper")
    initial = PaperStructure(
        sections=(
            SectionInput(kind="other", title="Appendix", order=0),
            SectionInput(kind="other", title="Appendix", order=1),
        ),
        figures=(
            FigureInput(order=0, label="Chart", image_blob="hash-1"),
            FigureInput(order=1, label="Chart"),
            FigureInput(order=2, caption="Unlabeled"),
        ),
    )
    repos.structure.replace_paper_structure(paper.id, initial)
    old_sections = _section_rows(neo4j_client, paper.id)
    old_figures = _figure_rows(neo4j_client, paper.id)

    replacement = PaperStructure(
        sections=(
            SectionInput(kind="other", title=" appendix ", order=2),
            SectionInput(kind="other", title="Appendix", order=3),
            SectionInput(kind="other", title="Appendix", order=4),
        ),
        figures=(
            FigureInput(order=3, label="Renamed", image_blob="hash-1"),
            FigureInput(order=4, label="  CHART "),
            FigureInput(order=5, label="Chart"),
            FigureInput(order=6, label=None),
        ),
    )
    repos.structure.replace_paper_structure(paper.id, replacement)

    new_sections = _section_rows(neo4j_client, paper.id)
    assert [row["id"] for row in new_sections] == [
        old_sections[0]["id"],
        old_sections[1]["id"],
        new_sections[2]["id"],
    ]
    assert new_sections[0]["title"] == "appendix"
    assert new_sections[2]["id"] not in {row["id"] for row in old_sections}

    new_figures = _figure_rows(neo4j_client, paper.id)
    assert [row["id"] for row in new_figures] == [
        old_figures[0]["id"],
        old_figures[1]["id"],
        new_figures[2]["id"],
        new_figures[3]["id"],
    ]
    assert new_figures[0]["label"] == "Renamed"
    assert not _node_exists(neo4j_client, "Figure", old_figures[2]["id"])


def test_shared_authors_are_not_deleted_and_orphans_are_cleaned(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    paper_a = _make_paper(repos.papers, "Paper A")
    paper_b = _make_paper(repos.papers, "Paper B")
    category = repos.categories.create(CategoryCreateInput(name="Author data"))

    initial_a = PaperStructure(
        authors=(
            AuthorInput(name="Shared Author", orcid="0000-0001"),
            AuthorInput(name="Orphan Author"),
            AuthorInput(name="Carries User Data"),
        )
    )
    repos.structure.replace_paper_structure(paper_a.id, initial_a)
    repos.structure.replace_paper_structure(
        paper_b.id, PaperStructure(authors=(AuthorInput(name="Shared Author", orcid="0000-0001"),))
    )
    initial_authors = {row["name"]: row["id"] for row in _author_edges(neo4j_client, paper_a.id)}
    shared_id = initial_authors["Shared Author"]
    orphan_id = initial_authors["Orphan Author"]
    user_data_id = initial_authors["Carries User Data"]
    neo4j_client.execute_write(
        "MATCH (a:Author {id: $author_id}), (c:Category {id: $category_id}) "
        "CREATE (a)-[:IN_CATEGORY]->(c)",
        {"author_id": user_data_id, "category_id": category.id},
    )

    repos.structure.replace_paper_structure(
        paper_a.id, PaperStructure(authors=(AuthorInput(name="New Author"),))
    )

    assert _node_exists(neo4j_client, "Author", shared_id)
    assert _node_exists(neo4j_client, "Author", user_data_id)
    assert not _node_exists(neo4j_client, "Author", orphan_id)
    b_authors = _author_edges(neo4j_client, paper_b.id)
    assert [row["id"] for row in b_authors] == [shared_id]
    a_authors = _author_edges(neo4j_client, paper_a.id)
    assert [(row["name"], row["position"]) for row in a_authors] == [("New Author", 0)]
    user_relationship_count = neo4j_client.query(
        "MATCH (:Author {id: $author_id})-[:IN_CATEGORY]->(:Category {id: $category_id}) "
        "RETURN count(*) AS count",
        {"author_id": user_data_id, "category_id": category.id},
    )[0]["count"]
    assert user_relationship_count == 1


def test_unmatched_nodes_without_notes_are_deleted(neo4j_client: Neo4jClient, repos: Repos) -> None:
    paper = _make_paper(repos.papers, "Paper")
    repos.structure.replace_paper_structure(
        paper.id,
        PaperStructure(
            sections=(
                SectionInput(
                    kind="methods",
                    title="Methods",
                    order=0,
                    chunks=(
                        ChunkInput(text="Text", order=0, token_count=1, char_start=0, char_end=4),
                    ),
                ),
            ),
            figures=(FigureInput(order=0, label="Fig. 1", caption="Caption"),),
        ),
    )
    sections = _section_rows(neo4j_client, paper.id)
    figures = _figure_rows(neo4j_client, paper.id)
    chunk_id = _chunk_rows(neo4j_client, sections[0]["id"])[0]["id"]

    repos.structure.replace_paper_structure(paper.id, PaperStructure())

    assert not _node_exists(neo4j_client, "Section", sections[0]["id"])
    assert not _node_exists(neo4j_client, "Chunk", chunk_id)
    assert not _node_exists(neo4j_client, "Figure", figures[0]["id"])
    assert (
        neo4j_client.query(
            "MATCH (p:Paper {id: $id})-[:HAS_SECTION|HAS_FIGURE]->() RETURN count(*) AS count",
            {"id": paper.id},
        )[0]["count"]
        == 0
    )


def test_manual_citation_preservation_promotion_and_stale_cleanup(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    paper = _make_paper(repos.papers, "Citing paper")
    cited_b = _make_paper(repos.papers, "Cited B")
    cited_c = _make_paper(repos.papers, "Cited C")
    cited_d = _make_paper(repos.papers, "Cited D")
    cited_f = _make_paper(repos.papers, "Cited F")
    cited_note = _make_paper(repos.papers, "Cited by note")
    incoming = _make_paper(repos.papers, "Incoming")

    repos.structure.replace_paper_structure(
        paper.id,
        PaperStructure(
            citations=(
                CitationInput(paper_id=cited_b.id, context="parsed b"),
                CitationInput(paper_id=cited_c.id, context="parsed c"),
                CitationInput(paper_id=cited_f.id, context="parsed f"),
            )
        ),
    )
    note = _make_note(
        repos.notes,
        NoteParent(type="paper", id=paper.id),
        citations=(cited_note.id,),
    )
    repos.structure.replace_paper_structure(
        incoming.id,
        PaperStructure(citations=(CitationInput(paper_id=paper.id),)),
    )

    # Manual add promotes an existing parsed edge instead of duplicating it.
    assert repos.structure.add_manual_citation(paper.id, cited_c.id, context="manual c")
    assert not repos.structure.add_manual_citation(paper.id, cited_c.id)
    assert repos.structure.add_manual_citation(paper.id, cited_d.id, context="manual d")

    edges = {row["target_id"]: row for row in _citation_rows(neo4j_client, paper.id)}
    assert edges[cited_c.id] == {
        "target_id": cited_c.id,
        "source": "manual",
        "context": "manual c",
    }
    assert edges[cited_d.id]["source"] == "manual"
    assert len(_citation_rows(neo4j_client, paper.id)) == 4

    # Parsed write never overwrites or duplicates manual edges; parsed context updates.
    repos.structure.replace_paper_structure(
        paper.id,
        PaperStructure(
            citations=(
                CitationInput(paper_id=cited_b.id, context="parsed b updated"),
                CitationInput(paper_id=cited_c.id, context="parser attempt"),
                CitationInput(paper_id=cited_d.id, context="parser attempt"),
            )
        ),
    )
    edges = {row["target_id"]: row for row in _citation_rows(neo4j_client, paper.id)}
    assert set(edges) == {cited_b.id, cited_c.id, cited_d.id}
    assert edges[cited_b.id] == {
        "target_id": cited_b.id,
        "source": "parsed",
        "context": "parsed b updated",
    }
    assert edges[cited_c.id] == {
        "target_id": cited_c.id,
        "source": "manual",
        "context": "manual c",
    }
    assert edges[cited_d.id] == {
        "target_id": cited_d.id,
        "source": "manual",
        "context": "manual d",
    }

    # Stale cleanup removes only outgoing parsed edges omitted from the new structure.
    repos.structure.replace_paper_structure(
        paper.id,
        PaperStructure(citations=(CitationInput(paper_id=cited_b.id),)),
    )
    edges = {row["target_id"]: row for row in _citation_rows(neo4j_client, paper.id)}
    assert set(edges) == {cited_b.id, cited_c.id, cited_d.id}
    assert edges[cited_b.id]["source"] == "parsed"
    assert edges[cited_c.id]["source"] == "manual"
    assert edges[cited_d.id]["source"] == "manual"

    # Note citations and incoming citations are untouched.
    note_edges = neo4j_client.query(
        "MATCH (n:Note {id: $id})-[r:CITES]->(p:Paper) "
        "RETURN p.id AS target_id, r.source AS source",
        {"id": note},
    )
    assert [dict(row) for row in note_edges] == [{"target_id": cited_note.id, "source": "manual"}]
    assert _citation_rows(neo4j_client, incoming.id) == [
        {"target_id": paper.id, "source": "parsed", "context": None}
    ]

    # Removing manual citations semantically: a later parse can re-add them as parsed.
    neo4j_client.execute_write(
        "MATCH (:Paper {id: $paper_id})-[r:CITES]->(:Paper {id: $target_id}) DELETE r",
        {"paper_id": paper.id, "target_id": cited_c.id},
    )
    repos.structure.replace_paper_structure(
        paper.id, PaperStructure(citations=(CitationInput(paper_id=cited_c.id),))
    )
    edges = {row["target_id"]: row for row in _citation_rows(neo4j_client, paper.id)}
    assert set(edges) == {cited_c.id, cited_d.id}
    assert edges[cited_c.id] == {
        "target_id": cited_c.id,
        "source": "parsed",
        "context": None,
    }
    assert edges[cited_d.id]["source"] == "manual"


def test_validation_and_missing_targets_are_rejected_before_writing(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    paper = _make_paper(repos.papers, "Paper")
    repos.structure.replace_paper_structure(
        paper.id,
        PaperStructure(
            sections=(
                SectionInput(
                    kind="methods",
                    title="Methods",
                    order=0,
                    chunks=(
                        ChunkInput(text="Text", order=0, token_count=1, char_start=0, char_end=4),
                    ),
                ),
            )
        ),
    )
    before = _graph_snapshot(neo4j_client)

    with pytest.raises(StructureTargetNotFoundError) as exc_info:
        repos.structure.replace_paper_structure(
            paper.id,
            PaperStructure(citations=(CitationInput(paper_id="missing-paper"),)),
        )
    assert exc_info.value.target == "citation"
    assert exc_info.value.target_id == "missing-paper"
    assert _graph_snapshot(neo4j_client) == before

    with pytest.raises(StructureValidationError):
        repos.structure.replace_paper_structure(
            paper.id,
            PaperStructure(sections=(SectionInput(kind=cast(Any, "bogus"), title="Bad", order=0),)),
        )
    assert _graph_snapshot(neo4j_client) == before

    with pytest.raises(StructureTargetNotFoundError) as exc_info:
        repos.structure.replace_paper_structure("missing-paper", PaperStructure())
    assert exc_info.value.target == "paper"
    assert _graph_snapshot(neo4j_client) == before

    with pytest.raises(StructureTargetNotFoundError):
        repos.structure.add_manual_citation(paper.id, "missing-paper")
    assert _graph_snapshot(neo4j_client) == before


class _FailingTransaction:
    def __init__(
        self,
        inner: GraphTransaction,
        should_fail: Callable[[str], bool],
    ) -> None:
        self._inner = inner
        self._should_fail = should_fail
        self._failed = False

    def run(self, statement: str, parameters: Mapping[str, Any] | None = None) -> list[Any]:
        if not self._failed and self._should_fail(statement):
            self._failed = True
            raise RuntimeError("injected structure write failure")
        return self._inner.run(statement, parameters)


class _FailingClient:
    def __init__(self, client: Neo4jClient, should_fail: Callable[[str], bool]) -> None:
        self._client = client
        self._should_fail = should_fail

    def run_write(self, work: Callable[[GraphTransaction], Any]) -> Any:
        return self._client.run_write(lambda tx: work(_FailingTransaction(tx, self._should_fail)))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


@pytest.mark.parametrize(
    "should_fail",
    [
        lambda statement: "HAS_CHUNK" in statement,
        lambda statement: "CITES" in statement,
    ],
)
def test_failure_mid_write_rolls_back_previous_graph(
    neo4j_client: Neo4jClient,
    repos: Repos,
    should_fail: Callable[[str], bool],
) -> None:
    paper = _make_paper(repos.papers, "Paper")
    cited = _make_paper(repos.papers, "Cited")
    repos.structure.replace_paper_structure(
        paper.id,
        PaperStructure(
            authors=(AuthorInput(name="Old Author"),),
            sections=(
                SectionInput(
                    kind="methods",
                    title="Methods",
                    order=0,
                    chunks=(
                        ChunkInput(
                            text="Old chunk", order=0, token_count=1, char_start=0, char_end=9
                        ),
                    ),
                ),
                SectionInput(kind="discussion", title="Removed", order=1),
            ),
            figures=(
                FigureInput(order=0, label="Fig. 1", caption="Removed cap", image_blob="old"),
            ),
            citations=(CitationInput(paper_id=cited.id, context="old"),),
        ),
    )
    sections = {row["title"]: row["id"] for row in _section_rows(neo4j_client, paper.id)}
    figures = _figure_rows(neo4j_client, paper.id)
    section_note = _make_note(
        repos.notes,
        NoteParent(type="section", id=sections["Removed"]),
        title="Detached section note",
    )
    figure_note = _make_note(
        repos.notes,
        NoteParent(type="figure", id=figures[0]["id"]),
        title="Detached figure note",
    )
    before = _graph_snapshot(neo4j_client)

    failing_repository = PaperStructureRepository(
        cast(GraphClient, _FailingClient(neo4j_client, should_fail))
    )
    with pytest.raises(RuntimeError, match="injected structure write failure"):
        failing_repository.replace_paper_structure(
            paper.id,
            PaperStructure(
                authors=(AuthorInput(name="New Author"),),
                sections=(
                    SectionInput(
                        kind="methods",
                        title="Methods",
                        order=0,
                        chunks=(
                            ChunkInput(
                                text="New chunk", order=0, token_count=1, char_start=0, char_end=9
                            ),
                        ),
                    ),
                ),
                figures=(
                    FigureInput(order=0, label="New Fig", caption="New cap", image_blob="new"),
                ),
                citations=(CitationInput(paper_id=cited.id, context="new"),),
            ),
        )

    assert _graph_snapshot(neo4j_client) == before
    assert _note_rows(neo4j_client, section_note)["parent_id"] == sections["Removed"]
    assert _note_rows(neo4j_client, figure_note)["parent_id"] == figures[0]["id"]
