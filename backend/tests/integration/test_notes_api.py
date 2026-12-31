import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.schema import LOCAL_USER_ID, apply_schema
from app.main import create_app

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class NoteApiContext:
    client: TestClient
    neo4j_client: Neo4jClient
    paper_id: str
    cited_paper_id: str
    other_paper_id: str
    section_id: str
    figure_id: str


@pytest.fixture
def context(neo4j_client: Neo4jClient, neo4j_settings: Settings) -> Iterator[NoteApiContext]:
    apply_schema(neo4j_client)
    papers = PapersRepository(neo4j_client)
    paper = papers.upsert(PaperUpsertInput(title="Parent paper", status="ready")).paper
    cited = papers.upsert(PaperUpsertInput(title="Cited paper", status="ready")).paper
    other = papers.upsert(PaperUpsertInput(title="Other paper", status="ready")).paper
    section_id = str(uuid.uuid4())
    figure_id = str(uuid.uuid4())
    neo4j_client.execute_write(
        "CREATE (:Section {id: $id, title: 'Methods', kind: 'methods', order: 0})",
        {"id": section_id},
    )
    neo4j_client.execute_write(
        "CREATE (:Figure {id: $id, label: 'Fig. 1'})",
        {"id": figure_id},
    )
    with TestClient(create_app(settings=neo4j_settings), raise_server_exceptions=False) as client:
        yield NoteApiContext(
            client=client,
            neo4j_client=neo4j_client,
            paper_id=paper.id,
            cited_paper_id=cited.id,
            other_paper_id=other.id,
            section_id=section_id,
            figure_id=figure_id,
        )


def _post_note(
    context: NoteApiContext,
    *,
    parent: dict[str, str],
    kind: str = "note",
    title: str = "Note",
    body: str = "Body",
    citations: list[str] | None = None,
    links: list[dict[str, str]] | None = None,
) -> Any:
    payload: dict[str, Any] = {
        "kind": kind,
        "title": title,
        "body": body,
        "parent": parent,
    }
    if citations is not None:
        payload["citations"] = citations
    if links is not None:
        payload["links"] = links
    return context.client.post("/api/v1/notes", json=payload)


def _assert_note_graph_invariants(context: NoteApiContext, note_id: str) -> None:
    rows = context.neo4j_client.query(
        "MATCH (n:Note {id: $id}) "
        "OPTIONAL MATCH (n)-[r:PART_OF]->(:Paper|Section|Figure|Note) "
        "OPTIONAL MATCH (u:User)-[w:WROTE]->(n) "
        "RETURN count(DISTINCT r) AS parents, count(DISTINCT w) AS authors, "
        "collect(DISTINCT u.id) AS author_ids",
        {"id": note_id},
    )
    assert rows[0]["parents"] == 1
    assert rows[0]["authors"] == 1
    assert rows[0]["author_ids"] == [LOCAL_USER_ID]


def test_notes_api_crud_reparent_list_and_delete_policy(context: NoteApiContext) -> None:
    client = context.client
    note_paper = _post_note(
        context,
        parent={"type": "paper", "id": context.paper_id},
        kind="claim",
        title="Claim on paper",
        body="**Claim** body",
        citations=[context.cited_paper_id, context.cited_paper_id],
    )
    assert note_paper.status_code == 201
    note_a = note_paper.json()
    note_a_id = note_a["id"]
    assert note_a["kind"] == "claim"
    assert note_a["parent"] == {"type": "paper", "id": context.paper_id}
    assert note_a["citations"] == [context.cited_paper_id]
    assert note_a["links"] == []
    assert note_a["created_at"] == note_a["updated_at"]
    _assert_note_graph_invariants(context, note_a_id)

    note_section = _post_note(
        context,
        parent={"type": "section", "id": context.section_id},
        kind="annotation",
        title="Annotation on section",
        body="Section annotation",
        links=[{"type": "SUPPORTS", "note_id": note_a_id}],
    )
    assert note_section.status_code == 201
    section_body = note_section.json()
    assert section_body["parent"] == {"type": "section", "id": context.section_id}
    assert section_body["links"] == [{"type": "SUPPORTS", "note_id": note_a_id}]
    _assert_note_graph_invariants(context, section_body["id"])

    note_figure = _post_note(
        context,
        parent={"type": "figure", "id": context.figure_id},
        kind="annotation",
        title="Annotation on figure",
        body="Figure annotation",
    )
    assert note_figure.status_code == 201
    figure_body = note_figure.json()
    assert figure_body["parent"] == {"type": "figure", "id": context.figure_id}
    _assert_note_graph_invariants(context, figure_body["id"])

    note_note = _post_note(
        context,
        parent={"type": "note", "id": note_a_id},
        kind="note",
        title="Subnote",
        body="Subnote body",
    )
    assert note_note.status_code == 201
    subnote_body = note_note.json()
    assert subnote_body["parent"] == {"type": "note", "id": note_a_id}
    _assert_note_graph_invariants(context, subnote_body["id"])

    for parent_param, expected_ids in (
        (f"paper:{context.paper_id}", {note_a_id}),
        (f"section:{context.section_id}", {section_body["id"]}),
        (f"figure:{context.figure_id}", {figure_body["id"]}),
        (f"note:{note_a_id}", {subnote_body["id"]}),
    ):
        listed = client.get("/api/v1/notes", params={"parent": parent_param})
        assert listed.status_code == 200
        list_body = listed.json()
        assert list_body["limit"] == 20
        assert list_body["offset"] == 0
        assert list_body["total"] == 1
        assert {item["id"] for item in list_body["items"]} == expected_ids

    detail = client.get(f"/api/v1/notes/{note_a_id}")
    assert detail.status_code == 200
    assert detail.json() == note_a

    patched = client.patch(
        f"/api/v1/notes/{note_a_id}",
        json={
            "kind": "summary",
            "title": "Updated claim",
            "body": "Updated body",
            "parent": {"type": "section", "id": context.section_id},
            "citations": [context.other_paper_id],
            "links": [{"type": "RELATED_TO", "note_id": section_body["id"]}],
        },
    )
    assert patched.status_code == 200
    patched_body = patched.json()
    assert patched_body["kind"] == "summary"
    assert patched_body["title"] == "Updated claim"
    assert patched_body["body"] == "Updated body"
    assert patched_body["parent"] == {"type": "section", "id": context.section_id}
    assert patched_body["citations"] == [context.other_paper_id]
    assert patched_body["links"] == [{"type": "RELATED_TO", "note_id": section_body["id"]}]
    assert patched_body["created_at"] == note_a["created_at"]
    assert patched_body["updated_at"] != note_a["updated_at"]
    _assert_note_graph_invariants(context, note_a_id)

    cites = context.neo4j_client.query(
        "MATCH (:Note {id: $id})-[r:CITES]->(p:Paper) RETURN collect([p.id, r.source]) AS cites",
        {"id": note_a_id},
    )[0]["cites"]
    assert cites == [[context.other_paper_id, "manual"]]

    paper_list = client.get("/api/v1/notes", params={"parent": f"paper:{context.paper_id}"})
    assert paper_list.status_code == 200
    assert paper_list.json()["total"] == 0
    section_list = client.get("/api/v1/notes", params={"parent": f"section:{context.section_id}"})
    assert section_list.status_code == 200
    assert section_list.json()["total"] == 2
    assert {item["id"] for item in section_list.json()["items"]} == {
        note_a_id,
        section_body["id"],
    }
    note_parent_list = client.get("/api/v1/notes", params={"parent": f"note:{note_a_id}"})
    assert note_parent_list.json()["total"] == 1

    deleted_figure = client.delete(f"/api/v1/notes/{figure_body['id']}")
    assert deleted_figure.status_code == 204
    assert client.get(f"/api/v1/notes/{figure_body['id']}").status_code == 404
    figure_list = client.get("/api/v1/notes", params={"parent": f"figure:{context.figure_id}"})
    assert figure_list.json()["total"] == 0

    blocked = client.delete(f"/api/v1/notes/{note_a_id}")
    assert blocked.status_code == 409
    blocked_body = blocked.json()
    assert blocked_body["error"]["code"] == "note_has_children"
    assert blocked_body["error"]["details"] == {
        "id": note_a_id,
        "child_ids": [subnote_body["id"]],
    }
    assert client.get(f"/api/v1/notes/{note_a_id}").status_code == 200

    assert client.delete(f"/api/v1/notes/{subnote_body['id']}").status_code == 204
    assert client.delete(f"/api/v1/notes/{note_a_id}").status_code == 204
    assert client.get(f"/api/v1/notes/{note_a_id}").status_code == 404


def test_notes_api_error_envelopes_validation_targets_cycles_and_self_refs(
    context: NoteApiContext,
) -> None:
    client = context.client
    base = _post_note(
        context,
        parent={"type": "paper", "id": context.paper_id},
        title="Base",
    )
    assert base.status_code == 201
    base_id = base.json()["id"]
    child = _post_note(
        context,
        parent={"type": "note", "id": base_id},
        title="Child",
    )
    assert child.status_code == 201
    child_id = child.json()["id"]

    for method, url, payload in (
        ("get", "/api/v1/notes/missing", None),
        ("patch", "/api/v1/notes/missing", {"title": "New"}),
        ("delete", "/api/v1/notes/missing", None),
    ):
        response = (
            getattr(client, method)(url, json=payload)
            if payload is not None
            else getattr(client, method)(url)
        )
        assert response.status_code == 404
        assert response.json() == {
            "error": {
                "code": "not_found",
                "message": "Note not found",
                "details": {"id": "missing"},
            }
        }

    missing_parent = _post_note(
        context,
        parent={"type": "paper", "id": "missing-paper"},
    )
    assert missing_parent.status_code == 404
    assert missing_parent.json()["error"]["code"] == "not_found"
    assert missing_parent.json()["error"]["details"] == {
        "target": "parent",
        "id": "missing-paper",
        "type": "paper",
    }

    missing_citation = _post_note(
        context,
        parent={"type": "paper", "id": context.paper_id},
        citations=["missing-paper"],
    )
    assert missing_citation.status_code == 404
    assert missing_citation.json()["error"]["details"] == {
        "target": "citation",
        "id": "missing-paper",
        "missing_ids": ["missing-paper"],
    }

    missing_link = _post_note(
        context,
        parent={"type": "paper", "id": context.paper_id},
        links=[{"type": "REFINES", "note_id": "missing-note"}],
    )
    assert missing_link.status_code == 404
    assert missing_link.json()["error"]["details"]["target"] == "linked_note"

    for payload in (
        {
            "kind": "bogus",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": context.paper_id},
        },
        {
            "kind": "note",
            "title": "T",
            "body": "B",
            "parent": {"type": "author", "id": context.paper_id},
        },
        {
            "kind": "note",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": context.paper_id},
            "links": [{"type": "supports", "note_id": base_id}],
        },
        {
            "kind": "note",
            "title": "   ",
            "body": "B",
            "parent": {"type": "paper", "id": context.paper_id},
        },
    ):
        response = client.post("/api/v1/notes", json=payload)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"

    invalid_query = client.get("/api/v1/notes", params={"parent": "paper:a:b"})
    assert invalid_query.status_code == 422
    assert invalid_query.json()["error"]["code"] == "validation_error"

    missing_list_parent = client.get("/api/v1/notes", params={"parent": "paper:missing-paper"})
    assert missing_list_parent.status_code == 404
    assert missing_list_parent.json()["error"]["code"] == "not_found"

    self_parent = client.patch(
        f"/api/v1/notes/{base_id}",
        json={"parent": {"type": "note", "id": base_id}},
    )
    assert self_parent.status_code == 422
    assert self_parent.json()["error"]["code"] == "validation_error"
    assert self_parent.json()["error"]["details"] == {
        "id": base_id,
        "reason": "self_parent",
    }

    self_link = client.patch(
        f"/api/v1/notes/{base_id}",
        json={"links": [{"type": "RELATED_TO", "note_id": base_id}]},
    )
    assert self_link.status_code == 422
    assert self_link.json()["error"]["code"] == "validation_error"
    assert self_link.json()["error"]["details"] == {
        "id": base_id,
        "reason": "self_link",
    }

    cycle = client.patch(
        f"/api/v1/notes/{base_id}",
        json={"parent": {"type": "note", "id": child_id}},
    )
    assert cycle.status_code == 409
    cycle_body = cycle.json()
    assert cycle_body["error"]["code"] == "note_hierarchy_cycle"
    assert cycle_body["error"]["details"] == {"id": base_id, "parent_id": child_id}

    base_detail = client.get(f"/api/v1/notes/{base_id}")
    assert base_detail.status_code == 200
    assert base_detail.json()["parent"] == {"type": "paper", "id": context.paper_id}
    _assert_note_graph_invariants(context, base_id)
    _assert_note_graph_invariants(context, child_id)
