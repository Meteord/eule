from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.notes import PARENT_QUERY_DESCRIPTION, get_current_user_id
from app.graph.notes import (
    NoteCreateInput,
    NoteHasChildrenError,
    NoteHierarchyCycleError,
    NoteLink,
    NoteParent,
    NoteTargetNotFoundError,
    NoteUpdateInput,
    NoteValidationError,
)
from app.graph.schema import LOCAL_USER_ID
from app.main import create_app
from app.search.provider import EmbeddingProviders, EmbeddingTransientError, TextInput
from app.search.registry import parse_embedding_spaces
from app.search.service import EmbeddingService
from tests.embedding_fakes import FakeEmbeddingProvider, FakeVectorStore
from tests.fakes import (
    FakeNeo4jClient,
    FakeNotesRepository,
    make_note_record,
    noop_schema_bootstrap,
)

PAPER_ID = "11111111-1111-1111-1111-111111111111"
SECTION_ID = "22222222-2222-2222-2222-222222222222"
FIGURE_ID = "33333333-3333-3333-3333-333333333333"
NOTE_ID = "44444444-4444-4444-4444-444444444444"
TARGET_ID = "55555555-5555-5555-5555-555555555555"


def _app(
    repository: FakeNotesRepository,
    *,
    user_id: str | None = None,
    embedding_service: EmbeddingService | None = None,
) -> FastAPI:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        notes_repository=repository,
        embedding_service=embedding_service,
    )
    if user_id is not None:
        app.dependency_overrides[get_current_user_id] = lambda: user_id
    return app


def _client(
    repository: FakeNotesRepository,
    *,
    user_id: str | None = None,
    embedding_service: EmbeddingService | None = None,
) -> TestClient:
    return TestClient(
        _app(repository, user_id=user_id, embedding_service=embedding_service),
        raise_server_exceptions=False,
    )


def _embedding_service(
    provider: FakeEmbeddingProvider,
) -> EmbeddingService:
    registry = parse_embedding_spaces(
        {
            "text": {
                "provider": "fake",
                "model": "note-model",
                "version": "1",
                "dims": 4,
                "modalities": ["text"],
            }
        }
    )
    return EmbeddingService(
        registry=registry,
        providers=EmbeddingProviders({"fake": provider}),
        store=FakeVectorStore(),
    )


def _create_payload(
    *,
    parent: dict[str, str] | None = None,
    citations: list[str] | None = None,
    links: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "kind": "claim",
        "title": "Claim title",
        "body": "**Markdown** body",
        "parent": parent or {"type": "paper", "id": PAPER_ID},
        "citations": citations if citations is not None else [TARGET_ID, TARGET_ID],
        "links": links if links is not None else [{"type": "SUPPORTS", "note_id": TARGET_ID}],
    }


def test_create_note_returns_201_and_passes_user_and_payload() -> None:
    repository = FakeNotesRepository()

    with _client(repository) as client:
        response = client.post("/api/v1/notes", json=_create_payload())

    assert response.status_code == 201
    body = response.json()
    assert body["kind"] == "claim"
    assert body["title"] == "Claim title"
    assert body["body"] == "**Markdown** body"
    assert body["parent"] == {"type": "paper", "id": PAPER_ID}
    assert body["citations"] == [TARGET_ID]
    assert body["links"] == [{"type": "SUPPORTS", "note_id": TARGET_ID}]
    assert body["created_at"] == body["updated_at"]
    assert "author_id" not in body

    assert len(repository.create_calls) == 1
    data, user_id = repository.create_calls[0]
    assert user_id == LOCAL_USER_ID
    assert data == NoteCreateInput(
        kind="claim",
        title="Claim title",
        body="**Markdown** body",
        parent=NoteParent(type="paper", id=PAPER_ID),
        citations=(TARGET_ID, TARGET_ID),
        links=(NoteLink(type="SUPPORTS", note_id=TARGET_ID),),
    )


def test_create_note_uses_acting_user_id_dependency() -> None:
    repository = FakeNotesRepository()

    with _client(repository, user_id="another-user") as client:
        response = client.post("/api/v1/notes", json=_create_payload())

    assert response.status_code == 201
    assert repository.create_calls[0][1] == "another-user"


def test_create_note_defaults_optional_collections_to_empty() -> None:
    repository = FakeNotesRepository()
    payload = _create_payload()
    del payload["citations"]
    del payload["links"]

    with _client(repository) as client:
        response = client.post("/api/v1/notes", json=payload)

    assert response.status_code == 201
    assert response.json()["citations"] == []
    assert response.json()["links"] == []
    data, _ = repository.create_calls[0]
    assert data.citations == ()
    assert data.links == ()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"kind": "claim", "title": "T", "parent": {"type": "paper", "id": PAPER_ID}},
        {
            "kind": "claim",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": PAPER_ID},
            "extra": True,
        },
        {
            "kind": "unknown",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": PAPER_ID},
        },
        {
            "kind": "claim",
            "title": "   ",
            "body": "B",
            "parent": {"type": "paper", "id": PAPER_ID},
        },
        {
            "kind": "claim",
            "title": "T",
            "body": 123,
            "parent": {"type": "paper", "id": PAPER_ID},
        },
        {
            "kind": "claim",
            "title": "T",
            "body": "B",
            "parent": {"type": "author", "id": PAPER_ID},
        },
        {
            "kind": "claim",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": "   "},
        },
        {
            "kind": "claim",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": PAPER_ID, "extra": 1},
        },
        {
            "kind": "claim",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": PAPER_ID},
            "citations": [""],
        },
        {
            "kind": "claim",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": PAPER_ID},
            "links": [{"type": "supports", "note_id": TARGET_ID}],
        },
        {
            "kind": "claim",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": PAPER_ID},
            "links": [{"type": "SUPPORTS", "note_id": "  "}],
        },
        {
            "kind": "claim",
            "title": "T",
            "body": "B",
            "parent": {"type": "paper", "id": PAPER_ID},
            "links": [{"type": "SUPPORTS"}],
        },
    ],
)
def test_create_note_invalid_payload_returns_422_envelope(payload: dict[str, Any]) -> None:
    repository = FakeNotesRepository()

    with _client(repository) as client:
        response = client.post("/api/v1/notes", json=payload)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"] == "Request validation failed"
    assert body["error"]["details"]["errors"]
    assert repository.create_calls == []


def test_get_note_returns_detail_and_missing_returns_404_envelope() -> None:
    note = make_note_record(
        note_id=NOTE_ID,
        kind="annotation",
        title="Title",
        body="Body",
        parent=NoteParent(type="section", id=SECTION_ID),
        author_id=LOCAL_USER_ID,
        citations=(TARGET_ID, "66666666-6666-6666-6666-666666666666"),
        links=(NoteLink(type="RELATED_TO", note_id=TARGET_ID),),
    )
    repository = FakeNotesRepository([note])

    with _client(repository) as client:
        response = client.get(f"/api/v1/notes/{NOTE_ID}")
        missing = client.get("/api/v1/notes/missing-id")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "id": NOTE_ID,
        "kind": "annotation",
        "title": "Title",
        "body": "Body",
        "parent": {"type": "section", "id": SECTION_ID},
        "citations": [
            TARGET_ID,
            "66666666-6666-6666-6666-666666666666",
        ],
        "links": [{"type": "RELATED_TO", "note_id": TARGET_ID}],
        "created_at": note.created_at,
        "updated_at": note.updated_at,
        "detached_from_type": None,
        "detached_from_id": None,
        "detached_from_label": None,
        "detached_from_snapshot": None,
        "category_ids": [],
        "rating": None,
    }
    assert missing.status_code == 404
    assert missing.json() == {
        "error": {
            "code": "not_found",
            "message": "Note not found",
            "details": {"id": "missing-id"},
        }
    }


def test_get_note_exposes_detached_anchor_context() -> None:
    note = make_note_record(
        note_id=NOTE_ID,
        title="Detached note",
        body="Body",
        parent=NoteParent(type="paper", id=PAPER_ID),
        detached_from_type="section",
        detached_from_id=SECTION_ID,
        detached_from_label="Old section",
        detached_from_snapshot="methods: Old section",
    )
    repository = FakeNotesRepository([note])

    with _client(repository) as client:
        response = client.get(f"/api/v1/notes/{NOTE_ID}")

    assert response.status_code == 200
    body = response.json()
    assert body["detached_from_type"] == "section"
    assert body["detached_from_id"] == SECTION_ID
    assert body["detached_from_label"] == "Old section"
    assert body["detached_from_snapshot"] == "methods: Old section"


def test_patch_note_updates_fields_and_replaces_collections() -> None:
    note = make_note_record(
        note_id=NOTE_ID,
        title="Original",
        body="Original body",
        parent=NoteParent(type="paper", id=PAPER_ID),
        citations=(TARGET_ID,),
        links=(NoteLink(type="SUPPORTS", note_id=TARGET_ID),),
    )
    repository = FakeNotesRepository([note])

    with _client(repository) as client:
        response = client.patch(
            f"/api/v1/notes/{NOTE_ID}",
            json={
                "kind": "summary",
                "title": "Updated",
                "body": "Updated body",
                "parent": {"type": "figure", "id": FIGURE_ID},
                "citations": [],
                "links": [{"type": "CONTRADICTS", "note_id": TARGET_ID}],
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "summary"
    assert body["title"] == "Updated"
    assert body["body"] == "Updated body"
    assert body["parent"] == {"type": "figure", "id": FIGURE_ID}
    assert body["citations"] == []
    assert body["links"] == [{"type": "CONTRADICTS", "note_id": TARGET_ID}]
    assert repository.update_calls == [
        (
            NOTE_ID,
            NoteUpdateInput(
                kind="summary",
                title="Updated",
                body="Updated body",
                parent=NoteParent(type="figure", id=FIGURE_ID),
                citations=(),
                links=(NoteLink(type="CONTRADICTS", note_id=TARGET_ID),),
            ),
        )
    ]


def test_patch_note_omitted_fields_are_unchanged() -> None:
    note = make_note_record(note_id=NOTE_ID, title="Original", body="Original body")
    repository = FakeNotesRepository([note])

    with _client(repository) as client:
        response = client.patch(f"/api/v1/notes/{NOTE_ID}", json={"body": "New body"})

    assert response.status_code == 200
    assert response.json()["title"] == "Original"
    assert response.json()["body"] == "New body"
    assert repository.update_calls[0][1] == NoteUpdateInput(body="New body")


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": None},
        {"title": None},
        {"body": None},
        {"parent": None},
        {"citations": None},
        {"links": None},
        {"kind": "unknown"},
        {"title": ""},
        {"title": "   "},
        {"body": 12},
        {"parent": {"type": "author", "id": PAPER_ID}},
        {"citations": [""]},
        {"links": [{"type": "supports", "note_id": TARGET_ID}]},
        {"unknown": "field"},
    ],
)
def test_patch_note_invalid_payload_returns_422_envelope(
    payload: dict[str, Any],
) -> None:
    note = make_note_record(note_id=NOTE_ID)
    repository = FakeNotesRepository([note])

    with _client(repository) as client:
        response = client.patch(f"/api/v1/notes/{NOTE_ID}", json=payload)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"] == "Request validation failed"
    assert repository.update_calls == []


def test_patch_note_missing_note_returns_404_envelope() -> None:
    repository = FakeNotesRepository()

    with _client(repository) as client:
        response = client.patch("/api/v1/notes/missing", json={"title": "New"})

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Note not found",
            "details": {"id": "missing"},
        }
    }


@pytest.mark.parametrize(
    ("parent_query", "expected_parent"),
    [
        (f"paper:{PAPER_ID}", NoteParent(type="paper", id=PAPER_ID)),
        (f"section:{SECTION_ID}", NoteParent(type="section", id=SECTION_ID)),
        (f"figure:{FIGURE_ID}", NoteParent(type="figure", id=FIGURE_ID)),
        (f"note:{NOTE_ID}", NoteParent(type="note", id=NOTE_ID)),
    ],
)
def test_list_notes_by_parent_query_shape_and_envelope(
    parent_query: str, expected_parent: NoteParent
) -> None:
    first = make_note_record(
        note_id=NOTE_ID,
        parent=expected_parent,
    )
    other = make_note_record(
        note_id=TARGET_ID,
        parent=NoteParent(type="paper", id="another-parent"),
    )
    repository = FakeNotesRepository([first, other])

    with _client(repository) as client:
        response = client.get(
            "/api/v1/notes",
            params={"parent": parent_query, "limit": 10, "offset": 0},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 10
    assert body["offset"] == 0
    assert body["total"] == 1
    assert [item["id"] for item in body["items"]] == [NOTE_ID]
    assert repository.list_calls == [{"parent": expected_parent, "limit": 10, "offset": 0}]


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"parent": f"paper:{PAPER_ID}", "limit": "0"},
        {"parent": f"paper:{PAPER_ID}", "limit": "101"},
        {"parent": f"paper:{PAPER_ID}", "offset": "-1"},
        {"parent": "paper"},
        {"parent": "paper:"},
        {"parent": "author:123"},
        {"parent": "paper:a:b"},
        {"parent": f"Paper:{PAPER_ID}"},
    ],
)
def test_list_notes_invalid_query_returns_422_envelope(params: dict[str, str]) -> None:
    repository = FakeNotesRepository()

    with _client(repository) as client:
        response = client.get("/api/v1/notes", params=params)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"] == "Request validation failed"
    assert repository.list_calls == []


def test_list_notes_missing_parent_target_returns_404_envelope() -> None:
    repository = FakeNotesRepository()
    repository.raise_on_list = NoteTargetNotFoundError(
        "parent", "missing-paper", target_type="paper"
    )

    with _client(repository) as client:
        response = client.get("/api/v1/notes", params={"parent": "paper:missing-paper"})

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Parent target not found: missing-paper (paper)",
            "details": {"target": "parent", "id": "missing-paper", "type": "paper"},
        }
    }


def test_delete_note_leaf_and_404_envelope() -> None:
    repository = FakeNotesRepository([make_note_record(note_id=NOTE_ID)])

    with _client(repository) as client:
        deleted = client.delete(f"/api/v1/notes/{NOTE_ID}")
        after = client.get(f"/api/v1/notes/{NOTE_ID}")
        missing = client.delete("/api/v1/notes/missing")

    assert deleted.status_code == 204
    assert deleted.content == b""
    assert after.status_code == 404
    assert missing.status_code == 404
    assert missing.json() == {
        "error": {
            "code": "not_found",
            "message": "Note not found",
            "details": {"id": "missing"},
        }
    }


def test_delete_note_with_children_returns_409_envelope() -> None:
    parent = make_note_record(note_id=NOTE_ID, parent=NoteParent(type="paper", id=PAPER_ID))
    child = make_note_record(note_id=TARGET_ID, parent=NoteParent(type="note", id=NOTE_ID))
    repository = FakeNotesRepository([parent, child])

    with _client(repository) as client:
        response = client.delete(f"/api/v1/notes/{NOTE_ID}")
        parent_after = client.get(f"/api/v1/notes/{NOTE_ID}")

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "note_has_children"
    assert body["error"]["details"] == {"id": NOTE_ID, "child_ids": [TARGET_ID]}
    assert parent_after.status_code == 200


def test_note_domain_errors_map_to_error_envelopes() -> None:
    repository = FakeNotesRepository()
    repository.raise_on_create = NoteTargetNotFoundError(
        "citation", "missing-paper", missing_ids=["missing-paper"]
    )
    with _client(repository) as client:
        missing_target = client.post("/api/v1/notes", json=_create_payload())

    assert missing_target.status_code == 404
    assert missing_target.json()["error"]["code"] == "not_found"
    assert missing_target.json()["error"]["details"] == {
        "target": "citation",
        "id": "missing-paper",
        "missing_ids": ["missing-paper"],
    }

    repository = FakeNotesRepository([make_note_record(note_id=NOTE_ID)])
    repository.raise_on_update = NoteHierarchyCycleError(NOTE_ID, TARGET_ID)
    with _client(repository) as client:
        cycle = client.patch(
            f"/api/v1/notes/{NOTE_ID}",
            json={"parent": {"type": "note", "id": TARGET_ID}},
        )

    assert cycle.status_code == 409
    assert cycle.json()["error"]["code"] == "note_hierarchy_cycle"
    assert cycle.json()["error"]["details"] == {"id": NOTE_ID, "parent_id": TARGET_ID}

    repository.raise_on_update = NoteValidationError(
        "A note cannot be its own parent", {"id": NOTE_ID, "reason": "self_parent"}
    )
    with _client(repository) as client:
        self_parent = client.patch(
            f"/api/v1/notes/{NOTE_ID}",
            json={"parent": {"type": "note", "id": NOTE_ID}},
        )

    assert self_parent.status_code == 422
    assert self_parent.json()["error"]["code"] == "validation_error"
    assert self_parent.json()["error"]["details"] == {"id": NOTE_ID, "reason": "self_parent"}

    repository.raise_on_delete = NoteHasChildrenError(NOTE_ID, [TARGET_ID])
    with _client(repository) as client:
        has_children = client.delete(f"/api/v1/notes/{NOTE_ID}")

    assert has_children.status_code == 409
    assert has_children.json()["error"]["code"] == "note_has_children"


def test_fake_patch_clears_detached_fields_only_on_explicit_reparent() -> None:
    repository = FakeNotesRepository(
        [
            make_note_record(
                note_id=NOTE_ID,
                detached_from_type="section",
                detached_from_id=SECTION_ID,
                detached_from_label="Old section",
                detached_from_snapshot="methods: Old section",
            )
        ]
    )

    title_only = repository.update(NOTE_ID, NoteUpdateInput(title="Updated"))
    assert title_only is not None
    assert title_only.detached_from_type == "section"
    assert title_only.detached_from_id == SECTION_ID

    reparented = repository.update(
        NOTE_ID,
        NoteUpdateInput(parent=NoteParent(type="paper", id=PAPER_ID)),
    )
    assert reparented is not None
    assert reparented.detached_from_type is None
    assert reparented.detached_from_id is None
    assert reparented.detached_from_label is None
    assert reparented.detached_from_snapshot is None


def test_openapi_documents_note_routes_and_parent_query_shape() -> None:
    with _client(FakeNotesRepository()) as client:
        schema = client.get("/openapi.json").json()

    assert set(schema["paths"]["/api/v1/notes"]) == {"get", "post"}
    assert set(schema["paths"]["/api/v1/notes/{note_id}"]) == {"get", "patch", "delete"}

    list_operation = schema["paths"]["/api/v1/notes"]["get"]
    parameters = {param["name"]: param for param in list_operation["parameters"]}
    parent_param = parameters["parent"]
    assert parent_param["in"] == "query"
    assert parent_param["required"] is True
    assert parent_param["description"] == PARENT_QUERY_DESCRIPTION
    assert "<type>:<id>" in parent_param["description"]
    assert parent_param["schema"]["pattern"] == r"^(paper|section|figure|note):[^:]+$"

    create_operation = schema["paths"]["/api/v1/notes"]["post"]
    assert "201" in create_operation["responses"]
    assert "404" in create_operation["responses"]
    assert "422" in create_operation["responses"]

    delete_operation = schema["paths"]["/api/v1/notes/{note_id}"]["delete"]
    assert "409" in delete_operation["responses"]


def test_create_and_update_note_embed_best_effort_with_title_and_body() -> None:
    repository = FakeNotesRepository()
    provider = FakeEmbeddingProvider()
    embedding_service = _embedding_service(provider)

    with _client(repository, embedding_service=embedding_service) as client:
        created = client.post("/api/v1/notes", json=_create_payload())
        note_id = created.json()["id"]
        updated = client.patch(
            f"/api/v1/notes/{note_id}",
            json={"title": "Updated title", "body": "Updated body"},
        )

    assert created.status_code == 201
    assert updated.status_code == 200
    assert len(provider.calls) == 2
    first_input = provider.calls[0].inputs[0]
    second_input = provider.calls[1].inputs[0]
    assert isinstance(first_input, TextInput)
    assert isinstance(second_input, TextInput)
    assert first_input.text == "Claim title\n\n**Markdown** body"
    assert second_input.text == "Updated title\n\nUpdated body"
    assert note_id in repository.notes


def test_note_embedding_failure_never_rejects_or_loses_note(
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository = FakeNotesRepository()
    provider = FakeEmbeddingProvider(errors=[EmbeddingTransientError("provider down")])
    embedding_service = _embedding_service(provider)

    with _client(repository, embedding_service=embedding_service) as client:
        created = client.post("/api/v1/notes", json=_create_payload())
        note_id = created.json()["id"]

    assert created.status_code == 201
    assert created.json()["id"] in repository.notes
    assert repository.notes[note_id].title == "Claim title"
    assert "embedding" in caplog.text.lower()

    provider.fail_with(EmbeddingTransientError("still down"))
    with _client(repository, embedding_service=embedding_service) as client:
        updated = client.patch(f"/api/v1/notes/{note_id}", json={"body": "New body"})

    assert updated.status_code == 200
    assert updated.json()["body"] == "New body"
    assert repository.notes[note_id].body == "New body"
