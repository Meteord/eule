from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.categories import CategoriesRepository, CategoryCreateInput
from app.graph.driver import Neo4jClient
from app.graph.notes import NoteCreateInput, NoteLink, NoteParent, NotesRepository
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.ratings import RatingsRepository
from app.graph.schema import LOCAL_USER_ID, apply_schema
from app.graph.structure import (
    AuthorInput,
    FigureInput,
    PaperStructure,
    PaperStructureRepository,
    SectionInput,
)
from app.main import create_app
from app.search.anchors import EntityAnchorService
from app.search.graph_repository import Neo4jGraphRepository
from app.search.provider import EmbeddingProviders
from app.search.registry import parse_embedding_spaces, spaces_to_config
from app.search.related import RelatedPapersService
from app.search.service import EmbeddingService
from app.search.store import Neo4jVectorStore
from app.search.walk import GraphWalkService, WalkConfig, WalkSeed

pytestmark = pytest.mark.integration

TEXT: dict[str, Any] = {
    "provider": "fake",
    "model": "text-model",
    "version": "1",
    "dims": 4,
    "modalities": ["text"],
}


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
    return tuple(node_rows), tuple(relation_rows)


@dataclass(frozen=True)
class SeededGraph:
    client: Neo4jClient
    registry: Any
    settings: Settings
    papers: dict[str, str]
    sections: dict[str, str]
    figures: dict[str, str]
    notes: dict[str, str]
    categories: dict[str, str]
    authors: dict[str, str]


def _require_node(
    repository: Neo4jGraphRepository,
    node_type: Any,
    node_id: str,
) -> Any:
    node = repository.get_node(node_type, node_id)
    assert node is not None
    return node


@pytest.fixture
def seeded_graph(
    neo4j_client: Neo4jClient,
    neo4j_settings: Settings,
) -> SeededGraph:
    registry = parse_embedding_spaces({"text": TEXT})
    settings = neo4j_settings.model_copy(
        update={
            "embedding_spaces": spaces_to_config(registry),
            "graph_walk_max_hops": 3,
            "graph_walk_max_nodes": 50,
            "graph_walk_decay": 0.7,
        }
    )
    client = neo4j_client
    apply_schema(client, registry)
    papers_repo = PapersRepository(client)
    structure_repo = PaperStructureRepository(client)
    categories_repo = CategoriesRepository(client)
    notes_repo = NotesRepository(client)
    ratings_repo = RatingsRepository(client)

    parent_category = categories_repo.create(
        CategoryCreateInput(name="Natural Language Processing")
    )
    child_category = categories_repo.create(
        CategoryCreateInput(name="Retrieval", parent_id=parent_category.id)
    )

    papers: dict[str, str] = {}
    for key, title, year, venue in (
        ("p1", "Seed Paper", 2024, "NeurIPS"),
        ("p2", "Citing Paper", 2023, "ICML"),
        ("p3", "Cited Paper", 2022, "EMNLP"),
        ("p4", "Co-cited Paper", 2021, "SIGIR"),
        ("p5", "Coupled Paper", 2020, "ACL"),
        ("p6", "Shared Reference", 2019, "COLING"),
        ("p7", "Citing Both", 2022, "NAACL"),
        ("p8", "Vector Neighbor", 2023, "ICLR"),
    ):
        kwargs: dict[str, Any] = {}
        if key == "p1":
            kwargs = {"doi": "10.1234/seed", "arxiv_id": "2401.00001"}
        paper = papers_repo.upsert(
            PaperUpsertInput(
                title=title,
                abstract=f"Abstract for {title}",
                year=year,
                venue=venue,
                status="ready",
                **kwargs,
            )
        ).paper
        papers[key] = paper.id

    structure_repo.replace_paper_structure(
        papers["p1"],
        PaperStructure(
            authors=(AuthorInput("Alice Smith"),),
            sections=(SectionInput(kind="methods", title="Methods", order=0),),
            figures=(
                FigureInput(
                    order=0,
                    label="Fig. 1",
                    caption="Seed architecture diagram",
                ),
            ),
        ),
    )
    structure_repo.replace_paper_structure(
        papers["p2"],
        PaperStructure(
            authors=(AuthorInput("Alice Smith"),),
            sections=(SectionInput(kind="methods", title="Methods", order=0),),
        ),
    )
    for key in ("p3", "p4", "p5", "p6", "p7", "p8"):
        structure_repo.replace_paper_structure(papers[key], PaperStructure())
    structure_repo.replace_paper_structure(
        papers["p4"],
        PaperStructure(sections=(SectionInput(kind="methods", title="Methods", order=0),)),
    )

    for citing, cited in (
        ("p1", "p3"),
        ("p3", "p1"),
        ("p2", "p1"),
        ("p7", "p1"),
        ("p7", "p4"),
        ("p1", "p6"),
        ("p5", "p6"),
    ):
        structure_repo.add_manual_citation(papers[citing], papers[cited])

    categories_repo.add_membership("paper", papers["p1"], child_category.id)
    categories_repo.add_membership("paper", papers["p2"], child_category.id)
    categories_repo.add_membership("paper", papers["p3"], parent_category.id)
    ratings_repo.set_rating("paper", papers["p1"], 4, user_id=LOCAL_USER_ID)
    ratings_repo.set_rating("paper", papers["p2"], 5, user_id=LOCAL_USER_ID)

    sections: dict[str, str] = {}
    figures: dict[str, str] = {}
    for key, paper_id in papers.items():
        section_rows = client.query(
            "MATCH (p:Paper {id: $id})-[:HAS_SECTION]->(s:Section) "
            "RETURN s.id AS id, s.title AS title ORDER BY s.order, s.id",
            {"id": paper_id},
        )
        if section_rows:
            sections[key] = str(section_rows[0]["id"])
        figure_rows = client.query(
            "MATCH (p:Paper {id: $id})-[:HAS_FIGURE]->(f:Figure) "
            "RETURN f.id AS id ORDER BY f.order, f.id",
            {"id": paper_id},
        )
        if figure_rows:
            figures[key] = str(figure_rows[0]["id"])
    author_rows = client.query(
        "MATCH (a:Author {name: 'Alice Smith'}) RETURN a.id AS id ORDER BY a.id"
    )
    authors = {"alice": str(author_rows[0]["id"])}

    n2 = notes_repo.create(
        NoteCreateInput(
            kind="claim",
            title="Linked note",
            body="A note on the citing paper.",
            parent=NoteParent(type="section", id=sections["p2"]),
        ),
        user_id=LOCAL_USER_ID,
    )
    n3 = notes_repo.create(
        NoteCreateInput(
            kind="claim",
            title="Claim peer note",
            body="A note with a conflicting claim value.",
            parent=NoteParent(type="section", id=sections["p4"]),
        ),
        user_id=LOCAL_USER_ID,
    )
    n1 = notes_repo.create(
        NoteCreateInput(
            kind="claim",
            title="Seed note",
            body="Supports the linked note and cites the cited paper.",
            parent=NoteParent(type="section", id=sections["p1"]),
            citations=(papers["p3"],),
            links=(NoteLink(type="SUPPORTS", note_id=n2.id),),
        ),
        user_id=LOCAL_USER_ID,
    )
    categories_repo.add_membership("note", n1.id, child_category.id)
    client.execute_write(
        "MATCH (n:Note {id: $id}) "
        "SET n.claim_subject = 'attention', n.claim_predicate = 'improves', "
        "n.claim_value = 'scaling'",
        {"id": n1.id},
    )
    client.execute_write(
        "MATCH (n:Note {id: $id}) "
        "SET n.claim_subject = 'attention', n.claim_predicate = 'improves', "
        "n.claim_value = 'regularization'",
        {"id": n3.id},
    )
    notes = {"n1": n1.id, "n2": n2.id, "n3": n3.id}

    store = Neo4jVectorStore(client)
    space = registry.require("text")
    store.write_vectors(
        "Paper",
        space,
        {
            papers["p1"]: (1.0, 0.0, 0.0, 0.0),
            papers["p2"]: (0.0, 1.0, 0.0, 0.0),
            papers["p3"]: (0.99, 0.01, 0.0, 0.0),
            papers["p8"]: (0.95, 0.05, 0.0, 0.0),
        },
    )
    store.write_vectors(
        "Note",
        space,
        {
            n1.id: (1.0, 0.0, 0.0, 0.0),
            n2.id: (0.99, 0.01, 0.0, 0.0),
        },
    )
    client.query("CALL db.awaitIndexes(30)")
    return SeededGraph(
        client=client,
        registry=registry,
        settings=settings,
        papers=papers,
        sections=sections,
        figures=figures,
        notes=notes,
        categories={"parent": parent_category.id, "child": child_category.id},
        authors=authors,
    )


def test_deterministic_walk_derived_edges_anchors_related_and_read_only(
    seeded_graph: SeededGraph,
) -> None:
    graph = seeded_graph
    client = graph.client
    repository = Neo4jGraphRepository(client, registry=graph.registry)
    p1 = graph.papers["p1"]

    p1_node = _require_node(repository, "Paper", p1)
    p1_edges = repository.neighbors(p1_node, vector_k=5, vector_min_similarity=0.0)
    by_target_type: dict[tuple[str, str, str], Any] = {
        (edge.edge_type, edge.target.type, edge.target.id): edge for edge in p1_edges
    }
    expected_types = {
        ("CITES_FORWARD", "Paper", graph.papers["p3"]),
        ("CITES_FORWARD", "Paper", graph.papers["p6"]),
        ("CITES_BACKWARD", "Paper", graph.papers["p2"]),
        ("CITES_BACKWARD", "Paper", graph.papers["p7"]),
        ("CITES_BACKWARD", "Paper", graph.papers["p3"]),
        ("AUTHORED", "Author", graph.authors["alice"]),
        ("HAS_SECTION", "Section", graph.sections["p1"]),
        ("HAS_FIGURE", "Figure", graph.figures["p1"]),
        ("IN_CATEGORY", "Category", graph.categories["child"]),
        ("CO_CITATION", "Paper", graph.papers["p4"]),
        ("BIBLIOGRAPHIC_COUPLING", "Paper", graph.papers["p5"]),
        ("SHARED_AUTHOR", "Paper", graph.papers["p2"]),
        ("SHARED_CATEGORY", "Paper", graph.papers["p2"]),
        ("VECTOR_KNN", "Paper", graph.papers["p3"]),
        ("VECTOR_KNN", "Paper", graph.papers["p8"]),
        ("RATED", "Paper", graph.papers["p2"]),
    }
    assert expected_types <= set(by_target_type)
    assert (
        "shared citing papers: 1"
        in by_target_type[("CO_CITATION", "Paper", graph.papers["p4"])].detail
    )
    assert (
        "shared references: 1"
        in by_target_type[("BIBLIOGRAPHIC_COUPLING", "Paper", graph.papers["p5"])].detail
    )
    assert by_target_type[("SHARED_AUTHOR", "Paper", graph.papers["p2"])].detail == "Alice Smith"
    assert by_target_type[("SHARED_CATEGORY", "Paper", graph.papers["p2"])].detail == "Retrieval"
    assert by_target_type[("VECTOR_KNN", "Paper", graph.papers["p8"])].detail.startswith(
        "similarity "
    )

    section_edges = repository.neighbors(
        _require_node(repository, "Section", graph.sections["p1"]),
        vector_k=5,
        vector_min_similarity=0.0,
    )
    assert {edge.edge_type for edge in section_edges} == {"HAS_SECTION", "PART_OF"}
    assert any(edge.target.key == ("Note", graph.notes["n1"]) for edge in section_edges)

    n1_edges = repository.neighbors(
        _require_node(repository, "Note", graph.notes["n1"]),
        vector_k=5,
        vector_min_similarity=0.0,
    )
    n1_by_type = {edge.edge_type: edge for edge in n1_edges}
    assert n1_by_type["NOTE_SUPPORTS"].target.key == ("Note", graph.notes["n2"])
    assert n1_by_type["SHARED_CLAIM_SUBJECT"].target.key == ("Note", graph.notes["n3"])
    assert "different value" in (n1_by_type["SHARED_CLAIM_SUBJECT"].detail or "")
    assert n1_by_type["SHARED_CLAIM_PREDICATE"].target.key == ("Note", graph.notes["n3"])
    assert n1_by_type["NOTE_CITES"].target.key == ("Paper", graph.papers["p3"])
    assert n1_by_type["PART_OF"].target.key == ("Section", graph.sections["p1"])
    assert n1_by_type["IN_CATEGORY"].target.key == ("Category", graph.categories["child"])
    assert n1_by_type["VECTOR_KNN"].target.key == ("Note", graph.notes["n2"])
    assert any(line for line in (c.detail or "" for c in n1_edges))

    category_edges = repository.neighbors(
        _require_node(repository, "Category", graph.categories["parent"]),
        vector_k=5,
        vector_min_similarity=0.0,
    )
    category_targets = {edge.target.key for edge in category_edges}
    assert {
        ("Paper", graph.papers["p1"]),
        ("Paper", graph.papers["p2"]),
        ("Paper", graph.papers["p3"]),
        ("Note", graph.notes["n1"]),
    } <= category_targets
    author_edges = repository.neighbors(
        _require_node(repository, "Author", graph.authors["alice"]),
        vector_k=5,
        vector_min_similarity=0.0,
    )
    assert {edge.target.key for edge in author_edges} == {
        ("Paper", graph.papers["p1"]),
        ("Paper", graph.papers["p2"]),
    }

    walk_service = GraphWalkService(
        repository=repository,
        config=WalkConfig.from_settings(graph.settings),
    )
    walk = walk_service.walk([WalkSeed("Paper", p1)])
    walk_keys = {item.node.key for item in walk.nodes}
    assert {
        ("Paper", graph.papers["p2"]),
        ("Paper", graph.papers["p3"]),
        ("Paper", graph.papers["p4"]),
        ("Paper", graph.papers["p5"]),
        ("Paper", graph.papers["p6"]),
        ("Paper", graph.papers["p7"]),
        ("Paper", graph.papers["p8"]),
        ("Section", graph.sections["p1"]),
        ("Figure", graph.figures["p1"]),
        ("Note", graph.notes["n1"]),
        ("Note", graph.notes["n2"]),
        ("Note", graph.notes["n3"]),
        ("Author", graph.authors["alice"]),
        ("Category", graph.categories["child"]),
    } <= walk_keys
    assert all(item.node.type != "Chunk" for item in walk.nodes)
    assert walk.nodes[0].node.key == ("Paper", p1)
    assert walk.nodes[0].depth == 0
    assert walk == walk_service.walk([WalkSeed("Paper", p1)])

    note_walk = walk_service.walk(
        [WalkSeed("Note", graph.notes["n1"])],
        max_hops=1,
        node_budget=20,
    )
    note_by_key = {item.node.key: item for item in note_walk.nodes}
    assert note_by_key[("Note", graph.notes["n2"])].path[-1].edge_type == "NOTE_SUPPORTS"
    assert note_by_key[("Note", graph.notes["n3"])].path[-1].edge_type == "SHARED_CLAIM_SUBJECT"
    assert note_by_key[("Paper", graph.papers["p3"])].path[-1].edge_type == "NOTE_CITES"
    assert note_by_key[("Note", graph.notes["n1"])].score == pytest.approx(1.0)
    assert note_by_key[("Note", graph.notes["n2"])].score == pytest.approx(0.9 * 0.7)

    small_walk = walk_service.walk([WalkSeed("Paper", p1)], max_hops=1, node_budget=4)
    assert len(small_walk.nodes) == 4
    assert small_walk == walk_service.walk([WalkSeed("Paper", p1)], max_hops=1, node_budget=4)

    anchor_service = EntityAnchorService(repository=repository)
    anchors = anchor_service.resolve_text(
        "Compare Seed Paper (10.1234/seed) by Alice Smith in Retrieval with Unknown Paper"
    )
    assert {anchor.node.key for anchor in anchors} == {
        ("Paper", p1),
        ("Author", graph.authors["alice"]),
        ("Category", graph.categories["child"]),
    }
    assert anchor_service.resolve_mentions(["Seed Paper", "10.1234/seed"])[0].node.id == p1

    snapshot_before_reads = _graph_snapshot(client)
    related_service = RelatedPapersService(
        repository=repository,
        walk_service=walk_service,
    )
    page = related_service.related(p1)
    assert page is not None
    assert page == related_service.related(p1)
    related_by_id = {item.paper_id: item for item in page.items}
    assert {graph.papers[key] for key in ("p2", "p3", "p4", "p5", "p6", "p7", "p8")} <= set(
        related_by_id
    )
    assert p1 not in related_by_id
    assert any(reason.type == "citation" for reason in related_by_id[graph.papers["p2"]].reasons)
    assert any(reason.type == "note_link" for reason in related_by_id[graph.papers["p2"]].reasons)
    assert any(
        reason.type == "bibliographic_coupling"
        for reason in related_by_id[graph.papers["p5"]].reasons
    )
    assert any(
        reason.type == "vector_similarity" for reason in related_by_id[graph.papers["p8"]].reasons
    )
    assert any(reason.type == "co_citation" for reason in related_by_id[graph.papers["p4"]].reasons)
    assert any(reason.type == "claim_link" for reason in related_by_id[graph.papers["p4"]].reasons)
    assert page.items == tuple(sorted(page.items, key=lambda item: (-item.score, item.paper_id)))
    paged = related_service.related(p1, limit=2, offset=1)
    assert paged is not None
    assert paged.total == page.total
    assert [item.paper_id for item in paged.items] == [item.paper_id for item in page.items[1:3]]
    assert _graph_snapshot(client) == snapshot_before_reads

    embedding_service = EmbeddingService(
        registry=graph.registry,
        providers=EmbeddingProviders({}),
        store=Neo4jVectorStore(client),
    )
    with TestClient(
        create_app(
            settings=graph.settings,
            embedding_service=embedding_service,
        ),
        raise_server_exceptions=False,
    ) as api_client:
        snapshot_before_http = _graph_snapshot(client)
        response = api_client.get(f"/api/v1/papers/{p1}/related")
        repeated = api_client.get(f"/api/v1/papers/{p1}/related")
        missing = api_client.get("/api/v1/papers/missing-id/related")
        snapshot_after_http = _graph_snapshot(client)

    assert response.status_code == 200
    assert response.json() == repeated.json()
    body = response.json()
    assert body["limit"] == 10
    assert body["offset"] == 0
    assert body["total"] == page.total
    assert [item["id"] for item in body["items"]] == [item.paper_id for item in page.items]
    assert all(item["reasons"] for item in body["items"])
    assert missing.status_code == 404
    assert missing.json() == {
        "error": {
            "code": "not_found",
            "message": "Paper not found",
            "details": {"id": "missing-id"},
        }
    }
    assert snapshot_after_http == snapshot_before_http
