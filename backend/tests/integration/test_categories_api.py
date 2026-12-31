from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.graph.driver import Neo4jClient
from app.graph.notes import NoteCreateInput, NoteParent, NotesRepository
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.schema import LOCAL_USER_ID, apply_schema
from app.main import create_app

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class CategoryApiContext:
    client: TestClient
    neo4j_client: Neo4jClient
    paper_id: str
    other_paper_id: str
    note_id: str


@pytest.fixture
def context(neo4j_client: Neo4jClient, neo4j_settings: Settings) -> Iterator[CategoryApiContext]:
    apply_schema(neo4j_client)
    papers = PapersRepository(neo4j_client)
    notes = NotesRepository(neo4j_client)
    paper = papers.upsert(PaperUpsertInput(title="Paper", status="ready")).paper
    other_paper = papers.upsert(PaperUpsertInput(title="Other", status="ready")).paper
    note = notes.create(
        NoteCreateInput(
            kind="note",
            title="Note",
            body="Body",
            parent=NoteParent(type="paper", id=paper.id),
        ),
        user_id=LOCAL_USER_ID,
    )
    with TestClient(create_app(settings=neo4j_settings), raise_server_exceptions=False) as client:
        yield CategoryApiContext(
            client=client,
            neo4j_client=neo4j_client,
            paper_id=paper.id,
            other_paper_id=other_paper.id,
            note_id=note.id,
        )


def _create_category(
    context: CategoryApiContext,
    name: str,
    *,
    description: str | None = None,
    parent_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"name": name}
    if description is not None:
        payload["description"] = description
    if parent_id is not None:
        payload["parent_id"] = parent_id
    response = context.client.post("/api/v1/categories", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_categories_membership_filter_tree_and_delete_policy(
    context: CategoryApiContext,
) -> None:
    client = context.client
    root = _create_category(context, "Machine learning", description="ML")
    child = _create_category(context, "Model training", parent_id=root["id"])
    grandchild = _create_category(context, "Optimizers", parent_id=child["id"])
    sibling = _create_category(context, "Evaluation")
    assert root["parent_id"] is None
    assert child["parent_id"] == root["id"]

    listed = client.get("/api/v1/categories")
    assert listed.status_code == 200
    tree_body = listed.json()
    assert tree_body["total"] == 4
    root_ids = {item["id"] for item in tree_body["items"]}
    assert root_ids == {root["id"], sibling["id"]}
    root_node = next(item for item in tree_body["items"] if item["id"] == root["id"])
    assert root_node["children"][0]["id"] == child["id"]
    assert root_node["children"][0]["children"][0]["id"] == grandchild["id"]

    patched = client.patch(
        f"/api/v1/categories/{child['id']}",
        json={"name": "Training", "description": "Updated"},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Training"
    assert patched.json()["description"] == "Updated"
    cleared = client.patch(
        f"/api/v1/categories/{child['id']}",
        json={"description": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["description"] is None

    self_parent = client.patch(
        f"/api/v1/categories/{root['id']}",
        json={"parent_id": root["id"]},
    )
    assert self_parent.status_code == 422
    assert self_parent.json()["error"]["code"] == "validation_error"
    assert self_parent.json()["error"]["details"] == {
        "id": root["id"],
        "reason": "self_parent",
    }
    cycle = client.patch(
        f"/api/v1/categories/{root['id']}",
        json={"parent_id": grandchild["id"]},
    )
    assert cycle.status_code == 409
    assert cycle.json()["error"]["code"] == "category_hierarchy_cycle"
    assert cycle.json()["error"]["details"] == {
        "id": root["id"],
        "parent_id": grandchild["id"],
    }

    added = client.post(f"/api/v1/papers/{context.paper_id}/categories/{root['id']}")
    added_again = client.post(f"/api/v1/papers/{context.paper_id}/categories/{root['id']}")
    added_child = client.post(f"/api/v1/papers/{context.paper_id}/categories/{child['id']}")
    assert added.status_code == added_again.status_code == added_child.status_code == 204
    paper_detail = client.get(f"/api/v1/papers/{context.paper_id}")
    assert paper_detail.status_code == 200
    assert paper_detail.json()["category_ids"] == sorted([str(root["id"]), str(child["id"])])
    edges = context.neo4j_client.query(
        "MATCH (:Paper {id: $paper})-[r:IN_CATEGORY]->(:Category {id: $category}) "
        "RETURN count(r) AS count",
        {"paper": context.paper_id, "category": root["id"]},
    )
    assert edges[0]["count"] == 1

    other_added = client.post(f"/api/v1/papers/{context.other_paper_id}/categories/{sibling['id']}")
    assert other_added.status_code == 204
    root_filtered = client.get("/api/v1/papers", params={"category": root["id"]})
    assert root_filtered.status_code == 200
    assert {item["id"] for item in root_filtered.json()["items"]} == {context.paper_id}
    child_filtered = client.get("/api/v1/papers", params={"category": child["id"]})
    assert [item["id"] for item in child_filtered.json()["items"]] == [context.paper_id]
    sibling_filtered = client.get("/api/v1/papers", params={"category": sibling["id"]})
    assert [item["id"] for item in sibling_filtered.json()["items"]] == [context.other_paper_id]
    missing_filter = client.get("/api/v1/papers", params={"category": "missing-category"})
    assert missing_filter.status_code == 200
    assert missing_filter.json()["total"] == 0

    note_added = client.post(f"/api/v1/notes/{context.note_id}/categories/{grandchild['id']}")
    assert note_added.status_code == 204
    note_detail = client.get(f"/api/v1/notes/{context.note_id}")
    assert note_detail.status_code == 200
    assert note_detail.json()["category_ids"] == [grandchild["id"]]
    note_removed = client.delete(f"/api/v1/notes/{context.note_id}/categories/{grandchild['id']}")
    note_removed_again = client.delete(
        f"/api/v1/notes/{context.note_id}/categories/{grandchild['id']}"
    )
    assert note_removed.status_code == note_removed_again.status_code == 204
    assert client.get(f"/api/v1/notes/{context.note_id}").json()["category_ids"] == []

    blocked_root = client.delete(f"/api/v1/categories/{root['id']}")
    assert blocked_root.status_code == 409
    assert blocked_root.json()["error"]["code"] == "category_has_children"
    assert blocked_root.json()["error"]["details"] == {
        "id": root["id"],
        "child_ids": [child["id"]],
    }
    blocked_child = client.delete(f"/api/v1/categories/{child['id']}")
    assert blocked_child.status_code == 409
    assert blocked_child.json()["error"]["code"] == "category_has_children"

    # Delete the leaf grandchild and confirm only its membership edges disappear.
    client.post(f"/api/v1/notes/{context.note_id}/categories/{grandchild['id']}")
    deleted_leaf = client.delete(f"/api/v1/categories/{grandchild['id']}")
    assert deleted_leaf.status_code == 204
    assert deleted_leaf.content == b""
    assert client.get("/api/v1/categories").json()["total"] == 3
    assert client.get(f"/api/v1/papers/{context.paper_id}").status_code == 200
    assert client.get(f"/api/v1/notes/{context.note_id}").status_code == 200
    assert client.get(f"/api/v1/notes/{context.note_id}").json()["category_ids"] == []
    leaf_edges = context.neo4j_client.query(
        "MATCH ()-[r]->(:Category {id: $id}) RETURN count(r) AS count",
        {"id": grandchild["id"]},
    )
    assert leaf_edges[0]["count"] == 0


def test_categories_api_membership_and_crud_error_envelopes(
    context: CategoryApiContext,
) -> None:
    client = context.client
    category = _create_category(context, "Category")

    for method, url in (
        ("post", f"/api/v1/papers/missing/categories/{category['id']}"),
        ("delete", f"/api/v1/notes/missing/categories/{category['id']}"),
        ("post", f"/api/v1/papers/{context.paper_id}/categories/missing"),
        ("delete", f"/api/v1/notes/{context.note_id}/categories/missing"),
    ):
        response = getattr(client, method)(url)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"

    missing_parent = client.post(
        "/api/v1/categories", json={"name": "Child", "parent_id": "missing-parent"}
    )
    assert missing_parent.status_code == 404
    assert missing_parent.json()["error"]["details"] == {
        "target": "category",
        "id": "missing-parent",
    }
    missing_patch = client.patch("/api/v1/categories/missing", json={"name": "New"})
    assert missing_patch.status_code == 404
    assert missing_patch.json()["error"] == {
        "code": "not_found",
        "message": "Category not found",
        "details": {"id": "missing"},
    }
    missing_delete = client.delete("/api/v1/categories/missing")
    assert missing_delete.status_code == 404

    for payload in (
        {"name": ""},
        {"name": "   "},
        {"name": 1},
        {"name": "Ok", "extra": True},
    ):
        response = client.post("/api/v1/categories", json=payload)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


def test_ratings_api_integration_upsert_and_errors(context: CategoryApiContext) -> None:
    client = context.client

    first = client.put(f"/api/v1/papers/{context.paper_id}/rating", json={"relevance": 4})
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["relevance"] == 4
    assert first_body["created_at"]

    updated = client.put(f"/api/v1/papers/{context.paper_id}/rating", json={"relevance": 2})
    assert updated.status_code == 200
    assert updated.json()["relevance"] == 2
    assert updated.json()["created_at"] != first_body["created_at"]

    paper_edges = context.neo4j_client.query(
        "MATCH (u:User {id: $user})-[r:RATED]->(p:Paper {id: $paper}) "
        "RETURN count(r) AS count, collect(r.relevance) AS relevances",
        {"user": LOCAL_USER_ID, "paper": context.paper_id},
    )
    assert paper_edges[0]["count"] == 1
    assert paper_edges[0]["relevances"] == [2]
    assert client.get(f"/api/v1/papers/{context.paper_id}").json()["rating"] == 2

    note_rating = client.put(f"/api/v1/notes/{context.note_id}/rating", json={"relevance": 5})
    assert note_rating.status_code == 200
    note_edges = context.neo4j_client.query(
        "MATCH (u:User {id: $user})-[r:RATED]->(n:Note {id: $note}) "
        "RETURN count(r) AS count, collect(r.relevance) AS relevances",
        {"user": LOCAL_USER_ID, "note": context.note_id},
    )
    assert note_edges[0]["count"] == 1
    assert note_edges[0]["relevances"] == [5]
    assert client.get(f"/api/v1/notes/{context.note_id}").json()["rating"] == 5

    for payload in ({"relevance": 0}, {"relevance": 6}, {"relevance": "3"}, {}):
        paper_response = client.put(f"/api/v1/papers/{context.paper_id}/rating", json=payload)
        note_response = client.put(f"/api/v1/notes/{context.note_id}/rating", json=payload)
        assert paper_response.status_code == 422
        assert paper_response.json()["error"]["code"] == "validation_error"
        assert note_response.status_code == 422
        assert note_response.json()["error"]["code"] == "validation_error"

    for method_path in (
        "/api/v1/papers/missing/rating",
        "/api/v1/notes/missing/rating",
    ):
        response = client.put(method_path, json={"relevance": 3})
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"
        assert response.json()["error"]["details"]["id"] == "missing"
