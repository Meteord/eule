from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

import pytest

from app.graph.categories import CategoriesRepository, CategoryCreateInput
from app.graph.driver import GraphClient, GraphTransaction, Neo4jClient
from app.graph.merge import (
    CitationChange,
    DetachedNote,
    DiscardedRating,
    PaperMergeRepository,
    StubMergeConflictError,
    StubMergeTargetNotFoundError,
    StubMergeUnsupportedNodePropertyError,
    StubMergeUnsupportedRelationshipError,
    StubMergeValidationError,
)
from app.graph.notes import NoteCreateInput, NoteLink, NoteParent, NotesRepository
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
)

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Repos:
    papers: PapersRepository
    notes: NotesRepository
    categories: CategoriesRepository
    ratings: RatingsRepository
    structure: PaperStructureRepository
    merge: PaperMergeRepository


@pytest.fixture
def repos(neo4j_client: Neo4jClient) -> Repos:
    apply_schema(neo4j_client)
    return Repos(
        papers=PapersRepository(neo4j_client),
        notes=NotesRepository(neo4j_client),
        categories=CategoriesRepository(neo4j_client),
        ratings=RatingsRepository(neo4j_client),
        structure=PaperStructureRepository(neo4j_client),
        merge=PaperMergeRepository(neo4j_client),
    )


def _make_paper(papers: PapersRepository, title: str, **kwargs: Any) -> PaperRecord:
    return papers.upsert(PaperUpsertInput(title=title, **kwargs)).paper


def _make_stub(papers: PapersRepository, title: str, **kwargs: Any) -> PaperRecord:
    return _make_paper(papers, title, status="stub", **kwargs)


def _make_note(
    notes: NotesRepository,
    parent: NoteParent,
    *,
    title: str = "Note",
    citations: tuple[str, ...] = (),
    links: tuple[NoteLink, ...] = (),
) -> str:
    return notes.create(
        NoteCreateInput(
            kind="note",
            title=title,
            body="Body",
            parent=parent,
            citations=citations,
            links=links,
        ),
        user_id=LOCAL_USER_ID,
    ).id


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


def _note_rows(client: Neo4jClient, note_id: str) -> dict[str, Any]:
    rows = client.query(
        "MATCH (n:Note {id: $id}) OPTIONAL MATCH (n)-[:PART_OF]->(p) "
        "RETURN p.id AS parent_id, labels(p) AS parent_labels, "
        "properties(n) AS props, "
        "n.detached_from_type AS detached_from_type, "
        "n.detached_from_id AS detached_from_id, "
        "n.detached_from_label AS detached_from_label, "
        "n.detached_from_snapshot AS detached_from_snapshot",
        {"id": note_id},
    )
    return dict(rows[0])


def _note_citation_ids(client: Neo4jClient, note_id: str) -> list[str]:
    rows = client.query(
        "MATCH (n:Note {id: $id})-[r:CITES]->(p:Paper) RETURN p.id AS paper_id ORDER BY paper_id",
        {"id": note_id},
    )
    return [str(row["paper_id"]) for row in rows]


def _target_citations(client: Neo4jClient, paper_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in client.query(
            "MATCH (:Paper {id: $id})-[r:CITES]->(t:Paper) "
            "RETURN t.id AS target_id, r.source AS source, r.context AS context "
            "ORDER BY t.id",
            {"id": paper_id},
        )
    ]


def _incoming_citations(client: Neo4jClient, paper_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in client.query(
            "MATCH (s:Paper)-[r:CITES]->(:Paper {id: $id}) "
            "RETURN s.id AS source_id, r.source AS source, r.context AS context "
            "ORDER BY s.id",
            {"id": paper_id},
        )
    ]


def _rating_rows(client: Neo4jClient, paper_id: str) -> dict[str, dict[str, Any]]:
    rows = client.query(
        "MATCH (u:User)-[r:RATED]->(:Paper {id: $id}) "
        "RETURN u.id AS user_id, r.relevance AS relevance, r.created_at AS created_at "
        "ORDER BY user_id",
        {"id": paper_id},
    )
    return {str(row["user_id"]): dict(row) for row in rows}


def test_merge_fills_metadata_propagates_manual_fields_and_discards_stub_structure(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    stub = _make_paper(
        repos.papers,
        "Stub title",
        venue="Stub venue",
        abstract="Stub abstract",
        year=2019,
        doi="10.1000/stub-merge",
        status="stub",
        source="reference",
    )
    target = _make_paper(
        repos.papers,
        "Target title",
        abstract="Target abstract",
        status="ready",
        source="upload",
    )
    stub_manual = repos.papers.update_manual_metadata(
        stub.id,
        {"venue": "Stub manual venue", "abstract": "Stub manual abstract"},
    )
    assert stub_manual is not None
    target_manual = repos.papers.update_manual_metadata(target.id, {"title": "Target manual title"})
    assert target_manual is not None

    neo4j_client.execute_write(
        "MATCH (p:Paper {id: $id}) SET p.pdf_blob = 'stub-pdf'",
        {"id": stub.id},
    )
    neo4j_client.execute_write(
        "MATCH (p:Paper {id: $id}) SET p.emb_text = [0.1, 0.2]",
        {"id": target.id},
    )

    shared_category = repos.categories.create(CategoryCreateInput(name="Author data"))
    repos.structure.replace_paper_structure(
        target.id,
        PaperStructure(
            authors=(AuthorInput(name="Ada Shared"),),
            sections=(
                SectionInput(
                    kind="methods",
                    title="Methods",
                    order=0,
                    chunks=(
                        ChunkInput(
                            text="Target method", order=0, token_count=2, char_start=0, char_end=13
                        ),
                    ),
                ),
            ),
            figures=(FigureInput(order=0, label="Fig. T", caption="Target fig"),),
        ),
    )
    repos.structure.replace_paper_structure(
        stub.id,
        PaperStructure(
            authors=(
                AuthorInput(name="Ada Shared"),
                AuthorInput(name="Stub Only"),
                AuthorInput(name="Carries Data"),
            ),
            sections=(
                SectionInput(
                    kind="introduction",
                    title="Introduction",
                    order=0,
                    chunks=(
                        ChunkInput(
                            text="Stub intro", order=0, token_count=2, char_start=0, char_end=10
                        ),
                    ),
                ),
            ),
            figures=(FigureInput(order=0, label="Fig. S", caption="Stub fig"),),
        ),
    )
    stub_author_rows = neo4j_client.query(
        "MATCH (a:Author)-[r:AUTHORED]->(:Paper {id: $id}) "
        "RETURN a.id AS id, a.name AS name ORDER BY name",
        {"id": stub.id},
    )
    author_ids = {str(row["name"]): str(row["id"]) for row in stub_author_rows}
    neo4j_client.execute_write(
        "MATCH (a:Author {id: $author_id}), (c:Category {id: $category_id}) "
        "CREATE (a)-[:IN_CATEGORY]->(c)",
        {"author_id": author_ids["Carries Data"], "category_id": shared_category.id},
    )
    stub_section_ids = [
        str(row["id"])
        for row in neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_SECTION]->(s:Section) RETURN s.id AS id",
            {"id": stub.id},
        )
    ]
    stub_chunk_ids = [
        str(row["id"])
        for row in neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_SECTION]->(:Section)-[:HAS_CHUNK]->(c:Chunk) "
            "RETURN c.id AS id",
            {"id": stub.id},
        )
    ]
    stub_figure_ids = [
        str(row["id"])
        for row in neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_FIGURE]->(f:Figure) RETURN f.id AS id",
            {"id": stub.id},
        )
    ]
    target_section_ids = [
        str(row["id"])
        for row in neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_SECTION]->(s:Section) RETURN s.id AS id",
            {"id": target.id},
        )
    ]
    target_figure_ids = [
        str(row["id"])
        for row in neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_FIGURE]->(f:Figure) RETURN f.id AS id",
            {"id": target.id},
        )
    ]

    summary = repos.merge.merge_stub(stub.id, target.id)

    assert summary.stub_id == stub.id
    assert summary.target_id == target.id
    assert summary.metadata_filled == ("venue", "year")
    assert summary.identifiers_filled == ("doi",)
    assert summary.external_ids_filled == ()
    assert summary.pdf_blob_filled is True
    assert summary.manual_fields == ("title", "venue")
    assert summary.manual_fields_added == ("venue",)
    assert summary.structure_discarded.section_ids == tuple(sorted(stub_section_ids))
    assert summary.structure_discarded.chunk_ids == tuple(sorted(stub_chunk_ids))
    assert summary.structure_discarded.figure_ids == tuple(sorted(stub_figure_ids))
    assert set(summary.structure_discarded.author_edge_ids) == set(author_ids.values())
    assert summary.structure_discarded.deleted_author_ids == (author_ids["Stub Only"],)
    assert set(summary.structure_discarded.preserved_author_ids) == {
        author_ids["Ada Shared"],
        author_ids["Carries Data"],
    }
    assert "Stub Only" not in summary.structure_discarded.preserved_author_ids

    assert repos.papers.get(stub.id) is None
    merged = repos.papers.get(target.id)
    assert merged is not None
    assert merged.title == "Target manual title"
    assert merged.venue == "Stub manual venue"
    assert merged.year == 2019
    assert merged.abstract == "Target abstract"
    assert merged.manual_fields == ("title", "venue")
    assert merged.auto_venue == "Stub venue"
    assert merged.auto_year == 2019
    assert merged.doi == "10.1000/stub-merge"
    assert merged.pdf_blob == "stub-pdf"
    assert merged.status == "ready"
    assert merged.source == "upload"

    target_props = neo4j_client.query(
        "MATCH (p:Paper {id: $id}) RETURN p.emb_text AS emb_text",
        {"id": target.id},
    )[0]
    assert list(target_props["emb_text"]) == [0.1, 0.2]

    for section_id in stub_section_ids:
        assert not _node_exists(neo4j_client, "Section", section_id)
    for chunk_id in stub_chunk_ids:
        assert not _node_exists(neo4j_client, "Chunk", chunk_id)
    for figure_id in stub_figure_ids:
        assert not _node_exists(neo4j_client, "Figure", figure_id)
    for section_id in target_section_ids:
        assert _node_exists(neo4j_client, "Section", section_id)
    for figure_id in target_figure_ids:
        assert _node_exists(neo4j_client, "Figure", figure_id)

    assert _node_exists(neo4j_client, "Author", author_ids["Ada Shared"])
    assert not _node_exists(neo4j_client, "Author", author_ids["Stub Only"])
    assert _node_exists(neo4j_client, "Author", author_ids["Carries Data"])
    shared_rows = neo4j_client.query(
        "MATCH (a:Author {id: $author_id})-[:AUTHORED]->(p:Paper) RETURN p.id AS paper_id",
        {"author_id": author_ids["Ada Shared"]},
    )
    assert [str(row["paper_id"]) for row in shared_rows] == [target.id]


@pytest.mark.parametrize(
    ("identifier", "stub_value", "target_value"),
    [
        ("doi", "10.1000/stub-conflict", "10.1000/target-conflict"),
        ("arxiv_id", "2101.00001", "2101.00002"),
        ("openalex_id", "W100", "W200"),
        ("zotero_key", "STUBKEY1", "TARGETKEY2"),
    ],
)
def test_merge_aborts_on_differing_canonical_identifiers(
    neo4j_client: Neo4jClient,
    repos: Repos,
    identifier: str,
    stub_value: str,
    target_value: str,
) -> None:
    stub = repos.papers.upsert(
        PaperUpsertInput(**cast(Any, {"title": "Stub", "status": "stub", identifier: stub_value}))
    ).paper
    target = repos.papers.upsert(
        PaperUpsertInput(
            **cast(Any, {"title": "Target", "status": "ready", identifier: target_value})
        )
    ).paper
    before = _graph_snapshot(neo4j_client)

    with pytest.raises(StubMergeConflictError) as exc_info:
        repos.merge.merge_stub(stub.id, target.id)

    assert identifier in exc_info.value.conflicts
    assert exc_info.value.conflicts[identifier] == {
        "stub": getattr(stub, identifier),
        "target": getattr(target, identifier),
    }
    assert _graph_snapshot(neo4j_client) == before
    assert repos.papers.get(stub.id) == stub
    assert repos.papers.get(target.id) == target


def test_merge_moves_categories_deduplicates_and_resolves_ratings(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    stub = _make_stub(repos.papers, "Stub")
    target = _make_paper(repos.papers, "Target", status="ready")
    shared = repos.categories.create(CategoryCreateInput(name="Shared"))
    stub_only = repos.categories.create(CategoryCreateInput(name="Stub only"))
    target_only = repos.categories.create(CategoryCreateInput(name="Target only"))
    repos.categories.add_membership("paper", stub.id, shared.id)
    repos.categories.add_membership("paper", stub.id, stub_only.id)
    repos.categories.add_membership("paper", target.id, shared.id)
    repos.categories.add_membership("paper", target.id, target_only.id)

    users = {
        "move-user": "00000000-0000-4000-8000-000000000001",
        "stub-newer-user": "00000000-0000-4000-8000-000000000002",
        "target-newer-user": "00000000-0000-4000-8000-000000000003",
        "tie-user": "00000000-0000-4000-8000-000000000004",
    }
    for user_id in users.values():
        neo4j_client.execute_write(
            "CREATE (:User {id: $id, name: $id, created_at: '2026-01-01T00:00:00+00:00'})",
            {"id": user_id},
        )
    ratings = [
        (users["move-user"], stub.id, 4, "2026-01-01T00:00:00+00:00"),
        (
            users["stub-newer-user"],
            target.id,
            2,
            "2026-01-01T00:00:00+00:00",
        ),
        (
            users["stub-newer-user"],
            stub.id,
            5,
            "2026-01-02T00:00:00+00:00",
        ),
        (
            users["target-newer-user"],
            target.id,
            3,
            "2026-01-02T00:00:00+00:00",
        ),
        (
            users["target-newer-user"],
            stub.id,
            1,
            "2026-01-01T00:00:00+00:00",
        ),
        (users["tie-user"], target.id, 4, "2026-01-01T00:00:00+00:00"),
        (users["tie-user"], stub.id, 2, "2026-01-01T00:00:00+00:00"),
    ]
    neo4j_client.execute_write(
        "UNWIND $rows AS row "
        "MATCH (u:User {id: row.user_id}), (p:Paper {id: row.paper_id}) "
        "CREATE (u)-[:RATED {relevance: row.relevance, created_at: row.created_at}]->(p)",
        {
            "rows": [
                {
                    "user_id": user_id,
                    "paper_id": paper_id,
                    "relevance": relevance,
                    "created_at": created_at,
                }
                for user_id, paper_id, relevance, created_at in ratings
            ]
        },
    )

    summary = repos.merge.merge_stub(stub.id, target.id)

    assert summary.categories_moved == (stub_only.id,)
    assert summary.categories_deduplicated == (shared.id,)
    assert summary.ratings_moved == (users["move-user"],)
    assert summary.ratings_merged == tuple(sorted(set(users.values()) - {users["move-user"]}))
    assert summary.ratings_discarded == (
        DiscardedRating(
            user_id=users["stub-newer-user"],
            relevance=2,
            created_at="2026-01-01T00:00:00+00:00",
            reason="stub_newer",
            kept_relevance=5,
            kept_created_at="2026-01-02T00:00:00+00:00",
        ),
        DiscardedRating(
            user_id=users["target-newer-user"],
            relevance=1,
            created_at="2026-01-01T00:00:00+00:00",
            reason="target_newer",
            kept_relevance=3,
            kept_created_at="2026-01-02T00:00:00+00:00",
        ),
        DiscardedRating(
            user_id=users["tie-user"],
            relevance=2,
            created_at="2026-01-01T00:00:00+00:00",
            reason="tie_keeps_target",
            kept_relevance=4,
            kept_created_at="2026-01-01T00:00:00+00:00",
        ),
    )

    category_rows = neo4j_client.query(
        "MATCH (:Paper {id: $id})-[r:IN_CATEGORY]->(c:Category) "
        "RETURN c.id AS id, count(r) AS count ORDER BY id",
        {"id": target.id},
    )
    assert {str(row["id"]): int(row["count"]) for row in category_rows} == {
        shared.id: 1,
        stub_only.id: 1,
        target_only.id: 1,
    }
    ratings_after = _rating_rows(neo4j_client, target.id)
    assert {
        user_id: (row["relevance"], row["created_at"]) for user_id, row in ratings_after.items()
    } == {
        users["move-user"]: (4, "2026-01-01T00:00:00+00:00"),
        users["stub-newer-user"]: (5, "2026-01-02T00:00:00+00:00"),
        users["target-newer-user"]: (3, "2026-01-02T00:00:00+00:00"),
        users["tie-user"]: (4, "2026-01-01T00:00:00+00:00"),
    }
    assert repos.papers.get(stub.id) is None


def test_merge_reparents_notes_detaches_stub_anchors_and_keeps_target_notes_untouched(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    stub = _make_stub(repos.papers, "Stub")
    target = _make_paper(repos.papers, "Target", status="ready")
    other = _make_paper(repos.papers, "Other", status="ready")
    repos.structure.replace_paper_structure(
        target.id,
        PaperStructure(
            sections=(
                SectionInput(
                    kind="methods",
                    title="Methods",
                    order=0,
                    chunks=(
                        ChunkInput(
                            text="Target text", order=0, token_count=2, char_start=0, char_end=11
                        ),
                    ),
                ),
            ),
        ),
    )
    target_section_id = str(
        neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_SECTION]->(s:Section) RETURN s.id AS id",
            {"id": target.id},
        )[0]["id"]
    )
    repos.structure.replace_paper_structure(
        stub.id,
        PaperStructure(
            sections=(
                SectionInput(
                    kind="introduction",
                    title="Introduction",
                    order=0,
                    chunks=(
                        ChunkInput(
                            text="Stub intro", order=0, token_count=2, char_start=0, char_end=10
                        ),
                    ),
                ),
            ),
            figures=(
                FigureInput(
                    order=0,
                    label="Fig. 1",
                    caption="Stub caption",
                    ocr_text="Stub OCR",
                    image_blob="stub-figure",
                ),
            ),
        ),
    )
    stub_section_id = str(
        neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_SECTION]->(s:Section) RETURN s.id AS id",
            {"id": stub.id},
        )[0]["id"]
    )
    stub_figure_id = str(
        neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_FIGURE]->(f:Figure) RETURN f.id AS id",
            {"id": stub.id},
        )[0]["id"]
    )

    note_on_target = _make_note(
        repos.notes,
        NoteParent(type="paper", id=target.id),
        title="Target note",
        citations=(other.id,),
    )
    note_on_target_section = _make_note(
        repos.notes,
        NoteParent(type="section", id=target_section_id),
        title="Target section note",
    )
    target_note_before = _note_rows(neo4j_client, note_on_target)
    target_section_note_before = _note_rows(neo4j_client, note_on_target_section)

    note_direct = _make_note(
        repos.notes,
        NoteParent(type="paper", id=stub.id),
        title="Direct stub note",
        citations=(other.id,),
        links=(NoteLink(type="SUPPORTS", note_id=note_on_target),),
    )
    note_direct_sub = _make_note(
        repos.notes,
        NoteParent(type="note", id=note_direct),
        title="Direct stub subnote",
    )
    note_on_stub_section = _make_note(
        repos.notes,
        NoteParent(type="section", id=stub_section_id),
        title="Stub section note",
        citations=(stub.id, target.id, other.id),
    )
    note_section_sub = _make_note(
        repos.notes,
        NoteParent(type="note", id=note_on_stub_section),
        title="Stub section subnote",
    )
    note_on_stub_figure = _make_note(
        repos.notes,
        NoteParent(type="figure", id=stub_figure_id),
        title="Stub figure note",
    )
    note_figure_sub = _make_note(
        repos.notes,
        NoteParent(type="note", id=note_on_stub_figure),
        title="Stub figure subnote",
    )

    summary = repos.merge.merge_stub(stub.id, target.id)

    assert summary.notes_reparented == (note_direct,)
    assert summary.notes_deduplicated == ()
    expected_detached = sorted(
        [
            DetachedNote(
                note_id=note_on_stub_figure,
                detached_from_type="figure",
                detached_from_id=stub_figure_id,
                detached_from_label="Fig. 1",
                detached_from_snapshot="Stub caption",
            ),
            DetachedNote(
                note_id=note_on_stub_section,
                detached_from_type="section",
                detached_from_id=stub_section_id,
                detached_from_label="Introduction",
                detached_from_snapshot="introduction: Introduction",
            ),
        ],
        key=lambda item: (item.note_id, item.detached_from_type, item.detached_from_id),
    )
    assert list(summary.notes_detached) == expected_detached
    assert [change for change in summary.citations_deduplicated if change.kind == "note"] == [
        CitationChange(
            kind="note",
            citing_id=note_on_stub_section,
            cited_id=target.id,
            source="manual",
            context=None,
        )
    ]

    direct_state = _note_rows(neo4j_client, note_direct)
    assert direct_state["parent_id"] == target.id
    assert direct_state["parent_labels"] == ["Paper"]
    assert direct_state["detached_from_type"] is None
    assert _note_citation_ids(neo4j_client, note_direct) == [other.id]
    direct_record = repos.notes.get(note_direct)
    assert direct_record is not None
    assert direct_record.author_id == LOCAL_USER_ID
    assert direct_record.links == (NoteLink(type="SUPPORTS", note_id=note_on_target),)
    assert repos.notes.get(note_direct_sub) is not None
    assert _note_rows(neo4j_client, note_direct_sub)["parent_id"] == note_direct

    section_state = _note_rows(neo4j_client, note_on_stub_section)
    assert section_state["parent_id"] == target.id
    assert section_state["parent_labels"] == ["Paper"]
    assert section_state["detached_from_type"] == "section"
    assert section_state["detached_from_id"] == stub_section_id
    assert section_state["detached_from_label"] == "Introduction"
    assert section_state["detached_from_snapshot"] == "introduction: Introduction"
    assert _note_citation_ids(neo4j_client, note_on_stub_section) == sorted((other.id, target.id))
    section_record = repos.notes.get(note_on_stub_section)
    assert section_record is not None
    assert section_record.author_id == LOCAL_USER_ID
    assert _note_rows(neo4j_client, note_section_sub)["parent_id"] == note_on_stub_section
    assert _note_rows(neo4j_client, note_section_sub)["detached_from_type"] is None

    figure_state = _note_rows(neo4j_client, note_on_stub_figure)
    assert figure_state["parent_id"] == target.id
    assert figure_state["parent_labels"] == ["Paper"]
    assert figure_state["detached_from_type"] == "figure"
    assert figure_state["detached_from_id"] == stub_figure_id
    assert figure_state["detached_from_label"] == "Fig. 1"
    assert figure_state["detached_from_snapshot"] == "Stub caption"
    assert _note_rows(neo4j_client, note_figure_sub)["parent_id"] == note_on_stub_figure
    assert _note_rows(neo4j_client, note_figure_sub)["detached_from_type"] is None

    assert _note_rows(neo4j_client, note_on_target) == target_note_before
    assert _note_citation_ids(neo4j_client, note_on_target) == [other.id]
    assert _note_rows(neo4j_client, note_on_target_section) == target_section_note_before
    assert not _node_exists(neo4j_client, "Section", stub_section_id)
    assert not _node_exists(neo4j_client, "Figure", stub_figure_id)


def test_merge_resolves_citations_context_provenance_note_citations_and_self_loops(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    target = _make_paper(repos.papers, "Target", status="ready")
    stub = _make_stub(repos.papers, "Stub")
    other_a = _make_paper(repos.papers, "A", status="ready")
    other_b = _make_paper(repos.papers, "B", status="ready")
    other_c = _make_paper(repos.papers, "C", status="ready")
    other_d = _make_paper(repos.papers, "D", status="ready")
    other_e = _make_paper(repos.papers, "E", status="ready")
    incoming = _make_paper(repos.papers, "Incoming", status="ready")

    paper_citations = [
        (target.id, other_a.id, "parsed", "target context"),
        (target.id, other_b.id, "parsed", None),
        (target.id, other_d.id, "manual", None),
        (incoming.id, target.id, "parsed", "incoming target"),
        (stub.id, other_a.id, "manual", "stub context"),
        (stub.id, other_b.id, "parsed", "stub fills"),
        (stub.id, other_c.id, "parsed", "only stub"),
        (stub.id, other_d.id, "parsed", "stub to D"),
        (stub.id, target.id, "manual", "stub cites target"),
        (target.id, stub.id, "parsed", "target cites stub"),
        (stub.id, stub.id, "parsed", "stub self"),
        (other_e.id, stub.id, "parsed", "moved incoming"),
        (incoming.id, stub.id, "manual", "incoming stub"),
    ]
    neo4j_client.execute_write(
        "UNWIND $rows AS row "
        "MATCH (a:Paper {id: row.a}), (b:Paper {id: row.b}) "
        "CREATE (a)-[r:CITES {source: row.source}]->(b) "
        "FOREACH (_ IN CASE WHEN row.context IS NULL THEN [] ELSE [1] END | "
        "SET r.context = row.context)",
        {
            "rows": [
                {"a": a, "b": b, "source": source, "context": context}
                for a, b, source, context in paper_citations
            ]
        },
    )
    note_citing = _make_note(
        repos.notes,
        NoteParent(type="paper", id=other_a.id),
        title="Cites both",
        citations=(stub.id, target.id),
    )
    note_mover = _make_note(
        repos.notes,
        NoteParent(type="paper", id=other_a.id),
        title="Cites stub",
        citations=(stub.id,),
    )

    summary = repos.merge.merge_stub(stub.id, target.id)

    expected_moved = [
        CitationChange(
            kind="note",
            citing_id=note_mover,
            cited_id=target.id,
            source="manual",
            context=None,
        ),
        CitationChange(
            kind="paper",
            citing_id=other_e.id,
            cited_id=target.id,
            source="parsed",
            context="moved incoming",
        ),
        CitationChange(
            kind="paper",
            citing_id=target.id,
            cited_id=other_c.id,
            source="parsed",
            context="only stub",
        ),
    ]
    expected_deduplicated = [
        CitationChange(
            kind="note",
            citing_id=note_citing,
            cited_id=target.id,
            source="manual",
            context=None,
        ),
        CitationChange(
            kind="paper",
            citing_id=incoming.id,
            cited_id=target.id,
            source="manual",
            context="incoming target",
        ),
        CitationChange(
            kind="paper",
            citing_id=target.id,
            cited_id=other_a.id,
            source="manual",
            context="target context",
        ),
        CitationChange(
            kind="paper",
            citing_id=target.id,
            cited_id=other_b.id,
            source="parsed",
            context="stub fills",
        ),
        CitationChange(
            kind="paper",
            citing_id=target.id,
            cited_id=other_d.id,
            source="manual",
            context="stub to D",
        ),
    ]
    expected_dropped = [
        CitationChange(
            kind="paper",
            citing_id=target.id,
            cited_id=target.id,
            source="manual",
            context="stub cites target",
        ),
        CitationChange(
            kind="paper",
            citing_id=target.id,
            cited_id=target.id,
            source="parsed",
            context="stub self",
        ),
        CitationChange(
            kind="paper",
            citing_id=target.id,
            cited_id=target.id,
            source="parsed",
            context="target cites stub",
        ),
    ]

    def citation_key(change: CitationChange) -> tuple[str, str, str, str, str]:
        return (
            change.kind,
            change.citing_id,
            change.cited_id,
            change.source,
            change.context or "",
        )

    assert list(summary.citations_moved) == sorted(expected_moved, key=citation_key)
    assert list(summary.citations_deduplicated) == sorted(expected_deduplicated, key=citation_key)
    assert list(summary.citations_dropped) == sorted(expected_dropped, key=citation_key)

    assert _target_citations(neo4j_client, target.id) == sorted(
        [
            {"target_id": other_a.id, "source": "manual", "context": "target context"},
            {"target_id": other_b.id, "source": "parsed", "context": "stub fills"},
            {"target_id": other_c.id, "source": "parsed", "context": "only stub"},
            {"target_id": other_d.id, "source": "manual", "context": "stub to D"},
        ],
        key=lambda row: row["target_id"],
    )
    assert _incoming_citations(neo4j_client, target.id) == sorted(
        [
            {"source_id": incoming.id, "source": "manual", "context": "incoming target"},
            {"source_id": other_e.id, "source": "parsed", "context": "moved incoming"},
        ],
        key=lambda row: row["source_id"],
    )
    assert _note_citation_ids(neo4j_client, note_citing) == [target.id]
    assert _note_citation_ids(neo4j_client, note_mover) == [target.id]
    assert (
        neo4j_client.query("MATCH (:Paper)-[r:CITES]->(:Paper) RETURN count(r) AS count")[0][
            "count"
        ]
        == 6
    )
    assert (
        neo4j_client.query("MATCH (a:Paper)-[r:CITES]->(a) RETURN count(r) AS count")[0]["count"]
        == 0
    )
    duplicates = neo4j_client.query(
        "MATCH (a)-[r:CITES]->(b) WITH a, b, count(r) AS count "
        "WHERE count > 1 RETURN count(a) AS duplicates"
    )
    assert duplicates[0]["duplicates"] == 0


def test_merge_rejects_unknown_relationship_types_and_properties_without_changes(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    stub = _make_stub(repos.papers, "Stub")
    target = _make_paper(repos.papers, "Target", status="ready")
    category = repos.categories.create(CategoryCreateInput(name="Topic"))
    repos.categories.add_membership("paper", stub.id, category.id)
    repos.structure.replace_paper_structure(
        stub.id,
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
    section_id = str(
        neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_SECTION]->(s:Section) RETURN s.id AS id",
            {"id": stub.id},
        )[0]["id"]
    )
    before = _graph_snapshot(neo4j_client)

    neo4j_client.execute_write(
        "MATCH (s:Paper {id: $stub}), (t:Paper {id: $target}) "
        "CREATE (s)-[:CUSTOM_REL {flag: true}]->(t)",
        {"stub": stub.id, "target": target.id},
    )
    with pytest.raises(StubMergeUnsupportedRelationshipError) as exc_info:
        repos.merge.merge_stub(stub.id, target.id)
    assert "CUSTOM_REL" in str(exc_info.value)
    assert _graph_snapshot(neo4j_client) != before
    neo4j_client.execute_write(
        "MATCH (:Paper {id: $stub})-[r:CUSTOM_REL]->() DELETE r",
        {"stub": stub.id},
    )
    assert _graph_snapshot(neo4j_client) == before

    neo4j_client.execute_write(
        "MATCH (:Paper {id: $stub})-[r:IN_CATEGORY]->(:Category) SET r.extra = 'value'",
        {"stub": stub.id},
    )
    with pytest.raises(StubMergeUnsupportedRelationshipError) as exc_info:
        repos.merge.merge_stub(stub.id, target.id)
    assert "extra" in str(exc_info.value)
    neo4j_client.execute_write(
        "MATCH (:Paper {id: $stub})-[r:IN_CATEGORY]->(:Category) REMOVE r.extra",
        {"stub": stub.id},
    )
    assert _graph_snapshot(neo4j_client) == before

    neo4j_client.execute_write(
        "MATCH (s:Section {id: $section}), (c:Category {id: $category}) "
        "CREATE (s)-[:UNKNOWN_ON_DERIVED]->(c)",
        {"section": section_id, "category": category.id},
    )
    with pytest.raises(StubMergeUnsupportedRelationshipError) as exc_info:
        repos.merge.merge_stub(stub.id, target.id)
    assert "UNKNOWN_ON_DERIVED" in str(exc_info.value)
    neo4j_client.execute_write(
        "MATCH (:Section {id: $section})-[r:UNKNOWN_ON_DERIVED]->() DELETE r",
        {"section": section_id},
    )
    assert _graph_snapshot(neo4j_client) == before


def test_merge_rejects_unknown_node_properties_without_changes(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    stub = _make_stub(repos.papers, "Stub")
    target = _make_paper(repos.papers, "Target", status="ready")
    repos.structure.replace_paper_structure(
        stub.id,
        PaperStructure(
            sections=(SectionInput(kind="methods", title="Methods", order=0),),
        ),
    )
    section_id = str(
        neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_SECTION]->(s:Section) RETURN s.id AS id",
            {"id": stub.id},
        )[0]["id"]
    )
    before = _graph_snapshot(neo4j_client)

    for label, node_id in (
        ("Paper", stub.id),
        ("Paper", target.id),
        ("Section", section_id),
    ):
        neo4j_client.execute_write(
            f"MATCH (n:{label} {{id: $id}}) SET n.custom_property = 'value'",
            {"id": node_id},
        )
        with pytest.raises(StubMergeUnsupportedNodePropertyError) as exc_info:
            repos.merge.merge_stub(stub.id, target.id)
        assert "custom_property" in str(exc_info.value)
        neo4j_client.execute_write(
            f"MATCH (n:{label} {{id: $id}}) REMOVE n.custom_property",
            {"id": node_id},
        )
        assert _graph_snapshot(neo4j_client) == before


def test_merge_rejects_invalid_arguments_and_node_states_without_changes(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    stub_a = _make_stub(repos.papers, "Stub A")
    stub_b = _make_stub(repos.papers, "Stub B")
    target_a = _make_paper(repos.papers, "Target A", status="ready")
    target_b = _make_paper(repos.papers, "Target B", status="ready")
    note = _make_note(
        repos.notes,
        NoteParent(type="paper", id=target_a.id),
        title="A note",
    )
    before = _graph_snapshot(neo4j_client)

    with pytest.raises(StubMergeValidationError):
        repos.merge.merge_stub(stub_a.id, stub_a.id)
    assert _graph_snapshot(neo4j_client) == before

    with pytest.raises(StubMergeTargetNotFoundError):
        repos.merge.merge_stub("missing-stub", target_a.id)
    with pytest.raises(StubMergeTargetNotFoundError):
        repos.merge.merge_stub(stub_a.id, "missing-target")
    assert _graph_snapshot(neo4j_client) == before

    with pytest.raises(StubMergeValidationError):
        repos.merge.merge_stub(note, target_a.id)
    with pytest.raises(StubMergeValidationError):
        repos.merge.merge_stub(stub_a.id, note)
    assert _graph_snapshot(neo4j_client) == before

    with pytest.raises(StubMergeValidationError):
        repos.merge.merge_stub(target_a.id, target_b.id)
    assert _graph_snapshot(neo4j_client) == before

    with pytest.raises(StubMergeValidationError):
        repos.merge.merge_stub(stub_a.id, stub_b.id)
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
            raise RuntimeError("injected stub merge failure")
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
        lambda statement: "DETACH DELETE p" in statement,
        lambda statement: "CREATE (a)-[r:CITES]->(b)" in statement,
    ],
)
def test_merge_failure_mid_transaction_rolls_back_everything(
    neo4j_client: Neo4jClient,
    repos: Repos,
    should_fail: Callable[[str], bool],
) -> None:
    stub = _make_paper(
        repos.papers,
        "Stub",
        year=2020,
        doi="10.1000/rollback-stub",
        status="stub",
    )
    target = _make_paper(repos.papers, "Target", status="ready")
    other = _make_paper(repos.papers, "Other", status="ready")
    category = repos.categories.create(CategoryCreateInput(name="Topic"))
    repos.categories.add_membership("paper", stub.id, category.id)
    repos.ratings.set_rating("paper", stub.id, 4, user_id=LOCAL_USER_ID)
    repos.structure.replace_paper_structure(
        stub.id,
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
            citations=(CitationInput(paper_id=other.id),),
        ),
    )
    section_id = str(
        neo4j_client.query(
            "MATCH (:Paper {id: $id})-[:HAS_SECTION]->(s:Section) RETURN s.id AS id",
            {"id": stub.id},
        )[0]["id"]
    )
    note = _make_note(
        repos.notes,
        NoteParent(type="section", id=section_id),
        title="Section note",
    )
    before = _graph_snapshot(neo4j_client)

    failing_repository = PaperMergeRepository(
        cast(GraphClient, _FailingClient(neo4j_client, should_fail))
    )
    with pytest.raises(RuntimeError, match="injected stub merge failure"):
        failing_repository.merge_stub(stub.id, target.id)

    assert _graph_snapshot(neo4j_client) == before
    assert repos.papers.get(stub.id) is not None
    assert repos.papers.get(target.id) is not None
    assert _note_rows(neo4j_client, note)["parent_id"] == section_id


def test_fuzzy_candidates_never_merge_or_modify_papers(
    neo4j_client: Neo4jClient, repos: Repos
) -> None:
    stub = _make_stub(repos.papers, "Attention Is All You Need", year=2017)
    target = _make_paper(repos.papers, "Attention Is All You Need", year=2017, status="ready")
    category = repos.categories.create(CategoryCreateInput(name="Transformers"))
    repos.categories.add_membership("paper", stub.id, category.id)
    note = _make_note(
        repos.notes,
        NoteParent(type="paper", id=stub.id),
        title="Stub note",
    )
    before = _graph_snapshot(neo4j_client)

    candidates = repos.papers.suggest_candidates(title="Attention Is All You Need", year=2017)

    assert {candidate.id for candidate in candidates} >= {stub.id, target.id}
    assert _graph_snapshot(neo4j_client) == before
    assert repos.papers.get(stub.id) == stub
    assert repos.papers.get(target.id) == target
    assert repos.categories.category_ids_for_target("paper", stub.id) == (category.id,)
    assert _note_rows(neo4j_client, note)["parent_id"] == stub.id
