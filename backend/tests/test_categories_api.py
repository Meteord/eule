from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.graph.categories import (
    CategoryCreateInput,
    CategoryHasChildrenError,
    CategoryUpdateInput,
    CategoryValidationError,
)
from app.main import create_app
from tests.fakes import (
    FakeCategoriesRepository,
    FakeNeo4jClient,
    FakeNotesRepository,
    FakePapersRepository,
    FakeRatingsRepository,
    make_category_record,
    noop_schema_bootstrap,
)


def scripts_contains_category_query(calls: list[dict[str, Any]], category_id: str) -> bool:
    return any(call.get("category") == category_id for call in calls)


CATEGORY_ID = "11111111-1111-1111-1111-111111111111"
CHILD_ID = "22222222-2222-2222-2222-222222222222"
GRANDCHILD_ID = "33333333-3333-3333-3333-333333333333"
OTHER_ID = "44444444-4444-4444-4444-444444444444"
PAPER_ID = "55555555-5555-5555-5555-555555555555"
NOTE_ID = "66666666-6666-6666-6666-666666666666"


def _client(
    categories: FakeCategoriesRepository,
    *,
    papers: FakePapersRepository | None = None,
    notes: FakeNotesRepository | None = None,
    ratings: FakeRatingsRepository | None = None,
) -> TestClient:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        papers_repository=papers or FakePapersRepository(),
        notes_repository=notes or FakeNotesRepository(),
        categories_repository=categories,
        ratings_repository=ratings or FakeRatingsRepository(),
    )
    return TestClient(app, raise_server_exceptions=False)


def _tree_categories() -> FakeCategoriesRepository:
    return FakeCategoriesRepository(
        [
            make_category_record(
                category_id=GRANDCHILD_ID,
                name="Gradient methods",
                parent_id=CHILD_ID,
            ),
            make_category_record(
                category_id=OTHER_ID,
                name="Evaluation",
                description="Benchmarks",
            ),
            make_category_record(
                category_id=CHILD_ID,
                name="Model training",
                description="Training",
                parent_id=CATEGORY_ID,
            ),
            make_category_record(
                category_id=CATEGORY_ID,
                name="Machine learning",
                description="ML",
            ),
        ]
    )


def test_list_categories_exposes_nested_tree_and_total() -> None:
    repository = _tree_categories()

    with _client(repository) as client:
        response = client.get("/api/v1/categories")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 4
    assert [item["name"] for item in body["items"]] == ["Evaluation", "Machine learning"]
    ml = body["items"][1]
    assert ml == {
        "id": CATEGORY_ID,
        "name": "Machine learning",
        "description": "ML",
        "parent_id": None,
        "children": [
            {
                "id": CHILD_ID,
                "name": "Model training",
                "description": "Training",
                "parent_id": CATEGORY_ID,
                "children": [
                    {
                        "id": GRANDCHILD_ID,
                        "name": "Gradient methods",
                        "description": None,
                        "parent_id": CHILD_ID,
                        "children": [],
                    }
                ],
            }
        ],
    }


def test_create_category_passes_input_and_returns_201() -> None:
    repository = _tree_categories()

    with _client(repository) as client:
        response = client.post(
            "/api/v1/categories",
            json={
                "name": "  Representation learning  ",
                "description": "Embeddings",
                "parent_id": CATEGORY_ID,
            },
        )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Representation learning"
    assert body["description"] == "Embeddings"
    assert body["parent_id"] == CATEGORY_ID
    assert body["id"]
    assert repository.create_calls == [
        CategoryCreateInput(
            name="  Representation learning  ",
            description="Embeddings",
            parent_id=CATEGORY_ID,
        )
    ]
    assert repository.get(body["id"]) is not None


def test_create_category_missing_parent_returns_404_envelope() -> None:
    repository = FakeCategoriesRepository()

    with _client(repository) as client:
        response = client.post(
            "/api/v1/categories",
            json={"name": "Child", "parent_id": "missing-parent"},
        )

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Category not found: missing-parent",
            "details": {"target": "category", "id": "missing-parent"},
        }
    }


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"description": "No name"},
        {"name": ""},
        {"name": "   "},
        {"name": 42},
        {"name": "Ok", "description": 12},
        {"name": "Ok", "parent_id": ""},
        {"name": "Ok", "parent_id": "   "},
        {"name": "Ok", "extra": True},
    ],
)
def test_create_category_invalid_payload_returns_422_envelope(
    payload: dict[str, Any],
) -> None:
    repository = FakeCategoriesRepository()

    with _client(repository) as client:
        response = client.post("/api/v1/categories", json=payload)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"] == "Request validation failed"
    assert body["error"]["details"]["errors"]
    assert repository.create_calls == []


def test_patch_category_updates_clears_description_and_reparents() -> None:
    repository = _tree_categories()

    with _client(repository) as client:
        renamed = client.patch(
            f"/api/v1/categories/{OTHER_ID}",
            json={"name": "Evaluation methods", "description": None},
        )
        reparented = client.patch(
            f"/api/v1/categories/{OTHER_ID}",
            json={"parent_id": CATEGORY_ID},
        )
        rooted = client.patch(
            f"/api/v1/categories/{OTHER_ID}",
            json={"parent_id": None},
        )

    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Evaluation methods"
    assert renamed.json()["description"] is None
    assert renamed.json()["parent_id"] is None

    assert reparented.status_code == 200
    assert reparented.json()["parent_id"] == CATEGORY_ID
    assert rooted.status_code == 200
    assert rooted.json()["parent_id"] is None

    assert repository.update_calls == [
        (
            OTHER_ID,
            CategoryUpdateInput(
                name="Evaluation methods",
                description=None,
                set_description=True,
            ),
        ),
        (
            OTHER_ID,
            CategoryUpdateInput(parent_id=CATEGORY_ID, set_parent=True),
        ),
        (
            OTHER_ID,
            CategoryUpdateInput(parent_id=None, set_parent=True),
        ),
    ]

    with _client(repository) as client:
        noop = client.patch(f"/api/v1/categories/{OTHER_ID}", json={})
    assert noop.status_code == 200
    assert repository.update_calls[-1] == (
        OTHER_ID,
        CategoryUpdateInput(),
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"name": None},
        {"name": ""},
        {"name": "  "},
        {"name": 12},
        {"description": 12},
        {"parent_id": ""},
        {"parent_id": "  "},
        {"unknown": "field"},
    ],
)
def test_patch_category_invalid_payload_returns_422_envelope(
    payload: dict[str, Any],
) -> None:
    repository = _tree_categories()

    with _client(repository) as client:
        response = client.patch(f"/api/v1/categories/{CATEGORY_ID}", json=payload)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"] == "Request validation failed"
    assert repository.update_calls == []


def test_patch_missing_category_returns_404_envelope() -> None:
    repository = _tree_categories()

    with _client(repository) as client:
        response = client.patch("/api/v1/categories/missing", json={"name": "New"})

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Category not found",
            "details": {"id": "missing"},
        }
    }


def test_category_hierarchy_errors_map_to_envelopes() -> None:
    repository = _tree_categories()

    with _client(repository) as client:
        self_parent = client.patch(
            f"/api/v1/categories/{CATEGORY_ID}", json={"parent_id": CATEGORY_ID}
        )
        cycle = client.patch(f"/api/v1/categories/{CATEGORY_ID}", json={"parent_id": GRANDCHILD_ID})
        missing_parent = client.patch(
            f"/api/v1/categories/{CATEGORY_ID}", json={"parent_id": "missing-parent"}
        )

    assert self_parent.status_code == 422
    assert self_parent.json()["error"]["code"] == "validation_error"
    assert self_parent.json()["error"]["details"] == {
        "id": CATEGORY_ID,
        "reason": "self_parent",
    }

    assert cycle.status_code == 409
    assert cycle.json()["error"]["code"] == "category_hierarchy_cycle"
    assert cycle.json()["error"]["details"] == {
        "id": CATEGORY_ID,
        "parent_id": GRANDCHILD_ID,
    }

    assert missing_parent.status_code == 404
    assert missing_parent.json()["error"]["code"] == "not_found"
    assert missing_parent.json()["error"]["details"] == {
        "target": "category",
        "id": "missing-parent",
    }

    repository.raise_on_update = CategoryValidationError("Invalid category", {"field": "name"})
    with _client(repository) as client:
        invalid = client.patch(f"/api/v1/categories/{CATEGORY_ID}", json={"name": "New"})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"
    assert invalid.json()["error"]["details"] == {"field": "name"}


def test_delete_leaf_category_and_409_with_children() -> None:
    repository = _tree_categories()

    with _client(repository) as client:
        blocked = client.delete(f"/api/v1/categories/{CATEGORY_ID}")
        leaf = client.delete(f"/api/v1/categories/{GRANDCHILD_ID}")
        missing = client.delete("/api/v1/categories/missing")

    assert blocked.status_code == 409
    blocked_body = blocked.json()
    assert blocked_body["error"]["code"] == "category_has_children"
    assert blocked_body["error"]["details"] == {
        "id": CATEGORY_ID,
        "child_ids": [CHILD_ID],
    }
    assert repository.get(CATEGORY_ID) is not None

    assert leaf.status_code == 204
    assert leaf.content == b""
    assert repository.get(GRANDCHILD_ID) is None

    assert missing.status_code == 404
    assert missing.json()["error"] == {
        "code": "not_found",
        "message": "Category not found",
        "details": {"id": "missing"},
    }


def test_delete_child_error_from_repository_maps_to_409() -> None:
    repository = FakeCategoriesRepository([make_category_record(category_id=CATEGORY_ID)])
    repository.raise_on_delete = CategoryHasChildrenError(CATEGORY_ID, [CHILD_ID])

    with _client(repository) as client:
        response = client.delete(f"/api/v1/categories/{CATEGORY_ID}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "category_has_children"
    assert response.json()["error"]["details"] == {
        "id": CATEGORY_ID,
        "child_ids": [CHILD_ID],
    }


def test_membership_endpoints_are_idempotent_in_effect_for_papers_and_notes() -> None:
    repository = FakeCategoriesRepository(
        [make_category_record(category_id=CATEGORY_ID)],
        paper_ids=[PAPER_ID],
        note_ids=[NOTE_ID],
    )

    with _client(repository) as client:
        first_add = client.post(f"/api/v1/papers/{PAPER_ID}/categories/{CATEGORY_ID}")
        second_add = client.post(f"/api/v1/papers/{PAPER_ID}/categories/{CATEGORY_ID}")
        detail = client.get(f"/api/v1/papers/{PAPER_ID}")
        first_remove = client.delete(f"/api/v1/papers/{PAPER_ID}/categories/{CATEGORY_ID}")
        second_remove = client.delete(f"/api/v1/papers/{PAPER_ID}/categories/{CATEGORY_ID}")
        note_add = client.post(f"/api/v1/notes/{NOTE_ID}/categories/{CATEGORY_ID}")
        note_remove = client.delete(f"/api/v1/notes/{NOTE_ID}/categories/{CATEGORY_ID}")

    for response in (first_add, second_add, first_remove, second_remove, note_add, note_remove):
        assert response.status_code == 204
        assert response.content == b""
    assert repository.category_ids_for_target("paper", PAPER_ID) == ()
    assert repository.category_ids_for_target("note", NOTE_ID) == ()
    assert repository.membership_calls == [
        ("add", "paper", PAPER_ID, CATEGORY_ID),
        ("add", "paper", PAPER_ID, CATEGORY_ID),
        ("remove", "paper", PAPER_ID, CATEGORY_ID),
        ("remove", "paper", PAPER_ID, CATEGORY_ID),
        ("add", "note", NOTE_ID, CATEGORY_ID),
        ("remove", "note", NOTE_ID, CATEGORY_ID),
    ]
    assert detail.status_code == 404


def test_membership_missing_targets_return_404_envelopes() -> None:
    repository = FakeCategoriesRepository(
        [make_category_record(category_id=CATEGORY_ID)],
        paper_ids=[PAPER_ID],
        note_ids=[NOTE_ID],
    )

    with _client(repository) as client:
        missing_paper = client.post(f"/api/v1/papers/missing/categories/{CATEGORY_ID}")
        missing_note = client.delete(f"/api/v1/notes/missing/categories/{CATEGORY_ID}")
        missing_category = client.post(f"/api/v1/papers/{PAPER_ID}/categories/missing")

    assert missing_paper.status_code == 404
    assert missing_paper.json()["error"]["code"] == "not_found"
    assert missing_paper.json()["error"]["details"] == {
        "target": "paper",
        "id": "missing",
    }
    assert missing_note.status_code == 404
    assert missing_note.json()["error"]["code"] == "not_found"
    assert missing_note.json()["error"]["details"] == {
        "target": "note",
        "id": "missing",
    }
    assert missing_category.status_code == 404
    assert missing_category.json()["error"]["details"] == {
        "target": "category",
        "id": "missing",
    }


def test_paper_detail_list_and_filter_expose_categories_and_rating() -> None:
    from app.api.dependencies import get_current_user_id
    from app.graph.ratings import RatingRecord
    from tests.fakes import make_paper_record

    root = make_category_record(category_id=CATEGORY_ID, name="Root")
    child = make_category_record(category_id=CHILD_ID, name="Child", parent_id=CATEGORY_ID)
    categories = FakeCategoriesRepository(
        [root, child],
        paper_ids=[PAPER_ID],
        memberships={("paper", PAPER_ID): [CHILD_ID]},
    )
    ratings = FakeRatingsRepository(
        paper_ids=[PAPER_ID],
        ratings={
            ("paper", PAPER_ID, "test-user"): RatingRecord(
                relevance=4, created_at="2026-01-01T00:00:00+00:00"
            )
        },
    )
    paper = make_paper_record(paper_id=PAPER_ID, title="Paper")
    papers = FakePapersRepository(
        [paper],
        category_descendants={CATEGORY_ID: [CATEGORY_ID, CHILD_ID]},
    )
    papers.set_paper_categories(PAPER_ID, [CHILD_ID])

    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        papers_repository=papers,
        notes_repository=FakeNotesRepository(),
        categories_repository=categories,
        ratings_repository=ratings,
    )
    app.dependency_overrides[get_current_user_id] = lambda: "test-user"

    with TestClient(app, raise_server_exceptions=False) as client:
        detail = client.get(f"/api/v1/papers/{PAPER_ID}")
        listed = client.get("/api/v1/papers")
        filtered = client.get("/api/v1/papers", params={"category": CATEGORY_ID})
        missing_filter = client.get("/api/v1/papers", params={"category": OTHER_ID})

    assert detail.status_code == 200
    assert detail.json()["category_ids"] == [CHILD_ID]
    assert detail.json()["rating"] == 4
    assert listed.status_code == 200
    assert listed.json()["items"][0]["category_ids"] == [CHILD_ID]
    assert listed.json()["items"][0]["rating"] == 4
    assert filtered.status_code == 200
    assert [item["id"] for item in filtered.json()["items"]] == [PAPER_ID]
    assert scripts_contains_category_query(papers.list_calls, CATEGORY_ID)
    assert missing_filter.status_code == 200
    assert missing_filter.json()["items"] == []


def test_note_detail_and_list_expose_categories_and_rating() -> None:
    from app.api.dependencies import get_current_user_id
    from app.graph.notes import NoteParent
    from app.graph.ratings import RatingRecord
    from tests.fakes import make_note_record

    note = make_note_record(
        note_id=NOTE_ID,
        parent=NoteParent(type="paper", id=PAPER_ID),
    )
    categories = FakeCategoriesRepository(
        [make_category_record(category_id=CATEGORY_ID)],
        note_ids=[NOTE_ID],
        memberships={("note", NOTE_ID): [CATEGORY_ID]},
    )
    ratings = FakeRatingsRepository(
        note_ids=[NOTE_ID],
        ratings={
            ("note", NOTE_ID, "test-user"): RatingRecord(
                relevance=5, created_at="2026-01-01T00:00:00+00:00"
            )
        },
    )
    notes = FakeNotesRepository([note])
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        papers_repository=FakePapersRepository(),
        notes_repository=notes,
        categories_repository=categories,
        ratings_repository=ratings,
    )
    app.dependency_overrides[get_current_user_id] = lambda: "test-user"

    with TestClient(app, raise_server_exceptions=False) as client:
        detail = client.get(f"/api/v1/notes/{NOTE_ID}")
        listed = client.get("/api/v1/notes", params={"parent": f"paper:{PAPER_ID}"})

    assert detail.status_code == 200
    assert detail.json()["category_ids"] == [CATEGORY_ID]
    assert detail.json()["rating"] == 5
    assert listed.status_code == 200
    assert listed.json()["items"][0]["category_ids"] == [CATEGORY_ID]
    assert listed.json()["items"][0]["rating"] == 5


def test_openapi_exposes_category_and_membership_routes() -> None:
    with _client(_tree_categories()) as client:
        schema = client.get("/openapi.json").json()

    assert set(schema["paths"]["/api/v1/categories"]) == {"get", "post"}
    assert set(schema["paths"]["/api/v1/categories/{category_id}"]) == {"patch", "delete"}
    assert set(schema["paths"]["/api/v1/papers/{paper_id}/categories/{category_id}"]) == {
        "post",
        "delete",
    }
    assert set(schema["paths"]["/api/v1/notes/{note_id}/categories/{category_id}"]) == {
        "post",
        "delete",
    }
