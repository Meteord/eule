import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

import pytest

from app.graph.driver import Neo4jClient
from app.graph.notes import (
    NoteCreateInput,
    NoteHasChildrenError,
    NoteHierarchyCycleError,
    NoteKind,
    NoteLink,
    NoteLinkType,
    NoteParent,
    NoteRecord,
    NotesRepository,
    NoteTargetNotFoundError,
    NoteUpdateInput,
    NoteValidationError,
)
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.schema import LOCAL_USER_ID, apply_schema

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Parents:
    paper_id: str
    cited_paper_id: str
    other_paper_id: str
    section_id: str
    figure_id: str


@pytest.fixture
def repository(neo4j_client: Neo4jClient) -> NotesRepository:
    apply_schema(neo4j_client)
    return NotesRepository(neo4j_client)


@pytest.fixture
def parents(neo4j_client: Neo4jClient, repository: NotesRepository) -> Parents:
    papers = PapersRepository(neo4j_client)
    paper = papers.upsert(PaperUpsertInput(title="Parent paper")).paper
    cited = papers.upsert(PaperUpsertInput(title="Cited paper")).paper
    other = papers.upsert(PaperUpsertInput(title="Other paper")).paper
    section_id = str(uuid.uuid4())
    figure_id = str(uuid.uuid4())
    neo4j_client.execute_write(
        "CREATE (s:Section {id: $id, title: 'Methods', kind: 'methods', order: 0})",
        {"id": section_id},
    )
    neo4j_client.execute_write(
        "CREATE (f:Figure {id: $id, label: 'Fig. 1'})",
        {"id": figure_id},
    )
    return Parents(
        paper_id=paper.id,
        cited_paper_id=cited.id,
        other_paper_id=other.id,
        section_id=section_id,
        figure_id=figure_id,
    )


def _create(
    repository: NotesRepository,
    parent: NoteParent,
    *,
    kind: NoteKind = "note",
    title: str = "Note title",
    body: str = "Note body",
    citations: tuple[str, ...] = (),
    links: tuple[NoteLink, ...] = (),
    user_id: str = LOCAL_USER_ID,
) -> NoteRecord:
    return repository.create(
        NoteCreateInput(
            kind=kind,
            title=title,
            body=body,
            parent=parent,
            citations=citations,
            links=links,
        ),
        user_id=user_id,
    )


@pytest.mark.parametrize("parent_kind", ["paper", "section", "figure", "note"])
def test_create_note_for_all_parent_types(
    neo4j_client: Neo4jClient,
    repository: NotesRepository,
    parents: Parents,
    parent_kind: str,
) -> None:
    expected_label = parent_kind.capitalize()
    if parent_kind == "paper":
        parent = NoteParent(type="paper", id=parents.paper_id)
    elif parent_kind == "section":
        parent = NoteParent(type="section", id=parents.section_id)
    elif parent_kind == "figure":
        parent = NoteParent(type="figure", id=parents.figure_id)
    else:
        parent_note = _create(
            repository,
            NoteParent(type="paper", id=parents.paper_id),
            title="Parent note",
        )
        parent = NoteParent(type="note", id=parent_note.id)

    note = _create(
        repository,
        parent,
        kind="claim",
        title="A claim",
        body="**Markdown** claim",
    )

    assert str(uuid.UUID(note.id)) == note.id
    assert note.kind == "claim"
    assert note.title == "A claim"
    assert note.body == "**Markdown** claim"
    assert note.parent == parent
    assert note.author_id == LOCAL_USER_ID
    assert note.citations == ()
    assert note.links == ()
    assert note.created_at == note.updated_at
    datetime.fromisoformat(note.created_at)
    assert repository.get(note.id) == note

    parent_rows = neo4j_client.query(
        "MATCH (n:Note {id: $id})-[r:PART_OF]->(p) "
        "RETURN count(r) AS count, collect(DISTINCT p.id) AS parent_ids, "
        "collect(DISTINCT labels(p)) AS labels",
        {"id": note.id},
    )
    assert parent_rows[0]["count"] == 1
    assert parent_rows[0]["parent_ids"] == [parent.id]
    assert parent_rows[0]["labels"] == [[expected_label]]

    author_rows = neo4j_client.query(
        "MATCH (u:User {id: $user_id})-[r:WROTE]->(n:Note {id: $note_id}) RETURN count(r) AS count",
        {"user_id": LOCAL_USER_ID, "note_id": note.id},
    )
    assert author_rows[0]["count"] == 1


def test_create_note_uses_passed_user_id_and_does_not_hardcode_local(
    neo4j_client: Neo4jClient, repository: NotesRepository, parents: Parents
) -> None:
    custom_user_id = str(uuid.uuid4())
    neo4j_client.execute_write(
        "CREATE (:User {id: $id, name: 'other', created_at: $created_at})",
        {"id": custom_user_id, "created_at": "2026-01-01T00:00:00+00:00"},
    )

    note = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        user_id=custom_user_id,
    )

    assert note.author_id == custom_user_id
    custom_rows = neo4j_client.query(
        "MATCH (u:User {id: $user_id})-[r:WROTE]->(n:Note {id: $note_id}) RETURN count(r) AS count",
        {"user_id": custom_user_id, "note_id": note.id},
    )
    local_rows = neo4j_client.query(
        "MATCH (u:User {id: $user_id})-[r:WROTE]->(n:Note {id: $note_id}) RETURN count(r) AS count",
        {"user_id": LOCAL_USER_ID, "note_id": note.id},
    )
    assert custom_rows[0]["count"] == 1
    assert local_rows[0]["count"] == 0

    with pytest.raises(NoteTargetNotFoundError) as exc_info:
        _create(
            repository,
            NoteParent(type="paper", id=parents.paper_id),
            user_id="missing-user",
        )
    assert exc_info.value.target == "user"
    with pytest.raises(NoteValidationError):
        _create(
            repository,
            NoteParent(type="paper", id=parents.paper_id),
            user_id="   ",
        )


def test_create_note_round_trips_direct_citations_and_typed_links(
    neo4j_client: Neo4jClient, repository: NotesRepository, parents: Parents
) -> None:
    target = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        title="Link target",
    )
    links = (
        NoteLink(type="SUPPORTS", note_id=target.id),
        NoteLink(type="SUPPORTS", note_id=target.id),
        NoteLink(type="CONTRADICTS", note_id=target.id),
        NoteLink(type="REFINES", note_id=target.id),
        NoteLink(type="RELATED_TO", note_id=target.id),
    )
    note = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        citations=(
            parents.cited_paper_id,
            parents.cited_paper_id,
            parents.other_paper_id,
        ),
        links=links,
    )

    assert note.citations == tuple(sorted([parents.cited_paper_id, parents.other_paper_id]))
    assert note.links == tuple(sorted(set(links), key=lambda link: (link.type, link.note_id)))
    assert repository.get(note.id) == note

    edges = neo4j_client.query(
        "MATCH (n:Note {id: $id})-[r]->(t) "
        "RETURN type(r) AS type, t.id AS target, properties(r) AS properties",
        {"id": note.id},
    )
    cites = [row for row in edges if row["type"] == "CITES"]
    assert len(cites) == 2
    assert {row["target"] for row in cites} == {
        parents.cited_paper_id,
        parents.other_paper_id,
    }
    assert all(row["properties"] == {"source": "manual"} for row in cites)

    typed = {
        (row["type"], row["target"])
        for row in edges
        if row["type"] in {"SUPPORTS", "CONTRADICTS", "REFINES", "RELATED_TO"}
    }
    assert typed == {
        ("SUPPORTS", target.id),
        ("CONTRADICTS", target.id),
        ("REFINES", target.id),
        ("RELATED_TO", target.id),
    }
    reverse = neo4j_client.query(
        "MATCH (t:Note {id: $target})-[r:SUPPORTS|CONTRADICTS|REFINES|RELATED_TO]->"
        "(n:Note {id: $node}) RETURN count(r) AS count",
        {"target": target.id, "node": note.id},
    )
    assert reverse[0]["count"] == 0


def test_create_note_missing_targets_raise_and_roll_back(
    neo4j_client: Neo4jClient, repository: NotesRepository, parents: Parents
) -> None:
    linked = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        title="Existing",
    )
    before = neo4j_client.query("MATCH (n:Note) RETURN count(n) AS count")[0]["count"]

    cases = [
        (
            NoteCreateInput(
                kind="note",
                title="Missing parent",
                body="",
                parent=NoteParent(type="paper", id="missing-paper"),
            ),
            "parent",
        ),
        (
            NoteCreateInput(
                kind="note",
                title="Wrong parent label",
                body="",
                parent=NoteParent(type="section", id=parents.paper_id),
            ),
            "parent",
        ),
        (
            NoteCreateInput(
                kind="note",
                title="Missing citation",
                body="",
                parent=NoteParent(type="paper", id=parents.paper_id),
                citations=("missing-paper",),
            ),
            "citation",
        ),
        (
            NoteCreateInput(
                kind="note",
                title="Missing linked note",
                body="",
                parent=NoteParent(type="paper", id=parents.paper_id),
                links=(NoteLink(type="RELATED_TO", note_id="missing-note"),),
            ),
            "linked_note",
        ),
    ]
    for data, expected_target in cases:
        with pytest.raises(NoteTargetNotFoundError) as exc_info:
            repository.create(data, user_id=LOCAL_USER_ID)
        assert exc_info.value.target == expected_target

    assert neo4j_client.query("MATCH (n:Note) RETURN count(n) AS count")[0]["count"] == before
    assert repository.get(linked.id) == linked


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"kind": "bogus"}, "Unknown note kind"),
        ({"title": "   "}, "title must not be blank"),
        ({"parent": NoteParent(type=cast(Any, "author"), id="p")}, "Unknown parent type"),
        (
            {"links": (NoteLink(type=cast(NoteLinkType, "INVALID"), note_id="n"),)},
            "Unknown note link type",
        ),
    ],
)
def test_create_note_rejects_invalid_inputs(
    repository: NotesRepository,
    parents: Parents,
    overrides: dict[str, Any],
    message: str,
) -> None:
    data = {
        "kind": "note",
        "title": "Title",
        "body": "Body",
        "parent": NoteParent(type="paper", id=parents.paper_id),
        "citations": (),
        "links": (),
    }
    data.update(overrides)
    with pytest.raises(NoteValidationError, match=message):
        repository.create(NoteCreateInput(**data), user_id=LOCAL_USER_ID)


def test_patch_updates_fields_timestamps_and_missing_returns_none(
    repository: NotesRepository, parents: Parents
) -> None:
    created = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        kind="note",
        title="Original title",
        body="Original body",
    )

    updated = repository.update(
        created.id,
        NoteUpdateInput(kind="summary", title="New title", body="New body"),
    )
    assert updated is not None
    assert updated.id == created.id
    assert updated.kind == "summary"
    assert updated.title == "New title"
    assert updated.body == "New body"
    assert updated.created_at == created.created_at
    assert datetime.fromisoformat(updated.updated_at) >= datetime.fromisoformat(created.created_at)
    assert updated.updated_at != created.updated_at
    assert repository.get(created.id) == updated

    noop = repository.update(created.id, NoteUpdateInput())
    assert noop == updated

    body_only = repository.update(created.id, NoteUpdateInput(body="Body only"))
    assert body_only is not None
    assert body_only.kind == "summary"
    assert body_only.title == "New title"
    assert body_only.body == "Body only"
    assert repository.update("missing-id", NoteUpdateInput(title="New")) is None

    with pytest.raises(NoteValidationError):
        repository.update(created.id, NoteUpdateInput(title="  "))
    with pytest.raises(NoteValidationError):
        repository.update(created.id, NoteUpdateInput(kind=cast(NoteKind, "bogus")))
    with pytest.raises(NoteValidationError):
        repository.update(
            created.id,
            NoteUpdateInput(links=(NoteLink(type=cast(NoteLinkType, "NOPE"), note_id=created.id),)),
        )
    assert repository.get(created.id) == body_only


def test_patch_reparents_explicitly_and_keeps_single_parent(
    neo4j_client: Neo4jClient, repository: NotesRepository, parents: Parents
) -> None:
    parent_note = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        title="Parent note",
    )
    note = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        title="Movable note",
    )

    for parent, expected in (
        (NoteParent(type="section", id=parents.section_id), "Section"),
        (NoteParent(type="figure", id=parents.figure_id), "Figure"),
        (NoteParent(type="note", id=parent_note.id), "Note"),
        (NoteParent(type="paper", id=parents.paper_id), "Paper"),
        (NoteParent(type="paper", id=parents.paper_id), "Paper"),
    ):
        updated = repository.update(note.id, NoteUpdateInput(parent=parent))
        assert updated is not None
        assert updated.parent == parent
        rows = neo4j_client.query(
            "MATCH (n:Note {id: $id})-[r:PART_OF]->(p) "
            "RETURN count(r) AS count, collect(DISTINCT p.id) AS ids, "
            "collect(DISTINCT labels(p)) AS labels",
            {"id": note.id},
        )
        assert rows[0]["count"] == 1
        assert rows[0]["ids"] == [parent.id]
        assert rows[0]["labels"] == [[expected]]
        assert repository.get(note.id) == updated


def test_reparent_rejects_cycles_and_self_parent(
    neo4j_client: Neo4jClient, repository: NotesRepository, parents: Parents
) -> None:
    a = _create(repository, NoteParent(type="paper", id=parents.paper_id), title="A")
    b = _create(repository, NoteParent(type="note", id=a.id), title="B")
    c = _create(repository, NoteParent(type="note", id=b.id), title="C")
    d = _create(repository, NoteParent(type="note", id=c.id), title="D")

    with pytest.raises(NoteHierarchyCycleError) as exc_info:
        repository.update(a.id, NoteUpdateInput(parent=NoteParent(type="note", id=b.id)))
    assert exc_info.value.details == {"id": a.id, "parent_id": b.id}

    with pytest.raises(NoteHierarchyCycleError):
        repository.update(a.id, NoteUpdateInput(parent=NoteParent(type="note", id=c.id)))
    with pytest.raises(NoteHierarchyCycleError):
        repository.update(a.id, NoteUpdateInput(parent=NoteParent(type="note", id=d.id)))
    with pytest.raises(NoteValidationError, match="own parent"):
        repository.update(a.id, NoteUpdateInput(parent=NoteParent(type="note", id=a.id)))

    fetched_a = repository.get(a.id)
    fetched_b = repository.get(b.id)
    fetched_c = repository.get(c.id)
    fetched_d = repository.get(d.id)
    assert fetched_a is not None and fetched_a.parent == NoteParent(
        type="paper", id=parents.paper_id
    )
    assert fetched_b is not None and fetched_b.parent == NoteParent(type="note", id=a.id)
    assert fetched_c is not None and fetched_c.parent == NoteParent(type="note", id=b.id)
    assert fetched_d is not None and fetched_d.parent == NoteParent(type="note", id=c.id)
    rows = neo4j_client.query(
        "MATCH (a:Note {id: $a}), (b:Note {id: $b}) "
        "RETURN EXISTS { MATCH (b)-[:PART_OF]->(a) } AS b_under_a",
        {"a": a.id, "b": b.id},
    )
    assert rows[0]["b_under_a"] is True


def test_typed_links_replace_reject_self_and_missing_targets(
    neo4j_client: Neo4jClient, repository: NotesRepository, parents: Parents
) -> None:
    a = _create(repository, NoteParent(type="paper", id=parents.paper_id), title="A")
    b = _create(repository, NoteParent(type="paper", id=parents.paper_id), title="B")
    c = _create(repository, NoteParent(type="paper", id=parents.paper_id), title="C")

    updated = repository.update(
        a.id,
        NoteUpdateInput(
            links=(
                NoteLink(type="SUPPORTS", note_id=b.id),
                NoteLink(type="SUPPORTS", note_id=b.id),
                NoteLink(type="RELATED_TO", note_id=c.id),
            )
        ),
    )
    assert updated is not None
    assert updated.links == (
        NoteLink(type="RELATED_TO", note_id=c.id),
        NoteLink(type="SUPPORTS", note_id=b.id),
    )
    outgoing = neo4j_client.query(
        "MATCH (a:Note {id: $id})-[r:SUPPORTS|CONTRADICTS|REFINES|RELATED_TO]->(t) "
        "RETURN collect([type(r), t.id]) AS links",
        {"id": a.id},
    )[0]["links"]
    assert sorted(outgoing) == sorted([["SUPPORTS", b.id], ["RELATED_TO", c.id]])
    reverse = neo4j_client.query(
        "MATCH (b:Note {id: $b})-[r:SUPPORTS|CONTRADICTS|REFINES|RELATED_TO]->"
        "(a:Note {id: $a}) RETURN count(r) AS count",
        {"a": a.id, "b": b.id},
    )
    assert reverse[0]["count"] == 0

    replaced = repository.update(
        a.id,
        NoteUpdateInput(links=(NoteLink(type="CONTRADICTS", note_id=b.id),)),
    )
    assert replaced is not None
    assert replaced.links == (NoteLink(type="CONTRADICTS", note_id=b.id),)
    outgoing_after = neo4j_client.query(
        "MATCH (a:Note {id: $id})-[r:SUPPORTS|CONTRADICTS|REFINES|RELATED_TO]->(t) "
        "RETURN collect([type(r), t.id]) AS links",
        {"id": a.id},
    )[0]["links"]
    assert outgoing_after == [["CONTRADICTS", b.id]]

    with pytest.raises(NoteValidationError, match="link to itself"):
        repository.update(a.id, NoteUpdateInput(links=(NoteLink(type="RELATED_TO", note_id=a.id),)))
    with pytest.raises(NoteTargetNotFoundError) as exc_info:
        repository.update(
            a.id, NoteUpdateInput(links=(NoteLink(type="REFINES", note_id=parents.paper_id),))
        )
    assert exc_info.value.target == "linked_note"

    cleared = repository.update(a.id, NoteUpdateInput(links=()))
    assert cleared is not None
    assert cleared.links == ()
    fetched_a = repository.get(a.id)
    assert fetched_a is not None and fetched_a.links == ()


def test_citations_replace_remove_and_validate(
    neo4j_client: Neo4jClient, repository: NotesRepository, parents: Parents
) -> None:
    note = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        citations=(parents.cited_paper_id, parents.other_paper_id),
    )
    assert note.citations == tuple(sorted([parents.cited_paper_id, parents.other_paper_id]))

    replaced = repository.update(
        note.id,
        NoteUpdateInput(citations=(parents.cited_paper_id,)),
    )
    assert replaced is not None
    assert replaced.citations == (parents.cited_paper_id,)
    edges = neo4j_client.query(
        "MATCH (n:Note {id: $id})-[r:CITES]->(p:Paper) RETURN collect([p.id, r.source]) AS edges",
        {"id": note.id},
    )[0]["edges"]
    assert edges == [[parents.cited_paper_id, "manual"]]

    with pytest.raises(NoteTargetNotFoundError) as exc_info:
        repository.update(note.id, NoteUpdateInput(citations=("missing-paper",)))
    assert exc_info.value.target == "citation"
    unchanged = repository.get(note.id)
    assert unchanged is not None and unchanged.citations == (parents.cited_paper_id,)

    removed = repository.update(note.id, NoteUpdateInput(citations=()))
    assert removed is not None
    assert removed.citations == ()
    count = neo4j_client.query(
        "MATCH (:Note {id: $id})-[r:CITES]->(:Paper) RETURN count(r) AS count",
        {"id": note.id},
    )[0]["count"]
    assert count == 0


def test_list_by_parent_paginates_and_returns_direct_children_only(
    repository: NotesRepository, parents: Parents
) -> None:
    paper_parent = NoteParent(type="paper", id=parents.paper_id)
    section_parent = NoteParent(type="section", id=parents.section_id)
    figure_parent = NoteParent(type="figure", id=parents.figure_id)
    paper_notes = [
        _create(repository, paper_parent, title=f"Paper note {index}") for index in range(3)
    ]
    section_note = _create(repository, section_parent, title="Section note")
    child_note = _create(
        repository,
        NoteParent(type="note", id=paper_notes[0].id),
        title="Child note",
    )

    first_page = repository.list_by_parent(paper_parent, limit=2, offset=0)
    second_page = repository.list_by_parent(paper_parent, limit=2, offset=2)
    beyond = repository.list_by_parent(paper_parent, limit=2, offset=10)
    assert first_page.total == second_page.total == 3
    assert first_page.limit == 2
    assert first_page.offset == 0
    assert len(first_page.items) == 2
    assert len(second_page.items) == 1
    assert beyond.items == ()
    assert {item.id for item in first_page.items}.isdisjoint(
        {item.id for item in second_page.items}
    )
    listed_paper_ids = {item.id for item in (*first_page.items, *second_page.items)}
    assert listed_paper_ids == {note.id for note in paper_notes}
    assert child_note.id not in listed_paper_ids

    listed_section = repository.list_by_parent(section_parent)
    assert listed_section.total == 1
    assert listed_section.items[0].id == section_note.id
    assert repository.list_by_parent(figure_parent).total == 0
    listed_note = repository.list_by_parent(NoteParent(type="note", id=paper_notes[0].id))
    assert listed_note.total == 1
    assert listed_note.items[0].id == child_note.id

    with pytest.raises(NoteTargetNotFoundError) as exc_info:
        repository.list_by_parent(NoteParent(type="paper", id="missing-parent"))
    assert exc_info.value.target == "parent"
    with pytest.raises(NoteTargetNotFoundError):
        repository.list_by_parent(NoteParent(type="section", id=parents.paper_id))
    with pytest.raises(ValueError):
        repository.list_by_parent(paper_parent, limit=0)
    with pytest.raises(ValueError):
        repository.list_by_parent(paper_parent, limit=101)
    with pytest.raises(ValueError):
        repository.list_by_parent(paper_parent, offset=-1)


def test_delete_policy_rejects_parents_and_cleans_up_leaf_relationships(
    neo4j_client: Neo4jClient, repository: NotesRepository, parents: Parents
) -> None:
    parent = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        citations=(parents.cited_paper_id,),
    )
    child_a = _create(
        repository,
        NoteParent(type="note", id=parent.id),
        title="Child A",
    )
    child_b = _create(
        repository,
        NoteParent(type="note", id=parent.id),
        title="Child B",
    )
    link_source = _create(repository, NoteParent(type="paper", id=parents.paper_id))
    repository.update(
        link_source.id,
        NoteUpdateInput(links=(NoteLink(type="SUPPORTS", note_id=child_a.id),)),
    )

    with pytest.raises(NoteHasChildrenError) as exc_info:
        repository.delete(parent.id)
    assert exc_info.value.child_ids == tuple(sorted([child_a.id, child_b.id]))
    assert repository.get(parent.id) is not None
    assert repository.get(child_a.id) is not None

    assert repository.delete(child_a.id) is True
    assert repository.get(child_a.id) is None
    leftover = neo4j_client.query(
        "MATCH ()-[r]->() WHERE (startNode(r).id = $id OR endNode(r).id = $id) "
        "RETURN count(r) AS count",
        {"id": child_a.id},
    )[0]["count"]
    assert leftover == 0
    source_after = repository.get(link_source.id)
    assert source_after is not None and source_after.links == ()

    with pytest.raises(NoteHasChildrenError):
        repository.delete(parent.id)
    assert repository.delete(child_b.id) is True
    assert repository.delete(parent.id) is True
    assert repository.get(parent.id) is None
    assert repository.delete("missing-id") is False

    # Deleting a note that only has incoming typed links leaves the other note intact.
    source = _create(repository, NoteParent(type="paper", id=parents.paper_id), title="Source")
    target = _create(repository, NoteParent(type="paper", id=parents.paper_id), title="Target")
    repository.update(
        source.id,
        NoteUpdateInput(links=(NoteLink(type="RELATED_TO", note_id=target.id),)),
    )
    assert repository.delete(target.id) is True
    source_after = repository.get(source.id)
    assert source_after is not None and source_after.links == ()


def test_get_and_update_missing_notes_return_none(repository: NotesRepository) -> None:
    assert repository.get("missing-id") is None
    assert repository.update("missing-id", NoteUpdateInput(title="New")) is None


def test_patch_clears_detached_fields_only_on_explicit_reparent(
    neo4j_client: Neo4jClient, repository: NotesRepository, parents: Parents
) -> None:
    note = _create(
        repository,
        NoteParent(type="paper", id=parents.paper_id),
        title="Detached note",
    )
    neo4j_client.execute_write(
        "MATCH (n:Note {id: $id}) "
        "SET n.detached_from_type = 'section', "
        "n.detached_from_id = $section_id, "
        "n.detached_from_label = 'Old section', "
        "n.detached_from_snapshot = 'methods: Old section'",
        {"id": note.id, "section_id": parents.section_id},
    )
    detached = repository.get(note.id)
    assert detached is not None
    assert detached.detached_from_type == "section"
    assert detached.detached_from_id == parents.section_id
    assert detached.detached_from_label == "Old section"
    assert detached.detached_from_snapshot == "methods: Old section"

    title_only = repository.update(note.id, NoteUpdateInput(title="Updated title"))
    assert title_only is not None
    assert title_only.title == "Updated title"
    assert title_only.detached_from_type == "section"
    assert title_only.detached_from_id == parents.section_id
    assert title_only.detached_from_label == "Old section"
    assert title_only.detached_from_snapshot == "methods: Old section"

    reparented = repository.update(
        note.id,
        NoteUpdateInput(parent=NoteParent(type="section", id=parents.section_id)),
    )
    assert reparented is not None
    assert reparented.parent == NoteParent(type="section", id=parents.section_id)
    assert reparented.detached_from_type is None
    assert reparented.detached_from_id is None
    assert reparented.detached_from_label is None
    assert reparented.detached_from_snapshot is None
    keys = neo4j_client.query(
        "MATCH (n:Note {id: $id}) RETURN keys(n) AS keys",
        {"id": note.id},
    )[0]["keys"]
    assert not any(str(key).startswith("detached_from_") for key in keys)
