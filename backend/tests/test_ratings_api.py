from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_current_user_id
from app.graph.ratings import RatingRecord, RatingTargetNotFoundError, RatingValidationError
from app.main import create_app
from tests.fakes import (
    FakeCategoriesRepository,
    FakeNeo4jClient,
    FakeNotesRepository,
    FakePapersRepository,
    FakeRatingsRepository,
    noop_schema_bootstrap,
)

PAPER_ID = "11111111-1111-1111-1111-111111111111"
NOTE_ID = "22222222-2222-2222-2222-222222222222"


def _app(
    ratings: FakeRatingsRepository,
    *,
    papers: FakePapersRepository | None = None,
    notes: FakeNotesRepository | None = None,
    user_id: str | None = None,
) -> TestClient:
    app = create_app(
        neo4j_client=FakeNeo4jClient(),
        schema_bootstrap=noop_schema_bootstrap,
        papers_repository=papers or FakePapersRepository(),
        notes_repository=notes or FakeNotesRepository(),
        categories_repository=FakeCategoriesRepository(),
        ratings_repository=ratings,
    )
    if user_id is not None:
        app.dependency_overrides[get_current_user_id] = lambda: user_id
    return TestClient(app, raise_server_exceptions=False)


def test_put_paper_and_note_rating_returns_record_and_uses_acting_user() -> None:
    ratings = FakeRatingsRepository(paper_ids=[PAPER_ID], note_ids=[NOTE_ID])

    with _app(ratings, user_id="acting-user") as client:
        paper_response = client.put(f"/api/v1/papers/{PAPER_ID}/rating", json={"relevance": 4})
        note_response = client.put(f"/api/v1/notes/{NOTE_ID}/rating", json={"relevance": 2})

    assert paper_response.status_code == 200
    paper_body = paper_response.json()
    assert paper_body["relevance"] == 4
    assert paper_body["created_at"]
    assert note_response.status_code == 200
    assert note_response.json()["relevance"] == 2
    assert ratings.set_calls == [
        ("paper", PAPER_ID, 4, "acting-user"),
        ("note", NOTE_ID, 2, "acting-user"),
    ]


def test_put_rating_overwrites_existing_edge_for_same_user_and_target() -> None:
    ratings = FakeRatingsRepository(paper_ids=[PAPER_ID])

    with _app(ratings, user_id="acting-user") as client:
        first = client.put(f"/api/v1/papers/{PAPER_ID}/rating", json={"relevance": 5})
        second = client.put(f"/api/v1/papers/{PAPER_ID}/rating", json={"relevance": 2})

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["relevance"] == 2
    assert len(ratings.ratings) == 1
    assert ratings.get_rating("paper", PAPER_ID, user_id="acting-user") == RatingRecord(
        relevance=2,
        created_at=ratings.ratings[("paper", PAPER_ID, "acting-user")].created_at,
    )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"relevance": 0},
        {"relevance": 6},
        {"relevance": -1},
        {"relevance": 3.5},
        {"relevance": "4"},
        {"relevance": True},
        {"relevance": None},
        {"relevance": 3, "extra": "field"},
    ],
)
def test_put_rating_invalid_payload_returns_422_envelope(payload: dict[str, Any]) -> None:
    ratings = FakeRatingsRepository(paper_ids=[PAPER_ID], note_ids=[NOTE_ID])

    with _app(ratings) as client:
        paper_response = client.put(f"/api/v1/papers/{PAPER_ID}/rating", json=payload)
        note_response = client.put(f"/api/v1/notes/{NOTE_ID}/rating", json=payload)

    for response in (paper_response, note_response):
        assert response.status_code == 422
        body = response.json()
        assert body["error"]["code"] == "validation_error"
        assert body["error"]["message"] == "Request validation failed"
        assert body["error"]["details"]["errors"]
    assert ratings.set_calls == []


def test_put_rating_missing_paper_or_note_returns_404_envelope() -> None:
    ratings = FakeRatingsRepository(paper_ids=[PAPER_ID], note_ids=[NOTE_ID])

    with _app(ratings) as client:
        missing_paper = client.put("/api/v1/papers/missing/rating", json={"relevance": 3})
        missing_note = client.put("/api/v1/notes/missing/rating", json={"relevance": 3})

    assert missing_paper.status_code == 404
    assert missing_paper.json() == {
        "error": {
            "code": "not_found",
            "message": "Paper not found: missing",
            "details": {"target": "paper", "id": "missing"},
        }
    }
    assert missing_note.status_code == 404
    assert missing_note.json() == {
        "error": {
            "code": "not_found",
            "message": "Note not found: missing",
            "details": {"target": "note", "id": "missing"},
        }
    }


def test_rating_domain_errors_map_to_envelopes() -> None:
    ratings = FakeRatingsRepository(paper_ids=[PAPER_ID])
    ratings.raise_on_set = RatingValidationError(
        "relevance must be an integer between 1 and 5",
        {"field": "relevance"},
    )
    with _app(ratings) as client:
        invalid = client.put(f"/api/v1/papers/{PAPER_ID}/rating", json={"relevance": 3})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"
    assert invalid.json()["error"]["details"] == {"field": "relevance"}

    ratings.raise_on_set = RatingTargetNotFoundError("user", "missing-user")
    with _app(ratings) as client:
        missing_user = client.put(f"/api/v1/papers/{PAPER_ID}/rating", json={"relevance": 3})
    assert missing_user.status_code == 404
    assert missing_user.json()["error"]["code"] == "not_found"
    assert missing_user.json()["error"]["details"] == {
        "target": "user",
        "id": "missing-user",
    }


def test_openapi_exposes_rating_routes() -> None:
    with _app(FakeRatingsRepository()) as client:
        schema = client.get("/openapi.json").json()

    assert set(schema["paths"]["/api/v1/papers/{paper_id}/rating"]) == {"put"}
    assert set(schema["paths"]["/api/v1/notes/{note_id}/rating"]) == {"put"}
